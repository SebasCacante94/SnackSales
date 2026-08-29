"""Business logic for the pricing domain.

Services in this module handle price list management and the assignment of
product prices within lists. They enforce the business rules defined in
docs/PRD.md Section 8.

Price resolution (``resolve_price``) is deliberately a later ticket
(06) - this module exposes only the list/item lifecycle services now.
Audit integration (``PRICE_LIST_CREATED``, ``PRICE_CHANGED``,
``PRICE_LIST_UPDATED``) is a deliberate later ticket (11); the event catalog
already defines these values on ``AuditLog.Action`` but emitting records
from this module is not wired yet.
"""

from __future__ import annotations

from decimal import Decimal, InvalidOperation

from django.db import IntegrityError, transaction

from apps.pricing.exceptions import (
    DuplicateDefaultPriceListError,
    DuplicatePriceListItemError,
    NonIntegerPriceError,
    PriceBelowMinimumError,
    PriceListNameRequiredError,
)
from apps.pricing.models import MIN_PRICE, PriceList, PriceListItem
from apps.products.models import Product

type Price = int | str


def create_pricelist(
    *,
    name: str,
    code: str = "",
    is_default: bool = False,
) -> PriceList:
    """Create and persist a new PriceList.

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
    )
    if is_default:
        validate_no_other_default(price_list)
    try:
        with transaction.atomic():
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

    Args:
        price_list: The list to promote to default.

    Returns:
        The promoted PriceList (persisted as ``is_default=True``).
    """
    if price_list.is_default:
        return price_list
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
