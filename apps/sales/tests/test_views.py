"""Tests for the admin sales query views (ticket 10).

Covers the Administrator's view of all sales: list with filters and
aggregated totals, sale detail, and receipt display. Uses the real
PostgreSQL database (``@pytest.mark.django_db``) since these are
integration tests exercising ORM queries and template rendering.
"""

import datetime
import re

import pytest
from django.db import connection
from django.test import Client
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import User
from apps.accounts.tests.factories import (
    AdministratorFactory,
    UserFactory,
    VendorFactory,
)
from apps.customers.models import Client as ClientModel
from apps.customers.services import create_client
from apps.customers.tests.factories import ClientFactory
from apps.pricing.models import PriceList
from apps.pricing.services import add_pricelist_item
from apps.products.models import Product
from apps.products.tests.factories import ProductFactory
from apps.sales.forms import SalesFilterForm
from apps.sales.models import Sale
from apps.sales.services import cancel_sale, register_sale
from apps.sales.tests.factories import SaleFactory
from apps.sales.views import ADMIN_SALES_LIST_PAGE_SIZE
from tests.markup import control_opening_tag, page_body

ADMIN_EMAIL = "admin@example.com"
ADMIN_PASSWORD = "password123"


def _default_pricelist() -> PriceList:
    """Return the default PriceList seeded by the bootstrap migration."""
    return PriceList.objects.get(is_default=True)


def _make_admin() -> User:
    """Create a persisted non-superuser Administrator for business screens."""
    return AdministratorFactory(email=ADMIN_EMAIL)  # type: ignore[return-value]


def _login_admin() -> Client:
    """Return an authenticated test client for the admin user."""
    _make_admin()
    client = Client()
    client.login(email=ADMIN_EMAIL, password=ADMIN_PASSWORD)
    return client


def _make_sale(
    actor: User,
    client: ClientModel,
    product: Product,
    quantity: int = 2,
) -> Sale:
    """Register a sale and return it."""
    return register_sale(
        actor=actor,
        client=client,
        items=[{"product": product, "quantity": quantity}],
    )


def _sale_with_items(actor: User, item_count: int) -> Sale:
    """Register a sale with ``item_count`` distinct products."""
    client = ClientFactory()
    items = []
    for _ in range(item_count):
        product = ProductFactory()
        add_pricelist_item(client.price_list, product, 1500)
        items.append({"product": product, "quantity": 2})
    return register_sale(actor=actor, client=client, items=items)


@pytest.mark.django_db
class TestAdminSalesListRequiresPermission:
    """The sales list view requires the sales.view permission."""

    def test_list_redirects_when_user_is_anonymous(self) -> None:
        """Unauthenticated users are redirected to login."""
        client = Client()
        response = client.get(reverse("sales:admin_sales_list"))
        assert response.status_code == 302
        assert "login" in response.get("Location", "")

    def test_list_returns_403_when_user_lacks_permission(self) -> None:
        """A user without sales.view cannot access the list."""
        UserFactory(email="noperm@example.com")
        client = Client()
        client.login(email="noperm@example.com", password=ADMIN_PASSWORD)
        response = client.get(reverse("sales:admin_sales_list"))
        assert response.status_code == 403

    def test_list_returns_200_when_user_has_permission(self) -> None:
        """A user with sales.view can access the list."""
        client = _login_admin()
        response = client.get(reverse("sales:admin_sales_list"))
        assert response.status_code == 200


@pytest.mark.django_db
class TestAdminSalesListContent:
    """The sales list shows all sales with correct columns and data."""

    def test_list_displays_sale_summary(self) -> None:
        """Each sale row shows date, client, vendor, status, and total."""
        vendor = VendorFactory()
        client_obj = ClientFactory()
        product = ProductFactory()
        add_pricelist_item(client_obj.price_list, product, 1500)
        sale = _make_sale(actor=vendor, client=client_obj, product=product, quantity=3)

        client = _login_admin()
        response = client.get(reverse("sales:admin_sales_list"))
        content = response.content.decode()

        assert str(sale.pk) in content
        assert client_obj.business_name in content
        assert f"{vendor.first_name} {vendor.last_name}" in content
        assert "Activa" in content
        assert "$ 4.500" in content

    def test_empty_list_renders_without_error(self) -> None:
        """A list with no sales renders without error."""
        client = _login_admin()
        response = client.get(reverse("sales:admin_sales_list"))
        assert response.status_code == 200


