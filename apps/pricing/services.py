"""Business logic for the pricing domain.

Services in this module handle price list management, the assignment of
product prices within lists, and price resolution for a Client at the
moment of a Sale. They enforce the business rules defined in docs/PRD.md
Section 8.

This module exposes the list/item lifecycle services, the PriceList
activation lifecycle (``deactivate_pricelist``, ``activate_pricelist``,
and the active quota), and the price-resolution rule (``resolve_price``).
Every lifecycle service records its operation on the immutable
``AuditLog`` (``PRICE_LIST_CREATED``, ``PRICE_LIST_UPDATED``,
``PRICE_LIST_DEFAULT_CHANGED``, ``PRICE_LIST_DEACTIVATED``,
``PRICE_LIST_ACTIVATED``, and ``PRICE_CHANGED`` for item edits) inside
the same transaction as the write, passing the acting ``User`` as the
audit actor.

Item lifecycle: ``add_pricelist_item``, ``update_pricelist_item``, and
``remove_pricelist_item`` are the single authority for PriceListItem
writes.  Django Admin routes all inline operations through these
services (see ``PriceListAdmin.save_formset``).
"""

from __future__ import annotations

import uuid
from decimal import Decimal, InvalidOperation

from django.db import IntegrityError, connection, transaction

from apps.accounts.models import User
from apps.audit.models import AuditLog
from apps.audit.services import log_action
from apps.customers.models import Client
from apps.pricing.exceptions import (
    CannotDeactivateDefaultPriceListError,
    CannotPromoteInactivePriceListError,
    DuplicateDefaultPriceListError,
    DuplicatePriceListItemError,
    NonIntegerPriceError,
    PriceBelowMinimumError,
    PriceListAssignedToClientsError,
    PriceListMaxActiveError,
    PriceListNameRequiredError,
    UnresolvablePriceError,
)
from apps.pricing.models import (
    MAX_ACTIVE_PRICELISTS,
    MIN_PRICE,
    PriceList,
    PriceListItem,
)
from apps.products.models import Product

# Postgres advisory-lock key (constant, bigint) that serializes every
# operation which increases the active PriceList count. The value is a fixed
# application identifier, not derived from row data, so the lock works even
# while the default list changes between transactions.
_ACTIVE_QUOTA_LOCK_KEY = 0x534E41434B53414C

PRICE_LIST_ENTITY_TYPE = "pricing.pricelist"
PRICE_LIST_ITEM_ENTITY_TYPE = "pricing.pricelistitem"

type Price = int | str


def create_pricelist(
    *,
    name: str,
    code: str = "",
    instance: PriceList | None = None,
    actor: User | None = None,
) -> PriceList:
    """Create and persist a new active, non-default PriceList.

    Creating a list never makes it the default (the invariant is "exactly
    one default", spec-mvp US 22 / FR-014): the initial default is seeded
    by the bootstrap migration, and changing WHICH list is default is done
    exclusively via ``set_default_pricelist``. A newly created list is
    therefore always active and never the default.

    The creation is recorded as a ``PRICE_LIST_CREATED`` audit row inside
    the same transaction as the insert, so a list never exists without its
    audit record (or vice versa).

    Args:
        name: Display name of the price list (required).
        code: Optional free-form price list code.
        instance: Optional already-constructed (unsaved) PriceList to
            persist instead of building a fresh one. Used by Django Admin
            so the form's instance and the persisted row are the same
            object - the form's pre-generated UUIDv7 ``pk`` stays the
            row's ``pk`` and inline PriceListItems attach to the real row,
            avoiding a manual ``obj.pk = created.pk`` copy.
        actor: The User performing the creation (audit).

    Returns:
        The newly created, already-persisted PriceList.

    Raises:
        PriceListNameRequiredError: If ``name`` is blank after stripping
            surrounding whitespace.
        PriceListMaxActiveError: If ``MAX_ACTIVE_PRICELISTS`` lists are
            already active (the default list counts toward this quota).
    """
    stripped_name = name.strip()
    if not stripped_name:
        raise PriceListNameRequiredError()
    price_list = instance or PriceList()
    price_list.name = stripped_name
    price_list.code = code.strip()
    price_list.is_default = False
    price_list.is_active = True
    with transaction.atomic():
        _acquire_active_quota_lock()
        active_count = PriceList.objects.filter(is_active=True).count()
        if active_count >= MAX_ACTIVE_PRICELISTS:
            raise PriceListMaxActiveError(active_count, MAX_ACTIVE_PRICELISTS)
        price_list.save()
        log_action(
            user=actor,
            action=AuditLog.Action.PRICE_LIST_CREATED,
            entity_type=PRICE_LIST_ENTITY_TYPE,
            entity_id=price_list.pk,
        )
    return price_list


