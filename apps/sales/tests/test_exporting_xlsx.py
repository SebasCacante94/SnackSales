"""Tests for the XLSX export serializer and its parity with CSV (ADR 0011).

Two serializers over one dataset is the risk this module exists to close: if
each built its own rows, they would drift and the two formats would tell the
accountant different things about the same period - which is worse than having
no export. So the XLSX consumes ``export_rows`` and every test here compares it
against the CSV cell for cell, on row count, row order and value.

What is genuinely XLSX-specific and therefore tested on its own:

- the file is a real workbook (``load_workbook`` opens it - a CSV renamed to
  ``.xlsx`` would not);
- the amounts are **numbers**, not text, which is the practical reason to offer
  the format at all;
- the header is bold and the columns are wide enough not to render as
  ``########``, which is the reason a spreadsheet beats a CSV to look at.
"""

from __future__ import annotations

import csv
import io
from datetime import datetime

import pytest
from django.db.models import QuerySet
from django.utils import timezone
from openpyxl import Workbook, load_workbook
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.worksheet import Worksheet

from apps.sales.exporting import (
    EXPORT_COLUMNS,
    ExportRow,
    csv_bytes,
    export_rows,
    xlsx_bytes,
)
from apps.sales.models import Sale
from apps.sales.tests.factories import ReceiptFactory, SaleFactory, SaleItemFactory

from .test_exporting import _sale_with_lines

#: The columns carrying a number, by position.
MONEY_POSITIONS = (9, 10, 11, 12)


def _only_sheet(workbook: Workbook) -> Worksheet:
    """Return the workbook's single sheet, failing loudly if there are more.

    A consolidation is one table; a second sheet would be an unrequested
    deliverable the reader has no way to know to trust.
    """
    names = workbook.sheetnames
    assert len(names) == 1, f"expected one sheet, found {names}"
    return workbook[names[0]]


def _read_xlsx(payload: bytes) -> list[list[object]]:
    """Open a produced workbook and return its cells, as the reader would.

    An empty cell comes back as ``None`` from openpyxl and as an empty CSV
    field; both are normalized to ``""`` so parity compares blanks as blanks
    instead of tripping over a representation detail.
    """
    workbook = load_workbook(io.BytesIO(payload))
    sheet = _only_sheet(workbook)
    return [
        ["" if cell.value is None else cell.value for cell in row]
        for row in sheet.iter_rows()
    ]


def _read_csv(payload: bytes) -> list[list[str]]:
    """Parse a produced CSV into rows, as the reader would."""
    return list(csv.reader(io.StringIO(payload.decode("utf-8-sig"))))


def _as_text(value: object) -> str:
    """Return the cell's rendered text, so a number can be compared to a field."""
    return "" if value is None else str(value)


def _assert_parity(queryset: QuerySet[Sale]) -> None:
    """Assert the CSV and the XLSX hold the same rows, in the same order."""
    csv_rows = _read_csv(csv_bytes(export_rows(queryset)))
    xlsx_rows = _read_xlsx(xlsx_bytes(export_rows(queryset)))

    assert len(xlsx_rows) == len(csv_rows)
    for position, (from_csv, from_xlsx) in enumerate(
        zip(csv_rows, xlsx_rows, strict=True)
    ):
        assert len(from_xlsx) == len(EXPORT_COLUMNS), f"row {position} width"
        for column, (csv_value, xlsx_value) in enumerate(
            zip(from_csv, from_xlsx, strict=True)
        ):
            assert _as_text(xlsx_value) == csv_value, (
                f"cell ({position}, {column}) differs: "
                f"CSV {csv_value!r} vs XLSX {_as_text(xlsx_value)!r}"
            )


@pytest.mark.django_db
class TestXlsxIsARealWorkbook:
    """The output is an actual .xlsx, not a CSV with a renamed extension."""

    def test_workbook_should_open_with_load_workbook(self) -> None:
        """``load_workbook`` is the check that a hand-rolled fake would fail."""
        payload = xlsx_bytes(export_rows(Sale.objects.none()))
        workbook = load_workbook(io.BytesIO(payload))
        assert workbook.sheetnames == ["Ventas"]

    def test_workbook_should_hold_exactly_one_sheet(self) -> None:
        """A second sheet would be an unrequested deliverable."""
        sale = _sale_with_lines(1)
        workbook = load_workbook(
            io.BytesIO(xlsx_bytes(export_rows(Sale.objects.filter(pk=sale.pk))))
        )
        assert len(workbook.sheetnames) == 1

    def test_payload_should_be_a_zip_container(self) -> None:
        """The ``PK`` signature is what makes it a real OOXML package."""
        assert xlsx_bytes([]).startswith(b"PK")

    def test_empty_export_should_still_carry_the_header(self) -> None:
        """ "Zero sales in this period" is an answer, and the file says so."""
        rows = _read_xlsx(xlsx_bytes([]))
        assert rows == [list(EXPORT_COLUMNS)]