@pytest.mark.django_db
class TestAdminSalesListFilters:
    """Filters narrow the sales list correctly."""

    def test_status_choices_are_the_model_labels(self) -> None:
        """The filter's vocabulary is the model's, item for item.

        ``SalesFilterForm.STATUS_CHOICES`` used to re-spell the three states
        in the masculine ("Activo / Modificado / Cancelado") while the badge
        and the receipt use the model's own ("Activa / Modificada /
        Cancelada"). Deriving the choices from ``Sale.Status`` removes the
        second spelling instead of replacing it.
        """
        assert dict(SalesFilterForm.STATUS_CHOICES) == {
            "": "Todos",
            **dict(Sale.Status.choices),
        }
        assert [value for value, _label in SalesFilterForm.STATUS_CHOICES] == [
            "",
            *[value for value, _label in Sale.Status.choices],
        ]

    def test_status_choices_keep_the_internal_values(self) -> None:
        """Relabeling must not touch the values in circulation.

        ``?status=active`` is in saved URLs and browser history from before
        the rename, so the value half of each choice is frozen: only the label
        moved. "Cancelada" also stays "Cancelada" - "Anulada" would read
        symmetrically with the "Anular" action but would contradict the
        receipt the customer already holds.
        """
        values = [value for value, _label in SalesFilterForm.STATUS_CHOICES if value]

        assert values == ["active", "modified", "cancelled"]
        assert dict(SalesFilterForm.STATUS_CHOICES) == {
            "": "Todos",
            "active": "Activa",
            "modified": "Modificada",
            "cancelled": "Cancelada",
        }

    def test_status_choices_are_not_renamed_to_anulada(self) -> None:
        """ "Anular" is the action verb; the state keeps its own name."""
        assert all(
            label != "Anulada"
            for value, label in SalesFilterForm.STATUS_CHOICES
            if value
        )
        assert Sale.Status.CANCELLED.label == "Cancelada"

    def test_filter_by_date_range_includes_sale_when_within_range(self) -> None:
        """Date range filters include only sales within the range."""
        vendor = VendorFactory()
        client_obj = ClientFactory()
        product = ProductFactory()
        add_pricelist_item(client_obj.price_list, product, 1500)
        _make_sale(actor=vendor, client=client_obj, product=product)

        client = _login_admin()
        today = timezone.localdate().isoformat()
        response = client.get(
            reverse("sales:admin_sales_list"),
            {"date_from": today, "date_to": today},
        )
        content = response.content.decode()
        assert "No se encontraron ventas" not in content

    def test_filter_by_date_range_excludes_sale_when_outside_range(self) -> None:
        """Sales outside the date range are excluded."""
        vendor = VendorFactory()
        client_obj = ClientFactory()
        product = ProductFactory()
        add_pricelist_item(client_obj.price_list, product, 1500)
        sale = _make_sale(actor=vendor, client=client_obj, product=product)

        client = _login_admin()
        response = client.get(
            reverse("sales:admin_sales_list"),
            # A past window, not a future one: both bounds are refused after
            # today, and the point of the test is only that the sale is outside.
            {"date_from": "1999-01-01", "date_to": "1999-12-31"},
        )
        content = response.content.decode()
        assert str(sale.pk) not in content

    def test_filter_by_client_includes_matching_and_excludes_other(self) -> None:
        """Client filter shows only sales for that client, not others."""
        vendor = VendorFactory()
        client_a = ClientFactory()
        client_b = create_client(
            business_name="Tienda Otro",
            first_name="Maria",
            first_last_name="López",
            price_list=_default_pricelist(),
        )
        product_a = ProductFactory(name="Papas Limón")
        product_b = ProductFactory(name="Papas BBQ")
        add_pricelist_item(client_a.price_list, product_a, 1500)
        add_pricelist_item(client_b.price_list, product_b, 2000)
        sale_a = _make_sale(vendor, client_a, product_a, quantity=2)
        sale_b = _make_sale(vendor, client_b, product_b, quantity=3)

        client = _login_admin()
        response = client.get(
            reverse("sales:admin_sales_list"),
            {"client": str(client_a.pk)},
        )
        content = response.content.decode()
        assert str(sale_a.pk) in content
        assert str(sale_b.pk) not in content

    def test_filter_by_vendor_includes_matching_and_excludes_other(self) -> None:
        """Vendor filter shows only sales by that vendor, not others."""
        vendor_a = VendorFactory()
        vendor_b = VendorFactory(email="other@example.com")
        client_obj = ClientFactory()
        product = ProductFactory()
        add_pricelist_item(client_obj.price_list, product, 1500)
        sale_a = _make_sale(
            actor=vendor_a, client=client_obj, product=product, quantity=2
        )
        sale_b = _make_sale(
            actor=vendor_b, client=client_obj, product=product, quantity=3
        )

        client = _login_admin()
        response = client.get(
            reverse("sales:admin_sales_list"),
            {"vendor": str(vendor_a.pk)},
        )
        content = response.content.decode()
        assert str(sale_a.pk) in content
        assert str(sale_b.pk) not in content

    def test_filter_by_status_includes_matching(self) -> None:
        """Status filter shows only sales with that status."""
        vendor = VendorFactory()
        client_obj = ClientFactory()
        product = ProductFactory()
        add_pricelist_item(client_obj.price_list, product, 1500)
        sale = _make_sale(actor=vendor, client=client_obj, product=product)

        client = _login_admin()
        response = client.get(
            reverse("sales:admin_sales_list"),
            {"status": Sale.Status.ACTIVE},
        )
        content = response.content.decode()
        assert str(sale.pk) in content

    def test_filter_by_status_excludes_non_matching(self) -> None:
        """Status filter excludes sales that don't match."""
        vendor = VendorFactory()
        client_obj = ClientFactory()
        product = ProductFactory()
        add_pricelist_item(client_obj.price_list, product, 1500)
        sale = _make_sale(actor=vendor, client=client_obj, product=product)

        client = _login_admin()
        response = client.get(
            reverse("sales:admin_sales_list"),
            {"status": Sale.Status.CANCELLED},
        )
        content = response.content.decode()
        assert str(sale.pk) not in content

    def test_status_filter_renders_the_model_labels(self) -> None:
        """The filter and the badge speak the same word for the same state.

        The filter used to say "Activo / Modificado / Cancelado" while the
        shared badge and the receipt said "Activa / Modificada / Cancelada",
        so one screen - the Administrator's sales list - showed a sale as
        "Cancelado" in its filter and "Cancelada" in its own table. The
        labels are now the model's own, so the two cannot drift again.
        """
        client = _login_admin()
        response = client.get(reverse("sales:admin_sales_list"))
        content = response.content.decode()
        # Spanish labels must appear in the rendered form
        assert "Activa" in content
        assert "Modificada" in content
        assert "Cancelada" in content
        # ...and the masculine variants, which this list must not show
        assert ">Activo<" not in content
        assert ">Modificado<" not in content
        assert ">Cancelado<" not in content
        # English enum values must NOT appear as visible option text
        # (they may appear as <option value=""> but not as label text)
        assert ">active<" not in content
        assert ">modified<" not in content
        assert ">cancelled<" not in content

    def test_status_filter_submits_internal_enum_values(self) -> None:
        """Submitting Spanish labels filters by internal enum values."""
        vendor = VendorFactory()
        client_obj = ClientFactory()
        product = ProductFactory()
        add_pricelist_item(client_obj.price_list, product, 1500)
        sale = _make_sale(actor=vendor, client=client_obj, product=product)

        client = _login_admin()
        # Submit the internal enum value (not the Spanish label)
        response = client.get(
            reverse("sales:admin_sales_list"),
            {"status": "active"},
        )
        content = response.content.decode()
        assert str(sale.pk) in content


