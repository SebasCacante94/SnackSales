"""Tests for the Vendor's own-sales management views (ticket 09).

Covers the "Mis ventas" list, the sale detail page, modification (with the
HTMX addable-products fragment), and cancellation through the real views
and the real PostgreSQL database (``@pytest.mark.django_db``). Groups cover
ownership enforcement (BR-007), the cancelled-sale read-only rule, price
freezing on modify (BR-005), and permission enforcement (``sales.view``
for the read views, ``sales.create`` for modify and cancel).
"""

import html
from typing import cast

import pytest
from django.contrib.auth.models import Permission
from django.http import HttpResponse
from django.test import Client as HttpClient
from django.urls import reverse

from apps.accounts.models import User
from apps.accounts.tests.factories import (
    AdministratorFactory,
    UserFactory,
    VendorFactory,
)
from apps.customers.models import Client
from apps.customers.services import deactivate_client
from apps.customers.tests.factories import ClientFactory
from apps.inventory.models import StockLevel, StockMovement
from apps.inventory.services import activate_stock_control
from apps.pricing.models import PriceList, PriceListItem
from apps.pricing.services import add_pricelist_item, remove_pricelist_item
from apps.products.models import Product
from apps.products.services import deactivate_product
from apps.products.tests.factories import ProductFactory
from apps.sales.models import Sale
from apps.sales.services import cancel_sale, modify_sale, register_sale
from apps.sales.tests.sale_setup import modify_payload
from tests.markup import confirm_trigger_count, page_body, page_head

pytestmark = pytest.mark.django_db

VENDOR_EMAIL = "vendor-my-sales@example.com"
VENDOR_PASSWORD = "password123"
OTHER_EMAIL = "vendor-other@example.com"
ADMIN_EMAIL = "vendor-admin@example.com"
ADMIN_PASSWORD = "password123"
ZERO_UUID = "00000000-0000-0000-0000-000000000000"


def _default_pricelist() -> PriceList:
    """Return the default PriceList seeded by the bootstrap migration."""
    return PriceList.objects.get(is_active=True, is_default=True)


def _vendor_with_create_and_view_permission() -> User:
    """Create a persisted Vendor with the sales.create/sales.view catalog perms."""
    vendor = cast(User, VendorFactory(email=VENDOR_EMAIL))
    vendor.user_permissions.add(
        *Permission.objects.filter(codename__in=["sales.create", "sales.view"])
    )
    return vendor


def _login_vendor() -> HttpClient:
    """Return an authenticated client for a sale-capable vendor."""
    _vendor_with_create_and_view_permission()
    client = HttpClient()
    client.login(email=VENDOR_EMAIL, password=VENDOR_PASSWORD)
    return client


def _login_http_client() -> HttpClient:
    """Log in an HttpClient as the VENDOR_EMAIL vendor already created."""
    client = HttpClient()
    client.login(email=VENDOR_EMAIL, password=VENDOR_PASSWORD)
    return client


def _registered_sale(
    actor: User,
    client_obj: Client,
    product: Product,
    quantity: int = 2,
) -> Sale:
    """Register a Sale through the service and return it."""
    return register_sale(
        actor=actor,
        client=client_obj,
        items=[{"product": product, "quantity": quantity}],
    )


def _cancelled(vendor: User, sale: Sale) -> Sale:
    """Cancel ``sale`` through the service with a routine reason."""
    cancel_sale(
        sale=sale,
        actor=vendor,
        reason=Sale.CancellationReason.VENTA_DUPLICADA,
    )
    sale.refresh_from_db()
    return sale


def _sale_with_controlled_stock(
    *,
    stock: int = 5,
    quantity: int = 2,
) -> tuple[Sale, Product]:
    """Register a Sale of a controlled Product, leaving a known balance.

    The activation rides the sanctioned inventory service, and the Sale is
    registered through the service too, so the remaining balance is the
    ``stock - quantity`` the domain itself deducted - the world the modify
    POST is about to exceed.
    """
    client_obj = ClientFactory(price_list=_default_pricelist())
    product = cast(Product, ProductFactory(name="Papas Limón"))
    add_pricelist_item(client_obj.price_list, product, 1500)
    activate_stock_control(
        product,
        count=stock,
        actor=cast(User, AdministratorFactory()),
    )
    sale = _registered_sale(
        _vendor_with_create_and_view_permission(),
        client_obj,
        product,
        quantity=quantity,
    )
    return sale, product


def _sale_with_inactive_client(
    *,
    quantity: int = 2,
) -> tuple[Sale, Product, Client]:
    """Register a priced one-line Sale, then deactivate its Client.

    BR-024 distinguishes corrections from new units on exactly this state:
    the Sale stays historical content while the Client may no longer receive
    additions or increases. Returning the live ``Client`` lets a test add a
    second priced Product after deactivation without rebuilding the world.
    """
    vendor = _vendor_with_create_and_view_permission()
    client_obj = ClientFactory(price_list=_default_pricelist())
    product = ProductFactory(name="Papas Limón")
    add_pricelist_item(client_obj.price_list, product, 1500)
    sale = _registered_sale(vendor, client_obj, product, quantity=quantity)
    deactivate_client(client_obj)
    return sale, cast(Product, product), cast(Client, client_obj)


def _assert_shortfall_rejected_without_writing(
    response: HttpResponse,
    sale: Sale,
    product: Product,
) -> None:
    """The domain's shortfall is rendered and neither Sale nor stock moved.

    The submitted ``10`` is the modification the Vendor tried to save; it has
    to survive the rejection so the form is not silently reset. The stored
    Sale keeps its registered content and version, and the controlled balance
    keeps the deduction registration made - no partial write reached either.
    """
    content = _content(response)
    assert "Papas Limón" in content
    assert "faltante 5" in content
    assert 'value="10"' in content
    sale.refresh_from_db()
    assert sale.status == Sale.Status.ACTIVE
    assert sale.version == 1
    assert sale.total == 3000
    assert sale.items.get(product=product).quantity == 2
    assert StockLevel.objects.get(product=product).quantity == 3
    assert not StockMovement.objects.filter(
        product=product, kind=StockMovement.Kind.SALE_MODIFICATION
    ).exists()


def _content(response: HttpResponse) -> str:
    """Return the response body with HTML entities decoded."""
    return html.unescape(response.content.decode())


class TestMySalesListRequiresPermission:
    """The "Mis ventas" list requires the sales.view permission."""

    def test_anonymous_redirects_to_login(self) -> None:
        """Unauthenticated users are redirected to login."""
        client = HttpClient()
        response = client.get(reverse("sales:my_sales"))
        assert response.status_code == 302
        assert "login" in response.get("Location", "")

    def test_vendor_without_permission_gets_403(self) -> None:
        """A user without sales.view cannot access the list."""
        UserFactory(email="noperm@example.com")
        client = HttpClient()
        client.login(email="noperm@example.com", password=VENDOR_PASSWORD)
        response = client.get(reverse("sales:my_sales"))
        assert response.status_code == 403

    def test_vendor_with_permission_can_access(self) -> None:
        """A user with sales.view can access the list."""
        client = _login_vendor()
        response = client.get(reverse("sales:my_sales"))
        assert response.status_code == 200


