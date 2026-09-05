"""Application services for the sales domain.

Use cases for sale registration, modification, cancellation, and receipt
generation live here. Services enforce business rules from docs/PRD.md and
never import HTTP-layer code.

The registration use case (``register_sale``) is the canonical atomic
multi-model write of the system (ADR 0003): confirming a Sale creates the
Sale, its SaleItems (unit prices frozen at confirmation time, BR-005), and
the Receipt - all in one transaction. The Receipt number is consumed from a
per-year ``ReceiptSequence`` row under ``SELECT ... FOR UPDATE``, so
concurrent registrations never produce duplicate or out-of-order numbers
even though they are merged server-side.

Modification and cancellation (``modify_sale``/``cancel_sale``, ownership
enforcement, read-only cancelled sales) are split into ticket 09 and are
deliberately not implemented here.
"""

from __future__ import annotations

from collections.abc import Callable
from decimal import Decimal
from typing import TypedDict

from django.db import IntegrityError, transaction
from django.utils import timezone

from apps.accounts.models import User
from apps.customers.models import Client
from apps.pricing.services import resolve_price
from apps.products.models import Product
from apps.sales.exceptions import (
    EmptySaleItemsError,
    InactiveClientError,
    InvalidQuantityError,
)
from apps.sales.models import Receipt, ReceiptSequence, Sale, SaleItem


class SaleItemInput(TypedDict):
    """A single product line requested for a sale.

    ``product`` is the persisted Product instance; ``quantity`` is the
    number of units, a positive int. Prices are never part of the input -
    they are resolved inside ``register_sale`` and frozen (BR-005).
    """

    product: Product
    quantity: int


def register_sale(
    *,
    vendor: User,
    client: Client,
    items: list[SaleItemInput],
    render_snapshot: Callable[..., str] | None = None,
) -> Sale:
    """Register a confirmed Sale with its items and Receipt atomically.

    A Sale is always paid immediately and confirmed in the same step (no
    draft stage, BR-001), always tied to a Client, and its unit prices are
    resolved at confirmation time via ``resolve_price`` and frozen on the
    SaleItem (FR-018/BR-004/BR-005). The Receipt - including its sequential
    YYYY-NNNNN number - is generated in the same transaction (FR-019,
    ADR 0003), so a failure anywhere rolls everything back and never burns
    a receipt number.

    The Client is re-validated as active here, at confirmation time, not
    just at selection time; the read locks the row so a concurrent
    deactivation cannot slip between the check and the sale commit.

    The rendered receipt HTML is a Presentation-layer concern (services
    never render templates), so the caller supplies ``render_snapshot``: a
    callable that receives the persisted ``Sale`` instance and returns the
    rendered HTML string.  The callable is invoked inside the same
    transaction; if it raises, the entire operation rolls back - Sale,
    SaleItems, Receipt, and receipt sequence number.

    Args:
        vendor: The User registering the sale.
        client: The Client receiving the sale (must be active).
        items: The requested product lines. A Product may appear at most
            once per Sale (DB ``unique_sale_product``); a duplicate raises
            ``IntegrityError``.
        render_snapshot: A callable ``(sale: Sale) -> str`` that renders
            the Receipt HTML snapshot.  Called inside the atomic block after
            the Receipt is created.  If ``None``, the Receipt is created
            with an empty ``html_content`` (legacy fallback).

    Returns:
        The newly created, already-persisted Sale (with items and receipt).

    Raises:
        EmptySaleItemsError: If ``items`` is empty.
        InvalidQuantityError: If any item quantity is not a positive int.
        InactiveClientError: If ``client`` is deactivated at confirmation
            time.
        UnresolvablePriceError: If any product has no price in the Client's
            list or the default list (BR-006).
        IntegrityError: If a product appears more than once in ``items``.
    """
    if not items:
        raise EmptySaleItemsError()
    for entry in items:
        quantity = entry["quantity"]
        if type(quantity) is not int or quantity < 1:
            raise InvalidQuantityError(quantity)

    with transaction.atomic():
        current_client = Client.objects.select_for_update().get(pk=client.pk)
        if not current_client.is_active:
            raise InactiveClientError(current_client.display_name)

        sale = Sale.objects.create(client=current_client, vendor=vendor)
        total = Decimal("0")
        for entry in items:
            product = entry["product"]
            quantity = entry["quantity"]
            unit_price = resolve_price(current_client, product)
            subtotal = Decimal(unit_price) * quantity
            total += subtotal
            SaleItem.objects.create(
                sale=sale,
                product=product,
                quantity=quantity,
                unit_price=unit_price,
                subtotal=subtotal,
            )
        sale.total = total
        sale.save(update_fields=["total"])

        year = timezone.localtime(sale.created_at).year
        number = _next_receipt_number(year)
        receipt = Receipt.objects.create(
            sale=sale,
            number=number,
            html_content="",
        )
        if render_snapshot is not None:
            receipt.html_content = render_snapshot(sale)
            receipt.save(update_fields=["html_content"])
    return sale


def _lock_and_consume(year: int) -> ReceiptSequence:
    """Lock the year's sequence row and consume one number on it.

    Args:
        year: The calendar year (in the configured local timezone).

    Returns:
        The locked sequence, incremented by one (not yet saved).

    Raises:
        ReceiptSequence.DoesNotExist: If no row exists for the year yet.
    """
    sequence = ReceiptSequence.objects.select_for_update().get(year=year)
    sequence.last_number += 1
    return sequence


def _next_receipt_number(year: int) -> str:
    """Consume and return the next receipt number for ``year`` as YYYY-NNNNN.

    One ``ReceiptSequence`` row exists per calendar year; the row is locked
    with ``SELECT ... FOR UPDATE`` and incremented inside the enclosing
    transaction (ADR 0003). Because the lock is held until the outer
    transaction commits, concurrent registrations serialize on the row and
    every number is consumed exactly once, in order - matching how the
    Receipt is created in the same transaction (a rollback also rolls back
    the increment, so no number is ever burned).

    Args:
        year: The calendar year (in the configured local timezone).

    Returns:
        The formatted number, e.g. ``"2026-00042"``.
    """
    with transaction.atomic():
        try:
            sequence = _lock_and_consume(year)
        except ReceiptSequence.DoesNotExist:
            try:
                with transaction.atomic():
                    sequence = ReceiptSequence.objects.create(year=year, last_number=1)
            except IntegrityError:
                # A concurrent registration created the year's row first;
                # lock it and consume the next number on top of theirs.
                sequence = _lock_and_consume(year)
        sequence.save(update_fields=["last_number"])
        return f"{year:04d}-{sequence.last_number:05d}"
