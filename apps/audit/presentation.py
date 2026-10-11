"""Presentation helpers for the read-only "Auditoría" screen (ADR 0012).

The "Registro afectado" column turns each row's stored ``(entity_type,
entity_id)`` pair into a readable name and, when a compatible detail screen
exists and the querying actor effectively holds that module's view permission,
a link to it. Resolution is batched per ``entity_type`` - one query per type
for a whole page - so the table never grows a query per row.

The ``audit`` app only observes the business domains, so the models are
fetched at call time through ``django.apps.apps.get_model`` rather than
imported here: this keeps the audit app free of import cycles with the apps it
reports on. The helper is separate from persistence, reads stored rows without
writing or reinterpreting them, and never touches the schema.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from django.apps import apps
from django.urls import reverse

from apps.accounts.permissions import has_permission
from apps.accounts.services import general_user_queryset

if TYPE_CHECKING:
    from apps.accounts.models import User
    from apps.audit.models import AuditLog


@dataclass(frozen=True)
class ResolvedRecord:
    """The readable name of an affected record and, optionally, its link.

    Attributes:
        name: The human-readable label, or the raw UUID when the record is
            missing or not resolvable.
        url: The detail-screen URL, or None when no compatible screen exists
            or the querying actor lacks the module's view permission.
    """

    name: str
    url: str | None = None


@dataclass(frozen=True)
class AuditRow:
    """One prepared row of the audit table.

    Attributes:
        log: The stored ``AuditLog`` row.
        record: The resolved affected record, or None for an ``entity_id``-less
            event (which the template renders as a neutral dash).
    """

    log: AuditLog
    record: ResolvedRecord | None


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
            rows.append(AuditRow(log=log, record=None))
        else:
            resolved_record = resolved.get(log.entity_id) or ResolvedRecord(
                str(log.entity_id)
            )
            rows.append(AuditRow(log=log, record=resolved_record))
    return rows
