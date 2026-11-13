"""Confirmation-time price re-validation with inline reconfirmation (ticket 06).

The Vendor quotes a price, arms the cart, and taps Confirm. If the price
changed in between, the sale must not register at an amount the Vendor never
agreed to charge. The comparison is made on the server against the prices the
domain resolves - the view never re-implements pricing and never trusts an
amount arriving from the browser - and the cart carries an *accepted price*
per product as the presentation reference it compares against.

The reference is advanced to the shown price in exactly two situations: a
cart render that shows no difference, and the explicit accept. It is never
advanced by the confirmation comparison, by a render that presents a
difference, nor by an accept whose presented prices no longer hold. That
distinction is what keeps "what I saw" honest, so it is asserted here as
session state rather than only through the rendered screen.

Everything is asserted through the Vendor sales views with the Django test
client - status, redirects, rendered content, session state and database
state - never through an internal helper.
"""

from __future__ import annotations

import re
from typing import cast

import pytest
from django.urls import reverse

from apps.customers.services import deactivate_client
from apps.customers.tests.factories import ClientFactory
from apps.pricing.exceptions import UnresolvablePriceError
from apps.pricing.models import PriceListItem
from apps.pricing.services import add_pricelist_item, update_pricelist_item
from apps.pricing.tests.factories import default_price_list
from apps.products.models import Product
from apps.products.tests.factories import ProductFactory
from apps.sales.models import Sale
from apps.sales.tests.armed_cart import DEFAULT_UNIT_PRICE, ArmedSaleCart, arm_sale_cart
from apps.sales.views import SESSION_CART_KEY
from tests.markup import control_opening_tag
from tests.sessions import screen_markup

pytestmark = pytest.mark.django_db

#: The wording the difference block opens with. Pinned so a reworded template
#: cannot silently drop the only thing that tells the Vendor why the sale did
#: not register.
DIFF_HEADING = "Algunos precios cambiaron"

#: The wording of the one explicit action that accepts and registers.
ACCEPT_LABEL = "Registrar con estos precios"

#: The regular price paid by the fixture cart, and the amounts the tests
#: move it through - the fixture's own default, so the price the tests
#: change and the price the cart carries cannot drift apart.
ORIGINAL_PRICE = DEFAULT_UNIT_PRICE
FIRST_RAISE = 1800
SECOND_RAISE = 2000

#: The amount the second carted Product is moved to when a test needs more
#: than one changed line at once.
OTHER_RAISE = 2800


def _reprice(setup: ArmedSaleCart, product: Product, price: int) -> None:
    """Move ``product``'s price in the client's list, as an Administrator would.

    Through the pricing service rather than a queryset write, so the test
    exercises the same path the real edit takes - the resolution the
    confirmation compares against is the one this call changes.
    """
    item = PriceListItem.objects.get(
        price_list=setup.client_obj.price_list, product=product
    )
    update_pricelist_item(item, product=product, price=price)


def _cart_product(
    setup: ArmedSaleCart, name: str, price: int, quantity: int = 1
) -> Product:
    """Add one more priced Product to the in-progress cart."""
    product = cast(Product, ProductFactory(name=name))
    add_pricelist_item(setup.client_obj.price_list, product, price)
    setup.http.post(
        reverse("sales:add_item"),
        {"product": str(product.pk), "quantity": str(quantity)},
    )
    return product


def _stored_reference(setup: ArmedSaleCart) -> dict[str, int]:
    """Return the cart's accepted-price reference as the session holds it."""
    return dict(setup.http.session[SESSION_CART_KEY]["accepted_prices"])


def _money(amount: int) -> str:
    """Format whole COP the way the screen renders it (``$ 1.500``).

    One definition for every amount this module asserts on: the ``money``
    filter's thousands separator is a presentation rule, and re-deriving it
    per assertion is how a test ends up asserting a format of its own.
    """
    return f"$ {amount:,}".replace(",", ".")


