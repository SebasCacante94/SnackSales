"""Integration tests for Application Shell context passed by authenticated views.

Verifies that every full-page authenticated view passes the correct shell
context variables to templates: non-empty ``sidebar_nav`` (a tuple of
``SidebarGroup``), ``active_nav`` (a string matching a valid ``NavItem``
codename), and contextual ``page_title`` / ``data-page-title``. Also
verifies that the dashboard still passes ``admin_nav`` for administrators
and ``operational_nav`` for vendors, and that ``AdminSaleReceiptView``
does NOT pass shell context (standalone receipt, per Ticket 03 deviation).
"""

import pytest
from django.contrib.auth.models import Group, Permission
from django.test import Client
from django.urls import reverse

from apps.accounts.models import User, UserPermissionOverride
from apps.accounts.navigation import ADMIN_MODULE_NAV, OPERATIONAL_NAV, SidebarGroup
from apps.accounts.permissions import ADMINISTRATOR_GROUP_NAME, DEFAULT_GROUP_NAME
from apps.accounts.tests.factories import AdminFactory, VendorFactory
from apps.customers.tests.factories import ClientFactory
from apps.pricing.services import add_pricelist_item
from apps.products.tests.factories import ProductFactory
from apps.sales.models import Sale
from apps.sales.services import register_sale

PASSWORD = "password123"

pytestmark = pytest.mark.django_db


def _login(django_client: Client, email: str) -> None:
    assert django_client.login(email=email, password=PASSWORD)


# ---------------------------------------------------------------------------
# Helper: build a sale owned by a vendor via the service layer
# ---------------------------------------------------------------------------


def _register_sale(vendor: User) -> Sale:
    """Register a sale with the default pricelist and a product.

    Returns the created ``Sale`` so callers can reference its ``pk`` in URL
    resolution.
    """
    client_obj = ClientFactory()
    product = ProductFactory()
    add_pricelist_item(client_obj.price_list, product, 1500)
    return register_sale(
        actor=vendor,
        client=client_obj,
        items=[{"product": product, "quantity": 2}],
    )


# ===========================================================================
# DashboardView
# ===========================================================================


class TestDashboardViewShellContext:
    """DashboardView passes the full Application Shell context."""

    def test_admin_dashboard_passes_sidebar_nav(self) -> None:
        admin = AdminFactory()
        client = Client()
        _login(client, admin.email)

        response = client.get(reverse("accounts:dashboard"))

        sidebar_nav = response.context["sidebar_nav"]
        assert isinstance(sidebar_nav, tuple)
        assert len(sidebar_nav) > 0
        assert all(isinstance(g, SidebarGroup) for g in sidebar_nav)

    def test_admin_dashboard_passes_active_nav(self) -> None:
        admin = AdminFactory()
        client = Client()
        _login(client, admin.email)

        response = client.get(reverse("accounts:dashboard"))

        assert response.context["active_nav"] == "accounts:dashboard"

    def test_vendor_dashboard_passes_sidebar_nav(self, usuario_general: User) -> None:
        client = Client()
        _login(client, usuario_general.email)

        response = client.get(reverse("accounts:dashboard"))

        sidebar_nav = response.context["sidebar_nav"]
        assert isinstance(sidebar_nav, tuple)
        assert len(sidebar_nav) > 0

    def test_vendor_dashboard_passes_active_nav(self, usuario_general: User) -> None:
        client = Client()
        _login(client, usuario_general.email)

        response = client.get(reverse("accounts:dashboard"))

        assert response.context["active_nav"] == ""

    def test_admin_dashboard_passes_admin_nav(self) -> None:
        admin = AdminFactory()
        client = Client()
        _login(client, admin.email)

        response = client.get(reverse("accounts:dashboard"))

        admin_nav = response.context["admin_nav"]
        assert len(admin_nav) > 0
        codenames = {item.codename for item in admin_nav}
        assert codenames == {item.codename for item in ADMIN_MODULE_NAV}

    def test_vendor_dashboard_passes_operational_nav(
        self, usuario_general: User
    ) -> None:
        client = Client()
        _login(client, usuario_general.email)

        response = client.get(reverse("accounts:dashboard"))

        operational_nav = response.context["operational_nav"]
        assert len(operational_nav) > 0
        codenames = {item.codename for item in operational_nav}
        expected = {item.codename for item in OPERATIONAL_NAV}
        assert codenames == expected


