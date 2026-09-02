"""Tests for the admin sales query views (ticket 10).

Covers the Administrator's view of all sales: list with filters and
aggregated totals, sale detail, and receipt display. Uses the real
PostgreSQL database (``@pytest.mark.django_db``) since these are
integration tests exercising ORM queries and template rendering.
"""

import pytest
from django.contrib.auth.models import Permission
from django.test import Client
from django.urls import reverse

from apps.accounts.models import User
from apps.customers.models import Client as ClientModel
from apps.customers.services import create_client
from apps.pricing.models import PriceList
from apps.pricing.services import add_pricelist_item
from apps.products.models import Product
from apps.sales.models import Sale
from apps.sales.services import register_sale

ADMIN_EMAIL = "admin@example.com"
ADMIN_PASSWORD = "password123"


def _default_pricelist() -> PriceList:
    """Return the default PriceList seeded by the bootstrap migration."""
    return PriceList.objects.get(is_default=True)


def _make_vendor(email: str = "vendedora@example.com") -> User:
    """Create and return a persisted vendor user."""
    return User.objects.create_user(
        email=email,
        password=ADMIN_PASSWORD,
        first_name="Ana",
        last_name="Vega",
    )


def _make_admin() -> None:
    """Create a persisted admin user granted the sales.view permission."""
    User.objects.create_user(
        email=ADMIN_EMAIL,
        password=ADMIN_PASSWORD,
        first_name="Admin",
        last_name="User",
        is_staff=True,
    ).user_permissions.add(*Permission.objects.filter(codename="view_sale"))


def _login_admin() -> Client:
    """Return an authenticated test client for the admin user."""
    _make_admin()
    client = Client()
    client.login(email=ADMIN_EMAIL, password=ADMIN_PASSWORD)
    return client


def _make_product(name: str = "Papas Limón") -> Product:
    """Create and return a persisted product."""
    return Product.objects.create(name=name)


def _make_client(price_list: PriceList | None = None) -> ClientModel:
    """Create and return a persisted active client."""
    if price_list is None:
        price_list = _default_pricelist()
    return create_client(
        business_name="Tienda Test",
        first_name="Juan",
        first_last_name="Pérez",
        price_list=price_list,
    )


def _make_sale(
    vendor: User,
    client: ClientModel,
    product: Product,
    quantity: int = 2,
) -> Sale:
    """Register a sale and return it."""
    return register_sale(
        vendor=vendor,
        client=client,
        items=[{"product": product, "quantity": quantity}],
        html_content="<p>comprobante</p>",
    )


@pytest.mark.django_db
class TestAdminSalesListRequiresPermission:
    """The sales list view requires the sales.view permission."""

    def test_anonymous_user_redirected_to_login(self) -> None:
        """Unauthenticated users are redirected to login."""
        client = Client()
        response = client.get(reverse("sales:admin_sales_list"))
        assert response.status_code == 302
        assert "login" in response.get("Location", "")

    def test_user_without_permission_gets_403(self) -> None:
        """A user without sales.view cannot access the list."""
        _make_vendor("noperm@example.com")
        client = Client()
        client.login(email="noperm@example.com", password=ADMIN_PASSWORD)
        response = client.get(reverse("sales:admin_sales_list"))
        assert response.status_code == 403

    def test_user_with_permission_can_access(self) -> None:
        """A user with sales.view can access the list."""
        client = _login_admin()
        response = client.get(reverse("sales:admin_sales_list"))
        assert response.status_code == 200


@pytest.mark.django_db
class TestAdminSalesListContent:
    """The sales list shows all sales with correct columns and data."""

    def test_list_displays_sale_summary(self) -> None:
        """Each sale row shows date, client, vendor, status, and total."""
        vendor = _make_vendor()
        client_obj = _make_client()
        product = _make_product()
        add_pricelist_item(client_obj.price_list, product, 1500)
        sale = _make_sale(vendor, client_obj, product, quantity=3)

        client = _login_admin()
        response = client.get(reverse("sales:admin_sales_list"))
        content = response.content.decode()

        assert str(sale.pk) in content
        assert client_obj.business_name in content
        assert "Ana Vega" in content
        assert "Activa" in content
        assert "4500" in content

    def test_empty_list_renders_without_error(self) -> None:
        """A list with no sales renders without error."""
        client = _login_admin()
        response = client.get(reverse("sales:admin_sales_list"))
        assert response.status_code == 200