def _guard_blocked_flag(markup: str, label: str) -> str:
    """Return the double-submit guard's ``blocked`` flag for one control.

    The price-acceptance control is guarded by an Alpine component on its own
    form (ticket 07), and the screen's own rule - an empty cart, an
    unavailable line, a pending difference - is carried into that component
    as its ``blocked`` argument, because the ``:disabled`` binding would
    otherwise initialize the button back to enabled. So the flag is what
    decides whether the control starts out dead; a substring test on
    ``disabled`` would match the binding on every button and prove nothing.
    """
    match = re.search(
        rf'x-data="confirmSubmitGuard\((?:(true|false))?\)"(?:(?!<form).)*'
        rf"<button[^>]*>\s*{re.escape(label)}",
        markup,
        re.DOTALL,
    )
    assert match is not None, f"no guarded submit button labelled {label!r}"
    return match.group(1) or "false"


class TestConfirmationWithoutPriceChange:
    """An unchanged cart confirms exactly as it did before this ticket."""

    def test_a_cart_with_unchanged_prices_registers_normally(self) -> None:
        """No difference: the sale registers, at the prices already seen.

        Pinned against the guard it rides along with - the re-validation must
        be invisible to the ordinary flow, right down to the totals and to the
        cart being retired with its idempotency key.
        """
        setup = arm_sale_cart()

        response = setup.confirm()

        assert response.status_code == 302
        sale = Sale.objects.get()
        assert sale.total == 2 * ORIGINAL_PRICE
        assert sale.items.get().unit_price == ORIGINAL_PRICE
        assert SESSION_CART_KEY not in setup.http.session

    def test_the_create_page_offers_no_difference_block(self) -> None:
        """A cart at parity renders the plain workspace, nothing added."""
        setup = arm_sale_cart()

        page = setup.http.get(reverse("sales:create"))

        body = screen_markup(page)
        assert DIFF_HEADING not in body
        assert ACCEPT_LABEL not in body


class TestPriceDifferenceBlocksConfirmation:
    """A price that moved since it was last seen stops the confirmation."""

    def test_a_changed_price_blocks_the_confirmation_and_shows_the_diff(
        self,
    ) -> None:
        """The sale is not registered and the screen shows previous -> new.

        The comparison is the domain's own resolution, so the amounts shown
        are the ones the sale would have used - not a figure the browser
        supplied - and the updated total is the sum the new prices produce.
        """
        setup = arm_sale_cart()
        _reprice(setup, setup.product, FIRST_RAISE)

        response = setup.confirm()

        assert response.status_code == 302
        assert not Sale.objects.exists()
        body = screen_markup(setup.http.get(response["Location"]))
        assert DIFF_HEADING in body
        assert "Papas Limón" in body
        assert _money(ORIGINAL_PRICE) in body
        assert _money(FIRST_RAISE) in body
        assert "Total actualizado" in body
        assert _money(2 * FIRST_RAISE) in body

    def test_every_changed_price_is_listed(self) -> None:
        """Several changes at once are all presented, not just the first.

        A partial list would be worse than none: the Vendor would accept a
        diff that does not describe the whole sale.
        """
        setup = arm_sale_cart()
        other = _cart_product(setup, "Gaseosa Personal", 2500)
        _reprice(setup, setup.product, FIRST_RAISE)
        _reprice(setup, other, OTHER_RAISE)

        setup.confirm()

        assert not Sale.objects.exists()
        body = screen_markup(setup.http.get(reverse("sales:create")))
        assert "Papas Limón" in body
        assert "Gaseosa Personal" in body
        assert _money(OTHER_RAISE) in body

    def test_a_plain_confirmation_stays_blocked_after_the_difference(self) -> None:
        """Tapping Confirm again never slips the sale through unaccepted.

        The explicit accept is the only way past a difference, so the plain
        confirmation must keep refusing it however many times it is sent.
        """
        setup = arm_sale_cart()
        _reprice(setup, setup.product, FIRST_RAISE)
        setup.confirm()

        response = setup.confirm()

        assert response.status_code == 302
        assert not Sale.objects.exists()

    def test_not_accepting_the_change_registers_nothing(self) -> None:
        """Declining is doing nothing: the cart survives, no sale appears.

        The Vendor must be able to walk away from the screen and come back to
        the same decision, so the cart - and with it the idempotency key -
        outlives the refusal.
        """
        setup = arm_sale_cart()
        _reprice(setup, setup.product, FIRST_RAISE)
        setup.confirm()

        setup.http.get(reverse("sales:create"))

        assert not Sale.objects.exists()
        assert SESSION_CART_KEY in setup.http.session


