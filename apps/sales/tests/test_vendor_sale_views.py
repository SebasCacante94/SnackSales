"""Tests for the Vendor mobile sale-registration flow (ticket 08).

Covers the full sale-registration journey through the real views and the
session cart: client search, client selection, adding products with
quantities, the running total, and atomic confirmation that shows the
Receipt. Also covers client re-validation at confirmation time (US 37-38)
and permission enforcement (only users with ``sales.create`` reach the
flow). Uses the real PostgreSQL database via ``@pytest.mark.django_db``.
"""

import re
from datetime import timedelta
from typing import cast

import pytest
from django.contrib.auth.models import Group, Permission
from django.db import connection
from django.db.models import QuerySet
from django.test import Client as HttpClient
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import User
from apps.accounts.permissions import ADMINISTRATOR_GROUP_NAME, DEFAULT_GROUP_NAME
from apps.accounts.tests.factories import (
    AdminFactory,
    AdministratorFactory,
    UserFactory,
    VendorFactory,
)
from apps.audit.models import AuditLog
from apps.customers.models import Client
from apps.customers.services import deactivate_client
from apps.customers.tests.factories import ClientFactory
from apps.inventory.services import activate_stock_control, register_loss
from apps.pricing.models import PriceList, PriceListItem
from apps.pricing.services import add_pricelist_item
from apps.products.models import Product
from apps.products.tests.factories import ProductFactory
from apps.sales.models import Receipt, Sale, SaleConfirmationAttempt
from apps.sales.tests.factories import SaleFactory
from apps.sales.views import SESSION_CART_KEY
from tests.markup import page_body, submit_button_opening_tag

pytestmark = pytest.mark.django_db

VENDOR_EMAIL = "vendor-sale@example.com"
VENDOR_PASSWORD = "password123"


def _default_pricelist() -> PriceList:
    """Return the default PriceList seeded by the bootstrap migration."""
    return PriceList.objects.get(is_default=True)


def _vendor_with_create_permission() -> User:
    """Create a persisted Vendor granted the sales.create catalog permission."""
    vendor = VendorFactory(email=VENDOR_EMAIL)
    vendor.user_permissions.add(*Permission.objects.filter(codename="sales.create"))
    return vendor  # type: ignore[return-value]


def _login_vendor() -> HttpClient:
    """Return an authenticated test client for a sale-capable vendor."""
    _vendor_with_create_permission()
    client = HttpClient()
    client.login(email=VENDOR_EMAIL, password=VENDOR_PASSWORD)
    return client


def _login_as(vendor: User) -> HttpClient:
    """Return an authenticated test client for an already-created Vendor."""
    http = HttpClient()
    http.login(email=vendor.email, password=VENDOR_PASSWORD)
    return http


def _sale_at(vendor: User, client_obj: Client, *, hours_ago: int) -> Sale:
    """Create a Sale for ``vendor`` stamped ``hours_ago`` hours in the past.

    ``Sale.created_at`` is ``auto_now_add``, so the factory cannot backdate a
    row; recency is exactly what the recent-clients list is ordered by, and
    these tests need a decided order rather than a race against the clock.
    """
    sale = SaleFactory(client=client_obj, vendor=vendor)
    Sale.objects.filter(pk=sale.pk).update(
        created_at=timezone.now() - timedelta(hours=hours_ago)
    )
    # factory-boy is untyped, so mypy types the factory call as SaleFactory
    # even though it persists and returns a Sale (same as _login_vendor's).
    return sale  # type: ignore[return-value]


def _product_row(markup: str, product: Product) -> str:
    """Return the catalog row of ``product``, sliced by its stable id.

    The sale flow's product row carries ``id="product-<pk>"`` precisely so the
    row can be addressed on its own; availability assertions must not read a
    neighbouring Product's figures when a fragment lists several.
    """
    start = markup.index(f'id="product-{product.pk}"')
    end = markup.index("</form>", start) + len("</form>")
    return markup[start:end]


def _full_product_row(markup: str, product: Product) -> str:
    """Return the whole catalog row, including the note that follows its form.

    ``_product_row`` stops at the first ``</form>`` because most assertions
    only need the availability/action area. The UIX-064 limit note lives below
    the form, so it needs the next row boundary (or the fragment end).
    """
    start = markup.index(f'id="product-{product.pk}"')
    next_row = markup.find('<div id="product-', start + 1)
    next_bar = markup.find('<div id="cart-bar"', start + 1)
    boundaries = [index for index in (next_row, next_bar) if index != -1]
    end = min(boundaries) if boundaries else len(markup)
    return markup[start:end]


def _opening_tag_with(markup: str, marker: str) -> str:
    """Return the opening tag carrying ``marker``, attributes included.

    Fragment triggers are identified by the URL they post or get, so slicing
    their own tag keeps an assertion on the trigger that owns that URL rather
    than on whatever form or button happens to be nearby.
    """
    index = markup.index(marker)
    return markup[markup.rindex("<", 0, index) : markup.index(">", index) + 1]


def _client_group(markup: str, group: str) -> str:
    """Return the ``<section>`` that owns one empty-search client list.

    The empty state renders the recents and the alphabetical catalog as two
    labelled sections (``data-client-group="recent"``/``"all"``). New behaviour
    tests must say which of the two they mean: a client absent from the
    recents is not necessarily absent from the screen any more (BUG-036).
    """
    marker = f'data-client-group="{group}"'
    index = markup.index(marker)
    start = markup.rindex("<section", 0, index)
    end = markup.index("</section>", start) + len("</section>")
    return markup[start:end]


def _inventory_reads(captured: CaptureQueriesContext) -> list[str]:
    """Return the captured statements that read a stock balance.

    The S10 proof is scoped to the inventory table: the cart summary already
    resolves prices line by line (a shipped pricing concern), so a total
    query count would measure the wrong thing.
    """
    return [
        query["sql"]
        for query in captured.captured_queries
        if "inventory_stocklevel" in query["sql"]
    ]


def _vendor_selling_one_product(
    *,
    stock: int | None,
    price: int = 1500,
    product_name: str = "Papas Limón",
) -> tuple[HttpClient, Product, Client]:
    """Sign a Vendor in on a Client that sells one Product.

    The shared setup of the availability tests: the Product is opened through
    the shipped activation seam when ``stock`` is a number, left uncontrolled
    when it is None, priced in the Client's list and selected through the real
    ``sales:select_client`` POST - so the returned client holds a real cart.

    Args:
        stock: The physical count that opens stock control, or None to leave
            the Product uncontrolled.
        price: The unit price stored in the Client's list.
        product_name: The Product's name, as the assertions read it.

    Returns:
        The signed-in test client, the Product and the selected Client.
    """
    product = ProductFactory(name=product_name)
    if stock is not None:
        activate_stock_control(
            product, count=stock, actor=cast(User, AdministratorFactory())
        )
    client_obj = ClientFactory(price_list=_default_pricelist())
    add_pricelist_item(client_obj.price_list, product, price)
    http = _login_vendor()
    http.post(reverse("sales:select_client", args=[client_obj.pk]))
    return http, cast(Product, product), cast(Client, client_obj)


class TestSaleCreateRequiresPermission:
    """The vendor sale flow requires the sales.create permission."""

    def test_anonymous_user_is_redirected_to_login(self) -> None:
        """Unauthenticated users are redirected to login."""
        client = HttpClient()
        response = client.get(reverse("sales:create"))
        assert response.status_code == 302
        assert "login" in response.get("Location", "")

    def test_vendor_without_permission_gets_403(self) -> None:
        """A user without sales.create cannot access the sale flow."""
        UserFactory(email="noperm@example.com")
        client = HttpClient()
        client.login(email="noperm@example.com", password=VENDOR_PASSWORD)
        response = client.get(reverse("sales:create"))
        assert response.status_code == 403

    def test_vendor_with_permission_can_access(self) -> None:
        """A user with sales.create can access the sale flow."""
        client = _login_vendor()
        response = client.get(reverse("sales:create"))
        assert response.status_code == 200
        assert "Selecciona un cliente" in response.content.decode()

    def test_vendor_in_usuario_general_group_can_access(self) -> None:
        """Membership in the seeded Usuario general group grants the flow.

        The catalog permission ``sales.create`` is one of the base
        permissions the group holds; the sale flow must honor the effective
        permission, not Django's legacy auto permission ``add_sale``.
        """
        vendor = VendorFactory(email="group-vendor@example.com")
        group = Group.objects.get(name=DEFAULT_GROUP_NAME)
        vendor.groups.add(group)
        client = HttpClient()
        client.login(email="group-vendor@example.com", password=VENDOR_PASSWORD)

        response = client.get(reverse("sales:create"))

        assert response.status_code == 200
        assert "Selecciona un cliente" in response.content.decode()

    def test_administrator_is_refused_at_the_create_flow(self) -> None:
        """An Administrator does not hold ``sales.create``, so is refused.

        The ``Administrador`` group holds every catalog permission *except*
        the four Vendor-only ones - ``sales.create`` among them: the Vendor
        registers Sales, the Administrator reviews them. Access must derive
        from the real catalog, not from Django auto permissions the group
        never grants, and the refusal is a 403 at the gate.
        """
        admin = AdminFactory(email="admin-flow@example.com", is_superuser=False)
        admin.groups.add(Group.objects.get(name=ADMINISTRATOR_GROUP_NAME))
        client = HttpClient()
        client.login(email="admin-flow@example.com", password=VENDOR_PASSWORD)

        response = client.get(reverse("sales:create"))

        assert response.status_code == 403

    def test_boosted_request_still_returns_a_full_page(self) -> None:
        """Sidebar navigation is a boosted HTMX GET and must get a full page.

        The shell boosts navigation with ``hx-select="#main-content"``, so a
        response without that element empties the page and leaves the header
        showing the previous tab's title until a manual refresh.
        """
        client = _login_vendor()

        response = client.get(
            reverse("sales:create"),
            HTTP_HX_REQUEST="true",
            HTTP_HX_BOOSTED="true",
        )

        assert response.status_code == 200
        body = response.content.decode()
        assert 'id="main-content"' in body
        assert 'data-page-title="Nueva venta"' in body