@pytest.mark.django_db
class TestAdminSalesAggregatedTotals:
    """Aggregated totals reflect the current filter correctly."""

    def test_totals_show_count_and_amount(self) -> None:
        """The summary shows the total sale count and total COP amount."""
        vendor = VendorFactory()
        client_obj = ClientFactory()
        product = ProductFactory()
        add_pricelist_item(client_obj.price_list, product, 1500)
        _make_sale(actor=vendor, client=client_obj, product=product, quantity=2)
        _make_sale(actor=vendor, client=client_obj, product=product, quantity=3)

        client = _login_admin()
        response = client.get(reverse("sales:admin_sales_list"))

        totals = response.context["totals"]
        assert totals["count"] == 2
        assert totals["total"] == 7500
        assert isinstance(totals["total"], int)

    def test_totals_exclude_filtered_out_sales(self) -> None:
        """Totals only count sales matching the active vendor filter."""
        vendor = VendorFactory()
        other_vendor = VendorFactory(email="other@example.com")
        client_obj = ClientFactory()
        product = ProductFactory()
        add_pricelist_item(client_obj.price_list, product, 1500)
        _make_sale(actor=vendor, client=client_obj, product=product, quantity=2)
        _make_sale(actor=vendor, client=client_obj, product=product, quantity=1)
        _make_sale(actor=other_vendor, client=client_obj, product=product, quantity=5)

        client = _login_admin()
        response = client.get(
            reverse("sales:admin_sales_list"),
            {"vendor": str(vendor.pk)},
        )

        totals = response.context["totals"]
        assert totals["count"] == 2
        assert totals["total"] == 4500
        assert isinstance(totals["total"], int)

    def test_without_a_status_filter_totals_include_cancelled_sales_as_a_subtotal(
        self,
    ) -> None:
        """The list is a historical record: every status stays in its total.

        The dashboard excludes cancelled Sales from its KPIs, but the
        Administrator list and its total are a filter subtotal over every
        lifecycle status - never a KPI (ADR 0021).
        """
        vendor = VendorFactory()
        SaleFactory(vendor=vendor, total=1250, status=Sale.Status.ACTIVE)
        SaleFactory(vendor=vendor, total=500, status=Sale.Status.MODIFIED)
        SaleFactory(vendor=vendor, total=700, status=Sale.Status.CANCELLED)

        client = _login_admin()
        response = client.get(reverse("sales:admin_sales_list"))

        totals = response.context["totals"]
        assert totals["count"] == 3
        assert totals["total"] == 2450
        assert "Cancelada" in page_body(response.content.decode())

    def test_totals_zero_when_no_sales_match(self) -> None:
        """Zero matching sales produce integer 0 for total."""
        vendor = VendorFactory()
        client_obj = ClientFactory()
        product = ProductFactory()
        add_pricelist_item(client_obj.price_list, product, 1500)
        _make_sale(actor=vendor, client=client_obj, product=product, quantity=2)

        client = _login_admin()
        # Filter by cancelled status when only active sales exist
        response = client.get(
            reverse("sales:admin_sales_list"),
            {"status": Sale.Status.CANCELLED},
        )

        totals = response.context["totals"]
        assert totals["count"] == 0
        assert totals["total"] == 0
        assert isinstance(totals["total"], int)


