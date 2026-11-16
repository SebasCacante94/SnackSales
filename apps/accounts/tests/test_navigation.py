"""Tests for the role-and-permission-driven navigation hub.

The navigation is the visible expression of the Ticket 12 permission
state: what a User sees depends on which catalog codenames they
effectively hold, not on hardcoded per-user entries. The two catalogs are
the operational Vendor workspace and the Administrator module grid; the
dashboard itself is role-gated (Administrador group or superuser).
"""

from unittest import mock

import pytest
from django.contrib.auth.models import AnonymousUser, Group, Permission

from apps.accounts.models import User, UserPermissionOverride
from apps.accounts.navigation import (
    ADMIN_MODULE_NAV,
    OPERATIONAL_NAV,
    SIDEBAR_ADMIN_NAV,
    SIDEBAR_VENDOR_NAV,
    NavItem,
    SidebarGroup,
    account_role,
    can_access_admin_dashboard,
    nav_items_for,
    sidebar_groups_for,
)
from apps.accounts.permissions import (
    ADMINISTRATOR_GROUP_NAME,
    DEFAULT_GROUP_NAME,
    PERMISSION_CATALOG,
    get_effective_permissions,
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
        ]

    def test_order_matches_catalog_order(self, usuario_general: User) -> None:
        items = nav_items_for(usuario_general, OPERATIONAL_NAV)

        assert [item.codename for item in items] == [
            "sales.create",
            "sales.view_own",
        ]

    def test_home_is_not_an_operational_card(self) -> None:
        """Inicio belongs to the sidebar catalog, not the action-card grid."""
        assert all(item.url_name != "accounts:dashboard" for item in OPERATIONAL_NAV)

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
        # products.view and sales.view_own, so a real Vendor does see three
        # module items (asserted separately below). This case is "no
        # permission at all", which only a group-less user expresses.
        assert nav_items_for(UserFactory(), ADMIN_MODULE_NAV) == []

    def test_clientes_module_card_points_to_admin_list(self) -> None:
        """Client management is a shell module (ADR 0007): the module grid and
        the sidebar converge on the custom list, not the Admin changelist.
        """
        url_names = {item.label: item.url_name for item in ADMIN_MODULE_NAV}

        assert url_names["Clientes"] == "customers:admin_list"

    def test_productos_module_card_points_to_admin_list(self) -> None:
        """Product management is a shell module (ADR 0008): the module grid and
        the sidebar converge on the custom list, not the Admin changelist.
        """
        url_names = {item.label: item.url_name for item in ADMIN_MODULE_NAV}

        assert url_names["Productos"] == "products:admin_list"

    def test_listas_de_precios_module_card_points_to_admin_list(self) -> None:
        """The card follows the module's real surface into the shell.

        This inverts the test that used to pin the deliberate divergence
        (ADR 0009 kept the grid on the Admin changelist). ADR 0014 then made
        Django Admin superuser-only, so that changelist answers the business
        Administrator - the dashboard's only audience - with a 403. The grid
        now converges with the sidebar on ``pricing:admin_list``.
        """
        url_names = {item.label: item.url_name for item in ADMIN_MODULE_NAV}

        assert url_names["Listas de precios"] == "pricing:admin_list"

    def test_usuarios_module_card_points_to_users_list(self) -> None:
        """User management moves into the shell (ticket 03): the module grid
        and the sidebar converge on the custom list, not the Admin changelist.
        """
        url_names = {item.label: item.url_name for item in ADMIN_MODULE_NAV}

        assert url_names["Usuarios"] == "accounts:users_list"

    def test_auditoria_module_card_points_to_audit_list(self) -> None:
        """Audit query moves into the shell (ADR 0012): the module grid and the
        sidebar converge on the custom list, not the Admin changelist.
        """
        url_names = {item.label: item.url_name for item in ADMIN_MODULE_NAV}

        assert url_names["Auditoría"] == "audit:list"

    def test_module_cards_never_point_to_django_admin(self) -> None:
        """No card may announce a destination the Administrator cannot use.

        Since ADR 0014 Django Admin is superuser-only, so an ``admin:*``
        changelist in the grid would send this screen's audience to a 403.
        """
        assert all(not item.url_name.startswith("admin:") for item in ADMIN_MODULE_NAV)

    def test_usuario_general_holds_only_permitted_module_items(
        self, usuario_general: User
    ) -> None:
        """The module grid is permission-driven: a base vendor matches only
        the customer/product views they inherit. The ``Ventas`` card is gated
        on ``sales.view_all``, which a Vendor never holds (they see only their
        own Sales). They never reach this grid anyway.
        """
        labels = [
            item.label for item in nav_items_for(usuario_general, ADMIN_MODULE_NAV)
        ]

        assert labels == ["Clientes", "Productos"]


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

    def test_operational_cards_carry_their_description(self) -> None:
        descriptions = {item.url_name: item.description for item in OPERATIONAL_NAV}

        assert descriptions["sales:create"] == "Registrar una venta"
        assert descriptions["sales:my_sales"] == "Historial y correcciones"

    def test_sidebar_admin_items_have_categories(self) -> None:
        labels = {item.label: item.category for item in SIDEBAR_ADMIN_NAV}

        assert labels["Dashboard"] == "GENERAL"
        assert labels["Ventas"] == "VENTAS"
        assert labels["Productos"] == "CATÁLOGO"
        assert labels["Clientes"] == "CLIENTES"
        assert labels["Usuarios"] == "ADMINISTRACIÓN"
        assert labels["Empresa"] == "ADMINISTRACIÓN"

    def test_sidebar_clientes_points_to_admin_list(self) -> None:
        """Client management stays inside the shell (ADR 0007)."""
        labels = {item.label: item.url_name for item in SIDEBAR_ADMIN_NAV}

        assert labels["Clientes"] == "customers:admin_list"

    def test_sidebar_productos_points_to_admin_list(self) -> None:
        """Product management stays inside the shell (ADR 0008)."""
        labels = {item.label: item.url_name for item in SIDEBAR_ADMIN_NAV}

        assert labels["Productos"] == "products:admin_list"

    def test_sidebar_inventario_points_to_stock_list(self) -> None:
        """The Existencias list is a shell screen (inventory-admin ticket 01)."""
        labels = {item.label: item.url_name for item in SIDEBAR_ADMIN_NAV}

        assert labels["Inventario"] == "inventory:stocks"

    def test_sidebar_inventario_sits_right_after_productos(self) -> None:
        """Inventario joins CATÁLOGO where the spec places it (ticket 01)."""
        items = list(SIDEBAR_ADMIN_NAV)
        inventario = next(item for item in items if item.label == "Inventario")

        assert inventario.category == "CATÁLOGO"
        assert (
            items.index(inventario)
            == items.index(next(item for item in items if item.label == "Productos"))
            + 1
        )

    def test_sidebar_listas_de_precios_points_to_admin_list(self) -> None:
        """Price-list management moves into the shell (ADR 0009)."""
        labels = {item.label: item.url_name for item in SIDEBAR_ADMIN_NAV}

        assert labels["Listas de precios"] == "pricing:admin_list"

    def test_sidebar_usuarios_points_to_users_list(self) -> None:
        """User management stays inside the shell (ticket 03)."""
        labels = {item.label: item.url_name for item in SIDEBAR_ADMIN_NAV}

        assert labels["Usuarios"] == "accounts:users_list"

    def test_sidebar_empresa_points_to_the_identity_page(self) -> None:
        """Company identity is a shell page, not a Django Admin module (ADR 0019)."""
        labels = {item.label: item.url_name for item in SIDEBAR_ADMIN_NAV}

        assert labels["Empresa"] == "company:identity"

    def test_sidebar_empresa_is_gated_by_the_logo_codename(self) -> None:
        empresa = next(item for item in SIDEBAR_ADMIN_NAV if item.label == "Empresa")

        assert empresa.codename == "company.manage_logo"

    def test_sidebar_auditoria_points_to_audit_list(self) -> None:
        """Audit query stays inside the shell (ADR 0012)."""
        labels = {item.label: item.url_name for item in SIDEBAR_ADMIN_NAV}

        assert labels["Auditoría"] == "audit:list"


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
            "Ventas",
            "Productos",
            "Inventario",
            "Listas de precios",
            "Clientes",
            "Usuarios",
            "Empresa",
            "Auditoría",
        ]

    def test_administrator_sidebar_does_not_link_the_vendor_view(
        self, administrador: User
    ) -> None:
        """The Administrator sidebar carries no Vendor-only entries.

        An Administrator holds neither ``sales.create`` nor the
        ``sales.*_own`` codenames, so "Nueva venta" and "Mis ventas" cannot
        render here; the "Ventas" item (``sales.view_all``) is how the
        Administrator reaches the sale list.
        """
        labels = self._flatten(sidebar_groups_for(administrador))

        assert "Nueva venta" not in labels
        assert "Mis ventas" not in labels
        assert "Ventas" in labels

    def test_administrator_and_vendor_sales_entries_point_at_their_own_views(
        self, administrador: User, usuario_general: User
    ) -> None:
        """Each role reaches the sale list through its own scoped entry.

        The Administrator uses "Ventas" (``sales:admin_sales_list``, gated on
        ``sales.view_all``); the Vendor uses "Mis ventas" (``sales:my_sales``,
        gated on ``sales.view_own``). They are deliberately different views
        because the scopes differ.
        """
        admin_items = {
            item.label: item.url_name
            for group in sidebar_groups_for(administrador)
            for item in group.items
        }
        vendor_items = {
            item.label: item.url_name
            for group in sidebar_groups_for(usuario_general)
            for item in group.items
        }

        assert admin_items["Ventas"] == "sales:admin_sales_list"
        assert vendor_items["Mis ventas"] == "sales:my_sales"

    def test_ventas_hides_when_sales_view_all_is_revoked(
        self, administrador: User
    ) -> None:
        """The item follows the effective permission, not the role.

        Navigation is not a security boundary, but an item that stays visible
        after its permission was revoked sends the Administrator to a 403.
        The permission services only manage General Users, so the revoke is
        recorded directly as a ``UserPermissionOverride``.
        """
        UserPermissionOverride.objects.create(
            user=administrador,
            permission=Permission.objects.get(codename="sales.view_all"),
        )

        labels = self._flatten(sidebar_groups_for(administrador))

        assert "Ventas" not in labels

    def test_dashboard_entry_survives_a_sales_view_all_revoke(
        self, administrador: User
    ) -> None:
        """The hub link belongs to the role, so no revoke can remove it (US 13).

        The rest of the sidebar keeps answering to effective permissions: with
        the very same revoke, "Ventas" disappears while "Dashboard" stays -
        one catalog, two gates.
        """
        UserPermissionOverride.objects.create(
            user=administrador,
            permission=Permission.objects.get(codename="sales.view_all"),
        )

        labels = self._flatten(sidebar_groups_for(administrador))

        assert "Dashboard" in labels
        assert "Ventas" not in labels
        assert "Clientes" in labels

    def test_dashboard_entry_should_carry_no_permission_codename(self) -> None:
        """Role gating must be visible in the catalog, not implied by a codename.

        Every other entry names the catalog permission it waits for; the
        Dashboard entry names none, which is why ``sidebar_groups_for`` cannot
        filter it out and no new codename exists to stand in for the role.
        """
        dashboard = next(
            item for item in SIDEBAR_ADMIN_NAV if item.label == "Dashboard"
        )

        assert dashboard.codename is None

    def test_usuario_general_gets_flat_ungrouped_sidebar(
        self, usuario_general: User
    ) -> None:
        groups = sidebar_groups_for(usuario_general)

        assert [g.label for g in groups] == [None]
        assert self._flatten(groups) == [
            "Inicio",
            "Nueva venta",
            "Mis ventas",
            "Cartera de clientes",
            "Productos",
        ]

    def test_vendor_sidebar_starts_with_the_role_gated_home(
        self, usuario_general: User
    ) -> None:
        """Inicio carries no codename: the hub belongs to the role, not a grant."""
        first = sidebar_groups_for(usuario_general)[0].items[0]

        assert first.label == "Inicio"
        assert first.url_name == "accounts:dashboard"
        assert first.codename is None

    def test_administrator_sidebar_has_no_inicio_item(
        self, administrador: User
    ) -> None:
        labels = self._flatten(sidebar_groups_for(administrador))

        assert "Inicio" not in labels
        assert "Dashboard" in labels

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
        assert labels == ["Inicio", "Mis ventas", "Cartera de clientes", "Productos"]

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
        assert labels == ["Inicio", "Nueva venta", "Mis ventas", "Cartera de clientes"]

    def test_inicio_survives_every_vendor_permission_revoke(
        self, usuario_general: User
    ) -> None:
        for codename in (
            "sales.create",
            "sales.view_own",
            "customers.view",
            "products.view",
        ):
            set_user_permission(
                usuario_general,
                codename,
                grant=False,
                actor=AdminFactory(),
            )

        labels = self._flatten(sidebar_groups_for(usuario_general))

        assert labels == ["Inicio"]

    def test_empty_category_is_dropped(self, administrador: User) -> None:
        # Every CATÁLOGO item must go, not just two of them: the category
        # survives the inventory entry until that one is revoked too.
        for codename in ("products.view", "price_lists.view", "inventory.view"):
            UserPermissionOverride.objects.create(
                user=administrador,
                permission=Permission.objects.get(codename=codename),
            )

        groups = sidebar_groups_for(administrador)

        labels = [g.label for g in groups]
        assert "CATÁLOGO" not in labels

    def test_inventario_hides_when_inventory_view_is_revoked(
        self, administrador: User
    ) -> None:
        """The item follows the effective permission, like every other one.

        Navigation is not a security boundary, but an item that stays visible
        after its permission was revoked would send the Administrator to a
        403. ``inventory.view`` is revoked the same way as the others: a
        standing override, which beats the group grant (BR-010).
        """
        UserPermissionOverride.objects.create(
            user=administrador,
            permission=Permission.objects.get(codename="inventory.view"),
        )

        labels = self._flatten(sidebar_groups_for(administrador))

        assert "Inventario" not in labels
        assert "Productos" in labels

    def test_empresa_hides_when_company_manage_logo_is_revoked(
        self, administrador: User
    ) -> None:
        """The identity entry follows its one catalog codename (ADR 0019)."""
        UserPermissionOverride.objects.create(
            user=administrador,
            permission=Permission.objects.get(codename="company.manage_logo"),
        )

        labels = self._flatten(sidebar_groups_for(administrador))

        assert "Empresa" not in labels
        assert "Usuarios" in labels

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


