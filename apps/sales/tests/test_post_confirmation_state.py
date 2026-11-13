"""The receipt closes the sale flow without inheriting the draft (UIX-069).

Confirming a Sale used to travel through the shell's boosted navigation: htmx
followed the redirect and replaced only ``#main-content``, so the sidebar kept
the amber draft badge and the ``data-confirm-open`` guard rendered before the
Sale existed. Opening "Nueva venta" from that stale shell then offered to
discard a cart the server had already closed.

These tests pin the terminal-navigation contract instead: confirmation leaves
the shell for a full page, the receipt renders and consumes the confirmation
message, and every exit from the receipt is an independent navigation. ADR 0009
claims no browser-tested JavaScript, so the markup contract is asserted on the
forms and on the fully rendered receipt; behavior remains covered through the
HTTP boundary.
"""

from __future__ import annotations

import re

import pytest
from django.urls import reverse

from apps.pricing.models import PriceListItem
from apps.pricing.services import update_pricelist_item
from apps.sales.models import Sale, SaleConfirmationAttempt
from apps.sales.tests.armed_cart import ArmedSaleCart, arm_sale_cart
from apps.sales.views import LAST_CONFIRMED_SALE_KEY, SESSION_CART_KEY
from tests.markup import (
    anchor_with_nav_name,
    control_opening_tag,
    form_opening_tag,
    page_body,
)

pytestmark = [pytest.mark.django_db, pytest.mark.integration]

SUCCESS_MESSAGE = "Venta registrada correctamente."
BADGE_ID = "sidebar-draft-badge"


def _opening_tag(markup: str, element_id: str) -> str:
    """Return the opening tag of the element carrying ``element_id``."""
    pattern = rf"<[a-zA-Z][^>]*\bid=\"{re.escape(element_id)}\"[^>]*>"
    match = re.search(pattern, markup, re.DOTALL)
    assert match is not None, f"missing {element_id} in {markup[:120]!r}"
    return match.group(0)


def _created_markup(setup: ArmedSaleCart) -> str:
    """Return the receipt page after the one Sale was confirmed."""
    sale = Sale.objects.get()
    response = setup.http.get(reverse("sales:created", args=[sale.pk]))
    assert response.status_code == 200
    return response.content.decode()


class TestConfirmationLeavesTheShell:
    """The transaction closes on a full page, never on a partial shell swap."""

    def test_the_confirmation_should_open_a_terminal_dialog(self) -> None:
        """Confirming is a terminal navigation, reached through the dialog.

        The green control no longer posts by itself (UIX-071): it opens the
        shared confirmation dialog with the client, the item count and the
        total. The dialog's native form - the one that actually posts - opts
        out of the shell's boost and is marked terminal, which is what forces
        a full-page receipt and a clean history entry.
        """
        setup = arm_sale_cart()

        full_page = setup.http.get(reverse("sales:create")).content.decode()
        body = page_body(full_page)
        trigger = control_opening_tag(body, "Confirmar venta")

        assert "data-confirm-open" in trigger
        assert 'data-confirm-title="¿Confirmar esta venta?"' in trigger
        assert f"Cliente: {setup.business_name}" in trigger
        assert 'data-confirm-mode="form"' in trigger
        assert 'data-confirm-method="POST"' in trigger
        assert "data-confirm-terminal" in trigger
        assert f'data-confirm-url="{reverse("sales:confirm")}"' in trigger
        assert 'type="button"' in trigger

        dialog_form = re.search(
            r'<form\b[^>]*:action="url"[^>]*>', full_page, re.DOTALL
        )
        assert dialog_form is not None
        assert ':method="method"' in dialog_form.group(0)
        assert 'hx-boost="false"' in dialog_form.group(0)
        assert ':data-confirm-terminal="terminal' in dialog_form.group(0)

    def test_the_price_acceptance_confirmation_should_also_opt_out_of_boost(
        self,
    ) -> None:
        """Accepting changed prices is the same terminal confirmation.

        The difference block renders the one remaining literal form posting
        to ``sales:confirm`` with ``accept_prices=1``. Leaving it boosted
        would reintroduce the same partial swap - and the same stale sidebar -
        on the price-change path, so it declares the opt-out and joins the
        history-replacing terminal navigation.
        """
        setup = arm_sale_cart()
        item = PriceListItem.objects.get(
            price_list=setup.client_obj.price_list, product=setup.product
        )
        update_pricelist_item(item, product=setup.product, price=setup.price + 300)

        body = page_body(setup.http.get(reverse("sales:create")).content.decode())

        assert "Algunos precios cambiaron" in body
        confirmations = re.findall(
            rf'<form\b[^>]*\baction="{re.escape(reverse("sales:confirm"))}"[^>]*>',
            body,
            re.DOTALL,
        )
        assert len(confirmations) == 1
        assert 'hx-boost="false"' in confirmations[0]
        assert "data-confirm-terminal" in confirmations[0]

    def test_an_htmx_confirmation_should_still_be_sent_to_a_full_page(self) -> None:
        """A caller that arrives as htmx never swaps the receipt into a fragment.

        The rendered form opts out, but the response must not depend on that
        markup alone: an old tab (or any future trigger) still carries the
        shell's headers. ``HX-Redirect`` makes the browser perform the same
        full GET, so the closed-flow receipt cannot inherit a stale sidebar.
        """
        setup = arm_sale_cart()

        response = setup.http.post(reverse("sales:confirm"), HTTP_HX_REQUEST="true")

        sale = Sale.objects.get()
        assert response.status_code == 200
        assert response["HX-Redirect"] == reverse("sales:created", args=[sale.pk])