@pytest.mark.django_db
class TestAdminSalesListPagination:
    """The Ventas table follows the shared pagination standard (UIX-091)."""

    def test_the_constant_should_match_the_table_standard(self) -> None:
        assert ADMIN_SALES_LIST_PAGE_SIZE == 25

    def test_first_page_should_hold_twenty_five_sales(self) -> None:
        SaleFactory.create_batch(30)
        admin = _login_admin()

        response = admin.get(reverse("sales:admin_sales_list"))
        content = response.content.decode()

        assert len(response.context["sales"]) == 25
        assert response.context["page_obj"].paginator.num_pages == 2
        assert "Mostrando registros 1-25 de 30" in content
        assert 'aria-label="Paginación"' in content
        assert "page=2" in content

    def test_second_page_should_hold_the_rest(self) -> None:
        SaleFactory.create_batch(30)
        admin = _login_admin()

        response = admin.get(reverse("sales:admin_sales_list"), {"page": "2"})
        content = response.content.decode()

        assert len(response.context["sales"]) == 5
        assert "Mostrando registros 26-30 de 30" in content
        assert "Anterior" in content

    def test_a_short_list_should_hide_the_whole_bar(self) -> None:
        SaleFactory.create_batch(3)
        admin = _login_admin()

        content = admin.get(reverse("sales:admin_sales_list")).content.decode()

        assert "Mostrando registros" not in content
        assert 'aria-label="Paginación"' not in content

    def test_page_links_should_preserve_the_active_filter(self) -> None:
        SaleFactory.create_batch(30)
        admin = _login_admin()

        response = admin.get(
            reverse("sales:admin_sales_list"),
            {"status": Sale.Status.ACTIVE},
        )

        next_url = response.context["next_url"]
        assert "status=active" in next_url
        assert "page=2" in next_url
        next_tag = control_opening_tag(
            page_body(response.content.decode()), "Siguiente"
        )
        assert 'hx-target="#sales-results"' in next_tag
        assert 'hx-select="#sales-results"' in next_tag
        assert 'hx-push-url="true"' in next_tag

    def test_out_of_range_page_should_clamp_to_the_last_one(self) -> None:
        SaleFactory.create_batch(30)
        admin = _login_admin()

        response = admin.get(reverse("sales:admin_sales_list"), {"page": "99"})

        assert response.context["page_obj"].number == 2
        assert len(response.context["sales"]) == 5