def update_pricelist(
    price_list: PriceList,
    *,
    name: str,
    code: str,
    actor: User | None = None,
) -> PriceList:
    """Update a PriceList's display fields through the service.

    Editing a PriceList has no business rules beyond the non-blank name
    invariant shared with creation. Nevertheless, AGENTS.md section 3
    requires admin writes for ``PriceList`` to route through a service
    (audit wiring such as ``PRICE_LIST_UPDATED`` lives here, not in the
    admin), and this function is that seam; it is not a bare wrapper
    around ``save()`` because it also enforces the name rule. Changed
    display fields are recorded as field-level ``PRICE_LIST_UPDATED`` rows.

    The default flag is intentionally never changed here: switching WHICH
    list is default is exclusive to ``set_default_pricelist``, so this
    function never risks producing zero or two defaults.

    Args:
        price_list: The PriceList instance to update (already persisted).
        name: The new display name.
        code: The new free-form code.
        actor: The User performing the update (audit).

    Returns:
        The updated, already-persisted PriceList.

    Raises:
        PriceListNameRequiredError: If ``name`` is blank after stripping
            surrounding whitespace.
    """
    stripped_name = name.strip()
    if not stripped_name:
        raise PriceListNameRequiredError()
    changed: list[tuple[str, object, object]] = []
    if price_list.name != stripped_name:
        changed.append(("name", price_list.name, stripped_name))
    if price_list.code != code.strip():
        changed.append(("code", price_list.code, code.strip()))
    with transaction.atomic():
        price_list.name = stripped_name
        price_list.code = code.strip()
        price_list.save(update_fields=["name", "code"])
        for field, old_value, new_value in changed:
            log_action(
                user=actor,
                action=AuditLog.Action.PRICE_LIST_UPDATED,
                entity_type=PRICE_LIST_ENTITY_TYPE,
                entity_id=price_list.pk,
                field=field,
                old_value=old_value,
                new_value=new_value,
            )
    return price_list


def set_default_pricelist(
    price_list: PriceList,
    *,
    actor: User | None = None,
) -> PriceList:
    """Promote a PriceList to the default (fallback) list.

    There is exactly one default list at any time once the system is
    initialized (FR-014, spec-mvp US 22); the bootstrap migration creates
    it and this service only moves WHICH list is default. Promoting a new
    list therefore un-sets the previous default in the same transaction, so
    a successful promotion never leaves the system without a default or
    with two. A partial unique index on ``is_default`` (where true)
    backstops this at the database level, so a concurrent promotion that
    would create a second default trips the index and is surfaced as a
    domain error.

    The promotion is recorded as one ``PRICE_LIST_DEFAULT_CHANGED`` audit
    row per affected list (the old default loses the flag, the promoted
    list gains it), all inside the same transaction as the update. If
    ``price_list`` is already default, promotion is a no-op and nothing is
    recorded.

    Promotion does not consume the active quota: it does not create a list,
    so the max-``MAX_ACTIVE_PRICELISTS`` rule is untouched by it. However,
    the default must always be active (the fallback must be usable for price
    resolution, FR-015), so an inactive list is rejected rather than silently
    reactivated - reactivation is explicit and quota-checked.

    Args:
        price_list: The list to promote to default.
        actor: The User performing the promotion (audit).

    Returns:
        The promoted PriceList (persisted as ``is_default=True``).

    Raises:
        CannotPromoteInactivePriceListError: If ``price_list`` is inactive.
    """
    if price_list.is_default:
        return price_list
    if not price_list.is_active:
        raise CannotPromoteInactivePriceListError()
    try:
        with transaction.atomic():
            # Capture the previous default's pk BEFORE un-setting it, so the
            # audit row below records the real pks even if a concurrent
            # promotion is in flight (the ORM ``update`` returns a count, not
            # the affected rows).
            old_default = PriceList.objects.filter(is_default=True).first()
            if old_default is not None and old_default.pk != price_list.pk:
                PriceList.objects.filter(is_default=True).exclude(
                    pk=price_list.pk
                ).update(is_default=False)
                log_action(
                    user=actor,
                    action=AuditLog.Action.PRICE_LIST_DEFAULT_CHANGED,
                    entity_type=PRICE_LIST_ENTITY_TYPE,
                    entity_id=old_default.pk,
                    field="is_default",
                    old_value=True,
                    new_value=False,
                )
            price_list.is_default = True
            price_list.save(update_fields=["is_default"])
            log_action(
                user=actor,
                action=AuditLog.Action.PRICE_LIST_DEFAULT_CHANGED,
                entity_type=PRICE_LIST_ENTITY_TYPE,
                entity_id=price_list.pk,
                field="is_default",
                old_value=False,
                new_value=True,
            )
    except IntegrityError:
        raise DuplicateDefaultPriceListError() from None
    return price_list


