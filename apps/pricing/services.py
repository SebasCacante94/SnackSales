"""Business logic for the pricing domain.

Services in this module handle price list management and the assignment of
product prices within lists. They enforce the business rules defined in
docs/PRD.md Section 8.

Price resolution (``resolve_price``) is deliberately a later ticket
(06) - this module exposes the list/item lifecycle services and the
PriceList activation lifecycle (``deactivate_pricelist``,
``activate_pricelist``, and the active quota) now. Audit integration
(``PRICE_LIST_CREATED``, ``PRICE_CHANGED``, ``PRICE_LIST_UPDATED``) is a
deliberate later ticket (11); the event catalog already defines these
values on ``AuditLog.Action`` but emitting records from this module is
not wired yet.
"""

from __future__ import annotations

from decimal import Decimal, InvalidOperation

from django.db import IntegrityError, connection, transaction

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

type Price = int | str


def create_pricelist(
    *,
    name: str,
    code: str = "",
    is_default: bool = False,
) -> PriceList:
    """Create and persist a new active PriceList.

    Args:
        name: Display name of the price list (required).
        code: Optional free-form price list code.
        is_default: Whether this list is the fallback default. Once the
            system is initialized a default always exists (it is created
            by the bootstrap migration), so requesting a new default here
            is rejected - the invariant is "exactly one default"
            (spec-mvp US 22, FR-014). Changing WHICH list is default is
            done explicitly via ``set_default_pricelist``.

    Returns:
        The newly created, already-persisted PriceList.

    Raises:
        PriceListNameRequiredError: If ``name`` is blank after stripping
            surrounding whitespace.
        PriceListMaxActiveError: If ``MAX_ACTIVE_PRICELISTS`` lists are
            already active (the default list counts toward this quota).
        DuplicateDefaultPriceListError: If ``is_default`` is True and another
            PriceList is already the default.
    """
    stripped_name = name.strip()
    if not stripped_name:
        raise PriceListNameRequiredError()
    price_list = PriceList(
        name=stripped_name,
        code=code.strip(),
        is_default=is_default,
        is_active=True,
    )
    if is_default:
        validate_no_other_default(price_list)
    try:
        with transaction.atomic():
            _acquire_active_quota_lock()
            active_count = PriceList.objects.filter(is_active=True).count()
            if active_count >= MAX_ACTIVE_PRICELISTS:
                raise PriceListMaxActiveError(active_count, MAX_ACTIVE_PRICELISTS)
            price_list.save()
    except IntegrityError:
        if is_default:
            raise DuplicateDefaultPriceListError() from None
        raise
    return price_list


def update_pricelist(
    price_list: PriceList,
    *,
    name: str,
    code: str,
) -> PriceList:
    """Update a PriceList's display fields through the service.

    Editing a PriceList has no business rules beyond the non-blank name
    invariant shared with creation. Nevertheless, AGENTS.md section 3
    requires admin writes for ``PriceList`` to route through a service
    (future audit wiring such as ``PRICE_LIST_UPDATED`` lives here, not in
    the admin), and this function is that seam; it is not a bare wrapper
    around ``save()`` because it also enforces the name rule.

    The default flag is intentionally never changed here: switching WHICH
    list is default is exclusive to ``set_default_pricelist``, so this
    function never risks producing zero or two defaults.

    Args:
        price_list: The PriceList instance to update (already persisted).
        name: The new display name.
        code: The new free-form code.

    Returns:
        The updated, already-persisted PriceList.

    Raises:
        PriceListNameRequiredError: If ``name`` is blank after stripping
            surrounding whitespace.
    """
    stripped_name = name.strip()
    if not stripped_name:
        raise PriceListNameRequiredError()
    price_list.name = stripped_name
    price_list.code = code.strip()
    price_list.save(update_fields=["name", "code"])
    return price_list


def set_default_pricelist(price_list: PriceList) -> PriceList:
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

    Promotion does not consume the active quota: it does not create a list,
    so the max-``MAX_ACTIVE_PRICELISTS`` rule is untouched by it. However,
    the default must always be active (the fallback must be usable for price
    resolution, FR-015), so an inactive list is rejected rather than silently
    reactivated - reactivation is explicit and quota-checked.

    Args:
        price_list: The list to promote to default.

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
            PriceList.objects.filter(is_default=True).exclude(pk=price_list.pk).update(
                is_default=False
            )
            price_list.is_default = True
            price_list.save(update_fields=["is_default"])
    except IntegrityError:
        raise DuplicateDefaultPriceListError() from None
    return price_list


def deactivate_pricelist(price_list: PriceList) -> PriceList:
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
    inactive does not raise: it does not create any new violation.

    Args:
        price_list: The PriceList instance to deactivate.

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
    client_count = price_list.clients.count()
    if client_count:
        raise PriceListAssignedToClientsError(price_list.name, client_count)
    price_list.is_active = False
    price_list.save(update_fields=["is_active"])
    return price_list


def activate_pricelist(price_list: PriceList) -> PriceList:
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
    idempotent).

    Args:
        price_list: The PriceList instance to activate.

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
    except IntegrityError:
        error = DuplicatePriceListItemError(product.name, price_list.name)
        raise error from None
    return item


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


def validate_no_other_default(price_list: PriceList) -> None:
    """Validate that no other PriceList is marked as default.

    This is the pre-check used when creating a list as the default; it
    enforces the "at most one" half of the "exactly one default list"
    invariant (spec-mvp US 22). A partial unique index on the model backs
    this up at the database level, so this check is a friendly fast path
    rather than the final authority.

    Args:
        price_list: The PriceList instance to validate (assumed to be on
            the verge of becoming default).

    Raises:
        DuplicateDefaultPriceListError: If another PriceList is already
            the default.
    """
    if not price_list.is_default:
        return
    existing = PriceList.objects.filter(is_default=True)
    if price_list.pk:
        existing = existing.exclude(pk=price_list.pk)
    if existing.exists():
        raise DuplicateDefaultPriceListError()