@pytest.mark.django_db
class TestXlsxHeader:
    """The header matches the CSV and is readable at a glance."""

    def test_headers_should_match_the_csv_exactly(self) -> None:
        """Same names, same order, so the two files are interchangeable."""
        (header,) = _read_xlsx(xlsx_bytes([]))
        assert tuple(header) == EXPORT_COLUMNS

    def test_header_should_be_bold(self) -> None:
        """The header is the one row that is not data."""
        sheet = _only_sheet(load_workbook(io.BytesIO(xlsx_bytes([]))))
        for cell in sheet[1]:
            assert cell.font.bold is True

    def test_every_column_width_should_be_defined(self) -> None:
        """A narrow column renders amounts as ``########``, which is unreadable."""
        sale = _sale_with_lines(2)
        sheet = _only_sheet(
            load_workbook(
                io.BytesIO(xlsx_bytes(export_rows(Sale.objects.filter(pk=sale.pk))))
            )
        )

        for index in range(1, len(EXPORT_COLUMNS) + 1):
            dimension = sheet.column_dimensions[get_column_letter(index)]
            assert dimension.width is not None
            assert dimension.width > 0


@pytest.mark.django_db
class TestXlsxNumbers:
    """Amounts are numbers, which is the reason to pick XLSX over CSV."""

    def test_amounts_should_be_read_back_as_numbers(self) -> None:
        """A text cell breaks SUM; a numeric cell does not."""
        sale = _sale_with_lines(1)
        item = sale.items.get()
        sheet = _only_sheet(
            load_workbook(
                io.BytesIO(xlsx_bytes(export_rows(Sale.objects.filter(pk=sale.pk))))
            )
        )
        data_row = [cell.value for cell in sheet[2]]
        for position in MONEY_POSITIONS:
            assert not isinstance(data_row[position], str)
        assert data_row[9] == item.quantity
        assert data_row[10] == item.unit_price
        assert data_row[11] == item.subtotal
        assert data_row[12] == sale.total

    def test_amounts_should_be_whole_integers(self) -> None:
        """Never a float: `2500.0` is not the peso count (BR-021)."""
        sale = _sale_with_lines(1)
        sheet = _only_sheet(
            load_workbook(
                io.BytesIO(xlsx_bytes(export_rows(Sale.objects.filter(pk=sale.pk))))
            )
        )
        for position in MONEY_POSITIONS:
            value = sheet.cell(row=2, column=position + 1).value
            assert isinstance(value, int)
            assert not isinstance(value, bool)

    def test_subtotals_should_be_summable_to_the_sale_total(self) -> None:
        """The verification a spreadsheet is expected to perform really works."""
        sale = _sale_with_lines(3)
        sheet = _only_sheet(
            load_workbook(
                io.BytesIO(xlsx_bytes(export_rows(Sale.objects.filter(pk=sale.pk))))
            )
        )
        subtotals = sum(sheet.cell(row=index, column=12).value for index in range(2, 5))
        assert subtotals == sale.total


