"""The Vendor-facing sale detail: receipt link, audit history, mobile lines.

Ticket 04 froze the identifying data on every sale surface; this module covers
what the Vendor actually needs when they open one of their own sales:

* a way to reach **the receipt**. It links to ``sales:receipt``, the Vendor's
  in-shell copy (BUG-045): the Application Shell keeps the mobile header and
  hamburger, and the receipt's own back link returns to this detail rather
  than the Administrator's ``/ventas/`` list. The receipt body is still the
  one shared partial, so "one Sale, one Receipt" holds even though the
  Administrator keeps a separate standalone wrapper.
* **"Modificada el ... por ..." / "Anulada el ... por ... Motivo: ..."**, read
  from ``AuditLog``. Not from new columns on ``Sale``: the trail already holds
  actor and timestamp for every transition and is append-only (ADR 0002), so
  a ``modified_at`` column would be a second source of truth free to diverge.
  The read is one query, not one per line.
* the cancellation note when the reason is ``otro``. The service *requires*
  that note precisely because a cancellation has to be explainable, and a
  screen that hides it defeats the requirement (BR-023).
* the lines as a mobile list rather than a table, with the total visible, and
  touch targets no smaller than 44px - PRD section 12 asks for one-handed use,
  and a 32px control is not tappable with a thumb.

What is deliberately **not** here: accessible names. Adding ``aria-label``,
``<label for>`` and ``sr-only`` across this surface would be half of a
transverse audit that belongs in its own ticket. This one only enlarges
controls that already exist.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime
from typing import ClassVar, cast

import pytest
from django.db import connection
from django.http import HttpResponseBase
from django.test import Client as HttpClient
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from apps.accounts.models import User
from apps.accounts.permissions import clear_user_permission
from apps.accounts.tests.factories import AdminFactory, VendorFactory
from apps.audit.models import AuditLog
from apps.customers.tests.factories import ClientFactory
from apps.pricing.models import PriceList, PriceListItem
from apps.pricing.services import add_pricelist_item, update_pricelist_item
from apps.products.tests.factories import ProductFactory
from apps.sales.exceptions import InvalidCancellationReasonError
from apps.sales.models import Sale
from apps.sales.services import register_sale
from apps.sales.templatetags.money import format_cop
from apps.sales.tests.audit_history import (
    delete_audit_rows,
    local_stamp,
    pin_audit_dates,
)
from apps.sales.tests.sale_setup import (
    cancel_with_reason,
    change_first_line_quantity,
)
from tests.markup import anchor_with_attribute
from tests.sessions import screen_markup, signed_in_as

pytestmark = pytest.mark.django_db

#: PRD section 12: a one-handed control needs a 44px target. Expressed as the
#: vertical padding each control must declare: Tailwind's ``py-4`` is 0.25rem
#: per step at a 16px root, so ``py-4`` is 16px a side, and 32px of padding plus
#: a text line clears 44px with room to spare.
MIN_TOUCH_PADDING_PX = 16

#: Days of their own, so an assertion about the trail's date cannot be
#: satisfied by the Sale's own ``created_at`` (which is "today").
MODIFIED_ON = datetime(2024, 3, 15, 14, 30, tzinfo=UTC)
CANCELLED_ON = datetime(2024, 7, 2, 9, 5, tzinfo=UTC)


def _vendor(
    email: str = "vendor-detail@example.com",
    *,
    revoked: tuple[str, ...] = (),
) -> User:
    """Return a Vendor, optionally stripped of catalog permissions.

    ``VendorFactory`` joins the ``Usuario general`` group, which is what a real
    Vendor holds and which includes ``sales.update_own`` and ``sales.cancel_own``.
    So a Vendor who may only read their sales is built by *revoking* those
    through the permission service - the explicit revoke that wins over the
    group grant (BR-010) - rather than by handing out fewer direct grants,
    which would not remove what the group already gives.

    The revoke needs an actor who holds ``users.permissions`` (the service
    refuses otherwise), so a superuser plays the Administrator who took the
    permission away.
    """
    vendor = cast(User, VendorFactory(email=email))
    if revoked:
        administrator = cast(User, AdminFactory())
        for codename in revoked:
            clear_user_permission(vendor, codename, actor=administrator)
    return vendor


def _detail(client: HttpClient, sale: Sale):
    """GET the Vendor's detail screen for ``sale``."""
    return client.get(reverse("sales:detail", args=[sale.pk]))