@pytest.mark.django_db
class TestAdminSalesListFilters:
    """Filters narrow the sales list correctly."""

    def test_filter_by_date_range(self) -> None:
        """Date range filters include only sales within the range."""
        vendor = _make_vendor()
        client_obj = _make_client()
        product = _make_product()
        add_pricelist_item(client_obj.price_list, product, 1500)
        sale = _make_sale(vendor, client_obj, product)

        client = _login_admin()
        today = sale.created_at.strftime("%Y-%m-%d")
        response = client.get(
            reverse("sales:admin_sales_list"),
            {"date_from": today, "date_to": today},
        )
        content = response.content.decode()
        assert str(sale.pk) in content

    def test_filter_by_date_range_excludes_outside(self) -> None:
        """Sales outside the date range are excluded."""
        vendor = _make_vendor()
        client_obj = _make_client()
        product = _make_product()
        add_pricelist_item(client_obj.price_list, product, 1500)
        sale = _make_sale(vendor, client_obj, product)

        client = _login_admin()
        response = client.get(
            reverse("sales:admin_sales_list"),
            {"date_from": "2099-01-01", "date_to": "2099-12-31"},
        )
        content = response.content.decode()
        assert str(sale.pk) not in content

    def test_filter_by_client(self) -> None:
        """Client filter shows only sales for that client."""
        vendor = _make_vendor()
        client_obj = _make_client()
        _make_client()
        product = _make_product()
        add_pricelist_item(client_obj.price_list, product, 1500)
        sale = _make_sale(vendor, client_obj, product)

        client = _login_admin()
        response = client.get(
            reverse("sales:admin_sales_list"),
            {"client": str(client_obj.pk)},
        )
        content = response.content.decode()
        assert str(sale.pk) in content

    def test_filter_by_vendor(self) -> None:
        """Vendor filter shows only sales by that vendor."""
        vendor = _make_vendor()
        _make_vendor("other@example.com")
        client_obj = _make_client()
        product = _make_product()
        add_pricelist_item(client_obj.price_list, product, 1500)
        sale = _make_sale(vendor, client_obj, product)

        client = _login_admin()
        response = client.get(
            reverse("sales:admin_sales_list"),
            {"vendor": str(vendor.pk)},
        )
        content = response.content.decode()
        assert str(sale.pk) in content

    def test_filter_by_status(self) -> None:
        """Status filter shows only sales with that status."""
        vendor = _make_vendor()
        client_obj = _make_client()
        product = _make_product()
        add_pricelist_item(client_obj.price_list, product, 1500)
        sale = _make_sale(vendor, client_obj, product)

        client = _login_admin()
        response = client.get(
            reverse("sales:admin_sales_list"),
            {"status": Sale.Status.ACTIVE},
        )
        content = response.content.decode()
        assert str(sale.pk) in content

    def test_filter_by_status_excludes_non_matching(self) -> None:
        """Status filter excludes sales that don't match."""
        vendor = _make_vendor()
        client_obj = _make_client()
        product = _make_product()
        add_pricelist_item(client_obj.price_list, product, 1500)
        sale = _make_sale(vendor, client_obj, product)

        client = _login_admin()
        response = client.get(
            reverse("sales:admin_sales_list"),
            {"status": Sale.Status.CANCELLED},
        )
        content = response.content.decode()
        assert str(sale.pk) not in content


@pytest.mark.django_db
class TestAdminSalesAggregatedTotals:
    """Aggregated totals reflect the current filter correctly."""

    def test_totals_show_count_and_amount(self) -> None:
        """The summary shows the total sale count and total COP amount."""
        vendor = _make_vendor()
        client_obj = _make_client()
        product = _make_product()
        add_pricelist_item(client_obj.price_list, product, 1500)
        _make_sale(vendor, client_obj, product, quantity=2)
        _make_sale(vendor, client_obj, product, quantity=3)

        client = _login_admin()
        response = client.get(reverse("sales:admin_sales_list"))
        content = response.content.decode()

        assert ">2</span>" in content
        assert "7500" in content

    def test_totals_exclude_filtered_out_sales(self) -> None:
        """Totals only count sales matching the active vendor filter."""
        vendor = _make_vendor()
        other_vendor = _make_vendor("other@example.com")
        client_obj = _make_client()
        product = _make_product()
        add_pricelist_item(client_obj.price_list, product, 1500)
        _make_sale(vendor, client_obj, product, quantity=2)
        _make_sale(vendor, client_obj, product, quantity=1)
        _make_sale(other_vendor, client_obj, product, quantity=5)

        client = _login_admin()
        response = client.get(
            reverse("sales:admin_sales_list"),
            {"vendor": str(vendor.pk)},
        )
        content = response.content.decode()
        assert ">2</span>" in content
        assert "4500" in content