class TestClientSearch:
    """Client search shows only active Clients with relevant details."""

    def test_search_returns_matching_active_client(self) -> None:
        """Searching by business name returns the matching active client."""
        ClientFactory(business_name="Tienda Don Juan", municipality="Bogotá")
        client = _login_vendor()
        response = client.get(reverse("sales:client_search"), {"search": "Don Juan"})
        content = response.content.decode()
        assert "Tienda Don Juan" in content
        assert "Bogotá" in content

    def test_search_excludes_inactive_clients(self) -> None:
        """Deactivated clients never appear in the search results (US 28)."""
        inactive = ClientFactory(business_name="Tienda Cerrada", is_active=False)
        client = _login_vendor()
        response = client.get(reverse("sales:client_search"), {"search": "Cerrada"})
        content = response.content.decode()
        assert "Tienda Cerrada" not in content
        assert "No se encontraron clientes" in content
        assert str(inactive.pk) not in content

    def test_search_when_query_is_owner_first_name_should_return_client(self) -> None:
        """The owner's given name finds the store (expanded search)."""
        ClientFactory(business_name="Panaderia Sol", first_name="Marcela")
        ClientFactory(business_name="Kiosco Norte")

        client = _login_vendor()
        response = client.get(reverse("sales:client_search"), {"search": "Marcela"})

        content = response.content.decode()
        assert "Panaderia Sol" in content
        assert "Kiosco Norte" not in content

    def test_search_when_query_is_owner_last_name_should_return_client(self) -> None:
        """The owner's last name alone finds the store (expanded search)."""
        ClientFactory(business_name="Drogueria Oriente", first_last_name="Quintero")
        ClientFactory(business_name="Kiosco Norte")

        client = _login_vendor()
        response = client.get(reverse("sales:client_search"), {"search": "Quintero"})

        content = response.content.decode()
        assert "Drogueria Oriente" in content
        assert "Kiosco Norte" not in content

    def test_search_when_owner_name_is_reversed_should_return_client(self) -> None:
        """Owner name tokens match in any order (last name before first)."""
        ClientFactory(
            business_name="Ferreteria Uno",
            first_name="Andres",
            second_name="Felipe",
            first_last_name="Betancur",
        )

        client = _login_vendor()
        response = client.get(
            reverse("sales:client_search"), {"search": "Betancur Andres"}
        )

        assert "Ferreteria Uno" in response.content.decode()

    def test_search_when_query_is_code_should_return_client(self) -> None:
        """The client code is a search field, matched partially."""
        ClientFactory(business_name="Tienda del Norte", code="RUT-042")
        ClientFactory(business_name="Kiosco Sur")

        client = _login_vendor()
        response = client.get(reverse("sales:client_search"), {"search": "042"})

        content = response.content.decode()
        assert "Tienda del Norte" in content
        assert "Kiosco Sur" not in content

    def test_search_when_query_is_address_should_return_client(self) -> None:
        """The address is a search field."""
        ClientFactory(
            business_name="Tienda La Esquina",
            address="Carrera 7 # 84-12",
            municipality="Bogota",
        )
        ClientFactory(business_name="Kiosco Norte", municipality="Medellin")

        client = _login_vendor()
        response = client.get(reverse("sales:client_search"), {"search": "84-12"})

        content = response.content.decode()
        assert "Tienda La Esquina" in content
        assert "Kiosco Norte" not in content

    def test_search_when_query_is_municipality_should_return_client(self) -> None:
        """The municipality is a search field."""
        ClientFactory(business_name="Tienda El Roble", municipality="Envigado")
        ClientFactory(business_name="Kiosco Norte", municipality="Sincelejo")

        client = _login_vendor()
        response = client.get(reverse("sales:client_search"), {"search": "Envigado"})

        content = response.content.decode()
        assert "Tienda El Roble" in content
        assert "Kiosco Norte" not in content

    def test_search_when_tokens_span_fields_should_require_every_token(
        self,
    ) -> None:
        """Multi-word queries AND across fields, regardless of word order."""
        both = ClientFactory(business_name="Tienda El Centro", municipality="Cali")
        # Same business name, different municipality - must not match.
        other_municipality = ClientFactory(
            business_name="Tienda El Centro Norte", municipality="Bogota"
        )
        # Same municipality, different business name - must not match.
        other_name = ClientFactory(business_name="Tienda Blanca", municipality="Cali")

        client = _login_vendor()
        response = client.get(reverse("sales:client_search"), {"search": "centro cali"})

        content = response.content.decode()
        assert str(both.pk) in content
        assert str(other_municipality.pk) not in content
        assert str(other_name.pk) not in content

    def test_search_should_be_case_insensitive_and_match_partial_words(
        self,
    ) -> None:
        """A partial, upper-cased token still matches its field."""
        ClientFactory(business_name="Reposteria La Esperanza")

        client = _login_vendor()
        response = client.get(reverse("sales:client_search"), {"search": "ESPERAN"})

        assert "Reposteria La Esperanza" in response.content.decode()

    def test_search_when_nothing_matches_should_render_clear_message(
        self,
    ) -> None:
        """No matches is a normal 200 with an explanation, never an error."""
        ClientFactory(business_name="Tienda Del Sol")

        client = _login_vendor()
        response = client.get(
            reverse("sales:client_search"), {"search": "no-existe-xyz"}
        )

        assert response.status_code == 200
        content = response.content.decode()
        assert "No se encontraron clientes" in content
        assert "Tienda Del Sol" not in content

    def test_search_should_not_match_nit_or_phone(self) -> None:
        """``nit`` and ``phone`` are deliberately outside the search fields."""
        ClientFactory(
            business_name="Tienda Fiscal",
            nit="9001234567",
            phone="+573001234567",
        )

        client = _login_vendor()
        response = client.get(reverse("sales:client_search"), {"search": "9001234567"})

        content = response.content.decode()
        assert "Tienda Fiscal" not in content
        assert "No se encontraron clientes" in content

    def test_search_should_filter_in_the_database(self) -> None:
        """The view hands an ORM queryset to the template, not a Python list.

        Token filtering that happened in memory would have to materialize
        every Client first and pass a list to the template; a ``QuerySet``
        proves the matching is expressed as database filters, so the cost
        does not grow with the size of the client table.

        This is the one assertion in the suite that reads the response
        context instead of the rendered output: the ticket requires
        database-side filtering and that property is not otherwise
        observable from what the Vendor sees.
        """
        ClientFactory(business_name="Tienda Buscada", municipality="Cali")

        client = _login_vendor()
        response = client.get(reverse("sales:client_search"), {"search": "Buscada"})

        results = response.context["clients"]
        assert isinstance(results, QuerySet)
        assert [c.business_name for c in results] == ["Tienda Buscada"]


class TestRecentClients:
    """With an empty search the Vendor gets their own recent clients (US 12-20).

    "Recent" is the Vendor's own business history: distinct active Clients,
    ordered by the newest of the Vendor's Sales to them that was not
    cancelled, capped at five - the one-tap shortcut for the stores they
    visit often.
    """

    def test_recent_clients_shows_own_client_with_owner_and_municipality(
        self,
    ) -> None:
        """The empty search offers a recent Client with its distinguishing data."""
        vendor = _vendor_with_create_permission()
        recent = ClientFactory(
            business_name="Tienda Donde Vendo",
            first_name="Marcela",
            first_last_name="Quintero",
            municipality="Envigado",
        )
        _sale_at(vendor, recent, hours_ago=1)

        content = (
            _login_as(vendor)
            .get(reverse("sales:client_search"), {"search": ""})
            .content.decode()
        )

        assert "Clientes recientes" in content
        assert "Tienda Donde Vendo" in content
        assert "Marcela Quintero" in content
        assert "Envigado" in content

    def test_recent_clients_should_ignore_sales_of_other_vendors(self) -> None:
        """A Client sold to only by another Vendor is not the Vendor's recent."""
        vendor = _vendor_with_create_permission()
        other_vendor_client = ClientFactory(business_name="Tienda Ajena")
        SaleFactory(client=other_vendor_client)

        content = (
            _login_as(vendor)
            .get(reverse("sales:client_search"), {"search": ""})
            .content.decode()
        )

        assert "Clientes recientes" not in content
        assert "Tienda Ajena" in _client_group(content, "all")

    def test_recent_clients_should_exclude_cancelled_sales(self) -> None:
        """A cancelled Sale never counts as a recent purchase (US 14)."""
        vendor = _vendor_with_create_permission()
        cancelled_only = ClientFactory(business_name="Tienda Solo Anulada")
        SaleFactory(client=cancelled_only, vendor=vendor, status=Sale.Status.CANCELLED)
        active = ClientFactory(business_name="Tienda Con Venta Activa")
        _sale_at(vendor, active, hours_ago=2)

        content = (
            _login_as(vendor)
            .get(reverse("sales:client_search"), {"search": ""})
            .content.decode()
        )

        assert "Tienda Solo Anulada" not in _client_group(content, "recent")
        assert "Tienda Solo Anulada" in _client_group(content, "all")
        assert "Tienda Con Venta Activa" in _client_group(content, "recent")

    def test_recent_clients_should_include_client_whose_latest_sale_was_cancelled(
        self,
    ) -> None:
        """A newer cancelled Sale does not hide the Client's older real sale."""
        vendor = _vendor_with_create_permission()
        with_history = ClientFactory(business_name="Tienda Con Historial")
        _sale_at(vendor, with_history, hours_ago=10)
        SaleFactory(client=with_history, vendor=vendor, status=Sale.Status.CANCELLED)

        content = (
            _login_as(vendor)
            .get(reverse("sales:client_search"), {"search": ""})
            .content.decode()
        )

        assert "Tienda Con Historial" in _client_group(content, "recent")

    def test_recent_clients_should_exclude_inactive_clients(self) -> None:
        """A deactivated Client is not offered even with a recent sale (US 15)."""
        vendor = _vendor_with_create_permission()
        inactive = ClientFactory(business_name="Tienda Cerrada", is_active=False)
        _sale_at(vendor, inactive, hours_ago=1)

        content = (
            _login_as(vendor)
            .get(reverse("sales:client_search"), {"search": ""})
            .content.decode()
        )

        assert "Tienda Cerrada" not in content

    def test_recent_clients_should_be_limited_to_five(self) -> None:
        """Only the five freshest distinct Clients are offered as recents.

        The sixth Client is not dropped from the screen: the same empty
        search now preloads the rest of the active catalog out of the recents
        section (BUG-036 / UIX-036), so it appears in ``Todos los clientes``.
        """
        vendor = _vendor_with_create_permission()
        for hours_ago in range(6):
            sold = ClientFactory(business_name=f"Tienda {hours_ago:02d}")
            _sale_at(vendor, sold, hours_ago=hours_ago)

        content = (
            _login_as(vendor)
            .get(reverse("sales:client_search"), {"search": ""})
            .content.decode()
        )

        recent = _client_group(content, "recent")
        all_clients = _client_group(content, "all")
        for hours_ago in range(5):
            assert f"Tienda {hours_ago:02d}" in recent
        assert "Tienda 05" not in recent
        assert "Tienda 05" in all_clients

    def test_recent_clients_should_show_each_client_once_ordered_by_latest_sale(
        self,
    ) -> None:
        """A frequently visited store appears once, first (US 16-17)."""
        vendor = _vendor_with_create_permission()
        repeat = ClientFactory(business_name="Tienda Frecuente")
        older = ClientFactory(business_name="Tienda Vieja")
        newer = ClientFactory(business_name="Tienda Nueva")
        _sale_at(vendor, repeat, hours_ago=10)
        _sale_at(vendor, older, hours_ago=8)
        _sale_at(vendor, newer, hours_ago=6)
        _sale_at(vendor, repeat, hours_ago=2)

        content = (
            _login_as(vendor)
            .get(reverse("sales:client_search"), {"search": ""})
            .content.decode()
        )

        recent = _client_group(content, "recent")
        assert recent.count(f'data-client-card="{repeat.pk}"') == 1
        assert recent.index("Tienda Frecuente") < recent.index("Tienda Nueva")
        assert recent.index("Tienda Nueva") < recent.index("Tienda Vieja")

    def test_recent_clients_should_disappear_when_the_search_is_not_empty(
        self,
    ) -> None:
        """Typing a search replaces the recents; results and recents never mix."""
        vendor = _vendor_with_create_permission()
        recent = ClientFactory(business_name="Tienda Reciente")
        _sale_at(vendor, recent, hours_ago=1)
        ClientFactory(business_name="Tienda Buscada")

        content = (
            _login_as(vendor)
            .get(reverse("sales:client_search"), {"search": "Buscada"})
            .content.decode()
        )

        assert "Tienda Buscada" in content
        assert "Tienda Reciente" not in content
        assert "Clientes recientes" not in content
        assert "Todos los clientes" not in content

    def test_create_page_should_offer_recent_clients_while_the_search_is_empty(
        self,
    ) -> None:
        """The recents are there on arrival, without the Vendor typing first."""
        vendor = _vendor_with_create_permission()
        recent = ClientFactory(business_name="Tienda Reciente", municipality="Cali")
        _sale_at(vendor, recent, hours_ago=1)

        content = _login_as(vendor).get(reverse("sales:create")).content.decode()

        assert "Clientes recientes" in content
        assert "Tienda Reciente" in content
        assert "Cali" in content

    def test_recent_client_card_should_use_the_standard_selection_flow(
        self,
    ) -> None:
        """A recent card is the same select-client action as a search result."""
        vendor = _vendor_with_create_permission()
        recent = ClientFactory(business_name="Tienda Reciente")
        _sale_at(vendor, recent, hours_ago=1)
        http = _login_as(vendor)

        fragment = http.get(reverse("sales:client_search"), {"search": ""})

        select_url = reverse("sales:select_client", args=[recent.pk])
        assert f'hx-post="{select_url}"' in fragment.content.decode()

        response = http.post(select_url, HTTP_HX_REQUEST="true")

        assert response.status_code == 200
        assert "Productos disponibles" in response.content.decode()
        assert http.session[SESSION_CART_KEY]["client_id"] == str(recent.pk)


