"""Tests for the sales export serialization layer (ADR 0011).

``apps/sales/exporting.py`` turns an already-filtered ``Sale`` queryset into
the 14-column, one-row-per-``SaleItem`` shape the Administrator's
consolidation needs, and serializes it to CSV. These tests pin the parts that
are easy to get subtly wrong and expensive to get wrong:

- **the shape**: 14 headers in exact order, one row per line, totals summing;
- **the frozen snapshots (ADR 0010)**: renaming the Client or the Product
  after the sale must not change a single exported cell - this is the ADR 0010
  regression applied to a new read surface;
- **whole COP integers** (BR-021): never ``.0``, never a thousands separator,
  and the subtotals of a sale add up to its total, so a spreadsheet can verify
  the file;
- **status and cancellation copy**: the model's own label, and the note folded
  into column 14 when the reason is ``otro``;
- **the file survives being read back**: ``utf-8-sig`` (Excel on Windows), and
  embedded commas or newlines do not break ``csv.reader`` parsing.
"""

from __future__ import annotations

import csv
import io
from datetime import datetime
from typing import cast

import pytest
from django.utils import timezone

from apps.accounts.models import User
from apps.accounts.tests.factories import VendorFactory
from apps.customers.models import Client
from apps.customers.tests.factories import ClientFactory
from apps.products.tests.factories import ProductFactory
from apps.sales.exporting import (
    EXPORT_COLUMNS,
    csv_bytes,
    export_rows,
)
from apps.sales.models import Sale, SaleItem
from apps.sales.tests.factories import ReceiptFactory, SaleFactory, SaleItemFactory


def _sale_with_lines(
    line_count: int = 3,
    *,
    client: Client | None = None,
    vendor: User | None = None,
) -> Sale:
    """Return a Sale carrying ``line_count`` distinct SaleItems.

    ``SaleFactory`` derives the frozen snapshots from the related Client and
    Vendor, so a factory-made Sale is as faithful as a registered one without
    paying for a price-list resolution. ``total`` is derived from the created
    lines, because a Sale whose total disagrees with its subtotals is exactly
    the internal inconsistency these tests must not be fooled by.
    """
    sale = cast(
        Sale,
        SaleFactory(client=client or ClientFactory(), vendor=vendor or VendorFactory()),
    )
    total = 0
    for _ in range(line_count):
        product = ProductFactory()
        item = SaleItemFactory(sale=sale, product=product, quantity=2, unit_price=1250)
        total += item.subtotal
    sale.total = total
    sale.save(update_fields=["total"])
    return sale


def _read(text: str) -> list[list[str]]:
    """Parse serialized CSV text into rows, the way a spreadsheet would."""
    return list(csv.reader(io.StringIO(text)))


def _decoded(payload: bytes) -> str:
    """Decode an export payload the way Excel does, BOM and all."""
    return payload.decode("utf-8-sig")


