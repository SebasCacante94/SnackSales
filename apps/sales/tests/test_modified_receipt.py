"""The receipt of a modified (and possibly later cancelled) Sale (ticket 04).

A reprint of a modified Sale used to be indistinguishable from the original
document. This module pins the corrected contract:

* an active Sale's receipt carries no modification indication;
* a modified Sale's receipt keeps its number and issue date, says "Venta
  modificada" and shows the **latest** ``SALE_MODIFIED`` from AuditLog - date
  and author - never a duplicated field on the Sale;
* a Sale that was modified and then cancelled shows "Venta anulada" as the
  primary state and the modification as historical reference, because the
  audit query is not narrowed by the Sale's current status;
* neither operation issues a second Receipt or consumes another number;
* every receipt wrapper (the Vendor's in-shell copy, the Administrator's
  standalone document and the post-registration page) renders the same
  indication, inside its printable area.

Everything is asserted through the rendered receipt and the persisted rows,
not through ``_sale_transitions`` or template internals.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import cast

import pytest
from django.urls import reverse

from apps.accounts.models import User
from apps.accounts.tests.factories import AdministratorFactory, VendorFactory
from apps.audit.models import AuditLog
from apps.sales.models import Receipt, ReceiptSequence, Sale
from apps.sales.tests.audit_history import local_stamp, pin_audit_dates
from apps.sales.tests.sale_setup import (
    cancel_with_reason,
    change_first_line_quantity,
    registered_sale_for,
)
from tests.sessions import screen_markup, signed_in_as

pytestmark = pytest.mark.django_db

#: Days of their own: the Sale and its Receipt are both issued today, so an
#: assertion could not tell "read from the trail" from "read ``updated_at``"
#: without moving the audit rows away from the current clock.
FIRST_MODIFICATION_ON = datetime(2024, 1, 10, 9, 0, tzinfo=UTC)
MODIFIED_ON = datetime(2024, 3, 15, 14, 30, tzinfo=UTC)
CANCELLED_ON = datetime(2024, 7, 2, 9, 5, tzinfo=UTC)
DECOY_UPDATED_AT = datetime(2025, 12, 25, 8, 0, tzinfo=UTC)


def _receipt_markup(user: User, sale: Sale, *, admin_receipt: bool = False) -> str:
    """GET a receipt as ``user`` and return the rendered document.

    The default is the Vendor's in-shell copy (``sales:receipt``, BUG-045);
    ``admin_receipt=True`` reads the Administrator's standalone document. Both
    wrappers include the same ``receipt_body.html``, which is exactly what the
    Administrator test at the bottom pins.
    """
    url_name = "sales:admin_sale_receipt" if admin_receipt else "sales:receipt"
    response = signed_in_as(user).get(reverse(url_name, args=[sale.pk]))
    assert response.status_code == 200
    return response.content.decode()


def _created_markup(user: User, sale: Sale) -> str:
    """GET the post-registration receipt inside the Application Shell."""
    response = signed_in_as(user).get(reverse("sales:created", args=[sale.pk]))
    assert response.status_code == 200
    return screen_markup(response)


class TestActiveReceipt:
    """A Sale nobody modified must not look modified."""

    def test_an_active_receipt_should_show_no_modification_indication(self) -> None:
        vendor = cast(User, VendorFactory())
        sale = registered_sale_for(vendor)

        body = _receipt_markup(vendor, sale)

        assert "Venta modificada" not in body
        assert "Modificada:" not in body

    def test_an_active_receipt_should_show_the_registration_badge_on_the_created_page(
        self,
    ) -> None:
        """The post-registration page keeps its own badge while still active."""
        vendor = cast(User, VendorFactory())
        sale = registered_sale_for(vendor)

        body = _created_markup(vendor, sale)

        assert "Venta registrada" in body
        assert "Venta modificada" not in body


class TestModifiedReceipt:
    """The document must say it was modified, and by whom."""

    def test_a_modified_receipt_should_say_venta_modificada(self) -> None:
        vendor = cast(User, VendorFactory())
        sale = change_first_line_quantity(vendor, registered_sale_for(vendor), 3)

        body = _receipt_markup(vendor, sale)

        assert "Venta modificada" in body

    def test_a_modified_receipt_should_show_the_latest_modification_from_audit(
        self,
    ) -> None:
        """Date and author come from the trail, and the author is the actor.

        The modifier is an Administrator, deliberately not the Vendor shown on
        the receipt's own ``Vendedor:`` row - otherwise asserting the Vendor's
        name would pass even if the audit author were never rendered.
        """
        vendor = cast(User, VendorFactory())
        administrator = cast(User, AdministratorFactory())
        modified = change_first_line_quantity(
            administrator, registered_sale_for(vendor), 3
        )
        pinned = pin_audit_dates(modified, AuditLog.Action.SALE_MODIFIED, MODIFIED_ON)

        body = _receipt_markup(vendor, modified)

        assert "Modificada:" in body
        assert local_stamp(pinned) in body
        assert f"por {administrator.get_full_name()}" in body

    def test_the_second_modification_should_replace_the_first_reference(self) -> None:
        """Only the latest ``SALE_MODIFIED`` is displayed, not every one."""
        vendor = cast(User, VendorFactory())
        first = change_first_line_quantity(vendor, registered_sale_for(vendor), 3)
        pin_audit_dates(first, AuditLog.Action.SALE_MODIFIED, FIRST_MODIFICATION_ON)
        second = change_first_line_quantity(vendor, first, 4)
        latest = pin_audit_dates(
            second,
            AuditLog.Action.SALE_MODIFIED,
            MODIFIED_ON,
            after=FIRST_MODIFICATION_ON,
        )

        body = _receipt_markup(vendor, second)

        assert local_stamp(latest) in body
        assert local_stamp(FIRST_MODIFICATION_ON) not in body

    def test_the_reference_should_come_from_audit_not_from_updated_at(self) -> None:
        """A duplicated timestamp field is exactly what ticket 04 forbids."""
        vendor = cast(User, VendorFactory())
        modified = change_first_line_quantity(vendor, registered_sale_for(vendor), 3)
        pinned = pin_audit_dates(modified, AuditLog.Action.SALE_MODIFIED, MODIFIED_ON)
        Sale.objects.filter(pk=modified.pk).update(updated_at=DECOY_UPDATED_AT)

        body = _receipt_markup(vendor, modified)

        assert local_stamp(pinned) in body
        assert local_stamp(DECOY_UPDATED_AT) not in body

    def test_an_administrator_should_see_the_same_modified_receipt(self) -> None:
        """US 25: auditing a Sale must not depend on who registered it."""
        vendor = cast(User, VendorFactory())
        modified = change_first_line_quantity(vendor, registered_sale_for(vendor), 3)
        pinned = pin_audit_dates(modified, AuditLog.Action.SALE_MODIFIED, MODIFIED_ON)
        administrator = cast(User, AdministratorFactory())

        body = _receipt_markup(administrator, modified, admin_receipt=True)

        assert "Venta modificada" in body
        assert local_stamp(pinned) in body


class TestCancelledModifiedReceipt:
    """Cancellation is the primary state; the modification is history."""

    def _cancelled_modified(self, vendor: User, actor: User) -> tuple[Sale, datetime]:
        """Modify, cancel and date both events; return the Sale and the pin."""
        modified = change_first_line_quantity(actor, registered_sale_for(vendor), 3)
        pinned = pin_audit_dates(modified, AuditLog.Action.SALE_MODIFIED, MODIFIED_ON)
        cancelled = cancel_with_reason(
            actor, modified, Sale.CancellationReason.VENTA_DUPLICADA
        )
        pin_audit_dates(cancelled, AuditLog.Action.SALE_CANCELLED, CANCELLED_ON)
        return cancelled, pinned

    def test_a_cancelled_modified_receipt_should_show_cancellation_as_primary(
        self,
    ) -> None:
        """The receipt must not present a voided Sale as merely modified."""
        vendor = cast(User, VendorFactory())
        administrator = cast(User, AdministratorFactory())
        cancelled, _ = self._cancelled_modified(vendor, administrator)

        body = _receipt_markup(vendor, cancelled)

        assert "Venta anulada" in body
        assert "Venta modificada" not in body

    def test_a_cancelled_modified_receipt_should_keep_the_modification_history(
        self,
    ) -> None:
        """The audit query is not conditioned by the Sale's current status."""
        vendor = cast(User, VendorFactory())
        administrator = cast(User, AdministratorFactory())
        cancelled, pinned = self._cancelled_modified(vendor, administrator)

        body = _receipt_markup(vendor, cancelled)

        assert "Modificada:" in body
        assert local_stamp(pinned) in body
        assert f"por {administrator.get_full_name()}" in body
        assert "Referencia hist" in body

    def test_a_cancelled_receipt_should_show_the_cancellation_reason(self) -> None:
        """The existing cancellation detail survives the new indication."""
        vendor = cast(User, VendorFactory())
        administrator = cast(User, AdministratorFactory())
        cancelled, _ = self._cancelled_modified(vendor, administrator)

        body = _receipt_markup(vendor, cancelled)

        assert cancelled.get_cancel_reason_display() in body