class TestMySalesListContent:
    """The "Mis ventas" list shows only the current Vendor's Sales."""

    def test_list_shows_own_sales(self) -> None:
        """The list renders the Vendor's own sales with client and total."""
        vendor = _vendor_with_create_and_view_permission()
        client_obj = ClientFactory(
            price_list=_default_pricelist(),
            business_name="Tienda Don Jorge",
        )
        product = ProductFactory(name="Papas Limón")
        add_pricelist_item(client_obj.price_list, product, 1500)
        sale = _registered_sale(vendor, client_obj, product, quantity=2)

        client = _login_http_client()
        response = client.get(reverse("sales:my_sales"))
        content = _content(response)

        assert client_obj.business_name in content
        assert str(sale.pk) in content
        assert "$ 3.000" in content
        assert "Activa" in content

    def test_list_excludes_other_vendors_sales(self) -> None:
        """A Vendor never sees Sales registered by another Vendor."""
        vendor_a = _vendor_with_create_and_view_permission()
        vendor_b = VendorFactory(email=OTHER_EMAIL)
        client_a = ClientFactory(
            price_list=_default_pricelist(),
            business_name="Tienda De Jorge",
        )
        client_b = ClientFactory(
            price_list=_default_pricelist(),
            business_name="Tienda De Maria",
        )
        product = ProductFactory(name="Papas Limón")
        add_pricelist_item(client_a.price_list, product, 1500)
        sale_a = _registered_sale(vendor_a, client_a, product, quantity=2)
        sale_b = _registered_sale(vendor_b, client_b, product, quantity=3)

        client = _login_http_client()
        response = client.get(reverse("sales:my_sales"))
        content = _content(response)

        assert client_a.business_name in content
        assert str(sale_a.pk) in content
        assert client_b.business_name not in content
        assert str(sale_b.pk) not in content

    def test_empty_list_renders_without_error(self) -> None:
        """A Vendor with no Sales sees the empty-state message."""
        client = _login_vendor()
        response = client.get(reverse("sales:my_sales"))
        assert response.status_code == 200
        assert "Aún no has registrado ventas" in _content(response)


class TestVendorSaleDetailRequiresPermission:
    """The Vendor sale detail requires the sales.view permission."""

    def test_anonymous_redirects_to_login(self) -> None:
        """Unauthenticated users are redirected to login."""
        client = HttpClient()
        response = client.get(reverse("sales:detail", args=[ZERO_UUID]))
        assert response.status_code == 302
        assert "login" in response.get("Location", "")

    def test_vendor_without_permission_gets_403(self) -> None:
        """A user without sales.view cannot access a sale detail."""
        UserFactory(email="noperm@example.com")
        client = HttpClient()
        client.login(email="noperm@example.com", password=VENDOR_PASSWORD)
        response = client.get(reverse("sales:detail", args=[ZERO_UUID]))
        assert response.status_code == 403


class TestVendorSaleDetailContent:
    """The Vendor sale detail renders the Vendor's own Sale only."""

    def test_detail_shows_own_sale_items(self) -> None:
        """The detail shows product, quantity, unit price, and subtotal."""
        vendor = _vendor_with_create_and_view_permission()
        client_obj = ClientFactory(
            price_list=_default_pricelist(),
            business_name="Tienda Don Jorge",
        )
        product = ProductFactory(name="Papas Limón")
        add_pricelist_item(client_obj.price_list, product, 1500)
        sale = _registered_sale(vendor, client_obj, product, quantity=2)

        client = _login_http_client()
        response = client.get(reverse("sales:detail", args=[sale.pk]))
        content = _content(response)

        assert "Papas Limón" in content
        assert "2" in content
        assert "$ 1.500" in content
        assert "$ 3.000" in content
        assert sale.receipt.number in content

    def test_detail_404_for_other_vendors_sale(self) -> None:
        """Another Vendor's Sale is hidden as a 404 (BR-007)."""
        _vendor_with_create_and_view_permission()
        vendor_b = VendorFactory(email=OTHER_EMAIL)
        client_obj = ClientFactory(price_list=_default_pricelist())
        product = ProductFactory()
        add_pricelist_item(client_obj.price_list, product, 1500)
        sale = _registered_sale(vendor_b, client_obj, product, quantity=2)

        client = _login_http_client()
        response = client.get(reverse("sales:detail", args=[sale.pk]))
        assert response.status_code == 404

    def test_detail_shows_modify_cancel_buttons_when_active(self) -> None:
        """An active Sale offers modification and cancellation actions."""
        vendor = _vendor_with_create_and_view_permission()
        client_obj = ClientFactory(price_list=_default_pricelist())
        product = ProductFactory(name="Papas Limón")
        add_pricelist_item(client_obj.price_list, product, 1500)
        sale = _registered_sale(vendor, client_obj, product, quantity=2)

        client = _login_http_client()
        response = client.get(reverse("sales:detail", args=[sale.pk]))
        body = page_body(_content(response))

        assert "Modificar" in body
        assert reverse("sales:cancel", args=[sale.pk]) in body
        assert "data-confirm-open" in body

    def test_detail_hides_actions_when_cancelled(self) -> None:
        """A cancelled Sale is read-only: no action is offered."""
        vendor = _vendor_with_create_and_view_permission()
        client_obj = ClientFactory(price_list=_default_pricelist())
        product = ProductFactory(name="Papas Limón")
        add_pricelist_item(client_obj.price_list, product, 1500)
        sale = _registered_sale(vendor, client_obj, product, quantity=2)
        _cancelled(vendor, sale)

        client = _login_http_client()
        response = client.get(reverse("sales:detail", args=[sale.pk]))
        content = _content(response)

        assert "de solo lectura" in content
        assert "Modificar" not in content
        assert "Cancelar venta" not in content
        assert reverse("sales:cancel", args=[sale.pk]) not in content


class TestAdminSaleDetailAccess:
    """An Administrator can view any Sale's detail (FR-021)."""

    def test_admin_can_view_any_sale(self) -> None:
        """An Administrator can open the detail of another Vendor's Sale."""
        vendor = VendorFactory(email=OTHER_EMAIL)
        client_obj = ClientFactory(price_list=_default_pricelist())
        product = ProductFactory(name="Papas Limón")
        add_pricelist_item(client_obj.price_list, product, 1500)
        sale = _registered_sale(vendor, client_obj, product, quantity=2)

        AdministratorFactory(email=ADMIN_EMAIL)
        client = HttpClient()
        client.login(email=ADMIN_EMAIL, password=ADMIN_PASSWORD)
        response = client.get(reverse("sales:admin_sale_detail", args=[sale.pk]))

        assert response.status_code == 200
        assert "Papas Limón" in _content(response)


class TestAdminModifyAnotherVendorSale:
    """An Administrator can modify another Vendor's Sale through the routes (FR-021)."""

    def test_admin_get_modify_form_when_viewing_another_vendors_sale(self) -> None:
        """An Administrator can open the modify form for another Vendor's Sale."""
        vendor = VendorFactory(email=OTHER_EMAIL)
        client_obj = ClientFactory(price_list=_default_pricelist())
        product = ProductFactory(name="Papas Limón")
        add_pricelist_item(client_obj.price_list, product, 1500)
        sale = _registered_sale(vendor, client_obj, product, quantity=2)
        item = sale.items.get(product=product)

        AdministratorFactory(email=ADMIN_EMAIL)
        client = HttpClient()
        client.login(email=ADMIN_EMAIL, password=ADMIN_PASSWORD)
        response = client.get(reverse("sales:modify", args=[sale.pk]))
        content = _content(response)

        assert response.status_code == 200
        assert "Guardar cambios" in content
        assert f"item_qty_{item.pk}" in content

    def test_admin_post_modifies_quantity_on_another_vendors_sale(self) -> None:
        """An Administrator can change quantities on another Vendor's Sale."""
        vendor = VendorFactory(email=OTHER_EMAIL)
        client_obj = ClientFactory(price_list=_default_pricelist())
        product = ProductFactory(name="Papas Limón")
        add_pricelist_item(client_obj.price_list, product, 1500)
        sale = _registered_sale(vendor, client_obj, product, quantity=2)
        item = sale.items.get(product=product)

        AdministratorFactory(email=ADMIN_EMAIL)
        client = HttpClient()
        client.login(email=ADMIN_EMAIL, password=ADMIN_PASSWORD)
        response = client.post(
            reverse("sales:modify", args=[sale.pk]),
            modify_payload(sale, **{f"item_qty_{item.pk}": "5"}),
        )

        assert response.status_code == 302
        assert (
            reverse("sales:admin_sale_detail", args=[sale.pk]) in response["Location"]
        )
        sale.refresh_from_db()
        assert sale.status == Sale.Status.MODIFIED
        assert sale.total == 7500
        assert sale.items.get(product=product).quantity == 5

    def test_admin_post_adds_new_product_on_another_vendors_sale(self) -> None:
        """An Administrator can add new Products to another Vendor's Sale."""
        vendor = VendorFactory(email=OTHER_EMAIL)
        client_obj = ClientFactory(price_list=_default_pricelist())
        original = ProductFactory(name="Papas Limón")
        new_product = ProductFactory(name="Papas BBQ")
        add_pricelist_item(client_obj.price_list, original, 1500)
        add_pricelist_item(client_obj.price_list, new_product, 2000)
        sale = _registered_sale(vendor, client_obj, original, quantity=2)

        AdministratorFactory(email=ADMIN_EMAIL)
        client = HttpClient()
        client.login(email=ADMIN_EMAIL, password=ADMIN_PASSWORD)
        response = client.post(
            reverse("sales:modify", args=[sale.pk]),
            modify_payload(
                sale,
                **{
                    f"new_qty_{new_product.pk}": "3",
                    f"new_price_{new_product.pk}": "2000",
                },
            ),
        )

        assert response.status_code == 302
        sale.refresh_from_db()
        assert sale.status == Sale.Status.MODIFIED
        assert sale.total == 9000
        added_item = sale.items.get(product=new_product)
        assert added_item.quantity == 3
        assert added_item.unit_price == 2000


