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

Modification (``modify_sale``) edits quantities on existing SaleItems (their
unit_price stays frozen at registration value, BR-005) and adds new lines
priced with the current resolution rules; original items are never removed,
status moves to ``modified`` (ADR 0005). Cancellation (``cancel_sale``)
moves a Sale to ``cancelled``; both are read-only from then on. Ownership is
enforced here, not merely in the UI: a Vendor may only modify/cancel sales
they registered (BR-007), while an Administrator may act on any sale
(FR-021). Both operations lock the Sale row with ``SELECT ... FOR UPDATE``
so concurrent modification and cancellation serialize on the same row.
"""

from __future__ import annotations

from collections.abc import Callable
from decimal import Decimal
from typing import TypedDict

from django.db import IntegrityError, transaction
from django.utils import timezone

from apps.accounts.models import User
from apps.audit.models import AuditLog
from apps.audit.services import log_action
from apps.customers.models import Client
from apps.pricing.services import resolve_price
from apps.products.models import Product
from apps.sales.exceptions import (
    CannotModifyCancelledSaleError,
    CannotRemoveExistingSaleItemError,
    EmptySaleItemsError,
    InactiveClientError,
    InactiveProductForSaleError,
    InvalidQuantityError,
    ProductAlreadyInSaleError,
    SaleNotOwnedByVendorError,
)
from apps.sales.models import Receipt, ReceiptSequence, Sale, SaleItem

ADMINISTRATOR_GROUP_NAME = "Administrador"
SALE_ENTITY_TYPE = "sales.sale"


class SaleItemInput(TypedDict):
    """A single product line requested for a sale.

    ``product`` is the persisted Product instance; ``quantity`` is the
    number of units, a positive int. Prices are never part of the input -
    they are resolved inside ``register_sale`` and frozen (BR-005).
    """

    product: Product
    quantity: int


class SaleItemUpdate(TypedDict):
    """A single line of the target state of a modified Sale.

    Identifies either a persisted SaleItem (``item``) whose quantity is
    being edited - its ``unit_price`` stays frozen at registration value
    (BR-005) - or a Product being added anew (``product``), whose price is
    resolved at modification time. Exactly one of ``item``/``product`` is
    set (the other is ``None``); ``quantity`` is a positive int.
    """

    item: SaleItem | None
    product: Product | None
    quantity: int


def is_administrator(user: User) -> bool:
    """Return whether ``user`` holds administrator powers over sales.

    An Administrator - the superuser or a member of the ``Administrador``
    group - may modify or cancel any Sale regardless of which Vendor
    registered it (FR-021), while a regular Vendor is limited to their own
    sales (BR-007). The check is done against the effective roles so it
    keeps working after the permission-catalog ticket (12) later redefines
    roles on top of Django groups.

    Args:
        user: The acting User.

    Returns:
        True if the user is a superuser or belongs to the Administrator
        group; False otherwise.
    """
    if user.is_superuser:
        return True
    return user.groups.filter(name=ADMINISTRATOR_GROUP_NAME).exists()


def _validate_quantities(
    items: list[SaleItemInput] | list[SaleItemUpdate],
) -> None:
    """Reject empty item lists and non-positive integer quantities.

    Shared by ``register_sale`` and ``modify_sale``: a Sale without lines
    has no economic meaning, and a line quantity must be a positive whole
    number. Bool is rejected despite being an ``int`` subclass (it would
    otherwise slip through as the value 0/1).

    Args:
        items: The item entries whose ``quantity`` values are being checked.

    Raises:
        EmptySaleItemsError: If ``items`` is empty.
        InvalidQuantityError: If any entry's quantity is not a positive int.
    """
    if not items:
        raise EmptySaleItemsError()
    for entry in items:
        quantity = entry["quantity"]
        if type(quantity) is not int or quantity < 1:
            raise InvalidQuantityError(quantity)


def register_sale(
    *,
    actor: User,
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

    The ``actor`` parameter follows the service-layer convention for audit
    attribution: the acting Vendor is recorded as the AuditLog ``user`` and
    also becomes the ``vendor`` on the Sale (since a Sale must have a
    registering Vendor, BR-007).

    Args:
        actor: The Vendor registering the sale (also recorded as the Sale's vendor).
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
    _validate_quantities(items)

    with transaction.atomic():
        current_client = Client.objects.select_for_update().get(pk=client.pk)
        if not current_client.is_active:
            raise InactiveClientError(current_client.display_name)

        sale = Sale.objects.create(client=current_client, vendor=actor)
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
        log_action(
            user=actor,
            action=AuditLog.Action.SALE_REGISTERED,
            entity_type=SALE_ENTITY_TYPE,
            entity_id=sale.pk,
        )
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


def _enforce_ownership(sale: Sale, actor: User) -> None:
    """Raise unless ``actor`` may modify/cancel ``sale``.

    A Vendor may only modify or cancel Sales they registered (BR-007); an
    Administrator may act on any Sale (FR-021). The rule is enforced here,
    in the service, so a Vendor is denied at the service call - not merely
    because the UI happened to omit the action.

    Args:
        sale: The Sale being targeted.
        actor: The acting User.

    Raises:
        SaleNotOwnedByVendorError: If ``actor`` is neither the registering
            Vendor nor an Administrator.
    """
    if sale.vendor_id != actor.pk and not is_administrator(actor):
        raise SaleNotOwnedByVendorError(
            str(sale.pk),
            actor.get_full_name() or actor.email,
        )


def modify_sale(
    *,
    sale: Sale,
    actor: User,
    items: list[SaleItemUpdate],
) -> Sale:
    """Modify an existing Sale in place (mutable lifecycle, ADR 0005).

    The target state of the Sale is given as ``items``: every persisted
    SaleItem must be present (original items are preserved - only their
    quantity may change, frozen ``unit_price`` never recalculates, BR-005),
    and Products may be added anew. New lines are priced at modification
    time via ``resolve_price`` with the current rules, so they reflect the
    price list as it is now, not as it was at registration. A previously
    deactivated Product already in the Sale stays as historical content and
    cannot be removed; an inactive Product cannot be newly added.

    The operation locks the Sale row for update, so a concurrent cancel or
    second modification serializes on the same row instead of clobbering
    each other, and recomputes the total from the resulting lines. On a
    genuine change the status moves to ``modified``; submitting the identical
    state is a no-op that leaves the status untouched.

    The Receipt is not regenerated: it is the immutable snapshot of the
    registered Sale (ADR 0003) and is intentionally left as the original
    document.

    Args:
        sale: The persisted Sale being modified.
        actor: The User performing the modification.
        items: The target lines. Existing SaleItems use ``item``; new lines
            use ``product``. A Product may appear at most once per Sale, so
            a ``product`` that collides with an already-present line raises
            ``ProductAlreadyInSaleError``.

    Returns:
        The modified, refreshed Sale (``status`` is ``modified`` when a
        change was applied, unchanged otherwise).

    Raises:
        SaleNotOwnedByVendorError: If ``actor`` is not the registering
            Vendor and not an Administrator (BR-007 / FR-021).
        CannotModifyCancelledSaleError: If the Sale is already cancelled.
        CannotRemoveExistingSaleItemError: If the target omits an original
            SaleItem (only new lines may be removed).
        EmptySaleItemsError: If ``items`` is empty.
        InvalidQuantityError: If any item quantity is not a positive int.
        InactiveProductForSaleError: If a new line uses a deactivated
            Product.
        ProductAlreadyInSaleError: If a new ``product`` is already on the
            Sale.
        UnresolvablePriceError: If a new Product has no price for the
            Sale's Client (BR-006).
    """
    _enforce_ownership(sale, actor)
    _validate_quantities(items)

    with transaction.atomic():
        locked: Sale = Sale.objects.select_for_update().get(pk=sale.pk)
        if locked.status == Sale.Status.CANCELLED:
            raise CannotModifyCancelledSaleError()

        existing_items = {
            item.pk: item for item in locked.items.select_related("product").all()
        }
        existing_products = {item.product_id for item in existing_items.values()}
        target_item_pks = {
            entry["item"].pk for entry in items if entry["item"] is not None
        }
        removed = set(existing_items) - target_item_pks
        if removed:
            raise CannotRemoveExistingSaleItemError()

        changed = False
        new_total = Decimal("0")
        for entry in items:
            if entry["item"] is not None:
                item = existing_items[entry["item"].pk]
                quantity = entry["quantity"]
                if item.quantity != quantity:
                    old_quantity = item.quantity
                    item.quantity = quantity
                    item.subtotal = item.unit_price * quantity
                    item.save(update_fields=["quantity", "subtotal"])
                    changed = True
                    log_action(
                        user=actor,
                        action=AuditLog.Action.SALE_MODIFIED,
                        entity_type=SALE_ENTITY_TYPE,
                        entity_id=sale.pk,
                        field=f"item.{item.product_id}.quantity",
                        old_value=old_quantity,
                        new_value=quantity,
                    )
                new_total += item.subtotal
            else:
                product = entry["product"]
                assert product is not None
                if not product.is_active:
                    raise InactiveProductForSaleError(product.name)
                if product.pk in existing_products:
                    raise ProductAlreadyInSaleError(product.name)
                quantity = entry["quantity"]
                unit_price = resolve_price(locked.client, product)
                subtotal = Decimal(unit_price) * quantity
                new_total += subtotal
                _new_item: SaleItem = SaleItem.objects.create(
                    sale=locked,
                    product=product,
                    quantity=quantity,
                    unit_price=unit_price,
                    subtotal=subtotal,
                )
                changed = True
                log_action(
                    user=actor,
                    action=AuditLog.Action.SALE_MODIFIED,
                    entity_type=SALE_ENTITY_TYPE,
                    entity_id=sale.pk,
                    field=f"item.{product.pk}.quantity",
                    old_value=None,
                    new_value=quantity,
                )
                log_action(
                    user=actor,
                    action=AuditLog.Action.SALE_MODIFIED,
                    entity_type=SALE_ENTITY_TYPE,
                    entity_id=sale.pk,
                    field=f"item.{product.pk}.unit_price",
                    old_value=None,
                    new_value=unit_price,
                )

        if not changed:
            return locked

        locked.total = new_total
        locked.status = Sale.Status.MODIFIED
        locked.save(update_fields=["total", "status"])
    # Mutate the caller's object in place so callers holding the pre-lock
    # instance (e.g. a view's loaded model) observe the persisted state.
    sale.status = Sale.Status.MODIFIED
    sale.total = new_total
    return sale


def cancel_sale(*, sale: Sale, actor: User) -> Sale:
    """Cancel a Sale, moving it to the read-only ``cancelled`` state.

    A cancellation is a status change only: the Sale, its items, and its
    Receipt are never deleted (a cancelled Sale remains in history and its
    receipt number is never reused, ADR 0003). Cancelling an already
    cancelled Sale is a no-op (idempotent), so a double submit cannot raise.

    The Sale row is locked for update so a concurrent modification or second
    cancellation cannot race past this call.

    Args:
        sale: The persisted Sale being cancelled.
        actor: The User performing the cancellation.

    Returns:
        The cancelled Sale.

    Raises:
        SaleNotOwnedByVendorError: If ``actor`` is not the registering
            Vendor and not an Administrator (BR-007 / FR-021).
    """
    _enforce_ownership(sale, actor)

    with transaction.atomic():
        locked: Sale = Sale.objects.select_for_update().get(pk=sale.pk)
        if locked.status != Sale.Status.CANCELLED:
            previous_status = locked.status
            locked.status = Sale.Status.CANCELLED
            locked.save(update_fields=["status"])
            log_action(
                user=actor,
                action=AuditLog.Action.SALE_CANCELLED,
                entity_type=SALE_ENTITY_TYPE,
                entity_id=sale.pk,
                field="status",
                old_value=previous_status,
                new_value=Sale.Status.CANCELLED,
            )
    sale.status = Sale.Status.CANCELLED
    return sale