def deactivate_pricelist(
    price_list: PriceList,
    *,
    actor: User | None = None,
) -> PriceList:
    """Soft-deactivate a PriceList (its logical delete mechanism).

    Deactivation is the only supported way to "remove" a list: the row, its
    UUID, and its PriceListItems are preserved, so nothing a Sale references
    is ever lost. Two conditions are absolute blockers:

    - The default list can never be deactivated: it is the price-resolution
      fallback, so removing it directly would break FR-015. It stops being
      default only by being replaced through ``set_default_pricelist``.
    - A list that is assigned to one or more Clients cannot be deactivated:
      silently removing it would change those Clients' commercial
      conditions. The operator must reassign affected Clients first; the
      service never reassigns them automatically.

    Deactivating an already-inactive list is a no-op (the operation is
    idempotent), which also means a call on a default that somehow ended up
    inactive does not raise: it does not create any new violation. A real
    deactivation is recorded as a ``PRICE_LIST_DEACTIVATED`` audit row
    inside the same transaction.

    Args:
        price_list: The PriceList instance to deactivate.
        actor: The User performing the deactivation (audit).

    Returns:
        The deactivated PriceList (persisted as ``is_active=False``) or the
        instance unchanged if it was already inactive.

    Raises:
        CannotDeactivateDefaultPriceListError: If ``price_list`` is the
            current default.
        PriceListAssignedToClientsError: If ``price_list`` has Clients
            assigned; the message names the list and the affected count.
    """
    if not price_list.is_active:
        return price_list
    if price_list.is_default:
        raise CannotDeactivateDefaultPriceListError()
    with transaction.atomic():
        # Lock the list's row so a concurrent assign_client_pricelist cannot
        # land a Client onto it between the count below and the commit of the
        # deactivation (see assign_client_pricelist, which takes the same
        # lock). Under READ COMMITTED the count and the UPDATE otherwise read
        # different snapshots, allowing a Client to be assigned to a list
        # right as it flips inactive.
        locked: PriceList = PriceList.objects.select_for_update().get(pk=price_list.pk)
        if not locked.is_active:
            return price_list
        if locked.is_default:
            raise CannotDeactivateDefaultPriceListError()
        client_count = locked.clients.count()
        if client_count:
            raise PriceListAssignedToClientsError(locked.name, client_count)
        locked.is_active = False
        locked.save(update_fields=["is_active"])
        log_action(
            user=actor,
            action=AuditLog.Action.PRICE_LIST_DEACTIVATED,
            entity_type=PRICE_LIST_ENTITY_TYPE,
            entity_id=price_list.pk,
            field="is_active",
            old_value=True,
            new_value=False,
        )
    # Mutate the caller's object in place, the service's original contract:
    # a later call on the same object (e.g. activate_pricelist) must see the
    # persisted inactive state rather than a stale active flag.
    price_list.is_active = False
    return price_list


