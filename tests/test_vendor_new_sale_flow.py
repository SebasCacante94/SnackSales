"""Integrated end-to-end verification of the Vendor's Nueva venta flow.

Ticket 09 of the vendor-new-sale effort: the whole journey - choose a store,
build the cart, review the prices, reconfirm a changed price, register exactly
one Sale, recover a lost response, and read the receipt - walked in one
continuous session through the real views with HTMX semantics, against the
real PostgreSQL database.

The per-behavior tests of tickets 01-08 live in ``apps/sales/tests`` and pin
each rule on its own; this module exists to prove those pieces still work
*together* once everything is in place, and to re-assert the domain invariants
the journey crosses on the way (atomic Sale + Receipt, unique sequential
numbering, frozen snapshots, effective permissions, ownership, availability).
It deliberately drives every step through the HTTP boundary - the session
cart, the redirects, the rendered screens and the resulting database state -
and never through an internal helper of the views.

The journey's catalog prices are module constants so the amounts asserted on
screen and the amounts stored in the database cannot drift apart; the money
format helper mirrors the single presentation rule (``$ 1.250``) the ``money``
filter owns.
"""

from __future__ import annotations

import re
import uuid
from typing import cast

import pytest
from django.urls import reverse

from apps.accounts.models import User
from apps.accounts.tests.factories import (
    AdministratorFactory,
    UserFactory,
    VendorFactory,
)
from apps.audit.models import AuditLog
from apps.customers.models import Client
from apps.customers.services import deactivate_client
from apps.customers.tests.factories import ClientFactory
from apps.inventory.models import StockLevel
from apps.inventory.services import activate_stock_control
from apps.pricing.models import PriceList, PriceListItem
from apps.pricing.services import add_pricelist_item, update_pricelist_item
from apps.pricing.tests.factories import default_price_list
from apps.products.models import Product
from apps.products.tests.factories import ProductFactory
from apps.sales.models import Receipt, ReceiptSequence, Sale
from apps.sales.services import register_sale
from apps.sales.tests.armed_cart import arm_sale_cart
from tests.markup import control_opening_tag
from tests.sessions import screen_markup, signed_in_as

pytestmark = [pytest.mark.django_db, pytest.mark.e2e]

#: The journey's two priced products, and the raise the flow's price-change
#: step applies to the first one between arming the cart and confirming.
PAPAS_PRICE = 1500
GASEOSA_PRICE = 2500
PAPAS_RAISED_PRICE = 1800

#: The receipt number the domain mints (``YYYY-NNNNN``, FR-019).
RECEIPT_NUMBER_RE = re.compile(r"\d{4}-\d{5}")


def _money(amount: int) -> str:
    """Format whole COP the way every screen of the flow renders it.

    One definition for every amount asserted here: the ``money`` filter's
    thousands separator is a presentation rule, and re-deriving it per
    assertion is how a test ends up asserting a format of its own.
    """
    return f"$ {amount:,}".replace(",", ".")


def _reprice(price_list: PriceList, product: Product, price: int) -> None:
    """Move ``product``'s price in the Client's list, as an Administrator would.

    Through the pricing service rather than a queryset write, so the journey
    changes the very resolution the confirmation re-validates against.
    """
    item = PriceListItem.objects.get(price_list=price_list, product=product)
    update_pricelist_item(item, product=product, price=price)