class TestReceiptFeedback:
    """The confirmation is announced on the receipt and consumed there."""

    def test_confirming_should_render_the_success_message_on_the_receipt(
        self,
    ) -> None:
        """The receipt owns the confirmation feedback, with a soft auto-close.

        The message is queued by the confirmation and consumed by the receipt
        template in the same response. It renders above the action row, so it
        is the first thing the Vendor reads after the transaction closes.
        """
        setup = arm_sale_cart()
        setup.confirm()

        body = page_body(_created_markup(setup))

        assert body.count(SUCCESS_MESSAGE) == 1
        assert body.index(SUCCESS_MESSAGE) < body.index("shell-nav-actions")
        assert 'data-auto-dismiss="4000"' in body
        assert 'aria-label="Cerrar aviso"' in body
        assert 'role="status"' in body

    def test_the_success_message_should_not_reappear_after_the_receipt(self) -> None:
        """Rendering the receipt consumes the flash for later screens.

        This is the other half of the delayed-message bug: a message left in
        the session surfaces on whatever page the Vendor opens next, where it
        no longer describes anything on screen.
        """
        setup = arm_sale_cart()
        setup.confirm()
        _created_markup(setup)

        next_page = page_body(
            setup.http.get(reverse("sales:my_sales")).content.decode()
        )

        assert SUCCESS_MESSAGE not in next_page

    def test_the_receipt_should_render_a_closed_sidebar(self) -> None:
        """The full page has no amber badge and no draft guard to trip over.

        This is the end state the full navigation exists to produce: the
        sidebar is re-rendered from the session after the cart was cleared, so
        "Nueva venta" is a clean link and no modal can offer a cart that no
        longer exists.
        """
        setup = arm_sale_cart()
        setup.confirm()

        page = _created_markup(setup)
        badge = _opening_tag(page, BADGE_ID)
        new_sale_link = anchor_with_nav_name(page, "sales:create")

        assert 'data-sale-cart-active="false"' in badge
        assert 'data-sale-cart-has-items="false"' in badge
        assert "hidden" in badge
        assert "data-confirm-open" not in new_sale_link
        assert ", venta en curso" not in new_sale_link


class TestReceiptExitsAreCleanNavigations:
    """Leaving the receipt is independent of the sale-registration flow."""

    def test_new_sale_should_leave_the_shell_for_a_full_navigation(self) -> None:
        """The primary exit is a native POST, so it lands on a clean `/registrar/`."""
        setup = arm_sale_cart()
        setup.confirm()

        body = page_body(_created_markup(setup))

        form = form_opening_tag(body, reverse("sales:new_sale"))
        assert 'method="post"' in form
        assert 'hx-boost="false"' in form

    def test_mis_ventas_is_not_offered_on_the_receipt(self) -> None:
        """The sidebar owns the history entry, not the receipt (UIX-070)."""
        setup = arm_sale_cart()
        setup.confirm()

        body = page_body(_created_markup(setup))

        assert "Ver en Mis ventas" not in body

    def test_the_print_action_should_remain_a_browser_call(self) -> None:
        """The terminal-flow change must not turn printing into a request."""
        setup = arm_sale_cart()
        setup.confirm()

        body = page_body(_created_markup(setup))

        printing = control_opening_tag(body, "Imprimir")
        assert 'onclick="window.print()"' in printing
        assert "border-gray-300" in printing

    def test_the_receipt_should_keep_its_recovery_clear_marker(self) -> None:
        """The full page still tells the shell to purge the local draft copy."""
        setup = arm_sale_cart()
        setup.confirm()

        page = page_body(_created_markup(setup))

        assert "data-sale-cart-recovery-clear" in page


class TestConfirmedSaleDoesNotBlockNavigation:
    """A confirmed sale is final: Inicio, Nueva venta and Mis ventas open now."""

    def test_inicio_should_open_without_a_recognition_step(self) -> None:
        """The hub never greets a finished sale with a blocking warning."""
        setup = arm_sale_cart()
        setup.confirm()

        response = setup.http.get(reverse("accounts:dashboard"))

        assert response.status_code == 200
        assert 'data-home-action="sales:create"' in page_body(response.content.decode())

    def test_nueva_venta_should_open_the_clean_client_step(self) -> None:
        """The registration screen opens its first step, with no false draft."""
        setup = arm_sale_cart()
        setup.confirm()

        response = setup.http.get(reverse("sales:create"))

        assert response.status_code == 200
        assert "Selecciona un cliente" in page_body(response.content.decode())

    def test_mis_ventas_should_open_without_a_redirect(self) -> None:
        """The history module is reachable immediately after the receipt."""
        setup = arm_sale_cart()
        setup.confirm()

        response = setup.http.get(reverse("sales:my_sales"))

        assert response.status_code == 200

    def test_new_sale_should_clear_the_leftovers_and_land_on_the_first_step(
        self,
    ) -> None:
        """The primary exit discards the closed sale's session remains."""
        setup = arm_sale_cart()
        setup.confirm()
        assert LAST_CONFIRMED_SALE_KEY in setup.session

        response = setup.http.post(reverse("sales:new_sale"))

        assert response.status_code == 302
        assert response["Location"] == reverse("sales:create")
        assert LAST_CONFIRMED_SALE_KEY not in setup.session
        assert SESSION_CART_KEY not in setup.session

    def test_the_recovery_screen_should_not_require_a_post(self) -> None:
        """The confirmed result is informational, not an acknowledgment gate."""
        setup = arm_sale_cart()
        setup.confirm()
        attempt = SaleConfirmationAttempt.objects.get()
        url = reverse("sales:resolve_confirmation", args=[attempt.pk])

        get_response = setup.http.get(url)
        post_response = setup.http.post(url)

        assert get_response.status_code == 200
        assert "Reconocer y continuar" not in page_body(get_response.content.decode())
        assert post_response.status_code == 405