def _register(actor: User, *, lines: int = 1, quantity: int = 2) -> Sale:
    """Register a Sale with ``lines`` distinct products at a known price."""
    price_list = PriceList.objects.get(is_active=True, is_default=True)
    client_obj = ClientFactory(price_list=price_list, business_name="Tienda Don Jorge")
    items: list[dict[str, object]] = []
    for index in range(lines):
        product = ProductFactory(name=f"Papas Limón {index}")
        add_pricelist_item(price_list, product, 1500 + index)
        items.append({"product": product, "quantity": quantity})
    return register_sale(actor=actor, client=client_obj, items=items)


class TestReceiptLink:
    """A way to reach the receipt, and not a blank page when they click it."""

    def test_the_receipt_link_is_present(self) -> None:
        vendor = _vendor()
        sale = _register(vendor)

        body = screen_markup(_detail(signed_in_as(vendor), sale))

        assert "Ver comprobante" in body

    def test_the_receipt_link_points_at_the_vendor_receipt_route(self) -> None:
        """The Vendor gets the in-shell copy, never the Admin standalone one."""
        vendor = _vendor()
        sale = _register(vendor)

        body = screen_markup(_detail(signed_in_as(vendor), sale))

        assert reverse("sales:receipt", args=[sale.pk]) in body
        assert reverse("sales:admin_sale_receipt", args=[sale.pk]) not in body

    def test_the_receipt_link_keeps_the_shell_boost(self) -> None:
        """The receipt is in the shell, so boosted navigation is correct.

        BUG-045 moved the Vendor's receipt inside ``#main-content``: the link
        must not opt out of the shell's boost the way the Administrator's
        standalone document has to. Opting out here would turn the receipt
        into a full page nobody asked for and lose the shell's navigation.
        """
        vendor = _vendor()
        sale = _register(vendor)

        body = screen_markup(_detail(signed_in_as(vendor), sale))
        receipt_link = anchor_with_attribute(
            body, f'href="{reverse("sales:receipt", args=[sale.pk])}"'
        )

        assert 'hx-boost="false"' not in receipt_link

    def test_the_receipt_link_does_not_point_at_the_just_created_screen(self) -> None:
        """``sales:created`` means "you just made this", not "the receipt"."""
        vendor = _vendor()
        sale = _register(vendor)

        body = screen_markup(_detail(signed_in_as(vendor), sale))

        assert reverse("sales:created", args=[sale.pk]) not in body

    def test_the_receipt_actually_renders(self) -> None:
        """Follow the link: the document exists for the owning Vendor."""
        vendor = _vendor()
        sale = _register(vendor)

        response = signed_in_as(vendor).get(reverse("sales:receipt", args=[sale.pk]))

        assert response.status_code == 200
        assert sale.receipt.number in response.content.decode()

    def test_the_receipt_is_untouched_by_the_cancellation(self) -> None:
        """A voided sale still has a receipt: that is the audit trail."""
        vendor = _vendor()
        sale = _register(vendor)
        cancel_with_reason(vendor, sale, reason=Sale.CancellationReason.VENTA_DUPLICADA)

        response = signed_in_as(vendor).get(reverse("sales:receipt", args=[sale.pk]))

        assert response.status_code == 200


