"""Serialization of the Administrator's sales consolidation (ADR 0011).

An export is a historical artifact: the person who opens the file months
later must read what the sale carried, not what the Client is called today.
Every identifying value therefore comes from the frozen snapshots ADR 0010 put
on ``Sale`` and ``SaleItem`` - never from ``sale.client.business_name`` or
``item.product.name``, which would let a later rename rewrite a file already
handed to the accountant.

Three decisions the rest of the feature depends on:

- **One row per ``SaleItem``, 14 columns, in a fixed order.** The consumer is a
  spreadsheet: a row per line is what makes the file groupable and pivotable,
  and one row per Sale with concatenated items is neither. The column order is
  a contract with the business, so ``EXPORT_COLUMNS`` is a module constant that
  the CSV and the XLSX both iterate.
- **The rows are built here and only here.** Both formats consume the same
  ``export_rows`` output, so a change to the shape cannot leave CSV and XLSX
  disagreeing about the data. Parity is structural, not a coincidence a test
  has to police.
- **This layer filters nothing.** It receives an already-filtered queryset -
  built by the endpoint from the very same ``SalesFilterForm`` and
  ``_apply_filters`` the Administrator's list uses, so "the file matches what I
  am looking at" is a structural property rather than a promise. Deciding what
  is in scope is not this module's business.

Money is whole COP ``int`` in every cell (BR-021): no ``float`` ever touches a
monetary value, so the CSV writes a bare integer and the XLSX writes a real
number the reader can sum.
"""

from __future__ import annotations

import csv
import io
from collections.abc import Callable
from datetime import datetime
from typing import Final, cast

from django.db.models import Prefetch, QuerySet
from django.utils import timezone
from openpyxl import Workbook
from openpyxl.styles import Font
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.worksheet import Worksheet

from apps.sales.models import Sale, SaleItem

#: One cell of an export row: text as it is displayed, or a whole-COP integer.
#: Deliberately not ``float``: a monetary value is never a float (BR-021).
ExportCell = str | int

#: One export row, positionally aligned with ``EXPORT_COLUMNS``.
ExportRow = tuple[ExportCell, ...]

#: The 14 columns, in the exact order the business agreed on. ``csv`` and
#: ``openpyxl`` both iterate this, so the header row of either file is identical
#: by construction.
EXPORT_COLUMNS: Final[tuple[str, ...]] = (
    "Fecha",
    "Hora",
    "Comprobante",
    "Cliente",
    "Vendedor",
    "Estado",
    "Forma de pago",
    "Producto",
    "Código",
    "Cantidad",
    "P. unit.",
    "Subtotal",
    "Total de la venta",
    "Motivo de anulación",
)

#: ``Fecha`` and ``Hora`` are plain ``YYYY-MM-DD`` / ``HH:MM`` text in both
#: formats. A native Excel ``datetime`` would be prettier for the end user but
#: would make the column type diverge from the CSV for no analytical gain, and
#: the exported hour is a wall-clock time of day, not an instant on a timeline.
_DATE_FORMAT = "%Y-%m-%d"
_TIME_FORMAT = "%H:%M"

#: Separator between a cancellation reason and its note when the reason is
#: ``otro`` (the only reason that takes one). The note rides in the same column
#: because the column count is fixed at 14; this makes the fold explicit instead
#: of ambiguous.
_CANCELLATION_NOTE_SEPARATOR = " - "

#: The same keys mapped to the Content-Type each one is served with. The
#: extension of every format is its own key (ADR 0011), so a format is added
#: here and nowhere else: the form validates against these keys, the view reads
#: the Content-Type, and the filename gets ``.<key>``.
EXPORT_CONTENT_TYPES: Final[dict[str, str]] = {
    "csv": "text/csv",
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
}

#: CSV is the default: it is the most universal reader, and a file nobody can
#: open is worse than a file that cannot be summed. XLSX is offered for the
#: Administrator who needs real numbers to pivot on.
DEFAULT_EXPORT_FORMAT: Final[str] = "csv"