@pytest.mark.django_db
class TestAdminSaleDetail:
    """The sale detail view shows all line items and receipt info."""

    def test_detail_shows_items_and_totals(self) -> None:
        """The detail page shows product names, quantities, unit prices, subtotals."""
        vendor = VendorFactory()
        client_obj = ClientFactory()
        chip1 = ProductFactory(name="Papas Limón")
        chip2 = ProductFactory(name="Papas BBQ")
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
        assert "$ 1.500" in content
        assert "$ 3.000" in content

    def test_detail_requires_permission(self) -> None:
        """A user without sales.view gets 403."""
        UserFactory(email="noperm@example.com")
        vendor = VendorFactory()
        client_obj = ClientFactory()
        product = ProductFactory()
        add_pricelist_item(client_obj.price_list, product, 1500)
        sale = _make_sale(actor=vendor, client=client_obj, product=product)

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

    def test_detail_prints_in_place_without_the_receipt_tab(self) -> None:
        """UIX-093: the print action calls the browser, not a second page."""
        vendor = VendorFactory()
        client_obj = ClientFactory()
        product = ProductFactory()
        add_pricelist_item(client_obj.price_list, product, 1500)
        sale = _make_sale(actor=vendor, client=client_obj, product=product)

        client = _login_admin()
        response = client.get(
            reverse("sales:admin_sale_detail", args=[sale.pk]),
        )
        body = page_body(response.content.decode())
        receipt_url = reverse("sales:admin_sale_receipt", args=[sale.pk])

        assert 'onclick="window.print()"' in body
        assert receipt_url not in body

    def test_detail_when_rendered_should_lead_with_receipt_number(self) -> None:
        """UIX-047: the business identifier is the title, the UUID is secondary."""
        vendor = VendorFactory()
        client_obj = ClientFactory()
        product = ProductFactory()
        add_pricelist_item(client_obj.price_list, product, 1500)
        sale = _make_sale(actor=vendor, client=client_obj, product=product)

        body = page_body(
            _login_admin()
            .get(reverse("sales:admin_sale_detail", args=[sale.pk]))
            .content.decode()
        )

        assert f"Venta #{sale.receipt.number}" in body
        assert f"Venta #{sale.pk}" not in body
        assert str(sale.pk) in body
        assert "Copiar ID" in body

    def test_detail_should_offer_print_action_in_the_header(self) -> None:
        """UIX-047/UIX-093: the in-place print action sits with the title."""
        vendor = VendorFactory()
        client_obj = ClientFactory()
        product = ProductFactory()
        add_pricelist_item(client_obj.price_list, product, 1500)
        sale = _make_sale(actor=vendor, client=client_obj, product=product)

        body = page_body(
            _login_admin()
            .get(reverse("sales:admin_sale_detail", args=[sale.pk]))
            .content.decode()
        )
        print_button = re.search(
            r'<button\b[^>]*\bonclick="window\.print\(\)"[^>]*>',
            body,
        )

        assert print_button is not None
        assert 'type="button"' in print_button.group(0)
        assert "Imprimir comprobante" in body
        assert body.index("data-sale-detail-actions") < body.index(
            "Imprimir comprobante"
        )
        assert body.index("Imprimir comprobante") < body.index("Detalle de productos")

    def test_detail_should_group_transaction_and_client_information(self) -> None:
        """UIX-047: the metadata card separates the Sale from the Client."""
        vendor = VendorFactory()
        client_obj = ClientFactory()
        product = ProductFactory()
        add_pricelist_item(client_obj.price_list, product, 1500)
        sale = _make_sale(actor=vendor, client=client_obj, product=product)

        body = page_body(
            _login_admin()
            .get(reverse("sales:admin_sale_detail", args=[sale.pk]))
            .content.decode()
        )

        assert "Información de la venta" in body
        assert "Información del cliente" in body
        assert "Forma de pago" in body

    def test_detail_when_cancelled_should_keep_print_and_hide_write_actions(
        self,
    ) -> None:
        """UIX-047: a cancelled Sale is read-only but its receipt stays printable."""
        vendor = VendorFactory()
        client_obj = ClientFactory()
        product = ProductFactory()
        add_pricelist_item(client_obj.price_list, product, 1500)
        sale = _make_sale(actor=vendor, client=client_obj, product=product)
        client = _login_admin()
        admin = User.objects.get(email=ADMIN_EMAIL)
        cancel_sale(
            sale=sale,
            actor=admin,
            reason=Sale.CancellationReason.VENTA_DUPLICADA,
        )

        body = page_body(
            client.get(
                reverse("sales:admin_sale_detail", args=[sale.pk])
            ).content.decode()
        )

        assert "Imprimir comprobante" in body
        assert 'onclick="window.print()"' in body
        assert reverse("sales:admin_sale_receipt", args=[sale.pk]) not in body
        assert reverse("sales:modify", args=[sale.pk]) not in body
        assert reverse("sales:admin_cancel", args=[sale.pk]) not in body
        assert "Cancelada" in body