class TestTheWholeJourney:
    """One continuous session from the empty screen to the issued receipt."""

    def test_full_journey_when_walked_in_one_session_should_register_exactly_one_sale(
        self,
    ) -> None:
        """Search, build, reconfirm and register - one Sale, one Receipt.

        The journey crosses every ticket of this effort in order: the store
        is found by its owner's name, the cart is built with taps and direct
        quantity entry, a price moves before confirming and stops the
        registration until the Vendor explicitly accepts the new amounts, and
        the accepted confirmation registers atomically. A retried
        confirmation recovers the very same receipt, and the explicit
        "Nueva venta" ends that recovery - a later confirmation never
        resurrects the finished sale.
        """
        vendor = cast(User, VendorFactory(first_name="Andres", last_name="Rojas"))
        store = cast(
            Client,
            ClientFactory(
                price_list=default_price_list(),
                business_name="Panaderia El Centro",
                first_name="Marcela",
                first_last_name="Betancur",
                code="CLI-042",
                address="Carrera 7 # 84-12",
                municipality="Envigado",
            ),
        )
        ClientFactory(business_name="Kiosco Norte")
        papas = cast(Product, ProductFactory(name="Papas Limón", is_active=True))
        gaseosa = cast(Product, ProductFactory(name="Gaseosa 400ml", is_active=True))
        add_pricelist_item(store.price_list, papas, PAPAS_PRICE)
        add_pricelist_item(store.price_list, gaseosa, GASEOSA_PRICE)
        http = signed_in_as(vendor)

        # The flow opens on the client step, and the store is found by its
        # owner's last name - partially, case-insensitively, active stores
        # only (tickets 01-02).
        page = screen_markup(http.get(reverse("sales:create")))
        assert "Selecciona un cliente" in page
        results = http.get(
            reverse("sales:client_search"),
            {"search": "betancur"},
            HTTP_HX_REQUEST="true",
        ).content.decode()
        assert "Panaderia El Centro" in results
        assert "Kiosco Norte" not in results

        # Selecting the result arms the cart with that Client's catalog,
        # prices resolved by the domain and rendered in the one money format.
        workspace = http.post(
            reverse("sales:select_client", args=[store.pk]),
            HTTP_HX_REQUEST="true",
        ).content.decode()
        assert "Panaderia El Centro" in workspace
        assert _money(PAPAS_PRICE) in workspace
        assert _money(GASEOSA_PRICE) in workspace

        # Two catalog taps add two units; a direct numeric entry (the
        # keyboard the phone opens for ``inputmode="numeric"``) sets another
        # line; the cart shows the arithmetic and the running total
        # (tickets 01, 04).
        for _ in range(2):
            http.post(
                reverse("sales:add_item"),
                {"product": str(papas.pk), "delta": "1"},
                HTTP_HX_REQUEST="true",
            )
        cart = http.post(
            reverse("sales:add_item"),
            {"product": str(gaseosa.pk), "quantity": "3", "seq": "1"},
            HTTP_HX_REQUEST="true",
        ).content.decode()
        assert 'name="quantity" value="2"' in cart
        assert 'name="quantity" value="3"' in cart
        assert _money(2 * PAPAS_PRICE) in cart
        assert _money(3 * GASEOSA_PRICE) in cart
        assert _money(2 * PAPAS_PRICE + 3 * GASEOSA_PRICE) in cart

        # The ``-`` control settles the line on the intended quantity.
        cart = http.post(
            reverse("sales:add_item"),
            {"product": str(gaseosa.pk), "quantity": "2", "seq": "2"},
            HTTP_HX_REQUEST="true",
        ).content.decode()
        assert 'name="quantity" value="3"' not in cart
        assert _money(2 * GASEOSA_PRICE) in cart
        total_before = 2 * PAPAS_PRICE + 2 * GASEOSA_PRICE
        assert _money(total_before) in cart

        # A price moves between arming the cart and confirming: the sale is
        # not registered at an amount the Vendor never agreed to charge
        # (ticket 06).
        _reprice(store.price_list, papas, PAPAS_RAISED_PRICE)
        blocked = http.post(reverse("sales:confirm"))
        assert blocked.status_code == 302
        assert blocked["Location"] == reverse("sales:create")
        assert not Sale.objects.exists()
        assert not Receipt.objects.exists()

        # The difference screen states previous -> new per product and the
        # updated total, and offers the one explicit action that accepts.
        diff_screen = screen_markup(http.get(reverse("sales:create")))
        assert "Algunos precios de la venta cambiaron" in diff_screen
        assert "Algunos precios cambiaron" in diff_screen
        assert _money(PAPAS_PRICE) in diff_screen
        assert _money(PAPAS_RAISED_PRICE) in diff_screen
        updated_total = total_before + 2 * (PAPAS_RAISED_PRICE - PAPAS_PRICE)
        assert _money(updated_total) in diff_screen
        assert "Registrar con estos precios" in diff_screen

        # The explicit acceptance registers with the current prices, reusing
        # the very same confirmation - still exactly one Sale.
        accepted = http.post(reverse("sales:confirm"), {"accept_prices": "1"})
        assert accepted.status_code == 302
        sale = Sale.objects.get()
        assert accepted["Location"] == reverse("sales:created", args=[sale.pk])
        assert sale.status == Sale.Status.ACTIVE
        assert sale.total == updated_total
        lines = {
            item.product_id: (item.quantity, item.unit_price, item.subtotal)
            for item in sale.items.all()
        }
        assert lines == {
            papas.pk: (2, PAPAS_RAISED_PRICE, 2 * PAPAS_RAISED_PRICE),
            gaseosa.pk: (2, GASEOSA_PRICE, 2 * GASEOSA_PRICE),
        }

        # Sale and Receipt were born together, with the sequential unique
        # number and the single audit row of the registration (ADR 0003).
        assert Receipt.objects.count() == 1
        number = sale.receipt.number
        assert RECEIPT_NUMBER_RE.fullmatch(number)
        assert Receipt.objects.filter(number=number).count() == 1
        sequence = ReceiptSequence.objects.get(year=sale.receipt.generated_at.year)
        assert sequence.last_number == 1
        assert (
            AuditLog.objects.filter(
                action=AuditLog.Action.SALE_REGISTERED,
                entity_type="sales.sale",
                user=vendor,
            ).count()
            == 1
        )

        # The receipt is the frozen snapshot (ADR 0010) and carries its three
        # closing actions, the action row marked as what print leaves out
        # (tickets 01, 08).
        receipt_screen = screen_markup(http.get(accepted["Location"]))
        assert "Comprobante de venta" in receipt_screen
        assert number in receipt_screen
        assert "Panaderia El Centro" in receipt_screen
        assert "Andres Rojas" in receipt_screen
        assert "Papas Limón" in receipt_screen
        assert _money(updated_total) in receipt_screen
        assert "shell-nav-actions no-print" in receipt_screen
        control_opening_tag(receipt_screen, "Nueva venta")
        control_opening_tag(receipt_screen, "Imprimir")
        control_opening_tag(receipt_screen, "Ver en Mis ventas")

        # Editing the live Client and Product afterwards never rewrites the
        # issued receipt, nor the sale's own entry in Mis ventas.
        Client.objects.filter(pk=store.pk).update(business_name="Supermercado Cambiado")
        Product.objects.filter(pk=papas.pk).update(name="Papas Cambiadas")
        again = screen_markup(http.get(accepted["Location"]))
        assert "Panaderia El Centro" in again
        assert "Papas Limón" in again
        assert "Supermercado Cambiado" not in again
        assert "Papas Cambiadas" not in again
        my_sales = screen_markup(http.get(reverse("sales:my_sales")))
        assert "Panaderia El Centro" in my_sales
        assert _money(updated_total) in my_sales

        # A retried confirmation - the lost response of US 53-55 - recovers
        # the same receipt instead of reporting a false failure, and never
        # consumes a second receipt number.
        retried = http.post(reverse("sales:confirm"))
        assert retried.status_code == 302
        assert retried["Location"] == accepted["Location"]
        assert Sale.objects.count() == 1
        assert Receipt.objects.count() == 1
        recovered = screen_markup(http.get(retried["Location"]))
        assert "ya quedó registrada" in recovered
        assert number in recovered

        # "Nueva venta" declares the registration finished: the recovery is
        # retired and the next confirmation with nothing in progress says so
        # rather than resurrecting the receipt (US 55-56, ticket 07).
        http.post(reverse("sales:new_sale"))
        exhausted = http.post(reverse("sales:confirm"))
        assert exhausted.status_code == 302
        assert exhausted["Location"] == reverse("sales:create")
        assert Sale.objects.count() == 1
        final_screen = screen_markup(http.get(reverse("sales:create")))
        assert "No hay ninguna venta en curso" in final_screen


