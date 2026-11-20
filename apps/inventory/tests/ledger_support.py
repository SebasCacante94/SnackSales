"""Test-only seeding of ledger states no inventory service can produce.

The consistency door classifies states the service layer would never write: a
tampered balance, a chain whose stored resulting balance ignores its
predecessor, and movements that cannot be reconciled with the balance row at
all. The service suite (ticket 08) and the HTTP integrity suite (ticket 07 of
the inventory-admin tracker) both need to build those defects before asserting
what the service reports or what the screen renders, so the mechanics live
here once instead of being copied into each suite.

The module also seeds the inherited over-restock of ADR 0021: a positive
``sale_modification`` above the current-generation pending, which the capped
writer shipped by ticket 02 can no longer produce. Both the inventory suite
and the sales cancellation suite need that historical row to prove it is never
rewritten and that the linked-entry quota nets it.

Seeding respects the ledger's append-only guard: a defect is a new movement or
a direct update of the mutable balance column, never an edit of a recorded
movement and never a production service call, because no service produces
these states.
"""

from __future__ import annotations

from django.db.models import Max

from apps.accounts.models import User
from apps.inventory.models import StockLevel, StockMovement, StockMovementKind
from apps.products.models import Product
from apps.sales.models import Sale


def _last_seq(product: Product) -> int:
    """Return the product's highest recorded movement sequence (0 when empty)."""
    return (
        StockMovement.objects.filter(product=product).aggregate(last=Max("seq"))["last"]
        or 0
    )


def _append_movement(
    product: Product,
    *,
    delta: int,
    balance_after: int,
    control_generation: int,
    kind: StockMovementKind = StockMovement.Kind.CORRECTION,
    sale: Sale | None = None,
    actor: User | None = None,
) -> StockMovement:
    """Append one movement directly, bypassing every service (test-only seeding).

    No service produces the ledger states the consistency door has to
    classify, because those are precisely the states the services can never
    write. The caller picks the kind and the optional references; the next
    per-product ``seq`` is always derived here. The defect lives in the
    delta, the resulting balance or the generation, never in the append.

    Args:
        product: The Product whose ledger is being seeded.
        delta: The movement's signed delta (the physical change).
        balance_after: The stored resulting balance (the chain field).
        control_generation: The generation the movement claims.
        kind: The movement kind being seeded; a correction by default.
        sale: Optional Sale reference the seeded row carries.
        actor: Optional User the seeded row attributes.

    Returns:
        The persisted movement.
    """
    return StockMovement.objects.create(
        product=product,
        kind=kind,
        delta=delta,
        balance_after=balance_after,
        seq=_last_seq(product) + 1,
        control_generation=control_generation,
        sale=sale,
        actor=actor,
    )


def _seed_balance_divergence(product: Product, *, tampered_balance: int) -> None:
    """Tamper the cached balance directly - the only way a divergence exists.

    Every service writer moves the balance and the ledger together inside one
    transaction, so a wrong balance can only come from writing the column
    behind the services' back - exactly the tampering the check exists to
    detect. There is no guard on ``StockLevel.update`` because the ledger, not
    the balance, is the source of truth.
    """
    assert (
        StockLevel.objects.filter(product=product).update(quantity=tampered_balance)
        == 1
    )


def _seed_chain_corruption(product: Product, *, broken_balance_after: int) -> None:
    """Append a movement whose stored resulting balance ignores its predecessor.

    The delta is zero so the *sum* still matches the balance - the break is
    only in the stored chain, which is what classifies it as corruption rather
    than a divergence.
    """
    level = StockLevel.objects.get(product=product)
    _append_movement(
        product,
        delta=0,
        balance_after=broken_balance_after,
        control_generation=level.control_generation,
    )


def _seed_orphan_beyond_generation(product: Product) -> None:
    """Append a movement past the balance's control generation.

    A movement whose generation cannot be reconciled with the balance row is
    an orphan: no balance carries it and the generation in force does not
    explain it. The chain stays coherent and the sum stays unchanged, so the
    generation is the *only* defect.
    """
    level = StockLevel.objects.get(product=product)
    _append_movement(
        product,
        delta=0,
        balance_after=level.quantity,
        control_generation=level.control_generation + 1,
    )


def _seed_movement_without_a_level(product: Product) -> None:
    """Append a movement for a Product that has no balance row at all.

    The second orphan flavour: the movement exists but nothing to reconcile it
    against does. It is seeded directly because no service writes movements
    for an uncontrolled Product - the absence of the balance row is what makes
    the row unreconcilable.
    """
    _append_movement(product, delta=5, balance_after=5, control_generation=1)


def seed_historical_restock(
    sale: Sale, product: Product, *, units: int, actor: User | None = None
) -> StockMovement:
    """Seed a positive ``sale_modification`` the capped writer can no longer produce.

    Before ADR 0021, reducing or removing a line restocked the full commercial
    difference even when the Sale had never deducted those units in the
    generation in force. The modified writer now applies
    ``max(0, min(R, P))``, so a test that needs the inherited state - a
    negative pending or an over-restock the cancellation must net instead of
    repeating - has to seed it directly. The row still carries the Sale, the
    actor and the generation in force, and the cached balance moves with it,
    so the ledger/balance invariant and the ``outstanding`` arithmetic stay
    coherent.
    """
    level = StockLevel.objects.get(product=product)
    movement = _append_movement(
        product,
        delta=units,
        balance_after=level.quantity + units,
        control_generation=level.control_generation,
        kind=StockMovement.Kind.SALE_MODIFICATION,
        sale=sale,
        actor=actor,
    )
    StockLevel.objects.filter(pk=level.pk).update(quantity=level.quantity + units)
    return movement