def _local_moment(moment: datetime) -> datetime:
    """Return ``moment`` in the project's active timezone (``America/Bogota``).

    The exported date and hour are the business's local wall clock, not the
    server's UTC offset: a sale registered at 23:30 must appear on that day in
    the file, whichever side of midnight UTC puts it.
    """
    return timezone.localtime(moment)


def _receipt_number(sale: Sale) -> str:
    """Return the Sale's receipt number, or empty when there is none.

    ADR 0003 generates the Receipt in the same transaction as the Sale, so a
    missing one is impossible; the reverse one-to-one descriptor raises
    ``RelatedObjectDoesNotExist`` (an ``AttributeError`` subclass) and
    ``getattr``'s default absorbs it. A blank ``Comprobante`` surfaces a data
    surprise as an empty cell in an audit trail, where it can be noticed, rather
    than as a 500 that loses the whole consolidation.
    """
    receipt = getattr(sale, "receipt", None)
    return receipt.number if receipt is not None else ""


def _cancellation_note(sale: Sale) -> str:
    """Return column 14's text: blank, a reason label, or a reason and its note.

    Only cancelled sales carry a reason; an active or modified sale leaves the
    column empty so the cell never implies a cancellation that did not happen.
    """
    if sale.status != Sale.Status.CANCELLED or not sale.cancel_reason:
        return ""
    label = Sale.CancellationReason(sale.cancel_reason).label
    notes = (sale.cancel_notes or "").strip()
    if not notes:
        return label
    return f"{label}{_CANCELLATION_NOTE_SEPARATOR}{notes}"


def export_rows(queryset: QuerySet[Sale]) -> list[ExportRow]:
    """Return one 14-cell row per ``SaleItem`` of every Sale in ``queryset``.

    The caller supplies the scope; this function only serializes. A Sale with no
    lines - impossible in the domain, since ``modify_sale`` keeps at least one -
    contributes no row at all: there is no line to hang the columns on, and a
    synthetic line would put a non-line record into the very table the reader
    sums. The header still reaches the file, so an export of "zero sales" is
    never mistaken for a broken one.

    Args:
        queryset: An already-filtered ``Sale`` queryset. Ordering of Sales is
            the queryset's; lines follow ``SaleItem`` insertion order.

    Returns:
        The rows, header excluded, each positionally aligned with
        ``EXPORT_COLUMNS``. Money cells are whole COP ``int``.
    """
    prepared = queryset.select_related("receipt").prefetch_related(
        # Ordered explicitly: ``SaleItem`` declares no ``Meta.ordering``, so
        # leaving it to the database would make the file's line order
        # unspecified and therefore untestable. UUIDv7 primary keys are
        # time-ordered, so ordering by id is creation order.
        Prefetch("items", queryset=SaleItem.objects.order_by("id"))
    )
    rows: list[ExportRow] = []
    for sale in prepared:
        moment = _local_moment(sale.created_at)
        date_text = moment.strftime(_DATE_FORMAT)
        time_text = moment.strftime(_TIME_FORMAT)
        receipt_number = _receipt_number(sale)
        status_label = sale.get_status_display()
        payment_label = sale.get_payment_method_display()
        cancellation_note = _cancellation_note(sale)
        for item in sale.items.all():
            rows.append(
                (
                    date_text,
                    time_text,
                    receipt_number,
                    sale.client_business_name,
                    sale.vendor_full_name,
                    status_label,
                    payment_label,
                    item.product_name,
                    item.product_code,
                    item.quantity,
                    item.unit_price,
                    item.subtotal,
                    sale.total,
                    cancellation_note,
                )
            )
    return rows


def csv_text(rows: list[ExportRow]) -> str:
    """Return ``rows`` as CSV text, header included.

    The standard library's ``csv`` module does the quoting and the line endings:
    a hand-rolled ``",".join(...)`` would break on a business name containing a
    comma or a multi-line cancellation note. ``lineterminator`` is left at the
    module default so a field may contain a newline without corrupting the row
    count on read.

    Args:
        rows: Rows from ``export_rows``.

    Returns:
        The CSV text, starting with the ``EXPORT_COLUMNS`` header row.
    """
    buffer = io.StringIO(newline="")
    writer = csv.writer(buffer)
    writer.writerow(EXPORT_COLUMNS)
    writer.writerows(rows)
    return buffer.getvalue()