@pytest.mark.django_db
class TestExportRowsShape:
    """14 columns in exact order, one row per SaleItem."""

    def test_columns_should_be_the_agreed_fourteen_in_order(self) -> None:
        """The header is a contract with the business, not an implementation detail."""
        assert EXPORT_COLUMNS == (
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

    def test_one_line_should_produce_exactly_one_row(self) -> None:
        """A sale with one line yields one row, not one row per sale."""
        sale = _sale_with_lines(1)
        assert len(export_rows(Sale.objects.filter(pk=sale.pk))) == 1

    def test_three_lines_should_produce_exactly_three_rows(self) -> None:
        """The file is analyzable line by line, which is the whole point."""
        sale = _sale_with_lines(3)
        assert len(export_rows(Sale.objects.filter(pk=sale.pk))) == 3

    def test_total_row_count_should_be_the_sum_of_every_line(self) -> None:
        """Rows accumulate across sales; nothing is deduplicated or collapsed."""
        first = _sale_with_lines(2)
        second = _sale_with_lines(1)
        queryset = Sale.objects.filter(pk__in=[first.pk, second.pk])
        assert len(export_rows(queryset)) == 3

    def test_empty_queryset_should_produce_no_rows(self) -> None:
        """Zero matching sales is a legitimate export, not an error.

        The header still reaches the file; only the data rows are absent.
        """
        assert export_rows(Sale.objects.none()) == []

    def test_a_row_should_carry_the_fourteen_expected_values(self) -> None:
        """Every column holds what its header promises, position by position."""
        sale = _sale_with_lines(1)
        sale.client_business_name = "Tienda La Ñata"
        sale.vendor_full_name = "Ana Ruiz"
        sale.save(update_fields=["client_business_name", "vendor_full_name"])
        item = sale.items.get()

        (row,) = export_rows(Sale.objects.filter(pk=sale.pk))

        assert len(row) == len(EXPORT_COLUMNS)
        assert row[3] == "Tienda La Ñata"
        assert row[4] == "Ana Ruiz"
        assert row[7] == item.product_name
        assert row[8] == item.product_code
        assert int(row[9]) == item.quantity
        assert int(row[10]) == item.unit_price
        assert int(row[11]) == item.subtotal
        assert int(row[12]) == sale.total
        assert row[13] == ""


@pytest.mark.django_db
class TestExportRowsReadTheFrozenSnapshots:
    """The export is a historical artifact (ADR 0010)."""

    def test_renaming_the_client_should_not_change_the_exported_name(self) -> None:
        """A file already handed to the accountant cannot be rewritten."""
        sale = _sale_with_lines(1)
        sale.client_business_name = "Nombre original"
        sale.save(update_fields=["client_business_name"])
        sale.client.business_name = "Nombre despues del cambio"
        sale.client.save(update_fields=["business_name"])

        (row,) = export_rows(Sale.objects.filter(pk=sale.pk))

        assert row[3] == "Nombre original"

    def test_renaming_the_product_should_not_change_the_exported_name(self) -> None:
        """Same rule for the line's product name and code."""
        sale = _sale_with_lines(1)
        item = sale.items.get()
        item.product_name = "Papas originales"
        item.product_code = "P-001"
        item.save(update_fields=["product_name", "product_code"])
        item.product.name = "Papas renombradas"
        item.product.save(update_fields=["name"])

        (row,) = export_rows(Sale.objects.filter(pk=sale.pk))

        assert row[7] == "Papas originales"
        assert row[8] == "P-001"

    def test_renaming_the_vendor_should_not_change_the_exported_name(self) -> None:
        """The Vendor snapshot is frozen on the Sale, not read from the user."""
        sale = _sale_with_lines(1)
        sale.vendor_full_name = "Vendedor original"
        sale.save(update_fields=["vendor_full_name"])
        sale.vendor.first_name = "Cambiado"
        sale.vendor.save(update_fields=["first_name"])

        (row,) = export_rows(Sale.objects.filter(pk=sale.pk))

        assert row[4] == "Vendedor original"


@pytest.mark.django_db
class TestExportRowsMoney:
    """Whole COP integers (BR-021, AGENTS.md section 13)."""

    #: The four columns that carry a number, by position.
    _MONEY_POSITIONS = (9, 10, 11, 12)

    def test_amounts_should_be_whole_integers_not_text(self) -> None:
        """The row keeps them numeric so the XLSX can sum them."""
        sale = _sale_with_lines(1)
        item = sale.items.get()
        sale.total = 125000
        sale.save(update_fields=["total"])

        (row,) = export_rows(Sale.objects.filter(pk=sale.pk))

        assert row[9] == item.quantity
        assert row[10] == item.unit_price
        assert row[11] == item.subtotal
        assert row[12] == 125000
        for position in self._MONEY_POSITIONS:
            assert isinstance(row[position], int)
            assert not isinstance(row[position], bool)

    def test_serialized_amounts_should_be_bare_integers(self) -> None:
        """No symbol, no thousands separator, no decimals - just the peso.

        Asserted on the serialized text, because that is what the reader sees:
        a sheet would read ``1250.0`` or ``1.250`` as a different number.
        """
        sale = _sale_with_lines(1)
        sale.total = 125000
        sale.save(update_fields=["total"])
        payload = _decoded(csv_bytes(export_rows(Sale.objects.filter(pk=sale.pk))))
        data_row = _read(payload)[1]

        assert data_row[12] == "125000"
        for position in self._MONEY_POSITIONS:
            assert "." not in data_row[position]
            assert "," not in data_row[position]

    def test_subtotals_should_add_up_to_the_sale_total(self) -> None:
        """The file is verifiable: SUM(Subtotal) = Total, per sale."""
        sale = _sale_with_lines(3)
        rows = export_rows(Sale.objects.filter(pk=sale.pk))
        assert sum(int(row[11]) for row in rows) == sale.total

    def test_a_single_sale_total_should_repeat_on_every_line(self) -> None:
        """Redundant on purpose: it lets a sheet verify the file by grouping."""
        sale = _sale_with_lines(3)
        rows = export_rows(Sale.objects.filter(pk=sale.pk))
        assert {row[12] for row in rows} == {sale.total}


@pytest.mark.django_db
class TestExportRowsStatusAndCancellation:
    """The model's own labels, and why a sale was cancelled."""

    @pytest.mark.parametrize(
        ("status", "label"),
        [
            (Sale.Status.ACTIVE, "Activa"),
            (Sale.Status.MODIFIED, "Modificada"),
            (Sale.Status.CANCELLED, "Cancelada"),
        ],
    )
    def test_status_should_use_the_model_label(self, status: str, label: str) -> None:
        """The export says what the screen's badge says, not the raw value."""
        sale = _sale_with_lines(1)
        sale.status = status
        sale.save(update_fields=["status"])
        (row,) = export_rows(Sale.objects.filter(pk=sale.pk))
        assert row[5] == label

    def test_cancellation_reason_should_be_blank_on_an_active_sale(self) -> None:
        """Column 14 is about cancellation; an active sale has none."""
        sale = _sale_with_lines(1)
        (row,) = export_rows(Sale.objects.filter(pk=sale.pk))
        assert row[13] == ""

    def test_cancellation_reason_should_name_the_reason(self) -> None:
        """A total that does not add up must be explainable from the file."""
        sale = _sale_with_lines(1)
        sale.status = Sale.Status.CANCELLED
        sale.cancel_reason = Sale.CancellationReason.VENTA_DUPLICADA
        sale.save(update_fields=["status", "cancel_reason"])
        (row,) = export_rows(Sale.objects.filter(pk=sale.pk))
        assert row[13] == "Venta duplicada"

    def test_other_reason_should_fold_the_note_into_the_same_column(self) -> None:
        """Fourteen columns are agreed; the note rides in column 14.

        Format: ``<label> - <note>``. Opening a fifteenth column would have
        been the cleaner shape, so the fold is a documented consequence of the
        fixed column count, not an accident.
        """
        sale = _sale_with_lines(1)
        sale.status = Sale.Status.CANCELLED
        sale.cancel_reason = Sale.CancellationReason.OTHER
        sale.cancel_notes = "El cliente devolvio el pedido"
        sale.save(update_fields=["status", "cancel_reason", "cancel_notes"])
        (row,) = export_rows(Sale.objects.filter(pk=sale.pk))
        assert row[13] == "Otro - El cliente devolvio el pedido"

    def test_other_reason_without_a_note_should_not_dangle_a_separator(self) -> None:
        """`cancel_sale` requires the note, but the export must not crash if absent."""
        sale = _sale_with_lines(1)
        sale.status = Sale.Status.CANCELLED
        sale.cancel_reason = Sale.CancellationReason.OTHER
        sale.save(update_fields=["status", "cancel_reason"])
        (row,) = export_rows(Sale.objects.filter(pk=sale.pk))
        assert row[13] == "Otro"


@pytest.mark.django_db
class TestExportRowsDateAndReceipt:
    """Dates are the business's local wall clock; the receipt number identifies."""

    def test_date_and_time_should_use_the_bogota_day(self) -> None:
        """23:30 local stays on its own day, whatever UTC says."""
        sale = _sale_with_lines(1)
        # 2026-03-10 23:30 in America/Bogota (UTC-5) is 2026-03-11 04:30 UTC,
        # so a UTC-naive serialization would move the row to the next day.
        local = timezone.make_aware(
            datetime(2026, 3, 10, 23, 30), timezone.get_current_timezone()
        )
        Sale.objects.filter(pk=sale.pk).update(created_at=local)

        (row,) = export_rows(Sale.objects.filter(pk=sale.pk))

        assert row[0] == "2026-03-10"
        assert row[1] == "23:30"

    def test_receipt_number_should_appear_in_the_comprobante_column(self) -> None:
        """`Comprobante` is the sequential number the accountant can cross-check."""
        sale = _sale_with_lines(1)
        receipt = ReceiptFactory(sale=sale, number="2026-00042")

        (row,) = export_rows(Sale.objects.filter(pk=sale.pk))

        assert row[2] == receipt.number

    def test_a_sale_without_a_receipt_should_not_explode(self) -> None:
        """ADR 0003 makes it impossible; the serializer must still degrade.

        `Comprobante` is left empty rather than raising, so a data-integrity
        surprise surfaces as a blank cell in an audit trail instead of a 500
        on the export.
        """
        sale = _sale_with_lines(1)
        (row,) = export_rows(Sale.objects.filter(pk=sale.pk))
        assert row[2] == ""


@pytest.mark.django_db
class TestExportCsv:
    """The CSV is the standard library's, encoded so Excel can open it."""

    def test_csv_should_start_with_the_header_row(self) -> None:
        """An empty export still tells the reader what the columns are."""
        rows = _read(_decoded(csv_bytes([])))
        assert rows == [list(EXPORT_COLUMNS)]

    def test_csv_should_hold_one_data_row_per_line(self) -> None:
        """Row count survives a write/read round trip through `csv.reader`."""
        first = _sale_with_lines(2)
        second = _sale_with_lines(1)
        payload = csv_bytes(
            export_rows(Sale.objects.filter(pk__in=[first.pk, second.pk]))
        )
        assert len(_read(_decoded(payload))) == 1 + 3

    def test_csv_should_be_encoded_with_a_bom(self) -> None:
        """Without the BOM, Excel on Windows opens the accented names wrongly."""
        payload = csv_bytes(export_rows(Sale.objects.none()))
        assert payload.startswith(b"\xef\xbb\xbf")

    def test_accented_names_should_survive_the_round_trip(self) -> None:
        """The real reader is Excel; `ñ` and `á` must come back intact."""
        sale = _sale_with_lines(1)
        sale.client_business_name = "Tienda Peña y Añejo"
        sale.save(update_fields=["client_business_name"])
        payload = csv_bytes(export_rows(Sale.objects.filter(pk=sale.pk)))
        assert "Tienda Peña y Añejo" in _decoded(payload)

    def test_a_value_with_a_comma_should_not_shift_the_columns(self) -> None:
        """The `csv` module escapes it; a hand-rolled join would not."""
        sale = _sale_with_lines(1)
        sale.client_business_name = "Distribuidora del Norte, S.A.S."
        sale.save(update_fields=["client_business_name"])
        payload = csv_bytes(export_rows(Sale.objects.filter(pk=sale.pk)))
        rows = _read(_decoded(payload))
        assert len(rows) == 2
        assert len(rows[1]) == len(EXPORT_COLUMNS)
        assert rows[1][3] == "Distribuidora del Norte, S.A.S."

    def test_a_value_with_a_newline_should_not_add_a_row(self) -> None:
        """A multi-line note stays one cell, one row."""
        sale = _sale_with_lines(1)
        sale.status = Sale.Status.CANCELLED
        sale.cancel_reason = Sale.CancellationReason.OTHER
        sale.cancel_notes = "Primera linea\nSegunda linea"
        sale.save(update_fields=["status", "cancel_reason", "cancel_notes"])
        payload = csv_bytes(export_rows(Sale.objects.filter(pk=sale.pk)))
        rows = _read(_decoded(payload))
        assert len(rows) == 2
        assert rows[1][13] == "Otro - Primera linea\nSegunda linea"

    def test_csv_should_use_comma_as_delimiter(self) -> None:
        """The dialect is pinned so a `.csv` is not locale-dependent."""
        payload = _decoded(csv_bytes([]))
        assert payload.splitlines()[0] == ",".join(EXPORT_COLUMNS)

    def test_csv_should_expose_rows_and_text_without_http(self) -> None:
        """The layer is testable and callable on its own, with no view involved."""
        sale = _sale_with_lines(1)
        queryset = Sale.objects.filter(pk=sale.pk)
        rows = export_rows(queryset)
        payload = csv_bytes(rows)
        assert payload == csv_bytes(export_rows(queryset))
        assert rows[0][3] == sale.client_business_name


@pytest.mark.django_db
class TestExportRowsDoNotFilter:
    """The serializer receives a filtered queryset; it never filters itself."""

    def test_a_sale_outside_the_queryset_should_not_appear(self) -> None:
        """Proves the layer has no implicit query of its own."""
        inside = _sale_with_lines(1)
        outside = _sale_with_lines(1)
        rows = export_rows(Sale.objects.filter(pk=inside.pk))
        assert len(rows) == 1
        assert rows[0][3] == inside.client_business_name
        assert outside.client_business_name not in {row[3] for row in rows}


@pytest.mark.django_db
class TestExportRowsItemlessSale:
    """A sale with no lines: defined, documented, tested - not an assumption."""

    def test_a_sale_without_lines_should_contribute_no_row(self) -> None:
        """The domain forbids it (`modify_sale` keeps at least one line).

        Such a sale yields no data row at all: there is no line to hang the 14
        columns on, and inventing one would put a non-line record into the
        same table the consumer sums. The header still reaches the file, so an
        empty export is never mistaken for a broken one.
        """
        sale = SaleFactory()
        assert SaleItem.objects.filter(sale=sale).count() == 0
        assert export_rows(Sale.objects.filter(pk=sale.pk)) == []

    def test_a_line_beside_an_itemless_sale_should_still_export(self) -> None:
        """Only the line-less sale drops out; its neighbours are unaffected."""
        itemless = SaleFactory()
        with_lines = _sale_with_lines(2)
        rows = export_rows(Sale.objects.filter(pk__in=[itemless.pk, with_lines.pk]))
        assert len(rows) == 2