class TestExplicitPriceAcceptance:
    """The explicit accept adopts the shown prices and registers in one step."""

    def test_accepting_registers_with_current_prices_and_the_same_key(self) -> None:
        """One action registers at the new prices under the original key.

        The key is what makes the reconfirmation a legitimate retry rather
        than a second sale: it lives in the untouched cart, so the accept
        reuses it and the service's idempotency still holds (BR-020).
        """
        setup = arm_sale_cart()
        idempotency_key = setup.http.session[SESSION_CART_KEY]["idempotency_key"]
        _reprice(setup, setup.product, FIRST_RAISE)
        setup.confirm()
        assert not Sale.objects.exists()

        response = setup.confirm(accept_prices="1")

        assert response.status_code == 302
        sale = Sale.objects.get()
        assert sale.total == 2 * FIRST_RAISE
        assert sale.items.get().unit_price == FIRST_RAISE
        assert sale.idempotency_key == idempotency_key
        assert SESSION_CART_KEY not in setup.http.session

    def test_accepting_a_cart_without_a_difference_still_registers(self) -> None:
        """An acceptance with nothing to accept is just a confirmation.

        A stale page or a replayed POST must not turn into a dead end: with
        no difference the accepted reference already equals the current
        price, so there is nothing to adopt and the sale registers normally.
        """
        setup = arm_sale_cart()

        response = setup.confirm(accept_prices="1")

        assert response.status_code == 302
        assert Sale.objects.get().total == 2 * ORIGINAL_PRICE

    def test_accepting_does_not_bypass_a_deactivated_client(self) -> None:
        """The client-active rule is re-checked after the acceptance.

        Accepting prices is consent to a price, not a waiver of anything
        else: the sale still goes through ``register_sale``, which re-validates
        the Client and refuses it (ticket 06 US 45).
        """
        setup = arm_sale_cart()
        _reprice(setup, setup.product, FIRST_RAISE)
        setup.confirm()
        deactivate_client(setup.client_obj)

        response = setup.confirm(accept_prices="1")

        assert response.status_code == 302
        assert not Sale.objects.exists()
        messages = setup.http.get(response["Location"]).context["messages"]
        assert "desactivado" in " ".join(m.message for m in messages)

    def test_accepting_does_not_bypass_an_unavailable_product(self) -> None:
        """A line that lost its price still blocks the acceptance.

        The unavailable check runs before the acceptance is even considered,
        so a difference elsewhere cannot be used to sneak an unsellable line
        into the registered sale.
        """
        setup = arm_sale_cart()
        other = _cart_product(setup, "Gaseosa Personal", 2500)
        _reprice(setup, setup.product, FIRST_RAISE)
        setup.confirm()
        PriceListItem.objects.filter(
            price_list=setup.client_obj.price_list, product=other
        ).delete()

        response = setup.confirm(accept_prices="1")

        assert response.status_code == 302
        assert not Sale.objects.exists()
        body = screen_markup(setup.http.get(response["Location"]))
        assert "Gaseosa Personal" in body
        assert "quitarse de la venta" in body

    def test_a_price_moved_again_between_the_diff_and_the_accept(self) -> None:
        """A second change is detected instead of being registered unseen.

        The accept consents to the prices on screen, so it is validated
        against them: when the price moves again in the meantime the system
        re-asks rather than registering an amount nobody agreed to.
        """
        setup = arm_sale_cart()
        _reprice(setup, setup.product, FIRST_RAISE)
        setup.confirm()
        _reprice(setup, setup.product, SECOND_RAISE)

        response = setup.confirm(accept_prices="1")

        assert response.status_code == 302
        assert not Sale.objects.exists()
        assert _money(SECOND_RAISE) in screen_markup(
            setup.http.get(response["Location"])
        )

        retried = setup.confirm(accept_prices="1")

        assert retried.status_code == 302
        sale = Sale.objects.get()
        assert sale.total == 2 * SECOND_RAISE
        assert sale.items.get().unit_price == SECOND_RAISE