class TestHandedOverAuthorizationState:
    """The Dashboard hands the authorization state over instead of re-reading it.

    ``nav_items_for`` and ``sidebar_groups_for`` accept an already-read
    effective permission set and an already-made role decision, so one page
    load reads each of them once instead of once per consumer (dashboard
    query budget). The hand-over may change the *cost* of resolving the
    navigation, never its answer - which is what every test here pins. The
    groups are compared as tuples: both structures are frozen dataclasses of
    catalog entries, so equality is the whole rendered navigation, label and
    destination included.
    """

    def test_nav_items_when_permissions_are_handed_over_should_not_read_them(
        self, administrador: User
    ) -> None:
        effective = get_effective_permissions(administrador)

        with mock.patch(
            "apps.accounts.navigation.get_effective_permissions"
        ) as evaluate:
            handed_over = nav_items_for(
                administrador, ADMIN_MODULE_NAV, effective=effective
            )

        evaluate.assert_not_called()
        assert handed_over == nav_items_for(administrador, ADMIN_MODULE_NAV)

    def test_sidebar_when_decisions_are_handed_over_should_not_ask_again(
        self, administrador: User
    ) -> None:
        effective = get_effective_permissions(administrador)
        permissions = "apps.accounts.navigation.get_effective_permissions"
        role_gate = "apps.accounts.navigation.can_access_admin_dashboard"

        with mock.patch(permissions) as evaluate, mock.patch(role_gate) as role:
            handed_over = sidebar_groups_for(
                administrador, effective=effective, administrator=True
            )

        evaluate.assert_not_called()
        role.assert_not_called()
        assert handed_over == sidebar_groups_for(administrador)

    def test_sidebar_when_the_role_decision_is_a_vendor_should_keep_the_vendor_catalog(
        self, usuario_general: User
    ) -> None:
        """The handed-over role picks the catalog exactly as deciding it would."""
        effective = get_effective_permissions(usuario_general)

        groups = sidebar_groups_for(
            usuario_general, effective=effective, administrator=False
        )

        assert groups == sidebar_groups_for(usuario_general)

    def test_sidebar_when_handed_over_an_inactive_user_should_stay_empty(
        self, usuario_general: User
    ) -> None:
        """No handed-over value is a way around the inactive-account gate."""
        effective = get_effective_permissions(usuario_general)
        usuario_general.is_active = False

        assert (
            sidebar_groups_for(usuario_general, effective=effective, administrator=True)
            == ()
        )
        assert (
            nav_items_for(usuario_general, ADMIN_MODULE_NAV, effective=effective) == []
        )


