"""The pre-confirmation dialog and the clean close of the sale flow (UIX-071).

The green ``Confirmar venta`` control no longer posts the transaction on the
first tap. It opens the shared confirmation dialog with a compact summary -
client, item count and total - so an accidental touch on a phone cannot
register a Sale, and the Vendor gets one last chance to go back to the order.
Confirming inside the dialog is the terminal decision: the server registers
the Sale, clears the cart and the local recovery copy, and the browser loads
the receipt in place of ``/registrar/`` in its history, so Back cannot return
to the order that was just invoiced.

Everything here is exercised through the HTTP boundary and the rendered
markup. The browser-only half (the fetch and ``location.replace`` call) is
pinned as wiring only, consistent with ADR 0009's no-browser-tests rule; the
server contract it depends on - ``HX-Redirect`` for every outcome, with the
message still queued for the destination GET - is asserted directly.
"""

from __future__ import annotations

from typing import cast

import pytest
from django.urls import reverse

from apps.accounts.models import User
from apps.accounts.tests.factories import VendorFactory
from apps.pricing.models import PriceListItem
from apps.pricing.services import add_pricelist_item, update_pricelist_item
from apps.products.tests.factories import ProductFactory
from apps.sales.models import Sale
from apps.sales.tests.armed_cart import arm_sale_cart, with_foreign_cart
from tests.markup import control_opening_tag, form_opening_tag, page_body

pytestmark = [pytest.mark.django_db, pytest.mark.integration]

CONFIRM_LABEL = "Confirmar venta"
DIALOG_TITLE = "¿Confirmar esta venta?"
SUPPORT_NOTE = (
    "Se registrará el comprobante y se descontarán las unidades del inventario."
)
SUCCESS_MESSAGE = "Venta registrada correctamente."


def _bar(markup: str) -> str:
    """Return the persistent bottom bar, excluding the order sheet."""
    start = markup.index('id="cart-bar"')
    end = markup.index('id="cart-sheet"')
    return markup[start:end]


class TestTheDialogSummarizesTheOrder:
    """The trigger carries the exact state the Vendor is about to confirm."""

    def test_the_green_control_should_open_the_dialog_with_the_summary(self) -> None:
        """Tapping opens the dialog; it does not send the confirmation.

        The values are server-rendered on the trigger and refreshed with every
        cart mutation (the bar is an out-of-band swap), so the dialog can
        never summarize a total the screen does not show.
        """
        setup = arm_sale_cart(units=2)

        body = page_body(setup.http.get(reverse("sales:create")).content.decode())
        trigger = control_opening_tag(body, CONFIRM_LABEL)

        assert "data-confirm-open" in trigger
        assert 'type="button"' in trigger
        assert f'data-confirm-title="{DIALOG_TITLE}"' in trigger
        assert f"Cliente: {setup.business_name}" in trigger
        assert "1 producto · Total: $ 3.000" in trigger
        assert SUPPORT_NOTE in trigger
        assert 'data-confirm-label="Confirmar y emitir"' in trigger
        assert 'data-confirm-cancel="Seguir editando"' in trigger
        assert f'data-confirm-url="{reverse("sales:confirm")}"' in trigger
        assert 'data-confirm-mode="form"' in trigger
        assert "data-confirm-guard-submit" in trigger
        assert "data-confirm-terminal" in trigger

    def test_the_bar_should_contain_no_confirmation_form(self) -> None:
        """The only real submit lives in the dialog (UIX-071)."""
        setup = arm_sale_cart()

        body = page_body(setup.http.get(reverse("sales:create")).content.decode())

        assert "<form" not in _bar(body)

    def test_the_summary_should_count_every_product_in_the_order(self) -> None:
        """The count matches the bar's own "N productos" figure."""
        setup = arm_sale_cart()
        second = ProductFactory(name="Papas BBQ")
        add_pricelist_item(setup.client_obj.price_list, second, 500)
        setup.http.post(
            reverse("sales:add_item"),
            {"product": str(second.pk), "quantity": "1"},
        )

        body = page_body(setup.http.get(reverse("sales:create")).content.decode())

        assert "2 productos · Total: $ 3.500" in control_opening_tag(
            body, CONFIRM_LABEL
        )

    def test_a_blocked_cart_should_never_open_the_dialog(self) -> None:
        """No lines means no summary to confirm, so the trigger starts dead."""
        setup = arm_sale_cart()
        setup.http.post(reverse("sales:remove_item", args=[setup.product.pk]))

        body = page_body(setup.http.get(reverse("sales:create")).content.decode())
        trigger = control_opening_tag(body, CONFIRM_LABEL)

        assert 'x-data="{ blocked: true }"' in trigger
        assert ':disabled="blocked"' in trigger


