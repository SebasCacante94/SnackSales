"""Role- and permission-driven navigation hub for SnackSales.

Post-login every User lands on ``accounts:dashboard``; that single hub
decides what each User sees. Items are resolved against the effective
Ticket 12 catalog permissions - never against Django model auto-permissions
or hardcoded username lists - so the exact same engine drives the Vendor
operational workspace and the Administrator module grid.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from apps.accounts.models import User
from apps.accounts.permissions import (
    ADMINISTRATOR_GROUP_NAME,
    get_effective_permissions,
)


@dataclass(frozen=True, slots=True)
class NavItem:
    """One navigation entry gated by a catalog permission.

    Attributes:
        codename: The catalog permission the user must effectively hold.
        label: The Spanish label shown to the user.
        url_name: Django URL name resolved with ``{% url %}`` in templates.
    """

    codename: str
    label: str
    url_name: str


OPERATIONAL_NAV: tuple[NavItem, ...] = (
    NavItem("sales.create", "Nueva venta", "sales:create"),
    NavItem("sales.view", "Mis ventas", "sales:my_sales"),
    NavItem("customers.view", "Cartera de clientes", "customers:list"),
    NavItem("products.view", "Productos", "products:list"),
)

ADMIN_MODULE_NAV: tuple[NavItem, ...] = (
    NavItem("users.view", "Usuarios", "admin:accounts_user_changelist"),
    NavItem("customers.view", "Clientes", "admin:customers_client_changelist"),
    NavItem("products.view", "Productos", "admin:products_product_changelist"),
    NavItem(
        "price_lists.view", "Listas de precios", "admin:pricing_pricelist_changelist"
    ),
    NavItem("sales.view", "Ventas", "sales:admin_sales_list"),
    NavItem("audit.view", "Auditoría", "admin:audit_auditlog_changelist"),
)


def nav_items_for(user: User, catalog: Sequence[NavItem]) -> list[NavItem]:
    """Return the catalog items ``user`` is allowed to see, in catalog order.

    The effective permission set is computed exactly once per call (instead
    of one ``has_permission`` query per item) and membership is then a
    pure set lookup. ``get_effective_permissions`` already fold in the
    superuser bypass and revoke-wins overrides; the explicit ``is_active``
    gate keeps an inactive or anonymous User from seeing any item.
    """
    if not user.is_active:
        return []
    effective = get_effective_permissions(user)
    return [item for item in catalog if item.codename in effective]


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