class TestActionSet:
    """Which actions each state offers."""

    def test_an_active_sale_offers_all_three_actions(self) -> None:
        vendor = _vendor()
        sale = _register(vendor)

        body = screen_markup(_detail(signed_in_as(vendor), sale))

        assert "Ver comprobante" in body
        assert reverse("sales:modify", args=[sale.pk]) in body
        assert "Anular venta" in body

    def test_a_modified_sale_still_offers_all_three(self) -> None:
        vendor = _vendor()
        sale = _register(vendor)
        change_first_line_quantity(vendor, sale, 5)

        body = screen_markup(_detail(signed_in_as(vendor), sale))

        assert "Ver comprobante" in body
        assert reverse("sales:modify", args=[sale.pk]) in body
        assert "Anular venta" in body

    def test_a_cancelled_sale_offers_only_the_receipt(self) -> None:
        """Cancelled is read-only everywhere (BR-023)."""
        vendor = _vendor()
        sale = _register(vendor)
        cancel_with_reason(vendor, sale, reason=Sale.CancellationReason.CLIENTE_RECHAZO)

        body = screen_markup(_detail(signed_in_as(vendor), sale))

        assert "Ver comprobante" in body
        assert reverse("sales:modify", args=[sale.pk]) not in body
        assert "Anular venta" not in body

    def test_a_cancelled_sale_keeps_the_read_only_notice(self) -> None:
        vendor = _vendor()
        sale = _register(vendor)
        cancel_with_reason(vendor, sale, reason=Sale.CancellationReason.CLIENTE_RECHAZO)

        body = screen_markup(_detail(signed_in_as(vendor), sale))

        assert "solo lectura" in body

    def test_a_view_only_vendor_is_offered_no_write_actions(self) -> None:
        """Gated on effective permissions, not merely hidden."""
        vendor = _vendor(revoked=("sales.update_own", "sales.cancel_own"))
        sale = _register(vendor)

        body = screen_markup(_detail(signed_in_as(vendor), sale))

        assert "Ver comprobante" in body
        assert reverse("sales:modify", args=[sale.pk]) not in body
        assert "Anular venta" not in body


class TestCancellationFeedback:
    """The Vendor's cancellation banner matches the Administrator's (UIX-120).

    Both sale details render the same shell message component in its transient
    variant: a success acknowledgement gains a close control and a four-second
    fade that pauses while it is read, and its icon, sentence and control share
    one vertical center so the close target never squeezes the text on a narrow
    phone. This suite drives the real cancellation POST and reads the banner on
    the page the Vendor lands on.
    """

    #: The success icon the shared component renders, as a path fragment: the
    #: acknowledgement must read as a success, not as info or a warning.
    SUCCESS_ICON_PATH = "M9 12.75 11.25 15 15 9.75"

    def _cancel_and_follow(self, vendor: User, sale: Sale) -> HttpResponseBase:
        """Cancel through the real route and return the followed detail page."""
        return signed_in_as(vendor).post(
            reverse("sales:cancel", args=[sale.pk]),
            {"reason": Sale.CancellationReason.VENTA_DUPLICADA},
            follow=True,
        )

    def test_cancelling_when_landing_back_should_show_the_transient_banner(
        self,
    ) -> None:
        """Success is closable, fades, and pauses while hovered or focused."""
        vendor = _vendor()
        sale = _register(vendor)

        response = self._cancel_and_follow(vendor, sale)
        body = screen_markup(response)

        assert response.redirect_chain[-1][0] == reverse("sales:detail", args=[sale.pk])
        assert body.count("La venta fue anulada.") == 1
        assert "data-messages" in body
        assert 'data-auto-dismiss="4000"' in body
        assert 'aria-label="Cerrar aviso"' in body
        assert 'role="status"' in body
        assert '@mouseenter="stop()"' in body
        assert '@focusin="stop()"' in body
        assert self.SUCCESS_ICON_PATH in body

    def test_banner_when_rendered_should_center_its_content_and_keep_the_target(
        self,
    ) -> None:
        """The close target stays 44px and the sentence keeps the free width."""
        vendor = _vendor()
        sale = _register(vendor)

        body = screen_markup(self._cancel_and_follow(vendor, sale))

        assert "mb-3 flex items-center gap-3 rounded border" in body
        assert "mb-3 flex items-start" not in body
        assert '<span class="shrink-0" aria-hidden="true">' in body
        assert '<p class="min-w-0 flex-1">La venta fue anulada.</p>' in body
        assert "h-11 w-11 shrink-0" in body

    def test_reopening_the_detail_when_consumed_should_not_repeat_the_banner(
        self,
    ) -> None:
        """The acknowledgement belongs to the redirect, not to the Sale."""
        vendor = _vendor()
        sale = _register(vendor)
        http = signed_in_as(vendor)

        http.post(
            reverse("sales:cancel", args=[sale.pk]),
            {"reason": Sale.CancellationReason.VENTA_DUPLICADA},
            follow=True,
        )
        body = screen_markup(http.get(reverse("sales:detail", args=[sale.pk])))

        assert "La venta fue anulada." not in body