class TestPreloadedClientList:
    """The client step preloads the active catalog, not only five recents.

    BUG-036 / UIX-036: a Vendor with no sales history used to see an empty
    screen and had to type before any store appeared. The empty search now
    offers every active Client alphabetically, after the recent shortcut.
    """

    def test_create_page_when_vendor_has_no_sales_should_list_every_active_client(
        self,
    ) -> None:
        """No sales history is no longer an empty screen."""
        ClientFactory(business_name="Beta Tienda")
        ClientFactory(business_name="Alfa Tienda")
        ClientFactory(business_name="Tienda Cerrada", is_active=False)

        content = _login_vendor().get(reverse("sales:create")).content.decode()

        assert "Alfa Tienda" in content
        assert "Beta Tienda" in content
        assert "Tienda Cerrada" not in content
        assert content.index("Alfa Tienda") < content.index("Beta Tienda")

    def test_empty_search_fragment_should_list_the_whole_active_catalog(self) -> None:
        """Clearing the search restores the same full list the page started with."""
        ClientFactory(business_name="Alfa Tienda")
        ClientFactory(business_name="Beta Tienda")
        ClientFactory(business_name="Tienda Cerrada", is_active=False)

        content = (
            _login_as(_vendor_with_create_permission())
            .get(reverse("sales:client_search"), {"search": ""})
            .content.decode()
        )

        assert "Todos los clientes" in content
        assert "Alfa Tienda" in content
        assert "Beta Tienda" in content
        assert "Tienda Cerrada" not in content
        assert content.index("Alfa Tienda") < content.index("Beta Tienda")

    def test_recent_clients_should_not_be_repeated_in_the_alphabetical_list(
        self,
    ) -> None:
        """A store appears once: in recents, never again below the boundary."""
        vendor = _vendor_with_create_permission()
        recent_client = ClientFactory(business_name="Tienda Reciente")
        ClientFactory(business_name="Tienda Nueva")
        _sale_at(vendor, recent_client, hours_ago=1)

        content = (
            _login_as(vendor)
            .get(reverse("sales:client_search"), {"search": ""})
            .content.decode()
        )

        recent_group = _client_group(content, "recent")
        all_clients = _client_group(content, "all")
        assert recent_group.count(f'data-client-card="{recent_client.pk}"') == 1
        assert all_clients.count(f'data-client-card="{recent_client.pk}"') == 0
        assert "Tienda Nueva" in all_clients

    def test_each_client_card_should_be_one_compact_selection_button(
        self,
    ) -> None:
        """The selector keeps only the identification cues and the tap target."""
        client_obj = ClientFactory(
            business_name="BitGames",
            code="CLI-01",
            first_name="Alejandro",
            second_name="José",
            first_last_name="Florez",
            second_last_name="Gómez",
            municipality="SAN ANDRÉS",
            nit="9001234568",
            phone="+573147568859",
            address="Calle 1 # 2-3",
            contact_info="Local esquinero",
        )

        body = page_body(_login_vendor().get(reverse("sales:create")).content.decode())
        select_url = reverse("sales:select_client", args=[client_obj.pk])
        opening_tag = _opening_tag_with(body, f'hx-post="{select_url}"')

        assert opening_tag.startswith("<button")
        assert 'hx-target="#sale-workspace"' in opening_tag
        assert 'hx-swap="innerHTML"' in opening_tag
        assert 'hx-select="unset"' in opening_tag
        assert 'aria-label="Seleccionar cliente: BitGames"' in opening_tag
        assert "min-h-[44px]" in opening_tag

        card_start = body.index(f'hx-post="{select_url}"')
        card = body[card_start : body.index("</button>", card_start)]
        assert "BitGames" in card
        assert "CLI-01" in card
        assert "Alejandro Florez" in card
        assert "José" not in card
        assert "San Andrés" in card
        assert "NIT 900.123.456" in card
        assert "Seleccionar" in card
        assert "<svg" in card
        assert "Teléfono:" not in card
        assert "+573147568859" not in card
        assert "Calle 1 # 2-3" not in card
        assert "Local esquinero" not in card

    def test_sale_card_should_omit_empty_optional_identifiers(self) -> None:
        """No code, municipality or NIT leaves no empty meta line behind."""
        client_obj = ClientFactory(
            business_name="Solo Tienda",
            code="",
            first_name="Ana",
            first_last_name="Diaz",
            municipality="",
            nit="",
            phone="",
            address="",
            contact_info="",
        )

        body = page_body(_login_vendor().get(reverse("sales:create")).content.decode())
        select_url = reverse("sales:select_client", args=[client_obj.pk])
        card_start = body.index(f'hx-post="{select_url}"')
        card = body[card_start : body.index("</button>", card_start)]

        assert "Solo Tienda" in card
        assert "Ana Diaz" in card
        assert "NIT" not in card
        assert "Teléfono:" not in card

    def test_search_form_should_turn_enter_into_the_live_search(self) -> None:
        """Enter must run the fragment request, never navigate away (BUG-036).

        The form owns the submit event in its trigger list; without it the
        browser falls back to a boosted GET of ``/registrar/?search=...``,
        which the create page ignores and which makes a search that worked
        while typing look broken the moment the Vendor confirms it.
        """
        body = page_body(_login_vendor().get(reverse("sales:create")).content.decode())
        search_tag = _opening_tag_with(
            body, f'hx-get="{reverse("sales:client_search")}"'
        )

        assert 'hx-trigger="input changed delay:300ms, search, submit"' in search_tag
        assert 'hx-target="#client-results"' in search_tag
        assert 'hx-select="unset"' in search_tag
        assert 'placeholder="Buscar por nombre, código o zona..."' in body


class TestClientSelection:
    """Selecting a Client sets up the in-progress sale for that Client."""

    def test_select_client_sets_the_cart_client(self) -> None:
        """Selecting a client starts a sale workspace for that client."""
        client_obj = ClientFactory(business_name="Tienda Grande")
        client = _login_vendor()

        response = client.post(
            reverse("sales:select_client", args=[client_obj.pk]),
            HTTP_HX_REQUEST="true",
        )

        assert response.status_code == 200
        content = response.content.decode()
        assert "Tienda Grande" in content
        assert "Productos disponibles" in content

    def test_select_only_active_client(self) -> None:
        """A deactivated client cannot be selected (BR-002)."""
        inactive = ClientFactory(business_name="Tienda Cerrada", is_active=False)
        client = _login_vendor()

        response = client.post(reverse("sales:select_client", args=[inactive.pk]))

        assert response.status_code == 302
        assert "Este cliente está desactivado" in " ".join(
            m.message for m in client.get(reverse("sales:create")).context["messages"]
        )


class TestProductList:
    """Product list shows only sellable Products with resolved prices."""

    def _selected_client_cart(self, client: HttpClient, client_obj: Client) -> None:
        """Select ``client_obj`` through the real view to set up the cart."""
        client.post(reverse("sales:select_client", args=[client_obj.pk]))

    def test_product_list_shows_resolved_price(self) -> None:
        """Each product shows its resolved COP price for the client."""
        client_obj = ClientFactory(price_list=_default_pricelist())
        product = ProductFactory(name="Papas Limón")
        add_pricelist_item(client_obj.price_list, product, 1500)
        client = _login_vendor()
        self._selected_client_cart(client, client_obj)

        response = client.get(reverse("sales:products"))

        content = response.content.decode()
        assert "Papas Limón" in content
        assert "$ 1.500" in content

    def test_product_list_excludes_products_without_price(self) -> None:
        """A product without a resolvable price is not offered (BR-006)."""
        client_obj = ClientFactory(price_list=_default_pricelist())
        priced = ProductFactory(name="Papas Limón")
        ProductFactory(name="Papas Sin Precio")
        add_pricelist_item(client_obj.price_list, priced, 1500)
        client = _login_vendor()
        self._selected_client_cart(client, client_obj)

        response = client.get(reverse("sales:products"))

        content = response.content.decode()
        assert "Papas Limón" in content
        assert "Papas Sin Precio" not in content

    def test_product_list_excludes_inactive_products(self) -> None:
        """A deactivated product is never offered even if it has a price."""
        client_obj = ClientFactory(price_list=_default_pricelist())
        inactive = ProductFactory(name="Papas Retiradas", is_active=False)
        add_pricelist_item(client_obj.price_list, inactive, 1500)
        client = _login_vendor()
        self._selected_client_cart(client, client_obj)

        response = client.get(reverse("sales:products"))

        assert "Papas Retiradas" not in response.content.decode()


