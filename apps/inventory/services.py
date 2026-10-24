"""Business logic for the inventory domain (ADR 0016).

This module owns the stock-control lifecycle: ``activate_stock_control``
opens a control generation with a physical count, ``deactivate_stock_control``
freezes it, and ``is_control_active`` is the read seam the sale services
consult to decide whether a Product's lines move stock at all (BR-028).
Later inventory operations (physical entries, losses, corrections,
returns, counting and reconciliation) extend this module; every one of
them follows the same three disciplines:

1. **The ledger is written once, never edited.** A physical change is a
   new ``StockMovement`` row; the balance moves with it inside the same
   transaction, so ``quantity == SUM(delta)`` holds after every
   operation.
2. **Manual writes are permission-gated here, not by hiding anything.**
   Every service entry point requires the matching ``inventory.*``
   catalog codename through ``_require_inventory_permission`` (BR-033),
   so a direct invocation is denied exactly as a future screen would be.
   The exception - deliberately - will be sale-derived movements, which
   ride on the sale permissions and never reach these guards.
3. **Every auditable act emits its semantic action in the same
   transaction as the movement or state change**, with the actor, the
   Product and the before/after values. Stock audit rows anchor on the
   Product (``entity_type="products.product"``, the identifier
   ``apps.products.services.PRODUCT_ENTITY_TYPE`` defines), because the
   Product is the domain anchor the business asks about and the audit
   index makes "history of this Product" a single filter; the field
   names carry the specifics (``stock_control_active`` for the control
   lifecycle). The movement rows themselves carry the Product, the
   generation and the resulting balance.

Concurrency note: all movement writers take the Product's ``StockLevel``
row lock first, per the global lock order (Client -> Sale -> StockLevel
by ascending Product -> ReceiptSequence, ADR 0016); the per-product
``seq`` is therefore computed under that lock and cannot fork. The
one case a lock cannot cover - two concurrent *first* activations, where
no row exists to lock yet - is resolved by the one-to-one uniqueness on
``(product)``, whose ``IntegrityError`` is translated to the same domain
error a sequential double activation raises.
"""

from __future__ import annotations

from django.db import IntegrityError, transaction
from django.db.models import Max

from apps.accounts.models import User
from apps.accounts.permissions import has_permission
from apps.audit.models import AuditLog
from apps.audit.services import log_action
from apps.inventory.exceptions import (
    InvalidStockCountError,
    InventoryPermissionDeniedError,
    StockControlAlreadyActiveError,
)
from apps.inventory.models import StockLevel, StockMovement
from apps.products.models import Product
from apps.products.services import PRODUCT_ENTITY_TYPE

#: Catalog codenames the manual stock operations require. Activation and
#: deactivation manage the control itself (``inventory.configure``);
#: entries, losses, corrections and counting adjust the balance
#: (``inventory.adjust``, landed by the manual-operations ticket).
INVENTORY_CONFIGURE_CODENAME = "inventory.configure"

#: The audit field describing the control lifecycle on a Product's timeline,
#: distinct from the Product's own ``is_active`` field.
STOCK_CONTROL_FIELD = "stock_control_active"


def _require_inventory_permission(actor: User | None, codename: str) -> None:
    """Raise unless ``actor`` effectively holds an inventory codename.

    Manual inventory writes are Administrator-only (ADR 0016, BR-033) and
    the enforcement lives here, in the service, so bypassing a future
    screen changes nothing. ``None`` is never an authorized actor: a
    manual stock change is a human act, always attributable.

    Args:
        actor: The acting User, or None for an anonymous call.
        codename: The catalog codename the operation requires.

    Raises:
        InventoryPermissionDeniedError: If ``actor`` is None, inactive or
            does not effectively hold ``codename``.
    """
    if actor is None or not has_permission(actor, codename):
        raise InventoryPermissionDeniedError(codename)


def _validate_count(count: int) -> None:
    """Reject a physical count that is not a whole, non-negative unit count.

    Args:
        count: The submitted count.

    Raises:
        InvalidStockCountError: If ``count`` is negative, fractional or not
            an ``int`` at all (``bool`` is rejected despite being an
            ``int`` subclass, matching the sale-quantity rule).
    """
    if type(count) is not int or count < 0:
        raise InvalidStockCountError(count)


def _next_seq(product: Product) -> int:
    """Return the next per-product ledger sequence, computed under the lock.

    Callers must hold the Product's ``StockLevel`` row lock (the global
    lock order, ADR 0016), which serializes every movement writer for
    that Product so the sequence cannot fork.

    Args:
        product: The Product whose ledger is being appended to.

    Returns:
        One past the highest existing ``seq`` for the Product, or 1.
    """
    last = StockMovement.objects.filter(product=product).aggregate(last=Max("seq"))[
        "last"
    ]
    return (last or 0) + 1