@pytest.mark.django_db
class TestAdminSaleReceipt:
    """The receipt view renders a responsive, printable receipt."""

    def test_receipt_shows_number_and_client_info(self) -> None:
        """Receipt displays receipt number, date, client name, vendor name."""
        vendor = VendorFactory()
        client_obj = ClientFactory()
        product = ProductFactory()
        add_pricelist_item(client_obj.price_list, product, 1500)
        sale = _make_sale(actor=vendor, client=client_obj, product=product)

        client = _login_admin()
        response = client.get(
            reverse("sales:admin_sale_receipt", args=[sale.pk]),
        )
        content = response.content.decode()
        assert sale.receipt.number in content
        assert client_obj.business_name in content
        assert client_obj.full_name in content
        assert f"{vendor.first_name} {vendor.last_name}" in content

    def test_receipt_shows_full_client_details(self) -> None:
        """Receipt shows business name, full name, address, municipality, phone."""
        vendor = VendorFactory()
        client_obj = create_client(
            business_name="Tienda Completa",
            first_name="María",
            second_name="Elena",
            first_last_name="García",
            second_last_name="López",
            address="Calle 45 #12-34",
            # Bogotá D.C. is a department that is also its own single
            # municipality; the pair must exist in DIVIPOLA (BR-018), and the
            # service stores the catalog's spelling.
            department="BOGOTÁ, D.C.",
            municipality="BOGOTÁ, D.C.",
            phone="3101234567",
            price_list=_default_pricelist(),
        )
        product = ProductFactory()
        add_pricelist_item(client_obj.price_list, product, 2000)
        sale = _make_sale(actor=vendor, client=client_obj, product=product, quantity=1)

        client = _login_admin()
        response = client.get(
            reverse("sales:admin_sale_receipt", args=[sale.pk]),
        )
        content = response.content.decode()
        assert "Tienda Completa" in content
        assert "María Elena García López" in content
        assert "Calle 45 #12-34" in content
        assert "BOGOTÁ, D.C." in content
        assert "3101234567" in content

    def test_receipt_should_not_show_free_text_contact_info(self) -> None:
        """``contact_info`` is not snapshotted, so it is never printed (ADR 0010).

        The receipt shows the validated ``phone`` instead: free-text contact
        details are user-facing data that can change after the sale, and a
        frozen copy of them would be data the business never asked to keep.
        """
        vendor = VendorFactory()
        client_obj = create_client(
            business_name="Tienda Contacto",
            first_name="Rosa",
            first_last_name="Pineda",
            contact_info="Preguntar por Doña Rosa en la esquina",
            price_list=_default_pricelist(),
        )
        product = ProductFactory()
        add_pricelist_item(client_obj.price_list, product, 2000)
        sale = _make_sale(actor=vendor, client=client_obj, product=product, quantity=1)

        client = _login_admin()
        response = client.get(
            reverse("sales:admin_sale_receipt", args=[sale.pk]),
        )
        content = response.content.decode()
        assert "Preguntar por Doña Rosa" not in content
        assert not hasattr(sale, "client_contact_info")

    def test_receipt_shows_line_items(self) -> None:
        """Receipt displays product name, quantity, unit price, subtotal."""
        vendor = VendorFactory()
        client_obj = ClientFactory()
        product = ProductFactory()
        add_pricelist_item(client_obj.price_list, product, 1500)
        sale = _make_sale(actor=vendor, client=client_obj, product=product, quantity=3)

        client = _login_admin()
        response = client.get(
            reverse("sales:admin_sale_receipt", args=[sale.pk]),
        )
        content = response.content.decode()
        assert product.name in content
        assert "$ 1.500" in content
        assert "$ 4.500" in content

    def test_receipt_has_print_media_style(self) -> None:
        """Receipt template includes @media print styles."""
        vendor = VendorFactory()
        client_obj = ClientFactory()
        product = ProductFactory()
        add_pricelist_item(client_obj.price_list, product, 1500)
        sale = _make_sale(actor=vendor, client=client_obj, product=product)

        client = _login_admin()
        response = client.get(
            reverse("sales:admin_sale_receipt", args=[sale.pk]),
        )
        content = response.content.decode()
        assert "@media print" in content

    def test_receipt_requires_permission(self) -> None:
        """A user without sales.view gets 403."""
        UserFactory(email="noperm@example.com")
        vendor = VendorFactory()
        client_obj = ClientFactory()
        product = ProductFactory()
        add_pricelist_item(client_obj.price_list, product, 1500)
        sale = _make_sale(actor=vendor, client=client_obj, product=product)

        client = Client()
        client.login(email="noperm@example.com", password=ADMIN_PASSWORD)
        response = client.get(
            reverse("sales:admin_sale_receipt", args=[sale.pk]),
        )
        assert response.status_code == 403

    def test_receipt_shows_total(self) -> None:
        """Receipt displays the sale total."""
        vendor = VendorFactory()
        client_obj = ClientFactory()
        product = ProductFactory()
        add_pricelist_item(client_obj.price_list, product, 1500)
        sale = _make_sale(actor=vendor, client=client_obj, product=product, quantity=2)

        client = _login_admin()
        response = client.get(
            reverse("sales:admin_sale_receipt", args=[sale.pk]),
        )
        content = response.content.decode()
        assert "$ 3.000" in content