# ===========================================================================
# UserPermissionsView
# ===========================================================================


class TestUserPermissionsViewShellContext:
    """UserPermissionsView passes sidebar, active_nav, and contextual page_title."""

    def test_passes_sidebar_nav_active_nav_and_page_title(self) -> None:
        admin = AdminFactory()
        admin.groups.add(Group.objects.get(name=ADMINISTRATOR_GROUP_NAME))
        target = VendorFactory(first_name="Juan", last_name="Pérez")
        target.groups.add(Group.objects.get(name=DEFAULT_GROUP_NAME))

        client = Client()
        _login(client, admin.email)

        response = client.get(reverse("accounts:user_permissions", args=[target.pk]))

        assert response.status_code == 200
        sidebar_nav = response.context["sidebar_nav"]
        assert isinstance(sidebar_nav, tuple)
        assert len(sidebar_nav) > 0
        assert response.context["active_nav"] == "accounts:users_list"
        assert "Juan" in response.context["page_title"]
        assert "Pérez" in response.context["page_title"]


# ===========================================================================
# MyProfileView
# ===========================================================================


class TestMyProfileViewShellContext:
    """MyProfileView passes sidebar, active_nav, and page_title.

    The screen is not permission-gated, so a base Vendor sees it with the
    shell context like any other authenticated page.
    """

    def test_passes_sidebar_nav_active_nav_and_page_title(
        self, usuario_general: User
    ) -> None:
        client = Client()
        _login(client, usuario_general.email)

        response = client.get(reverse("accounts:my_profile"))

        assert response.status_code == 200
        sidebar_nav = response.context["sidebar_nav"]
        assert isinstance(sidebar_nav, tuple)
        assert response.context["active_nav"] == "accounts:my_profile"
        assert response.context["page_title"] == "Mi perfil"


# ===========================================================================
# ClientListView
# ===========================================================================


class TestClientListViewShellContext:
    """ClientListView passes sidebar, active_nav, and page_title."""

    def test_passes_sidebar_nav_active_nav_and_page_title(
        self, usuario_general: User
    ) -> None:
        client = Client()
        _login(client, usuario_general.email)

        response = client.get(reverse("customers:list"))

        assert response.status_code == 200
        sidebar_nav = response.context["sidebar_nav"]
        assert isinstance(sidebar_nav, tuple)
        assert len(sidebar_nav) > 0
        assert response.context["active_nav"] == "customers:list"
        assert response.context["page_title"] == "Cartera de clientes"


# ===========================================================================
# ProductCatalogView
# ===========================================================================


class TestProductCatalogViewShellContext:
    """ProductCatalogView passes sidebar and active_nav."""

    def test_passes_sidebar_nav_and_active_nav(self, usuario_general: User) -> None:
        client = Client()
        _login(client, usuario_general.email)

        response = client.get(reverse("products:list"))

        assert response.status_code == 200
        sidebar_nav = response.context["sidebar_nav"]
        assert isinstance(sidebar_nav, tuple)
        assert len(sidebar_nav) > 0
        assert response.context["active_nav"] == "products:list"


# ===========================================================================
# Sales flow views
# ===========================================================================