def activate_stock_control(
    product: Product, *, count: int, actor: User | None = None
) -> StockLevel:
    """Open (or reopen) stock control for a Product with a physical count.

    The activation creates the Product's ``StockLevel`` (or reuses the
    frozen one), sets the balance to the counted units and records the
    bridging ``initial`` movement whose delta is ``count - frozen
    balance`` - so even a reactivation reconciles through the ledger
    instead of overwriting a column (BR-028). A first activation bridges
    from zero. The ``StockLevel`` and every historical movement survive
    deactivation untouched: generations close, they never disappear.

    The whole act - balance, movement and the ``STOCK_CONTROL_ACTIVATED``
    audit row - commits or rolls back together.

    Args:
        product: The Product whose control is being activated.
        count: The physical count in whole units, never negative.
        actor: The Administrator performing the activation (audit and
            permission).

    Returns:
        The persisted, active ``StockLevel``.

    Raises:
        InventoryPermissionDeniedError: If ``actor`` is None or does not
            hold ``inventory.configure``.
        InvalidStockCountError: If ``count`` is not a whole,
            non-negative number of units.
        StockControlAlreadyActiveError: If control is already active -
            activation never silently replaces a live balance (a recount
            is a counting operation, not an activation), and a concurrent
            first activation that trips the one-to-one uniqueness is
            surfaced as this same error.
    """
    _require_inventory_permission(actor, INVENTORY_CONFIGURE_CODENAME)
    _validate_count(count)
    with transaction.atomic():
        # Lock the balance row so a concurrent reactivation or movement
        # writer cannot interleave between the state read and the commit
        # (the global lock order puts StockLevel here, after Sale).
        existing = (
            StockLevel.objects.select_for_update().filter(product=product).first()
        )
        if existing is not None:
            if existing.is_active:
                raise StockControlAlreadyActiveError(product.name)
            frozen_balance = existing.quantity
            generation = existing.control_generation + 1
            existing.quantity = count
            existing.control_generation = generation
            existing.is_active = True
            existing.save(update_fields=["quantity", "control_generation", "is_active"])
            level = existing
        else:
            frozen_balance = 0
            generation = 1
            # No row exists to lock, so a concurrent first activation is
            # resolved by the one-to-one uniqueness instead.
            try:
                with transaction.atomic():
                    level = StockLevel.objects.create(
                        product=product,
                        quantity=count,
                        control_generation=generation,
                        is_active=True,
                    )
            except IntegrityError:
                raise StockControlAlreadyActiveError(product.name) from None
        StockMovement.objects.create(
            product=product,
            kind=StockMovement.Kind.INITIAL,
            delta=count - frozen_balance,
            balance_after=count,
            seq=_next_seq(product),
            control_generation=generation,
            actor=actor,
        )
        log_action(
            user=actor,
            action=AuditLog.Action.STOCK_CONTROL_ACTIVATED,
            entity_type=PRODUCT_ENTITY_TYPE,
            entity_id=product.pk,
            field=STOCK_CONTROL_FIELD,
            old_value=False,
            new_value=True,
        )
    return level


def deactivate_stock_control(
    product: Product, *, actor: User | None = None
) -> StockLevel | None:
    """Freeze a Product's stock control without deleting anything.

    Deactivation stops all movement writing for the Product: the balance
    is frozen at its current value and sales of the Product generate no
    movements at all until a reactivation opens a new generation
    (BR-028). The ``StockLevel`` row and the whole movement history
    survive - history is never rewritten after the fact.

    The operation is idempotent, following the deactivation conventions
    of the other lifecycle services: deactivating an already-frozen
    control, or one that was never activated, writes nothing and emits no
    audit row.

    Args:
        product: The Product whose control is being deactivated.
        actor: The Administrator performing the deactivation (audit and
            permission).

    Returns:
        The frozen ``StockLevel``, or None when control was never
        activated (nothing to freeze).

    Raises:
        InventoryPermissionDeniedError: If ``actor`` is None or does not
            hold ``inventory.configure``.
    """
    _require_inventory_permission(actor, INVENTORY_CONFIGURE_CODENAME)
    with transaction.atomic():
        level = StockLevel.objects.select_for_update().filter(product=product).first()
        if level is None or not level.is_active:
            return level
        level.is_active = False
        level.save(update_fields=["is_active"])
        log_action(
            user=actor,
            action=AuditLog.Action.STOCK_CONTROL_DEACTIVATED,
            entity_type=PRODUCT_ENTITY_TYPE,
            entity_id=product.pk,
            field=STOCK_CONTROL_FIELD,
            old_value=True,
            new_value=False,
        )
    return level


def is_control_active(product: Product) -> bool:
    """Return whether a Product's stock control is currently active.

    The read seam the sale services consult before writing stock: a
    Product whose control is inactive (or was never activated) generates
    no movements at all, and the gap is deliberate - the system never
    invents history for merchandise nobody was counting (BR-028). A
    Vendor-facing availability display may also read it: it is
    informational, and the server re-validates at confirmation (BR-033).

    Args:
        product: The Product being consulted.

    Returns:
        True when an active ``StockLevel`` exists; False otherwise.
    """
    return StockLevel.objects.filter(product=product, is_active=True).exists()