class TestReceiptIdentity:
    """One document, one number, one issue date - whatever happened after."""

    def test_number_and_issue_date_should_survive_modification_and_cancellation(
        self,
    ) -> None:
        vendor = cast(User, VendorFactory())
        sale = registered_sale_for(vendor)
        original = Receipt.objects.get(sale_id=sale.pk)

        modified = change_first_line_quantity(vendor, sale, 3)
        cancel_with_reason(vendor, modified, Sale.CancellationReason.VENTA_DUPLICADA)

        current = Receipt.objects.get(sale_id=sale.pk)
        assert current.pk == original.pk
        assert current.number == original.number
        assert current.generated_at == original.generated_at

    def test_modification_and_cancellation_should_not_issue_a_second_receipt(
        self,
    ) -> None:
        """A modification is not a new commercial act for numbering."""
        vendor = cast(User, VendorFactory())
        sale = registered_sale_for(vendor)
        original = Receipt.objects.get(sale_id=sale.pk)

        modified = change_first_line_quantity(vendor, sale, 3)
        cancel_with_reason(vendor, modified, Sale.CancellationReason.VENTA_DUPLICADA)

        assert Receipt.objects.filter(sale_id=sale.pk).count() == 1
        assert Receipt.objects.get(sale_id=sale.pk).number == original.number
        assert ReceiptSequence.objects.get().last_number == 1

    def test_the_rendered_receipt_should_still_show_the_original_identity(
        self,
    ) -> None:
        vendor = cast(User, VendorFactory())
        sale = registered_sale_for(vendor)
        original = Receipt.objects.get(sale_id=sale.pk)
        modified = change_first_line_quantity(vendor, sale, 3)
        cancel_with_reason(vendor, modified, Sale.CancellationReason.VENTA_DUPLICADA)

        body = _receipt_markup(vendor, modified)

        assert original.number in body
        assert local_stamp(original.generated_at) in body

    def test_the_receipt_should_not_gain_a_version_or_modified_fields(self) -> None:
        """No versioned receipt and no duplicated modification columns."""
        field_names = {field.name for field in Receipt._meta.get_fields()}

        assert "version" not in field_names
        assert "modified_at" not in field_names
        assert "original_receipt" not in field_names