class TestVendorAvailability:
    """The informational stock figures the Vendor sees while selling (S10)."""

    def test_product_row_when_controlled_should_show_its_balance(self) -> None:
        """A controlled Product shows what is physically there, in whole units."""
        http, product, _ = _vendor_selling_one_product(stock=1250)

        content = http.get(reverse("sales:products")).content.decode()

        assert "Disponible: 1.250" in _product_row(content, product)

    def test_product_row_when_empty_should_show_agotado_and_disable_adding(
        self,
    ) -> None:
        """Zero reads "Agotado" and the tap control is offered disabled."""
        http, product, _ = _vendor_selling_one_product(stock=0)

        content = http.get(reverse("sales:products")).content.decode()
        row = _product_row(content, product)
        add_button = submit_button_opening_tag(row, label="+ Agregar")

        assert "Agotado" in row
        assert "Disponible:" not in row
        assert re.search(r"\sdisabled(?=[\s>])", add_button) is not None

    def test_product_row_when_uncontrolled_should_show_no_figure_and_keep_adding(
        self,
    ) -> None:
        """No control means unknown stock: no number is invented, adding stays open."""
        http, product, _ = _vendor_selling_one_product(stock=None)

        content = http.get(reverse("sales:products")).content.decode()
        row = _product_row(content, product)
        add_button = submit_button_opening_tag(row, label="+ Agregar")

        assert "Disponible:" not in row
        assert "Agotado" not in row
        assert re.search(r"\sdisabled(?=[\s>])", add_button) is None

    def test_cart_line_should_omit_the_internal_stock_arithmetic(self) -> None:
        """UIX-039 removed the two raw stock figures from the order line.

        The physical balance and the units still addable are internal
        arithmetic; the Vendor gets the compact stepper instead, and the
        catalog row keeps the one "Disponible" figure that is useful.
        """
        http, product, _ = _vendor_selling_one_product(stock=12)

        content = http.post(
            reverse("sales:add_item"),
            {"product": str(product.pk), "quantity": "5"},
        ).content.decode()

        assert "Existencia:" not in content
        assert "Disponible para esta línea" not in content
        note_tag = _opening_tag_with(content, f'id="line-limit-{product.pk}"')
        assert "hidden" in note_tag
        assert "Disponible: 12" in _product_row(content, product)

    def test_cart_line_when_the_balance_reaches_zero_should_read_agotado(
        self,
    ) -> None:
        """A consumed balance is re-read and the line warns it is exhausted."""
        http, product, _ = _vendor_selling_one_product(stock=2)
        http.post(
            reverse("sales:add_item"),
            {"product": str(product.pk), "quantity": "1"},
        )
        register_loss(product, quantity=2, actor=cast(User, AdministratorFactory()))

        content = http.post(
            reverse("sales:add_item"),
            {"product": str(product.pk), "quantity": "1", "seq": "2"},
        ).content.decode()

        assert "Agotado" in content
        assert "Máximo disponible: 2" not in content
        assert "Existencia:" not in content
        assert "Disponible para esta línea" not in content

    def test_the_catalog_row_should_refresh_on_every_server_render(self) -> None:
        """Adding, retyping and removing all send the row back with fresh state."""
        http, product, client_obj = _vendor_selling_one_product(stock=12)

        tapped = http.post(
            reverse("sales:add_item"), {"product": str(product.pk), "delta": "1"}
        ).content.decode()
        assert 'hx-swap-oob="outerHTML"' in _product_row(tapped, product)
        assert "catalogLineQuantity(1, 0, 12)" in tapped

        retyped = http.post(
            reverse("sales:add_item"),
            {"product": str(product.pk), "quantity": "9", "seq": "2"},
        ).content.decode()
        assert "catalogLineQuantity(9, 2, 12)" in retyped

        # A second line stays in the cart, so the removal proves the removed
        # Product's catalog row is the one re-read, not a whole-list companion.
        survivor = ProductFactory(name="Gaseosa 400ml")
        activate_stock_control(
            survivor, count=8, actor=cast(User, AdministratorFactory())
        )
        add_pricelist_item(client_obj.price_list, survivor, 2000)
        http.post(
            reverse("sales:add_item"),
            {"product": str(survivor.pk), "quantity": "2"},
        )
        removed = http.post(
            reverse("sales:remove_item", args=[product.pk]), {"seq": "3"}
        ).content.decode()

        assert 'name="quantity" value="9"' not in removed
        assert "catalogLineQuantity(" not in _product_row(removed, product)
        assert "Disponible: 12" in _product_row(removed, product)
        assert "+ Agregar" in _product_row(removed, product)

    def test_cart_line_at_the_whole_balance_should_disable_the_plus(
        self,
    ) -> None:
        """At the balance the stepper reaches its limit and says so briefly."""
        http, product, _ = _vendor_selling_one_product(stock=12)

        content = http.post(
            reverse("sales:add_item"),
            {"product": str(product.pk), "quantity": "12"},
        ).content.decode()

        assert "Máximo disponible: 12" in content
        assert "cartLineQuantity(12, 0, 12)" in content
        assert "catalogLineQuantity(12, 0, 12)" in content
        assert "Disponible para esta línea" not in content

    def test_a_stale_line_above_the_balance_should_still_use_the_real_stock(
        self,
    ) -> None:
        """An inherited overflow never becomes the ceiling of the next edit.

        The direct POST bypasses the browser clamp on purpose: the server still
        renders the persisted 15, but both components are bounded by the real
        balance (10), so the next typed value clamps to 10.
        """
        http, product, _ = _vendor_selling_one_product(stock=10)

        content = http.post(
            reverse("sales:add_item"),
            {"product": str(product.pk), "quantity": "15"},
        ).content.decode()

        assert "Máximo disponible: 10" in content
        assert "cartLineQuantity(15, 0, 10)" in content
        assert "catalogLineQuantity(15, 0, 10)" in content
        assert 'name="quantity" value="15"' in content
        assert "Disponible para esta línea" not in content

    def test_cart_line_when_uncontrolled_should_show_no_limit(self) -> None:
        """No control means no balance, so no limit note is invented."""
        http, product, _ = _vendor_selling_one_product(stock=None)

        content = http.post(
            reverse("sales:add_item"),
            {"product": str(product.pk), "quantity": "2"},
        ).content.decode()

        assert "Existencia:" not in content
        assert "Disponible para esta línea" not in content
        assert "Máximo disponible:" not in content
        assert "catalogLineQuantity(2, 0, 999)" in content

    def test_availability_should_reserve_nothing_for_a_second_cart(self) -> None:
        """The balance stays visible to another Vendor: no hold, no decrement."""
        first, product, client_obj = _vendor_selling_one_product(stock=12)
        first.post(
            reverse("sales:add_item"), {"product": str(product.pk), "quantity": "5"}
        )

        other = cast(User, VendorFactory())
        other.user_permissions.add(*Permission.objects.filter(codename="sales.create"))
        second = _login_as(other)
        second.post(reverse("sales:select_client", args=[client_obj.pk]))

        content = second.get(reverse("sales:products")).content.decode()

        assert "Disponible: 12" in _product_row(content, product)

    def test_confirm_over_the_balance_should_be_rejected_naming_the_shortfall(
        self,
    ) -> None:
        """The server check stays the authority: no Sale, the missing units named."""
        http, product, _ = _vendor_selling_one_product(stock=10)
        http.post(
            reverse("sales:add_item"), {"product": str(product.pk), "quantity": "15"}
        )

        response = http.post(reverse("sales:confirm"))

        assert response.status_code == 302
        assert response["Location"] == reverse("sales:create")
        assert Sale.objects.count() == 0
        screen = http.get(reverse("sales:create")).content.decode()
        assert "existencias insuficientes" in screen
        assert "faltante 5" in screen

    def test_the_listing_should_read_the_whole_set_once(self) -> None:
        """The availability query does not grow with the number of products."""
        http, _, client_obj = _vendor_selling_one_product(stock=5)

        with CaptureQueriesContext(connection) as small:
            assert http.get(reverse("sales:products")).status_code == 200
        small_reads = _inventory_reads(small)
        for index in range(4):
            extra = ProductFactory(name=f"Papas Extra {index}")
            add_pricelist_item(client_obj.price_list, extra, 1500)
        with CaptureQueriesContext(connection) as large:
            assert http.get(reverse("sales:products")).status_code == 200
        large_reads = _inventory_reads(large)

        # One whole-set read per listing render, whatever the catalog size,
        # and none for the cart summary this fragment does not render.
        assert len(small_reads) == 1
        assert len(large_reads) == 1

    def test_the_cart_summary_should_read_the_whole_set_once(self) -> None:
        """The stock snapshot never costs a query per line.

        The cart summary already resolves prices line by line (a shipped
        pricing concern this ticket does not touch), so the proof is scoped to
        the inventory read: one statement per cart render, whatever the number
        of cart lines, and never one per Product. The catalog row UIX-039 sends
        back with each response reuses the same snapshot, so it adds none.
        """
        http, first, client_obj = _vendor_selling_one_product(stock=5)
        extras = [ProductFactory(name=f"Papas {index}") for index in range(4)]
        for extra in extras:
            add_pricelist_item(client_obj.price_list, extra, 1500)
        http.post(
            reverse("sales:add_item"), {"product": str(first.pk), "quantity": "2"}
        )

        with CaptureQueriesContext(connection) as one_line:
            assert (
                http.post(
                    reverse("sales:add_item"),
                    {"product": str(first.pk), "quantity": "3", "seq": "2"},
                ).status_code
                == 200
            )
        one_line_reads = _inventory_reads(one_line)
        for extra in extras:
            http.post(
                reverse("sales:add_item"), {"product": str(extra.pk), "quantity": "1"}
            )
        with CaptureQueriesContext(connection) as five_lines:
            assert (
                http.post(
                    reverse("sales:add_item"),
                    {"product": str(first.pk), "quantity": "4", "seq": "3"},
                ).status_code
                == 200
            )
        five_line_reads = _inventory_reads(five_lines)

        # One render per submission: the validation summary pays no inventory
        # read, and the fragment that draws the cart pays exactly one for the
        # whole set - the captured SQL names every carted Product once and no
        # Product twice, whatever the number of lines.
        assert len(one_line_reads) == 1
        assert len(five_line_reads) == 1

    def test_the_read_only_catalog_should_show_no_availability(self) -> None:
        """``products:list`` is independent: it names Products and nothing else."""
        http, product, _ = _vendor_selling_one_product(stock=12)

        screen = page_body(http.get(reverse("products:list")).content.decode())

        assert product.name in screen
        assert "Disponible:" not in screen
        assert "Existencia:" not in screen


class TestAddItemAndCart:
    """Adding items builds the running total via the session cart."""

    def _select_client(self, client: HttpClient, client_obj: Client) -> None:
        client.post(reverse("sales:select_client", args=[client_obj.pk]))

    def test_add_item_shows_running_total(self) -> None:
        """Adding a quantity updates the cart's running total."""
        client_obj = ClientFactory(price_list=_default_pricelist())
        product = ProductFactory(name="Papas Limón")
        add_pricelist_item(client_obj.price_list, product, 1500)
        client = _login_vendor()
        self._select_client(client, client_obj)

        response = client.post(
            reverse("sales:add_item"),
            {"product": str(product.pk), "quantity": "3"},
        )

        content = response.content.decode()
        assert "Papas Limón" in content
        assert 'name="quantity" value="3"' in content
        assert "$ 4.500" in content
        assert "Confirmar venta" in content

    def test_total_accumulates_across_multiple_lines(self) -> None:
        """Purchase of multiple products sums the running total correctly."""
        client_obj = ClientFactory(price_list=_default_pricelist())
        p1 = ProductFactory(name="Papas Limón")
        p2 = ProductFactory(name="Papas BBQ")
        add_pricelist_item(client_obj.price_list, p1, 1500)
        add_pricelist_item(client_obj.price_list, p2, 2000)
        client = _login_vendor()
        self._select_client(client, client_obj)

        client.post(reverse("sales:add_item"), {"product": str(p1.pk), "quantity": "2"})
        response = client.post(
            reverse("sales:add_item"),
            {"product": str(p2.pk), "quantity": "1"},
        )

        content = response.content.decode()
        assert "$ 5.000" in content

    def test_remove_item_recomputes_total(self) -> None:
        """Removing a product line recomputes the running total."""
        client_obj = ClientFactory(price_list=_default_pricelist())
        p1 = ProductFactory(name="Papas Limón")
        add_pricelist_item(client_obj.price_list, p1, 1500)
        client = _login_vendor()
        self._select_client(client, client_obj)
        client.post(reverse("sales:add_item"), {"product": str(p1.pk), "quantity": "2"})

        response = client.post(reverse("sales:remove_item", args=[p1.pk]))

        content = response.content.decode()
        assert "Agrega productos a la venta." in content
        assert "$ 0" in content


class TestAddItemValidation:
    """Invalid add-item submissions return 400 with visible form errors."""

    def _select_client(self, client: HttpClient, client_obj: Client) -> None:
        client.post(reverse("sales:select_client", args=[client_obj.pk]))

    def test_add_item_with_invalid_uuid_returns_400(self) -> None:
        """A non-UUID product value is rejected with a form error."""
        client_obj = ClientFactory(price_list=_default_pricelist())
        client = _login_vendor()
        self._select_client(client, client_obj)

        response = client.post(
            reverse("sales:add_item"),
            {"product": "not-a-uuid", "quantity": "1"},
        )

        assert response.status_code == 400
        content = response.content.decode()
        assert "Ingrese un UUID válido." in content

    def test_add_item_with_zero_quantity_returns_400(self) -> None:
        """A quantity below the minimum is rejected with a form error."""
        client_obj = ClientFactory(price_list=_default_pricelist())
        product = ProductFactory()
        add_pricelist_item(client_obj.price_list, product, 1500)
        client = _login_vendor()
        self._select_client(client, client_obj)

        response = client.post(
            reverse("sales:add_item"),
            {"product": str(product.pk), "quantity": "0"},
        )

        assert response.status_code == 400
        content = response.content.decode()
        assert "Asegúrese de que este valor sea mayor o igual a 1." in content

    def test_add_item_with_missing_product_returns_400(self) -> None:
        """A missing product field is rejected with a form error."""
        client_obj = ClientFactory(price_list=_default_pricelist())
        client = _login_vendor()
        self._select_client(client, client_obj)

        response = client.post(
            reverse("sales:add_item"),
            {"quantity": "1"},
        )

        assert response.status_code == 400

    def test_add_item_without_quantity_or_delta_returns_400(self) -> None:
        """A submission asking for neither shape is rejected with a form error.

        The endpoint takes either an exact quantity (the cart controls) or a
        relative increment (a catalog tap); with neither there is nothing to
        apply to the line.
        """
        client_obj = ClientFactory(price_list=_default_pricelist())
        product = ProductFactory()
        client = _login_vendor()
        self._select_client(client, client_obj)

        response = client.post(
            reverse("sales:add_item"),
            {"product": str(product.pk)},
        )

        assert response.status_code == 400
        assert "Indica la cantidad de unidades" in response.content.decode()