class TestSalesFlowViewShellContext:
    """Sales flow views pass sidebar_nav + active_nav consistently."""

    def test_sale_create_passes_sidebar_nav_and_active_nav(
        self, usuario_general: User
    ) -> None:
        client = Client()
        _login(client, usuario_general.email)

        response = client.get(reverse("sales:create"))

        assert response.status_code == 200
        sidebar_nav = response.context["sidebar_nav"]
        assert isinstance(sidebar_nav, tuple)
        assert len(sidebar_nav) > 0
        assert response.context["active_nav"] == "sales:create"

    def test_sale_created_passes_sidebar_nav_and_active_nav(
        self, usuario_general: User
    ) -> None:
        sale = _register_sale(usuario_general)

        client = Client()
        _login(client, usuario_general.email)

        response = client.get(reverse("sales:created", args=[sale.pk]))

        assert response.status_code == 200
        sidebar_nav = response.context["sidebar_nav"]
        assert isinstance(sidebar_nav, tuple)
        assert len(sidebar_nav) > 0
        assert response.context["active_nav"] == "sales:my_sales"

    def test_my_sales_passes_sidebar_nav_and_active_nav(
        self, usuario_general: User
    ) -> None:
        client = Client()
        _login(client, usuario_general.email)

        response = client.get(reverse("sales:my_sales"))

        assert response.status_code == 200
        sidebar_nav = response.context["sidebar_nav"]
        assert isinstance(sidebar_nav, tuple)
        assert len(sidebar_nav) > 0
        assert response.context["active_nav"] == "sales:my_sales"

    def test_sale_detail_passes_sidebar_nav_and_active_nav(
        self, usuario_general: User
    ) -> None:
        sale = _register_sale(usuario_general)

        client = Client()
        _login(client, usuario_general.email)

        response = client.get(reverse("sales:detail", args=[sale.pk]))

        assert response.status_code == 200
        sidebar_nav = response.context["sidebar_nav"]
        assert isinstance(sidebar_nav, tuple)
        assert len(sidebar_nav) > 0
        assert response.context["active_nav"] == "sales:my_sales"

    def test_modify_sale_passes_sidebar_nav_and_active_nav(
        self, usuario_general: User
    ) -> None:
        sale = _register_sale(usuario_general)

        client = Client()
        _login(client, usuario_general.email)

        response = client.get(reverse("sales:modify", args=[sale.pk]))

        assert response.status_code == 200
        sidebar_nav = response.context["sidebar_nav"]
        assert isinstance(sidebar_nav, tuple)
        assert len(sidebar_nav) > 0
        assert response.context["active_nav"] == "sales:my_sales"

    def test_admin_sales_list_passes_sidebar_nav_and_active_nav(self) -> None:
        admin = AdminFactory()
        admin.user_permissions.add(
            *Permission.objects.filter(codename="sales.view_all")
        )

        client = Client()
        _login(client, admin.email)

        response = client.get(reverse("sales:admin_sales_list"))

        assert response.status_code == 200
        sidebar_nav = response.context["sidebar_nav"]
        assert isinstance(sidebar_nav, tuple)
        assert len(sidebar_nav) > 0
        assert response.context["active_nav"] == "sales:admin_sales_list"

    def test_admin_sale_detail_passes_sidebar_nav_and_active_nav(self) -> None:
        admin = AdminFactory()
        admin.user_permissions.add(
            *Permission.objects.filter(codename="sales.view_all")
        )
        vendor = VendorFactory()
        sale = _register_sale(vendor)

        client = Client()
        _login(client, admin.email)

        response = client.get(reverse("sales:admin_sale_detail", args=[sale.pk]))

        assert response.status_code == 200
        sidebar_nav = response.context["sidebar_nav"]
        assert isinstance(sidebar_nav, tuple)
        assert len(sidebar_nav) > 0
        assert response.context["active_nav"] == "sales:admin_sales_list"


# ===========================================================================
# AdminSaleReceiptView - intentionally standalone
# ===========================================================================


class TestAdminReceiptViewNoShellContext:
    """AdminSaleReceiptView does NOT pass shell context (standalone receipt)."""

    def test_receipt_does_not_pass_sidebar_nav(self) -> None:
        admin = AdminFactory()
        admin.user_permissions.add(
            *Permission.objects.filter(codename="sales.view_all")
        )
        vendor = VendorFactory()
        sale = _register_sale(vendor)

        client = Client()
        _login(client, admin.email)

        response = client.get(reverse("sales:admin_sale_receipt", args=[sale.pk]))

        assert response.status_code == 200
        assert "sidebar_nav" not in response.context
        assert "active_nav" not in response.context
        assert "page_title" not in response.context


# ===========================================================================
# Sidebar nav reflects effective catalog permissions
# ===========================================================================


class TestSidebarReflectsPermissions:
    """Revoked permissions remove the corresponding sidebar item."""

    def test_revoked_permission_removes_sidebar_item(
        self, usuario_general: User
    ) -> None:
        """Revoking products.view drops the Productos item from the sidebar."""
        perm = Permission.objects.get(codename="products.view")
        UserPermissionOverride.objects.create(
            user=usuario_general,
            permission=perm,
        )

        client = Client()
        _login(client, usuario_general.email)

        response = client.get(reverse("accounts:dashboard"))

        sidebar_nav = response.context["sidebar_nav"]
        all_codenames: set[str] = set()
        for group in sidebar_nav:
            for item in group.items:
                all_codenames.add(item.codename)

        assert "products.view" not in all_codenames
        # The other Vendor items should still be present
        assert "sales.create" in all_codenames
        assert "sales.view_own" in all_codenames
        assert "customers.view" in all_codenames