class TestBothReceiptSurfaces:
    """The Vendor's copy and the standalone document tell the same story."""

    def test_the_created_page_should_show_the_modification_indication(self) -> None:
        vendor = cast(User, VendorFactory())
        modified = change_first_line_quantity(vendor, registered_sale_for(vendor), 3)
        pinned = pin_audit_dates(modified, AuditLog.Action.SALE_MODIFIED, MODIFIED_ON)

        body = _created_markup(vendor, modified)

        assert "Venta modificada" in body
        assert "Venta registrada" not in body
        assert "Modificada:" in body
        assert local_stamp(pinned) in body

    def test_the_created_page_should_not_claim_a_cancelled_sale_is_registered(
        self,
    ) -> None:
        """Opening the receipt again after cancellation must not lie."""
        vendor = cast(User, VendorFactory())
        sale = registered_sale_for(vendor)
        cancelled = cancel_with_reason(
            vendor, sale, Sale.CancellationReason.VENTA_DUPLICADA
        )

        body = _created_markup(vendor, cancelled)

        assert "Venta anulada" in body
        assert "Venta registrada" not in body


class TestPrintLegibility:
    """The indication must reach paper, not only the screen chrome."""

    def test_the_modification_indication_should_sit_inside_the_printable_area(
        self,
    ) -> None:
        vendor = cast(User, VendorFactory())
        modified = change_first_line_quantity(vendor, registered_sale_for(vendor), 3)
        pin_audit_dates(modified, AuditLog.Action.SALE_MODIFIED, MODIFIED_ON)

        body = _receipt_markup(vendor, modified)

        opening = body.index('<div class="print-area')
        printable = body[opening : body.index("</main>")]
        assert "Venta modificada" in printable
        assert "Modificada:" in printable
        assert "@media print" in body