class TestTheJourneyThroughRecentClients:
    """The empty-search state feeds the very same selection flow."""

    def test_recent_client_when_selected_should_register_the_next_sequential_number(
        self,
    ) -> None:
        """One tap on a recent store registers the next numbered Sale.

        "Recent" is the Vendor's own completed sales, and selecting a recent
        client is the same selection flow a search result uses (US 12-20).
        The second registration also re-checks the numbering invariant the
        receipt lock (ADR 0003) exists for: same year, next number, unique.
        """
        vendor = cast(User, VendorFactory())
        store = cast(
            Client,
            ClientFactory(
                price_list=default_price_list(),
                business_name="Tienda Doña Rosa",
                municipality="Ibague",
            ),
        )
        product = cast(Product, ProductFactory(name="Papas Limón"))
        add_pricelist_item(store.price_list, product, PAPAS_PRICE)
        prior = register_sale(
            actor=vendor,
            client=store,
            items=[{"product": product, "quantity": 1}],
        )
        http = signed_in_as(vendor)

        page = screen_markup(http.get(reverse("sales:create")))
        assert "Clientes recientes" in page
        assert "Tienda Doña Rosa" in page

        http.post(
            reverse("sales:select_client", args=[store.pk]),
            HTTP_HX_REQUEST="true",
        )
        http.post(
            reverse("sales:add_item"),
            {"product": str(product.pk), "delta": "1"},
            HTTP_HX_REQUEST="true",
        )
        response = http.post(reverse("sales:confirm"))

        assert response.status_code == 302
        sale = Sale.objects.exclude(pk=prior.pk).get()
        assert response["Location"] == reverse("sales:created", args=[sale.pk])
        assert sale.total == PAPAS_PRICE
        prior_number = prior.receipt.number
        assert sale.receipt.number != prior_number
        assert int(sale.receipt.number.split("-")[1]) == (
            int(prior_number.split("-")[1]) + 1
        )
        assert (
            ReceiptSequence.objects.get(year=sale.receipt.generated_at.year).last_number
            == 2
        )