class TestAdminCancelAnotherVendorSale:
    """An Administrator can cancel another Vendor's Sale through the routes (FR-021)."""

    def test_admin_post_cancels_another_vendors_active_sale(self) -> None:
        """An Administrator can cancel an active Sale registered by another Vendor."""
        vendor = VendorFactory(email=OTHER_EMAIL)
        client_obj = ClientFactory(price_list=_default_pricelist())
        product = ProductFactory(name="Papas Limón")
        add_pricelist_item(client_obj.price_list, product, 1500)
        sale = _registered_sale(vendor, client_obj, product, quantity=2)

        AdministratorFactory(email=ADMIN_EMAIL)
        client = HttpClient()
        client.login(email=ADMIN_EMAIL, password=ADMIN_PASSWORD)
        response = client.post(
            reverse("sales:cancel", args=[sale.pk]),
            {"reason": Sale.CancellationReason.CLIENTE_RECHAZO},
        )

        assert response.status_code == 302
        assert reverse("sales:detail", args=[sale.pk]) in response["Location"]
        sale.refresh_from_db()
        assert sale.status == Sale.Status.CANCELLED
        assert sale.cancel_reason == Sale.CancellationReason.CLIENTE_RECHAZO

    def test_admin_post_cancels_another_vendors_modified_sale(self) -> None:
        """An Administrator can cancel a Modified Sale registered by another Vendor."""
        vendor = VendorFactory(email=OTHER_EMAIL)
        client_obj = ClientFactory(price_list=_default_pricelist())
        product = ProductFactory(name="Papas Limón")
        add_pricelist_item(client_obj.price_list, product, 1500)
        sale = _registered_sale(vendor, client_obj, product, quantity=2)
        item = sale.items.get(product=product)
        modify_sale(
            sale=sale,
            actor=vendor,
            items=[{"item": item, "product": None, "quantity": 3}],
        )
        sale.refresh_from_db()
        assert sale.status == Sale.Status.MODIFIED

        AdministratorFactory(email=ADMIN_EMAIL)
        client = HttpClient()
        client.login(email=ADMIN_EMAIL, password=ADMIN_PASSWORD)
        response = client.post(
            reverse("sales:cancel", args=[sale.pk]),
            {"reason": Sale.CancellationReason.ERROR_AL_REGISTRAR},
        )

        assert response.status_code == 302
        assert reverse("sales:detail", args=[sale.pk]) in response["Location"]
        sale.refresh_from_db()
        assert sale.status == Sale.Status.CANCELLED


class TestVendorModifyRequiresPermission:
    """Modifying a Sale requires the sales.create permission."""

    def test_anonymous_redirects_to_login(self) -> None:
        """Unauthenticated users are redirected to login."""
        client = HttpClient()
        response = client.get(reverse("sales:modify", args=[ZERO_UUID]))
        assert response.status_code == 302
        assert "login" in response.get("Location", "")

    def test_vendor_without_permission_gets_403(self) -> None:
        """A user without sales.create cannot access the modify form."""
        UserFactory(email="noperm@example.com")
        client = HttpClient()
        client.login(email="noperm@example.com", password=VENDOR_PASSWORD)
        response = client.get(reverse("sales:modify", args=[ZERO_UUID]))
        assert response.status_code == 403


class TestVendorModifyGet:
    """The modify form renders for the owner and is blocked otherwise."""

    def test_get_renders_modify_form(self) -> None:
        """The form renders with per-item quantity inputs and the submit button."""
        vendor = _vendor_with_create_and_view_permission()
        client_obj = ClientFactory(price_list=_default_pricelist())
        product = ProductFactory(name="Papas Limón")
        add_pricelist_item(client_obj.price_list, product, 1500)
        sale = _registered_sale(vendor, client_obj, product, quantity=2)
        item = sale.items.get(product=product)

        client = _login_http_client()
        response = client.get(reverse("sales:modify", args=[sale.pk]))
        content = _content(response)

        assert response.status_code == 200
        assert "Guardar cambios" in content
        assert f"item_qty_{item.pk}" in content

    def test_get_redirects_to_detail_when_cancelled(self) -> None:
        """A cancelled Sale redirects to the read-only detail page."""
        vendor = _vendor_with_create_and_view_permission()
        client_obj = ClientFactory(price_list=_default_pricelist())
        product = ProductFactory(name="Papas Limón")
        add_pricelist_item(client_obj.price_list, product, 1500)
        sale = _registered_sale(vendor, client_obj, product, quantity=2)
        _cancelled(vendor, sale)

        client = _login_http_client()
        response = client.get(reverse("sales:modify", args=[sale.pk]))

        assert response.status_code == 302
        assert reverse("sales:detail", args=[sale.pk]) in response["Location"]

    def test_get_404_for_other_vendors_sale(self) -> None:
        """Another Vendor's Sale is hidden as a 404."""
        _vendor_with_create_and_view_permission()
        vendor_b = VendorFactory(email=OTHER_EMAIL)
        client_obj = ClientFactory(price_list=_default_pricelist())
        product = ProductFactory()
        add_pricelist_item(client_obj.price_list, product, 1500)
        sale = _registered_sale(vendor_b, client_obj, product, quantity=2)

        client = _login_http_client()
        response = client.get(reverse("sales:modify", args=[sale.pk]))
        assert response.status_code == 404


