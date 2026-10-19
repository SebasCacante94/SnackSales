"""Shared setup for a vendor whose sale cart is armed for confirmation.

The ticket-05, ticket-06 and ticket-07 test modules all need the same
intermediate state: a signed-in Vendor, a Client on the default
PriceList, a Product priced for that list, and a cart persisted by the
very POST the Vendor uses to pick the client - so the session really
carries the client's id, the ``Sale.idempotency_key`` and the
accepted-price reference those tickets verify.

Built through the real views rather than written into the session: what
those tickets assert (the cart's owner, its close, the recovery marker,
the accepted-price reference) is stamped by those views, so the fixture
has to be a cart the views created. It replaces the same hand-rolled
``_SaleSetup``/``_start_sale`` pair that was copied into three test
modules - the duplication AGENTS.md section 11 calls out.

``http`` is the ``django.test.Client`` used for HTTP calls, ``user`` the
domain ``User``, and ``client_obj`` the ``customers.Client`` entity - the
three are kept under distinct names so none can shadow another (the
repo-wide rule is that a ``client`` fixture must never hide Django's own
test client).

It also owns the one companion setup the ownership tests need: handing an
armed cart to a *different* User (``with_foreign_cart``), which is the
disturbed-session state every "a cart that is not yours" assertion starts
from.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import cast

from django.contrib.sessions.backends.base import SessionBase
from django.http import HttpResponseBase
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
from apps.sales.views import SESSION_CART_KEY
from tests.sessions import signed_in_as

#: The regular price the armed line is carted at, the quantity of it, and the
#: fixed names several tests assert never reach - or always reach - a screen.
DEFAULT_UNIT_PRICE = 1500
DEFAULT_UNITS = 2
DEFAULT_BUSINESS_NAME = "Tienda Doña Rosa"
DEFAULT_PRODUCT_NAME = "Papas Limón"


@dataclass
class ArmedSaleCart:
    """A signed-in Vendor with one priced client and a carted line."""

    user: User
    http: HttpClient
    client_obj: Client
    product: Product
    price: int
    units: int
    business_name: str

    @property
    def session(self) -> SessionBase:
        """The Vendor's live session store (``http`` is signed in)."""
        return self.http.session

    @property
    def cart(self) -> dict[str, object]:
        """The persisted cart exactly as the confirm view reads it."""
        cart = self.session[SESSION_CART_KEY]
        assert isinstance(cart, dict), "the armed cart left the session"
        return cart

    def confirm(self, **fields: str) -> HttpResponseBase:
        """POST the confirmation the way the cart form does.

        Args:
            **fields: Extra form fields for this particular submission, such
                as ``accept_prices="1"`` for the explicit price acceptance.

        Returns:
            The redirect the confirmation produced.
        """
        return self.http.post(reverse("sales:confirm"), fields)


def with_foreign_cart(intruder: User, setup: ArmedSaleCart) -> HttpClient:
    """Sign ``intruder`` in on a session handed the other user's cart.

    A shared or disturbed session is what the ownership check exists for
    (US 61-63), and the transplant reproduces it without touching the session
    configuration: same cart contents, different authenticated user. Shared by
    every module that needs a cart belonging to somebody else, so the setup is
    written once rather than copied per test file (AGENTS.md section 11).

    Args:
        intruder: The User who will find the cart in their own session.
        setup: The armed cart whose persisted cart is transplanted.

    Returns:
        The test client signed in as ``intruder``, holding ``setup``'s cart.
    """
    http = signed_in_as(intruder)
    session = http.session
    session[SESSION_CART_KEY] = setup.http.session[SESSION_CART_KEY]
    session.save()
    return http


def arm_sale_cart(
    *,
    user: User | None = None,
    price: int = DEFAULT_UNIT_PRICE,
    units: int = DEFAULT_UNITS,
    business_name: str = DEFAULT_BUSINESS_NAME,
) -> ArmedSaleCart:
    """Sign a Vendor in and leave them holding ``units`` priced lines.

    Args:
        user: An existing Vendor to arm the cart for; a new one is created
            when omitted, so a test that only needs "some Vendor" never has
            to build one itself.
        price: The unit price carted for the Client's list.
        units: How many units of the Product the cart starts with.
        business_name: The Client's business name, as the receipt shows it.

    Returns:
        The armed cart, ready for ``confirm()`` and session assertions.
    """
    vendor = user if user is not None else cast(User, VendorFactory())
    client_obj = ClientFactory(
        price_list=default_price_list(), business_name=business_name
    )
    product = ProductFactory(name=DEFAULT_PRODUCT_NAME, is_active=True)
    add_pricelist_item(client_obj.price_list, product, price)
    setup = ArmedSaleCart(
        user=vendor,
        http=signed_in_as(vendor),
        client_obj=client_obj,
        product=product,
        price=price,
        units=units,
        business_name=business_name,
    )
    # The same POST the Vendor uses to pick the client: it is what mints the
    # idempotency key the confirm view replays when the outcome was lost, so
    # a test can drop the cart or the whole session write and know exactly
    # what the Vendor's browser still holds.
    setup.http.post(reverse("sales:select_client", args=[client_obj.pk]))
    setup.http.post(
        reverse("sales:add_item"),
        {"product": str(product.pk), "quantity": str(units)},
    )
    return setup
