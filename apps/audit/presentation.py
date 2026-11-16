"""Presentation helpers for the read-only "Auditoría" screen (ADR 0012).

Two concerns live here, both strictly presentation:

- The "Registro afectado" column turns each row's stored ``(entity_type,
  entity_id)`` pair into a readable name and, when a compatible detail screen
  exists and the querying actor effectively holds that module's view permission,
  a link to it. Resolution is batched per ``entity_type`` - one query per type
  for a whole page - so the table never grows a query per row.
- The "Evento" and "Cambio" columns (Ticket 05) turn the stored ``action`` and
  ``field`` tokens into readable labels and the stored ``old_value``/
  ``new_value`` text into an escaped, truncated and inline-expandable
  before/after display.

The ``audit`` app only observes the business domains, so the *business* models
are fetched at call time through ``django.apps.apps.get_model`` rather than
imported: this keeps the audit app free of import cycles with the apps it
reports on. The app's own ``AuditLog`` (and its ``Action`` catalog) is imported
directly - the labels come from the authoritative choices. Nothing here writes
or reinterprets history: rows are read, labels are chosen, values are surfaced
as stored.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from django.apps import apps
from django.urls import reverse

from apps.accounts.permission_catalog import CATALOG_PERMISSION_NAMES
from apps.accounts.permissions import has_permission
from apps.accounts.services import general_user_queryset
from apps.audit.models import AuditLog

if TYPE_CHECKING:
    from apps.accounts.models import User


@dataclass(frozen=True)
class ResolvedRecord:
    """The readable name of an affected record and, optionally, its link.

    Attributes:
        name: The human-readable label, or the raw UUID when the record is
            missing or not resolvable.
        url: The detail-screen URL, or None when no compatible screen exists
            or the querying actor lacks the module's view permission.
        full_page: Whether the link must bypass the shell's boosted navigation
            because the target page owns a local ``<head>`` bundle. The Empresa
            page is the only such target today: its Cropper script is loaded
            there and a partial ``#main-content`` swap would never load it.
    """

    name: str
    url: str | None = None
    full_page: bool = False


@dataclass(frozen=True)
class AuditRow:
    """One prepared row of the audit table.

    Attributes:
        log: The stored ``AuditLog`` row.
        record: The resolved affected record, or None for an ``entity_id``-less
            event (which the template renders as a neutral dash).
        action_label: The readable label of the stored action.
        field_label: The readable name of the changed field, or None for an
            entity-level event (no ``field``).
        change: The before/after display of the field-level event, or None for
            an entity-level event (which the template renders as "No aplica").
    """

    log: AuditLog
    record: ResolvedRecord | None
    action_label: str
    field_label: str | None
    change: ChangeDisplay | None


#: Spanish labels for the bare field tokens the writers already store. The map
#: is presentation only: a missing key falls back to the raw stored token, so
#: an unknown future field degrades to what the services wrote rather than
#: vanishing. It never rewrites a stored value or an event.
_FIELD_LABELS: dict[str, str] = {
    "is_active": "Activo",
    "is_default": "Predeterminada",
    "price": "Precio",
    "name": "Nombre",
    "code": "Código",
    "description": "Descripción",
    "photo": "Foto",
    "logo": "Logo",
    "shape": "Forma",
    "product": "Producto",
    "price_list": "Lista de precios",
    "status": "Estado",
    "cancel_reason": "Motivo de cancelación",
    "cancel_notes": "Notas de cancelación",
    "password": "Contraseña",
    "email": "Correo electrónico",
    "is_staff": "Acceso a administración",
    "is_superuser": "Superusuario",
    "first_name": "Primer nombre",
    "second_name": "Segundo nombre",
    "first_last_name": "Primer apellido",
    "second_last_name": "Segundo apellido",
    "last_name": "Apellido",
    "business_name": "Nombre comercial",
    "phone": "Teléfono",
    "address": "Dirección",
    "municipality": "Municipio",
    "department": "Departamento",
    "contact_info": "Información de contacto",
    "nit": "NIT",
}

#: Attribute labels for the ``item.<product_id>.<attribute>`` sale-line fields.
_ITEM_ATTRIBUTE_LABELS: dict[str, str] = {
    "quantity": "Cantidad",
    "unit_price": "Precio unitario",
    "removed": "Producto eliminado",
}

#: The action catalog is the single authoritative source of action labels.
_ACTION_LABELS: dict[str, str] = dict(AuditLog.Action.choices)

#: The company identity's stored entity type and the one label every row of it
#: names (ADR 0019). The singleton has a fixed UUID, so its audit history is
#: about the identity itself, never about a per-row business record. The two
#: literals mirror the writer's own constants instead of importing
#: ``apps.company.services``: the audit app deliberately stays out of the
#: business apps' import graph (ADR 0012), and a permission codename literal is
#: already how every other resolver gates its link.
_COMPANY_LOGO_ENTITY_TYPE = "company.companylogo"
_COMPANY_LOGO_RECORD_LABEL = "Identidad de la empresa"

#: The Empresa page is the company identity's only detail screen, and it
#: answers 403 without this codename, so the affected-record link follows it.
_COMPANY_MANAGE_LOGO_PERMISSION = "company.manage_logo"

#: Values longer than this render truncated with an inline expand control.
VALUE_PREVIEW_LENGTH = 80

#: The neutral placeholder for a missing side of a change (never "None").
_MISSING_VALUE = "-"

#: The separator between the before and after values.
_CHANGE_ARROW = "→"


@dataclass(frozen=True)
class ChangeDisplay:
    """The rendered "antes → después" of a field-level event.

    Attributes:
        full: The complete text of both values, as stored.
        preview: ``full`` truncated to :data:`VALUE_PREVIEW_LENGTH` with an
            ellipsis when it does not fit.
        truncated: Whether the preview differs from the full text.
    """

    full: str
    preview: str
    truncated: bool


def action_label(action: str) -> str:
    """Return the Spanish label of a stored action, or the raw token.

    Args:
        action: The stored ``AuditLog.action`` value.

    Returns:
        The catalog label for a known action; the raw token otherwise.
    """
    return _ACTION_LABELS.get(action, action)


def field_label(field: str) -> str:
    """Return a readable name for a stored ``AuditLog.field``.

    Known bare fields use the presentation map; the three structured patterns
    the services already write are formatted (``item.<product_id>.<attribute>``
    to its attribute label, ``permission.<codename>`` to the catalog's Spanish
    name, ``group.<name>`` to "Grupo <name>"); anything else falls back to the
    raw token. The stored value is never changed.

    Args:
        field: The stored field name or dotted path.

    Returns:
        The readable label, or the raw token when nothing is recognized.
    """
    known = _FIELD_LABELS.get(field)
    if known is not None:
        return known
    if field.startswith("item."):
        parts = field.split(".")
        if len(parts) == 3:
            return _ITEM_ATTRIBUTE_LABELS.get(parts[2], parts[2])
    elif field.startswith("permission."):
        codename = field.removeprefix("permission.")
        return CATALOG_PERMISSION_NAMES.get(codename, codename)
    elif field.startswith("group."):
        return f"Grupo {field.removeprefix('group.')}"
    return field


def _company_logo_change(new_value: str | None) -> ChangeDisplay:
    """Return the safe wording of a logo change, never the stored token.

    The company service stores the precise version token (``vN``) so the trail
    can be followed, but the screen states the operation instead: a version
    number is internal bookkeeping, and a stored file name or path would be
    private access information the audit screen must never surface. The writer
    stores an empty new value on removal and a version on every replacement, so
    an absent value is treated as removal too rather than leaking a generic
    ``-`` that would read as an incomplete event. The wording is deliberately
    constant (not truncated), so the expand control never appears for a value
    there is nothing more to reveal about.
    """
    text = "Logo eliminado" if not new_value else "Logo actualizado"
    return ChangeDisplay(full=text, preview=text, truncated=False)


def build_change(log: AuditLog) -> ChangeDisplay | None:
    """Return the before/after display of ``log``, or None without a field.

    A missing side renders as the neutral placeholder, never the string
    "None". The stored text is surfaced as-is and escaped by the template, so
    a value that looks like markup renders as text rather than HTML. The one
    exception is the company logo field, whose stored version token is replaced
    by the operation's wording (:func:`_company_logo_change`); the shape field
    keeps the readable shape names the service already stores.

    Args:
        log: The stored audit row.

    Returns:
        The change display, or None for an entity-level event (no ``field``).
    """
    if log.field is None:
        return None
    if log.entity_type == _COMPANY_LOGO_ENTITY_TYPE and log.field == "logo":
        return _company_logo_change(log.new_value)
    old_value = log.old_value if log.old_value is not None else _MISSING_VALUE
    new_value = log.new_value if log.new_value is not None else _MISSING_VALUE
    full = f"{old_value} {_CHANGE_ARROW} {new_value}"
    if len(full) > VALUE_PREVIEW_LENGTH:
        return ChangeDisplay(
            full=full,
            preview=full[:VALUE_PREVIEW_LENGTH] + "…",
            truncated=True,
        )
    return ChangeDisplay(full=full, preview=full, truncated=False)


#: A batch resolver for one ``entity_type``: given the distinct entity ids of
#: the page and the querying actor, returns a name/link for each id.
Resolver = Callable[[set[uuid.UUID], "User"], dict[uuid.UUID, ResolvedRecord]]


def _model(model_label: str) -> Any:
    """Return a business model through the app registry (typed as ``Any``).

    ``apps.get_model`` is untyped against the concrete model; the ``Any``
    return documents that the concrete fields are resolved at the call site,
    never imported. This is the deliberate seam that keeps ``audit`` out of
    the business apps' import graph.
    """
    return apps.get_model(model_label)


def _batch(
    model_label: str,
    ids: set[uuid.UUID],
    resolve_of: Callable[[Any], ResolvedRecord],
    *,
    related: tuple[str, ...] = (),
) -> dict[uuid.UUID, ResolvedRecord]:
    """Resolve ``ids`` for one model in a single query, missing ids as UUIDs.

    Every resolver shares this body: fetch the page's rows for one model in a
    single query, then map each id to its record - or to its own string when no
    row survives, so a deleted record is shown, never dropped.

    Args:
        model_label: Registry label of the model, e.g. ``"products.Product"``.
        ids: The distinct entity ids to resolve.
        resolve_of: Maps a fetched object to its record. Returning None means
            the object cannot be rendered, and the id falls back to its UUID.
        related: Relations to ``select_related`` so the name/link lookup costs
            no per-row query.

    Returns:
        One entry per requested id.
    """
    queryset = _model(model_label).objects.filter(pk__in=ids)
    if related:
        queryset = queryset.select_related(*related)
    objects = {obj.pk: obj for obj in queryset}
    resolved: dict[uuid.UUID, ResolvedRecord] = {}
    for entity_id in ids:
        obj = objects.get(entity_id)
        record = resolve_of(obj) if obj is not None else None
        resolved[entity_id] = record or ResolvedRecord(str(entity_id))
    return resolved


def _resolve_users(ids: set[uuid.UUID], actor: User) -> dict[uuid.UUID, ResolvedRecord]:
    """Resolve ``accounts.user`` rows, linking only manageable General Users.

    The Usuarios detail screen responds 404 for anyone who is not a manageable
    General User, so the link follows exactly the set ``general_user_queryset``
    owns: a ``Usuario general`` who is neither an Administrator, a superuser,
    nor the actor querying the screen.
    """
    can_link = has_permission(actor, "users.view")
    linkable_ids = set(
        general_user_queryset(actor=actor)
        .filter(pk__in=ids)
        .values_list("pk", flat=True)
    )

    def resolve_of(user: Any) -> ResolvedRecord:
        name = user.get_full_name().strip() or user.email
        url = (
            reverse("accounts:users_detail", args=[user.pk])
            if can_link and user.pk in linkable_ids
            else None
        )
        return ResolvedRecord(name, url)

    return _batch("accounts.User", ids, resolve_of)


def _resolve_clients(
    ids: set[uuid.UUID], actor: User
) -> dict[uuid.UUID, ResolvedRecord]:
    """Resolve ``customers.client`` rows to the business name with a link."""
    can_link = has_permission(actor, "customers.view")
    return _batch(
        "customers.Client",
        ids,
        lambda client: ResolvedRecord(
            client.business_name,
            reverse("customers:detail", args=[client.pk]) if can_link else None,
        ),
    )


def _resolve_products(
    ids: set[uuid.UUID], actor: User
) -> dict[uuid.UUID, ResolvedRecord]:
    """Resolve ``products.product`` rows to the product name with a link."""
    can_link = has_permission(actor, "products.view")
    return _batch(
        "products.Product",
        ids,
        lambda product: ResolvedRecord(
            product.name,
            reverse("products:detail", args=[product.pk]) if can_link else None,
        ),
    )


def _resolve_price_lists(
    ids: set[uuid.UUID], actor: User
) -> dict[uuid.UUID, ResolvedRecord]:
    """Resolve ``pricing.pricelist`` rows to the list name with a link."""
    can_link = has_permission(actor, "price_lists.view")
    return _batch(
        "pricing.PriceList",
        ids,
        lambda price_list: ResolvedRecord(
            price_list.name,
            reverse("pricing:detail", args=[price_list.pk]) if can_link else None,
        ),
    )


def _resolve_price_list_items(
    ids: set[uuid.UUID], actor: User
) -> dict[uuid.UUID, ResolvedRecord]:
    """Resolve ``pricing.pricelistitem`` rows to the product name, never a link.

    The item is a child row with no screen of its own: the closest screen is
    the price grid of its parent list, which the row does not identify, so the
    column shows the product name and deliberately offers no link.
    """
    del actor

    def resolve_of(item: Any) -> ResolvedRecord:
        product = getattr(item, "product", None)
        return ResolvedRecord(product.name if product is not None else str(item.pk))

    return _batch("pricing.PriceListItem", ids, resolve_of, related=("product",))


def _resolve_sales(ids: set[uuid.UUID], actor: User) -> dict[uuid.UUID, ResolvedRecord]:
    """Resolve ``sales.sale`` rows to their receipt number with a link.

    The receipt number is the identifier the business speaks; a sale created
    without a receipt (never in production, but possible from a factory) falls
    back to its ``Venta #<id>`` representation rather than disappearing.
    """
    can_link = has_permission(actor, "sales.view_all")

    def resolve_of(sale: Any) -> ResolvedRecord:
        receipt = getattr(sale, "receipt", None)
        name = receipt.number if receipt is not None else str(sale)
        url = reverse("sales:admin_sale_detail", args=[sale.pk]) if can_link else None
        return ResolvedRecord(name, url)

    return _batch("sales.Sale", ids, resolve_of, related=("receipt",))


def _resolve_company_logo(
    ids: set[uuid.UUID], actor: User
) -> dict[uuid.UUID, ResolvedRecord]:
    """Resolve the company identity singleton to its constant label and link.

    ``CompanyLogo`` has one fixed-UUID row (ADR 0019), so a valid row of this
    entity type always names the same concept: the identity, not a per-row
    business record. Resolution still goes through the shared batch lookup so a
    stale or fabricated id is shown as its own UUID instead of being mislabeled
    as the live identity. The Empresa page is the only screen that serves the
    identity and it answers 403 without ``company.manage_logo``, so the link is
    offered only to an actor holding that codename. It is marked ``full_page``
    because that page ships its Cropper bundle in ``<head>``; the shell's
    boosted ``#main-content`` swap would never load it.
    """
    url = (
        reverse("company:identity")
        if has_permission(actor, _COMPANY_MANAGE_LOGO_PERMISSION)
        else None
    )

    def resolve_of(logo: Any) -> ResolvedRecord:
        del logo
        return ResolvedRecord(_COMPANY_LOGO_RECORD_LABEL, url, full_page=True)

    return _batch("company.CompanyLogo", ids, resolve_of)


#: The resolver registry, keyed by the stored ``entity_type`` value. An
#: ``entity_type`` outside this map (no writer emits one today) simply shows
#: its UUID, so an unknown future type degrades to the raw identifier.
_RESOLVERS: dict[str, Resolver] = {
    "accounts.user": _resolve_users,
    "customers.client": _resolve_clients,
    "products.product": _resolve_products,
    "pricing.pricelist": _resolve_price_lists,
    "pricing.pricelistitem": _resolve_price_list_items,
    "sales.sale": _resolve_sales,
    _COMPANY_LOGO_ENTITY_TYPE: _resolve_company_logo,
}


def resolve_records(
    logs: Iterable[AuditLog], actor: User
) -> dict[uuid.UUID, ResolvedRecord]:
    """Resolve the affected records of ``logs`` in one query per entity type.

    Args:
        logs: The audit rows of the page.
        actor: The user querying the screen; every link decision is made from
            *their* effective permissions, never the event author's.

    Returns:
        A mapping from ``entity_id`` to its resolved record. Ids without a
        surviving row map to their own string, and an unknown ``entity_type``
        is left unresolved (the caller renders the raw UUID).
    """
    ids_by_type: dict[str, set[uuid.UUID]] = {}
    for log in logs:
        if log.entity_id is None:
            continue
        ids_by_type.setdefault(log.entity_type, set()).add(log.entity_id)

    resolved: dict[uuid.UUID, ResolvedRecord] = {}
    for entity_type, ids in ids_by_type.items():
        resolver = _RESOLVERS.get(entity_type)
        if resolver is not None:
            resolved.update(resolver(ids, actor))
    return resolved


def build_rows(logs: Iterable[AuditLog], actor: User) -> list[AuditRow]:
    """Prepare the table rows, resolving every affected record in one pass.

    Args:
        logs: The audit rows of the page, in display order.
        actor: The user querying the screen.

    Returns:
        One :class:`AuditRow` per log; ``record`` is None for an event with no
        ``entity_id``, which the template renders as a neutral dash.
    """
    materialized = list(logs)
    resolved = resolve_records(materialized, actor)
    rows: list[AuditRow] = []
    for log in materialized:
        if log.entity_id is None:
            record = None
        else:
            record = resolved.get(log.entity_id) or ResolvedRecord(str(log.entity_id))
        rows.append(
            AuditRow(
                log=log,
                record=record,
                action_label=action_label(log.action),
                field_label=field_label(log.field) if log.field is not None else None,
                change=build_change(log),
            )
        )
    return rows