@pytest.mark.django_db
class TestXlsxContent:
    """The values are the same ones the CSV would carry."""

    def test_rows_should_match_the_csv_row_for_row(self) -> None:
        """Parity on count, order and every cell."""
        first = _sale_with_lines(2)
        second = _sale_with_lines(1)
        _assert_parity(Sale.objects.filter(pk__in=[first.pk, second.pk]))

    def test_parity_should_hold_for_cancelled_sales_with_a_note(self) -> None:
        """Column 14's folded note is where a second serializer could diverge."""
        sale = _sale_with_lines(2)
        sale.status = Sale.Status.CANCELLED
        sale.cancel_reason = Sale.CancellationReason.OTHER
        sale.cancel_notes = "El cliente devolvio el pedido"
        sale.save(update_fields=["status", "cancel_reason", "cancel_notes"])
        _assert_parity(Sale.objects.filter(pk=sale.pk))

    def test_parity_should_hold_for_every_status(self) -> None:
        """The status label is resolved from the model in both serializers."""
        sale = _sale_with_lines(1)
        for status in Sale.Status:
            Sale.objects.filter(pk=sale.pk).update(status=status)
            _assert_parity(Sale.objects.filter(pk=sale.pk))

    def test_parity_should_hold_for_an_empty_queryset(self) -> None:
        """Header-only exports still agree."""
        _assert_parity(Sale.objects.none())

    def test_snapshots_should_appear_even_after_a_rename(self) -> None:
        """ADR 0010 applies to this surface too."""
        sale = _sale_with_lines(1)
        sale.client_business_name = "Tienda original"
        sale.save(update_fields=["client_business_name"])
        sale.client.business_name = "Tienda renombrada"
        sale.client.save(update_fields=["business_name"])
        row = _read_xlsx(xlsx_bytes(export_rows(Sale.objects.filter(pk=sale.pk))))[1]
        assert row[3] == "Tienda original"

    def test_date_and_time_should_be_the_same_text_as_the_csv(self) -> None:
        """Written as text, so the column type does not diverge from the CSV."""
        sale = _sale_with_lines(1)
        Sale.objects.filter(pk=sale.pk).update(
            created_at=timezone.make_aware(
                datetime(2026, 3, 10, 23, 30), timezone.get_current_timezone()
            )
        )
        row = _read_xlsx(xlsx_bytes(export_rows(Sale.objects.filter(pk=sale.pk))))[1]
        assert row[0] == "2026-03-10"
        assert row[1] == "23:30"

    def test_receipt_number_should_appear_in_the_comprobante_column(self) -> None:
        """The sequential number the accountant cross-checks."""
        sale = _sale_with_lines(1)
        ReceiptFactory(sale=sale, number="2026-00042")
        row = _read_xlsx(xlsx_bytes(export_rows(Sale.objects.filter(pk=sale.pk))))[1]
        assert row[2] == "2026-00042"

    def test_a_sale_without_a_receipt_should_leave_the_column_blank(self) -> None:
        """Degrades to an empty cell, exactly like the CSV."""
        sale = _sale_with_lines(1)
        row = _read_xlsx(xlsx_bytes(export_rows(Sale.objects.filter(pk=sale.pk))))[1]
        assert row[2] == ""


@pytest.mark.django_db
class TestXlsxIsAPlainConsolidation:
    """No presentation layer the ticket did not ask for."""

    def test_workbook_should_hold_no_formula(self) -> None:
        """A formula is a calculation layer that can desynchronize from the data."""
        sale = _sale_with_lines(2)
        workbook = load_workbook(
            io.BytesIO(xlsx_bytes(export_rows(Sale.objects.filter(pk=sale.pk))))
        )
        sheet = _only_sheet(workbook)
        for row in sheet.iter_rows():
            for cell in row:
                assert not (isinstance(cell.value, str) and cell.value.startswith("="))

    def test_only_the_header_should_be_bold(self) -> None:
        """Bold data rows would imply emphasis that carries no meaning here."""
        sale = _sale_with_lines(1)
        sheet = _only_sheet(
            load_workbook(
                io.BytesIO(xlsx_bytes(export_rows(Sale.objects.filter(pk=sale.pk))))
            )
        )
        for cell in sheet[2]:
            assert cell.font.bold is not True

    def test_workbook_should_carry_no_chart(self) -> None:
        """A chart has no audience in a file handed to someone else."""
        sale = _sale_with_lines(1)
        workbook = load_workbook(
            io.BytesIO(xlsx_bytes(export_rows(Sale.objects.filter(pk=sale.pk))))
        )
        assert _only_sheet(workbook)._charts == []

    def test_serializer_should_consume_the_shared_rows(self) -> None:
        """The parity guarantee is structural: one row source, two writers."""
        sale = _sale_with_lines(2)
        rows = export_rows(Sale.objects.filter(pk=sale.pk))
        rebuilt = _read_xlsx(xlsx_bytes(rows))[1:]
        assert [tuple(_as_text(cell) for cell in row) for row in rebuilt] == [
            tuple(str(cell) for cell in row) for row in rows
        ]

    def test_serializer_should_accept_any_row_sequence(self) -> None:
        """It writes rows; it never re-queries, so a caller can post-process."""
        rows: list[ExportRow] = [("2026-01-01", "08:00", "2026-00001")]
        rebuilt = _read_xlsx(xlsx_bytes(rows))
        assert len(rebuilt) == 2


@pytest.mark.django_db
class TestXlsxAcceptsTheSameRowShape:
    """The writer takes exactly what ``export_rows`` produced."""

    def test_rows_without_a_receipt_should_serialize(self) -> None:
        """A one-line sale built by hand serializes without a special case."""
        sale = SaleFactory()
        SaleItemFactory(sale=sale, quantity=1, unit_price=100)
        payload = xlsx_bytes(export_rows(Sale.objects.filter(pk=sale.pk)))
        assert _read_xlsx(payload)[1][2] == ""