class TestModifyScreenGuidance:
    """The modify screen explains which lines may grow and which corrections remain."""

    def _sale_for_guidance(
        self,
        *,
        quantity: int = 3,
    ) -> tuple[Sale, Product, Client]:
        """Register a priced Sale owned by the logged-in Vendor."""
        vendor = _vendor_with_create_and_view_permission()
        client_obj = ClientFactory(price_list=_default_pricelist())
        product = ProductFactory(name="Papas Limón")
        add_pricelist_item(client_obj.price_list, product, 1500)
        sale = _registered_sale(vendor, client_obj, product, quantity=quantity)
        return sale, cast(Product, product), cast(Client, client_obj)

    def test_get_when_line_can_grow_should_not_show_a_block_reason(self) -> None:
        """An active, priced Product keeps its line open for an increase."""
        sale, _product, _client_obj = self._sale_for_guidance()

        response = _login_http_client().get(reverse("sales:modify", args=[sale.pk]))

        content = _content(response)
        assert response.status_code == 200
        assert "No puedes aumentar" not in content
        assert "Agregar productos" in content

    def test_get_when_product_inactive_should_explain_and_cap_the_line(self) -> None:
        """A retired Product states why it cannot grow and what still is allowed."""
        sale, product, _client_obj = self._sale_for_guidance()
        deactivate_product(product)

        response = _login_http_client().get(reverse("sales:modify", args=[sale.pk]))

        content = _content(response)
        assert "No puedes aumentar: el producto está inactivo." in content
        assert "Puedes mantener o reducir esta línea;" in content
        assert "la venta debe conservar al menos un producto." in content
        assert 'max="3"' in content

    def test_get_when_line_has_no_current_price_should_explain_and_cap_it(
        self,
    ) -> None:
        """An unpriced line says the price is missing and offers corrections."""
        sale, product, client_obj = self._sale_for_guidance()
        remove_pricelist_item(
            PriceListItem.objects.get(price_list=client_obj.price_list, product=product)
        )

        response = _login_http_client().get(reverse("sales:modify", args=[sale.pk]))

        content = _content(response)
        assert (
            "No puedes aumentar: no tiene precio vigente para este cliente." in content
        )
        assert "Puedes mantener o reducir esta línea;" in content
        assert 'max="3"' in content

    def test_get_when_client_inactive_should_warn_and_hide_additions(self) -> None:
        """The whole screen states the inactive-Client consequence once."""
        sale, _product, client_obj = self._sale_for_guidance()
        deactivate_client(client_obj)

        response = _login_http_client().get(reverse("sales:modify", args=[sale.pk]))

        content = _content(response)
        assert "El cliente está inactivo." in content
        assert "Solo puedes mantener o reducir la línea existente;" in content
        assert "no puedes aumentar cantidades ni agregar productos." in content
        assert "Agregar productos" not in content
        assert "No puedes aumentar: el cliente está inactivo." in content
        assert 'max="3"' in content

    def test_get_when_another_line_remains_should_offer_removal(self) -> None:
        """A blocked line may still be removed while another line survives."""
        vendor = _vendor_with_create_and_view_permission()
        client_obj = ClientFactory(price_list=_default_pricelist())
        blocked = ProductFactory(name="Papas Limón")
        survivor = ProductFactory(name="Papas BBQ")
        add_pricelist_item(client_obj.price_list, blocked, 1500)
        add_pricelist_item(client_obj.price_list, survivor, 2000)
        sale = register_sale(
            actor=vendor,
            client=client_obj,
            items=[
                {"product": blocked, "quantity": 2},
                {"product": survivor, "quantity": 1},
            ],
        )
        deactivate_product(blocked)

        response = _login_http_client().get(reverse("sales:modify", args=[sale.pk]))

        content = _content(response)
        assert "No puedes aumentar: el producto está inactivo." in content
        assert "Puedes mantener, reducir o quitar esta línea." in content


class TestVendorModifyCorrectionRules:
    """BR-024 through the endpoint: corrections pass, new units do not."""

    def test_post_when_client_inactive_and_reducing_should_save(self) -> None:
        """Reducing a line is a correction and remains available."""
        sale, product, _client_obj = _sale_with_inactive_client(quantity=4)
        item = sale.items.get(product=product)

        response = _login_http_client().post(
            reverse("sales:modify", args=[sale.pk]),
            modify_payload(sale, **{f"item_qty_{item.pk}": "2"}),
        )

        assert response.status_code == 302
        sale.refresh_from_db()
        assert sale.status == Sale.Status.MODIFIED
        assert sale.total == 3000
        assert sale.items.get(product=product).quantity == 2

    def test_post_when_client_inactive_and_increasing_should_reject(self) -> None:
        """Increasing is a new-unit operation a closed Client cannot receive."""
        sale, product, _client_obj = _sale_with_inactive_client()
        item = sale.items.get(product=product)

        response = _login_http_client().post(
            reverse("sales:modify", args=[sale.pk]),
            modify_payload(sale, **{f"item_qty_{item.pk}": "4"}),
        )

        assert response.status_code == 400
        assert "solo se permiten correcciones" in _content(response)
        sale.refresh_from_db()
        assert sale.status == Sale.Status.ACTIVE
        assert sale.version == 1
        assert sale.items.get(product=product).quantity == 2

    def test_post_when_client_inactive_and_adding_should_reject(self) -> None:
        """Adding a Product to a closed Client is refused before any write."""
        sale, _existing, client_obj = _sale_with_inactive_client()
        added = ProductFactory(name="Papas BBQ")
        add_pricelist_item(client_obj.price_list, added, 2000)

        response = _login_http_client().post(
            reverse("sales:modify", args=[sale.pk]),
            modify_payload(sale, **{f"new_qty_{added.pk}": "1"}),
        )

        assert response.status_code == 400
        assert "no puedes aumentar cantidades ni agregar productos" in _content(
            response
        )
        sale.refresh_from_db()
        assert sale.status == Sale.Status.ACTIVE
        assert not sale.items.filter(product=added).exists()

    def test_post_when_client_inactive_and_mixing_should_reject_whole(self) -> None:
        """A correction travelling with an addition does not land partially."""
        sale, reduced, client_obj = _sale_with_inactive_client(quantity=4)
        added = ProductFactory(name="Papas BBQ")
        add_pricelist_item(client_obj.price_list, added, 2000)
        item = sale.items.get(product=reduced)

        response = _login_http_client().post(
            reverse("sales:modify", args=[sale.pk]),
            modify_payload(
                sale,
                **{
                    f"item_qty_{item.pk}": "1",
                    f"new_qty_{added.pk}": "2",
                },
            ),
        )

        assert response.status_code == 400
        assert "solo se permiten correcciones" in _content(response)
        sale.refresh_from_db()
        assert sale.status == Sale.Status.ACTIVE
        assert sale.version == 1
        assert sale.total == 6000
        assert sale.items.get(product=reduced).quantity == 4
        assert not sale.items.filter(product=added).exists()

    def test_post_when_increasing_unpriced_line_should_reject(self) -> None:
        """The service refuses a crafted increase the capped widget would hide."""
        vendor = _vendor_with_create_and_view_permission()
        client_obj = ClientFactory(price_list=_default_pricelist())
        product = ProductFactory(name="Papas Limón")
        add_pricelist_item(client_obj.price_list, product, 1500)
        sale = _registered_sale(vendor, client_obj, product, quantity=2)
        item = sale.items.get(product=product)
        remove_pricelist_item(
            PriceListItem.objects.get(price_list=client_obj.price_list, product=product)
        )

        response = _login_http_client().post(
            reverse("sales:modify", args=[sale.pk]),
            modify_payload(sale, **{f"item_qty_{item.pk}": "5"}),
        )

        assert response.status_code == 400
        assert "no tiene precio vigente" in _content(response)
        sale.refresh_from_db()
        assert sale.status == Sale.Status.ACTIVE
        assert sale.version == 1
        assert sale.items.get(product=product).quantity == 2


