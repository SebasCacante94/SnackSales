"""Tests for the role-and-permission-driven navigation hub.

The navigation is the visible expression of the Ticket 12 permission
state: what a User sees depends on which catalog codenames they
effectively hold, not on hardcoded per-user entries. The two catalogs are
the operational Vendor workspace and the Administrator module grid; the
dashboard itself is role-gated (Administrador group or superuser).
"""

import pytest
from django.contrib.auth.models import AnonymousUser, Group

from apps.accounts.models import User
from apps.accounts.navigation import (
    ADMIN_MODULE_NAV,
    OPERATIONAL_NAV,
    can_access_admin_dashboard,
    nav_items_for,
)
from apps.accounts.permissions import DEFAULT_GROUP_NAME
from apps.accounts.tests.factories import AdminFactory, VendorFactory

pytestmark = pytest.mark.django_db


class TestOperationalNav:
    def test_usuario_general_sees_base_operational_items(
        self, usuario_general: User
    ) -> None:
        labels = [
            item.label for item in nav_items_for(usuario_general, OPERATIONAL_NAV)
        ]

        assert labels == [
            "Nueva venta",
            "Mis ventas",
            "Cartera de clientes",
            "Productos",
        ]

    def test_order_matches_catalog_order(self, usuario_general: User) -> None:
        items = nav_items_for(usuario_general, OPERATIONAL_NAV)

        assert [item.codename for item in items] == [
            "sales.create",
            "sales.view",
            "customers.view",
            "products.view",
        ]

    def test_vendor_without_permissions_sees_nothing(self) -> None:
        vendor = VendorFactory()

        assert nav_items_for(vendor, OPERATIONAL_NAV) == []


class TestAdminModuleNav:
    def test_administrador_sees_all_admin_modules(self, administrador: User) -> None:
        labels = [item.label for item in nav_items_for(administrador, ADMIN_MODULE_NAV)]

        assert labels == [
            "Usuarios",
            "Clientes",
            "Productos",
            "Listas de precios",
            "Ventas",
            "Auditoría",
        ]

    def test_vendor_without_permissions_sees_no_admin_modules(self) -> None:
        assert nav_items_for(VendorFactory(), ADMIN_MODULE_NAV) == []

    def test_usuario_general_holds_only_permitted_module_items(
        self, usuario_general: User
    ) -> None:
        """The module grid is permission-driven: a base vendor would match
        only the customer/product/sales views they inherit (they never reach
        the grid, which is why these are fewer than the full six).
        """
        labels = [
            item.label for item in nav_items_for(usuario_general, ADMIN_MODULE_NAV)
        ]

        assert labels == ["Clientes", "Productos", "Ventas"]


class TestDashboardAccess:
    def test_superuser_can_access(self) -> None:
        assert can_access_admin_dashboard(AdminFactory()) is True

    def test_administrador_group_can_access(self, administrador: User) -> None:
        assert can_access_admin_dashboard(administrador) is True

    def test_usuario_general_cannot_access(self, usuario_general: User) -> None:
        assert can_access_admin_dashboard(usuario_general) is False

    def test_administrator_group_inactive_cannot_access(
        self, administrador: User
    ) -> None:
        administrador.is_active = False
        administrador.save()

        assert can_access_admin_dashboard(administrador) is False

    def test_anonymous_user_cannot_access(self) -> None:
        assert can_access_admin_dashboard(AnonymousUser()) is False

    def test_user_with_all_permissions_but_no_admin_role_cannot_access(
        self, administrador: User
    ) -> None:
        """Catalog permissions alone never grant the dashboard (see issue 13)."""
        administrador.groups.clear()

        assert can_access_admin_dashboard(administrador) is False


@pytest.mark.parametrize("catalog", [OPERATIONAL_NAV, ADMIN_MODULE_NAV])
def test_nav_items_for_inactive_user_should_be_empty(catalog: object) -> None:
    vendor = VendorFactory()
    vendor.groups.add(Group.objects.get(name=DEFAULT_GROUP_NAME))
    vendor.is_active = False
    vendor.save()

    assert nav_items_for(vendor, catalog) == []