class TestMyProfileNotPermissionFiltered:
    """The self-service "Mi perfil" entry is not a permission-filtered item.

    It is a capacity of every active account, not a catalogued permission, so
    it never appears in the permission-driven navigation - neither in
    ``sidebar_groups_for`` (the shell sidebar) nor in the flat catalogs that
    feed the workspace and module grids. The sidebar template renders it
    statically instead (My Profile ticket 07).
    """

    def _labels(self, groups: tuple[SidebarGroup, ...]) -> list[str]:
        return [item.label for group in groups for item in group.items]

    def test_absent_from_administrador_sidebar(self, administrador: User) -> None:
        assert "Mi perfil" not in self._labels(sidebar_groups_for(administrador))

    def test_absent_from_usuario_general_sidebar(self, usuario_general: User) -> None:
        assert "Mi perfil" not in self._labels(sidebar_groups_for(usuario_general))

    @pytest.mark.parametrize(
        "catalog",
        [OPERATIONAL_NAV, ADMIN_MODULE_NAV, SIDEBAR_ADMIN_NAV, SIDEBAR_VENDOR_NAV],
    )
    def test_absent_from_every_nav_catalog(self, catalog: tuple[NavItem, ...]) -> None:
        assert all(item.url_name != "accounts:my_profile" for item in catalog)

    def test_adds_no_codename_to_the_permission_catalog(self) -> None:
        codenames = [codename for codename, _name in PERMISSION_CATALOG]
        assert not any("profile" in codename for codename in codenames)