class TestVendorModifyPost:
    """Modifying submits the target state through ``modify_sale``."""

    def test_post_modifies_quantity_and_redirects_to_detail(self) -> None:
        """A new quantity updates the Sale and moves it to modified."""
        vendor = _vendor_with_create_and_view_permission()
        client_obj = ClientFactory(price_list=_default_pricelist())
        product = ProductFactory(name="Papas Limón")
        add_pricelist_item(client_obj.price_list, product, 1500)
        sale = _registered_sale(vendor, client_obj, product, quantity=2)
        item = sale.items.get(product=product)

        client = _login_http_client()
        response = client.post(
            reverse("sales:modify", args=[sale.pk]),
            modify_payload(sale, **{f"item_qty_{item.pk}": "5"}),
        )

        assert response.status_code == 302
        assert reverse("sales:detail", args=[sale.pk]) in response["Location"]
        sale.refresh_from_db()
        assert sale.status == Sale.Status.MODIFIED
        assert sale.total == 7500

    def test_post_freezes_original_price_after_modify(self) -> None:
        """The original unit_price is not recalculated on modify (BR-005)."""
        vendor = _vendor_with_create_and_view_permission()
        client_obj = ClientFactory(price_list=_default_pricelist())
        product = ProductFactory(name="Papas Limón")
        add_pricelist_item(client_obj.price_list, product, 1500)
        sale = _registered_sale(vendor, client_obj, product, quantity=2)
        item = sale.items.get(product=product)
        original_unit_price = item.unit_price

        client = _login_http_client()
        response = client.post(
            reverse("sales:modify", args=[sale.pk]),
            modify_payload(sale, **{f"item_qty_{item.pk}": "5"}),
        )

        assert response.status_code == 302
        sale.refresh_from_db()
        updated_item = sale.items.get(product=product)
        assert updated_item.quantity == 5
        assert updated_item.unit_price == original_unit_price

    def test_post_adds_new_product_with_current_price(self) -> None:
        """A new Product line is priced with the current resolution rules."""
        vendor = _vendor_with_create_and_view_permission()
        client_obj = ClientFactory(price_list=_default_pricelist())
        original = ProductFactory(name="Papas Limón")
        new_product = ProductFactory(name="Papas BBQ")
        add_pricelist_item(client_obj.price_list, original, 1500)
        add_pricelist_item(client_obj.price_list, new_product, 2000)
        sale = _registered_sale(vendor, client_obj, original, quantity=2)

        client = _login_http_client()
        response = client.post(
            reverse("sales:modify", args=[sale.pk]),
            modify_payload(
                sale,
                **{
                    f"new_qty_{new_product.pk}": "3",
                    f"new_price_{new_product.pk}": "2000",
                },
            ),
        )

        assert response.status_code == 302
        sale.refresh_from_db()
        assert sale.status == Sale.Status.MODIFIED
        assert sale.total == 9000
        added_item = sale.items.get(product=new_product)
        assert added_item.quantity == 3
        assert added_item.unit_price == 2000

    def test_post_when_sale_is_cancelled_should_keep_the_attempt_for_review(
        self,
    ) -> None:
        """A cancelled Sale stays read-only, but the submitted edit is kept."""
        vendor = _vendor_with_create_and_view_permission()
        client_obj = ClientFactory(price_list=_default_pricelist())
        product = ProductFactory(name="Papas Limón")
        add_pricelist_item(client_obj.price_list, product, 1500)
        sale = _registered_sale(vendor, client_obj, product, quantity=2)
        _cancelled(vendor, sale)

        client = _login_http_client()
        response = client.post(
            reverse("sales:modify", args=[sale.pk]),
            modify_payload(sale),
        )

        assert response.status_code == 302
        assert reverse("sales:modify_conflict", args=[sale.pk]) in response["Location"]
        review_page = client.get(response["Location"])
        body = _content(review_page)
        assert "La venta fue anulada después de tu intento" in body
        assert "Reabrir formulario con mi intento" not in body
        sale.refresh_from_db()
        assert sale.status == Sale.Status.CANCELLED

    def test_post_404_for_other_vendors_sale(self) -> None:
        """Another Vendor's Sale cannot be modified (BR-007)."""
        _vendor_with_create_and_view_permission()
        vendor_b = VendorFactory(email=OTHER_EMAIL)
        client_obj = ClientFactory(price_list=_default_pricelist())
        product = ProductFactory()
        add_pricelist_item(client_obj.price_list, product, 1500)
        sale = _registered_sale(vendor_b, client_obj, product, quantity=2)

        client = _login_http_client()
        response = client.post(
            reverse("sales:modify", args=[sale.pk]), modify_payload(sale)
        )
        assert response.status_code == 404

    def test_post_shows_errors_for_invalid_data(self) -> None:
        """An invalid quantity re-renders the form with inline errors."""
        vendor = _vendor_with_create_and_view_permission()
        client_obj = ClientFactory(price_list=_default_pricelist())
        product = ProductFactory(name="Papas Limón")
        add_pricelist_item(client_obj.price_list, product, 1500)
        sale = _registered_sale(vendor, client_obj, product, quantity=2)
        item = sale.items.get(product=product)

        client = _login_http_client()
        response = client.post(
            reverse("sales:modify", args=[sale.pk]),
            modify_payload(sale, **{f"item_qty_{item.pk}": "0"}),
        )

        assert response.status_code == 400
        content = _content(response)
        assert "Guardar cambios" in content
        assert "mayor o igual a 1" in content

    def test_post_removes_a_line_the_vendor_drops(self) -> None:
        """A line can be dropped: the Vendor sells fewer units than registered."""
        vendor = _vendor_with_create_and_view_permission()
        client_obj = ClientFactory(price_list=_default_pricelist())
        p1 = ProductFactory(name="Papas Limón")
        p2 = ProductFactory(name="Papas BBQ")
        add_pricelist_item(client_obj.price_list, p1, 1500)
        add_pricelist_item(client_obj.price_list, p2, 2000)
        sale = register_sale(
            actor=vendor,
            client=client_obj,
            items=[
                {"product": p1, "quantity": 2},
                {"product": p2, "quantity": 1},
            ],
        )
        kept_item = sale.items.get(product=p1)
        dropped_item = sale.items.get(product=p2)

        client = _login_http_client()
        response = client.post(
            reverse("sales:modify", args=[sale.pk]),
            modify_payload(sale, **{f"remove_item_{dropped_item.pk}": "on"}),
        )

        assert response.status_code == 302
        sale.refresh_from_db()
        assert sale.status == Sale.Status.MODIFIED
        assert sale.total == 3000
        assert [item.product_id for item in sale.items.all()] == [p1.pk]
        assert kept_item.pk == sale.items.get().pk

    def test_post_rejects_dropping_every_line(self) -> None:
        """A Sale that keeps no product at all is rejected."""
        vendor = _vendor_with_create_and_view_permission()
        client_obj = ClientFactory(price_list=_default_pricelist())
        p1 = ProductFactory(name="Papas Limón")
        p2 = ProductFactory(name="Papas BBQ")
        add_pricelist_item(client_obj.price_list, p1, 1500)
        add_pricelist_item(client_obj.price_list, p2, 2000)
        sale = register_sale(
            actor=vendor,
            client=client_obj,
            items=[
                {"product": p1, "quantity": 2},
                {"product": p2, "quantity": 1},
            ],
        )

        client = _login_http_client()
        response = client.post(
            reverse("sales:modify", args=[sale.pk]),
            modify_payload(
                sale,
                **{f"remove_item_{item.pk}": "on" for item in sale.items.all()},
            ),
        )

        assert response.status_code == 400
        assert "al menos un producto" in _content(response)
        sale.refresh_from_db()
        assert sale.status == Sale.Status.ACTIVE
        assert sale.items.count() == 2

    def test_post_rejects_adding_inactive_product(self) -> None:
        """A deactivated Product cannot be newly added to a Sale."""
        vendor = _vendor_with_create_and_view_permission()
        client_obj = ClientFactory(price_list=_default_pricelist())
        in_sale = ProductFactory(name="Papas Limón")
        inactive = ProductFactory(name="Papas Retiradas", is_active=False)
        add_pricelist_item(client_obj.price_list, in_sale, 1500)
        add_pricelist_item(client_obj.price_list, inactive, 1500)
        sale = _registered_sale(vendor, client_obj, in_sale, quantity=2)

        client = _login_http_client()
        response = client.post(
            reverse("sales:modify", args=[sale.pk]),
            modify_payload(sale, **{f"new_qty_{inactive.pk}": "1"}),
        )

        assert response.status_code == 400
        assert "inactivo y no puede agregarse" in _content(response)

    def test_post_reduces_quantity_of_inactive_product_already_in_sale(
        self,
    ) -> None:
        """A Product already on the Sale can still be reduced after deactivation.

        Historical Sale content stays part of the Sale, and reducing it does
        not sell anything the business has retired, so the Vendor keeps the
        ability to correct the quantity downwards (US 45).
        """
        vendor = _vendor_with_create_and_view_permission()
        client_obj = ClientFactory(price_list=_default_pricelist())
        product = ProductFactory(name="Papas Limón")
        add_pricelist_item(client_obj.price_list, product, 1500)
        sale = _registered_sale(vendor, client_obj, product, quantity=4)
        item = sale.items.get(product=product)
        deactivate_product(product)

        client = _login_http_client()
        response = client.post(
            reverse("sales:modify", args=[sale.pk]),
            modify_payload(sale, **{f"item_qty_{item.pk}": "2"}),
        )

        assert response.status_code == 302
        sale.refresh_from_db()
        assert sale.status == Sale.Status.MODIFIED
        assert sale.total == 3000
        updated_item = sale.items.get(product=product)
        assert updated_item.quantity == 2
        assert updated_item.unit_price == 1500

    def test_post_rejects_increasing_an_inactive_product_already_in_sale(
        self,
    ) -> None:
        """Deactivation closes the line upwards, not downwards.

        Raising the quantity of a retired Product would be selling more of it
        than the business still offers, so only reductions and removals are
        accepted.
        """
        vendor = _vendor_with_create_and_view_permission()
        client_obj = ClientFactory(price_list=_default_pricelist())
        product = ProductFactory(name="Papas Limón")
        add_pricelist_item(client_obj.price_list, product, 1500)
        sale = _registered_sale(vendor, client_obj, product, quantity=2)
        item = sale.items.get(product=product)
        deactivate_product(product)

        client = _login_http_client()
        response = client.post(
            reverse("sales:modify", args=[sale.pk]),
            modify_payload(sale, **{f"item_qty_{item.pk}": "4"}),
        )

        assert response.status_code == 400
        assert "inactivo y no puede agregarse" in _content(response)
        sale.refresh_from_db()
        assert sale.status == Sale.Status.ACTIVE
        assert sale.items.get(product=product).quantity == 2

    def test_post_rejects_modification_exceeding_stock_without_writing(
        self,
    ) -> None:
        """A shortfall re-renders the edit and leaves Sale and stock intact."""
        sale, product = _sale_with_controlled_stock()
        item = sale.items.get(product=product)

        response = _login_http_client().post(
            reverse("sales:modify", args=[sale.pk]),
            modify_payload(sale, **{f"item_qty_{item.pk}": "10"}),
        )

        assert response.status_code == 400
        _assert_shortfall_rejected_without_writing(response, sale, product)

    def test_post_rejects_modification_exceeding_stock_on_htmx(
        self,
    ) -> None:
        """The boosted form gets 200 so HTMX swaps the shortfall into view."""
        sale, product = _sale_with_controlled_stock()
        item = sale.items.get(product=product)

        response = _login_http_client().post(
            reverse("sales:modify", args=[sale.pk]),
            modify_payload(sale, **{f"item_qty_{item.pk}": "10"}),
            HTTP_HX_REQUEST="true",
        )

        assert response.status_code == 200
        _assert_shortfall_rejected_without_writing(response, sale, product)

    def test_post_rejects_product_already_in_sale_as_new_line(self) -> None:
        """A crafted POST with a product already on the sale as a new item.

        Django's QueryDict merges duplicate ``new_qty_<uuid>`` keys, so the
        same UUID cannot appear twice as a new addition. The real risk is
        submitting a ``new_qty_<uuid>`` for a Product already present as an
        existing item. The service catches this as ProductAlreadyInSaleError
        and the view re-renders with a user-facing message — no
        IntegrityError, no 500.
        """
        vendor = _vendor_with_create_and_view_permission()
        client_obj = ClientFactory(price_list=_default_pricelist())
        product = ProductFactory(name="Papas Limón")
        add_pricelist_item(client_obj.price_list, product, 1500)
        sale = _registered_sale(vendor, client_obj, product, quantity=2)

        client = _login_http_client()
        response = client.post(
            reverse("sales:modify", args=[sale.pk]),
            modify_payload(sale, **{f"new_qty_{product.pk}": "1"}),
        )

        assert response.status_code == 400
        assert "ya está en la venta" in _content(response)
        sale.refresh_from_db()
        assert sale.status == Sale.Status.ACTIVE
        assert sale.items.count() == 1


