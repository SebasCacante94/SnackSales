"""Business logic for the inventory domain (ADR 0016).

This module owns the stock-control lifecycle: ``activate_stock_control``
opens a control generation with a physical count, ``deactivate_stock_control``
freezes it, and ``is_control_active`` is the read seam the sale services
consult to decide whether a Product's lines move stock at all (BR-028).
The manual physical operations - ``register_entry``, ``register_loss``
and ``register_correction`` - live here, and so do the sale-derived
writers (``deduct_stock_for_sale`` for a registration,
``adjust_stock_for_sale_modification`` for the physical deltas an edit
implies, ``restitute_stock_for_sale_cancellation`` for the pending a
cancellation restitutes). Modification and cancellation share one internal
reconciliation writer: a positive edit delta is capped at the Sale's
current-generation pending (``max(0, min(R, P))``), while a negative one
keeps the physical availability check (ADR 0021). The current-generation
physical return
(``record_sale_return``, capped by ``pending_deduction``) and the counting
door (``register_count`` individually, ``register_batch_counts``
coordinating a shelf walk); the ledger's read side is the consistency door
(``check_stock_consistency`` classifying, ``repair_stock_balance``
recomputing a divergent balance), and ``stock_state`` holds the single
classification - predicate and SQL annotation - every surface renders
(FR-044); ``set_minimum_level`` is the single write path for the
per-product minimum (FR-034), configuration that lives on the balance row
rather than stock that moves. The writers among them follow the same three
disciplines:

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
   lifecycle, ``stock_quantity`` for a movement's before/after balance,
   ``stock_integrity.<verdict>`` for a consistency verdict).
   The movement rows themselves carry the Product, the generation and
   the resulting balance.

``register_entry`` is the one door for physical entries and it takes
either origin: ``general`` for a plain arrival of merchandise, and
``sale_return`` for merchandise coming back against the Sale it was sold
from - the second one carrying the Sale reference and a mandatory note,
and judged against the units that Sale deducted in *closed* generations
and has not re-entered yet (BR-031), before it may write.

The two return doors never share a quota, which is what makes double
counting impossible in either order. ``record_sale_return`` consumes only
the Sale's **pending deduction** (BR-030): ``pending = -SUM(delta)`` over
that Sale's ``sale``/``sale_modification``/``sale_return``/``sale_cancellation``
deltas in the current control generation. ``register_entry(origin="sale_return")``
consumes only ``prior_quota = prior_deduction - reentered``, where
``prior_deduction = -SUM(delta)`` over the same lifecycle kinds in
*closed* generations and ``reentered`` is the sum of ``receipt`` rows
already linked to the Sale; its cap is additionally bounded by
``outstanding = pending + prior_quota``, so a negative pending (an edit
that restocked in the current generation) can never let the entry bring
back more than the Sale still owes physically. Both formulas are scoped
*by name* (``PENDING_DEDUCTION_KINDS``), so a ``receipt`` row carrying a
``sale`` commercial reference can never leak into the arithmetic. The
cancellation's restitution is part of that lifecycle too (ADR 0021): once
the generation closes, the ``sale_cancellation`` delta reduces
``prior_deduction``, so the entry door cannot re-enter units that already
came back. A Sale
with no prior deduction is refused by the entry door with
``EntryCurrentGenerationSaleError`` - those units belong to
``record_sale_return``, and reporting an exhausted quota there would
misname the reason. A return whose deduction belongs to a closed
generation is refused by ``record_sale_return`` with
``PriorGenerationReturnError`` rather than pretending otherwise: that
merchandise re-enters stock through the ``sale_return`` origin of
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

The consistency door is the ledger's read side. ``check_stock_consistency``
classifies one Product's balance against its movement chain in a single
lock-free statement, auditing the verdict on the Product's timeline:
``consistent``, or the one repairable case (``balance_divergence``, the
cached balance disagreeing with the ledger while the chain itself is
coherent), or an incident (``chain_corruption``, ``orphan_movements``).
``repair_stock_balance`` is the one and only path that may rewrite a
balance without appending a movement - explicitly, permission-gated on
``inventory.adjust``, attributed, audited, and refusing incidents with
``StockLedgerCorruptError`` instead of picking a number. There is no
automatic repair anywhere: the ledger is evidence, and history is never
rewritten to make a repair possible.

The per-product minimum is configuration, not stock (FR-034 / BR-034).
``set_minimum_level`` is its only write path: gated on
``inventory.configure``, judged by its own typed error rather than the
count one, refusing a Product that is not under active control instead
of creating a ``StockLevel`` just to hold a threshold, a no-op when the
value is unchanged, and audited as ``STOCK_MINIMUM_LEVEL_CHANGED`` in
the same transaction as the update. It takes the same row lock as the
movement writers, which is also what lets it survive the control cycle:
deactivation freezes that row and a reactivation reuses it, so the
threshold set before a pause is the one the new generation starts with.

The sidebar badge's read, ``alert_count``, is not a second classification:
it narrows ``with_stock_state`` to the two states that need attention
(``out_of_stock`` and ``low``) over commercially active Products, so the
badge applies the same state rule the Existencias chips and the dashboard
section speak, with the commercially-active narrowing the alert scope
requires.

The Vendor-facing read, ``available_balances``, is the informational side
of the sale flow: it returns the balance of the whole Product set in one
statement, and only for Products under active control, because a Product
without control has no known stock to show - it is absent from the map,
never mapped to zero. It reserves nothing: a cart line may exceed the
balance, the number may move between two reads, and the authoritative
check remains the sale service's shortfall rejection at confirmation.

Concurrency note: all movement writers take the Product's ``StockLevel``
row lock first, per the global lock order (Client -> Sale -> StockLevel
by ascending Product -> ReceiptSequence, ADR 0016); the per-product
``seq`` is therefore computed under that lock and cannot fork. The
one case a lock cannot cover - two concurrent *first* activations, where
no row exists to lock yet - is resolved by the one-to-one uniqueness on
``(product)``: the losing INSERT's SQLSTATE 23505 against exactly that
rule is translated to the same domain error a sequential double
activation raises, and any other integrity failure propagates as itself.
"""

from __future__ import annotations

import uuid
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any, cast

from django.db import IntegrityError, OperationalError, connection, models, transaction
from django.db.models import (
    Case,
    CharField,
    F,
    IntegerField,
    Max,
    Q,
    QuerySet,
    Sum,
    Value,
    When,
)

