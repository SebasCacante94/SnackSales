"""The session cart belongs to the user who created it (ticket 05).

The cart lives only in the session, so nothing inside it identified its
author: its safety depended entirely on logout clearing the session. The cart
now records who created it, and every view that reads, modifies or confirms
it verifies that owner before the cart is used to build a response
(US 61-64). On a mismatch nothing is written, no Sale is registered, the
cart is dropped, and the answer says so without echoing the other user's
client, products or amounts.

The session mechanism, the idempotency key and the sales services are
untouched: this is a check on the cart's own contents. Everything here is
asserted through the Vendor sales views with the Django test client - status,
redirects, rendered content, session state and database state - never through
an internal helper.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import cast

import pytest
from django.test import Client as HttpClient
from django.urls import reverse

from apps.accounts.models import User
from apps.accounts.tests.factories import VendorFactory
from apps.customers.models import Client
from apps.customers.tests.factories import ClientFactory
from apps.pricing.services import add_pricelist_item
from apps.pricing.tests.factories import default_price_list
from apps.products.models import Product
from apps.products.tests.factories import ProductFactory
from apps.sales.models import Sale
from apps.sales.views import SESSION_CART_KEY
from tests.sessions import signed_in_as

pytestmark = pytest.mark.django_db


@dataclass(frozen=True)
class _SaleSetup:
    """A signed-in Vendor with a priced catalog and a two-unit cart.

    The cart is built through the real views rather than written into the
    session: what this ticket verifies is that the cart the views create
    carries its author and refuses everybody else, so the fixture has to be a
    cart the views created. The client and product names are fixed because
    several tests assert that those names never reach a foreign screen.
    """

    http: HttpClient
    client: Client
    product: Product


def _start_sale(vendor: User) -> _SaleSetup:
    """Sign ``vendor`` in and leave them with a cart of two Papas Limón."""
    client_obj = ClientFactory(
        price_list=default_price_list(), business_name="Tienda Doña Rosa"
    )
    product = ProductFactory(name="Papas Limón")
    add_pricelist_item(client_obj.price_list, product, 1500)
    http = signed_in_as(vendor)
    http.post(reverse("sales:select_client", args=[client_obj.pk]))
    http.post(
        reverse("sales:add_item"),
        {"product": str(product.pk), "quantity": "2"},
    )
    return _SaleSetup(http=http, client=client_obj, product=product)


def _with_foreign_cart(intruder: User, setup: _SaleSetup) -> HttpClient:
    """Sign ``intruder`` in on a session handed the other user's cart.

    A shared or disturbed session is what the check exists for, and the
    transplant reproduces it without touching the session configuration:
    same cart contents, different authenticated user.
    """
    http = signed_in_as(intruder)
    session = http.session
    session[SESSION_CART_KEY] = setup.http.session[SESSION_CART_KEY]
    session.save()
    return http


class TestCartOwnership:
    """The session cart records the user who created it."""

    def test_cart_records_the_user_who_created_it(self) -> None:
        """A cart built through the flow carries its author's primary key.

        Every other rule of this ticket compares the recorded owner against
        the signed-in user, so the field has to be written by the real views
        rather than by the test.
        """
        vendor = cast(User, VendorFactory())

        setup = _start_sale(vendor)

        assert setup.http.session[SESSION_CART_KEY]["owner_id"] == str(vendor.pk)


class TestForeignCartIsRejected:
    """A cart that is not the signed-in user's cannot be acted upon."""

    def test_another_vendor_cannot_add_to_the_cart(self) -> None:
        """A modification of a foreign cart is refused, dropped and explained.

        The refusal keeps the other vendor's client, products and amounts out
        of the answer: the notice says only what happened and how to start
        over.
        """
        owner = cast(User, VendorFactory())
        setup = _start_sale(owner)
        theirs = _with_foreign_cart(cast(User, VendorFactory()), setup)

        response = theirs.post(
            reverse("sales:add_item"),
            {"product": str(setup.product.pk), "quantity": "3"},
            HTTP_HX_REQUEST="true",
        )

        body = response.content.decode()
        assert response.status_code == 200
        assert "se descartó" in body
        assert "Inicia una nueva venta" in body
        assert "Tienda Doña Rosa" not in body
        assert "Papas Limón" not in body
        assert owner.get_full_name() not in body
        assert SESSION_CART_KEY not in theirs.session
        assert not Sale.objects.exists()

    def test_create_screen_drops_a_foreign_cart(self) -> None:
        """The full create page never renders another user's cart.

        Reading is a leak too: the workspace shows the other vendor's client,
        products and amounts, so the ownership check runs before the cart is
        used to build any response, full-page reads included. The page still
        answers 200 - it is the vendor's own screen - and simply shows the
        empty state plus the explanation the shell renders from the message
        queue.
        """
        owner = cast(User, VendorFactory())
        setup = _start_sale(owner)
        theirs = _with_foreign_cart(cast(User, VendorFactory()), setup)

        response = theirs.get(reverse("sales:create"))

        body = response.content.decode()
        assert response.status_code == 200
        assert "Selecciona un cliente" in body
        assert "no es tuyo" in body
        assert "Inicia una nueva venta" in body
        assert "Tienda Doña Rosa" not in body
        assert "Papas Limón" not in body
        assert "$ 3.000" not in body
        assert owner.get_full_name() not in body
        assert SESSION_CART_KEY not in theirs.session

    def test_product_list_fragment_drops_a_foreign_cart(self) -> None:
        """The catalog fragment answers with the notice, not the other cart.

        The fragment is built from the cart, so the check runs before it, and
        the swap region receives the notice instead of another vendor's
        products and prices.
        """
        setup = _start_sale(cast(User, VendorFactory()))
        theirs = _with_foreign_cart(cast(User, VendorFactory()), setup)

        response = theirs.get(reverse("sales:products"), HTTP_HX_REQUEST="true")

        body = response.content.decode()
        assert response.status_code == 200
        assert "se descartó" in body
        assert "Papas Limón" not in body
        assert "$ 1.500" not in body
        assert SESSION_CART_KEY not in theirs.session

    def test_another_vendor_cannot_remove_a_line(self) -> None:
        """A removal is a modification like any other: refused and dropped."""
        setup = _start_sale(cast(User, VendorFactory()))
        theirs = _with_foreign_cart(cast(User, VendorFactory()), setup)

        response = theirs.post(
            reverse("sales:remove_item", args=[setup.product.pk]),
            {"seq": "1"},
            HTTP_HX_REQUEST="true",
        )

        body = response.content.decode()
        assert response.status_code == 200
        assert "se descartó" in body
        assert "Papas Limón" not in body
        assert SESSION_CART_KEY not in theirs.session

    def test_another_vendor_cannot_select_a_client_for_the_cart(self) -> None:
        """Selecting a client writes the cart, so the owner is checked first.

        A foreign cart must not be pointed at anybody's client: the selection
        is refused, the cart is dropped, and the chosen client is not even
        named in the answer.
        """
        setup = _start_sale(cast(User, VendorFactory()))
        theirs = _with_foreign_cart(cast(User, VendorFactory()), setup)
        other_client = ClientFactory(
            price_list=default_price_list(), business_name="Tienda El Recodo"
        )

        response = theirs.post(
            reverse("sales:select_client", args=[other_client.pk]),
            HTTP_HX_REQUEST="true",
        )

        body = response.content.decode()
        assert response.status_code == 200
        assert "se descartó" in body
        assert "Papas Limón" not in body
        assert SESSION_CART_KEY not in theirs.session

    def test_an_unusable_cart_structure_is_dropped_too(self) -> None:
        """Whatever sits in the cart slot but is not a cart is cleared.

        The user asked for tampered or decayed structures to fail the same
        way as a foreign cart: there is no owner to verify, so it cannot be
        used nor confirmed, and it is dropped instead of being carried
        around as a sale in progress.
        """
        intruder = signed_in_as(cast(User, VendorFactory()))
        session = intruder.session
        session[SESSION_CART_KEY] = "garbage"
        session.save()

        response = intruder.post(
            reverse("sales:add_item"),
            {"product": str(uuid.uuid4()), "quantity": "1"},
            HTTP_HX_REQUEST="true",
        )

        body = response.content.decode()
        assert response.status_code == 200
        assert "se descartó" in body
        assert SESSION_CART_KEY not in intruder.session

    def test_a_cart_without_a_recorded_owner_is_rejected(self) -> None:
        """A cart that cannot be verified cannot be claimed either.

        Carts persisted before ownership existed arrive exactly like this,
        and a tampered cart looks the same: without a recorded owner there
        is no way to prove who created it, so it is dropped and the Vendor
        starts over. That deploy-time cost is the accepted price of never
        adopting a cart blind.
        """
        setup = _start_sale(cast(User, VendorFactory()))
        cart = dict(setup.http.session[SESSION_CART_KEY])
        cart.pop("owner_id")
        intruder = signed_in_as(cast(User, VendorFactory()))
        session = intruder.session
        session[SESSION_CART_KEY] = cart
        session.save()

        response = intruder.post(
            reverse("sales:add_item"),
            {"product": str(setup.product.pk), "quantity": "1"},
            HTTP_HX_REQUEST="true",
        )

        assert response.status_code == 200
        assert "se descartó" in response.content.decode()
        assert SESSION_CART_KEY not in intruder.session

    def test_an_empty_remnant_in_the_cart_slot_is_cleared_without_a_warning(
        self,
    ) -> None:
        """An empty remainder is not a cart, so it leaves quietly.

        Nothing can ever be built from it - every reader already rejects it -
        but the slot must not keep a dead value around, and a Vendor must not
        be told their cart "was not theirs" when they never had one.
        """
        intruder = signed_in_as(cast(User, VendorFactory()))
        session = intruder.session
        session[SESSION_CART_KEY] = {}
        session.save()

        response = intruder.post(
            reverse("sales:add_item"),
            {"product": str(uuid.uuid4()), "quantity": "1"},
            HTTP_HX_REQUEST="true",
        )

        assert response.status_code == 404
        assert "se descartó" not in response.content.decode()
        assert SESSION_CART_KEY not in intruder.session

    def test_another_vendor_cannot_confirm_the_cart(self) -> None:
        """A foreign cart confirms nothing: no Sale, cart dropped, explained.

        The idempotency key travels with the dropped cart, so the attempt
        neither registers a Sale nor consumes the key: the rightful owner
        still confirms their own cart afterwards under the very same key,
        which is what "no sale was registered here" means in practice. The
        redirect page explains the refusal without naming who the cart
        belonged to.
        """
        owner = cast(User, VendorFactory())
        setup = _start_sale(owner)
        cart_key = setup.http.session[SESSION_CART_KEY]["idempotency_key"]
        theirs = _with_foreign_cart(cast(User, VendorFactory()), setup)

        response = theirs.post(reverse("sales:confirm"))

        assert response.status_code == 302
        assert not Sale.objects.exists()
        assert SESSION_CART_KEY not in theirs.session
        body = theirs.get(response["Location"]).content.decode()
        assert "no es tuyo" in body
        assert "Tienda Doña Rosa" not in body
        assert "Papas Limón" not in body
        assert owner.get_full_name() not in body

        owner_response = setup.http.post(reverse("sales:confirm"))
        assert owner_response.status_code == 302
        sale = Sale.objects.get()
        assert sale.vendor == owner
        assert sale.idempotency_key == cart_key

    def test_another_vendor_cannot_change_the_client(self) -> None:
        """Resetting somebody else's cart is also refused, with the notice.

        Discarding the foreign cart is what the endpoint would have done
        anyway, but it must not read as a normal reset: the Vendor is told
        the cart was not theirs rather than being handed the client search
        as if they had asked for it.
        """
        setup = _start_sale(cast(User, VendorFactory()))
        theirs = _with_foreign_cart(cast(User, VendorFactory()), setup)

        response = theirs.post(reverse("sales:change_client"), HTTP_HX_REQUEST="true")

        body = response.content.decode()
        assert response.status_code == 200
        assert "se descartó" in body
        assert "Tienda Doña Rosa" not in body
        assert SESSION_CART_KEY not in theirs.session