class TestConfirmSale:
    """Confirming registers the sale atomically and shows the receipt."""

    def test_confirm_creates_sale_and_receipt(self) -> None:
        """A complete flow creates a Sale, items, and a numbered Receipt."""
        client_obj = ClientFactory(price_list=_default_pricelist())
        product = ProductFactory(name="Papas Limón")
        add_pricelist_item(client_obj.price_list, product, 1500)
        client = _login_vendor()
        client.post(reverse("sales:select_client", args=[client_obj.pk]))
        client.post(
            reverse("sales:add_item"),
            {"product": str(product.pk), "quantity": "2"},
        )

        response = client.post(reverse("sales:confirm"))

        assert response.status_code == 302
        sale = Sale.objects.get(vendor__email=VENDOR_EMAIL)
        assert sale.client == client_obj
        assert sale.total == 3000
        assert sale.items.count() == 1
        assert sale.receipt is not None
        assert sale.receipt.number.startswith(f"{sale.created_at.year}-")
        assert sale.payment_method == Sale.PaymentMethod.CASH
        assert sale.items.get().product_name == "Papas Limón"

        created_page = client.get(response["Location"])
        content = created_page.content.decode()
        assert sale.receipt.number in content
        assert "Venta registrada" in content

    def test_confirm_reuses_the_cart_idempotency_key(self) -> None:
        """A repeated confirmation does not register a second sale."""
        client_obj = ClientFactory(price_list=_default_pricelist())
        product = ProductFactory(name="Papas Limón")
        add_pricelist_item(client_obj.price_list, product, 1500)
        client = _login_vendor()
        client.post(reverse("sales:select_client", args=[client_obj.pk]))
        client.post(
            reverse("sales:add_item"),
            {"product": str(product.pk), "quantity": "2"},
        )
        cart_key = client.session[SESSION_CART_KEY]["idempotency_key"]
        assert cart_key

        first = client.post(reverse("sales:confirm"))
        assert first.status_code == 302
        sale = Sale.objects.get(vendor__email=VENDOR_EMAIL)
        assert sale.idempotency_key == cart_key

        # Retrying the same confirmation (double tap, refresh) after the cart
        # is gone must not resurrect the sale: the key is retired with it.
        second = client.post(reverse("sales:confirm"))
        assert second.status_code == 302
        assert Sale.objects.count() == 1
        assert Receipt.objects.count() == 1
        assert (
            AuditLog.objects.filter(action=AuditLog.Action.SALE_REGISTERED).count() == 1
        )

    def test_confirm_retires_the_cart_after_a_deactivated_client(self) -> None:
        """A blocked confirmation drops the cart, key included.

        The Vendor has to pick another Client, and the discarded cart must not
        leave a live key behind that a later cart could inherit.
        """
        client_obj = ClientFactory(price_list=_default_pricelist())
        product = ProductFactory(name="Papas Limón")
        add_pricelist_item(client_obj.price_list, product, 1500)
        client = _login_vendor()
        client.post(reverse("sales:select_client", args=[client_obj.pk]))
        client.post(
            reverse("sales:add_item"),
            {"product": str(product.pk), "quantity": "2"},
        )

        deactivate_client(client_obj)
        response = client.post(reverse("sales:confirm"))
        assert response.status_code == 302
        assert not Sale.objects.exists()
        assert SESSION_CART_KEY not in client.session

    def test_confirm_keeps_the_key_when_the_price_cannot_be_resolved(self) -> None:
        """A pre-registration refusal keeps the cart and its key.

        The unavailable-line guard runs before any attempt is created, so
        there is nothing terminal to retire and the retry still dedupes.
        """
        client_obj = ClientFactory(price_list=_default_pricelist())
        product = ProductFactory(name="Papas Limón")
        add_pricelist_item(client_obj.price_list, product, 1500)
        client = _login_vendor()
        client.post(reverse("sales:select_client", args=[client_obj.pk]))
        client.post(
            reverse("sales:add_item"),
            {"product": str(product.pk), "quantity": "2"},
        )
        cart_key = client.session[SESSION_CART_KEY]["idempotency_key"]

        PriceListItem.objects.filter(
            price_list=client_obj.price_list, product=product
        ).delete()

        response = client.post(reverse("sales:confirm"))
        assert response.status_code == 302
        assert not Sale.objects.exists()
        assert client.session[SESSION_CART_KEY]["idempotency_key"] == cart_key
        assert not SaleConfirmationAttempt.objects.exists()

    def test_confirm_shows_empty_cart_error_without_items(self) -> None:
        """Confirming with an empty cart is rejected with a clear message."""
        client_obj = ClientFactory(price_list=_default_pricelist())
        client = _login_vendor()
        client.post(reverse("sales:select_client", args=[client_obj.pk]))

        response = client.post(reverse("sales:confirm"))

        assert response.status_code == 302
        assert Sale.objects.filter(vendor__email=VENDOR_EMAIL).count() == 0

    def test_confirm_without_client_redirects(self) -> None:
        """Confirming before selecting a client redirects to the start."""
        client = _login_vendor()
        response = client.post(reverse("sales:confirm"))
        assert response.status_code == 302
        assert Sale.objects.count() == 0


class TestClientDeactivationAtConfirmation:
    """Client is re-validated as active at confirmation time (US 37-38)."""

    def test_deactivated_client_blocks_the_sale_with_error(self) -> None:
        """A client deactivated after selection blocks the sale with an error."""
        client_obj = ClientFactory(price_list=_default_pricelist())
        product = ProductFactory(name="Papas Limón")
        add_pricelist_item(client_obj.price_list, product, 1500)
        client = _login_vendor()
        client.post(reverse("sales:select_client", args=[client_obj.pk]))
        client.post(
            reverse("sales:add_item"),
            {"product": str(product.pk), "quantity": "1"},
        )

        # Deactivate between selection and confirmation
        client_obj.is_active = False
        client_obj.save(update_fields=["is_active"])

        response = client.post(reverse("sales:confirm"))

        assert response.status_code == 302
        assert Sale.objects.count() == 0
        create_page = client.get(response["Location"])
        content = " ".join(m.message for m in create_page.context["messages"])
        assert client_obj.business_name in content
        assert "desactivado" in content


class TestUnavailableProductAtConfirm:
    """A Product that loses its price before confirmation blocks the sale."""

    def test_unavailable_carted_product_blocks_confirm_with_error(self) -> None:
        """A carted Product deactivated before confirm blocks, not silences."""
        client_obj = ClientFactory(price_list=_default_pricelist())
        product = ProductFactory(name="Papas Limón")
        add_pricelist_item(client_obj.price_list, product, 1500)
        client = _login_vendor()
        client.post(reverse("sales:select_client", args=[client_obj.pk]))
        client.post(
            reverse("sales:add_item"),
            {"product": str(product.pk), "quantity": "2"},
        )

        # Deactivate the product (loses its resolvable price) before confirm
        product.is_active = False
        product.save(update_fields=["is_active"])

        response = client.post(reverse("sales:confirm"))

        assert response.status_code == 302
        assert Sale.objects.count() == 0
        create_page = client.get(response["Location"])
        content = create_page.content.decode()
        assert "Papas Limón" in content
        assert "quitarse de la venta" in content


class TestUnresolvablePriceErrorAtConfirm:
    """UnresolvablePriceError during register_sale is surfaced gracefully."""

    def test_price_removed_after_cart_blocks_confirm_with_error(self) -> None:
        """A product whose price is removed from the pricelist blocks confirm.

        Unlike the unavailable-product test (which deactivates the product),
        this scenario has an active product whose price simply disappears
        from both the client's list and the default list between cart
        construction and register_sale(). register_sale() re-resolves the
        price and raises UnresolvablePriceError; the view must catch it,
        show a clear message, and create no Sale/SaleItem/Receipt.
        """
        client_obj = ClientFactory(price_list=_default_pricelist())
        product = ProductFactory(name="Papas Limón")
        add_pricelist_item(client_obj.price_list, product, 1500)
        client = _login_vendor()
        client.post(reverse("sales:select_client", args=[client_obj.pk]))
        client.post(
            reverse("sales:add_item"),
            {"product": str(product.pk), "quantity": "2"},
        )

        # Remove the price from the client's list (product stays active)
        PriceListItem.objects.filter(
            price_list=client_obj.price_list, product=product
        ).delete()

        response = client.post(reverse("sales:confirm"))

        assert response.status_code == 302
        assert Sale.objects.count() == 0
        assert Receipt.objects.count() == 0
        create_page = client.get(response["Location"])
        content = create_page.content.decode()
        assert "Papas Limón" in content
        assert "precio" in content.lower()

    def test_receipt_is_rendered_from_frozen_data_at_read_time(self) -> None:
        """No HTML is stored; the receipt is rendered from the frozen copies."""
        client_obj = ClientFactory(price_list=_default_pricelist())
        product = ProductFactory(name="Papas Limón", code="PAP-LIM")
        add_pricelist_item(client_obj.price_list, product, 1500)
        client = _login_vendor()
        client.post(reverse("sales:select_client", args=[client_obj.pk]))
        client.post(
            reverse("sales:add_item"),
            {"product": str(product.pk), "quantity": "2"},
        )

        client.post(reverse("sales:confirm"))

        sale = Sale.objects.get(vendor__email=VENDOR_EMAIL)
        assert not hasattr(sale.receipt, "html_content")
        assert sale.items.get().product_name == "Papas Limón"

        receipt_page = client.get(reverse("sales:created", args=[sale.pk]))
        content = receipt_page.content.decode()
        assert sale.receipt.number in content
        assert "Papas Limón" in content

    def test_receipt_keeps_the_frozen_product_name_after_a_rename(self) -> None:
        """A product renamed after the sale does not rewrite the issued receipt."""
        client_obj = ClientFactory(price_list=_default_pricelist())
        product = ProductFactory(name="Papas Limón", code="PAP-LIM")
        add_pricelist_item(client_obj.price_list, product, 1500)
        client = _login_vendor()
        client.post(reverse("sales:select_client", args=[client_obj.pk]))
        client.post(
            reverse("sales:add_item"),
            {"product": str(product.pk), "quantity": "2"},
        )
        client.post(reverse("sales:confirm"))
        sale = Sale.objects.get(vendor__email=VENDOR_EMAIL)

        renamed = Product.objects.get(pk=product.pk)
        renamed.name = "Papas Original"
        renamed.save(update_fields=["name"])

        receipt_page = client.get(reverse("sales:created", args=[sale.pk]))
        content = receipt_page.content.decode()
        assert "Papas Limón" in content
        assert "Papas Original" not in content


class TestChangeClient:
    """Changing the client resets the in-progress sale to pick another."""

    def test_change_client_clears_cart_and_starts_search(self) -> None:
        """Changing the client clears the cart and shows the search step."""
        client_obj = ClientFactory(price_list=_default_pricelist())
        product = ProductFactory(name="Papas Limón")
        add_pricelist_item(client_obj.price_list, product, 1500)
        client = _login_vendor()
        client.post(reverse("sales:select_client", args=[client_obj.pk]))
        client.post(
            reverse("sales:add_item"),
            {"product": str(product.pk), "quantity": "1"},
        )

        response = client.post(reverse("sales:change_client"), {"confirm": "1"})

        assert response.status_code == 302
        create_page = client.get(response["Location"])
        content = create_page.content.decode()
        assert "Selecciona un cliente" in content

    def test_when_a_client_is_selected_should_the_whole_card_be_the_change_trigger(
        self,
    ) -> None:
        """The card is one large touch target, not a tiny text link (BUG-035).

        A Vendor works one-handed on a phone, so the whole client card is the
        control (well above the 44x44 px minimum), with the "Cambiar" label
        and a chevron as its affordance. It is a single button, so a tap
        anywhere in the card starts the same request.
        """
        client_obj = ClientFactory(
            price_list=_default_pricelist(), business_name="BitGames"
        )
        client = _login_vendor()
        client.post(reverse("sales:select_client", args=[client_obj.pk]))

        body = page_body(client.get(reverse("sales:create")).content.decode())

        change_url = reverse("sales:change_client")
        assert body.count(f'hx-post="{change_url}"') == 1
        card_start = body.index(f'hx-post="{change_url}"')
        opening_start = body.rindex("<button", 0, card_start)
        card = body[opening_start : body.index("</button>", card_start)]
        opening_tag = card[: card.index(">") + 1]

        assert "w-full" in opening_tag
        assert "min-h-[44px]" in opening_tag
        assert "active:bg-" in opening_tag
        assert 'aria-label="Cambiar cliente: BitGames"' in opening_tag
        assert 'hx-select="unset"' in opening_tag
        assert "Cambiar" in card
        assert "<svg" in card

    def test_when_htmx_sends_the_shell_csrf_header_should_changing_the_client_succeed(
        self,
    ) -> None:
        """The header the shell renders is the one Django accepts (BUG-035).

        Django's test client skips CSRF verification by default, which is why
        the broken trigger passed the suite. This client enforces it: the same
        request is refused without the header and accepted with the cookie's
        token in it, exactly as the shell's ``hx-headers`` supplies it on
        every request.
        """
        client_obj = ClientFactory(price_list=_default_pricelist())
        _vendor_with_create_permission()
        http = HttpClient(enforce_csrf_checks=True)
        assert http.login(email=VENDOR_EMAIL, password=VENDOR_PASSWORD)
        http.get(reverse("sales:create"))
        token = http.cookies["csrftoken"].value
        assert token
        assert (
            http.post(
                reverse("sales:select_client", args=[client_obj.pk]),
                HTTP_HX_REQUEST="true",
                HTTP_X_CSRFTOKEN=token,
            ).status_code
            == 200
        )

        change_url = reverse("sales:change_client")
        assert http.post(change_url, HTTP_HX_REQUEST="true").status_code == 403

        response = http.post(
            change_url,
            HTTP_HX_REQUEST="true",
            HTTP_X_CSRFTOKEN=token,
        )

        assert response.status_code == 200
        content = response.content.decode()
        assert "Selecciona un cliente" in content
        assert "<!DOCTYPE html>" not in content


