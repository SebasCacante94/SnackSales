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

from decimal import Decimal

from django.db import transaction

from apps.pricing.exceptions import (
    DuplicateDefaultPriceListError,
    DuplicatePriceListItemError,
    PriceListNameRequiredError,
)
from apps.pricing.models import PriceList, PriceListItem
from apps.products.models import Product

type Price = Decimal | str | int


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
        is_default: Whether this list is the fallback default. Only one
            list in the system may be the default at a time.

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
        validate_single_default(price_list)
    price_list.save()
    return price_list


def set_default_pricelist(price_list: PriceList) -> PriceList:
    """Promote a PriceList to the default (fallback) list.

    There is exactly one default list at any time (FR-014). Promoting a
    new list therefore un-sets the previous default in the same
    transaction, so the invariant holds even during concurrent or
    multi-step access.

    Args:
        price_list: The list to promote to default.

    Returns:
        The promoted PriceList (persisted as ``is_default=True``).
    """
    if price_list.is_default:
        return price_list
    with transaction.atomic():
        PriceList.objects.filter(is_default=True).exclude(pk=price_list.pk).update(
            is_default=False
        )
        price_list.is_default = True
        price_list.save(update_fields=["is_default"])
    return price_list


def add_pricelist_item(
    price_list: PriceList,
    product: Product,
    price: Price,
) -> PriceListItem:
    """Add a price entry for a Product within a PriceList.

    A Product may appear at most once per PriceList (CONTEXT.md -
    PriceListItem, BR-006), so duplicates are rejected up front with a
    domain error rather than surfacing a raw ``IntegrityError``.

    Args:
        price_list: The list the entry belongs to.
        product: The product whose price is being set.
        price: The price for this product in this list, as a Decimal,
            numeric string, or int.

    Returns:
        The newly created, already-persisted PriceListItem.

    Raises:
        DuplicatePriceListItemError: If ``product`` already has an entry in
            ``price_list``.
    """
    if PriceListItem.objects.filter(price_list=price_list, product=product).exists():
        raise DuplicatePriceListItemError(product.name, price_list.name)
    item = PriceListItem(
        price_list=price_list,
        product=product,
        price=Decimal(price),
    )
    item.save()
    return item


def validate_single_default(price_list: PriceList) -> None:
    """Validate that at most one PriceList is marked as default.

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