def activate_pricelist(
    price_list: PriceList,
    *,
    actor: User | None = None,
) -> PriceList:
    """Re-activate a previously deactivated PriceList.

    Deactivation is reversible so an Administrator can bring a list back.
    Reactivation never turns the list into the default implicitly - that
    role is changed exclusively through ``set_default_pricelist`` - and it
    respects the active quota: activating the Nth list when
    ``MAX_ACTIVE_PRICELISTS`` are already active is rejected, so no
    reactivation can ever push the active count over the ceiling. The
    check runs under the same advisory lock as creation, so a concurrent
    create + reactivate pair cannot both pass the count check.

    Activating an already-active list is a no-op (the operation is
    idempotent), so no audit row is emitted in that case. A real
    reactivation is recorded as a ``PRICE_LIST_ACTIVATED`` row inside the
    same transaction.

    Args:
        price_list: The PriceList instance to activate.
        actor: The User performing the reactivation (audit).

    Returns:
        The activated PriceList (persisted as ``is_active=True``) or the
        instance unchanged if it was already active.

    Raises:
        PriceListMaxActiveError: If ``MAX_ACTIVE_PRICELISTS`` lists are
            already active (the default list counts toward the quota).
    """
    if price_list.is_active:
        return price_list
    with transaction.atomic():
        _acquire_active_quota_lock()
        active_count = PriceList.objects.filter(is_active=True).count()
        if active_count >= MAX_ACTIVE_PRICELISTS:
            raise PriceListMaxActiveError(active_count, MAX_ACTIVE_PRICELISTS)
        price_list.is_active = True
        price_list.save(update_fields=["is_active"])
        log_action(
            user=actor,
            action=AuditLog.Action.PRICE_LIST_ACTIVATED,
            entity_type=PRICE_LIST_ENTITY_TYPE,
            entity_id=price_list.pk,
            field="is_active",
            old_value=False,
            new_value=True,
        )
    return price_list


def _acquire_active_quota_lock() -> None:
    """Acquire the transaction-scoped advisory lock guarding the active quota.

    The "at most ``MAX_ACTIVE_PRICELISTS`` active lists" ceiling cannot be
    expressed as a standard SQL constraint (PostgreSQL has no way to count
    rows inside a check), so it is enforced by serializing every operation
    that can bump the count: ``create_pricelist`` and ``activate_pricelist``.
    Without this mutual exclusion two concurrent calls could both observe
    four active lists and both insert, producing six.

    ``pg_advisory_xact_lock`` is the concurrency primitive: it blocks until
    the named lock is free and releases it automatically when the enclosing
    transaction commits or rolls back, so there is no lock leak and no need
    for a sentinel row (a ``SELECT ... FOR UPDATE`` on the current default
    would be racy while ``set_default_pricelist`` can move the default to a
    different row between transactions).

    This is raw SQL on purpose - the lock is not expressible through the
    Django ORM - and is PostgreSQL-specific, which the project mandates in
    every environment. Callers must run it inside a ``transaction.atomic()``
    block; its guarantee is scoped to that transaction.
    """
    with connection.cursor() as cursor:
        cursor.execute("SELECT pg_advisory_xact_lock(%s)", [_ACTIVE_QUOTA_LOCK_KEY])


def add_pricelist_item(
    price_list: PriceList,
    product: Product,
    price: Price,
    actor: User | None = None,
) -> PriceListItem:
    """Add a price entry for a Product within a PriceList.

    A Product may appear at most once per PriceList (CONTEXT.md -
    PriceListItem, BR-006), so duplicates are rejected up front with a
    domain error rather than surfacing a raw ``IntegrityError``. A
    concurrent insert that slips past the pre-check still trips the unique
    ``(price_list, product)`` constraint, which is caught and translated
    to the same domain error.

    The price must be a whole number of Colombian pesos (COP) at least
    ``MIN_PRICE`` (a project design decision, not specified in the PRD),
    enforced here for a friendly error and by a DB ``CheckConstraint`` as
    the final guard. The COP domain uses integer pesos only; fractional
    values are rejected rather than silently rounded or truncated.

    The new entry is recorded as a ``PRICE_CHANGED`` audit row inside the
    same transaction as the insert.

    Args:
        price_list: The list the entry belongs to.
        product: The product whose price is being set.
        price: The price as a whole number of COP, given either as an
            ``int`` or as an ``str`` representing a whole number (integer
            strings like ``"1250"`` and whole-value strings like
            ``"1250.00"`` are accepted). ``float`` and ``Decimal`` are
            intentionally not accepted - they could carry fractional values
            that would have to be rounded or truncated, which must never
            happen silently.
        actor: The User performing the edit (audit).

    Returns:
        The newly created, already-persisted PriceListItem.

    Raises:
        NonIntegerPriceError: If ``price`` is not a whole number (e.g. a
            fractional string like ``"50.50"``).
        PriceBelowMinimumError: If ``price`` is below ``MIN_PRICE``.
        DuplicatePriceListItemError: If ``product`` already has an entry in
            ``price_list`` (including a concurrent duplicate).
    """
    if PriceListItem.objects.filter(price_list=price_list, product=product).exists():
        raise DuplicatePriceListItemError(product.name, price_list.name)
    normalized = normalize_price(price)
    if normalized < MIN_PRICE:
        raise PriceBelowMinimumError(normalized, MIN_PRICE)
    item = PriceListItem(
        price_list=price_list,
        product=product,
        price=normalized,
    )
    try:
        with transaction.atomic():
            item.save()
            log_action(
                user=actor,
                action=AuditLog.Action.PRICE_CHANGED,
                entity_type=PRICE_LIST_ITEM_ENTITY_TYPE,
                entity_id=item.pk,
                field="price",
                old_value=None,
                new_value=item.price,
            )
    except IntegrityError:
        error = DuplicatePriceListItemError(product.name, price_list.name)
        raise error from None
    return item