class TestModifyProductListRequiresPermission:
    """The addable-products fragment requires authentication."""

    def test_anonymous_redirects_to_login(self) -> None:
        """Unauthenticated users are redirected to login."""
        client = HttpClient()
        response = client.get(
            reverse("sales:modify_products", args=[ZERO_UUID]),
            {"search": ""},
        )
        assert response.status_code == 302
        assert "login" in response.get("Location", "")


class TestModifyProductListContent:
    """The HTMX fragment lists only active, addable Products."""

    def test_htmx_returns_addable_products(self) -> None:
        """An HTMX request returns the addable-products fragment."""
        vendor = _vendor_with_create_and_view_permission()
        client_obj = ClientFactory(price_list=_default_pricelist())
        in_sale = ProductFactory(name="Papas Limón")
        addable = ProductFactory(name="Papas BBQ")
        add_pricelist_item(client_obj.price_list, in_sale, 1500)
        add_pricelist_item(client_obj.price_list, addable, 2000)
        sale = _registered_sale(vendor, client_obj, in_sale, quantity=2)

        client = _login_http_client()
        response = client.get(
            reverse("sales:modify_products", args=[sale.pk]),
            {"search": "Papas"},
            HTTP_HX_REQUEST="true",
        )
        content = response.content.decode()

        assert response.status_code == 200
        assert "Papas BBQ" in content
        assert "+ Agregar" in content

    def test_product_list_excludes_products_already_in_sale(self) -> None:
        """Products already on the Sale are not offered again."""
        vendor = _vendor_with_create_and_view_permission()
        client_obj = ClientFactory(price_list=_default_pricelist())
        in_sale = ProductFactory(name="Papas Limón")
        addable = ProductFactory(name="Papas BBQ")
        add_pricelist_item(client_obj.price_list, in_sale, 1500)
        add_pricelist_item(client_obj.price_list, addable, 2000)
        sale = _registered_sale(vendor, client_obj, in_sale, quantity=2)

        client = _login_http_client()
        response = client.get(
            reverse("sales:modify_products", args=[sale.pk]),
            {"search": "Papas"},
            HTTP_HX_REQUEST="true",
        )
        content = response.content.decode()

        assert "Papas BBQ" in content
        assert "Papas Limón" not in content

    def test_product_list_excludes_inactive_products(self) -> None:
        """A deactivated Product is never offered, even if priced."""
        vendor = _vendor_with_create_and_view_permission()
        client_obj = ClientFactory(price_list=_default_pricelist())
        in_sale = ProductFactory(name="Papas Limón")
        inactive = ProductFactory(name="Papas Retiradas", is_active=False)
        add_pricelist_item(client_obj.price_list, in_sale, 1500)
        add_pricelist_item(client_obj.price_list, inactive, 1500)
        sale = _registered_sale(vendor, client_obj, in_sale, quantity=2)

        client = _login_http_client()
        response = client.get(
            reverse("sales:modify_products", args=[sale.pk]),
            {"search": "Papas"},
            HTTP_HX_REQUEST="true",
        )
        content = response.content.decode()

        assert "Papas Retiradas" not in content

    def test_product_list_is_empty_when_client_is_inactive(self) -> None:
        """An inactive Client closes the picker, not just the POST."""
        vendor = _vendor_with_create_and_view_permission()
        client_obj = ClientFactory(price_list=_default_pricelist())
        in_sale = ProductFactory(name="Papas Limón")
        addable = ProductFactory(name="Papas BBQ")
        add_pricelist_item(client_obj.price_list, in_sale, 1500)
        add_pricelist_item(client_obj.price_list, addable, 2000)
        sale = _registered_sale(vendor, client_obj, in_sale, quantity=2)
        deactivate_client(client_obj)

        response = _login_http_client().get(
            reverse("sales:modify_products", args=[sale.pk]),
            {"search": "Papas"},
            HTTP_HX_REQUEST="true",
        )

        content = _content(response)
        assert response.status_code == 200
        assert "Papas BBQ" not in content
        assert "+ Agregar" not in content