class TestAuditHistory:
    """ "Modificada el ... por ..." / "Anulada el ... por ...", from AuditLog."""

    def test_a_modified_sale_shows_who_and_when(self) -> None:
        vendor = _vendor()
        sale = _register(vendor)
        modified = change_first_line_quantity(vendor, sale, 5)

        body = screen_markup(_detail(signed_in_as(vendor), modified))

        assert "Modificada el" in body
        assert "por" in body
        assert vendor.get_full_name() in body

    def test_a_modified_sale_shows_the_modification_date(self) -> None:
        vendor = _vendor()
        sale = _register(vendor)
        modified = change_first_line_quantity(vendor, sale, 5)
        pinned = pin_audit_dates(modified, AuditLog.Action.SALE_MODIFIED, MODIFIED_ON)

        body = screen_markup(_detail(signed_in_as(vendor), modified))

        # Pinned to a day of its own: reading ``sale.created_at`` (which is
        # today) instead of the trail would render a different date and fail.
        assert f"Modificada el {local_stamp(pinned)}" in body

    def test_an_active_sale_shows_no_modification_line(self) -> None:
        vendor = _vendor()
        sale = _register(vendor)

        body = screen_markup(_detail(signed_in_as(vendor), sale))

        assert "Modificada el" not in body

    def test_a_cancelled_sale_shows_who_when_and_why(self) -> None:
        vendor = _vendor()
        sale = _register(vendor)
        cancelled = cancel_with_reason(
            vendor, sale, reason=Sale.CancellationReason.VENTA_DUPLICADA
        )

        body = screen_markup(_detail(signed_in_as(vendor), cancelled))

        assert "Anulada el" in body
        assert vendor.get_full_name() in body
        assert cancelled.get_cancel_reason_display() in body

    def test_the_cancellation_date_comes_from_the_audit_trail(self) -> None:
        vendor = _vendor()
        sale = _register(vendor)
        cancelled = cancel_with_reason(
            vendor, sale, reason=Sale.CancellationReason.VENTA_DUPLICADA
        )
        pinned = pin_audit_dates(
            cancelled, AuditLog.Action.SALE_CANCELLED, CANCELLED_ON
        )

        body = screen_markup(_detail(signed_in_as(vendor), cancelled))

        assert f"Anulada el {local_stamp(pinned)}" in body

    def test_the_query_count_does_not_grow_with_the_line_count(self) -> None:
        """Ten lines must not mean ten audit queries.

        The history is one filtered query over the entity; a per-line loop
        would scale with the cart size for no reason. Comparing a one-line
        sale against a ten-line one pins the property directly, so the exact
        baseline can move without the test needing a rewrite.
        """
        counts: dict[int, int] = {}
        for line_count in (1, 10):
            vendor = _vendor(f"vendor-lines-{line_count}@example.com")
            sale = _register(vendor, lines=line_count)
            with CaptureQueriesContext(connection) as capture:
                _detail(signed_in_as(vendor), sale)
            counts[line_count] = len(capture.captured_queries)

        assert counts[10] - counts[1] == 0, f"queries grew with the lines: {counts}"

    def test_no_new_columns_were_added_to_the_sale(self) -> None:
        """The trail lives in AuditLog; Sale must not grow a second copy."""
        field_names = {field.name for field in Sale._meta.get_fields()}

        assert "modified_at" not in field_names
        assert "cancelled_at" not in field_names
        assert "cancelled_by" not in field_names