@pytest.mark.django_db
class TestAdminSalesDateFilterTimezoneAware:
    """Date filters use timezone-aware datetime boundaries.

    With USE_TZ=True and TIME_ZONE='America/Bogota' (UTC-5), sales
    created at different UTC times on the same Bogota calendar day must
    all appear when that date is filtered.
    """

    def test_sale_at_midnight_bogota_appears_in_day_filter(self) -> None:
        """A sale at 05:00 UTC (00:00 Bogota) is included for that date."""
        vendor = VendorFactory()
        client_obj = ClientFactory()
        product = ProductFactory()
        add_pricelist_item(client_obj.price_list, product, 1500)

        sale = _make_sale(actor=vendor, client=client_obj, product=product)
        # Force created_at to midnight Bogota = 05:00 UTC
        bogota_midnight = timezone.make_aware(
            datetime.datetime(2026, 3, 15, 0, 0, 0),
            timezone.get_current_timezone(),
        )
        Sale.objects.filter(pk=sale.pk).update(created_at=bogota_midnight)

        admin = _login_admin()
        response = admin.get(
            reverse("sales:admin_sales_list"),
            {"date_from": "2026-03-15", "date_to": "2026-03-15"},
        )
        content = response.content.decode()
        assert str(sale.pk) in content

    def test_sale_at_end_of_bogota_day_appears_in_day_filter(self) -> None:
        """A sale at 04:59 UTC (23:59 Bogota) is included for that date."""
        vendor = VendorFactory()
        client_obj = ClientFactory()
        product = ProductFactory()
        add_pricelist_item(client_obj.price_list, product, 1500)

        sale = _make_sale(actor=vendor, client=client_obj, product=product)
        # Force created_at to 23:59 Bogota = 04:59 UTC
        bogota_end_of_day = timezone.make_aware(
            datetime.datetime(2026, 3, 15, 23, 59, 0),
            timezone.get_current_timezone(),
        )
        Sale.objects.filter(pk=sale.pk).update(created_at=bogota_end_of_day)

        admin = _login_admin()
        response = admin.get(
            reverse("sales:admin_sales_list"),
            {"date_from": "2026-03-15", "date_to": "2026-03-15"},
        )
        content = response.content.decode()
        assert str(sale.pk) in content

    def test_sale_at_next_day_bogota_excluded_from_day_filter(self) -> None:
        """A sale at 05:00 UTC on Mar 16 (00:00 Bogota) is excluded for Mar 15."""
        vendor = VendorFactory()
        client_obj = ClientFactory()
        product = ProductFactory()
        add_pricelist_item(client_obj.price_list, product, 1500)

        sale = _make_sale(actor=vendor, client=client_obj, product=product)
        # Force created_at to midnight Bogota Mar 16 = 05:00 UTC Mar 16
        bogota_next_day = timezone.make_aware(
            datetime.datetime(2026, 3, 16, 0, 0, 0),
            timezone.get_current_timezone(),
        )
        Sale.objects.filter(pk=sale.pk).update(created_at=bogota_next_day)

        admin = _login_admin()
        response = admin.get(
            reverse("sales:admin_sales_list"),
            {"date_from": "2026-03-15", "date_to": "2026-03-15"},
        )
        content = response.content.decode()
        assert str(sale.pk) not in content

    def test_date_from_includes_start_of_day(self) -> None:
        """date_from is inclusive: a sale on that date is included."""
        vendor = VendorFactory()
        client_obj = ClientFactory()
        product = ProductFactory()
        add_pricelist_item(client_obj.price_list, product, 1500)

        sale = _make_sale(actor=vendor, client=client_obj, product=product)
        bogota_noon = timezone.make_aware(
            datetime.datetime(2026, 6, 1, 12, 0, 0),
            timezone.get_current_timezone(),
        )
        Sale.objects.filter(pk=sale.pk).update(created_at=bogota_noon)

        admin = _login_admin()
        response = admin.get(
            reverse("sales:admin_sales_list"),
            {"date_from": "2026-06-01"},
        )
        content = response.content.decode()
        assert str(sale.pk) in content

    def test_date_to_includes_end_of_day(self) -> None:
        """date_to is inclusive: a sale at 23:59 Bogota on that date is included."""
        vendor = VendorFactory()
        client_obj = ClientFactory()
        product = ProductFactory()
        add_pricelist_item(client_obj.price_list, product, 1500)

        sale = _make_sale(actor=vendor, client=client_obj, product=product)
        bogota_late = timezone.make_aware(
            datetime.datetime(2026, 6, 30, 23, 59, 0),
            timezone.get_current_timezone(),
        )
        Sale.objects.filter(pk=sale.pk).update(created_at=bogota_late)

        admin = _login_admin()
        response = admin.get(
            reverse("sales:admin_sales_list"),
            {"date_to": "2026-06-30"},
        )
        content = response.content.decode()
        assert str(sale.pk) in content