class TestFragmentTriggersOptOutOfShellSelect:
    """The flow's intra-page requests must ignore the shell's page select.

    The shell declares ``hx-select="#main-content"`` on ``<body>`` so a boosted
    navigation swaps only that region. HTMX inherits the attribute into
    explicit ``hx-get``/``hx-post`` triggers too; a fragment response has no
    ``#main-content``, so without ``hx-select="unset"`` the selection is empty
    and the target is blanked (BUG-057). These are the flow's fragment
    triggers, rendered by the real views.
    """

    def test_when_the_client_step_is_rendered_should_its_triggers_unset_the_select(
        self,
    ) -> None:
        """The search form and every Client card opt out of the shell select."""
        client_obj = ClientFactory(
            price_list=_default_pricelist(), business_name="BitGames"
        )
        http = _login_vendor()

        body = page_body(http.get(reverse("sales:create")).content.decode())
        search_tag = _opening_tag_with(
            body, f'hx-get="{reverse("sales:client_search")}"'
        )
        assert 'hx-select="unset"' in search_tag

        results = http.get(
            reverse("sales:client_search"),
            {"search": "BitGames"},
            HTTP_HX_REQUEST="true",
        ).content.decode()
        select_tag = _opening_tag_with(
            results,
            f'hx-post="{reverse("sales:select_client", args=[client_obj.pk])}"',
        )
        assert 'hx-select="unset"' in select_tag

    def test_when_the_workspace_is_rendered_should_its_triggers_unset_the_select(
        self,
    ) -> None:
        """Change, product search and catalog add all opt out of the select."""
        client_obj = ClientFactory(price_list=_default_pricelist())
        product = ProductFactory(name="Papas Limón")
        add_pricelist_item(client_obj.price_list, product, 1500)
        http = _login_vendor()
        http.post(reverse("sales:select_client", args=[client_obj.pk]))

        body = page_body(http.get(reverse("sales:create")).content.decode())
        for marker in (
            f'hx-post="{reverse("sales:change_client")}"',
            f'hx-get="{reverse("sales:products")}"',
            f'hx-post="{reverse("sales:add_item")}"',
        ):
            tag = _opening_tag_with(body, marker)
            assert 'hx-select="unset"' in tag, marker

    def test_when_the_cart_is_rendered_should_its_forms_unset_the_select(
        self,
    ) -> None:
        """Every cart-editing form targets a fragment, so none inherits select."""
        client_obj = ClientFactory(price_list=_default_pricelist())
        product = ProductFactory(name="Papas Limón")
        add_pricelist_item(client_obj.price_list, product, 1500)
        http = _login_vendor()
        http.post(reverse("sales:select_client", args=[client_obj.pk]))
        http.post(
            reverse("sales:add_item"),
            {"product": str(product.pk), "quantity": "1"},
        )

        body = page_body(http.get(reverse("sales:create")).content.decode())
        cart_forms = re.findall(r'<form\b[^>]*hx-target="#cart"[^>]*>', body, re.DOTALL)
        assert len(cart_forms) >= 3
        assert all('hx-select="unset"' in tag for tag in cart_forms)


class TestHybridQuantityEditing:
    """The cart edits quantities in three ways, all converging on the last ask.

    A catalog tap adds one unit (``delta=1``, a relative increment that adds
    up in any arrival order); the line's ``-``/``+`` controls and its numeric
    field submit the *absolute* number of units requested, stamped with a
    per-line sequence the server compares against the one it already applied
    (US 23-28, ticket 04). Bounds are 1..999 everywhere.
    """

    def _cart_items(self, client: HttpClient) -> dict[str, int]:
        """Return the session cart's ``{product_id: quantity}`` mapping."""
        cart = client.session[SESSION_CART_KEY]
        items: dict[str, int] = cart.get("items", {})
        return items

    def test_when_a_product_is_tapped_in_the_catalog_should_add_one_unit(
        self,
    ) -> None:
        """A catalog tap creates the line with a single unit."""
        client_obj = ClientFactory(price_list=_default_pricelist())
        product = ProductFactory(name="Papas Limón")
        add_pricelist_item(client_obj.price_list, product, 1500)
        client = _login_vendor()
        client.post(reverse("sales:select_client", args=[client_obj.pk]))

        response = client.post(
            reverse("sales:add_item"),
            {"product": str(product.pk), "delta": "1"},
        )

        assert self._cart_items(client) == {str(product.pk): 1}
        content = response.content.decode()
        assert 'name="quantity" value="1"' in content
        assert "$ 1.500" in content

    def test_when_a_line_is_already_carted_should_a_catalog_tap_add_one_unit_to_it(
        self,
    ) -> None:
        """Tapping a carted product increments its line instead of resetting it."""
        client_obj = ClientFactory(price_list=_default_pricelist())
        product = ProductFactory(name="Papas Limón")
        add_pricelist_item(client_obj.price_list, product, 1500)
        client = _login_vendor()
        client.post(reverse("sales:select_client", args=[client_obj.pk]))
        client.post(
            reverse("sales:add_item"),
            {"product": str(product.pk), "quantity": "2", "seq": "1"},
        )

        client.post(
            reverse("sales:add_item"),
            {"product": str(product.pk), "delta": "1"},
        )

        assert self._cart_items(client) == {str(product.pk): 3}

    def test_when_the_catalog_is_tapped_repeatedly_should_each_tap_add_one_unit(
        self,
    ) -> None:
        """Rapid catalog taps never lose an increment."""
        client_obj = ClientFactory(price_list=_default_pricelist())
        product = ProductFactory(name="Papas Limón")
        add_pricelist_item(client_obj.price_list, product, 1500)
        client = _login_vendor()
        client.post(reverse("sales:select_client", args=[client_obj.pk]))

        for _ in range(3):
            client.post(
                reverse("sales:add_item"),
                {"product": str(product.pk), "delta": "1"},
            )

        assert self._cart_items(client) == {str(product.pk): 3}

    def test_when_a_catalog_tap_would_pass_the_maximum_should_cap_at_999(
        self,
    ) -> None:
        """An increment never takes a line past the 999-unit ceiling."""
        client_obj = ClientFactory(price_list=_default_pricelist())
        product = ProductFactory(name="Papas Limón")
        add_pricelist_item(client_obj.price_list, product, 1500)
        client = _login_vendor()
        client.post(reverse("sales:select_client", args=[client_obj.pk]))
        client.post(
            reverse("sales:add_item"),
            {"product": str(product.pk), "quantity": "999", "seq": "1"},
        )

        response = client.post(
            reverse("sales:add_item"),
            {"product": str(product.pk), "delta": "1"},
        )

        assert self._cart_items(client) == {str(product.pk): 999}
        assert 'name="quantity" value="999"' in response.content.decode()

    def test_when_the_quantity_control_submits_should_set_the_line_quantity(
        self,
    ) -> None:
        """An absolute quantity from the cart controls becomes the line quantity."""
        client_obj = ClientFactory(price_list=_default_pricelist())
        product = ProductFactory(name="Papas Limón")
        add_pricelist_item(client_obj.price_list, product, 1500)
        client = _login_vendor()
        client.post(reverse("sales:select_client", args=[client_obj.pk]))
        client.post(
            reverse("sales:add_item"),
            {"product": str(product.pk), "quantity": "1", "seq": "1"},
        )

        response = client.post(
            reverse("sales:add_item"),
            {"product": str(product.pk), "quantity": "4", "seq": "2"},
        )

        assert self._cart_items(client) == {str(product.pk): 4}
        content = response.content.decode()
        assert 'name="quantity" value="4"' in content
        assert "$ 6.000" in content

    def test_when_a_rapid_sequence_arrives_should_resolve_to_the_last_quantity(
        self,
    ) -> None:
        """A burst of quick edits ends on the quantity the Vendor last asked for."""
        client_obj = ClientFactory(price_list=_default_pricelist())
        product = ProductFactory(name="Papas Limón")
        add_pricelist_item(client_obj.price_list, product, 1500)
        client = _login_vendor()
        client.post(reverse("sales:select_client", args=[client_obj.pk]))

        response = None
        for step, quantity in enumerate(("1", "2", "3", "4"), start=1):
            response = client.post(
                reverse("sales:add_item"),
                {"product": str(product.pk), "quantity": quantity, "seq": str(step)},
            )

        assert self._cart_items(client) == {str(product.pk): 4}
        assert response is not None
        content = response.content.decode()
        assert 'name="quantity" value="4"' in content
        assert 'name="quantity" value="3"' not in content

    def test_when_an_older_request_arrives_after_a_newer_one_should_keep_the_newer(
        self,
    ) -> None:
        """An out-of-order request must not overwrite the newer quantity."""
        client_obj = ClientFactory(price_list=_default_pricelist())
        product = ProductFactory(name="Papas Limón")
        add_pricelist_item(client_obj.price_list, product, 1500)
        client = _login_vendor()
        client.post(reverse("sales:select_client", args=[client_obj.pk]))
        client.post(
            reverse("sales:add_item"),
            {"product": str(product.pk), "quantity": "5", "seq": "2"},
        )

        response = client.post(
            reverse("sales:add_item"),
            {"product": str(product.pk), "quantity": "3", "seq": "1"},
        )

        assert self._cart_items(client) == {str(product.pk): 5}
        content = response.content.decode()
        assert 'name="quantity" value="5"' in content
        assert 'name="quantity" value="3"' not in content

    def test_when_requests_touch_different_lines_should_sequences_stay_independent(
        self,
    ) -> None:
        """A line's sequence never blocks another line's newer edit."""
        client_obj = ClientFactory(price_list=_default_pricelist())
        p1 = ProductFactory(name="Papas Limón")
        p2 = ProductFactory(name="Papas BBQ")
        add_pricelist_item(client_obj.price_list, p1, 1500)
        add_pricelist_item(client_obj.price_list, p2, 2000)
        client = _login_vendor()
        client.post(reverse("sales:select_client", args=[client_obj.pk]))
        client.post(
            reverse("sales:add_item"),
            {"product": str(p1.pk), "quantity": "4", "seq": "5"},
        )
        client.post(
            reverse("sales:add_item"),
            {"product": str(p2.pk), "quantity": "2", "seq": "2"},
        )

        client.post(
            reverse("sales:add_item"),
            {"product": str(p2.pk), "quantity": "7", "seq": "3"},
        )

        assert self._cart_items(client) == {str(p1.pk): 4, str(p2.pk): 7}

    def test_when_a_request_carries_no_sequence_should_it_still_be_applied(
        self,
    ) -> None:
        """A submission without a sequence is still honored, as before ticket 04."""
        client_obj = ClientFactory(price_list=_default_pricelist())
        product = ProductFactory(name="Papas Limón")
        add_pricelist_item(client_obj.price_list, product, 1500)
        client = _login_vendor()
        client.post(reverse("sales:select_client", args=[client_obj.pk]))

        response = client.post(
            reverse("sales:add_item"),
            {"product": str(product.pk), "quantity": "6"},
        )

        assert self._cart_items(client) == {str(product.pk): 6}
        assert 'name="quantity" value="6"' in response.content.decode()

    def test_when_a_line_is_removed_should_a_stale_edit_not_resurrect_it(
        self,
    ) -> None:
        """A slower edit that was already in flight cannot undo a removal."""
        client_obj = ClientFactory(price_list=_default_pricelist())
        product = ProductFactory(name="Papas Limón")
        add_pricelist_item(client_obj.price_list, product, 1500)
        client = _login_vendor()
        client.post(reverse("sales:select_client", args=[client_obj.pk]))
        client.post(
            reverse("sales:add_item"),
            {"product": str(product.pk), "quantity": "2", "seq": "1"},
        )
        client.post(reverse("sales:remove_item", args=[product.pk]), {"seq": "2"})

        response = client.post(
            reverse("sales:add_item"),
            {"product": str(product.pk), "quantity": "4", "seq": "1"},
        )

        assert str(product.pk) not in self._cart_items(client)
        assert "Agrega productos a la venta." in response.content.decode()

    def test_when_the_quantity_exceeds_the_maximum_should_reject_with_400(
        self,
    ) -> None:
        """A quantity above the 999-unit cap is refused with a visible error."""
        client_obj = ClientFactory(price_list=_default_pricelist())
        product = ProductFactory()
        add_pricelist_item(client_obj.price_list, product, 1500)
        client = _login_vendor()
        client.post(reverse("sales:select_client", args=[client_obj.pk]))

        response = client.post(
            reverse("sales:add_item"),
            {"product": str(product.pk), "quantity": "1000", "seq": "1"},
        )

        assert response.status_code == 400
        content = response.content.decode()
        assert "menor o igual a 999" in content
        # The out-of-bounds quantity is a bounds complaint, not a "no
        # quantity was given" one: only the first may be shown.
        assert "Indica la cantidad de unidades" not in content

    def test_when_a_catalog_delta_passes_the_maximum_should_reject_with_400(
        self,
    ) -> None:
        """An increment outside 1..999 is refused with a visible error."""
        client_obj = ClientFactory(price_list=_default_pricelist())
        product = ProductFactory()
        add_pricelist_item(client_obj.price_list, product, 1500)
        client = _login_vendor()
        client.post(reverse("sales:select_client", args=[client_obj.pk]))

        response = client.post(
            reverse("sales:add_item"),
            {"product": str(product.pk), "delta": "0"},
        )

        assert response.status_code == 400

    def test_when_both_quantity_and_delta_are_sent_should_reject_with_400(
        self,
    ) -> None:
        """A submission must ask for one shape: an exact quantity or an increment."""
        client_obj = ClientFactory(price_list=_default_pricelist())
        product = ProductFactory()
        add_pricelist_item(client_obj.price_list, product, 1500)
        client = _login_vendor()
        client.post(reverse("sales:select_client", args=[client_obj.pk]))

        response = client.post(
            reverse("sales:add_item"),
            {"product": str(product.pk), "quantity": "2", "delta": "1"},
        )

        assert response.status_code == 400