@pytest.mark.django_db
class TestAdminSaleDetail:
    """The sale detail view shows all line items and receipt info."""

    def test_detail_shows_items_and_totals(self) -> None:
        """The detail page shows product names, quantities, unit prices, subtotals."""
        vendor = _make_vendor()
        client_obj = _make_client()
        chip1 = _make_product("Papas Limón")
        chip2 = _make_product("Papas BBQ")
        add_pricelist_item(client_obj.price_list, chip1, 1500)
        add_pricelist_item(client_obj.price_list, chip2, 2000)
        sale = _make_sale(vendor, client_obj, chip1, quantity=2)

        client = _login_admin()
        response = client.get(
            reverse("sales:admin_sale_detail", args=[sale.pk]),
        )
        content = response.content.decode()
        assert "Papas Limón" in content
        assert "2" in content
        assert "1500" in content
        assert "3000" in content

    def test_detail_requires_permission(self) -> None:
        """A user without sales.view gets 403."""
        _make_vendor("noperm@example.com")
        vendor = _make_vendor()
        client_obj = _make_client()
        product = _make_product()
        add_pricelist_item(client_obj.price_list, product, 1500)
        sale = _make_sale(vendor, client_obj, product)

        client = Client()
        client.login(email="noperm@example.com", password=ADMIN_PASSWORD)
        response = client.get(
            reverse("sales:admin_sale_detail", args=[sale.pk]),
        )
        assert response.status_code == 403

    def test_detail_404_for_nonexistent_sale(self) -> None:
        """A nonexistent sale ID returns 404."""
        client = _login_admin()
        response = client.get(
            reverse(
                "sales:admin_sale_detail",
                args=["00000000-0000-0000-0000-000000000000"],
            ),
        )
        assert response.status_code == 404

    def test_detail_links_to_receipt(self) -> None:
        """The detail view provides a link to the receipt page."""
        vendor = _make_vendor()
        client_obj = _make_client()
        product = _make_product()
        add_pricelist_item(client_obj.price_list, product, 1500)
        sale = _make_sale(vendor, client_obj, product)

        client = _login_admin()
        response = client.get(
            reverse("sales:admin_sale_detail", args=[sale.pk]),
        )
        content = response.content.decode()
        receipt_url = reverse("sales:admin_sale_receipt", args=[sale.pk])
        assert receipt_url in content


@pytest.mark.django_db
class TestAdminSaleReceipt:
    """The receipt view renders a responsive, printable receipt."""

    def test_receipt_shows_number_and_client_info(self) -> None:
        """Receipt displays receipt number, date, client name, vendor name."""
        vendor = _make_vendor()
        client_obj = _make_client()
        product = _make_product()
        add_pricelist_item(client_obj.price_list, product, 1500)
        sale = _make_sale(vendor, client_obj, product)

        client = _login_admin()
        response = client.get(
            reverse("sales:admin_sale_receipt", args=[sale.pk]),
        )
        content = response.content.decode()
        assert sale.receipt.number in content
        assert client_obj.business_name in content
        assert "Ana Vega" in content

    def test_receipt_shows_line_items(self) -> None:
        """Receipt displays product name, quantity, unit price, subtotal."""
        vendor = _make_vendor()
        client_obj = _make_client()
        product = _make_product()
        add_pricelist_item(client_obj.price_list, product, 1500)
        sale = _make_sale(vendor, client_obj, product, quantity=3)

        client = _login_admin()
        response = client.get(
            reverse("sales:admin_sale_receipt", args=[sale.pk]),
        )
        content = response.content.decode()
        assert "Papas Limón" in content
        assert "1500" in content
        assert "4500" in content

    def test_receipt_has_print_media_style(self) -> None:
        """Receipt template includes @media print styles."""
        vendor = _make_vendor()
        client_obj = _make_client()
        product = _make_product()
        add_pricelist_item(client_obj.price_list, product, 1500)
        sale = _make_sale(vendor, client_obj, product)

        client = _login_admin()
        response = client.get(
            reverse("sales:admin_sale_receipt", args=[sale.pk]),
        )
        content = response.content.decode()
        assert "@media print" in content

    def test_receipt_requires_permission(self) -> None:
        """A user without sales.view gets 403."""
        _make_vendor("noperm@example.com")
        vendor = _make_vendor()
        client_obj = _make_client()
        product = _make_product()
        add_pricelist_item(client_obj.price_list, product, 1500)
        sale = _make_sale(vendor, client_obj, product)

        client = Client()
        client.login(email="noperm@example.com", password=ADMIN_PASSWORD)
        response = client.get(
            reverse("sales:admin_sale_receipt", args=[sale.pk]),
        )
        assert response.status_code == 403

    def test_receipt_shows_total(self) -> None:
        """Receipt displays the sale total."""
        vendor = _make_vendor()
        client_obj = _make_client()
        product = _make_product()
        add_pricelist_item(client_obj.price_list, product, 1500)
        sale = _make_sale(vendor, client_obj, product, quantity=2)

        client = _login_admin()
        response = client.get(
            reverse("sales:admin_sale_receipt", args=[sale.pk]),
        )
        content = response.content.decode()
        assert "3000" in content