class TestModifyProductSearchOptsOutOfShellSelect:
    """The addable-products search answers a fragment, not a shell page."""

    def test_when_the_modify_page_is_rendered_should_the_search_opt_out_of_the_select(
        self,
    ) -> None:
        """The shell's inherited hx-select would filter the fragment to nothing.

        The trigger targets ``#available-products``, while the response
        (``modify_products.html``) has no ``#main-content`` to select; without
        the override the search would blank the region (BUG-057).
        """
        vendor = _vendor_with_create_and_view_permission()
        client_obj = ClientFactory(price_list=_default_pricelist())
        product = ProductFactory()
        add_pricelist_item(client_obj.price_list, product, 1500)
        sale = _registered_sale(vendor, client_obj, product)

        body = page_body(
            _content(_login_http_client().get(reverse("sales:modify", args=[sale.pk])))
        )
        marker = f'hx-get="{reverse("sales:modify_products", args=[sale.pk])}"'
        index = body.index(marker)
        tag = body[body.rindex("<", 0, index) : body.index(">", index) + 1]
        assert 'hx-select="unset"' in tag


class TestModifyScreenScriptPlacement:
    """The modify screen ships its script inside the region HTMX swaps.

    The Application Shell does not merge a response's ``<head>`` on a
    boosted navigation (the head-support extension is not loaded), so a
    function declared in the page's ``extra_head`` stays undefined on
    exactly the path the Vendor uses to reach this screen - the
    "Modificar venta" link on the sale detail. HTMX does evaluate
    ``<script>`` tags found in swapped content, so the behavior travels
    inside ``#main-content`` instead. This is the same defect ticket 07
    fixed for the cart, and ADR 0009 does not claim browser-tested
    JavaScript: these are markup assertions about *where* the script
    lives, not about a browser running it.
    """

    def _modify_page(self, sale: Sale) -> HttpResponse:
        """Return the modify screen rendered for the owning Vendor."""
        response = _login_http_client().get(reverse("sales:modify", args=[sale.pk]))
        return cast(HttpResponse, response)

    def _sale_for_vendor(self, vendor: User) -> Sale:
        """Register a one-line Sale that still offers an addable Product.

        The picker must be non-empty for the fragment contract test: the
        in-sale Product is excluded from the addable list by design, so a
        second priced Product is what makes "+ Agregar" render at all.
        """
        client_obj = ClientFactory(price_list=_default_pricelist())
        in_sale = ProductFactory(name="Papas Limón")
        addable = ProductFactory(name="Papas BBQ")
        add_pricelist_item(client_obj.price_list, in_sale, 1500)
        add_pricelist_item(client_obj.price_list, addable, 2000)
        return _registered_sale(vendor, client_obj, in_sale, quantity=2)

    def test_functions_should_travel_inside_main_content_and_not_in_head(
        self,
    ) -> None:
        """Every function ships inside ``#main-content``, absent from the head.

        This is the whole defect in one assertion pair: a boosted navigation
        swaps only ``#main-content``, so a function outside it is a
        ``ReferenceError`` on the Vendor's first tap on "+ Agregar", and a
        script left in the head never runs on that path at all. The two
        delegated listeners travel with the functions they register.
        """
        sale = self._sale_for_vendor(_vendor_with_create_and_view_permission())

        response = self._modify_page(sale)
        content = _content(response)
        body = page_body(content)
        head = page_head(content)

        for function in (
            "function formatCOP",
            "function recalcModifyTotal",
            "function toggleRemovedRow",
            "function addModifyLine",
            "function removeModifyLine",
        ):
            assert function in body
            assert function not in head
        assert "document.addEventListener('change'" in body
        assert "document.addEventListener('input'" in body

    def test_rejected_submission_should_re_render_with_the_same_functions(
        self,
    ) -> None:
        """A failed POST re-renders the page with the interactivity intact.

        The view answers an invalid target with the whole page (HTTP 400)
        so the Vendor can fix the error in place; that re-render is the
        same template region, so the script must live inside
        ``#main-content`` there too - not only on the initial GET.
        """
        vendor = _vendor_with_create_and_view_permission()
        sale = self._sale_for_vendor(vendor)
        item = sale.items.first()
        assert item is not None

        response = _login_http_client().post(
            reverse("sales:modify", args=[sale.pk]),
            modify_payload(sale, **{f"item_qty_{item.pk}": "0"}),
        )
        content = _content(response)

        assert response.status_code == 400
        assert "function addModifyLine" in page_body(content)
        assert "function addModifyLine" not in page_head(content)

    def test_products_fragment_should_still_resolve_add_line_by_name(
        self,
    ) -> None:
        """The swapped-in fragment keeps resolving ``addModifyLine`` by name.

        ``modify_products.html`` is inserted with ``innerHTML`` and carries
        no script of its own: its "+ Agregar" button resolves the function
        from the window at click time. Moving the script into the content
        region must not change that contract - the page still publishes
        ``window.addModifyLine`` for the fragment to call.
        """
        vendor = _vendor_with_create_and_view_permission()
        sale = self._sale_for_vendor(vendor)

        fragment = _login_http_client().get(
            reverse("sales:modify_products", args=[sale.pk]),
            {"search": ""},
            HTTP_HX_REQUEST="true",
        )

        assert fragment.status_code == 200
        assert 'onclick="addModifyLine(' in fragment.content.decode()

    def test_removal_toggle_should_stay_idempotent_by_construction(self) -> None:
        """The delegated handlers keep their stateless, re-registrable shape.

        The listeners live on ``document``, which survives the swap, so
        every visit re-registers them and a handler may run more than once
        for one event. That is harmless only while the effect is a pure
        write of the current intent (the ``data-removed`` attribute) plus a
        total recomputed from the DOM as it stands - so this pins the
        attribute-based mechanism, and a future edit that accumulates
        per-visit state here would have to change this markup first.
        """
        sale = self._sale_for_vendor(_vendor_with_create_and_view_permission())

        body = page_body(_content(self._modify_page(sale)))

        assert "setAttribute('data-removed'" in body
        assert "removeAttribute('data-removed')" in body
        # And ``addModifyLine`` re-adding the same product stays a no-op on a
        # second run of the handler, because it refuses a row that exists.
        assert "getElementById('added-line-'" in body


class TestVendorCancelRequiresPermission:
    """Cancelling a Sale requires the sales.create permission."""

    def test_anonymous_redirects_to_login(self) -> None:
        """Unauthenticated users are redirected to login."""
        client = HttpClient()
        response = client.post(reverse("sales:cancel", args=[ZERO_UUID]))
        assert response.status_code == 302
        assert "login" in response.get("Location", "")

    def test_vendor_without_permission_gets_403(self) -> None:
        """A user without sales.create cannot cancel a Sale."""
        UserFactory(email="noperm@example.com")
        client = HttpClient()
        client.login(email="noperm@example.com", password=VENDOR_PASSWORD)
        response = client.post(reverse("sales:cancel", args=[ZERO_UUID]))
        assert response.status_code == 403