class TestQuantityEditingSurface:
    """The markup offers touch controls, a numeric field and no Update button."""

    def _select_and_cart_one_unit(
        self,
        client: HttpClient,
        client_obj: Client,
        product: Product,
    ) -> None:
        """Select the Client and cart one unit through the real views."""
        client.post(reverse("sales:select_client", args=[client_obj.pk]))
        client.post(
            reverse("sales:add_item"),
            {"product": str(product.pk), "quantity": "1", "seq": "1"},
        )

    def test_when_the_cart_renders_should_each_line_offer_touch_controls(
        self,
    ) -> None:
        """A line shows -/+ buttons and a numeric field, with no Update button."""
        client_obj = ClientFactory(price_list=_default_pricelist())
        product = ProductFactory(name="Papas Limón")
        add_pricelist_item(client_obj.price_list, product, 1500)
        client = _login_vendor()
        self._select_and_cart_one_unit(client, client_obj, product)

        response = client.get(reverse("sales:create"))

        content = response.content.decode()
        assert 'inputmode="numeric"' in content
        assert 'aria-label="Restar una unidad de Papas Limón"' in content
        assert 'aria-label="Sumar una unidad de Papas Limón"' in content
        assert "Actualizar" not in content

    def test_when_the_cart_renders_should_the_line_carry_the_htmx_sync_contract(
        self,
    ) -> None:
        """Each line serializes its own edits so its responses cannot reorder.

        ``hx-sync="this:replace"`` is the HTMX mechanism behind the
        out-of-order requirement: a newer edit aborts the in-flight one for
        that line, so the response that lands last is always the newest
        request's. The server-side sequence check is what keeps the aborted
        request harmless even when the server still processed it.
        """
        client_obj = ClientFactory(price_list=_default_pricelist())
        product = ProductFactory(name="Papas Limón")
        add_pricelist_item(client_obj.price_list, product, 1500)
        client = _login_vendor()
        self._select_and_cart_one_unit(client, client_obj, product)

        response = client.get(reverse("sales:create"))

        content = response.content.decode()
        assert 'hx-sync="this:replace"' in content
        assert 'name="seq"' in content
        assert "cartLineQuantity(" in content

    def test_when_the_cart_renders_should_the_removal_share_the_line_counter(
        self,
    ) -> None:
        """The Quitar control stamps the line's next sequence, not the rendered one.

        The removal form lives inside the line's Alpine scope and writes the
        shared counter's next value into its own hidden field on click. A
        removal carrying the *rendered* sequence could be outranked by a
        quantity edit that was already in flight when the Vendor pressed
        Quitar, and the line would resurrect - so the markup must give the
        removal access to the live per-line counter.
        """
        client_obj = ClientFactory(price_list=_default_pricelist())
        product = ProductFactory(name="Papas Limón")
        add_pricelist_item(client_obj.price_list, product, 1500)
        client = _login_vendor()
        self._select_and_cart_one_unit(client, client_obj, product)

        response = client.get(reverse("sales:create"))

        content = response.content.decode()
        assert 'x-ref="removeSeq"' in content
        assert '@click="stampRemoval"' in content
        assert "stampRemoval: function" in content
        # The removal field must sit inside the scope that owns the counter,
        # which is what lets its click read and advance that counter.
        assert content.index('x-data="cartLineQuantity(') < content.index(
            'x-ref="removeSeq"'
        )

    def test_when_the_catalog_renders_a_carted_product_should_offer_a_stepper(
        self,
    ) -> None:
        """The tap-to-add control becomes the in-catalog quantity stepper."""
        client_obj = ClientFactory(price_list=_default_pricelist())
        product = ProductFactory(name="Papas Limón")
        add_pricelist_item(client_obj.price_list, product, 1500)
        client = _login_vendor()
        self._select_and_cart_one_unit(client, client_obj, product)

        response = client.get(reverse("sales:products"))

        row = _product_row(response.content.decode(), product)
        assert "catalogLineQuantity(1, 1, 999)" in row
        assert 'name="quantity" value="1"' in row
        assert 'name="delta" value="1"' not in row
        assert "Actualizar" not in row
        assert "En carrito" not in row
        assert "+ Agregar" not in row

    def test_when_a_product_is_not_carted_should_the_catalog_keep_the_tap(
        self,
    ) -> None:
        """A Product outside the order still gets the one-tap + Agregar control."""
        client_obj = ClientFactory(price_list=_default_pricelist())
        product = ProductFactory(name="Papas Limón")
        add_pricelist_item(client_obj.price_list, product, 1500)
        client = _login_vendor()
        client.post(reverse("sales:select_client", args=[client_obj.pk]))

        response = client.get(reverse("sales:products"))

        row = _product_row(response.content.decode(), product)
        assert 'name="delta" value="1"' in row
        assert "+ Agregar" in row
        assert "catalogLineQuantity(" not in row
        assert "En carrito" not in row


class TestMobileOrderSheet:
    """UIX-039: catalog-first layout, persistent bar and bottom-sheet order."""

    def test_the_workspace_should_offer_the_order_bar_and_its_drawer(self) -> None:
        """The bar announces count and total, and opens the order sheet."""
        client_obj = ClientFactory(price_list=_default_pricelist())
        first = ProductFactory(name="Papas Limón")
        second = ProductFactory(name="Papas Naturales")
        add_pricelist_item(client_obj.price_list, first, 1200)
        add_pricelist_item(client_obj.price_list, second, 500)
        client = _login_vendor()
        client.post(reverse("sales:select_client", args=[client_obj.pk]))
        client.post(
            reverse("sales:add_item"), {"product": str(first.pk), "quantity": "2"}
        )
        client.post(
            reverse("sales:add_item"), {"product": str(second.pk), "quantity": "1"}
        )

        body = page_body(client.get(reverse("sales:create")).content.decode())
        bar_start = body.index('id="cart-bar"')
        sheet_start = body.index('id="cart-sheet"')
        bar = body[bar_start:sheet_start]
        sheet = body[sheet_start:]

        assert 'aria-label="Ver el pedido: 2 productos, total $ 2.900"' in bar
        assert "2 productos" in bar
        assert "$ 2.900" in bar
        assert "Ver pedido" in bar
        assert '@click="openCart()"' in bar
        assert "Confirmar venta" in bar
        sheet_tag = _opening_tag_with(body, 'id="cart-sheet"')
        assert 'x-show="open"' in sheet_tag
        assert 'role="dialog"' in sheet
        assert 'aria-modal="true"' in sheet
        assert 'x-trap.inert.noscroll.noautofocus="open"' in sheet
        assert 'id="cart"' in sheet
        assert "Venta actual" in sheet
        assert "Seguir comprando" in sheet

    def test_adding_should_refresh_the_bar_and_catalog_row_out_of_band(self) -> None:
        """One add updates the bar and the Product's stepper without a reload."""
        client_obj = ClientFactory(price_list=_default_pricelist())
        product = ProductFactory(name="Papas Limón")
        add_pricelist_item(client_obj.price_list, product, 1500)
        client = _login_vendor()
        client.post(reverse("sales:select_client", args=[client_obj.pk]))

        content = client.post(
            reverse("sales:add_item"), {"product": str(product.pk), "delta": "1"}
        ).content.decode()

        bar_tag = _opening_tag_with(content, 'id="cart-bar"')
        row_tag = _opening_tag_with(content, f'id="product-{product.pk}"')
        summary_tag = _opening_tag_with(content, 'id="cart-sheet-summary"')
        assert 'hx-swap-oob="outerHTML"' in bar_tag
        assert 'hx-swap-oob="outerHTML"' in row_tag
        assert 'hx-swap-oob="outerHTML"' in summary_tag
        assert "1 producto" in content
        assert "catalogLineQuantity(1, 0, 999)" in content
        assert "Agrega productos a la venta." not in content

    def test_a_cart_line_should_put_name_and_subtotal_before_the_controls(self) -> None:
        """The line is two compact levels, with no unit-price or stock arithmetic."""
        client_obj = ClientFactory(price_list=_default_pricelist())
        product = ProductFactory(name="Papas Limón")
        add_pricelist_item(client_obj.price_list, product, 1200)
        client = _login_vendor()
        client.post(reverse("sales:select_client", args=[client_obj.pk]))
        client.post(
            reverse("sales:add_item"), {"product": str(product.pk), "quantity": "2"}
        )

        body = page_body(client.get(reverse("sales:create")).content.decode())
        line_start = body.index("cartLineQuantity(2, 0, 999)")
        line = body[line_start : body.index("Seguir comprando", line_start)]

        assert "Papas Limón" in line
        assert line.index("Papas Limón") < line.index("$ 2.400")
        assert line.index("$ 2.400") < line.index('name="quantity"')
        assert 'aria-label="Quitar Papas Limón de la venta"' in line
        assert 'aria-label="Restar una unidad de Papas Limón"' in line
        assert 'aria-label="Sumar una unidad de Papas Limón"' in line
        assert "2 x $ 1.200" not in line
        assert "Existencia:" not in line
        assert "Disponible para esta línea" not in line
        assert "Máximo disponible:" not in line

    def test_the_catalog_stepper_should_stop_at_the_known_balance(self) -> None:
        """At the balance the catalog's + is disabled and the cart says so."""
        http, product, _ = _vendor_selling_one_product(stock=2)

        content = http.post(
            reverse("sales:add_item"),
            {"product": str(product.pk), "quantity": "2", "seq": "1"},
        ).content.decode()
        row = _product_row(content, product)
        plus_start = row.index('@click="step(1)"')
        plus = row[
            row.rindex("<button", 0, plus_start) : row.index("</button>", plus_start)
        ]

        assert "catalogLineQuantity(2, 1, 2)" in row
        assert re.search(r"\sdisabled(?=[\s>])", plus) is not None
        assert "Máximo disponible: 2" in content