def update_pricelist_item(
    item: PriceListItem,
    *,
    product: Product,
    price: Price,
    actor: User | None = None,
) -> PriceListItem:
    """Update a PriceListItem's product and/or price.

    Changing the product is a delete-then-create operation at the service
    level: the unique ``(price_list, product)`` constraint means the old
    row must be removed before the new one is inserted. Changing only the
    price is a simple in-place update.

    All business rules from ``add_pricelist_item`` apply: integer COP
    prices only, minimum ``MIN_PRICE``, and unique product per list. Every
    change is recorded as a ``PRICE_CHANGED`` audit row inside the same
    transaction: a price-only edit logs ``field="price"`` old->new; a
    product switch additionally logs ``field="product"`` (old product -> new
    product) against the surviving item.

    Args:
        item: The existing PriceListItem to update (already persisted).
        product: The new product (may be the same as the current one).
        price: The new price as a whole number of COP.
        actor: The User performing the edit (audit).

    Returns:
        The updated (or re-created) PriceListItem, already persisted.

    Raises:
        DuplicatePriceListItemError: If ``product`` already has an entry
            in the item's ``price_list`` (and it is not the item itself).
        NonIntegerPriceError: If ``price`` is not a whole number.
        PriceBelowMinimumError: If ``price`` is below ``MIN_PRICE``.
    """
    normalized = normalize_price(price)
    if normalized < MIN_PRICE:
        raise PriceBelowMinimumError(normalized, MIN_PRICE)
    if item.product_id == product.pk:
        if item.price == normalized:
            return item
        old_price = item.price
        with transaction.atomic():
            item.price = normalized
            item.save(update_fields=["price"])
            log_action(
                user=actor,
                action=AuditLog.Action.PRICE_CHANGED,
                entity_type=PRICE_LIST_ITEM_ENTITY_TYPE,
                entity_id=item.pk,
                field="price",
                old_value=old_price,
                new_value=normalized,
            )
        return item
    if (
        PriceListItem.objects.filter(price_list=item.price_list, product=product)
        .exclude(pk=item.pk)
        .exists()
    ):
        raise DuplicatePriceListItemError(product.name, item.price_list.name)
    old_product_id = item.product_id
    old_price = item.price
    new_item = PriceListItem(
        price_list=item.price_list,
        product=product,
        price=normalized,
    )
    try:
        with transaction.atomic():
            item.delete()
            new_item.save()
            log_action(
                user=actor,
                action=AuditLog.Action.PRICE_CHANGED,
                entity_type=PRICE_LIST_ITEM_ENTITY_TYPE,
                entity_id=new_item.pk,
                field="product",
                old_value=old_product_id,
                new_value=product.pk,
            )
            log_action(
                user=actor,
                action=AuditLog.Action.PRICE_CHANGED,
                entity_type=PRICE_LIST_ITEM_ENTITY_TYPE,
                entity_id=new_item.pk,
                field="price",
                old_value=old_price,
                new_value=normalized,
            )
    except IntegrityError:
        raise DuplicatePriceListItemError(product.name, item.price_list.name) from None
    return new_item