class TestVendorCancelPost:
    """Cancelling moves the Sale to the read-only cancelled state."""

    def test_cancel_sets_status_to_cancelled(self) -> None:
        """A POST with a reason changes the Sale status."""
        vendor = _vendor_with_create_and_view_permission()
        client_obj = ClientFactory(price_list=_default_pricelist())
        product = ProductFactory(name="Papas Limón")
        add_pricelist_item(client_obj.price_list, product, 1500)
        sale = _registered_sale(vendor, client_obj, product, quantity=2)

        client = _login_http_client()
        response = client.post(
            reverse("sales:cancel", args=[sale.pk]),
            {"reason": Sale.CancellationReason.ERROR_AL_REGISTRAR},
        )

        assert response.status_code == 302
        assert reverse("sales:detail", args=[sale.pk]) in response["Location"]
        sale.refresh_from_db()
        assert sale.status == Sale.Status.CANCELLED
        assert sale.cancel_reason == Sale.CancellationReason.ERROR_AL_REGISTRAR

    def test_cancel_get_renders_the_reason_form(self) -> None:
        """The confirmation dialog leads to a screen that asks for a reason."""
        vendor = _vendor_with_create_and_view_permission()
        client_obj = ClientFactory(price_list=_default_pricelist())
        product = ProductFactory()
        add_pricelist_item(client_obj.price_list, product, 1500)
        sale = _registered_sale(vendor, client_obj, product, quantity=2)

        client = _login_http_client()
        response = client.get(reverse("sales:cancel", args=[sale.pk]))

        assert response.status_code == 200
        content = _content(response)
        assert "Motivo de la anulaci" in content
        assert "Anular venta" in content

    def test_cancel_without_reason_re_renders_the_form(self) -> None:
        """A cancellation nobody can explain is not accepted."""
        vendor = _vendor_with_create_and_view_permission()
        client_obj = ClientFactory(price_list=_default_pricelist())
        product = ProductFactory()
        add_pricelist_item(client_obj.price_list, product, 1500)
        sale = _registered_sale(vendor, client_obj, product, quantity=2)

        client = _login_http_client()
        response = client.post(reverse("sales:cancel", args=[sale.pk]), {})

        assert response.status_code == 400
        body = page_body(_content(response))
        assert "obligatorio" in body
        sale.refresh_from_db()
        assert sale.status == Sale.Status.ACTIVE
        assert not StockMovement.objects.filter(sale=sale).exists()

    def test_cancel_reason_otro_requires_a_note(self) -> None:
        """``otro`` is only accepted together with an explanation."""
        vendor = _vendor_with_create_and_view_permission()
        client_obj = ClientFactory(price_list=_default_pricelist())
        product = ProductFactory()
        add_pricelist_item(client_obj.price_list, product, 1500)
        sale = _registered_sale(vendor, client_obj, product, quantity=2)

        client = _login_http_client()
        response = client.post(
            reverse("sales:cancel", args=[sale.pk]),
            {"reason": Sale.CancellationReason.OTHER},
        )

        assert response.status_code == 400
        body = page_body(_content(response))
        assert "nota" in body
        sale.refresh_from_db()
        assert sale.status == Sale.Status.ACTIVE
        assert not StockMovement.objects.filter(sale=sale).exists()

    def test_cancel_reason_otro_with_note_is_accepted(self) -> None:
        """The free-text reason needs its note to be auditable."""
        vendor = _vendor_with_create_and_view_permission()
        client_obj = ClientFactory(price_list=_default_pricelist())
        product = ProductFactory()
        add_pricelist_item(client_obj.price_list, product, 1500)
        sale = _registered_sale(vendor, client_obj, product, quantity=2)

        client = _login_http_client()
        response = client.post(
            reverse("sales:cancel", args=[sale.pk]),
            {
                "reason": Sale.CancellationReason.OTHER,
                "notes": "El cliente devolvió la mercadería.",
            },
        )

        assert response.status_code == 302
        sale.refresh_from_db()
        assert sale.status == Sale.Status.CANCELLED
        assert sale.cancel_notes == "El cliente devolvió la mercadería."

    def test_cancel_is_idempotent(self) -> None:
        """Cancelling an already-cancelled Sale is a no-op."""
        vendor = _vendor_with_create_and_view_permission()
        client_obj = ClientFactory(price_list=_default_pricelist())
        product = ProductFactory(name="Papas Limón")
        add_pricelist_item(client_obj.price_list, product, 1500)
        sale = _registered_sale(vendor, client_obj, product, quantity=2)

        client = _login_http_client()
        client.post(
            reverse("sales:cancel", args=[sale.pk]),
            {"reason": Sale.CancellationReason.VENTA_DUPLICADA},
        )
        response = client.post(
            reverse("sales:cancel", args=[sale.pk]),
            {"reason": Sale.CancellationReason.VENTA_DUPLICADA},
        )

        assert response.status_code == 302
        assert reverse("sales:detail", args=[sale.pk]) in response["Location"]
        sale.refresh_from_db()
        assert sale.status == Sale.Status.CANCELLED

    def test_cancel_404_for_other_vendors_sale(self) -> None:
        """Another Vendor's Sale cannot be cancelled (BR-007)."""
        _vendor_with_create_and_view_permission()
        vendor_b = VendorFactory(email=OTHER_EMAIL)
        client_obj = ClientFactory(price_list=_default_pricelist())
        product = ProductFactory()
        add_pricelist_item(client_obj.price_list, product, 1500)
        sale = _registered_sale(vendor_b, client_obj, product, quantity=2)

        client = _login_http_client()
        response = client.post(reverse("sales:cancel", args=[sale.pk]), {})
        assert response.status_code == 404

    def test_cancel_trigger_shown_on_detail_for_active_sale(self) -> None:
        """The detail of an active Sale carries the shared confirm trigger."""
        vendor = _vendor_with_create_and_view_permission()
        client_obj = ClientFactory(price_list=_default_pricelist())
        product = ProductFactory(name="Papas Limón")
        add_pricelist_item(client_obj.price_list, product, 1500)
        sale = _registered_sale(vendor, client_obj, product, quantity=2)

        client = _login_http_client()
        response = client.get(reverse("sales:detail", args=[sale.pk]))
        content = _content(response)

        assert confirm_trigger_count(content) == 1
        assert reverse("sales:cancel", args=[sale.pk]) in page_body(content)

    def test_cancel_trigger_not_shown_when_cancelled(self) -> None:
        """The detail of a cancelled Sale offers no cancel action."""
        vendor = _vendor_with_create_and_view_permission()
        client_obj = ClientFactory(price_list=_default_pricelist())
        product = ProductFactory(name="Papas Limón")
        add_pricelist_item(client_obj.price_list, product, 1500)
        sale = _registered_sale(vendor, client_obj, product, quantity=2)
        _cancelled(vendor, sale)

        client = _login_http_client()
        response = client.get(reverse("sales:detail", args=[sale.pk]))
        content = _content(response)

        assert confirm_trigger_count(content) == 0
        assert reverse("sales:cancel", args=[sale.pk]) not in page_body(content)


class TestModifyNoOp:
    """Submitting the unchanged state leaves the Sale active."""

    def test_submitting_same_quantities_leaves_status_active(self) -> None:
        """Re-submitting the current quantities is a no-op (ADR 0005)."""
        vendor = _vendor_with_create_and_view_permission()
        client_obj = ClientFactory(price_list=_default_pricelist())
        product = ProductFactory(name="Papas Limón")
        add_pricelist_item(client_obj.price_list, product, 1500)
        sale = _registered_sale(vendor, client_obj, product, quantity=2)

        client = _login_http_client()
        response = client.post(
            reverse("sales:modify", args=[sale.pk]),
            modify_payload(sale),
        )

        assert response.status_code == 302
        assert reverse("sales:detail", args=[sale.pk]) in response["Location"]
        sale.refresh_from_db()
        assert sale.status == Sale.Status.ACTIVE
        assert sale.total == 3000