class TestTheTerminalSubmissionReplacesHistory:
    """The dialog's POST ends in a full page and a history replacement."""

    def test_the_sale_page_should_ship_the_terminal_submit_wiring(self) -> None:
        """The wiring is progressive enhancement over the native form.

        The script sends the POST with the htmx header, reads the
        ``HX-Redirect`` the server produces for every outcome, and navigates
        with ``location.replace`` so the receipt takes the cart's place. With
        JavaScript off the form still posts natively.
        """
        setup = arm_sale_cart()

        page = setup.http.get(reverse("sales:create")).content.decode()

        assert "form[data-confirm-terminal]" in page
        assert 'headers: { "HX-Request": "true" }' in page
        assert 'response.headers.get("HX-Redirect")' in page
        assert "window.location.replace(target)" in page
        assert "form.submit()" in page

    def test_the_wiring_should_travel_with_the_cart_fragment(self) -> None:
        """A quantity edit must not drop the behavior from the swapped region."""
        setup = arm_sale_cart()

        response = setup.http.post(
            reverse("sales:add_item"),
            {"product": str(setup.product.pk), "quantity": "3"},
            HTTP_HX_REQUEST="true",
        )

        assert "form[data-confirm-terminal]" in response.content.decode()

    def test_the_acceptance_form_should_join_the_same_navigation(self) -> None:
        """Accepting changed prices is the other terminal confirmation."""
        setup = arm_sale_cart()
        item = PriceListItem.objects.get(
            price_list=setup.client_obj.price_list, product=setup.product
        )
        update_pricelist_item(item, product=setup.product, price=setup.price + 300)

        body = page_body(setup.http.get(reverse("sales:create")).content.decode())
        acceptance = form_opening_tag(body, reverse("sales:confirm"))

        assert "data-confirm-terminal" in acceptance
        assert "Registrar con estos precios" in body


class TestEveryHtmxOutcomeIsAFullPageDestination:
    """The fetch-driven navigation never swaps a fragment for a page."""

    def test_a_successful_confirmation_should_queue_its_message_for_the_get(
        self,
    ) -> None:
        """The header response renders nothing, so the flash survives.

        This is why the terminal script asks for ``HX-Redirect`` instead of
        following a 302 with fetch: following would consume the message in a
        document the browser never shows.
        """
        setup = arm_sale_cart()

        response = setup.http.post(reverse("sales:confirm"), HTTP_HX_REQUEST="true")

        assert response.status_code == 200
        receipt_url = response["HX-Redirect"]
        Sale.objects.get()
        receipt = setup.http.get(receipt_url)
        body = page_body(receipt.content.decode())

        assert receipt.status_code == 200
        assert SUCCESS_MESSAGE in body

    def test_a_rejected_confirmation_should_also_answer_with_a_destination(
        self,
    ) -> None:
        """A domain refusal is a full-page destination, never a fragment."""
        setup = arm_sale_cart()
        setup.http.post(reverse("sales:remove_item", args=[setup.product.pk]))

        response = setup.http.post(reverse("sales:confirm"), HTTP_HX_REQUEST="true")

        assert response.status_code == 200
        assert response["HX-Redirect"] == reverse("sales:create")
        destination = setup.http.get(response["HX-Redirect"])
        assert "Agrega al menos un producto a la venta." in destination.content.decode()

    def test_accepting_changed_prices_should_also_answer_with_a_destination(
        self,
    ) -> None:
        """The other terminal form gets the same full-page contract."""
        setup = arm_sale_cart()
        item = PriceListItem.objects.get(
            price_list=setup.client_obj.price_list, product=setup.product
        )
        update_pricelist_item(item, product=setup.product, price=setup.price + 300)
        setup.confirm()

        response = setup.http.post(
            reverse("sales:confirm"),
            {"accept_prices": "1"},
            HTTP_HX_REQUEST="true",
        )

        sale = Sale.objects.get()
        assert response.status_code == 200
        assert response["HX-Redirect"] == reverse("sales:created", args=[sale.pk])

    def test_a_foreign_cart_should_leave_for_a_full_page(self) -> None:
        """The ownership refusal is terminal too, and keeps its notice."""
        setup = arm_sale_cart()
        theirs = with_foreign_cart(cast(User, VendorFactory()), setup)

        response = theirs.post(reverse("sales:confirm"), HTTP_HX_REQUEST="true")

        assert response.status_code == 200
        assert response["HX-Redirect"] == reverse("sales:create")
        page = theirs.get(response["HX-Redirect"]).content.decode()
        assert "no es tuyo" in page