def remove_pricelist_item(
    item: PriceListItem,
    *,
    actor: User | None = None,
) -> None:
    """Remove a PriceListItem from its PriceList.

    This is a straightforward deletion of a single price entry. The
    removal is recorded as a ``PRICE_CHANGED`` audit row (old price
    -> removed) inside the same transaction as the delete, so the record
    is never lost even though the row being audited is gone.

    Args:
        item: The PriceListItem to remove (already persisted).
        actor: The User performing the removal (audit).
    """
    with transaction.atomic():
        # ``delete()`` nulls the instance's primary key, so the identity and the
        # price are captured first. An audit row that cannot name the item it
        # audited answers neither "who removed this price" nor "from which list",
        # which is the whole point of keeping the row after the item is gone
        # (found while ticket 05 wired the grid's removal to this service).
        entity_id = item.pk
        old_price = item.price
        item.delete()
        log_action(
            user=actor,
            action=AuditLog.Action.PRICE_CHANGED,
            entity_type=PRICE_LIST_ITEM_ENTITY_TYPE,
            entity_id=entity_id,
            field="price",
            old_value=old_price,
            new_value=None,
        )


def resolve_price(client: Client, product: Product) -> int:
    """Resolve the price a Product carries for a given Client at sale time.

    This is the single authority for the FR-015 price-resolution rule and
    the rule that drives the availability list in the sales flow: a Client's
    assigned PriceList is consulted first (BR-004); if the Product has no
    entry there, the default PriceList is the fallback; if neither list has
    the Product, the price is unresolvable and the Product must not be
    offered to that Client (BR-006 / US 30).

    Both lists are always active in practice - a Client cannot be assigned
    an inactive list and the default can never be deactivated - so no
    ``is_active`` filtering happens here: the lookup is a pure
    list-membership check.

    Args:
        client: The Client buying the Product. Its assigned PriceList is
            consulted first.
        product: The Product being sold.

    Returns:
        The price in whole Colombian pesos (COP) as an ``int``, taken from
        the Client's PriceList when present, else from the default list.

    Raises:
        UnresolvablePriceError: If the Product has no price in the Client's
            list and no price in the default list (or no default list
            exists at all - an edge case the bootstrap migration prevents
            in normal operation).
    """
    item = PriceListItem.objects.filter(
        price_list_id=client.price_list_id, product=product
    ).first()
    if item is not None:
        return item.price
    default_list = PriceList.objects.filter(is_default=True).first()
    if default_list is None:
        raise UnresolvablePriceError(product.name, client.display_name)
    item = PriceListItem.objects.filter(
        price_list_id=default_list.pk, product=product
    ).first()
    if item is None:
        raise UnresolvablePriceError(product.name, client.display_name)
    return item.price


def listing_for_client(
    client: Client,
    *,
    search: str = "",
) -> list[tuple[Product, int]]:
    """Return the sellable Products for a Client with their resolved prices.

    This is the single authority for the availability list shown in the
    Vendor sale flow (BR-006 / US 29-30): it returns every **active**
    Product that has a resolvable price for the Client (either in the
    Client's assigned PriceList or, as fallback, in the default list) paired
    with the price it carries. Products without a resolvable price are
    excluded, so the UI can never offer a Product the sale service would
    reject.

    Because both lists are loaded and merged here in a couple of queries,
    the caller gets a complete mapping without an N+1 ``resolve_price`` per
    Product.

    Args:
        client: The Client whose available Products are being listed. It
            must be active to be sellable (verified at confirmation time by
            ``register_sale``), but this function does not itself check
            ``is_active`` - that is the sale service's job.
        search: Optional case-insensitive substring to filter Product names
            by (the Vendor flow supports typing to find a Product).

    Returns:
        A list of ``(Product, price)`` pairs for every active, sellable
        Product, ordered by the Product's default ordering (name).
    """
    price_by_id = _resolved_prices_for_client(client)
    if not price_by_id:
        return []
    queryset = Product.objects.filter(id__in=price_by_id.keys(), is_active=True)
    if search.strip():
        queryset = queryset.filter(name__icontains=search.strip())
    return [(product, price_by_id[product.pk]) for product in queryset]


def resolved_prices_for_client(client: Client) -> dict[uuid.UUID, int]:
    """Return every Product's resolved price for ``client`` in one read.

    Screens and services that must judge several Products at once (the sale
    modification's per-line editability, for instance) need the same
    client-list-then-default-list rule as ``resolve_price`` but cannot afford
    two queries per line. This exposes the whole mapping that
    ``listing_for_client`` already builds, so the rule stays in one place and
    a batch caller pays a fixed cost instead of an N+1.

    The map includes Products whose commercial row is inactive; callers that
    care must check ``Product.is_active`` themselves. A Product absent from
    the map has no resolvable price (BR-006).

    Args:
        client: The Client whose list prices the Products.

    Returns:
        A mapping of Product id to price in whole COP.
    """
    return _resolved_prices_for_client(client)


