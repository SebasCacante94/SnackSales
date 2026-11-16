"""Role- and permission-driven navigation hub for SnackSales.

Post-login every User lands on ``accounts:dashboard``; that single hub
decides what each User sees. Items are resolved against the effective
Ticket 12 catalog permissions - never against Django model auto-permissions
or hardcoded username lists - so the exact same engine drives the Vendor
operational workspace, the Administrator module grid, and the persistent
Application Shell sidebar (ADR 0006).

Two consumption surfaces exist:
- **Flat cards** (Vendor workspace actions, Administrator dashboard module
  grid): ``nav_items_for`` returns a flat, permission-filtered list.
- **Sidebar** (Application Shell): ``sidebar_groups_for`` returns grouped
  ``SidebarGroup`` structures, filtered by effective permissions and
  grouped by category, ready for the sidebar template to render.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from apps.accounts.middleware import is_technical_superuser
from apps.accounts.models import User
from apps.accounts.permissions import (
    ADMINISTRATOR_GROUP_NAME,
    DEFAULT_GROUP_NAME,
    get_effective_permissions,
)


@dataclass(frozen=True, slots=True)
class NavItem:
    """One navigation entry gated by a catalog permission.

    Attributes:
        codename: The catalog permission the user must effectively hold, or
            ``None`` for a role-gated entry: that item renders whenever its
            catalog was chosen for the user (and the catalog is chosen by
            role), so no revoke can ever remove it. "Dashboard" in
            ``SIDEBAR_ADMIN_NAV`` and "Inicio" in ``SIDEBAR_VENDOR_NAV`` are
            the two - each hub link belongs to its role, not to a permission
            (dashboard extension US 13; vendor-home ticket 02).
        label: The Spanish label shown to the user.
        url_name: Django URL name resolved with ``{% url %}`` in templates.
        icon: Heroicon name rendered as an inline SVG (static metadata, not
            a user preference).
        category: Sidebar group label, or ``None`` for ungrouped (Vendor)
            items.
        description: The supporting sentence an action card renders under its
            label. Empty for entries consumed only by the sidebar, which has
            no room for it.
    """

    codename: str | None
    label: str
    url_name: str
    icon: str = "dot"
    category: str | None = None
    description: str = ""


@dataclass(frozen=True, slots=True)
class SidebarGroup:
    """A category of navigation items rendered in the Application Shell.

    Attributes:
        label: The uppercase static category label, or ``None`` for a flat
            (ungrouped) sidebar where no category header is shown.
        items: The permission-filtered items belonging to this group.
    """

    label: str | None
    items: tuple[NavItem, ...]


# The Vendor Home's two action cards. Cartera de clientes and Productos stay
# in the persistent sidebar; the day summary is data-bearing and renders from
# its own context, so it is deliberately not a ``NavItem`` (vendor-home
# tickets 02-03).
OPERATIONAL_NAV: tuple[NavItem, ...] = (
    NavItem(
        "sales.create",
        "Nueva venta",
        "sales:create",
        "plus",
        description="Registrar una venta",
    ),
    NavItem(
        "sales.view_own",
        "Mis ventas",
        "sales:my_sales",
        "shopping-bag",
        description="Historial y correcciones",
    ),
)

# Module grid catalog for the Administrator dashboard. Every destination is a
# shell screen owned by the module it advertises, converging with
# ``SIDEBAR_ADMIN_NAV``: since ADR 0014 Django Admin is superuser-only, an
# ``admin:*`` changelist here would answer the business Administrator - this
# grid's only audience - with a 403 (dashboard scope extension, 2026-10).
ADMIN_MODULE_NAV: tuple[NavItem, ...] = (
    NavItem("users.view", "Usuarios", "accounts:users_list", "user-circle"),
    NavItem("customers.view", "Clientes", "customers:admin_list", "users"),
    NavItem("products.view", "Productos", "products:admin_list", "cube"),
    NavItem(
        "price_lists.view",
        "Listas de precios",
        "pricing:admin_list",
        "tag",
    ),
    NavItem("sales.view_all", "Ventas", "sales:admin_sales_list", "shopping-bag"),
    NavItem("audit.view", "Auditoría", "audit:list", "document"),
)

# Sidebar catalog for administrators, grouped by category. Dashboard is a
# role decision (``can_access_admin_dashboard``), not a permission: its
# ``codename`` is ``None``, so no revoke - ``sales.view_all`` included - can
# take the hub link away from an Administrator (dashboard extension US 13-14).
# The item only ever renders in the admin catalog, which is selected by role.
#
# There is no "Nueva venta" or "Mis ventas" here: an Administrator holds
# neither ``sales.create`` nor the ``sales.*_own`` codenames. Registering and
# managing their own Sales is the Vendor's job; the Administrator reviews
# every Sale through ``sales.view_all`` and the "Ventas" item.
SIDEBAR_ADMIN_NAV: tuple[NavItem, ...] = (
    NavItem(None, "Dashboard", "accounts:dashboard", "home", "GENERAL"),
    NavItem(
        "sales.view_all", "Ventas", "sales:admin_sales_list", "shopping-bag", "VENTAS"
    ),
    NavItem("products.view", "Productos", "products:admin_list", "cube", "CATÁLOGO"),
    NavItem(
        "inventory.view", "Inventario", "inventory:stocks", "archive-box", "CATÁLOGO"
    ),
    NavItem(
        "price_lists.view",
        "Listas de precios",
        "pricing:admin_list",
        "tag",
        "CATÁLOGO",
    ),
    NavItem("customers.view", "Clientes", "customers:admin_list", "users", "CLIENTES"),
    NavItem(
        "users.view",
        "Usuarios",
        "accounts:users_list",
        "user-circle",
        "ADMINISTRACIÓN",
    ),
    # Company identity administration (ADR 0019). The entry is a shell page,
    # not a Django Admin module, and is gated by its only catalog codename.
    # There is deliberately no dashboard module card: the identity is
    # configuration, not a module to advertise.
    NavItem(
        "company.manage_logo",
        "Empresa",
        "company:identity",
        "building-storefront",
        "ADMINISTRACIÓN",
    ),
    NavItem(
        "audit.view",
        "Auditoría",
        "audit:list",
        "document",
        "ADMINISTRACIÓN",
    ),
)

# Sidebar catalog for a Vendor: flat, no categories, vendor-flavoured URLs.
# Inicio is the role-gated hub entry, the Vendor counterpart of the
# Administrator's "Dashboard": it carries no codename, so no revoke can take
# the way home away (vendor-home ticket 02).
SIDEBAR_VENDOR_NAV: tuple[NavItem, ...] = (
    NavItem(None, "Inicio", "accounts:dashboard", "home"),
    NavItem("sales.create", "Nueva venta", "sales:create", "plus"),
    NavItem("sales.view_own", "Mis ventas", "sales:my_sales", "shopping-bag"),
    NavItem("customers.view", "Cartera de clientes", "customers:list", "users"),
    NavItem("products.view", "Productos", "products:list", "cube"),
)


def _item_is_allowed(item: NavItem, effective: set[str]) -> bool:
    """Return whether ``item`` may be shown to a holder of ``effective``.

    An entry carrying no codename is role-gated rather than permission-gated
    (the Administrator's "Dashboard" must survive any revoke) and therefore
    passes untouched; every other entry must name an effectively held
    catalog permission.
    """
    return item.codename is None or item.codename in effective


def nav_items_for(
    user: User,
    catalog: Sequence[NavItem],
    *,
    effective: set[str] | None = None,
) -> list[NavItem]:
    """Return the catalog items ``user`` is allowed to see, in catalog order.

    The flat list feeds the Vendor workspace actions and Administrator module
    grid cards. The effective permission set is computed exactly once per
    call (instead of one ``has_permission`` query per item) and membership is
    then a pure set lookup; an entry carrying no codename is role-gated and
    survives that lookup untouched. ``get_effective_permissions`` already
    folds in the superuser bypass and revoke-wins overrides; the explicit
    ``is_active`` gate keeps an inactive or anonymous User from seeing any
    item.

    Args:
        user: The account whose items are being resolved.
        catalog: The navigation catalog to filter.
        effective: The viewer's effective permissions, when the caller has
            already read them. The Dashboard reads them once and hands that
            same set to the sidebar, the module grid and the section
            composition point, so one page load pays for one read instead of
            three (dashboard query budget). ``None`` - the default - keeps
            every other screen reading them here.

    Returns:
        The items the user is allowed to see, in catalog order.
    """
    if not user.is_active:
        return []
    if effective is None:
        effective = get_effective_permissions(user)
    return [item for item in catalog if _item_is_allowed(item, effective)]


def sidebar_groups_for(
    user: User,
    *,
    effective: set[str] | None = None,
    administrator: bool | None = None,
) -> tuple[SidebarGroup, ...]:
    """Return the Application Shell sidebar groups for ``user``.

    Chooses the sidebar catalog by role (``can_access_admin_dashboard``:
    Administrators get the categorized catalog, everyone else the flat
    Vendor one), filters by effective catalog permissions (an entry with no
    codename is role-gated and passes: the Administrator's "Dashboard" must
    survive any revoke), groups contiguous items by ``category``, and drops
    any group left empty after filtering. The result is ready to render in
    the sidebar template - no further permission logic belongs in the
    template.

    The sidebar is never a security boundary: it only reflects capacities
    the user already holds, and the backend still enforces every URL.

    Args:
        user: The account whose sidebar is being resolved.
        effective: The viewer's effective permissions, when the caller has
            already read them (see :func:`nav_items_for`). ``None`` reads
            them here.
        administrator: The already-made role decision, when the caller made
            it - the Dashboard's view knows which branch it is rendering
            before it builds the sidebar, and asking the database a second
            time would buy nothing. ``None`` decides the role here.

    Returns:
        The sidebar groups for this user, empty for an inactive account.
    """
    if not user.is_active:
        return ()
    if administrator is None:
        administrator = can_access_admin_dashboard(user)
    catalog = SIDEBAR_ADMIN_NAV if administrator else SIDEBAR_VENDOR_NAV
    if effective is None:
        effective = get_effective_permissions(user)
    allowed = [item for item in catalog if _item_is_allowed(item, effective)]

    groups: list[SidebarGroup] = []
    current_label: str | None = None
    current_items: list[NavItem] = []
    for item in allowed:
        if item.category != current_label:
            if current_items:
                groups.append(SidebarGroup(current_label, tuple(current_items)))
            current_label = item.category
            current_items = []
        current_items.append(item)
    if current_items:
        groups.append(SidebarGroup(current_label, tuple(current_items)))
    return tuple(groups)


def can_access_admin_dashboard(user: User) -> bool:
    """Return whether ``user`` should see the Administrator dashboard.

    Dashboard access is a role decision, not a permission decision: an
    active superuser or a member of the ``Administrador`` group gets the
    dashboard (with the module grid filtered by effective permissions), and
    everyone else gets the operational Vendor workspace. A Vendor granted an
    extra catalog permission must never start seeing cross-company aggregate
    metrics by accident.
    """
    if not user.is_active:
        return False
    if user.is_superuser:
        return True
    return user.groups.filter(name=ADMINISTRATOR_GROUP_NAME).exists()


#: The URL name the technical superuser is dispatched to after login. Django
#: Admin is the only surface that principal may reach (ADR 0014).
ADMIN_LOGIN_DESTINATION = "admin:index"

#: The URL name every business principal is dispatched to after login: the
#: role-aware hub, which resolves to the dashboard or the workspace.
BUSINESS_LOGIN_DESTINATION = "accounts:dashboard"


def login_destination(user: User) -> str:
    """Return the URL name a freshly authenticated principal is sent to.

    Dispatch is by account state, in a fixed precedence order (ADR 0014): the
    technical superuser goes to Django Admin; every other authenticated account
    - ``Administrador``, ``Usuario general``, a member of both groups, or none
    - goes to the business hub ``/panel/``, where the page is chosen by role.

    Being able to *open* the hub is not the same as being *authorized to
    operate*: a no-role account reaches the empty workspace holding no
    effective permission and is denied any business operation by URL. No "no
    access" screen is introduced.

    An anonymous or inactive principal is not a post-login state; it is sent to
    the business hub so the dispatcher stays total and never invents a surface.
    """
    if is_technical_superuser(user):
        return ADMIN_LOGIN_DESTINATION
    return BUSINESS_LOGIN_DESTINATION


def account_role(user: User) -> str:
    """Return the visible Spanish role label for ``user``.

    The label is derived from the account's real state - the ``is_superuser``
    flag and the membership of the two seed groups - never from a stored
    value, so the profile screen can neither show nor edit an invented role.
    Precedence is fixed and exclusive: a superuser is "Superusuario" even
    when they also sit in the ``Administrador`` group, and an
    ``Administrador`` is "Administrador" even when they also belong to
    ``Usuario general``. Anyone else is "Sin rol asignado".

    This is a presentation helper, not a permission check: it adds no
    codename, group or role to the model and grants nothing.
    """
    if user.is_superuser:
        return "Superusuario"
    group_names = set(user.groups.values_list("name", flat=True))
    if ADMINISTRATOR_GROUP_NAME in group_names:
        return "Administrador"
    if DEFAULT_GROUP_NAME in group_names:
        return "Usuario general"
    return "Sin rol asignado"
