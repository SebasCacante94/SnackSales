"""Ticket 04: the cancelled receipt carries the ANULADA band and its facts.

A cancelled Sale used to show only the "Venta anulada" badge, the reason and
the note, so a printed document said the Sale was voided but not when or by
whom. This module pins the completed contract on the one shared
``receipt_body.html``:

* a cancelled receipt shows a simple ``ANULADA`` band under the company
  identity, visible on screen and on paper;
* the badge stays the primary state and the prior modification stays as
  historical reference;
* the cancellation block states "Anulada el [date] por [actor]", read from
  ``AuditLog`` - never from ``Sale.updated_at`` - next to the reason and the
  note;
* a missing cancellation transition still renders the reason and the note,
  without inventing a date or an actor;
* the four receipt surfaces share the body and therefore tell the same story;
* an active receipt carries neither the band nor the cancellation block;
* the Receipt keeps its number and never gains a second document.

Everything is asserted through the rendered surfaces and the persisted rows,
not through ``_sale_transitions`` or template internals.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime
from typing import cast

import pytest

from apps.accounts.models import User
from apps.accounts.tests.factories import AdministratorFactory, VendorFactory
from apps.audit.models import AuditLog
from apps.sales.models import Receipt, Sale
from apps.sales.tests.audit_history import (
    delete_audit_rows,
    local_stamp,
    pin_audit_dates,
)
from apps.sales.tests.sale_setup import (
    cancel_with_reason,
    change_first_line_quantity,
    registered_sale_for,
)
from tests.receipts import (
    admin_detail_body,
    admin_receipt_page,
    created_receipt_body,
    print_only_receipt,
    vendor_receipt_body,
)

pytestmark = pytest.mark.django_db

#: Its own day: the Sale, its Receipt and ``updated_at`` all belong to the
#: current clock, so an assertion could not tell the audit trail from a
#: duplicated timestamp field without moving the cancellation row away.
CANCELLED_ON = datetime(2024, 11, 20, 16, 45, tzinfo=UTC)
DECOY_UPDATED_AT = datetime(2025, 12, 31, 8, 0, tzinfo=UTC)
CANCEL_NOTE = "Devolucion completa del pedido."
MODIFIED_ON = datetime(2024, 6, 1, 9, 0, tzinfo=UTC)


def _cancelled_sale(*, notes: str = CANCEL_NOTE) -> tuple[User, Sale]:
    """Cancel a Vendor's Sale through the service and return both rows."""
    vendor = cast(User, VendorFactory())
    sale = registered_sale_for(vendor)
    cancelled = cancel_with_reason(
        vendor,
        sale,
        Sale.CancellationReason.VENTA_DUPLICADA,
        notes=notes,
    )
    pin_audit_dates(cancelled, AuditLog.Action.SALE_CANCELLED, CANCELLED_ON)
    return vendor, cancelled


def _receipt_surfaces(vendor: User, admin: User, sale: Sale) -> dict[str, str]:
    """Return the four receipt surfaces, each with the shared body."""
    return {
        "vendor": vendor_receipt_body(vendor, sale),
        "created": created_receipt_body(vendor, sale),
        "admin_standalone": admin_receipt_page(admin, sale),
        "admin_print": print_only_receipt(admin_detail_body(admin, sale)),
    }


class TestTheCancelledBand:
    """A voided document must say so before anything else."""

    def test_a_cancelled_receipt_should_render_the_anulada_band(self) -> None:
        vendor, cancelled = _cancelled_sale()

        body = vendor_receipt_body(vendor, cancelled)

        assert re.search(r">\s*ANULADA\s*<", body)

    def test_the_band_should_sit_under_the_company_identity(self) -> None:
        """The band follows the identity block; it never replaces it."""
        vendor, cancelled = _cancelled_sale()

        body = vendor_receipt_body(vendor, cancelled)

        identity = body.index("data-receipt-identity")
        band = body.index("data-receipt-cancelled-band")
        lines = body.index("<table")
        assert identity < band < lines

    def test_the_band_should_reach_paper(self) -> None:
        """It is part of the receipt, not screen chrome."""
        vendor, cancelled = _cancelled_sale()

        body = vendor_receipt_body(vendor, cancelled)
        print_area = body.index('<div class="print-area')
        band = body.index("data-receipt-cancelled-band")
        band_tag = re.search(r"<div\b[^>]*data-receipt-cancelled-band[^>]*>", body)

        assert band > print_area
        assert band_tag is not None
        assert "no-print" not in band_tag.group(0)
        assert "hidden" not in band_tag.group(0)

    def test_an_active_receipt_should_render_no_band(self) -> None:
        vendor = cast(User, VendorFactory())
        sale = registered_sale_for(vendor)

        body = vendor_receipt_body(vendor, sale)

        assert "data-receipt-cancelled-band" not in body
        assert "data-receipt-cancellation" not in body

    def test_a_modified_receipt_should_render_no_band(self) -> None:
        """The band is the cancellation state, not a generic non-active state."""
        vendor = cast(User, VendorFactory())
        modified = change_first_line_quantity(vendor, registered_sale_for(vendor), 3)

        body = vendor_receipt_body(vendor, modified)

        assert "Venta modificada" in body
        assert "data-receipt-cancelled-band" not in body
        assert "data-receipt-cancellation" not in body