def resolve_price_or_none(client: Client, product: Product) -> int | None:
    """Return the price ``product`` carries for ``client``, or None.

    A presentation-friendly variant of ``resolve_price``: instead of
    raising ``UnresolvablePriceError`` it returns None, so a view can
    decide "offer it at this price or not at all" without catching the
    domain exception itself. The rule is exactly the same - Client list
    first, default list as fallback (FR-015 / BR-006). ``None`` also
    covers an inactive Product, mirroring ``is_product_available_for_client``.

    Args:
        client: The Client buying the Product.
        product: The Product being vetted.

    Returns:
        The resolved price in whole COP, or None when the Product has no
        resolvable price for the Client (or is deactivated).
    """
    if not product.is_active:
        return None
    try:
        return resolve_price(client, product)
    except UnresolvablePriceError:
        return None


def is_product_available_for_client(
    client: Client,
    product: Product,
) -> bool:
    """Return whether ``product`` can be sold to ``client`` at a known price.

    Centralises the availability check the Vendor sale flow needs when a
    Vendor submits a Product to add to a sale (BR-006 / US 30): the Product
    must be active and have a resolvable price for the Client (either in the
    Client's assigned PriceList or, as fallback, in the default list). It
    lives in the pricing service so the view does not rebuild the price
    map or reason about the resolution rule itself.

    Args:
        client: The Client the Product would be sold to.
        product: The Product being vetted.

    Returns:
        True if active and price-resolvable; False otherwise.
    """
    if not product.is_active:
        return False
    return product.pk in _resolved_prices_for_client(client)


def _resolved_prices_for_client(client: Client) -> dict[uuid.UUID, int]:
    """Build a product-id to price map for a Client using list + fallback.

    Implemented as the FR-015 resolution rule over the whole catalog at once
    instead of one ``resolve_price`` call per Product, so the Vendor's
    screen can show availability and prices in a bounded number of queries.
    The Client's assigned list wins; the default list is the fallback;
    Products in neither list get no entry (unavailable).

    Args:
        client: The Client whose resolvable prices are being collected.

    Returns:
        A dict mapping product id (uuid.UUID) to resolved price (int, COP).
    """
    from apps.pricing.models import PriceList

    mapping: dict[uuid.UUID, int] = {}
    client_items = PriceListItem.objects.filter(
        price_list_id=client.price_list_id
    ).only("product_id", "price")
    for item in client_items:
        mapping[item.product_id] = item.price
    default_list = PriceList.objects.filter(is_default=True).first()
    if default_list is not None and default_list.pk != client.price_list_id:
        fallback_items = PriceListItem.objects.filter(
            price_list_id=default_list.pk
        ).only("product_id", "price")
        for item in fallback_items:
            mapping.setdefault(item.product_id, item.price)
    return mapping


def normalize_price(price: Price) -> int:
    """Normalise a submitted price to a whole number of Colombian pesos.

    Turns ``str`` input into an ``int`` (an ``int`` input is returned
    unchanged). A value is accepted only if it represents a whole number of
    pesos - an integer string like ``"1250"`` or ``"1250.00"`` - and
    rejected otherwise. ``Decimal`` and ``float`` instances are never
    accepted: they are out of the ``Price`` contract and could carry
    fractional cents that would otherwise have to be rounded or truncated.

    ``Decimal`` is used here only as the *check* that a string has no
    non-zero fraction (so nothing is ever silently rounded or truncated);
    it is not a supported price type, which remains ``int | str``.

    Args:
        price: An ``int`` or a ``str`` representing a whole number of pesos.

    Returns:
        The price as an ``int``.

    Raises:
        NonIntegerPriceError: If ``price`` is not a whole number (a
            fractional string such as ``"50.50"``, a ``float``, or a
            ``Decimal``).
    """
    if isinstance(price, str):
        try:
            value = Decimal(price.strip())
        except InvalidOperation:
            raise NonIntegerPriceError(price) from None
        whole = int(value)
        if value != whole:
            raise NonIntegerPriceError(price)
        return whole
    if isinstance(price, int):
        return price
    raise NonIntegerPriceError(price)