class TestAccountRole:
    """The visible role label is derived from real account state only.

    It is precedence-ordered (superuser, then Administrador, then Usuario
    general) so a User belonging to more than one group, or a superuser who
    also sits in the Administrador group, never shows an invented or
    ambiguous role.
    """

    def test_superuser_should_be_superusuario(self) -> None:
        assert account_role(AdminFactory()) == "Superusuario"

    def test_administrador_group_member_should_be_administrador(
        self, administrador: User
    ) -> None:
        assert account_role(administrador) == "Administrador"

    def test_usuario_general_group_member_should_be_usuario_general(
        self, usuario_general: User
    ) -> None:
        assert account_role(usuario_general) == "Usuario general"

    def test_user_in_no_group_should_have_no_role(self) -> None:
        assert account_role(UserFactory()) == "Sin rol asignado"

    def test_superuser_also_in_administrador_group_should_be_superusuario(
        self,
    ) -> None:
        superuser = AdminFactory()
        superuser.groups.add(Group.objects.get(name=ADMINISTRATOR_GROUP_NAME))

        assert account_role(superuser) == "Superusuario"

    def test_user_in_both_groups_should_be_administrador(self) -> None:
        user = UserFactory()
        user.groups.add(
            Group.objects.get(name=DEFAULT_GROUP_NAME),
            Group.objects.get(name=ADMINISTRATOR_GROUP_NAME),
        )

        assert account_role(user) == "Administrador"