def csv_bytes(rows: list[ExportRow]) -> bytes:
    """Return ``csv_text`` encoded as ``utf-8-sig``.

    The BOM is the single most consequential encoding decision in the export:
    the real reader of a sales CSV is Excel on Windows, which opens accent-free
    garble without it. The cost is one extra character at the start of the file.
    """
    return csv_text(rows).encode("utf-8-sig")


#: Sheet name. Spanish, like every other user-facing label (AGENTS.md section 2).
_SHEET_NAME = "Ventas"

#: Fixed widths, one per column, so the file opens readable. Excel renders a
#: number too narrow for its own value as ``########``, which is why this is a
#: per-column table rather than one "make them all wide" pass: a 14-column
#: business-name column at its natural width would be unreadable on a laptop.
_COLUMN_WIDTHS: Final[tuple[int, ...]] = (
    12,  # Fecha
    8,  # Hora
    16,  # Comprobante
    34,  # Cliente
    26,  # Vendedor
    14,  # Estado
    14,  # Forma de pago
    30,  # Producto
    16,  # Código
    10,  # Cantidad
    12,  # P. unit.
    14,  # Subtotal
    18,  # Total de la venta
    40,  # Motivo de anulación
)


def _style_header(sheet: Worksheet) -> None:
    """Bold the header row and give every column its fixed width."""
    header_font = Font(bold=True)
    for cell in sheet[1]:
        cell.font = header_font
    for index, width in enumerate(_COLUMN_WIDTHS, start=1):
        sheet.column_dimensions[get_column_letter(index)].width = width


def xlsx_bytes(rows: list[ExportRow]) -> bytes:
    """Return ``rows`` as a real ``.xlsx`` workbook, header included.

    ``openpyxl`` is used for what the standard library cannot do: an OOXML
    workbook is a ZIP of XML parts with relationships and a styles table, not
    something reasonable to serialize by hand (see AGENTS.md section 17 for the
    dependency's justification).

    Deliberate omissions, each of which would be scope invented by the
    serializer:

    - **No totals row.** A total is a derived value that goes stale the moment
      someone edits the file, and it would break the ``SUM(Subtotal) ==
      Total`` check the file exists to support.
    - **No formulas, no charts, no conditional formatting.** This is a
      consolidation handed to someone else; computed content could disagree
      with the data and cannot be audited.
    - **No number format, no freeze panes, no autofilter.** Everything here
      serves one reader opening the file once; the table is 14 flat columns.

    Args:
        rows: Rows from ``export_rows``.

    Returns:
        The workbook bytes, starting with the ``EXPORT_COLUMNS`` header row.
    """
    workbook = Workbook()
    # A brand-new Workbook always holds exactly one sheet at index 0, so
    # `active` is never None here; the stubs type it as optional only because a
    # workbook loaded from a file can be empty. A cast documents that invariant
    # instead of adding a runtime branch that cannot be taken.
    sheet = cast(Worksheet, workbook.active)
    sheet.title = _SHEET_NAME
    sheet.append(list(EXPORT_COLUMNS))
    for row in rows:
        sheet.append(list(row))
    _style_header(sheet)
    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


#: Each format key mapped to the writer that produces it. A second table rather
#: than an ``if csv else xlsx`` chain at the call site, so no caller re-decides
#: which function serves which format: adding a format stays one entry in each
#: of the two tables above and nothing anywhere else. Both keys are the format
#: name *and* the file extension (ADR 0011).
EXPORT_WRITERS: Final[dict[str, Callable[[list[ExportRow]], bytes]]] = {
    "csv": csv_bytes,
    "xlsx": xlsx_bytes,
}