class TestTheJourneyRespectsItsGuards:
    """Permissions, ownership and domain availability hold along the way."""

    def test_account_without_sales_create_when_reaching_any_step_should_be_denied(
        self,
    ) -> None:
        """An authenticated account outside the catalog permission is denied.

        Access is enforced by the catalog (``sales.create``), not by hiding
        the entry point: every step of the flow - the screens, the HTMX
        fragments and the POST actions alike - answers 403, and the denied
        attempts write nothing.
        """
        outsider = signed_in_as(cast(User, UserFactory()))
        store = cast(
            Client,
            ClientFactory(
                price_list=default_price_list(),
                business_name="Panaderia El Centro",
            ),
        )
        product = cast(Product, ProductFactory())

        answered = {
            "create screen": outsider.get(reverse("sales:create")).status_code,
            "client search": outsider.get(
                reverse("sales:client_search"),
                {"search": "centro"},
                HTTP_HX_REQUEST="true",
            ).status_code,
            "client selection": outsider.post(
                reverse("sales:select_client", args=[store.pk]),
                HTTP_HX_REQUEST="true",
            ).status_code,
            "product list": outsider.get(reverse("sales:products")).status_code,
            "add line": outsider.post(
                reverse("sales:add_item"),
                {"product": str(product.pk), "delta": "1"},
                HTTP_HX_REQUEST="true",
            ).status_code,
            "remove line": outsider.post(
                reverse("sales:remove_item", args=[product.pk]),
                HTTP_HX_REQUEST="true",
            ).status_code,
            "change client": outsider.post(reverse("sales:change_client")).status_code,
            "confirmation": outsider.post(reverse("sales:confirm")).status_code,
            "issued receipt": outsider.get(
                reverse("sales:created", args=[uuid.uuid4()])
            ).status_code,
            "new sale": outsider.post(reverse("sales:new_sale")).status_code,
        }

        assert {
            step: status for step, status in answered.items() if status != 403
        } == {}
        assert not Sale.objects.exists()
        assert not Receipt.objects.exists()

    def test_vendor_when_opening_another_vendors_receipt_should_get_404(self) -> None:
        """Sale ownership holds on the flow's own receipt surface (BR-007).

        A 404, not a 403: which Sale UUIDs exist must not leak to a Vendor
        who did not register them.
        """
        setup = arm_sale_cart()
        setup.confirm()
        sale = Sale.objects.get()

        theirs = signed_in_as(cast(User, VendorFactory()))

        assert theirs.get(reverse("sales:created", args=[sale.pk])).status_code == 404

    def test_deactivated_product_when_confirming_should_block_and_register_nothing(
        self,
    ) -> None:
        """An unavailable line is flagged and blocks the confirmation.

        The Vendor is told which products must leave the cart, and the
        refused confirmation registers nothing (BR-006, US 35-36, 50).
        """
        setup = arm_sale_cart()
        Product.objects.filter(pk=setup.product.pk).update(is_active=False)

        flagged = screen_markup(setup.http.get(reverse("sales:create")))
        assert "Productos que ya no están disponibles" in flagged

        response = setup.confirm()

        assert response["Location"] == reverse("sales:create")
        assert not Sale.objects.exists()
        assert not Receipt.objects.exists()
        explained = screen_markup(setup.http.get(reverse("sales:create")))
        assert "deben quitarse de la venta" in explained

    def test_deactivated_client_when_confirming_should_block_and_register_nothing(
        self,
    ) -> None:
        """A deactivated Client blocks the confirmation with a clear message.

        Re-validated at confirmation time, not only at selection time (US
        49), and the refused confirmation registers nothing.
        """
        setup = arm_sale_cart()
        deactivate_client(setup.client_obj)

        response = setup.confirm()

        assert response["Location"] == reverse("sales:create")
        assert not Sale.objects.exists()
        assert not Receipt.objects.exists()
        explained = screen_markup(setup.http.get(reverse("sales:create")))
        assert "fue desactivado" in explained


