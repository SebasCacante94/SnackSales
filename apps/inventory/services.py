"""Business logic for the inventory domain (ADR 0016).

This module owns the stock-control lifecycle: ``activate_stock_control``
opens a control generation with a physical count, ``deactivate_stock_control``
freezes it, and ``is_control_active`` is the read seam the sale services
consult to decide whether a Product's lines move stock at all (BR-028).
The manual physical operations - ``register_entry``, ``register_loss``
and ``register_correction`` - live here, and so do the two sale-derived
writers (``deduct_stock_for_sale`` for a registration,
``adjust_stock_for_sale_modification`` for the physical deltas an edit
implies), the current-generation physical return (``record_sale_return``,
capped by ``pending_deduction``) and the counting door (``register_count``
individually, ``register_batch_counts`` coordinating a shelf walk);
reconciliation extends this module later, and every one of them follows
the same three disciplines:

1. **The ledger is written once, never edited.** A physical change is a
   new ``StockMovement`` row; the balance moves with it inside the same
   transaction, so ``quantity == SUM(delta)`` holds after every
   operation.
2. **Manual writes are permission-gated here, not by hiding anything.**
   Every service entry point requires the matching ``inventory.*``
   catalog codename through ``_require_inventory_permission`` (BR-033),
   so a direct invocation is denied exactly as a future screen would be.
   The exception - deliberately - is the sale-derived pair, which
   rides on the sale permissions and never reaches these guards.
3. **Every auditable act emits its semantic action in the same
   transaction as the movement or state change**, with the actor, the
   Product and the before/after values. Stock audit rows anchor on the
   Product (``entity_type="products.product"``, the identifier
   ``apps.products.services.PRODUCT_ENTITY_TYPE`` defines), because the
   Product is the domain anchor the business asks about and the audit
   index makes "history of this Product" a single filter; the field
   names carry the specifics (``stock_control_active`` for the control
   lifecycle, ``stock_quantity`` for a movement's before/after balance).
   The movement rows themselves carry the Product, the generation and
   the resulting balance.

``register_entry`` is the one door for physical entries and it takes
either origin: ``general`` for a plain arrival of merchandise, and
``sale_return`` for merchandise coming back against the Sale it was sold
from - the second one carrying the Sale reference and a mandatory note,
and judged against the not-yet-reentered quantity before it may write.

A sale return rides the same three disciplines and adds the two that are
its own. First, the cap: it may only consume the Sale's **pending
deduction** (BR-030), computed by ``pending_deduction`` as the negated
sum of that Sale's ``sale``/``sale_modification``/``sale_return`` deltas
in the current control generation only - scoped *by name*
(``PENDING_DEDUCTION_KINDS``), so a ``receipt`` row carrying a ``sale``
commercial reference can never leak into the arithmetic. Second, the
generation boundary (BR-031): merchandise a Sale deducted under a
*closed* generation has nothing to return here, and the service refuses
with ``PriorGenerationReturnError`` rather than pretending otherwise -
that merchandise re-enters stock through the ``sale_return`` origin of
``register_entry``, never as a ``sale_return`` of its own. Because the
ADR fixes exactly six stock audit actions and none of them is a
dedicated "return registered" one, the movement's own ``kind`` is what
distinguishes a return from any other stock increase, and the audit row
is emitted as ``STOCK_ENTRY_REGISTERED`` - physically a return *is*
merchandise entering the warehouse, and the ledger row the audit
describes carries the ``sale`` reference.

Counting is the third physical door (FR-039 / BR-032). A recount sets
the balance to the counted units through a ``count_adjustment`` movement
whose delta carries the physical sign - zero included, because "counted
and it matched" is evidence. Given an ``operation_id`` it is idempotent
per Product through the ``(operation_id, product)`` uniqueness: a replay
whose recorded content still matches is reported as ``already_applied``,
one that would record something different - a different count, note or
actor - is a ``conflict``, and the movement already on the ledger is
never rewritten. The semantics are identical whether the duplicate was
found by the pre-read or by the uniqueness constraint itself (SQLSTATE
23505 on exactly that constraint, never on any other integrity error), so
a concurrent replay resolves the same way a sequential one does.
``register_batch_counts`` is that same count repeated over a shelf walk:
one transaction per Product, all rows tagged with one shared operation
id, and every submitted row returns exactly one of BR-032's four
categories - ``applied``, ``already_applied``, ``conflict`` or ``error``
- so a Product that refuses the recount never discards the rows that
counted correctly.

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

import uuid
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass

from django.db import IntegrityError, OperationalError, connection, transaction
from django.db.models import Max, QuerySet, Sum

from apps.accounts.models import User
from apps.accounts.permissions import has_permission
from apps.audit.models import AuditLog
from apps.audit.services import log_action
from apps.inventory.exceptions import (
    EntryDeductionNotFoundError,
    EntryExceedsReentryQuotaError,
    EntryNoteRequiredError,
    EntrySaleNotFoundError,
    EntrySaleReferenceNotAllowedError,
    EntrySaleReferenceRequiredError,
    InsufficientStockError,
    InvalidEntryOriginError,
    InvalidStockCountError,
    InvalidStockDeltaError,
    InvalidStockQuantityError,
    InventoryPermissionDeniedError,
    PriorGenerationReturnError,
    SaleReturnExceedsPendingError,
    StockBalanceWouldGoNegativeError,
    StockContentionError,
    StockControlAlreadyActiveError,
    StockControlInactiveError,
    StockShortfall,
)
from apps.inventory.models import (
    PENDING_DEDUCTION_KINDS,
    UNIQUE_OPERATION_PRODUCT_CONSTRAINT,
    CountOutcome,
    EntryOrigin,
    StockLevel,
    StockMovement,
    StockMovementKind,
)
from apps.products.models import Product
from apps.products.services import PRODUCT_ENTITY_TYPE
from apps.sales.models import Sale
from core.exceptions import SnackSalesError

#: Catalog codenames the manual stock operations require. Activation and
#: deactivation manage the control itself (``inventory.configure``);
#: entries, losses, corrections and counting adjust the balance
#: (``inventory.adjust``).
INVENTORY_CONFIGURE_CODENAME = "inventory.configure"
INVENTORY_ADJUST_CODENAME = "inventory.adjust"

#: PostgreSQL lock timeout applied *only* around the stock locks the sale
#: services take (ADR 0016). It is set immediately before locking the
#: ``StockLevel`` rows and reset right after, so the enclosing sale
#: transaction's later ``ReceiptSequence`` lock - which legitimately
#: serializes concurrent registrations and may wait longer - is never
#: subject to this short ceiling.
STOCK_LOCK_TIMEOUT = "5s"

#: The two PostgreSQL SQLSTATEs that mean "a lock could not be taken" or
#: "two transactions deadlocked" (``55P03`` lock_not_available, ``40P01``
#: deadlock_detected). These are the *only* codes translated to the
#: retryable ``StockContentionError`` (ADR 0016): translating anything
#: else would launder a genuine database bug into a "try again" that
#: cannot succeed.
CONTENTION_SQLSTATES = frozenset({"55P03", "40P01"})

#: PostgreSQL SQLSTATE for a unique-constraint violation. The counting
#: services translate it *only* when the violated constraint is
#: ``UNIQUE_OPERATION_PRODUCT_CONSTRAINT`` (checked through the
#: diagnostics of the original psycopg error): any other unique
#: violation - or any other integrity error - is a genuine bug and is
#: re-raised instead of being laundered into an idempotent replay.
UNIQUE_VIOLATION_SQLSTATE = "23505"

#: The audit field describing the control lifecycle on a Product's timeline,
#: distinct from the Product's own ``is_active`` field.
STOCK_CONTROL_FIELD = "stock_control_active"

#: The audit field a movement-based operation reports its before/after on:
#: the Product's balance, which is the value the business is asking about.
STOCK_QUANTITY_FIELD = "stock_quantity"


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


def _validate_positive_quantity(quantity: int) -> None:
    """Reject a quantity that is not a whole, positive number of units.

    Entries and losses are dictated to a non-zero sign at the database
    level, so a quantity of zero (or any non-integer) has to be refused
    here with a domain error instead of surfacing as an ``IntegrityError``
    from the ledger.

    Args:
        quantity: The submitted quantity.

    Raises:
        InvalidStockQuantityError: If ``quantity`` is not a positive
            ``int`` (``bool`` rejected despite being an ``int`` subclass,
            matching the sale-quantity rule).
    """
    if type(quantity) is not int or quantity <= 0:
        raise InvalidStockQuantityError(quantity)


def _validate_delta(delta: int) -> None:
    """Reject a correction delta that is not a whole number of units.

    Unlike a quantity, a delta may be negative (merchandise leaving) or
    zero (a discrepancy that turned out to be none), so only the
    wholeness of the value is in question here.

    Args:
        delta: The submitted signed change.

    Raises:
        InvalidStockDeltaError: If ``delta`` is not an ``int`` (``bool``
            rejected despite being an ``int`` subclass).
    """
    if type(delta) is not int:
        raise InvalidStockDeltaError(delta)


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


def _record_movement(
    level: StockLevel,
    *,
    product: Product,
    kind: StockMovementKind,
    delta: int,
    actor: User | None,
    note: str,
    action: AuditLog.Action,
    sale: Sale | None = None,
    operation_id: uuid.UUID | None = None,
) -> StockMovement:
    """Append one movement, move the balance and emit its audit row.

    The writing tail every manual writer shares, so entries, losses,
    corrections, counts and sale returns land their ledger row, their
    balance and their audit evidence as one unit instead of five near
    copies. It opens
    **no transaction of its own**: callers must already hold the
    Product's ``StockLevel`` row lock (the global lock order puts it
    here, ADR 0016) inside a ``transaction.atomic()`` block, which is what
    makes a concurrent writer serializable against this one and lets the
    three writes commit or roll back together.

    Args:
        level: The locked, active ``StockLevel`` being moved.
        product: The Product whose balance is being moved.
        kind: The movement kind the operation records.
        delta: Signed change with the physical sign (positive = entry).
        actor: The User performing the operation (mandatory in practice:
            every caller gates the permission first).
        note: Free-text note carried verbatim into the movement.
        action: The semantic audit action for this operation.
        sale: Optional Sale the movement references: lifecycle
            participation for a sale return, or - on a ``receipt`` - the
            commercial origin of merchandise coming back against the Sale
            it was sold from.
        operation_id: Optional idempotency tag shared by every Product of
            one counting operation; ``(operation_id, product)`` is unique
            in the database, so replaying a count never double-applies.

    Returns:
        The persisted ``StockMovement``.
    """
    balance_before = level.quantity
    balance_after = balance_before + delta
    movement = StockMovement.objects.create(
        product=product,
        kind=kind,
        delta=delta,
        balance_after=balance_after,
        seq=_next_seq(product),
        control_generation=level.control_generation,
        sale=sale,
        operation_id=operation_id,
        actor=actor,
        note=note,
    )
    level.quantity = balance_after
    level.save(update_fields=["quantity"])
    log_action(
        user=actor,
        action=action,
        entity_type=PRODUCT_ENTITY_TYPE,
        entity_id=product.pk,
        field=STOCK_QUANTITY_FIELD,
        old_value=balance_before,
        new_value=balance_after,
    )
    return movement


def _locked_active_level(product: Product) -> StockLevel:
    """Lock the Product's balance row and refuse a Product that is not under control.

    The guard every manual movement writer starts from, shared so entries
    (either origin), losses, corrections and sale returns judge the
    control state against one definition instead of four copies: lock the
    ``StockLevel`` (the global lock order puts it here, after the Sale a
    caller may already hold, ADR 0016), then refuse when there is no row
    or it is frozen.

    Callers must run inside a ``transaction.atomic()`` block - the row
    lock only lasts to the end of the transaction - and this must be
    their StockLevel moment in the lock order, so concurrent writers for
    the Product serialize against each other.

    Args:
        product: The Product whose balance is being read for a write.

    Returns:
        The locked, active ``StockLevel`` of the Product.

    Raises:
        StockControlInactiveError: If the Product has no active control -
            a frozen or never-activated balance accepts no movement.
    """
    level = StockLevel.objects.select_for_update().filter(product=product).first()
    if level is None or not level.is_active:
        raise StockControlInactiveError(product.name)
    return level


def _apply_manual_movement(
    product: Product,
    *,
    kind: StockMovementKind,
    delta: int,
    actor: User | None,
    note: str,
    action: AuditLog.Action,
) -> StockMovement:
    """Guard and append one audited manual movement, atomically.

    The shared door behind every manual stock operation, so entries,
    losses and corrections share one discipline instead of three near
    copies: lock the Product's ``StockLevel`` (the global lock order puts
    it here), refuse a Product that is not under active control, refuse a
    change that would drive the physical balance below zero, then hand the
    locked balance to ``_record_movement``, which appends the movement and
    emits the semantic audit row - all inside one transaction, so an
    aborted operation leaves neither a movement nor an audit row.

    Args:
        product: The Product whose balance is being moved.
        kind: The movement kind the operation records.
        delta: Signed change with the physical sign (positive = entry).
        actor: The Administrator performing the operation (mandatory in
            practice: every caller gates the permission first).
        note: Free-text note carried verbatim into the movement.
        action: The semantic audit action for this operation.

    Returns:
        The persisted ``StockMovement``.

    Raises:
        StockControlInactiveError: If the Product has no active control -
            a frozen or never-activated balance accepts no movement.
        StockBalanceWouldGoNegativeError: If ``balance + delta`` would be
            negative, which no physical quantity can be.
    """
    with transaction.atomic():
        level = _locked_active_level(product)
        if level.quantity + delta < 0:
            raise StockBalanceWouldGoNegativeError(product.name, level.quantity, delta)
        return _record_movement(
            level,
            product=product,
            kind=kind,
            delta=delta,
            actor=actor,
            note=note,
            action=action,
        )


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


def _sqlstate_of(exc: BaseException) -> str | None:
    """Return the PostgreSQL SQLSTATE carried by ``exc``, if any.

    A statement that fails inside ``transaction.atomic()`` surfaces as a
    Django-mapped exception (``OperationalError`` for a lock timeout or a
    deadlock) whose original psycopg error - the one carrying the four-or-
    five character ``sqlstate`` - is preserved on ``__cause__``. The Django
    wrapper itself drops the code, so both the exception and its cause are
    inspected here.

    Args:
        exc: The caught database exception.

    Returns:
        The SQLSTATE string (e.g. ``"55P03"``), or None when neither the
        exception nor its cause carries one.
    """
    for candidate in (exc, exc.__cause__):
        sqlstate = getattr(candidate, "sqlstate", None)
        if isinstance(sqlstate, str):
            return sqlstate
    return None


def _acquire_stock_locks(product_ids: list[uuid.UUID]) -> list[StockLevel]:
    """Lock the active ``StockLevel`` rows for ``product_ids``, in ascending order.

    A short ``lock_timeout`` is scoped to exactly this lock acquisition: it is
    set immediately before the ``SELECT ... FOR UPDATE`` and reset right after,
    so the enclosing sale transaction's later ``ReceiptSequence`` lock is never
    bound by it. On the contention path the transaction is already aborted and
    rolls back, which restores the setting anyway - hence no reset in a
    ``finally``, where it would only mask the original error.

    Callers must run this inside a ``transaction.atomic()`` block (the sale
    registration transaction); ``SET LOCAL`` is transaction-scoped and would
    otherwise raise. Ordering by ascending Product id is the global lock order
    (Client -> Sale -> StockLevel by ascending Product -> ReceiptSequence,
    ADR 0016), so two concurrent flows can never deadlock by disagreeing about
    which Product comes first.

    Args:
        product_ids: The Product identifiers whose balances are being locked.

    Returns:
        The locked, active ``StockLevel`` rows, ordered by Product id. A
        Product without active control has no row here and is simply absent.

    Raises:
        OperationalError: On a lock timeout (``55P03``) or deadlock
            (``40P01``) - the caller translates these to the retryable
            domain error.
    """
    with connection.cursor() as cursor:
        cursor.execute("SET LOCAL lock_timeout = %s", [STOCK_LOCK_TIMEOUT])
    levels = list(
        StockLevel.objects.select_for_update()
        .filter(product_id__in=product_ids, is_active=True)
        .order_by("product_id")
    )
    with connection.cursor() as cursor:
        cursor.execute("SET LOCAL lock_timeout = DEFAULT")
    return levels


def deduct_stock_for_sale(
    *,
    sale: Sale,
    lines: Iterable[tuple[Product, int]],
    actor: User,
) -> list[StockMovement]:
    """Deduct stock for a registered Sale's controlled lines, atomically.

    The sale-derived counterpart to the manual movement writers: while a
    Product's control is active, registering a Sale deducts its quantity from
    the balance as a negative ``sale`` movement, in the *same* transaction that
    created the Sale, its items, its Receipt and its receipt number (ADR 0016).
    A dropped connection therefore can never produce a Sale that never
    deducted - the whole confirmation commits or rolls back together.

    This runs inside the caller's transaction (``register_sale``'s atomic
    block), placed after the idempotency savepoint so an idempotent retry never
    deducts twice. It must not open a transaction of its own: the deduction has
    to join the sale's, not nest inside a savepoint that could outlive it.

    Only Products with an active ``StockLevel`` are touched. A Product without
    control generates no movement and never causes a rejection (BR-028) - the
    system never invents history for merchandise nobody was counting. Every
    controlled line is locked and verified *before* any movement is written, so
    a shortfall on a later line rejects the whole confirmation rather than
    leaving an earlier line partially deducted.

    Args:
        sale: The just-registered Sale the movements belong to.
        lines: ``(Product, quantity)`` pairs being sold.
        actor: The Vendor registering the sale (recorded as the movement author).

    Returns:
        The persisted ``sale`` movements, one per controlled Product line.

    Raises:
        InsufficientStockError: If any controlled line's quantity exceeds the
            available balance; the error names each deficient Product and its
            shortfall, and nothing is registered.
        StockContentionError: If a stock lock could not be taken within the
            short lock timeout (``55P03``) or a deadlock was detected
            (``40P01``); retryable.
    """
    quantities: dict[uuid.UUID, int] = {}
    products: dict[uuid.UUID, Product] = {}
    for product, quantity in lines:
        quantities[product.pk] = quantities.get(product.pk, 0) + quantity
        products[product.pk] = product
    # Ascending Product id is the global lock order (ADR 0016).
    product_ids = sorted(quantities)

    try:
        levels = _acquire_stock_locks(product_ids)
    except OperationalError as exc:
        if _sqlstate_of(exc) in CONTENTION_SQLSTATES:
            raise StockContentionError() from exc
        raise

    balances = {level.product_id: level for level in levels}

    shortfalls: list[StockShortfall] = []
    for product_id in product_ids:
        level = balances.get(product_id)
        if level is None:
            continue
        requested = quantities[product_id]
        available = level.quantity
        if requested > available:
            shortfalls.append(
                StockShortfall(
                    product_name=products[product_id].name,
                    requested=requested,
                    available=available,
                    shortfall=requested - available,
                )
            )
    if shortfalls:
        raise InsufficientStockError(shortfalls)

    movements: list[StockMovement] = []
    for product_id in product_ids:
        level = balances.get(product_id)
        if level is None:
            continue
        requested = quantities[product_id]
        balance_after = level.quantity - requested
        movement = StockMovement.objects.create(
            product=products[product_id],
            kind=StockMovement.Kind.SALE,
            delta=-requested,
            balance_after=balance_after,
            seq=_next_seq(products[product_id]),
            control_generation=level.control_generation,
            sale=sale,
            actor=actor,
        )
        level.quantity = balance_after
        level.save(update_fields=["quantity"])
        movements.append(movement)
    return movements


def adjust_stock_for_sale_modification(
    *,
    sale: Sale,
    changes: Iterable[tuple[Product, int]],
    actor: User,
) -> list[StockMovement]:
    """Adjust stock for the physical deltas a Sale modification implies (FR-038).

    The signed counterpart of ``deduct_stock_for_sale``: a modification does
    not deduct a quantity, it applies the *physical change* each edited line
    represents. Reducing a line (or dropping it) restocks the difference as a
    positive delta; adding a line (or increasing one) deducts it as a negative
    one; a line left alone contributes nothing, so no movement is invented for
    stock that never moved. What lands is one ``sale_modification`` movement
    per controlled Product - tagged with the Sale and the acting User - in the
    *same* transaction as the Sale's new items, their audit rows and its bumped
    version: the edit and its stock either both land or neither does
    (BR-029).

    This runs inside the caller's transaction (``modify_sale``'s atomic block)
    and must not open a transaction of its own, for the same reason the
    deduction does not: the adjustment has to join the edit's. The Sale row is
    already locked by the caller when this runs, which is what keeps the global
    lock order intact (Client -> Sale -> StockLevel by ascending Product ->
    ReceiptSequence, ADR 0016).

    Only Products with an active ``StockLevel`` are touched: a Product whose
    control was deactivated after the Sale was registered generates no
    movement at all (BR-028), and one that was never controlled never reaches
    this writer. A net delta of zero - the surviving lines nobody edited - is
    dropped before any lock is taken. Every remaining negative delta is
    verified against the balance *before* any movement is written, so a
    shortfall on a later Product rejects the whole modification rather than
    leaving an earlier one adjusted.

    Args:
        sale: The Sale being modified; every movement references it.
        changes: ``(Product, physical delta)`` pairs - positive for stock
            coming back to the warehouse, negative for stock leaving. Several
            pairs for the same Product are summed.
        actor: The User performing the modification (recorded as the
            movement's author).

    Returns:
        The persisted ``sale_modification`` movements, one per controlled
        Product whose balance actually moved, in ascending Product id order.

    Raises:
        InsufficientStockError: If an increase exceeds the available balance;
            the error names each deficient Product and its shortfall, and the
            caller's whole modification is rejected.
        StockContentionError: If a stock lock could not be taken within the
            short lock timeout (``55P03``) or a deadlock was detected
            (``40P01``); retryable.
    """
    deltas: dict[uuid.UUID, int] = {}
    products: dict[uuid.UUID, Product] = {}
    for product, delta in changes:
        products[product.pk] = product
        deltas[product.pk] = deltas.get(product.pk, 0) + delta
    # Ascending Product id is the global lock order (ADR 0016); a Product
    # whose net change is zero never takes a lock at all.
    product_ids = sorted(pid for pid, delta in deltas.items() if delta)
    if not product_ids:
        return []

    try:
        levels = _acquire_stock_locks(product_ids)
    except OperationalError as exc:
        if _sqlstate_of(exc) in CONTENTION_SQLSTATES:
            raise StockContentionError() from exc
        raise

    balances = {level.product_id: level for level in levels}

    # Every negative delta is judged against the balance before a single
    # movement is written, so a shortfall rejects the edit as a whole.
    shortfalls: list[StockShortfall] = []
    for product_id in product_ids:
        level = balances.get(product_id)
        delta = deltas[product_id]
        if level is None or delta >= 0:
            continue
        requested = -delta
        available = level.quantity
        if requested > available:
            shortfalls.append(
                StockShortfall(
                    product_name=products[product_id].name,
                    requested=requested,
                    available=available,
                    shortfall=requested - available,
                )
            )
    if shortfalls:
        raise InsufficientStockError(shortfalls)

    movements: list[StockMovement] = []
    for product_id in product_ids:
        level = balances.get(product_id)
        if level is None:
            continue
        delta = deltas[product_id]
        balance_after = level.quantity + delta
        movement = StockMovement.objects.create(
            product=products[product_id],
            kind=StockMovement.Kind.SALE_MODIFICATION,
            delta=delta,
            balance_after=balance_after,
            seq=_next_seq(products[product_id]),
            control_generation=level.control_generation,
            sale=sale,
            actor=actor,
        )
        level.quantity = balance_after
        level.save(update_fields=["quantity"])
        movements.append(movement)
    return movements


def register_entry(
    product: Product,
    *,
    quantity: int,
    origin: str | None = None,
    actor: User | None = None,
    note: str = "",
    sale: Sale | None = None,
) -> StockMovement:
    """Record merchandise physically entering the warehouse (FR-039 / FR-041).

    The one door for physical entries: an arrival of merchandise is a
    positive ``receipt`` movement of the current control generation that
    raises the balance, audited as ``STOCK_ENTRY_REGISTERED`` in the same
    transaction. The ``origin`` is mandatory because an unlabelled entry
    is exactly the kind of number-no-one-can-explain the ledger exists to
    prevent; ``note`` is free text carried verbatim.

    The two origins carry different contracts. ``general`` is a plain
    arrival and accepts no Sale: there is no commercial origin to
    explain, so a reference offered with it is refused rather than
    silently dropped. ``sale_return`` is merchandise coming back against
    the Sale it was sold from - the door a return from a *closed*
    control generation takes (FR-041), because recording it as a
    ``sale_return`` would reach into history that is over (BR-031) - and
    it demands the ``sale`` reference, a non-empty ``note`` identifying
    the return, and the not-yet-reentered quota. Its movement is still a
    plain ``receipt`` of the generation in force carrying the Sale as
    *commercial origin*: it never counts as a sale return, never touches
    that Sale's pending deduction, and the capped quota makes double
    counting impossible.

    The ``origin`` parameter defaults to ``None`` deliberately: an omitted
    keyword argument must surface as ``InvalidEntryOriginError`` with its
    domain message, never as a raw ``TypeError`` at the caller.

    Args:
        product: The Product receiving the merchandise.
        quantity: Whole units entering the warehouse, greater than zero.
        origin: Where the merchandise comes from (see ``EntryOrigin``);
            omitted, empty or unknown origins are rejected.
        actor: The Administrator registering the entry (audit and
            permission).
        note: Free-text note, mandatory and non-blank for a sale-linked
            entry and optional for a general one.
        sale: The Sale the merchandise comes back from - mandatory for
            ``origin="sale_return"``, rejected for any other origin.

    Returns:
        The persisted ``receipt`` movement.

    Raises:
        InventoryPermissionDeniedError: If ``actor`` is None or does not
            hold ``inventory.adjust``.
        InvalidEntryOriginError: If ``origin`` is missing, empty or not
            an origin this path accepts.
        InvalidStockQuantityError: If ``quantity`` is not a positive
            whole number of units.
        EntrySaleReferenceRequiredError: If ``origin="sale_return"`` and
            no Sale accompanies it.
        EntryNoteRequiredError: If ``origin="sale_return"`` and the note
            is empty or blank.
        EntrySaleReferenceNotAllowedError: If a Sale accompanies an
            origin that is not ``sale_return``.
        StockControlInactiveError: If the Product is not under active
            stock control.
        EntrySaleNotFoundError: (sale-linked) If the referenced Sale is
            not in the database.
        EntryDeductionNotFoundError: (sale-linked) If that Sale never
            deducted this Product.
        EntryExceedsReentryQuotaError: (sale-linked) If ``quantity``
            exceeds what has not come back yet for that Sale.
    """
    _require_inventory_permission(actor, INVENTORY_ADJUST_CODENAME)
    if origin not in EntryOrigin.values:
        raise InvalidEntryOriginError(origin)
    _validate_positive_quantity(quantity)
    if origin == EntryOrigin.SALE_RETURN:
        if sale is None:
            raise EntrySaleReferenceRequiredError(product.name)
        if not note.strip():
            raise EntryNoteRequiredError(product.name, sale.pk)
        return _register_sale_linked_entry(
            product, sale=sale, quantity=quantity, actor=actor, note=note
        )
    if sale is not None:
        raise EntrySaleReferenceNotAllowedError(origin)
    return _apply_manual_movement(
        product,
        kind=StockMovement.Kind.RECEIPT,
        delta=quantity,
        actor=actor,
        note=note,
        action=AuditLog.Action.STOCK_ENTRY_REGISTERED,
    )


def _register_sale_linked_entry(
    product: Product, *, sale: Sale, quantity: int, actor: User | None, note: str
) -> StockMovement:
    """Record merchandise coming back from a Sale as a commercial-reference entry.

    The prior-generation return door (FR-041 / ADR 0016): that Sale's
    deduction belongs to a closed generation, so nothing written here may
    participate in it. The movement is a positive ``receipt`` of the
    generation in force that carries the Sale as its *commercial origin*
    - which is exactly why the pending formula reads only the three
    lifecycle kinds by name and can never see this row.

    Every judgment runs inside one transaction under the Product's
    ``StockLevel`` row lock, in a fixed order: control state first (a
    frozen balance writes nothing whatever the commercial arithmetic
    says), then that the Sale exists, then that its historical deduction
    of this Product is real, then the not-yet-reentered quota. The lock
    is what makes that quota trustworthy against a concurrent writer: two
    entries for the same Product cannot both judge against the same
    remaining units, because the second one waits for the first one's
    committed receipt.

    Args:
        product: The Product receiving the merchandise.
        sale: The Sale the merchandise comes back from.
        quantity: Whole units entering the warehouse, greater than zero.
        actor: The Administrator registering the entry (audit and
            permission).
        note: Non-empty note identifying the return.

    Returns:
        The persisted ``receipt`` movement, stamped with the generation
        in force and referencing the Sale.

    Raises:
        StockControlInactiveError: If the Product is not under active
            stock control.
        EntrySaleNotFoundError: If the referenced Sale is not in the
            database.
        EntryDeductionNotFoundError: If that Sale never deducted this
            Product.
        EntryExceedsReentryQuotaError: If ``quantity`` exceeds what has
            not come back yet for that Sale and Product.
    """
    with transaction.atomic():
        level = _locked_active_level(product)
        if not Sale.objects.filter(pk=sale.pk).exists():
            raise EntrySaleNotFoundError(product.name, sale.pk)
        if not _lifecycle_movements(sale, product).exists():
            raise EntryDeductionNotFoundError(product.name, sale.pk)
        quota = _not_yet_reentered_quantity(sale, product)
        if quantity > quota:
            raise EntryExceedsReentryQuotaError(product.name, quantity, quota)
        return _record_movement(
            level,
            product=product,
            kind=StockMovement.Kind.RECEIPT,
            delta=quantity,
            actor=actor,
            note=note,
            action=AuditLog.Action.STOCK_ENTRY_REGISTERED,
            sale=sale,
        )


def _not_yet_reentered_quantity(sale: Sale, product: Product) -> int:
    """Units of ``product`` sold from ``sale`` that have not come back yet (BR-031).

    ``historical deduction - prior linked reentries``: what that Sale took
    out of this Product across *every* control generation it took part
    in, minus the ``receipt`` rows that already brought some of it back
    carrying the Sale as commercial origin. Both readings are
    generation-wide on purpose: unlike ``pending_deduction`` - which is a
    current-generation number by rule (BR-028), because a closed
    generation's arithmetic must stay closed - this quota asks the whole
    commercial history of that Sale and Product, which is the only
    truthful measure of how much of it is still out in the world.

    Nothing is clamped. A Sale whose edits left it with a non-positive
    net deduction simply has an empty (or negative) quota, so every
    attempt is refused rather than rounded up to a fiction.

    Callers hold the Product's ``StockLevel`` row lock, so the reentries
    this subtracts cannot land underneath them.

    Args:
        sale: The Sale the merchandise comes back from.
        product: The Product being re-entered.

    Returns:
        Units still able to re-enter for that Sale and Product; zero when
        everything already came back, negative when the Sale's
        edits left more merchandise in the warehouse than it took out.
    """
    historical: int = (
        _lifecycle_movements(sale, product).aggregate(total=Sum("delta"))["total"] or 0
    )
    reentered: int = (
        StockMovement.objects.filter(
            sale=sale, product=product, kind=StockMovement.Kind.RECEIPT
        ).aggregate(total=Sum("delta"))["total"]
        or 0
    )
    return -historical - reentered


def register_loss(
    product: Product,
    *,
    quantity: int,
    actor: User | None = None,
    note: str = "",
) -> StockMovement:
    """Record merchandise that physically disappeared (FR-039).

    Damage, theft, expiry: a loss leaves the ledger as a negative ``loss``
    movement of the current control generation that lowers the balance,
    audited as ``STOCK_LOSS_REGISTERED`` in the same transaction. The
    actor is mandatory in practice - the permission gate runs first - so
    a disappearance in the ledger always has a name attached to it.

    Args:
        product: The Product losing the merchandise.
        quantity: Whole units leaving the warehouse, greater than zero.
        actor: The Administrator registering the loss (audit and
            permission).
        note: Optional free-text note (reason of the loss).

    Returns:
        The persisted ``loss`` movement.

    Raises:
        InventoryPermissionDeniedError: If ``actor`` is None or does not
            hold ``inventory.adjust``.
        InvalidStockQuantityError: If ``quantity`` is not a positive
            whole number of units.
        StockControlInactiveError: If the Product is not under active
            stock control.
        StockBalanceWouldGoNegativeError: If the loss exceeds the current
            balance - there cannot be fewer than zero units on the shelf.
    """
    _require_inventory_permission(actor, INVENTORY_ADJUST_CODENAME)
    _validate_positive_quantity(quantity)
    return _apply_manual_movement(
        product,
        kind=StockMovement.Kind.LOSS,
        delta=-quantity,
        actor=actor,
        note=note,
        action=AuditLog.Action.STOCK_LOSS_REGISTERED,
    )


def register_correction(
    product: Product,
    *,
    delta: int,
    actor: User | None = None,
    note: str = "",
) -> StockMovement:
    """Fix a discovered discrepancy explicitly, with the sign of the change (FR-039).

    A discrepancy found after the fact - during a recount, a report, a
    conversation with the warehouse - is never fixed by editing history:
    it becomes a ``correction`` movement of the current control
    generation whose delta carries the physical direction of the change
    (positive = entry, negative = exit, zero = confirmed as-is),
    audited as ``STOCK_ADJUSTMENT_REGISTERED`` in the same transaction.

    Args:
        product: The Product whose balance is being corrected.
        delta: Signed change in whole units (positive = entry, negative =
            exit; zero is legal and records a verified balance).
        actor: The Administrator applying the correction (audit and
            permission).
        note: Optional free-text note (what was discovered).

    Returns:
        The persisted ``correction`` movement.

    Raises:
        InventoryPermissionDeniedError: If ``actor`` is None or does not
            hold ``inventory.adjust``.
        InvalidStockDeltaError: If ``delta`` is not a whole number of
            units.
        StockControlInactiveError: If the Product is not under active
            stock control.
        StockBalanceWouldGoNegativeError: If the correction would drive
            the balance below zero.
    """
    _require_inventory_permission(actor, INVENTORY_ADJUST_CODENAME)
    _validate_delta(delta)
    return _apply_manual_movement(
        product,
        kind=StockMovement.Kind.CORRECTION,
        delta=delta,
        actor=actor,
        note=note,
        action=AuditLog.Action.STOCK_ADJUSTMENT_REGISTERED,
    )


def _lifecycle_movements(sale: Sale, product: Product) -> QuerySet[StockMovement]:
    """That Sale and Product's movements the lifecycle formulas read.

    Scoped to the three lifecycle kinds *by name* (ADR 0016's subtle
    invariant): a ``receipt`` carrying the Sale as commercial origin is
    deliberately outside this queryset, so every reader of lifecycle
    participation - the pending-deduction seam, the writer's generation
    guard, and the entry quota's historical deduction - shares one
    definition instead of re-deriving it. The historical read keeps every
    generation (that deduction is all-generations by design), while the
    pending reads only the generation in force.
    """
    return StockMovement.objects.filter(
        sale=sale, product=product, kind__in=PENDING_DEDUCTION_KINDS
    )


def pending_deduction(sale: Sale, product: Product) -> int:
    """Units of ``product`` the Sale has deducted and not yet returned (BR-030).

    The pending deduction is a *current-generation* number by definition
    (BR-028): ``pending = -SUM(delta)`` over that Sale's ``sale``,
    ``sale_modification`` and ``sale_return`` movements for this Product
    in the control generation currently in force. It is therefore the
    authority for what a physical return may consume, and it is exposed as
    its own read seam because the cap it feeds is a business rule other
    callers - a future screen showing "what could still be returned", a
    reconciliation report - must read from one place instead of
    re-deriving.

    Two consequences the scoping is designed to produce. A ``receipt``
    row carrying a ``sale`` commercial reference never contributes (the
    formula is scoped to the three kinds by name, ADR 0016), so a
    physical entry can never claim the Sale's merchandise left again. And
    a Sale whose deductions all sit in a *closed* generation computes to
    zero here: that history belongs to a generation that is over, and
    nothing that happens now may pretend otherwise.

    A negative total is possible and meaningful: modifying a
    prior-generation Sale in the current one can restock merchandise
    (``sale_modification`` positive), which leaves the current generation
    owing nothing - rather the opposite. The value is returned as computed
    so callers see that state instead of a clamped fiction.

    Called from a writer, it runs inside that writer's transaction, where
    the Product's ``StockLevel`` row is already locked: the generation it
    reads cannot move underneath the caller. Called unlocked it is still
    correct as a read - the value is only ever *acted upon* inside the
    writer's locked transaction, which re-reads it under the lock.

    Args:
        sale: The Sale whose pending deduction is being read.
        product: The Product being returned.

    Returns:
        Units still deductible for that Sale and Product in the current
        generation; zero when nothing was ever deducted for it, or when
        the Product has no ``StockLevel`` at all.
    """
    current_generation = (
        StockLevel.objects.filter(product=product)
        .values_list("control_generation", flat=True)
        .first()
    )
    if current_generation is None:
        return 0
    total = (
        _lifecycle_movements(sale, product)
        .filter(control_generation=current_generation)
        .aggregate(total=Sum("delta"))["total"]
    )
    return -(total or 0)


def _require_current_generation_deduction(
    sale: Sale, product: Product, level: StockLevel
) -> None:
    """Refuse a return whose merchandise was deducted under a closed generation.

    A return is only a return while the Sale's own deduction still
    participates in the generation in force (BR-031). When every lifecycle
    movement of that Sale and Product predates the current generation the
    merchandise re-entered stock's history long ago, and recording it as a
    ``sale_return`` would silently reach into a closed generation. The
    absence of any lifecycle movement is *not* this refusal: a Sale that
    never deducted this Product simply has nothing pending, which the
    over-return cap reports.

    Callers must hold the Product's ``StockLevel`` row lock, so the
    generation they are judged against cannot move underneath them.

    Args:
        sale: The Sale the return targets.
        product: The Product being returned.
        level: The locked ``StockLevel`` of the Product.

    Raises:
        PriorGenerationReturnError: If the Sale deducted this Product in a
            closed generation only.
    """
    generations = set(
        _lifecycle_movements(sale, product).values_list("control_generation", flat=True)
    )
    if generations and level.control_generation not in generations:
        raise PriorGenerationReturnError(
            product.name, sale.pk, level.control_generation
        )


def record_sale_return(
    sale: Sale,
    product: Product,
    *,
    quantity: int,
    actor: User | None = None,
    note: str = "",
) -> StockMovement:
    """Register the physical return of merchandise belonging to a current Sale (FR-040).

    What cancelling a Sale deliberately never does, this does explicitly:
    merchandise physically walking back into the warehouse against the
    Sale it was sold from. The return is capped at that Sale's **pending
    deduction** for this Product (BR-030) - units sold and not yet
    returned in the current control generation - so a Product can never be
    returned twice or in more units than were deducted, and a second
    return is capped by whatever pending remains. An over-return raises
    before anything is written: no movement, no balance change, no audit
    row.

    The accepted return appends a positive ``sale_return`` movement that
    references the Sale and moves the balance, and emits its audit row,
    inside one transaction: the ledger and the audit trail always agree,
    or neither exists. The audit action is ``STOCK_ENTRY_REGISTERED``
    because a return physically *is* merchandise entering the warehouse
    and the ADR fixes exactly six stock actions, none of them a dedicated
    return one; the movement's own ``kind`` is what distinguishes a return
    from any other stock increase, and the movement the audit describes
    carries the ``sale`` reference, so product, quantity, actor and Sale
    of origin are all reachable without a redundant field. The audit row
    never *determines* the commercial effect: the cap is read from the
    movement kinds and the generation in force, whatever the audit says.

    A Sale whose deduction belongs to a closed control generation is
    refused here with ``PriorGenerationReturnError`` (BR-031): that
    merchandise re-enters stock through the physical-entry path (the
    ``sale_return`` origin of ``register_entry``) as a ``receipt`` that
    keeps the commercial reference, never as a ``sale_return`` that would
    alter a closed generation's arithmetic.

    Args:
        sale: The Sale the merchandise is being returned against.
        product: The Product being returned.
        quantity: Whole units coming back, greater than zero.
        actor: The Administrator registering the return (audit and
            permission).
        note: Optional free-text note (why the merchandise came back).

    Returns:
        The persisted ``sale_return`` movement.

    Raises:
        InventoryPermissionDeniedError: If ``actor`` is None or does not
            hold ``inventory.adjust``.
        InvalidStockQuantityError: If ``quantity`` is not a positive whole
            number of units.
        StockControlInactiveError: If the Product is not under active
            stock control - a frozen balance accepts no movement, current
            generation or not.
        PriorGenerationReturnError: If the Sale deducted the Product under
            a closed generation only.
        SaleReturnExceedsPendingError: If ``quantity`` exceeds the pending
            deduction (a pending of zero rejects every return).
    """
    _require_inventory_permission(actor, INVENTORY_ADJUST_CODENAME)
    _validate_positive_quantity(quantity)
    with transaction.atomic():
        # The Product's StockLevel row lock serializes concurrent returns
        # against the same pending, so two of them can never both consume
        # the same last units (the global lock order puts StockLevel here,
        # after the Sale a caller may already hold).
        level = _locked_active_level(product)
        _require_current_generation_deduction(sale, product, level)
        pending = pending_deduction(sale, product)
        if quantity > pending:
            raise SaleReturnExceedsPendingError(product.name, quantity, pending)
        return _record_movement(
            level,
            product=product,
            kind=StockMovement.Kind.SALE_RETURN,
            delta=quantity,
            actor=actor,
            note=note,
            action=AuditLog.Action.STOCK_ENTRY_REGISTERED,
            sale=sale,
        )


@dataclass(frozen=True)
class CountResult:
    """One Product's submitted count and how it came back (BR-032).

    A count is always *classified*, never surfaced as a crash: the four
    categories of BR-032 travel as data so a caller - a batch row, a
    future screen - can report every Product's fate instead of only the
    first one that failed. ``movement`` is the ledger row the count
    appended (or, on ``already_applied``, the one the operation had
    already recorded); it is None whenever nothing was written by this
    call - a ``conflict`` and an ``error`` never append anything.

    Attributes:
        product: The Product the count was submitted for.
        count: The submitted physical count, in whole units.
        outcome: The category this row came back as.
        movement: The recorded (or previously recorded) movement, or
            None when this call wrote nothing.
        message: Human-readable Spanish explanation for a ``conflict``
            or an ``error``; empty for ``applied`` and ``already_applied``.
    """

    product: Product
    count: int
    outcome: CountOutcome
    movement: StockMovement | None = None
    message: str = ""


@dataclass(frozen=True)
class BatchCountResult:
    """Every submitted row of a batch count, with its category (BR-032).

    Attributes:
        operation_id: The idempotency tag every row of this batch shares;
            a caller that lost the response may replay the whole batch
            with it and receive ``already_applied`` instead of a second
            set of movements.
        rows: One result per submitted count, in input order - duplicates
            included, so ``len(rows)`` always equals the number of
            submitted counts.
    """

    operation_id: uuid.UUID
    rows: tuple[CountResult, ...]

    @property
    def applied(self) -> tuple[CountResult, ...]:
        """Rows whose count was recorded by this call."""
        return tuple(row for row in self.rows if row.outcome == CountOutcome.APPLIED)

    @property
    def already_applied(self) -> tuple[CountResult, ...]:
        """Rows whose operation was already recorded with the same content."""
        return tuple(
            row for row in self.rows if row.outcome == CountOutcome.ALREADY_APPLIED
        )

    @property
    def conflicts(self) -> tuple[CountResult, ...]:
        """Rows whose operation already existed with different content."""
        return tuple(row for row in self.rows if row.outcome == CountOutcome.CONFLICT)

    @property
    def errors(self) -> tuple[CountResult, ...]:
        """Rows that could not be processed for any other reason."""
        return tuple(row for row in self.rows if row.outcome == CountOutcome.ERROR)


def _classify_existing_count(
    existing: StockMovement,
    *,
    product: Product,
    count: int,
    note: str,
    actor: User | None,
) -> CountResult:
    """Classify a submitted count against the movement its operation already recorded.

    The one comparison behind both replay doors - the pre-read and the
    uniqueness-collision re-read - so a sequential and a concurrent
    replay of the same count can never disagree (BR-032). The comparison
    covers every operation-relevant field, not only the quantity: the
    kind proves the existing row is a count of this same kind, the
    resulting balance is the counted units, and the note and the author
    are part of what the count claims. Anything different is reported as
    a conflict - the recorded movement is evidence and is never
    rewritten to match a later submission.

    Args:
        existing: The movement already recorded for this operation and
            Product.
        product: The Product the count was submitted for.
        count: The submitted physical count, in whole units.
        note: The submitted free-text note.
        actor: The User the count was submitted by.

    Returns:
        A result classified as ``already_applied`` (content matches) or
        ``conflict`` (content differs), never as ``applied``.
    """
    matches = (
        existing.kind == StockMovement.Kind.COUNT_ADJUSTMENT
        and existing.balance_after == count
        and existing.note == note
        and existing.actor_id == (actor.pk if actor is not None else None)
    )
    if matches:
        return CountResult(
            product=product,
            count=count,
            outcome=CountOutcome.ALREADY_APPLIED,
            movement=existing,
        )
    return CountResult(
        product=product,
        count=count,
        outcome=CountOutcome.CONFLICT,
        message=(
            f"La operación ya registró un conteo para '{product.name}' con "
            "valores distintos a los enviados. Revisa el conteo ya registrado "
            "antes de reintentar; el saldo no fue modificado."
        ),
    )


def _is_operation_uniqueness_violation(exc: IntegrityError) -> bool:
    """Return whether ``exc`` is the ``(operation_id, product)`` uniqueness tripping.

    A concurrent replay loses the insert race and surfaces as an
    ``IntegrityError``, but the counting services translate *only* this
    exact violation: SQLSTATE ``23505`` reported against
    ``UNIQUE_OPERATION_PRODUCT_CONSTRAINT``, read from the diagnostics of
    the original psycopg error (the Django wrapper drops both). Any other
    integrity error is a genuine database bug and must keep bubbling up
    instead of being mistaken for an idempotent replay.

    Args:
        exc: The caught database exception.

    Returns:
        True only for a unique violation of the operation-product
        constraint; False for anything else.
    """
    for candidate in (exc, exc.__cause__):
        if getattr(candidate, "sqlstate", None) != UNIQUE_VIOLATION_SQLSTATE:
            continue
        diagnostics = getattr(candidate, "diag", None)
        if getattr(diagnostics, "constraint_name", None) == (
            UNIQUE_OPERATION_PRODUCT_CONSTRAINT
        ):
            return True
    return False


def register_count(
    product: Product,
    *,
    count: int,
    actor: User | None = None,
    note: str = "",
    operation_id: uuid.UUID | None = None,
) -> CountResult:
    """Recount one Product's balance, audited and optionally idempotent (FR-039).

    The individual form of a physical count: the shelf says ``count``
    units, so the balance becomes exactly that through a
    ``count_adjustment`` movement whose delta carries the physical sign
    (positive when the shelf has more than the ledger claims, negative
    when it has less, zero when it matched - and a zero delta is kept as
    evidence that someone counted, ADR 0016). The ledger row, the balance
    and the ``STOCK_ADJUSTMENT_REGISTERED`` audit row land in one
    transaction, or none of them does.

    Given an ``operation_id`` the call is idempotent *per Product* through
    the ``(operation_id, product)`` uniqueness: a replay whose recorded
    content still matches is reported as ``already_applied`` with the
    original movement, and one that would record something different is
    reported as a ``conflict`` instead of being merged silently. Both
    replay doors - the pre-read before writing and the uniqueness
    collision when a concurrent writer got there first - classify through
    the same comparison, so sequential and concurrent executions are
    indistinguishable (BR-032). The replay is judged *before* the control
    state: an operation that already landed and is being replayed against
    a since-frozen balance reports ``already_applied``, because the count
    was applied when it was submitted and a replay only ever reports what
    the ledger already holds. Without an operation id every call is its
    own, independent count.

    Args:
        product: The Product being recounted.
        count: The physical count in whole units, never negative.
        actor: The Administrator performing the recount (audit and
            permission).
        note: Optional free-text note carried into the movement and
            compared on replay.
        operation_id: Optional idempotency tag; a caller retrying the
            same logical count reuses it.

    Returns:
        A ``CountResult`` classified as ``applied``, ``already_applied``
        or ``conflict``; the movement is None exactly when nothing was
        written.

    Raises:
        InventoryPermissionDeniedError: If ``actor`` is None or does not
            hold ``inventory.adjust``.
        InvalidStockCountError: If ``count`` is not a whole,
            non-negative number of units.
        StockControlInactiveError: If the Product is not under active
            stock control - a frozen balance accepts no recount.
    """
    _require_inventory_permission(actor, INVENTORY_ADJUST_CODENAME)
    _validate_count(count)
    with transaction.atomic():
        if operation_id is not None:
            existing = StockMovement.objects.filter(
                operation_id=operation_id, product=product
            ).first()
            if existing is not None:
                return _classify_existing_count(
                    existing, product=product, count=count, note=note, actor=actor
                )
        level = _locked_active_level(product)
        try:
            # The savepoint keeps the surrounding transaction usable when a
            # concurrent replay trips the uniqueness: only the failed insert
            # rolls back, so the winner can be read and classified right here.
            with transaction.atomic():
                movement = _record_movement(
                    level,
                    product=product,
                    kind=StockMovement.Kind.COUNT_ADJUSTMENT,
                    delta=count - level.quantity,
                    actor=actor,
                    note=note,
                    action=AuditLog.Action.STOCK_ADJUSTMENT_REGISTERED,
                    operation_id=operation_id,
                )
        except IntegrityError as exc:
            if operation_id is None or not _is_operation_uniqueness_violation(exc):
                raise
            winner = StockMovement.objects.get(
                operation_id=operation_id, product=product
            )
            return _classify_existing_count(
                winner, product=product, count=count, note=note, actor=actor
            )
        return CountResult(
            product=product,
            count=count,
            outcome=CountOutcome.APPLIED,
            movement=movement,
        )


def register_batch_counts(
    counts: Iterable[tuple[Product, int]],
    *,
    actor: User | None = None,
    note: str = "",
    operation_id: uuid.UUID | None = None,
) -> BatchCountResult:
    """Recount many Products as one shelf walk, one transaction per Product (BR-032).

    The batch form of FR-039: a walk of the warehouse submits many counts
    under one operation id, and every submitted row comes back with
    exactly one of the four categories - ``applied``, ``already_applied``,
    ``conflict`` or ``error`` - so a Product that refuses the recount
    never discards the rows that counted correctly. Each row runs
    ``register_count`` inside its own transaction, so a row's movement,
    balance and audit row commit or roll back together and independently
    of every other row; nothing here opens a transaction spanning the
    whole batch.

    A Product submitted twice in the same request has *both* rows
    classified as ``conflict`` and neither is recorded: the service never
    silently picks one of the two counts, because deciding which one
    prevails is a decision only a human can make. Replaying the whole
    batch with the returned ``operation_id`` reports every already
    recorded row as ``already_applied``, exactly like replaying a single
    count.

    Args:
        counts: ``(Product, count)`` pairs in input order; counts are
            whole, non-negative units.
        actor: The Administrator performing the walk (audit and
            permission, shared by every row).
        note: Optional free-text note shared by every row and compared on
            replay.
        operation_id: Optional idempotency tag shared by every row; one
            is minted when omitted and returned in the result.

    Returns:
        A ``BatchCountResult`` whose ``rows`` carry one classification
        per submitted count, in input order.

    Raises:
        InventoryPermissionDeniedError: If ``actor`` is None or does not
            hold ``inventory.adjust`` - raised before any row is
            classified, because the whole walk is one human act.
    """
    _require_inventory_permission(actor, INVENTORY_ADJUST_CODENAME)
    operation = operation_id if operation_id is not None else uuid.uuid4()
    submitted = list(counts)
    occurrences: Counter[uuid.UUID] = Counter(product.pk for product, _ in submitted)
    duplicated = {pk for pk, total in occurrences.items() if total > 1}
    rows: list[CountResult] = []
    for product, count in submitted:
        if product.pk in duplicated:
            rows.append(
                CountResult(
                    product=product,
                    count=count,
                    outcome=CountOutcome.CONFLICT,
                    message=(
                        f"El producto '{product.name}' aparece más de una vez "
                        "en el mismo conteo. Envía un solo conteo por producto; "
                        "ninguno de los conteos repetidos fue registrado."
                    ),
                )
            )
            continue
        try:
            rows.append(
                register_count(
                    product,
                    count=count,
                    actor=actor,
                    note=note,
                    operation_id=operation,
                )
            )
        except SnackSalesError as exc:
            rows.append(
                CountResult(
                    product=product,
                    count=count,
                    outcome=CountOutcome.ERROR,
                    message=str(exc),
                )
            )
    return BatchCountResult(operation_id=operation, rows=tuple(rows))