class TestCancellationNote:
    """The ``otro`` reason is only useful if the note is visible."""

    def test_the_note_is_shown_for_the_otro_reason(self) -> None:
        vendor = _vendor()
        sale = _register(vendor)
        cancelled = cancel_with_reason(
            vendor,
            sale,
            reason=Sale.CancellationReason.OTHER,
            notes="El cliente devolvio la mercancia el dia siguiente.",
        )

        body = screen_markup(_detail(signed_in_as(vendor), cancelled))

        assert cancelled.cancel_notes in body

    def test_the_note_is_absent_when_none_was_given(self) -> None:
        """The service stores notes for any reason, so the screen must not
        assume only ``otro`` carries one.

        ``cancel_sale`` records ``cancel_notes`` whenever notes are passed,
        with any reason; it only *requires* them for ``otro``. So this asserts
        the screen renders what the Sale actually holds, rather than gating on
        the reason - the old pairing would have hidden a note the Vendor
        legitimately typed.
        """
        vendor = _vendor()
        sale = _register(vendor)
        cancelled = cancel_with_reason(
            vendor, sale, reason=Sale.CancellationReason.VENTA_DUPLICADA
        )

        body = screen_markup(_detail(signed_in_as(vendor), cancelled))

        assert "Nota:" not in body

    def test_a_note_given_with_a_closed_list_reason_is_still_shown(self) -> None:
        """The Vendor typed it; hiding it would discard their own words."""
        vendor = _vendor()
        sale = _register(vendor)
        cancelled = cancel_with_reason(
            vendor,
            sale,
            reason=Sale.CancellationReason.VENTA_DUPLICADA,
            notes="La mercancia ya habia salido del deposito.",
        )

        body = screen_markup(_detail(signed_in_as(vendor), cancelled))

        assert cancelled.cancel_notes in body

    def test_the_reason_renders_without_an_audit_row(self) -> None:
        """The reason is a property of the Sale, not of its audit trail.

        Pinning the history rows to a different day is how the trail is made
        deterministic elsewhere; here the trail is removed outright, so a
        screen that hung the reason off the audit row would show nothing.
        """
        vendor = _vendor()
        sale = _register(vendor)
        cancelled = cancel_with_reason(
            vendor, sale, reason=Sale.CancellationReason.VENTA_DUPLICADA
        )
        delete_audit_rows(cancelled)

        body = screen_markup(_detail(signed_in_as(vendor), cancelled))

        assert cancelled.get_cancel_reason_display() in body

    def test_an_otro_cancellation_without_a_note_is_impossible(self) -> None:
        """BR-023: the service refuses, so the screen never has to hide one."""
        vendor = _vendor()
        sale = _register(vendor)

        with pytest.raises(InvalidCancellationReasonError):
            cancel_with_reason(vendor, sale, reason=Sale.CancellationReason.OTHER)