class TestTheJourneyWithControlledStock:
    """Availability is shown while selling and the server still decides.

    Ticket 11's contract walked end to end: the product rows and the cart
    lines show what is physically there, a line may exceed the balance
    without being rewritten, and the confirmation - not the number on the
    screen - rejects the shortfall by naming the missing units.
    """

    def test_controlled_stock_when_walked_through_the_flow_should_inform_and_reject(
        self,
    ) -> None:
        """Availability informs, the confirmation rejects, the sale deducts."""
        vendor = cast(User, VendorFactory())
        store = cast(
            Client,
            ClientFactory(price_list=default_price_list(), business_name="Tienda Rosa"),
        )
        papas = cast(Product, ProductFactory(name="Papas Limón"))
        gaseosa = cast(Product, ProductFactory(name="Gaseosa 400ml"))
        add_pricelist_item(store.price_list, papas, PAPAS_PRICE)
        add_pricelist_item(store.price_list, gaseosa, GASEOSA_PRICE)
        administrator = cast(User, AdministratorFactory())
        activate_stock_control(papas, count=5, actor=administrator)
        activate_stock_control(gaseosa, count=2, actor=administrator)
        http = signed_in_as(vendor)

        workspace = http.post(
            reverse("sales:select_client", args=[store.pk]),
            HTTP_HX_REQUEST="true",
        ).content.decode()
        assert "Disponible: 5" in workspace
        assert "Disponible: 2" in workspace

        # The lines take the whole balance: both read the short limit note,
        # and the gaseosa line deliberately exceeds the physical existence -
        # the quantity is never clamped.
        http.post(
            reverse("sales:add_item"),
            {"product": str(papas.pk), "quantity": "5"},
            HTTP_HX_REQUEST="true",
        )
        cart = http.post(
            reverse("sales:add_item"),
            {"product": str(gaseosa.pk), "quantity": "3", "seq": "2"},
            HTTP_HX_REQUEST="true",
        ).content.decode()
        assert "Máximo disponible: 5" in cart
        assert "Máximo disponible: 2" in cart
        assert "cartLineQuantity(5, 0, 5)" in cart
        assert "cartLineQuantity(3, 2, 2)" in cart
        assert 'name="quantity" value="3"' in cart
        assert "Existencia:" not in cart

        # The confirmation is the authority: it registers nothing and names
        # the missing units per product.
        refused = http.post(reverse("sales:confirm"))
        assert refused.status_code == 302
        assert refused["Location"] == reverse("sales:create")
        assert not Sale.objects.exists()
        refused_screen = screen_markup(http.get(reverse("sales:create")))
        assert "existencias insuficientes" in refused_screen
        assert "faltante 1" in refused_screen

        # Bring the line down to the balance and confirm: one Sale, whose
        # movement ledger now holds both products at zero.
        http.post(
            reverse("sales:add_item"),
            {"product": str(gaseosa.pk), "quantity": "2", "seq": "3"},
            HTTP_HX_REQUEST="true",
        )
        accepted = http.post(reverse("sales:confirm"))
        sale = Sale.objects.get()
        assert accepted["Location"] == reverse("sales:created", args=[sale.pk])
        assert sale.total == 5 * PAPAS_PRICE + 2 * GASEOSA_PRICE
        assert StockLevel.objects.get(product=papas).quantity == 0
        assert StockLevel.objects.get(product=gaseosa).quantity == 0
