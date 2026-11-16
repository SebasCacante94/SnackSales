"""Pure-data definition of the SnackSales permission catalog.

The catalog is defined in code (spec-mvp "Permission catalog", US 59-62):
32 ``Permission`` entries with explicit dotted codenames and user-facing
Spanish names, plus the two role ``Group`` names and their exact catalog
composition. This module holds that definition as **data only** - no Django
ORM model is imported. Both the runtime permission services
(``apps.accounts.permissions``) and the catalog data migration
(``accounts.0006``) import the single source of truth from here, so a
migration never has to drag live model classes into the historical run.

Nothing here enforces behavior. The effective-permission engine
(``PermissionState``, ``get_effective_permissions``, ``has_permission``),
the write-path services and the Admin gate mixin live in
``apps.accounts.permissions`` and consume these constants.

Codenames use the ubiquitous language from ``CONTEXT.md`` (``sales.*``,
``customers.*``, ...), never Spanish terms, because they are code, not UI
text; the ``name`` for each row is the Spanish label a screen shows.
"""

from __future__ import annotations

ADMINISTRATOR_GROUP_NAME = "Administrador"
DEFAULT_GROUP_NAME = "Usuario general"
PERMISSIONS_MANAGEMENT_CODENAME = "users.permissions"

#: Natural primary model of each catalog prefix. The full logical identifier
#: lives in the Permission codename (e.g. ``sales.create``) and the
#: content_type anchors that codename to a real Django model, so Django's
#: own permission machinery and ``Permission.user_overrides`` reverse
#: relations keep working. Models are resolved lazily via the app registry
#: so the catalog module does not import sibling domain models.
CATALOG_MODEL_LABELS = {
    "sales": "sales.Sale",
    "customers": "customers.Client",
    "products": "products.Product",
    "price_lists": "pricing.PriceList",
    "users": "accounts.User",
    "audit": "audit.AuditLog",
    "inventory": "inventory.StockLevel",
    "company": "company.CompanyLogo",
}

#: (codename, user-facing Spanish name), in catalog order for display.
PERMISSION_CATALOG: tuple[tuple[str, str], ...] = (
    ("sales.create", "Registrar ventas"),
    ("sales.view_own", "Ver mis ventas"),
    ("sales.update_own", "Modificar mis ventas"),
    ("sales.cancel_own", "Anular mis ventas"),
    ("sales.view_all", "Ver todas las ventas"),
    ("sales.update_all", "Modificar todas las ventas"),
    ("sales.cancel_all", "Anular todas las ventas"),
    ("sales.export", "Exportar ventas"),
    ("customers.view", "Ver clientes"),
    ("customers.create", "Crear clientes"),
    ("customers.update", "Editar clientes"),
    ("customers.deactivate", "Desactivar clientes"),
    ("products.view", "Ver productos"),
    ("products.create", "Crear productos"),
    ("products.update", "Editar productos"),
    ("products.deactivate", "Desactivar productos"),
    ("price_lists.view", "Ver listas de precios"),
    ("price_lists.create", "Crear listas de precios"),
    ("price_lists.update", "Editar listas de precios"),
    ("price_lists.manage_items", "Gestionar precios de las listas"),
    ("price_lists.deactivate", "Desactivar listas de precios"),
    ("price_lists.set_default", "Definir lista predeterminada"),
    ("users.view", "Ver usuarios"),
    ("users.create", "Crear usuarios"),
    ("users.update", "Editar usuarios"),
    ("users.deactivate", "Desactivar usuarios"),
    ("users.permissions", "Gestionar permisos"),
    ("audit.view", "Ver auditoría"),
    ("inventory.view", "Ver existencias"),
    ("inventory.adjust", "Ajustar existencias"),
    ("inventory.configure", "Gestionar control de existencias"),
    ("company.manage_logo", "Gestionar el logo de la empresa"),
)

CATALOG_CODENAMES = frozenset(codename for codename, _name in PERMISSION_CATALOG)

CATALOG_PERMISSION_NAMES = dict(PERMISSION_CATALOG)

#: The exact catalog composition of each role Group - the single source of
#: truth for group grants, for the codenames the permission screen may
#: manage on a ``Usuario general`` target, and for the bidirectional
#: ``sync_permission_catalog`` reconciliation.
#:
#: ``Usuario general`` (6): the base Vendor set. Selling is the Vendor's
#: job, so ``sales.create`` lives here; ``sales.*_own`` only ever touch the
#: Vendor's own Sales (BR-007) and never the broader set; ``customers.view``
#: and ``products.view`` are the read surfaces the sale flow needs.
#:
#: ``Administrador`` (28): every catalog codename *except* the Vendor-only
#: four (``sales.create`` and the three ``sales.*_own``). An Administrator
#: reviews and acts on every Sale through the ``*_all`` codenames instead.
#: The three ``inventory.*`` codenames (ADR 0016) land here by that same
#: rule: manual stock writes are Administrator-only, and the Vendor's
#: sale-derived movements require no inventory permission at all (BR-033).
#: ``company.manage_logo`` (ADR 0019) is the identity's only codename and is
#: Administrator-only by the same rule. Only ``customers.view`` and
#: ``products.view`` are shared between groups.
GROUP_PERMISSIONS: dict[str, frozenset[str]] = {
    ADMINISTRATOR_GROUP_NAME: frozenset(
        CATALOG_CODENAMES
        - {
            "sales.create",
            "sales.view_own",
            "sales.update_own",
            "sales.cancel_own",
        }
    ),
    DEFAULT_GROUP_NAME: frozenset(
        {
            "sales.create",
            "sales.view_own",
            "sales.update_own",
            "sales.cancel_own",
            "customers.view",
            "products.view",
        }
    ),
}

#: The codenames a ``Usuario general`` target may be revoked/restored over.
#:
#: The module's permission management screen only manages General Users, and
#: a General User's legitimate codenames are exactly its group's composition;
#: any other catalog codename (e.g. ``customers.create``) belongs to a role
#: the General User never holds, so exposing it would be a silent escalation
#: to a second role. The permission services reject anything outside this set
#: (``PermissionNotEligibleForGroupError``). The screen renders exactly these
#: six rows as revoke/restore toggles; the other 26 catalog codenames are
#: never shown there.
GENERAL_USER_ELIGIBLE_PERMISSIONS = GROUP_PERMISSIONS[DEFAULT_GROUP_NAME]