class TestAcceptedPriceReference:
    """When the accepted-price reference is - and is not - updated."""

    def test_a_cart_render_stamps_the_reference_of_a_new_line(self) -> None:
        """A line just carted records the price the Vendor was shown.

        This stamp is the whole basis of the comparison: without it a line
        would have no reference to differ from and the first change would go
        unreported.
        """
        setup = arm_sale_cart()

        assert _stored_reference(setup) == {str(setup.product.pk): ORIGINAL_PRICE}

    def test_a_cart_render_does_not_erase_an_unpresented_difference(self) -> None:
        """Editing the cart cannot launder a price the Vendor never accepted.

        The reference is not advanced while a line differs, so the ordinary
        interactions that happen between arming the cart and confirming leave
        the difference standing - and it is presented right there in the
        fragment the Vendor is looking at.
        """
        setup = arm_sale_cart()
        _reprice(setup, setup.product, FIRST_RAISE)

        fragment = setup.http.post(
            reverse("sales:add_item"),
            {"product": str(setup.product.pk), "quantity": "3", "seq": "1"},
            HTTP_HX_REQUEST="true",
        )

        assert DIFF_HEADING in fragment.content.decode()
        assert _stored_reference(setup) == {str(setup.product.pk): ORIGINAL_PRICE}
        assert setup.confirm().status_code == 302
        assert not Sale.objects.exists()

    def test_the_diff_render_does_not_advance_the_accepted_reference(self) -> None:
        """Presenting a difference preserves the previous price until decided.

        The screen also records the prices it just showed, which is what lets
        a later accept tell "still the same" from "moved again" (ticket 06 US 47).
        """
        setup = arm_sale_cart()
        _reprice(setup, setup.product, FIRST_RAISE)

        setup.confirm()

        cart = setup.http.session[SESSION_CART_KEY]
        assert cart["accepted_prices"] == {str(setup.product.pk): ORIGINAL_PRICE}
        assert cart["presented_prices"] == {str(setup.product.pk): FIRST_RAISE}

    def test_a_registration_failing_after_the_accept_keeps_its_prices(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The reference moves on the acceptance itself, not on success.

        A successful registration retires the cart, which hides when the
        adoption happened - so the ordering is pinned by failing
        ``register_sale`` just after the acceptance. The cart comes back with
        the accepted prices already adopted (and the snapshot gone), which is
        what spares the Vendor accepting the very same prices a second time
        when the sale could not be registered for an unrelated reason.
        """
        setup = arm_sale_cart()
        _reprice(setup, setup.product, FIRST_RAISE)
        setup.confirm()

        def _refuse_registration(**_kwargs: object) -> Sale:
            raise UnresolvablePriceError("Papas Limón", "Tienda Doña Rosa")

        monkeypatch.setattr("apps.sales.views.register_sale", _refuse_registration)
        response = setup.confirm(accept_prices="1")

        assert response.status_code == 302
        assert not Sale.objects.exists()
        cart = setup.http.session[SESSION_CART_KEY]
        assert cart["accepted_prices"] == {str(setup.product.pk): FIRST_RAISE}
        assert "presented_prices" not in cart

        monkeypatch.undo()
        accepted = setup.confirm()

        assert accepted.status_code == 302
        assert Sale.objects.get().total == 2 * FIRST_RAISE

    def test_removing_the_affected_line_clears_the_difference(self) -> None:
        """A cart that no longer differs is a cart that may confirm again.

        Dropping the offending line is a legitimate way to resolve the
        difference, and the remaining lines keep confirming at the prices
        they always had.
        """
        setup = arm_sale_cart()
        other = _cart_product(setup, "Gaseosa Personal", 2500)
        _reprice(setup, setup.product, FIRST_RAISE)
        setup.confirm()

        setup.http.post(
            reverse("sales:remove_item", args=[setup.product.pk]),
            {"seq": "2"},
            HTTP_HX_REQUEST="true",
        )
        response = setup.confirm()

        assert response.status_code == 302
        sale = Sale.objects.get()
        assert sale.total == 2500
        assert sale.items.get().product == other

    def test_a_line_that_becomes_unavailable_keeps_its_accepted_reference(
        self,
    ) -> None:
        """A carted line is not forgotten just because it stopped selling.

        The render that shows it as unavailable has no difference to present,
        so it would otherwise adopt an empty reference - and if the Product
        came back priced differently before the next render, the confirmation
        would register an amount nobody was ever shown. The price it was last
        seen at stays on file, so coming back at a new one is a difference
        like any other (ticket 06 US 41).
        """
        setup = arm_sale_cart()
        PriceListItem.objects.filter(
            price_list=setup.client_obj.price_list, product=setup.product
        ).delete()

        page = setup.http.get(reverse("sales:create"))

        assert "ya no están disponibles" in screen_markup(page)
        assert _stored_reference(setup) == {str(setup.product.pk): ORIGINAL_PRICE}

        add_pricelist_item(setup.client_obj.price_list, setup.product, SECOND_RAISE)

        response = setup.confirm()

        assert response.status_code == 302
        assert not Sale.objects.exists()
        body = screen_markup(setup.http.get(response["Location"]))
        assert DIFF_HEADING in body
        assert _money(SECOND_RAISE) in body

    def test_changing_the_client_resets_the_reference(self) -> None:
        """A new Client is a new price resolution, so the reference goes too.

        Carrying it over would either invent differences against the new
        Client's prices or - worse - hide real ones behind the old Client's
        amounts.
        """
        setup = arm_sale_cart()
        _reprice(setup, setup.product, FIRST_RAISE)
        setup.confirm()
        other_client = ClientFactory(
            price_list=default_price_list(), business_name="Tienda El Recodo"
        )

        setup.http.post(reverse("sales:select_client", args=[other_client.pk]))

        cart = setup.http.session[SESSION_CART_KEY]
        assert "accepted_prices" not in cart
        assert "presented_prices" not in cart


class TestReconfirmationSurface:
    """The difference block is a screen the Vendor can read and act on."""

    def test_the_block_is_announced_and_offers_the_accept_action(self) -> None:
        """The change is conveyed as text, not by colour, and is answerable.

        ``role="status"`` is what carries the change to assistive technology
        the moment the fragment swaps in, and the block's own action is the
        single step that both accepts and registers (ticket 06 US 44 / US 79).
        """
        setup = arm_sale_cart()
        _reprice(setup, setup.product, FIRST_RAISE)
        setup.confirm()

        body = screen_markup(setup.http.get(reverse("sales:create")))

        assert 'role="status"' in body
        assert 'aria-live="polite"' in body
        assert 'name="accept_prices"' in body
        assert ACCEPT_LABEL in body

    def test_the_plain_confirm_is_disabled_while_a_difference_is_pending(
        self,
    ) -> None:
        """The only live way forward while a difference shows is the accept.

        Disabling the plain confirmation is a UX layer over the server rule,
        not the rule itself - the endpoint refuses it either way - but leaving
        two competing buttons would invite the tap that does nothing. The
        plain control is a dialog trigger now (UIX-071), so its own
        ``blocked`` flag starts it dead; the acceptance carries the
        double-submit guard's ``blocked`` argument (its ``:disabled`` binding
        would otherwise initialize the button back to enabled). Both are
        pinned here.
        """
        setup = arm_sale_cart()
        _reprice(setup, setup.product, FIRST_RAISE)
        setup.confirm()

        body = screen_markup(setup.http.get(reverse("sales:create")))
        trigger = control_opening_tag(body, "Confirmar venta")

        assert 'x-data="{ blocked: true }"' in trigger
        assert ':disabled="blocked"' in trigger
        assert _guard_blocked_flag(body, ACCEPT_LABEL) == "false"