class TestTheCancellationFacts:
    """Date, actor, reason and note, all from their real source."""

    def test_the_block_should_state_when_and_by_whom(self) -> None:
        """The actor is the Administrator, not the Vendor printed on the Sale."""
        vendor = cast(User, VendorFactory())
        administrator = cast(User, AdministratorFactory())
        cancelled = cancel_with_reason(
            administrator,
            registered_sale_for(vendor),
            Sale.CancellationReason.VENTA_DUPLICADA,
            notes=CANCEL_NOTE,
        )
        pin_audit_dates(cancelled, AuditLog.Action.SALE_CANCELLED, CANCELLED_ON)

        body = vendor_receipt_body(vendor, cancelled)

        assert (
            f"Anulada el {local_stamp(CANCELLED_ON)} "
            f"por {administrator.get_full_name()}"
        ) in body

    def test_the_block_should_keep_the_reason_and_the_note(self) -> None:
        vendor, cancelled = _cancelled_sale()

        body = vendor_receipt_body(vendor, cancelled)

        assert cancelled.get_cancel_reason_display() in body
        assert CANCEL_NOTE in body

    def test_a_sale_without_a_note_should_not_render_an_empty_note_row(self) -> None:
        vendor, cancelled = _cancelled_sale(notes="")

        body = vendor_receipt_body(vendor, cancelled)
        block = body[body.index("data-receipt-cancellation") :]

        assert cancelled.get_cancel_reason_display() in block
        assert "Nota:" not in block

    def test_the_facts_should_come_from_audit_not_from_updated_at(self) -> None:
        """A duplicated cancellation column is exactly what the ticket forbids."""
        vendor, cancelled = _cancelled_sale()
        Sale.objects.filter(pk=cancelled.pk).update(updated_at=DECOY_UPDATED_AT)

        body = vendor_receipt_body(vendor, cancelled)

        assert f"Anulada el {local_stamp(CANCELLED_ON)}" in body
        assert local_stamp(DECOY_UPDATED_AT) not in body

    def test_a_missing_cancellation_transition_should_still_show_reason_and_note(
        self,
    ) -> None:
        """No trail row means no invented date or actor, not a broken document."""
        vendor, cancelled = _cancelled_sale()
        delete_audit_rows(cancelled)

        body = vendor_receipt_body(vendor, cancelled)
        block = body[body.index("data-receipt-cancellation") :]

        assert cancelled.get_cancel_reason_display() in block
        assert CANCEL_NOTE in block
        assert "Anulada el" not in block
        assert vendor.get_full_name() not in block


class TestThePrimaryState:
    """One state leads; the rest of the history stays readable."""

    def test_the_venta_anulada_badge_should_remain_the_primary_state(self) -> None:
        vendor, cancelled = _cancelled_sale()

        body = vendor_receipt_body(vendor, cancelled)

        badge = body.index("Venta anulada")
        band = body.index("data-receipt-cancelled-band")
        assert badge < band

    def test_a_prior_modification_should_stay_as_historical_reference(self) -> None:
        administrator = cast(User, AdministratorFactory())
        vendor = cast(User, VendorFactory())
        sale = registered_sale_for(vendor)
        modified = change_first_line_quantity(administrator, sale, 3)
        pin_audit_dates(modified, AuditLog.Action.SALE_MODIFIED, MODIFIED_ON)
        cancelled = cancel_with_reason(
            administrator,
            modified,
            Sale.CancellationReason.VENTA_DUPLICADA,
        )
        pin_audit_dates(cancelled, AuditLog.Action.SALE_CANCELLED, CANCELLED_ON)

        body = vendor_receipt_body(vendor, cancelled)

        assert "Modificada:" in body
        assert local_stamp(MODIFIED_ON) in body
        assert f"por {administrator.get_full_name()}" in body
        assert "Referencia hist" in body

    def test_cancelling_should_keep_the_same_receipt_and_number(self) -> None:
        """The band is not a new document, and no number is consumed twice."""
        vendor = cast(User, VendorFactory())
        sale = registered_sale_for(vendor)
        original = Receipt.objects.get(sale_id=sale.pk)
        cancelled = cancel_with_reason(
            vendor,
            sale,
            Sale.CancellationReason.VENTA_DUPLICADA,
            notes=CANCEL_NOTE,
        )

        current = Receipt.objects.get(sale_id=cancelled.pk)
        body = vendor_receipt_body(vendor, cancelled)

        assert Receipt.objects.filter(sale_id=cancelled.pk).count() == 1
        assert current.pk == original.pk
        assert current.number == original.number
        assert original.number in body
        assert "Comprobante de venta" in body


class TestEveryReceiptSurface:
    """One shared body means the four wrappers cannot disagree."""

    @pytest.mark.parametrize(
        "surface",
        ["vendor", "created", "admin_standalone", "admin_print"],
    )
    def test_a_cancelled_surface_should_show_band_badge_and_facts(
        self, surface: str
    ) -> None:
        vendor, cancelled = _cancelled_sale()
        admin = cast(User, AdministratorFactory())

        body = _receipt_surfaces(vendor, admin, cancelled)[surface]

        assert re.search(r">\s*ANULADA\s*<", body)
        assert "Venta anulada" in body
        assert f"Anulada el {local_stamp(CANCELLED_ON)}" in body
        assert cancelled.get_cancel_reason_display() in body
        assert CANCEL_NOTE in body
        assert cancelled.receipt.number in body

    def test_the_administrator_print_copy_should_keep_the_band_on_paper(self) -> None:
        _vendor, cancelled = _cancelled_sale()
        admin = cast(User, AdministratorFactory())
        body = admin_detail_body(admin, cancelled)
        printed = print_only_receipt(body)
        wrapper = re.search(r"<div\b[^>]*data-sale-detail-print[^>]*>", body)

        assert wrapper is not None
        assert "hidden print:block" in wrapper.group(0)
        assert re.search(r">\s*ANULADA\s*<", printed)
        assert f"Anulada el {local_stamp(CANCELLED_ON)}" in printed
