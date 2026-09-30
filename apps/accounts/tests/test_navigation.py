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
    SIDEBAR_ADMIN_NAV,
    SidebarGroup,
    can_access_admin_dashboard,
    nav_items_for,
    sidebar_groups_for,
)
from apps.accounts.permissions import (
    DEFAULT_GROUP_NAME,
    set_user_permission,
)
from apps.accounts.tests.factories import AdminFactory, UserFactory, VendorFactory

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

    def test_user_without_permissions_sees_nothing(self) -> None:
        # A plain UserFactory, not a VendorFactory: the base group grants the
        # operational codenames, so the Vendor factory can no longer express
        # "a user with no catalog permission at all".
        user = UserFactory()

        assert nav_items_for(user, OPERATIONAL_NAV) == []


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
        # A plain UserFactory: the base group grants customers.view,
        # products.view and sales.view, so a real Vendor does see three module
        # items (asserted separately below). This case is "no permission at
        # all", which only a group-less user expresses.
        assert nav_items_for(UserFactory(), ADMIN_MODULE_NAV) == []

    def test_listas_de_precios_module_card_still_points_to_admin(self) -> None:
        """The dashboard grid keeps the Admin changelist; the shell item is the
        primary surface (ADR 0009), so the two are deliberately not the same.
        """
        url_names = {item.label: item.url_name for item in ADMIN_MODULE_NAV}

        assert url_names["Listas de precios"] == ("admin:pricing_pricelist_changelist")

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


class TestNavItemFields:
    def test_nav_item_carries_icon_and_category(self) -> None:
        item = OPERATIONAL_NAV[0]

        assert item.icon == "plus"
        assert item.category is None

    def test_sidebar_admin_items_have_categories(self) -> None:
        labels = {item.label: item.category for item in SIDEBAR_ADMIN_NAV}

        assert labels["Dashboard"] == "GENERAL"
        assert labels["Nueva venta"] == "VENTAS"
        assert labels["Productos"] == "CATÁLOGO"
        assert labels["Clientes"] == "CLIENTES"
        assert labels["Usuarios"] == "ADMINISTRACIÓN"

    def test_sidebar_clientes_points_to_admin_list(self) -> None:
        """Client management stays inside the shell (ADR 0007)."""
        labels = {item.label: item.url_name for item in SIDEBAR_ADMIN_NAV}

        assert labels["Clientes"] == "customers:admin_list"

    def test_sidebar_productos_points_to_admin_list(self) -> None:
        """Product management stays inside the shell (ADR 0008)."""
        labels = {item.label: item.url_name for item in SIDEBAR_ADMIN_NAV}

        assert labels["Productos"] == "products:admin_list"

    def test_sidebar_listas_de_precios_points_to_admin_list(self) -> None:
        """Price-list management moves into the shell (ADR 0009)."""
        labels = {item.label: item.url_name for item in SIDEBAR_ADMIN_NAV}

        assert labels["Listas de precios"] == "pricing:admin_list"


class TestSidebarGroups:
    def _flatten(self, groups: tuple[SidebarGroup, ...]) -> list[str]:
        return [item.label for group in groups for item in group.items]

    def test_administrador_gets_grouped_categories(self, administrador: User) -> None:
        groups = sidebar_groups_for(administrador)

        assert [g.label for g in groups] == [
            "GENERAL",
            "VENTAS",
            "CATÁLOGO",
            "CLIENTES",
            "ADMINISTRACIÓN",
        ]
        assert self._flatten(groups) == [
            "Dashboard",
            "Nueva venta",
            "Ventas",
            "Productos",
            "Listas de precios",
            "Clientes",
            "Usuarios",
            "Auditoría",
        ]

    def test_usuario_general_gets_flat_ungrouped_sidebar(
        self, usuario_general: User
    ) -> None:
        groups = sidebar_groups_for(usuario_general)

        assert [g.label for g in groups] == [None]
        assert self._flatten(groups) == [
            "Nueva venta",
            "Mis ventas",
            "Cartera de clientes",
            "Productos",
        ]

    def test_revoked_permission_removes_item_from_sidebar(
        self, usuario_general: User
    ) -> None:
        set_user_permission(
            usuario_general,
            "sales.create",
            grant=False,
            actor=AdminFactory(),
        )

        labels = self._flatten(sidebar_groups_for(usuario_general))

        assert "Nueva venta" not in labels
        assert labels == ["Mis ventas", "Cartera de clientes", "Productos"]

    def test_vendor_without_products_view_loses_productos(
        self, usuario_general: User
    ) -> None:
        set_user_permission(
            usuario_general,
            "products.view",
            grant=False,
            actor=AdminFactory(),
        )

        labels = self._flatten(sidebar_groups_for(usuario_general))

        assert "Productos" not in labels
        assert labels == ["Nueva venta", "Mis ventas", "Cartera de clientes"]

    def test_empty_category_is_dropped(self, administrador: User) -> None:
        for codename in ("products.view", "price_lists.view"):
            set_user_permission(
                administrador,
                codename,
                grant=False,
                actor=AdminFactory(),
            )

        groups = sidebar_groups_for(administrador)

        labels = [g.label for g in groups]
        assert "CATÁLOGO" not in labels

    def test_superuser_gets_full_sidebar(self) -> None:
        groups = sidebar_groups_for(AdminFactory())

        assert len(groups) == 5
        first_label = next(item.label for group in groups for item in group.items)
        assert first_label == "Dashboard"

    def test_inactive_user_gets_empty_sidebar(self) -> None:
        vendor = VendorFactory()
        vendor.is_active = False
        vendor.save()

        assert sidebar_groups_for(vendor) == ()