from apps.accounts.models import User
from apps.accounts.permissions import has_permission
from apps.audit.models import AuditLog
from apps.audit.services import log_action
from apps.inventory.exceptions import (
    EntryCurrentGenerationSaleError,
    EntryDeductionNotFoundError,
    EntryExceedsReentryQuotaError,
    EntryNoteRequiredError,
    EntrySaleNotFoundError,
    EntrySaleReferenceNotAllowedError,
    EntrySaleReferenceRequiredError,
    InsufficientStockError,
    InvalidEntryOriginError,
    InvalidMinimumLevelError,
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
    StockLedgerCorruptError,
    StockShortfall,
)
from apps.inventory.models import (
    PENDING_DEDUCTION_KINDS,
    UNIQUE_OPERATION_PRODUCT_CONSTRAINT,
    ConsistencyVerdict,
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
#: (``inventory.adjust``); the consistency check only *reads* the ledger
#: and its verdict (``inventory.view``, whose first consuming service
#: this ticket ships), while repairing a divergent balance is a manual
#: write and therefore rides ``inventory.adjust``.
INVENTORY_CONFIGURE_CODENAME = "inventory.configure"
INVENTORY_ADJUST_CODENAME = "inventory.adjust"
INVENTORY_VIEW_CODENAME = "inventory.view"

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

#: The audit field the consistency verdict is reported on: a dotted path
#: (``stock_integrity.<verdict>``) so the Product's timeline names both
#: what was checked and how it came back, following the dotted-path
#: precedent of ``permission.<codename>`` on permission changes. The
#: before/after values carry the stored balance and the ledger sum.
STOCK_INTEGRITY_FIELD = "stock_integrity"

#: The audit field a minimum change reports its before/after on: the
#: Product's configured threshold. Deliberately neither
#: ``STOCK_QUANTITY_FIELD`` (a minimum change moves no stock) nor
#: ``STOCK_CONTROL_FIELD`` (it opens and closes no generation), so the
#: timeline reads it as the configuration event it is (BR-034).
STOCK_MINIMUM_FIELD = "stock_min_level"


class StockState(models.TextChoices):
    """The single stock-state vocabulary every surface classifies with (FR-044).

    Four values, decided once here and reused by the Existencias list, its
    chip counters, the sidebar badge, the dashboard counters and the Vendor
    availability, so no surface ever invents its own comparison between a
    quantity and a minimum. ``UNCONTROLLED`` is a fact about the *control*
    and never about the quantity: it covers both "the Product never had a
    balance row" and "the row exists with control deactivated" (the frozen
    balance stays readable but is unknown as stock), which is why a Product
    without active control is never ``out_of_stock``. The Spanish labels
    travel with the values, so a screen renders the very words the domain
    decides with.
    """

    UNCONTROLLED = "uncontrolled", "Sin control"
    OUT_OF_STOCK = "out_of_stock", "Agotado"
    LOW = "low", "Existencia baja"
    NORMAL = "normal", "Normal"


def stock_state(
    quantity: int | None,
    min_level: int | None,
    *,
    is_control_active: bool,
) -> StockState:
    """Classify one balance - the definition every surface reuses.

    The control flag is evaluated first and short-circuits, so an absent
    balance is never read as a zero balance: "no control" and "out of
    stock" stay different facts wherever they are rendered. A minimum of
    ``0`` (or none at all) never warns - only a controlled zero reports
    ``out_of_stock`` - and a quantity at or below a positive minimum is
    ``low``.

    Args:
        quantity: The balance in whole units, or None when the Product has
            no balance row.
        min_level: The configured minimum, or None when the Product has no
            balance row.
        is_control_active: The control flag (``StockLevel.is_active``) of
            the balance row; False also means "no row at all".

    Returns:
        The state of that balance, one of the four vocabulary values.
    """
    if not is_control_active:
        return StockState.UNCONTROLLED
    if quantity == 0:
        return StockState.OUT_OF_STOCK
    if (
        quantity is not None
        and min_level is not None
        and min_level > 0
        and quantity <= min_level
    ):
        return StockState.LOW
    return StockState.NORMAL


def with_stock_state(queryset: QuerySet[Product]) -> QuerySet[Product]:
    """Annotate the same classification in SQL, plus its attention rank.

    Lists, chip counters, the badge and the dashboard must count and
    filter states in the database instead of loading every Product to
    classify it in Python, so this annotation is the SQL twin of
    :func:`stock_state`: the two agree by construction and by the parity
    matrix in ``apps/inventory/tests/test_services.py``. The control flag
    is again evaluated first (``stock_level`` is left-joined, so "no row"
    and "row deactivated" annotate identically), and ``min_level == 0``
    can never yield ``low`` because the threshold guard excludes it
    explicitly rather than relying on the ordering of the branches.

    ``stock_state_rank`` orders by attention - out of stock first, then
    low, then normal, then uncontrolled - deriving that order from the
    state instead of restating the classification, so the two cannot
    drift. It is a companion of the state, not a second vocabulary: it is
    not part of the public read API and only a list's ordering consumes
    it.

    Args:
        queryset: The Product queryset to annotate.

    Returns:
        The same queryset with ``stock_state`` and ``stock_state_rank``
        annotated.
    """
    classified = queryset.annotate(
        stock_state=Case(
            When(stock_level__isnull=True, then=Value(StockState.UNCONTROLLED)),
            When(stock_level__is_active=False, then=Value(StockState.UNCONTROLLED)),
            When(stock_level__quantity=0, then=Value(StockState.OUT_OF_STOCK)),
            When(
                Q(stock_level__min_level__gt=0)
                & Q(stock_level__quantity__lte=F("stock_level__min_level")),
                then=Value(StockState.LOW),
            ),
            default=Value(StockState.NORMAL),
            output_field=CharField(),
        )
    )
    return classified.annotate(
        stock_state_rank=Case(
            When(stock_state=StockState.OUT_OF_STOCK, then=Value(0)),
            When(stock_state=StockState.LOW, then=Value(1)),
            When(stock_state=StockState.NORMAL, then=Value(2)),
            When(stock_state=StockState.UNCONTROLLED, then=Value(3)),
            output_field=IntegerField(),
        )
    )


#: The two states the alert surfaces denounce (FR-045): a Product under
#: active control, commercially active, with no units on the shelf or at or
#: below its minimum. Declared once so the sidebar badge and the dashboard
#: section cannot draw their alert counters from different state sets.
ALERT_STOCK_STATES: tuple[StockState, ...] = (
    StockState.OUT_OF_STOCK,
    StockState.LOW,
)


def alert_count() -> int:
    """Count the Products that require attention, for the shell's badge (FR-045).

    The population is the one the alert surfaces share: a Product whose
    control is active, that is commercially active, and whose state is
    ``out_of_stock`` or ``low``. Both exclusions are structural rather than a
    second comparison here - the annotation classifies a Product without
    active control as ``uncontrolled`` (never ``out_of_stock``) and the
    queryset narrows to ``Product.is_active=True`` - so a commercially
    inactive Product with a critical balance keeps its state in Existencias
    but never makes the badge light up.

    Read-only and deliberately ungated, like ``is_control_active``: the only
    production caller is the shell's sidebar tag, which reaches it only after
    ``sidebar_groups_for`` resolved the viewer's ``inventory.view`` and
    rendered the Inventario entry. The count is a non-sensitive aggregate -
    it names no Product - and the route behind that entry stays server-gated
    with ``inventory.view``, so hiding the number was never the only control.
    A new caller owns that authorization decision itself; this read does not
    guess it from an actor. It costs one aggregate statement and writes
    nothing.

    Returns:
        The number of Products requiring attention, zero included.
    """
    # Same django-stubs blind spot as the list: the classification is an
    # annotation, not an attribute of Product's declared fields.
    classified = cast(
        QuerySet[Any], with_stock_state(Product.objects.filter(is_active=True))
    )
    return classified.filter(stock_state__in=ALERT_STOCK_STATES).count()


def available_balances(products: Iterable[Product]) -> dict[uuid.UUID, int]:
    """Return the balance of every Product under active control, in one read.

    The centralized availability read the Vendor sale flow consumes (FR-044,
    BR-033, S10 of the inventory UI specification): the product list renders
    it next to each Product and the cart summary derives both of its figures
    from it, always for the whole set at once and never per Product. Only
    Products whose control is active are present in the map: a Product with
    no balance row, or with control deactivated, has no *known* stock, so it
    is absent instead of mapped to ``0`` - the same reason Existencias
    renders "Sin control" rather than a zero.

    It is information, not a reservation: nothing is held, nothing is
    decremented, and the value is simply the balance at the instant of the
    query. A cart may therefore exceed it, and the sale service's shortfall
    rejection at confirmation stays the authority.

    Read-only and deliberately ungated, like ``is_control_active`` and
    ``alert_count``: the sale flow rides on the sale permissions (BR-033)
    and the Vendor learns nothing sensitive - a unit count for a catalog
    they may already sell. A new caller owns its own authorization decision.

    Args:
        products: The Products whose balances are being read.

    Returns:
        A map of Product id to balance in whole units, containing only the
        Products under active control. Empty when ``products`` is empty,
        without paying a query.
    """
    product_ids = [product.pk for product in products]
    if not product_ids:
        return {}
    rows = StockLevel.objects.filter(
        product_id__in=product_ids, is_active=True
    ).values_list("product_id", "quantity")
    return dict(rows)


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


def _validate_minimum_level(min_level: int) -> None:
    """Reject a minimum that is not a whole, non-negative number of units.

    The minimum is a threshold the business chooses (FR-034), not a count
    of what is on the shelf: a negative one would classify no stock at
    all and a fractional one would have to be rounded or truncated, which
    must never happen silently. ``bool`` is rejected even though it is an
    ``int`` subclass, matching the sale-quantity rule.

    Args:
        min_level: The submitted minimum.

    Raises:
        InvalidMinimumLevelError: If ``min_level`` is negative, fractional
            or not an ``int`` at all - never the count error, which would
            speak of a count the caller never entered.
    """
    if type(min_level) is not int or min_level < 0:
        raise InvalidMinimumLevelError(min_level)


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

    The guard every manual stock write starts from, shared so entries
    (either origin), losses, corrections, sale returns and the minimum
    configuration judge the control state against one definition instead
    of five copies: lock the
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


def _is_stock_level_product_uniqueness_violation(exc: IntegrityError) -> bool:
    """Return whether ``exc`` is the ``StockLevel.product`` one-to-one tripping.

    A concurrent *first* activation has no balance row to lock, so the
    race is decided by the database: the loser's INSERT violates the
    unique rule on ``inventory_stocklevel.product_id`` with SQLSTATE
    ``23505``. Django's wrapper drops the code and the diagnostics, so
    they are read from the original psycopg error (or the exception
    itself). The rule is that table's only unique constraint - Django
    emits it inline from the ``OneToOneField``, so PostgreSQL names it and
    the name is not the codebase's to pin - which is why the diagnostics
    are matched on the table rather than on a constraint name no migration
    declares. Any other integrity error is a genuine bug and must keep
    bubbling up instead of masquerading as an already-active control.

    Args:
        exc: The caught database exception.

    Returns:
        True only for the one-to-one unique violation on ``StockLevel``;
        False for anything else.
    """
    for candidate in (exc, exc.__cause__):
        if getattr(candidate, "sqlstate", None) != UNIQUE_VIOLATION_SQLSTATE:
            continue
        diagnostics = getattr(candidate, "diag", None)
        if getattr(diagnostics, "table_name", None) == StockLevel._meta.db_table:
            return True
    return False


def activate_stock_control(
    product: Product,
    *,
    count: int,
    min_level: int | None = None,
    actor: User | None = None,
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
        min_level: Optional alert threshold. A missing value starts a first
            generation at zero and preserves a frozen value on reactivation.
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
            surfaced as this same error. Only that unique violation is
            translated; any other integrity error propagates as itself.
    """
    _require_inventory_permission(actor, INVENTORY_CONFIGURE_CODENAME)
    _validate_count(count)
    if min_level is not None:
        _validate_minimum_level(min_level)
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
            previous_minimum = existing.min_level
            effective_minimum = previous_minimum if min_level is None else min_level
            existing.quantity = count
            existing.min_level = effective_minimum
            existing.control_generation = generation
            existing.is_active = True
            existing.save(
                update_fields=[
                    "quantity",
                    "min_level",
                    "control_generation",
                    "is_active",
                ]
            )
            level = existing
        else:
            frozen_balance = 0
            generation = 1
            previous_minimum = 0
            effective_minimum = 0 if min_level is None else min_level
            # No row exists to lock, so a concurrent first activation is
            # resolved by the one-to-one uniqueness instead.
            try:
                with transaction.atomic():
                    level = StockLevel.objects.create(
                        product=product,
                        quantity=count,
                        min_level=effective_minimum,
                        control_generation=generation,
                        is_active=True,
                    )
            except IntegrityError as exc:
                if not _is_stock_level_product_uniqueness_violation(exc):
                    raise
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
        if effective_minimum != previous_minimum:
            log_action(
                user=actor,
                action=AuditLog.Action.STOCK_MINIMUM_LEVEL_CHANGED,
                entity_type=PRODUCT_ENTITY_TYPE,
                entity_id=product.pk,
                field=STOCK_MINIMUM_FIELD,
                old_value=previous_minimum,
                new_value=effective_minimum,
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


@dataclass(frozen=True)
class MinimumLevelResult:
    """One ``set_minimum_level`` call: the balance row and whether it moved.

    The whole answer travels as data so a caller reports exactly what the
    call did. ``changed`` is decided *under the row lock*, inside the
    transaction that performed (or declined) the write: BR-034's no-op is a
    fact of the service, so a screen can say "the minimum did not change"
    without peeking at the value beforehand and re-deriving the rule outside
    the transaction that owns it.

    Attributes:
        level: The Product's balance row, carrying the effective minimum.
        changed: False for the idempotent no-op (nothing written, nothing
            audited), True when this call stored the value.
    """

    level: StockLevel
    changed: bool


def set_minimum_level(
    product: Product, *, min_level: int, actor: User | None = None
) -> MinimumLevelResult:
    """Set a Product's minimum stock level (FR-034 / BR-034).

    The one write path for the per-product minimum, and it is *configuration*
    rather than stock: no movement is appended, the balance does not move, and
    a ``StockLevel`` is never created just to hold a threshold - a Product
    that is not under active control is refused with the shipped
    inactive-control error instead. The whole act - the update and its
    ``STOCK_MINIMUM_LEVEL_CHANGED`` audit row - commits or rolls back
    together, and an unchanged value is an idempotent no-op that writes
    nothing and audits nothing.

    The result carries whether this call actually wrote, decided under the
    row lock rather than by any caller peeking at the value beforehand: a
    no-op is BR-034's fact to report, so a screen can say "the minimum did
    not change" without re-deriving the rule outside the transaction that
    owns it.

    The threshold lives on the balance row, which is exactly why it survives
    the control cycle: deactivation freezes that row and a reactivation reuses
    it, so the minimum configured before a pause is the one the new
    generation starts with.

    Args:
        product: The Product whose minimum is being configured.
        min_level: Whole units, greater than or equal to zero.
        actor: The Administrator configuring it (audit and permission).

    Returns:
        The balance row carrying the effective minimum, plus whether this
        call changed it.

    Raises:
        InventoryPermissionDeniedError: If ``actor`` is None or does not
            hold ``inventory.configure``.
        InvalidMinimumLevelError: If ``min_level`` is not a whole,
            non-negative number.
        StockControlInactiveError: If the Product has no active control -
            the minimum is set only while control is active (FR-043).
    """
    _require_inventory_permission(actor, INVENTORY_CONFIGURE_CODENAME)
    _validate_minimum_level(min_level)
    with transaction.atomic():
        # Lock the balance row so a concurrent movement, reactivation or
        # second configuration cannot interleave between the read and the
        # commit (the global lock order puts StockLevel here, after Sale).
        level = _locked_active_level(product)
        if level.min_level == min_level:
            return MinimumLevelResult(level=level, changed=False)
        previous = level.min_level
        level.min_level = min_level
        level.save(update_fields=["min_level"])
        log_action(
            user=actor,
            action=AuditLog.Action.STOCK_MINIMUM_LEVEL_CHANGED,
            entity_type=PRODUCT_ENTITY_TYPE,
            entity_id=product.pk,
            field=STOCK_MINIMUM_FIELD,
            old_value=previous,
            new_value=min_level,
        )
    return MinimumLevelResult(level=level, changed=True)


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


def _lock_stock_levels(product_ids: list[uuid.UUID]) -> list[StockLevel]:
    """Lock the active balances, translating PostgreSQL contention (ADR 0016).

    One seam behind every sale-derived writer: a lock timeout (``55P03``) or
    a detected deadlock (``40P01``) becomes the retryable
    ``StockContentionError``, while any other database failure propagates as
    itself. Translating anything else would launder a genuine bug into a
    "try again" that cannot succeed.

    Args:
        product_ids: The Product identifiers whose balances are being locked.

    Returns:
        The locked, active ``StockLevel`` rows in ascending Product order; a
        Product without active control is simply absent.

    Raises:
        StockContentionError: On a lock timeout or a deadlock; retryable.
    """
    try:
        return _acquire_stock_locks(product_ids)
    except OperationalError as exc:
        if _sqlstate_of(exc) in CONTENTION_SQLSTATES:
            raise StockContentionError() from exc
        raise


def _append_sale_movement(
    level: StockLevel,
    *,
    product: Product,
    kind: StockMovementKind,
    delta: int,
    sale: Sale,
    actor: User | None,
) -> StockMovement:
    """Append one sale-derived movement and move the locked balance with it.

    Registration, modification and cancellation all record their physical
    change as the same shape: a movement tied to the Sale, its actor and the
    balance's control generation, with no note and no ``STOCK_*`` audit row
    (the sale's own audit action is the evidence). The caller holds the
    ``StockLevel`` row lock, so ``seq`` cannot fork and the balance cannot
    move underneath it.

    Args:
        level: The locked, active ``StockLevel`` being moved.
        product: The Product whose balance is being moved.
        kind: The sale-derived kind the operation records.
        delta: Signed physical change (positive = stock back on the shelf).
        sale: The Sale the movement participates in.
        actor: The User performing the operation, recorded as the author.

    Returns:
        The persisted ``StockMovement``.
    """
    balance_after = level.quantity + delta
    movement = StockMovement.objects.create(
        product=product,
        kind=kind,
        delta=delta,
        balance_after=balance_after,
        seq=_next_seq(product),
        control_generation=level.control_generation,
        sale=sale,
        actor=actor,
    )
    level.quantity = balance_after
    level.save(update_fields=["quantity"])
    return movement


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

    levels = _lock_stock_levels(product_ids)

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
        movements.append(
            _append_sale_movement(
                level,
                product=products[product_id],
                kind=StockMovement.Kind.SALE,
                delta=-requested,
                sale=sale,
                actor=actor,
            )
        )
    return movements


def _apply_sale_stock_movements(
    sale: Sale,
    requested_deltas: Iterable[tuple[Product, int]] | None,
    *,
    kind: StockMovementKind,
    actor: User | None,
) -> list[StockMovement]:
    """Lock, cap and append the movements one sale-derived operation implies.

    The single reconciliation writer behind modification and cancellation
    (ADR 0016 / ADR 0021). The two operations differ only in what they ask
    for, so they share every step that must not diverge: aggregate the
    requested deltas per Product, drop the zero nets, lock the active
    ``StockLevel`` rows in ascending Product order, recompute the Sale's
    pending under that lock in one grouped read, apply the cap, and append
    the movements with their balance updates. It emits no ``STOCK_*`` audit
    row: the evidence is the Sale's own semantic action and the movement's
    actor and reference.

    A requested positive delta ``R`` is a restock, and it is limited to the
    pending ``P`` the Sale still has deducted for that Product in the
    generation in force: ``max(0, min(R, P))``. This is what prevents a
    current-generation edit from returning units the Sale never took out
    (a Sale registered before control was activated, a prior return, or an
    inherited historical over-restock) and from driving the pending
    negative. A requested negative delta is a deduction and is not capped by
    ``P``; it keeps the physical availability check. A net zero, or an
    applied zero, writes nothing at all.

    ``requested_deltas=None`` is the cancellation's request: the caller
    wants every unit still pending, so the candidate Products are read from
    the Sale's lifecycle movements and each applied delta is
    ``max(0, P)``. The candidate set is stable before the lock because the
    Sale row is already locked by the cancellation and returns or entries
    only touch Products already in that set.

    Callers must run inside their own ``transaction.atomic()`` block and
    must already hold the Sale row lock, so the global order
    ``Sale -> StockLevel by ascending Product`` is preserved. The balance
    rows are locked before the pending is read, so a concurrent return
    cannot slip between the read and the write, and every negative delta is
    judged against the balance before the first movement is appended, so a
    shortfall rejects the whole caller transaction.

    Args:
        sale: The Sale whose operation is moving stock; every movement
            references it.
        requested_deltas: ``(Product, physical delta)`` pairs - positive for
            stock coming back, negative for stock leaving - or ``None`` to
            request the Sale's whole current-generation pending.
        kind: The movement kind the operation records.
        actor: The User performing the operation, recorded as the author.

    Returns:
        The persisted movements, one per controlled Product whose applied
        delta was non-zero, in ascending Product id order.

    Raises:
        InsufficientStockError: For a requested negative delta that exceeds
            the locked balance; the error names every deficient Product and
            its shortfall.
        StockContentionError: If a stock lock could not be taken within the
            short lock timeout (``55P03``) or a deadlock was detected
            (``40P01``); retryable, and the caller's whole transaction rolls
            back.
    """
    requested: dict[uuid.UUID, int] = {}
    products: dict[uuid.UUID, Product] = {}
    if requested_deltas is None:
        product_ids = sorted(
            StockMovement.objects.filter(sale=sale, kind__in=PENDING_DEDUCTION_KINDS)
            .values_list("product_id", flat=True)
            .distinct()
        )
    else:
        for product, delta in requested_deltas:
            products[product.pk] = product
            requested[product.pk] = requested.get(product.pk, 0) + delta
        # Ascending Product id is the global lock order (ADR 0016); a
        # Product whose net change is zero never takes a lock at all.
        product_ids = sorted(pid for pid, delta in requested.items() if delta)
    if not product_ids:
        return []

    levels = _lock_stock_levels(product_ids)
    if not levels:
        return []
    levels_by_product = {level.product_id: level for level in levels}

    if requested_deltas is None:
        products = {
            product.pk: product
            for product in Product.objects.filter(pk__in=levels_by_product)
        }
    else:
        # Every negative delta is judged against the balance before a single
        # movement is written, so a shortfall rejects the caller as a whole.
        shortfalls: list[StockShortfall] = []
        for product_id in product_ids:
            level = levels_by_product.get(product_id)
            delta = requested[product_id]
            if level is None or delta >= 0:
                continue
            wanted = -delta
            available = level.quantity
            if wanted > available:
                shortfalls.append(
                    StockShortfall(
                        product_name=products[product_id].name,
                        requested=wanted,
                        available=available,
                        shortfall=wanted - available,
                    )
                )
        if shortfalls:
            raise InsufficientStockError(shortfalls)

    pending = _pending_deductions_by_product(sale, levels_by_product)

    applied: dict[uuid.UUID, int] = {}
    for product_id in product_ids:
        if product_id not in levels_by_product:
            continue
        if requested_deltas is None:
            units = max(0, pending.get(product_id, 0))
        else:
            delta = requested[product_id]
            units = (
                max(0, min(delta, pending.get(product_id, 0))) if delta > 0 else delta
            )
        if units:
            applied[product_id] = units

    movements: list[StockMovement] = []
    for product_id in sorted(applied):
        movements.append(
            _append_sale_movement(
                levels_by_product[product_id],
                product=products[product_id],
                kind=kind,
                delta=applied[product_id],
                sale=sale,
                actor=actor,
            )
        )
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
    represents. Reducing a line (or dropping it) restocks a positive delta;
    adding a line (or increasing one) deducts a negative one; a line left
    alone contributes nothing, so no movement is invented for stock that
    never moved. What lands is one ``sale_modification`` movement per
    controlled Product - tagged with the Sale and the acting User - in the
    *same* transaction as the Sale's new items, their audit rows and its
    bumped version: the edit and its stock either both land or neither does
    (BR-029).

    The positive side is capped by the Sale's current-generation pending
    ``P``: ``max(0, min(R, P))`` (ADR 0021). A reduction therefore restocks
    only units the Sale actually took out and has not already returned, and
    a current-generation edit can no longer drive the pending negative. The
    applied physical delta may be smaller than the commercial correction -
    or zero, in which case no movement is written at all - while the
    ``SALE_MODIFIED`` rows still record the full commercial change. The
    negative side keeps the physical availability check and is not bounded
    by ``P``.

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
        Product whose applied delta was non-zero, in ascending Product id
        order.

    Raises:
        InsufficientStockError: If an increase exceeds the available balance;
            the error names each deficient Product and its shortfall, and the
            caller's whole modification is rejected.
        StockContentionError: If a stock lock could not be taken within the
            short lock timeout (``55P03``) or a deadlock was detected
            (``40P01``); retryable.
    """
    return _apply_sale_stock_movements(
        sale,
        changes,
        kind=StockMovement.Kind.SALE_MODIFICATION,
        actor=actor,
    )


def restitute_stock_for_sale_cancellation(
    sale: Sale, *, actor: User | None
) -> list[StockMovement]:
    """Restitute the current-generation pending a cancelled Sale still deducts.

    Cancelling a Sale is, physically, removing every line of it (ADR 0021):
    the units the Sale still has out in the control generation in force walk
    back into the warehouse, one positive ``sale_cancellation`` movement per
    Product, computed as ``max(0, pending)`` from the ledger - never from the
    commercial quantities, because a Sale registered before control was
    activated deducted nothing and must not invent stock. It shares the
    reconciliation writer with modification, so both operations apply the
    same cap and the same lock discipline.

    The read side and the write side share the pending formula
    (``PENDING_DEDUCTION_KINDS``): a cancellation participates in the
    lifecycle, so once its generation closes it reduces ``prior_deduction``
    and the closed-generation entry quota cannot re-enter units that already
    came back. Closed generations are never restituted here - their fresh
    count already re-established physical reality - and a Product whose
    control is inactive receives no movement at all and no debt for a later
    reactivation.

    This runs inside the caller's cancellation transaction, after the Sale
    row lock (the global lock order puts ``StockLevel`` here) and before the
    status change, so the ledger, the balance, the Sale's new state and its
    ``SALE_CANCELLED`` audit rows commit together or not at all. It opens no
    transaction of its own. It emits no ``STOCK_*`` audit row: the evidence
    is the Sale's own cancellation rows plus the movement's actor and Sale
    reference (ADR 0021).

    Args:
        sale: The Sale being cancelled; the row must already be locked by the
            caller.
        actor: The User cancelling the Sale, recorded as the movement author.

    Returns:
        The persisted ``sale_cancellation`` movements, one per controlled
        Product whose current-generation pending was positive, in ascending
        Product id order. Empty when the Sale deducted nothing in the
        generation in force or no Product is under active control.

    Raises:
        StockContentionError: If a stock lock could not be taken within the
            short lock timeout (``55P03``) or a deadlock was detected
            (``40P01``); retryable, and the caller's whole cancellation rolls
            back.
    """
    return _apply_sale_stock_movements(
        sale,
        None,
        kind=StockMovement.Kind.SALE_CANCELLATION,
        actor=actor,
    )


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
    the return, and the prior-generation quota, bounded by what the Sale
    still owes physically. Its movement is still a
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
        EntryCurrentGenerationSaleError: (sale-linked) If the Sale's
            deduction sits entirely in the generation in force, so there
            is no closed-generation deduction this door may re-enter.
        EntryExceedsReentryQuotaError: (sale-linked) If ``quantity``
            exceeds the units still able to re-enter for that Sale.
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
    of this Product is real, then that the deduction it is re-entering
    belongs to a *closed* generation, then the quota. That last pair is
    the separation this door enforces: ``prior_deduction`` is the Sale's
    net deduction in generations before the one in force, and a Sale
    whose deduction lives only in the current generation is refused with
    ``EntryCurrentGenerationSaleError`` - those units are
    ``record_sale_return``'s to return, and the entry door must never
    consume the current pending. The quota itself is
    ``max(0, min(prior_quota, outstanding))``, so a restocking edit that
    left the pending negative cannot let the entry bring back more than
    the Sale still owes physically. The lock is what makes all of it
    trustworthy against a concurrent writer: two entries for the same
    Product cannot both judge against the same remaining units, because
    the second one waits for the first one's committed receipt.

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
        EntryCurrentGenerationSaleError: If the Sale's deduction of this
            Product sits entirely in the generation in force, so there is
            no prior-generation deduction this door may re-enter.
        EntryExceedsReentryQuotaError: If ``quantity`` exceeds the units
            still able to re-enter for that Sale and Product.
    """
    with transaction.atomic():
        level = _locked_active_level(product)
        if not Sale.objects.filter(pk=sale.pk).exists():
            raise EntrySaleNotFoundError(product.name, sale.pk)
        if not _lifecycle_movements(sale, product).exists():
            raise EntryDeductionNotFoundError(product.name, sale.pk)
        prior_deduction = _prior_generation_deduction(
            sale, product, level.control_generation
        )
        if prior_deduction == 0:
            raise EntryCurrentGenerationSaleError(product.name, sale.pk)
        quota = _linked_entry_quota(sale, product, level.control_generation)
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


def _current_generation(product: Product) -> int | None:
    """Return the control generation in force for ``product``, if any.

    ``None`` means the Product has no ``StockLevel`` at all (it was never
    counted), which every reader treats as "no generation to judge
    against" rather than as generation zero.
    """
    return (
        StockLevel.objects.filter(product=product)
        .values_list("control_generation", flat=True)
        .first()
    )


def _deduction_in_generation(sale: Sale, product: Product, generation: int) -> int:
    """Return that Sale's net deduction of ``product`` in one generation.

    The negated sum of the lifecycle kinds' deltas (``PENDING_DEDUCTION_KINDS``)
    stamped with ``generation``: what the Sale took out of this Product and
    has not given back through a ``sale_return`` inside that generation. It
    is the shared arithmetic behind ``pending_deduction`` (generation in
    force) and the prior-generation deduction (every earlier generation).
    """
    total = (
        _lifecycle_movements(sale, product)
        .filter(control_generation=generation)
        .aggregate(total=Sum("delta"))["total"]
    )
    return -(total or 0)


def _pending_deductions_by_product(
    sale: Sale, levels_by_product: dict[uuid.UUID, StockLevel]
) -> dict[uuid.UUID, int]:
    """Return each Product's current-generation pending in one grouped read.

    The batch form of ``_deduction_in_generation``: one statement groups the
    Sale's lifecycle deltas by Product and generation, and only the row that
    matches the locked balance's generation becomes that Product's pending.
    A Product with no lifecycle movement in the generation in force is
    absent (its pending is zero), which is what keeps a Sale registered
    before control was activated from inventing a restitution.

    Callers must hold the ``StockLevel`` rows, so the generation and the
    amounts they read cannot move underneath them.

    Args:
        sale: The Sale whose pending dedications are being read.
        levels_by_product: The locked, active balances keyed by Product.

    Returns:
        ``{product_id: pending}`` for the Products with lifecycle rows in
        their current generation; the value may be negative when historical
        restocks exceeded the deduction.
    """
    totals = (
        StockMovement.objects.filter(
            sale=sale,
            product_id__in=levels_by_product,
            kind__in=PENDING_DEDUCTION_KINDS,
        )
        .values("product_id", "control_generation")
        .annotate(total=Sum("delta"))
    )
    pending: dict[uuid.UUID, int] = {}
    for row in totals:
        level = levels_by_product[row["product_id"]]
        if row["control_generation"] != level.control_generation:
            continue
        pending[row["product_id"]] = -(row["total"] or 0)
    return pending


def _prior_generation_deduction(
    sale: Sale, product: Product, current_generation: int
) -> int:
    """Return that Sale's net deduction of ``product`` in closed generations.

    ``prior_deduction = -SUM(delta)`` over the Sale's lifecycle movements
    stamped with a generation *earlier* than ``current_generation``. A
    ``sale_return`` that landed while those generations were in force is
    inside the sum, so it already reduced the net deduction: those units
    came back then and cannot be counted as still out now. The linked
    entry door consumes exactly this number (minus the reentries), never
    the current generation's pending.
    """
    total = (
        _lifecycle_movements(sale, product)
        .filter(control_generation__lt=current_generation)
        .aggregate(total=Sum("delta"))["total"]
    )
    return -(total or 0)


def _reentered_quantity(sale: Sale, product: Product) -> int:
    """Return the units already re-entered through ``receipt`` rows of that Sale.

    Generation-wide on purpose: a linked entry is stamped with the
    generation in force when it is written, and later generations must
    keep counting it. Scoping it to the current generation would forget
    an entry as soon as control closed and reopened, and the next entry
    could re-enter the same units a second time.
    """
    total = StockMovement.objects.filter(
        sale=sale, product=product, kind=StockMovement.Kind.RECEIPT
    ).aggregate(total=Sum("delta"))["total"]
    return total or 0


def _linked_entry_quota(sale: Sale, product: Product, current_generation: int) -> int:
    """Return the units a sale-linked entry may still re-enter.

    Two ceilings, both enforced by this single number:

    - ``prior_quota = prior_deduction - reentered``: only deductions from
      *closed* generations that have not already walked back in. This is
      what keeps the entry door from consuming the current generation's
      pending, which belongs to ``record_sale_return``.
    - ``outstanding = pending + prior_quota``: everything the Sale still
      owes physically. A restocking edit in the current generation leaves
      a negative pending, and without this ceiling the entry could bring
      back more than the Sale still has out in the world.

    The result is clamped at zero, so a negative quota (a Sale whose edits
    left it owing nothing, or owing less than nothing) refuses every entry
    instead of turning into a positive allowance.
    """
    prior_quota = _prior_generation_deduction(
        sale, product, current_generation
    ) - _reentered_quantity(sale, product)
    outstanding = (
        _deduction_in_generation(sale, product, current_generation) + prior_quota
    )
    return max(0, min(prior_quota, outstanding))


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

    Scoped to the lifecycle kinds *by name* (ADR 0016's subtle
    invariant): a ``receipt`` carrying the Sale as commercial origin is
    deliberately outside this queryset, so every reader of lifecycle
    participation - the pending-deduction seam, the writer's generation
    guard, and the entry quota's prior-generation deduction - shares one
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
    ``sale_modification``, ``sale_return`` and ``sale_cancellation``
    movements for this Product in the control generation currently in
    force. It is therefore the authority for what a physical return may
    consume, and it is exposed as its own read seam because the cap it
    feeds is a business rule other callers - a future screen showing "what
    could still be returned", a reconciliation report - must read from one
    place instead of re-deriving.

    Two consequences the scoping is designed to produce. A ``receipt``
    row carrying a ``sale`` commercial reference never contributes (the
    formula is scoped to the lifecycle kinds by name, ADR 0016), so a
    physical entry can never claim the Sale's merchandise left again. And
    a Sale whose deductions all sit in a *closed* generation computes to
    zero here: that history belongs to a generation that is over, and
    nothing that happens now may pretend otherwise.

    This is the cap of ``record_sale_return`` and of nothing else: the
    sale-linked entry door consumes ``sale_linked_entry_quota`` (the
    closed-generation deduction, never this number), so the two doors
    cannot spend the same units.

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
    current_generation = _current_generation(product)
    if current_generation is None:
        return 0
    return _deduction_in_generation(sale, product, current_generation)


def sale_linked_entry_quota(sale: Sale, product: Product) -> int:
    """Units the sale-linked entry door may still re-enter (BR-031).

    The read seam for the second return door, mirroring
    ``pending_deduction`` for the first: an entry against a Sale may bring
    back only what that Sale deducted in *closed* generations and has not
    already re-entered (``prior_quota``), additionally bounded by
    everything the Sale still owes physically
    (``outstanding = pending + prior_quota``). The result is
    ``max(0, min(prior_quota, outstanding))``, so a negative pending (a
    restocking edit in the current generation) narrows the entry instead
    of widening it, and a Sale that owes nothing refuses every entry.

    The value is the cap only: the entry service still distinguishes
    ``prior_deduction == 0`` (a Sale whose deduction lives in the current
    generation, refused with ``EntryCurrentGenerationSaleError``) from an
    exhausted quota (``EntryExceedsReentryQuotaError``), because the two
    are different business facts even though both leave zero units able
    to enter.

    Called from a writer it runs under the Product's locked
    ``StockLevel``, so the generation and the reentries it reads cannot
    move underneath the caller.

    Args:
        sale: The Sale the merchandise comes back from.
        product: The Product being re-entered.

    Returns:
        Units still able to re-enter for that Sale and Product; zero when
        the Product has no ``StockLevel``, when the Sale has no
        closed-generation deduction, or when everything already came
        back.
    """
    current_generation = _current_generation(product)
    if current_generation is None:
        return 0
    return _linked_entry_quota(sale, product, current_generation)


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

    What a cancellation restitutes automatically in the current generation,
    this does explicitly for any generation: merchandise physically walking
    back into the warehouse against the Sale it was sold from. The return
    is capped at that Sale's **pending deduction** for this Product (BR-030)
    - units sold and not yet returned in the current control generation -
    so a Product can never be returned twice or in more units than were
    deducted, and a second return is capped by whatever pending remains. An
    over-return raises before anything is written: no movement, no balance
    change, no audit row. A cancelled Sale has already restituted its
    current-generation pending, so its pending is zero and the refusal says
    so.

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


@dataclass(frozen=True)
class ConsistencyCheckResult:
    """One Product's stock consistency verdict and the numbers behind it (ticket 08).

    The check's whole answer travels as data so a caller - the repair,
    a future screen, the audit reader - reports exactly what was
    classified without re-running the statement. ``stored_balance`` is
    the cached ``StockLevel.quantity`` as it was when the statement ran
    (None when the Product has no balance row, which is itself one of
    the unreconcilable cases), and ``ledger_sum`` is ``SUM(delta)`` over
    every movement of the Product: the truth the balance is judged
    against and the number a repair would recompute it to.

    Attributes:
        product: The Product whose ledger was checked.
        verdict: The classification the statement produced.
        stored_balance: The cached balance at check time, or None when
            no balance row exists.
        ledger_sum: The sum of the movement deltas (the invariant's
            right-hand side).
    """

    product: Product
    verdict: ConsistencyVerdict
    stored_balance: int | None
    ledger_sum: int


#: One read-only statement classifying a Product's stock consistency
#: (ticket 08). The ``ordered`` CTE reproduces the ledger's physical
#: chronology - ``(seq, id)``, which every writer assigns in the same
#: transaction that locks the balance row - and attaches each movement's
#: predecessor through ``LAG``; the chain is verified as
#: ``balance_after == predecessor + delta`` for every row, with the
#: predecessor of a generation's first movement being the *previous*
#: generation's last balance (a reactivation bridges the frozen balance
#: through its ``initial`` movement), or zero when the Product's history
#: starts from nothing. The ``facts`` CTE aggregates that chain over the
#: ledger sum in a single row (``BOOL_OR`` without ``GROUP BY``), and the
#: final ``SELECT`` joins the stored balance - a left join, because a
#: movement whose Product has no balance row is itself an incident - and
#: reports the orphan existence check.
#:
#: The orphan predicate covers both unreconcilable flavours: no
#: ``StockLevel`` row exists for the Product, or the movement belongs to
#: a control generation the balance in force does not recognise (the
#: balance froze at its own generation's end; nothing may write past it
#: without reactivation, so such a row can only be the ledger equivalent
#: of an orphaned child).
#:
#: It is deliberately a single statement with no ``FOR UPDATE`` and no
#: writes: it reads the *committed* state while writers are free to move
#: the balance underneath it, so the verdict is a snapshot of what was
#: true when it ran.
_CONSISTENCY_SQL = """
    WITH ordered AS (
        SELECT
            m.id,
            m.delta,
            m.balance_after,
            m.control_generation,
            LAG(m.balance_after) OVER (ORDER BY m.seq, m.id) AS previous_balance_after
        FROM inventory_stockmovement AS m
        WHERE m.product_id = %(product_id)s
    ),
    facts AS (
        SELECT
            COALESCE(SUM(o.delta), 0) AS ledger_sum,
            COALESCE(
                BOOL_OR(
                    o.balance_after
                    <> COALESCE(o.previous_balance_after, 0) + o.delta
                ),
                FALSE
            ) AS chain_broken,
            COUNT(o.id) AS movement_count
        FROM ordered AS o
    )
    SELECT
        f.ledger_sum,
        f.chain_broken,
        f.movement_count,
        l.quantity AS stored_balance,
        EXISTS (
            SELECT 1
            FROM ordered AS o
            LEFT JOIN inventory_stocklevel AS ol ON ol.product_id = %(product_id)s
            WHERE ol.id IS NULL OR o.control_generation > ol.control_generation
        ) AS has_orphans
    FROM facts AS f
    LEFT JOIN inventory_stocklevel AS l ON l.product_id = %(product_id)s
"""


def _classify_consistency(
    *,
    has_orphans: bool,
    chain_broken: bool,
    stored_balance: int | None,
    ledger_sum: int,
) -> ConsistencyVerdict:
    """Turn the statement's facts into one verdict, most severe first.

    The order is the order the repair judges in: orphaned movements or a
    broken chain mean the *ledger* cannot be trusted, so they outrank a
    balance divergence, whose fix (recomputing the balance from the sum
    of the deltas) presupposes a ledger that agrees with itself.

    Args:
        has_orphans: Whether any movement is unreconcilable with the
            balance row (no row at all, or a generation past it).
        chain_broken: Whether any stored resulting balance disagrees
            with predecessor plus delta.
        stored_balance: The cached balance as read, or None when no
            balance row exists.
        ledger_sum: The sum of the movement deltas.

    Returns:
        The single verdict classifying the Product's ledger.
    """
    if has_orphans:
        return ConsistencyVerdict.ORPHAN_MOVEMENTS
    if chain_broken:
        return ConsistencyVerdict.CHAIN_CORRUPTION
    if stored_balance != ledger_sum:
        return ConsistencyVerdict.BALANCE_DIVERGENCE
    return ConsistencyVerdict.CONSISTENT


def _consistency_check(
    product: Product, *, actor: User | None
) -> ConsistencyCheckResult:
    """Run the consistency statement once and audit the verdict it produced.

    The single private seam both public doors share: the check reports a
    verdict, and the repair *must* judge against exactly the same facts
    before it recomputes, so classification logic that only one of them
    performed would be a door the other could disagree with. The caller
    owns the transaction: the verdict audit row written here lands or
    rolls back together with whatever operation triggered the check
    (ticket 08).

    Args:
        product: The Product whose ledger is being classified.
        actor: The User the verdict is attributed to (always - a verdict
            always names who ran it; the permission gate of the public
            door already refused an anonymous caller).

    Returns:
        The classified result, carrying the stored balance and the
        ledger sum the verdict was judged on.

    Raises:
        StockControlInactiveError: If the Product never had stock
            control at all (no balance row and no movements): there is
            nothing to check, and it is not an incident.
    """
    with connection.cursor() as cursor:
        cursor.execute(_CONSISTENCY_SQL, {"product_id": product.pk})
        summary = cursor.fetchone()
    # The ``facts`` CTE has no GROUP BY, so the statement always returns
    # exactly one row; the guard keeps mypy honest about the cursor shape.
    assert summary is not None
    ledger_sum = int(summary[0])
    chain_broken = bool(summary[1])
    movement_count = int(summary[2])
    stored_balance_raw = summary[3]
    has_orphans = bool(summary[4])

    stored_balance = None if stored_balance_raw is None else int(stored_balance_raw)
    if movement_count == 0 and stored_balance is None:
        raise StockControlInactiveError(
            f"'{product.name}' nunca ha tenido control de existencias activo."
        )

    verdict = _classify_consistency(
        has_orphans=has_orphans,
        chain_broken=chain_broken,
        stored_balance=stored_balance,
        ledger_sum=ledger_sum,
    )
    log_action(
        action=AuditLog.Action.STOCK_INTEGRITY_CHECKED,
        entity_type=PRODUCT_ENTITY_TYPE,
        entity_id=product.pk,
        field=f"{STOCK_INTEGRITY_FIELD}.{verdict.value}",
        old_value=stored_balance,
        new_value=ledger_sum,
        user=actor,
    )
    return ConsistencyCheckResult(
        product=product,
        verdict=verdict,
        stored_balance=stored_balance,
        ledger_sum=ledger_sum,
    )


def check_stock_consistency(
    product: Product, *, actor: User | None = None
) -> ConsistencyCheckResult:
    """Classify one Product's balance against its movement ledger (ticket 08).

    The authority on the ``quantity == SUM(delta)`` invariant (ADR
    0016): it *reports*, it never repairs. A coherent ledger whose
    cached balance disagrees (``balance_divergence``) is classified
    repairable and left untouched for ``repair_stock_balance``, while a
    corrupted chain or orphaned movements (``chain_corruption``,
    ``orphan_movements``) are incidents for manual investigation. The
    verdict is audited on the Product's timeline, attributed to the
    actor, so a screen showing a check and the business changes made
    around it share one timeline.

    Requires the ``inventory.view`` catalog permission: reading the
    verdict is a catalogued capability (BR-033), not free knowledge.

    The statement itself takes no locks and writes nothing, so a caller
    running inside its own transaction (a sale, a manual operation) may
    ask for the verdict without serializing against unrelated writers -
    the numbers it gets are the committed ones, and the verdict row
    lands or rolls back with that operation.

    Args:
        product: The Product whose ledger is being checked.
        actor: The Administrator running the check (audit and
            permission).

    Returns:
        The classified result, carrying the stored balance and the
        ledger sum the verdict was judged on.

    Raises:
        InventoryPermissionDeniedError: If ``actor`` is None or does not
            hold ``inventory.view``.
        StockControlInactiveError: If the Product never had stock
            control at all.
    """
    _require_inventory_permission(actor, INVENTORY_VIEW_CODENAME)
    with transaction.atomic():
        return _consistency_check(product, actor=actor)


def repair_stock_balance(product: Product, *, actor: User | None = None) -> StockLevel:
    """Recompute one Product's balance from its movement ledger, explicitly (ticket 08).

    The movement chain is the truth (ADR 0016), so a balance that
    disagrees with it is fixed by rewriting the *balance* to
    ``SUM(delta)`` - the one and only path in the codebase that may do so
    without appending a movement, and never an automatic one: it runs
    under the ``inventory.adjust`` catalog permission (BR-033), it needs
    this explicit call, and it leaves an ``STOCK_ADJUSTMENT_REGISTERED``
    audit row naming the actor and the before/after balance, next to the
    ``STOCK_INTEGRITY_CHECKED`` verdict row the triggered check writes.

    A ledger that disagrees with *itself* has no trustworthy truth to
    recompute from: a broken chain or orphaned movements raise
    ``StockLedgerCorruptError`` and leave everything - balance, ledger
    and audit trail - untouched, for manual investigation. History is
    never rewritten to make a repair possible. A coherent Product is a
    no-op: its balance is returned with no adjustment and no adjustment
    row.

    The balance row is locked first (the global lock order, ADR 0016),
    so the balance being recomputed cannot move between the check and
    the write.

    Args:
        product: The Product whose balance is being repaired.
        actor: The Administrator performing the repair (audit and
            permission).

    Returns:
        The ``StockLevel`` whose ``quantity`` now equals ``SUM(delta)``
        (or already did).

    Raises:
        InventoryPermissionDeniedError: If ``actor`` is None or does not
            hold ``inventory.adjust``.
        StockControlInactiveError: If the Product never had stock
            control at all - there is no balance to repair.
        StockLedgerCorruptError: If the ledger is an incident
            (``chain_corruption`` or ``orphan_movements``) rather than a
            repairable divergence.
    """
    _require_inventory_permission(actor, INVENTORY_ADJUST_CODENAME)
    with transaction.atomic():
        # The row is locked before anything is judged (the global lock
        # order, ADR 0016); a Product with no row to lock still runs the
        # check, the one authority on whether there is any ledger at all.
        level = StockLevel.objects.select_for_update().filter(product=product).first()
        result = _consistency_check(product, actor=actor)
        if result.verdict in (
            ConsistencyVerdict.CHAIN_CORRUPTION,
            ConsistencyVerdict.ORPHAN_MOVEMENTS,
        ):
            # Raising rolls the verdict row back with everything else: an
            # incident is neither repaired nor silently recorded as
            # handled, and no transaction may commit a refusal alongside
            # a verdict claiming it was judged.
            raise StockLedgerCorruptError(product.name, result.verdict)
        if result.verdict == ConsistencyVerdict.CONSISTENT:
            assert level is not None, "a coherent balance always has its row"
            return level
        assert level is not None, "a divergence is only classified with its row"
        assert result.stored_balance is not None
        level.quantity = result.ledger_sum
        level.save(update_fields=["quantity"])
        log_action(
            action=AuditLog.Action.STOCK_ADJUSTMENT_REGISTERED,
            entity_type=PRODUCT_ENTITY_TYPE,
            entity_id=product.pk,
            field=STOCK_QUANTITY_FIELD,
            old_value=result.stored_balance,
            new_value=result.ledger_sum,
            user=actor,
        )
        return level