class TestLiveQuantityEditing:
    """UIX-063: direct integer input and reactive totals without a full swap."""

    def test_the_catalog_stepper_should_render_an_editable_integer_field(
        self,
    ) -> None:
        """The catalog's central number is an input, not static text."""
        http, product, _ = _vendor_selling_one_product(stock=58)
        http.post(
            reverse("sales:add_item"),
            {"product": str(product.pk), "delta": "1"},
        )

        row = _product_row(
            http.get(reverse("sales:products")).content.decode(), product
        )

        assert '<input type="text" name="quantity" value="1"' in row
        assert 'inputmode="numeric"' in row
        assert 'pattern="[0-9]*"' in row
        assert 'maxlength="3"' in row
        assert '@input="onInput()"' in row
        assert '@keydown="onKeydown($event)"' in row
        assert '@blur="commitNow()"' in row
        assert 'x-text="qty"' not in row

    def test_the_cart_input_should_be_live_and_integer_only(self) -> None:
        """The order sheet field debounces, never waits for blur, and blocks dots."""
        client_obj = ClientFactory(price_list=_default_pricelist())
        product = ProductFactory(name="Papas Limón")
        add_pricelist_item(client_obj.price_list, product, 1500)
        client = _login_vendor()
        client.post(reverse("sales:select_client", args=[client_obj.pk]))
        client.post(
            reverse("sales:add_item"),
            {"product": str(product.pk), "quantity": "1", "seq": "1"},
        )

        body = page_body(client.get(reverse("sales:create")).content.decode())
        line_start = body.index("cartLineQuantity(1, 1, 999)")
        line = body[line_start : body.index("Seguir comprando", line_start)]

        assert 'hx-swap="none"' in line
        assert 'name="live" value="1"' in line
        assert 'name="source" value="cart"' in line
        assert 'type="text" name="quantity" value="1"' in line
        assert 'inputmode="numeric"' in line
        assert 'pattern="[0-9]*"' in line
        assert 'maxlength="3"' in line
        assert '@input="onInput()"' in line
        assert '@keydown="onKeydown($event)"' in line
        assert '@keydown.enter.prevent="commitNow()"' in line
        assert '@blur="commitNow()"' in line
        assert '@change="commit()"' not in line

    def test_a_live_catalog_edit_should_keep_the_catalog_input_in_place(
        self,
    ) -> None:
        """Typing in the catalog refreshes the hidden cart, never its own row."""
        http, product, _ = _vendor_selling_one_product(stock=58)
        http.post(
            reverse("sales:add_item"),
            {"product": str(product.pk), "delta": "1"},
        )

        response = http.post(
            reverse("sales:add_item"),
            {
                "product": str(product.pk),
                "quantity": "5",
                "seq": "2",
                "live": "1",
                "source": "catalog",
            },
            HTTP_HX_REQUEST="true",
        )

        content = response.content.decode()
        assert response.status_code == 200
        assert 'hx-swap-oob="innerHTML:#cart"' in content
        assert 'name="quantity" value="5"' in content
        assert f'id="product-{product.pk}"' not in content
        assert http.session[SESSION_CART_KEY]["items"][str(product.pk)] == 5

    def test_a_live_cart_edit_should_refresh_totals_without_replacing_the_input(
        self,
    ) -> None:
        """The focused order input survives; only the figures and notices swap."""
        client_obj = ClientFactory(price_list=_default_pricelist())
        product = ProductFactory(name="Papas Limón")
        add_pricelist_item(client_obj.price_list, product, 1500)
        client = _login_vendor()
        client.post(reverse("sales:select_client", args=[client_obj.pk]))
        client.post(
            reverse("sales:add_item"),
            {"product": str(product.pk), "quantity": "1", "seq": "1"},
        )

        response = client.post(
            reverse("sales:add_item"),
            {
                "product": str(product.pk),
                "quantity": "3",
                "seq": "2",
                "live": "1",
                "source": "cart",
            },
            HTTP_HX_REQUEST="true",
        )

        content = response.content.decode()
        assert response.status_code == 200
        assert 'hx-swap-oob="innerHTML:#cart"' not in content
        assert 'id="cart"' not in content
        subtotal_tag = _opening_tag_with(content, f'id="line-subtotal-{product.pk}"')
        assert 'hx-swap-oob="outerHTML"' in subtotal_tag
        assert f'id="line-limit-{product.pk}"' not in content
        assert "$ 4.500" in content
        assert 'name="quantity" value="3"' in content
        assert f'id="product-{product.pk}"' in content
        assert client.session[SESSION_CART_KEY]["items"][str(product.pk)] == 3

    def test_a_live_stale_sequence_should_write_nothing(self) -> None:
        """A superseded live request returns no fragment and keeps the cart."""
        client_obj = ClientFactory(price_list=_default_pricelist())
        product = ProductFactory(name="Papas Limón")
        add_pricelist_item(client_obj.price_list, product, 1500)
        client = _login_vendor()
        client.post(reverse("sales:select_client", args=[client_obj.pk]))
        client.post(
            reverse("sales:add_item"),
            {"product": str(product.pk), "quantity": "4", "seq": "2"},
        )

        response = client.post(
            reverse("sales:add_item"),
            {
                "product": str(product.pk),
                "quantity": "2",
                "seq": "1",
                "live": "1",
                "source": "cart",
            },
            HTTP_HX_REQUEST="true",
        )

        assert response.status_code == 200
        assert response.content.decode() == ""
        assert client.session[SESSION_CART_KEY]["items"][str(product.pk)] == 4

    def test_a_live_decimal_quantity_should_be_refused_by_the_server(self) -> None:
        """The field blocks the dot and the form still rejects a crafted decimal."""
        client_obj = ClientFactory(price_list=_default_pricelist())
        product = ProductFactory(name="Papas Limón")
        add_pricelist_item(client_obj.price_list, product, 1500)
        client = _login_vendor()
        client.post(reverse("sales:select_client", args=[client_obj.pk]))
        client.post(
            reverse("sales:add_item"),
            {"product": str(product.pk), "quantity": "2", "seq": "1"},
        )

        response = client.post(
            reverse("sales:add_item"),
            {
                "product": str(product.pk),
                "quantity": "2.5",
                "seq": "2",
                "live": "1",
                "source": "cart",
            },
            HTTP_HX_REQUEST="true",
        )

        content = response.content.decode()
        assert response.status_code == 200
        assert 'hx-swap-oob="innerHTML:#cart"' in content
        assert "número entero" in content
        assert client.session[SESSION_CART_KEY]["items"][str(product.pk)] == 2

    def test_the_oob_product_row_should_keep_the_card_classes(self) -> None:
        """The swapped row is the same white card as the initial listing."""
        http, product, _ = _vendor_selling_one_product(stock=58)

        content = http.post(
            reverse("sales:add_item"),
            {"product": str(product.pk), "delta": "1"},
        ).content.decode()
        row_tag = _opening_tag_with(content, f'id="product-{product.pk}"')

        assert "bg-white" in row_tag
        assert "rounded-xl" in row_tag
        assert "border" in row_tag
        assert "border-gray-200" in row_tag
        assert "p-3.5" in row_tag
        assert "shadow-sm" in row_tag

    def test_the_minus_controls_should_have_a_visible_border(self) -> None:
        """The decrement control is not a faint gray block."""
        http, product, _ = _vendor_selling_one_product(stock=58)
        content = http.post(
            reverse("sales:add_item"),
            {"product": str(product.pk), "quantity": "2", "seq": "1"},
        ).content.decode()
        cart_minus = _opening_tag_with(content, '@click="step(-1)"')
        # The same response carries the catalog row's stepper too; both must
        # be visible, so the assertion is repeated against the row slice.
        row = _product_row(content, product)
        row_start = row.index('@click="step(-1)"')
        row_minus = row[
            row.rindex("<button", 0, row_start) : row.index("</button>", row_start)
        ]

        for tag in (cart_minus, row_minus):
            assert "border border-gray-300" in tag
            assert "bg-white" in tag
            assert "text-gray-700" in tag

    def test_ver_pedido_should_read_as_a_primary_action(self) -> None:
        """The bar's access is blue, medium-weight and carries a chevron."""
        client_obj = ClientFactory(price_list=_default_pricelist())
        product = ProductFactory(name="Papas Limón")
        add_pricelist_item(client_obj.price_list, product, 1200)
        client = _login_vendor()
        client.post(reverse("sales:select_client", args=[client_obj.pk]))
        client.post(
            reverse("sales:add_item"), {"product": str(product.pk), "quantity": "1"}
        )

        body = page_body(client.get(reverse("sales:create")).content.decode())
        bar = body[body.index('id="cart-bar"') : body.index('id="cart-sheet"')]

        assert "Ver pedido" in bar
        assert "text-blue-600" in bar
        assert "font-medium" in bar
        assert "<svg" in bar


class TestUnifiedStockCeiling:
    """BUG-064 / UIX-064: one real stock ceiling, and a note that clears."""

    def test_cart_and_catalog_should_share_the_real_stock_ceiling(self) -> None:
        """Both surfaces are bounded by 58, never by the typed value."""
        http, product, _ = _vendor_selling_one_product(stock=58)
        http.post(
            reverse("sales:add_item"),
            {"product": str(product.pk), "quantity": "5"},
        )

        body = page_body(http.get(reverse("sales:create")).content.decode())
        row = _full_product_row(body, product)

        assert "cartLineQuantity(5, 0, 58)" in body
        assert "catalogLineQuantity(5, 0, 58)" in row
        assert 'name="quantity" value="5"' in row

    def test_an_inherited_overflow_should_not_become_the_catalog_ceiling(
        self,
    ) -> None:
        """A 158 left in the session still renders a ceiling of 58."""
        http, product, _ = _vendor_selling_one_product(stock=58)
        http.post(
            reverse("sales:add_item"),
            {"product": str(product.pk), "quantity": "158"},
        )

        row = _full_product_row(
            http.get(reverse("sales:products")).content.decode(), product
        )

        assert "catalogLineQuantity(158, 0, 58)" in row
        assert "Máximo disponible: 58" in row
        assert 'name="quantity" value="158"' in row

    def test_the_limit_note_should_be_transient_and_never_revived_by_oob(
        self,
    ) -> None:
        """The note starts hidden, and a live swap never re-renders it.

        Its visibility is the input controller's job (an over-stock attempt
        shows it, a valid value hides it immediately). Keeping it out of the
        live OOB response is what prevents a server re-render from reviving a
        warning the Vendor already corrected.
        """
        http, product, _ = _vendor_selling_one_product(stock=12)
        at_limit = http.post(
            reverse("sales:add_item"),
            {"product": str(product.pk), "quantity": "12"},
        ).content.decode()
        note_tag = _opening_tag_with(at_limit, f'id="line-limit-{product.pk}"')
        assert "hidden" in note_tag
        assert "Máximo disponible: 12" in at_limit

        response = http.post(
            reverse("sales:add_item"),
            {
                "product": str(product.pk),
                "quantity": "5",
                "seq": "1",
                "live": "1",
                "source": "cart",
            },
            HTTP_HX_REQUEST="true",
        )
        content = response.content.decode()
        catalog_row = _full_product_row(content, product)
        catalog_note_tag = _opening_tag_with(catalog_row, "data-limit-note")

        assert f'id="line-limit-{product.pk}"' not in content
        assert "hidden" in catalog_note_tag
        assert "line-subtotal-" + str(product.pk) in content
        assert "$ 7.500" in content