class TestMobileLinesAndPayment:
    """The lines are a list a thumb can read, and the money is visible."""

    def test_the_payment_method_is_shown(self) -> None:
        vendor = _vendor()
        sale = _register(vendor)

        body = screen_markup(_detail(signed_in_as(vendor), sale))

        assert "Forma de pago" in body
        assert sale.get_payment_method_display() in body

    def test_the_lines_render_as_a_list_not_a_table(self) -> None:
        """A four-column table on a 6" phone is horizontal scrolling."""
        vendor = _vendor()
        sale = _register(vendor, lines=4)

        body = screen_markup(_detail(signed_in_as(vendor), sale))

        assert "<table" not in body
        assert body.count("<li") >= 4

    def test_a_long_sale_still_renders_as_a_list(self) -> None:
        """The shape must hold with a realistic cart, not only with one line."""
        vendor = _vendor()
        sale = _register(vendor, lines=12)

        body = screen_markup(_detail(signed_in_as(vendor), sale))

        assert "<table" not in body
        assert body.count("<li") >= 12

    def test_each_line_shows_product_quantity_and_prices(self) -> None:
        vendor = _vendor()
        sale = _register(vendor)
        item = sale.items.first()

        assert item is not None
        body = screen_markup(_detail(signed_in_as(vendor), sale))

        assert item.product_name in body
        assert "$ 1.500" in body
        assert "$ 3.000" in body

    def test_the_total_matches_the_sum_of_subtotals(self) -> None:
        vendor = _vendor()
        sale = _register(vendor, lines=3, quantity=2)

        body = screen_markup(_detail(signed_in_as(vendor), sale))

        # sale.total is an int; the rendered total uses the shared money format.
        assert format_cop(sale.total) in body
        assert sale.total == sum(item.subtotal for item in sale.items.all())

    def test_the_line_prices_are_the_frozen_ones(self) -> None:
        """A later price-list change must not restate history."""
        vendor = _vendor()
        sale = _register(vendor)
        item = sale.items.first()
        assert item is not None
        update_pricelist_item(
            PriceListItem.objects.get(
                price_list=sale.client.price_list, product=item.product
            ),
            product=item.product,
            price=9999,
        )

        body = screen_markup(_detail(signed_in_as(vendor), sale))

        assert "$ 1.500" in body
        assert "$ 9.999" not in body


class TestTouchTargets:
    """Every interactive control on this surface is thumb-sized.

    Measured as the vertical padding each control declares. There is no browser
    in this suite, so a computed-height assertion would only be a guess; the
    padding class is the decision the author actually makes, and ``py-4`` (16px
    a side, 32px total) clears 44px together with any text line.
    """

    #: Only the classes actually used on this surface are listed. An
    #: unrecognised one fails the assertion instead of passing unnoticed.
    PADDING_PX: ClassVar[dict[str, int]] = {
        "py-1": 4,
        "py-2": 8,
        "py-3": 12,
        "py-4": 16,
        "py-5": 20,
    }

    def _controls(self, body: str) -> list[str]:
        """Return the attribute strings of the screen's anchors and buttons."""
        return re.findall(r"<(?:a|button)\b([^>]*)>", body)

    def _vertical_padding(self, attrs: str) -> int:
        """Return the vertical padding in pixels declared by ``attrs``."""
        matches = [value for name, value in self.PADDING_PX.items() if name in attrs]
        assert matches, f"no readable vertical padding: {attrs.strip()}"
        return max(matches)

    def _assert_tappable(self, attrs: str) -> None:
        """Assert one control is large enough to press with a thumb."""
        assert self._vertical_padding(attrs) >= MIN_TOUCH_PADDING_PX, attrs.strip()

    def _full_page(self) -> str:
        """Render the screen with every action on offer."""
        vendor = _vendor()
        sale = _register(vendor)
        return screen_markup(_detail(signed_in_as(vendor), sale))

    def test_the_screen_has_controls_to_measure(self) -> None:
        """A template that lost its actions must not pass a loop over nothing."""
        assert self._controls(self._full_page())

    def test_every_control_meets_the_minimum(self) -> None:
        too_small = [
            attrs.strip()
            for attrs in self._controls(self._full_page())
            if self._vertical_padding(attrs) < MIN_TOUCH_PADDING_PX
        ]

        assert too_small == []

    def test_the_receipt_link_is_tappable(self) -> None:
        vendor = _vendor()
        sale = _register(vendor)

        body = screen_markup(_detail(signed_in_as(vendor), sale))
        receipt_link = next(
            attrs
            for attrs in self._controls(body)
            if reverse("sales:receipt", args=[sale.pk]) in attrs
        )

        self._assert_tappable(receipt_link)

    def test_the_back_link_is_tappable(self) -> None:
        """Even a back link is pressed with a thumb, not a cursor."""
        vendor = _vendor()
        sale = _register(vendor)

        body = screen_markup(_detail(signed_in_as(vendor), sale))
        back = next(
            attrs
            for attrs in self._controls(body)
            if reverse("sales:my_sales") in attrs
        )

        self._assert_tappable(back)
