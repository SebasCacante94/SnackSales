"""Tests for the Vendor mobile sale-registration flow (ticket 08).

Covers the full sale-registration journey through the real views and the
session cart: client search, client selection, adding products with
quantities, the running total, and atomic confirmation that shows the
Receipt. Also covers client re-validation at confirmation time (US 37-38)
and permission enforcement (only users with ``sales.create`` reach the
flow). Uses the real PostgreSQL database via ``@pytest.mark.django_db``.
"""

import pytest
from django.contrib.auth.models import Group, Permission
from django.db.models import QuerySet
from django.test import Client as HttpClient
from django.urls import reverse

from apps.accounts.models import User
from apps.accounts.permissions import ADMINISTRATOR_GROUP_NAME, DEFAULT_GROUP_NAME
from apps.accounts.tests.factories import AdminFactory, UserFactory, VendorFactory
from apps.audit.models import AuditLog
from apps.customers.models import Client
from apps.customers.services import deactivate_client
from apps.customers.tests.factories import ClientFactory
from apps.pricing.models import PriceList, PriceListItem
from apps.pricing.services import add_pricelist_item
from apps.products.models import Product
from apps.products.tests.factories import ProductFactory
from apps.sales.models import Receipt, Sale
from apps.sales.views import SESSION_CART_KEY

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
        assert 'data-page-title="Registrar venta"' in body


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
        assert "3 x $ 1.500" in content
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
        """A recoverable failure keeps the cart, so the retry still dedupes."""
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

        response = client.post(reverse("sales:change_client"))

        assert response.status_code == 302
        create_page = client.get(response["Location"])
        content = create_page.content.decode()
        assert "Selecciona un cliente" in content