@pytest.mark.django_db
class TestAdminSaleDetailPrefetch:
    """The detail view prefetches items and products to avoid N+1 queries."""

    def test_detail_prefetches_items_and_products(self) -> None:
        """The detail view's query count does not grow with item count."""
        one = _sale_with_items(VendorFactory(), 1)
        many = _sale_with_items(VendorFactory(), 5)
        admin = _login_admin()

        with CaptureQueriesContext(connection) as small:
            assert (
                admin.get(reverse("sales:admin_sale_detail", args=[one.pk])).status_code
                == 200
            )
        with CaptureQueriesContext(connection) as large:
            assert (
                admin.get(
                    reverse("sales:admin_sale_detail", args=[many.pk])
                ).status_code
                == 200
            )

        # Without prefetch_related, each item triggers a separate product
        # query (N+1), so the 5-item render would issue more queries than the
        # 1-item one. Prefetched, both are bounded to the same fixed cost.
        assert len(large) == len(small)

    def test_receipt_prefetches_items_and_products(self) -> None:
        """The receipt view's query count does not grow with item count."""
        one = _sale_with_items(VendorFactory(), 1)
        many = _sale_with_items(VendorFactory(), 5)
        admin = _login_admin()

        with CaptureQueriesContext(connection) as small:
            assert (
                admin.get(
                    reverse("sales:admin_sale_receipt", args=[one.pk])
                ).status_code
                == 200
            )
        with CaptureQueriesContext(connection) as large:
            assert (
                admin.get(
                    reverse("sales:admin_sale_receipt", args=[many.pk])
                ).status_code
                == 200
            )

        assert len(large) == len(small)