class TestOwnCartIsUnaffected:
    """Ownership changes nothing for the user who created the cart."""

    def test_the_owner_edits_and_confirms_their_cart(self) -> None:
        """Adding, editing quantities and confirming work exactly as before.

        Pinned against the guard it rides along with: the check must be a
        no-op for the rightful owner, right up to the registered Sale and its
        totals.
        """
        owner = cast(User, VendorFactory())
        setup = _start_sale(owner)
        extra = ProductFactory(name="Gaseosa Personal")
        add_pricelist_item(setup.client.price_list, extra, 2500)

        setup.http.post(
            reverse("sales:add_item"),
            {"product": str(extra.pk), "quantity": "1"},
        )
        setup.http.post(
            reverse("sales:add_item"),
            {"product": str(setup.product.pk), "quantity": "5", "seq": "1"},
        )
        response = setup.http.post(reverse("sales:confirm"))

        assert response.status_code == 302
        sale = Sale.objects.get()
        assert sale.vendor == owner
        assert sale.total == 5 * 1500 + 2500
        assert sale.items.count() == 2

    def test_logout_and_back_in_starts_a_clean_sale(self) -> None:
        """Signing out still drops the cart with the session, as it always did.

        Ownership adds no session rule of its own: the cart leaves on logout,
        and the same Vendor signing back in starts a new sale their own cart
        belongs to.
        """
        owner = cast(User, VendorFactory())
        setup = _start_sale(owner)

        setup.http.post(reverse("accounts:logout"))
        assert SESSION_CART_KEY not in setup.http.session

        again = signed_in_as(owner)
        assert SESSION_CART_KEY not in again.session
        again.post(reverse("sales:select_client", args=[setup.client.pk]))
        assert again.session[SESSION_CART_KEY]["owner_id"] == str(owner.pk)
