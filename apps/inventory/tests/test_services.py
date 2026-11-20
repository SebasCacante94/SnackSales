"""Tests for the inventory services (activation cycle + manual operations).

The services are the authority for the whole domain. The activation-cycle
classes cover the control-generation cycle: an activation with a physical
count opens generation 1 (or reopens a new one on reactivation) bridging
the frozen balance through an ``initial`` movement, and a deactivation
freezes the balance without deleting anything. The manual-operation
classes cover the physical events that move stock outside of sales -
general entries, losses and corrections - each writing one audited
movement whose physical sign matches the change it records. The return
classes cover the other half of the physical-reality door: the pending
formula (a current-generation number, scoped to the lifecycle movement
kinds by name) and ``record_sale_return``, which consumes it, caps every
attempt at it and refuses a Sale from a closed generation - whose
merchandise re-enters instead through the sale-linked entry class: a
``receipt`` of the current generation carrying the Sale as commercial
origin, judged against the closed-generation deduction it has not
re-entered yet and never touching that Sale's pending. The two return
doors therefore spend separate quotas - ``pending`` for
``record_sale_return``, ``prior_quota`` bounded by ``outstanding`` for the
linked entry - so neither can
double-count the other's units in any order. The counting classes cover
the third door of FR-039: a recount
of one Product (``register_count``) and the shelf-wide batch that
coordinates it (``register_batch_counts``), one transaction per Product,
deduplicated per (operation, product) and classified into the four
categories of BR-032. The configuration class covers the per-product
minimum (``set_minimum_level``): one audited write of a threshold that
moves no stock, refuses to exist without active control and survives the
control cycle. The consistency classes cover the ledger's read
side (ticket 08): ``check_stock_consistency`` classifies a Product's
balance against its movement chain in one lock-free statement, and
``repair_stock_balance`` is the only path that rewrites a balance from
the ledger - explicitly, attributed, audited, and refusing a corrupted
chain or orphaned movements with a typed incident error. Every state
change is audited in the same transaction.

Setup goes through the services themselves: the only coherent way to
build a controlled Product is the activation seam, so the inventory app
ships no factory for its models (see ``test_models.py``).
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from threading import Barrier, Event, Thread
from types import SimpleNamespace
from typing import Any, cast

import pytest
from django.db import IntegrityError, connection, connections, transaction
from django.test.utils import CaptureQueriesContext

from apps.accounts.models import User
from apps.accounts.permissions import sync_permission_catalog
from apps.accounts.tests.factories import AdministratorFactory, VendorFactory
from apps.audit.exceptions import AuditLogWriteError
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
    InvalidEntryOriginError,
    InvalidMinimumLevelError,
    InvalidStockCountError,
    InvalidStockDeltaError,
    InvalidStockQuantityError,
    PriorGenerationReturnError,
    SaleReturnExceedsPendingError,
    StockBalanceWouldGoNegativeError,
    StockControlAlreadyActiveError,
    StockControlInactiveError,
    StockLedgerCorruptError,
)
from apps.inventory.models import (
    PENDING_DEDUCTION_KINDS,
    ConsistencyVerdict,
    CountOutcome,
    EntryOrigin,
    StockLevel,
    StockMovement,
)
from apps.inventory.services import (
    BatchCountResult,
    ConsistencyCheckResult,
    StockState,
    activate_stock_control,
    adjust_stock_for_sale_modification,
    available_balances,
    check_stock_consistency,
    deactivate_stock_control,
    deduct_stock_for_sale,
    is_control_active,
    pending_deduction,
    record_sale_return,
    register_batch_counts,
    register_correction,
    register_count,
    register_entry,
    register_loss,
    repair_stock_balance,
    sale_linked_entry_quota,
    set_minimum_level,
    stock_state,
    with_stock_state,
)
from apps.inventory.tests.ledger_support import (
    _seed_balance_divergence,
    _seed_chain_corruption,
    _seed_movement_without_a_level,
    _seed_orphan_beyond_generation,
    seed_historical_restock,
)
from apps.products.models import Product
from apps.products.tests.factories import ProductFactory
from apps.sales.models import Sale
from apps.sales.services import cancel_sale
from apps.sales.tests.factories import SaleFactory


def _administrator() -> User:
    """Return the business Administrator that may operate stock control."""
    return cast(User, AdministratorFactory())


def _vendor() -> User:
    """Return the Vendor whose sales move stock without any inventory codename."""
    return cast(User, VendorFactory())


def _ledger_sum(product: Product) -> int:
    """Return the sum of the product's movement deltas (the balance invariant)."""
    return sum(
        StockMovement.objects.filter(product=product).values_list("delta", flat=True)
    )


def _explode_audit_log(**_: object) -> AuditLog:
    """Stand in for ``log_action`` so the audit write fails inside the transaction."""
    raise AuditLogWriteError()


def _explode_balance_save(_self: StockLevel, *_args: object, **_kwargs: object) -> None:
    """Stand in for the balance write, so the failure lands mid-transaction."""
    raise IntegrityError("balance write refused")


class _FakePsycopgError(Exception):
    """Stand-in for a psycopg error carrying the two fields the guard reads.

    A real ``psycopg.errors`` instance cannot be given a chosen table - its
    diagnostics are filled by libpq when the statement actually fails - so
    the "not this constraint" cases are driven by this minimal stand-in.
    The guard must read only ``sqlstate`` and ``diag.table_name``, which is
    exactly what it sees here.
    """

    def __init__(self, *, sqlstate: str, table_name: str) -> None:
        super().__init__(f"{sqlstate} reported on {table_name}")
        self.sqlstate = sqlstate
        self.diag = SimpleNamespace(table_name=table_name)


def _explode_stock_level_save(sqlstate: str, table_name: str) -> Callable[..., None]:
    """Stand in for the balance insert, failing with a chosen database error."""

    def explode(_self: StockLevel, *_args: object, **_kwargs: object) -> None:
        raise IntegrityError("balance insert refused") from _FakePsycopgError(
            sqlstate=sqlstate, table_name=table_name
        )

    return explode


def _controlled_sale(
    product: Product, *, deducted: int, administrator: User, vendor: User
) -> tuple[Sale, StockLevel]:
    """Return the Sale and balance of a controlled Product that Sale deducted.

    The sanctioned setup for a current-generation deduction: control is
    opened through the activation seam (a ``StockLevel`` without its
    bridging movement would be incoherent), and the deduction rides
    ``deduct_stock_for_sale`` - the sale-derived writer that owns the only
    ``sale`` movement the pending formula reads. The balance is returned
    stale on purpose: the deduction does not touch this in-memory row, so
    a test that asserts on it refreshes first, exactly as the sales suite
    does.
    """
    level = activate_stock_control(product, count=deducted * 2, actor=administrator)
    sale = cast(Sale, SaleFactory(vendor=vendor))
    deduct_stock_for_sale(sale=sale, lines=[(product, deducted)], actor=vendor)
    return sale, level


def _prior_generation_sale(
    product: Product, *, deducted: int, administrator: User, vendor: User
) -> tuple[Sale, StockLevel]:
    """Return the Sale and reopened balance of a prior-generation sale.

    The sanctioned setup for a prior-generation return: control opens
    through the activation seam, the deduction rides
    ``deduct_stock_for_sale`` - the writer that owns the only ``sale``
    movement the historical deduction is read from - and the generation is
    then closed and reopened with a fresh physical count, the same cycle
    the reactivation tests exercise. The Sale's deduction therefore sits in
    generation 1 while the entry this setup feeds lands in generation 2,
    and the reopened count equals the units still physically in the
    warehouse (``deducted``, the other half being with the customer), so
    the ledger invariant holds throughout. The balance is returned as the
    reopened one.
    """
    activate_stock_control(product, count=deducted * 2, actor=administrator)
    sale = cast(Sale, SaleFactory(vendor=vendor))
    deduct_stock_for_sale(sale=sale, lines=[(product, deducted)], actor=vendor)
    deactivate_stock_control(product, actor=administrator)
    level = activate_stock_control(product, count=deducted, actor=administrator)
    return sale, level


def _mixed_generation_sale(
    product: Product,
    *,
    deducted: int,
    added: int,
    administrator: User,
    vendor: User,
) -> tuple[Sale, StockLevel]:
    """Return a Sale that deducted in a closed generation and again now.

    The legitimate mixed case B' must preserve: the Sale took units out
    under generation 1, control closed and reopened, and an edit in
    generation 2 added more units. Its current-generation pending is
    ``added`` while its closed-generation deduction is ``deducted``, so
    the two return doors have genuinely different numbers to consume and
    must never borrow from each other. The reopened balance equals what
    the first count left (``deducted``) and the edit deducts ``added``
    more, so the ledger invariant holds throughout.
    """
    sale, level = _prior_generation_sale(
        product, deducted=deducted, administrator=administrator, vendor=vendor
    )
    adjust_stock_for_sale_modification(
        sale=sale, changes=[(product, -added)], actor=vendor
    )
    return sale, level


_NON_POSITIVE_WHOLE_QUANTITY = [0, -3, 2.5, "5", True, None]
_NON_WHOLE_INT_DELTA = [2.5, "5", True, None]
# A count may be zero ("nothing on the shelf"), so every other rejection
# of the sale-quantity rule still applies to it without the zero.
_NON_WHOLE_NON_NEGATIVE_COUNT = [-3, 2.5, "5", True, None]


@pytest.mark.django_db
class TestActivateStockControl:
    """Activation: balance + bridging movement + audit, atomically."""

    def test_activate_when_never_controlled_should_open_generation_one(
        self,
    ) -> None:
        """The first activation creates the balance at the counted value."""
        product = ProductFactory()
        level = activate_stock_control(product, count=40, actor=_administrator())
        assert level.quantity == 40
        assert level.control_generation == 1
        assert level.is_active is True
        assert level.product_id == product.pk

    def test_activate_when_minimum_is_omitted_should_start_without_alert_threshold(
        self,
    ) -> None:
        product = ProductFactory()

        level = activate_stock_control(
            product, count=40, min_level=None, actor=_administrator()
        )

        assert level.min_level == 0

    def test_activate_when_minimum_is_supplied_should_store_it_with_activation(
        self,
    ) -> None:
        product = ProductFactory()

        level = activate_stock_control(
            product, count=40, min_level=8, actor=_administrator()
        )

        assert level.min_level == 8

    def test_activate_when_never_controlled_should_record_the_initial_bridge(
        self,
    ) -> None:
        """The bridging movement's delta is count minus the frozen balance.

        A never-controlled Product bridges from a balance of zero, so the
        delta equals the count itself.
        """
        product = ProductFactory()
        activate_stock_control(product, count=40, actor=_administrator())
        movement = StockMovement.objects.get(product=product)
        assert movement.kind == StockMovement.Kind.INITIAL
        assert movement.delta == 40
        assert movement.balance_after == 40
        assert movement.seq == 1
        assert movement.control_generation == 1

    def test_activate_when_count_is_zero_should_record_a_zero_delta_initial(
        self,
    ) -> None:
        """A zero count is legal: "counted and nothing there" is information."""
        product = ProductFactory()
        level = activate_stock_control(product, count=0, actor=_administrator())
        movement = StockMovement.objects.get(product=product)
        assert level.quantity == 0
        assert movement.delta == 0
        assert movement.balance_after == 0

    def test_activate_when_an_actor_is_supplied_should_record_it_on_the_movement(
        self,
    ) -> None:
        """The ledger names who performed the physical count."""
        product = ProductFactory()
        actor = _administrator()
        activate_stock_control(product, count=10, actor=actor)
        movement = StockMovement.objects.get(product=product)
        assert movement.actor_id == actor.pk

    def test_activate_when_the_count_is_accepted_should_keep_the_ledger_invariant(
        self,
    ) -> None:
        """The invariant `quantity == SUM(delta)` holds after activation."""
        product = ProductFactory()
        level = activate_stock_control(product, count=12, actor=_administrator())
        assert level.quantity == _ledger_sum(product)

    def test_activate_when_count_is_negative_should_raise_and_write_nothing(
        self,
    ) -> None:
        """A negative count is rejected before any row is written."""
        product = ProductFactory()
        with pytest.raises(InvalidStockCountError):
            activate_stock_control(product, count=-3, actor=_administrator())
        assert not StockLevel.objects.filter(product=product).exists()
        assert not StockMovement.objects.filter(product=product).exists()

    def test_activate_when_minimum_is_negative_should_raise_and_write_nothing(
        self,
    ) -> None:
        product = ProductFactory()

        with pytest.raises(InvalidMinimumLevelError):
            activate_stock_control(
                product, count=40, min_level=-1, actor=_administrator()
            )

        assert not StockLevel.objects.filter(product=product).exists()
        assert not StockMovement.objects.filter(product=product).exists()

    @pytest.mark.parametrize("count", [2.5, "5", True, None])
    def test_activate_when_count_is_not_a_whole_non_negative_int_should_raise(
        self, count: object
    ) -> None:
        """Only whole units are counts: fractions, strings, bools, None refused."""
        product = ProductFactory()
        with pytest.raises(InvalidStockCountError):
            activate_stock_control(
                product, count=cast(int, count), actor=_administrator()
            )
        assert not StockLevel.objects.filter(product=product).exists()

    def test_activate_when_control_is_already_active_should_raise(self) -> None:
        """Activation never silently replaces a live balance (recount is not this)."""
        product = ProductFactory()
        activate_stock_control(product, count=40, actor=_administrator())
        with pytest.raises(StockControlAlreadyActiveError):
            activate_stock_control(product, count=99, actor=_administrator())
        level = StockLevel.objects.get(product=product)
        assert level.quantity == 40
        assert StockMovement.objects.filter(product=product).count() == 1

    def test_activate_when_it_succeeds_should_emit_the_audit_row_atomically(
        self,
    ) -> None:
        """STOCK_CONTROL_ACTIVATED carries actor, Product and before/after."""
        product = ProductFactory()
        actor = _administrator()
        activate_stock_control(product, count=40, actor=actor)
        row = AuditLog.objects.get(
            action=AuditLog.Action.STOCK_CONTROL_ACTIVATED,
            entity_id=product.pk,
        )
        assert row.user_id == actor.pk
        assert row.entity_type == "products.product"
        assert row.field == "stock_control_active"
        assert row.old_value == "false"
        assert row.new_value == "true"

    def test_activate_when_the_audit_write_fails_should_leave_no_balance_or_movement(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A failed audit row aborts the activation: no balance, no movement."""
        product = ProductFactory()
        monkeypatch.setattr("apps.inventory.services.log_action", _explode_audit_log)
        with pytest.raises(AuditLogWriteError), transaction.atomic():
            activate_stock_control(product, count=40, actor=_administrator())
        assert not StockLevel.objects.filter(product=product).exists()
        assert not StockMovement.objects.filter(product=product).exists()


@pytest.mark.django_db
class TestActivateStockControlIntegrityErrors:
    """Only the one-to-one uniqueness is translated to "already active".

    A concurrent first activation is the one race no row lock can decide,
    so the database's unique rule on ``StockLevel.product`` is the arbiter
    and its SQLSTATE 23505 is the one failure that means "someone else
    opened the control first". Every other integrity failure - another
    code, or a unique violation on another table - is a genuine bug and
    must surface as itself instead of being laundered into a misleading
    "already active".
    """

    def test_activate_when_the_insert_fails_on_another_integrity_rule_should_propagate(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A foreign-key failure is not an activation already active."""
        product = ProductFactory()
        monkeypatch.setattr(
            StockLevel,
            "save",
            _explode_stock_level_save("23503", StockLevel._meta.db_table),
        )
        with pytest.raises(IntegrityError):
            activate_stock_control(product, count=40, actor=_administrator())
        assert not StockLevel.objects.filter(product=product).exists()
        assert not StockMovement.objects.filter(product=product).exists()

    def test_activate_when_a_unique_violation_lands_on_another_table_should_propagate(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """SQLSTATE 23505 alone is not enough: the table must be the balance's."""
        product = ProductFactory()
        monkeypatch.setattr(
            StockLevel,
            "save",
            _explode_stock_level_save("23505", "some_other_table"),
        )
        with pytest.raises(IntegrityError):
            activate_stock_control(product, count=40, actor=_administrator())
        assert not StockLevel.objects.filter(product=product).exists()
        assert not StockMovement.objects.filter(product=product).exists()


@pytest.mark.django_db(transaction=True)
class TestActivateStockControlConcurrency:
    """Two racing first activations: exactly one opens the generation.

    With no balance row to lock yet, the race is decided by the database's
    unique rule on ``StockLevel.product``. Each worker runs on its own
    connection (``transaction=True``), mirroring the sale-return race, and
    the insert gate forces both attempts past the "no balance yet"
    pre-check before either INSERT reaches PostgreSQL - so the losing
    INSERT, not the pre-check, is what gets exercised. The loser must see
    the domain error (never a raw ``IntegrityError``), the winner must
    leave exactly one ``initial`` movement, and the balance must equal the
    count and the ledger sum.
    """

    def test_racing_first_activations_should_let_exactly_one_win(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Exactly one activation lands; the other is refused whole."""
        sync_permission_catalog()
        administrator = _administrator()
        product = ProductFactory(name="Papas Limón")

        inserts_at_the_gate = Barrier(2)
        real_save = StockLevel.save

        def save_behind_the_gate(level: StockLevel, *args: Any, **kwargs: Any) -> None:
            inserts_at_the_gate.wait(timeout=60)
            real_save(level, *args, **kwargs)

        monkeypatch.setattr(StockLevel, "save", save_behind_the_gate)

        barrier = Barrier(2)
        accepted: list[int] = []
        rejected: list[StockControlAlreadyActiveError] = []
        unexpected: list[BaseException] = []

        def attempt() -> None:
            connections.close_all()
            try:
                barrier.wait()
                activate_stock_control(product, count=40, actor=administrator)
                accepted.append(1)
            except StockControlAlreadyActiveError as exc:
                rejected.append(exc)
            except BaseException as exc:  # pragma: no cover - unexpected
                unexpected.append(exc)
            finally:
                connections.close_all()

        threads = [Thread(target=attempt), Thread(target=attempt)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=60)

        assert not unexpected, f"unexpected failure (deadlock?): {unexpected}"
        assert not any(thread.is_alive() for thread in threads)
        assert len(accepted) == 1, "exactly one activation may open the generation"
        assert len(rejected) == 1, "the loser must be refused, not merged"
        level = StockLevel.objects.get(product=product)
        assert level.quantity == 40
        assert level.control_generation == 1
        assert level.is_active is True
        assert _ledger_sum(product) == 40
        assert list(
            StockMovement.objects.filter(
                product=product, kind=StockMovement.Kind.INITIAL
            ).values_list("delta", flat=True)
        ) == [40]
        assert (
            AuditLog.objects.filter(
                action=AuditLog.Action.STOCK_CONTROL_ACTIVATED,
                entity_id=product.pk,
            ).count()
            == 1
        )


@pytest.mark.django_db
class TestDeactivateStockControl:
    """Deactivation: freeze, never delete, audit once."""

    def test_deactivate_when_active_should_freeze_the_balance(self) -> None:
        """The balance survives untouched; only the active flag flips."""
        product = ProductFactory()
        activate_stock_control(product, count=40, actor=_administrator())
        level = deactivate_stock_control(product, actor=_administrator())
        assert level is not None
        assert level.is_active is False
        assert level.quantity == 40

    def test_deactivate_when_active_should_never_delete_the_balance_or_the_history(
        self,
    ) -> None:
        """Frozen, not removed: the row and every movement remain."""
        product = ProductFactory()
        activate_stock_control(product, count=40, actor=_administrator())
        deactivate_stock_control(product, actor=_administrator())
        assert StockLevel.objects.filter(product=product).exists()
        assert StockMovement.objects.filter(product=product).count() == 1

    def test_deactivate_when_active_should_emit_the_audit_row_once(self) -> None:
        """STOCK_CONTROL_DEACTIVATED records the freeze with before/after."""
        product = ProductFactory()
        actor = _administrator()
        activate_stock_control(product, count=40, actor=actor)
        deactivate_stock_control(product, actor=actor)
        row = AuditLog.objects.get(
            action=AuditLog.Action.STOCK_CONTROL_DEACTIVATED,
            entity_id=product.pk,
        )
        assert row.user_id == actor.pk
        assert row.entity_type == "products.product"
        assert row.field == "stock_control_active"
        assert row.old_value == "true"
        assert row.new_value == "false"

    def test_deactivate_when_already_inactive_should_noop(self) -> None:
        """Idempotent: a second freeze writes and audits nothing."""
        product = ProductFactory()
        actor = _administrator()
        activate_stock_control(product, count=40, actor=actor)
        deactivate_stock_control(product, actor=actor)
        rows_before = AuditLog.objects.filter(entity_id=product.pk).count()
        deactivate_stock_control(product, actor=actor)
        assert AuditLog.objects.filter(entity_id=product.pk).count() == rows_before
        assert StockMovement.objects.filter(product=product).count() == 1

    def test_deactivate_when_control_was_never_activated_should_noop(self) -> None:
        """Nothing to freeze: no balance is invented and no audit row lands."""
        product = ProductFactory()
        actor = _administrator()
        level = deactivate_stock_control(product, actor=actor)
        assert level is None
        assert not StockLevel.objects.filter(product=product).exists()
        assert not AuditLog.objects.filter(entity_id=product.pk).exists()


@pytest.mark.django_db
class TestReactivateStockControl:
    """Reactivation: a fresh count opens the next generation through the ledger."""

    def test_reactivate_when_control_was_deactivated_should_open_a_new_generation(
        self,
    ) -> None:
        """Generation increments; the new count becomes the balance."""
        product = ProductFactory()
        actor = _administrator()
        activate_stock_control(product, count=40, actor=actor)
        deactivate_stock_control(product, actor=actor)
        level = activate_stock_control(product, count=37, actor=actor)
        assert level.control_generation == 2
        assert level.quantity == 37
        assert level.is_active is True

    def test_reactivate_when_minimum_is_omitted_should_preserve_the_frozen_minimum(
        self,
    ) -> None:
        product = ProductFactory()
        actor = _administrator()
        activate_stock_control(product, count=40, min_level=8, actor=actor)
        deactivate_stock_control(product, actor=actor)

        level = activate_stock_control(product, count=37, min_level=None, actor=actor)

        assert level.min_level == 8

    def test_reactivate_when_minimum_is_supplied_should_replace_the_frozen_minimum(
        self,
    ) -> None:
        product = ProductFactory()
        actor = _administrator()
        activate_stock_control(product, count=40, min_level=8, actor=actor)
        deactivate_stock_control(product, actor=actor)

        level = activate_stock_control(product, count=37, min_level=3, actor=actor)

        assert level.min_level == 3

    def test_reactivate_when_a_frozen_balance_exists_should_bridge_the_ledger(
        self,
    ) -> None:
        """The bridging delta is count minus frozen balance, not the count."""
        product = ProductFactory()
        actor = _administrator()
        activate_stock_control(product, count=40, actor=actor)
        deactivate_stock_control(product, actor=actor)
        activate_stock_control(product, count=37, actor=actor)
        bridge = StockMovement.objects.get(
            product=product, kind=StockMovement.Kind.INITIAL, seq=2
        )
        assert bridge.delta == -3
        assert bridge.balance_after == 37
        assert bridge.control_generation == 2

    def test_reactivate_when_the_generation_changes_should_isolate_movements(
        self,
    ) -> None:
        """Every movement stays in the generation that produced it."""
        product = ProductFactory()
        actor = _administrator()
        activate_stock_control(product, count=40, actor=actor)
        deactivate_stock_control(product, actor=actor)
        activate_stock_control(product, count=37, actor=actor)
        first = StockMovement.objects.get(product=product, seq=1)
        bridge = StockMovement.objects.get(product=product, seq=2)
        assert (first.control_generation, bridge.control_generation) == (1, 2)

    def test_reactivate_when_a_full_cycle_landed_should_keep_the_ledger_invariant(
        self,
    ) -> None:
        """After a full cycle the invariant still holds over every movement."""
        product = ProductFactory()
        actor = _administrator()
        activate_stock_control(product, count=40, actor=actor)
        deactivate_stock_control(product, actor=actor)
        level = activate_stock_control(product, count=37, actor=actor)
        assert level.quantity == _ledger_sum(product)

    def test_reactivate_when_control_was_deactivated_should_emit_a_second_audit_row(
        self,
    ) -> None:
        """Each activation is its own audited event, not an edit of the first."""
        product = ProductFactory()
        actor = _administrator()
        activate_stock_control(product, count=40, actor=actor)
        deactivate_stock_control(product, actor=actor)
        activate_stock_control(product, count=37, actor=actor)
        rows = AuditLog.objects.filter(
            action=AuditLog.Action.STOCK_CONTROL_ACTIVATED,
            entity_id=product.pk,
        )
        assert rows.count() == 2


@pytest.mark.django_db
class TestControlActiveState:
    """``is_control_active`` is the seam the sale services consult (BR-028)."""

    def test_is_control_active_when_never_controlled_should_be_false(self) -> None:
        """A Product nobody counted is not under control: sales write nothing."""
        assert is_control_active(ProductFactory()) is False

    def test_is_control_active_when_activated_should_be_true(self) -> None:
        """An activated Product reports control active."""
        product = ProductFactory()
        activate_stock_control(product, count=5, actor=_administrator())
        assert is_control_active(product) is True

    def test_is_control_active_when_deactivated_should_be_false(self) -> None:
        """A frozen Product reports control inactive: no further movements."""
        product = ProductFactory()
        activate_stock_control(product, count=5, actor=_administrator())
        deactivate_stock_control(product, actor=_administrator())
        assert is_control_active(product) is False

    def test_is_control_active_when_reactivated_should_be_true_again(self) -> None:
        """A reopened generation reports control active once more."""
        product = ProductFactory()
        actor = _administrator()
        activate_stock_control(product, count=5, actor=actor)
        deactivate_stock_control(product, actor=actor)
        activate_stock_control(product, count=6, actor=actor)
        assert is_control_active(product) is True


@pytest.mark.django_db
class TestAvailableBalances:
    """The informational availability read the Vendor sale flow consumes (S10).

    It answers one question for a whole Product set in one statement: which
    Products have a *known* balance, and how many units. A Product without
    active control is absent - never mapped to zero - exactly as Existencias
    renders "Sin control" rather than an invented number.
    """

    def test_when_products_are_controlled_should_return_their_balances(self) -> None:
        """Each controlled Product appears with the units the ledger holds."""
        actor = _administrator()
        papas = ProductFactory(name="Papas Limón")
        gaseosa = ProductFactory(name="Gaseosa 400ml")
        activate_stock_control(papas, count=12, actor=actor)
        activate_stock_control(gaseosa, count=3, actor=actor)

        assert available_balances([papas, gaseosa]) == {papas.pk: 12, gaseosa.pk: 3}

    def test_when_control_is_inactive_should_omit_the_frozen_balance(self) -> None:
        """A frozen balance is unknown stock, not a number to display."""
        actor = _administrator()
        frozen = ProductFactory(name="Papas Retiradas")
        activate_stock_control(frozen, count=7, actor=actor)
        deactivate_stock_control(frozen, actor=actor)

        assert available_balances([frozen]) == {}

    def test_when_a_control_never_existed_should_omit_the_product(self) -> None:
        """A Product nobody counted has no stock figure at all."""
        assert available_balances([ProductFactory()]) == {}

    def test_when_a_controlled_product_is_empty_should_report_zero(self) -> None:
        """Zero stays a real balance: presence in the map is what "controlled" means."""
        product = ProductFactory()
        activate_stock_control(product, count=0, actor=_administrator())

        assert available_balances([product]) == {product.pk: 0}

    def test_when_measured_should_cost_one_statement_for_the_whole_set(self) -> None:
        """The read is one query regardless of how many Products are asked about."""
        actor = _administrator()
        products = [ProductFactory() for _ in range(5)]
        for product in products:
            activate_stock_control(product, count=4, actor=actor)

        with CaptureQueriesContext(connection) as queries:
            balances = available_balances(products)

        assert balances == {product.pk: 4 for product in products}
        assert len(queries) == 1

    def test_when_the_set_is_empty_should_not_query(self) -> None:
        """No Products means no read, so an empty listing pays nothing."""
        with CaptureQueriesContext(connection) as queries:
            assert available_balances([]) == {}

        assert len(queries) == 0


@pytest.mark.django_db
class TestSetMinimumLevel:
    """The minimum is configuration: one audited write, never a movement."""

    def test_set_minimum_when_control_is_active_should_store_the_value(self) -> None:
        """The configured threshold lands on the existing balance row."""
        product = ProductFactory()
        actor = _administrator()
        activate_stock_control(product, count=12, actor=actor)

        result = set_minimum_level(product, min_level=5, actor=actor)

        assert result.changed is True
        assert result.level.min_level == 5
        assert StockLevel.objects.get(product=product).min_level == 5

    def test_set_minimum_should_lock_the_balance_row(self) -> None:
        """The write takes the row lock the domain's lock order names.

        The seam's "locking" clause, pinned against the SQL: the minimum is
        judged and stored under ``SELECT ... FOR UPDATE`` on the balance row,
        so a concurrent movement, reactivation or second configuration can
        never interleave between the two.
        """
        product = ProductFactory()
        actor = _administrator()
        activate_stock_control(product, count=10, actor=actor)

        with CaptureQueriesContext(connection) as queries:
            set_minimum_level(product, min_level=5, actor=actor)

        locked = [
            query["sql"]
            for query in queries.captured_queries
            if "inventory_stocklevel" in query["sql"] and "FOR UPDATE" in query["sql"]
        ]
        assert locked, "the minimum must be written under the balance row lock"

    def test_set_minimum_should_never_move_stock_or_append_a_movement(self) -> None:
        """A threshold is not a physical event: the ledger does not notice it."""
        product = ProductFactory()
        actor = _administrator()
        activate_stock_control(product, count=12, actor=actor)

        set_minimum_level(product, min_level=5, actor=actor)

        level = StockLevel.objects.get(product=product)
        assert level.quantity == 12
        assert StockMovement.objects.filter(product=product).count() == 1
        assert level.quantity == _ledger_sum(product)

    def test_set_minimum_when_it_succeeds_should_emit_the_audit_row_atomically(
        self,
    ) -> None:
        """STOCK_MINIMUM_LEVEL_CHANGED carries actor, Product and before/after."""
        product = ProductFactory()
        actor = _administrator()
        activate_stock_control(product, count=12, actor=actor)

        set_minimum_level(product, min_level=5, actor=actor)

        row = AuditLog.objects.get(
            action=AuditLog.Action.STOCK_MINIMUM_LEVEL_CHANGED,
            entity_id=product.pk,
        )
        assert row.user_id == actor.pk
        assert row.entity_type == "products.product"
        assert row.field == "stock_min_level"
        assert row.old_value == "0"
        assert row.new_value == "5"

    def test_set_minimum_when_the_value_is_unchanged_should_write_nothing(
        self,
    ) -> None:
        """A no-op saves neither a row nor an audit record (BR-034)."""
        product = ProductFactory()
        actor = _administrator()
        activate_stock_control(product, count=12, actor=actor)
        set_minimum_level(product, min_level=5, actor=actor)
        audits = AuditLog.objects.filter(
            action=AuditLog.Action.STOCK_MINIMUM_LEVEL_CHANGED, entity_id=product.pk
        ).count()
        movements = StockMovement.objects.filter(product=product).count()

        result = set_minimum_level(product, min_level=5, actor=actor)

        # The no-op is reported by the service itself, decided under the row
        # lock - a caller never has to guess it from a value it read earlier.
        assert result.changed is False
        assert result.level.min_level == 5
        assert (
            AuditLog.objects.filter(
                action=AuditLog.Action.STOCK_MINIMUM_LEVEL_CHANGED, entity_id=product.pk
            ).count()
            == audits
        )
        assert StockMovement.objects.filter(product=product).count() == movements

    def test_set_minimum_when_never_controlled_should_raise_and_create_nothing(
        self,
    ) -> None:
        """No balance row is created just to hold a threshold (FR-043)."""
        product = ProductFactory()
        with pytest.raises(StockControlInactiveError):
            set_minimum_level(product, min_level=5, actor=_administrator())
        assert not StockLevel.objects.filter(product=product).exists()
        assert not AuditLog.objects.filter(
            action=AuditLog.Action.STOCK_MINIMUM_LEVEL_CHANGED, entity_id=product.pk
        ).exists()

    def test_set_minimum_when_control_is_frozen_should_raise_and_keep_the_value(
        self,
    ) -> None:
        """A minimum is set only while control is active (FR-043)."""
        product = ProductFactory()
        actor = _administrator()
        activate_stock_control(product, count=10, actor=actor)
        set_minimum_level(product, min_level=4, actor=actor)
        deactivate_stock_control(product, actor=actor)

        with pytest.raises(StockControlInactiveError):
            set_minimum_level(product, min_level=9, actor=actor)

        level = StockLevel.objects.get(product=product)
        assert level.is_active is False
        assert level.min_level == 4

    def test_set_minimum_should_survive_deactivation_and_reactivation(self) -> None:
        """The threshold lives on the frozen row the reactivation reuses."""
        product = ProductFactory()
        actor = _administrator()
        activate_stock_control(product, count=10, actor=actor)
        set_minimum_level(product, min_level=4, actor=actor)
        deactivate_stock_control(product, actor=actor)

        activate_stock_control(product, count=7, actor=actor)

        level = StockLevel.objects.get(product=product)
        assert level.min_level == 4
        assert level.quantity == 7

    def test_set_minimum_when_negative_should_raise_the_minimum_error(self) -> None:
        """Its own error, naming a minimum - never the count's wording."""
        product = ProductFactory()
        actor = _administrator()
        activate_stock_control(product, count=10, actor=actor)
        with pytest.raises(InvalidMinimumLevelError) as excinfo:
            set_minimum_level(product, min_level=-1, actor=actor)
        assert "mínimo" in str(excinfo.value)
        assert "conteo" not in str(excinfo.value)
        assert StockLevel.objects.get(product=product).min_level == 0
        assert not AuditLog.objects.filter(
            action=AuditLog.Action.STOCK_MINIMUM_LEVEL_CHANGED, entity_id=product.pk
        ).exists()

    @pytest.mark.parametrize("min_level", [2.5, "5", True, None])
    def test_set_minimum_when_not_a_whole_non_negative_int_should_raise(
        self, min_level: object
    ) -> None:
        """Fractions, strings, bools and None are refused as themselves."""
        product = ProductFactory()
        actor = _administrator()
        activate_stock_control(product, count=10, actor=actor)
        with pytest.raises(InvalidMinimumLevelError):
            set_minimum_level(product, min_level=cast(int, min_level), actor=actor)
        assert StockLevel.objects.get(product=product).min_level == 0

    def test_set_minimum_when_the_audit_write_fails_should_leave_the_value_unchanged(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A failed audit row aborts the update: the threshold stays put."""
        product = ProductFactory()
        actor = _administrator()
        activate_stock_control(product, count=10, actor=actor)
        monkeypatch.setattr("apps.inventory.services.log_action", _explode_audit_log)
        with pytest.raises(AuditLogWriteError), transaction.atomic():
            set_minimum_level(product, min_level=5, actor=actor)
        assert StockLevel.objects.get(product=product).min_level == 0
        assert not AuditLog.objects.filter(
            action=AuditLog.Action.STOCK_MINIMUM_LEVEL_CHANGED, entity_id=product.pk
        ).exists()


@pytest.mark.django_db
class TestRegisterEntry:
    """General entries: an arrival enters the ledger with the physical sign."""

    def test_register_entry_when_origin_is_general_should_increase_the_balance(
        self,
    ) -> None:
        """A general arrival adds a positive receipt and moves the balance."""
        product = ProductFactory()
        actor = _administrator()
        activate_stock_control(product, count=40, actor=actor)
        movement = register_entry(
            product, quantity=12, origin=EntryOrigin.GENERAL, actor=actor
        )
        assert movement.kind == StockMovement.Kind.RECEIPT
        assert movement.delta == 12
        assert movement.balance_after == 52
        assert StockLevel.objects.get(product=product).quantity == 52

    def test_register_entry_when_origin_is_omitted_should_raise(self) -> None:
        """Omitting the argument is a missing origin, not a silent default."""
        product = ProductFactory()
        actor = _administrator()
        activate_stock_control(product, count=40, actor=actor)
        with pytest.raises(InvalidEntryOriginError):
            register_entry(product, quantity=5, actor=actor)
        assert StockLevel.objects.get(product=product).quantity == 40
        assert StockMovement.objects.filter(product=product).count() == 1

    def test_register_entry_when_control_was_never_activated_should_raise(
        self,
    ) -> None:
        """A Product nobody counted has no balance to receive merchandise."""
        product = ProductFactory()
        with pytest.raises(StockControlInactiveError):
            register_entry(
                product,
                quantity=5,
                origin=EntryOrigin.GENERAL,
                actor=_administrator(),
            )
        assert not StockLevel.objects.filter(product=product).exists()
        assert not StockMovement.objects.filter(product=product).exists()

    def test_register_entry_when_control_is_frozen_should_raise(self) -> None:
        """Deactivation halts every movement writer, manual ones included."""
        product = ProductFactory()
        actor = _administrator()
        activate_stock_control(product, count=40, actor=actor)
        deactivate_stock_control(product, actor=actor)
        with pytest.raises(StockControlInactiveError):
            register_entry(product, quantity=5, origin=EntryOrigin.GENERAL, actor=actor)
        level = StockLevel.objects.get(product=product)
        assert level.quantity == 40
        assert StockMovement.objects.filter(product=product).count() == 1

    def test_register_entry_when_it_succeeds_should_emit_the_audit_row_atomically(
        self,
    ) -> None:
        """STOCK_ENTRY_REGISTERED carries actor, Product and before/after."""
        product = ProductFactory()
        actor = _administrator()
        activate_stock_control(product, count=40, actor=actor)
        register_entry(product, quantity=12, origin=EntryOrigin.GENERAL, actor=actor)
        row = AuditLog.objects.get(
            action=AuditLog.Action.STOCK_ENTRY_REGISTERED,
            entity_id=product.pk,
        )
        assert row.user_id == actor.pk
        assert row.entity_type == "products.product"
        assert row.field == "stock_quantity"
        assert row.old_value == "40"
        assert row.new_value == "52"

    def test_register_entry_when_the_audit_write_fails_should_write_nothing(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A failed audit row aborts the entry: no movement, no balance."""
        product = ProductFactory()
        actor = _administrator()
        activate_stock_control(product, count=40, actor=actor)
        monkeypatch.setattr("apps.inventory.services.log_action", _explode_audit_log)
        with pytest.raises(AuditLogWriteError), transaction.atomic():
            register_entry(
                product, quantity=12, origin=EntryOrigin.GENERAL, actor=actor
            )
        assert StockLevel.objects.get(product=product).quantity == 40
        assert StockMovement.objects.filter(product=product).count() == 1

    @pytest.mark.parametrize("quantity", _NON_POSITIVE_WHOLE_QUANTITY)
    def test_register_entry_when_quantity_is_not_a_positive_whole_int_should_raise(
        self, quantity: object
    ) -> None:
        """Arrivals are whole units above zero: fractions, strings, zero refused.

        Zero is refused because an arrival that changes nothing cannot be
        a ``receipt`` - the database dictates that kind a positive delta,
        and the service must refuse with a domain error rather than leak
        an ``IntegrityError`` at the caller.
        """
        product = ProductFactory()
        actor = _administrator()
        activate_stock_control(product, count=40, actor=actor)
        with pytest.raises(InvalidStockQuantityError):
            register_entry(
                product,
                quantity=cast(int, quantity),
                origin=EntryOrigin.GENERAL,
                actor=actor,
            )
        assert StockLevel.objects.get(product=product).quantity == 40
        assert StockMovement.objects.filter(product=product).count() == 1

    @pytest.mark.parametrize("origin", [None, "", "almacen", "devolucion"])
    def test_register_entry_when_origin_is_not_an_accepted_one_should_raise(
        self, origin: str | None
    ) -> None:
        """An entry without an accepted origin is refused, never recorded.

        Only ``general`` and ``sale_return`` exist, each with its own
        Sale/note contract; a missing, empty or unknown origin stays
        outside both paths.
        """
        product = ProductFactory()
        actor = _administrator()
        activate_stock_control(product, count=40, actor=actor)
        with pytest.raises(InvalidEntryOriginError):
            register_entry(product, quantity=5, origin=origin, actor=actor)
        assert StockLevel.objects.get(product=product).quantity == 40
        assert StockMovement.objects.filter(product=product).count() == 1
        assert not AuditLog.objects.filter(
            action=AuditLog.Action.STOCK_ENTRY_REGISTERED, entity_id=product.pk
        ).exists()

    def test_register_entry_when_a_general_origin_carries_a_sale_should_raise(
        self,
    ) -> None:
        """A plain arrival may not carry a commercial origin it does not explain.

        Silently dropping the reference would leave the caller believing
        a Sale was recorded when the ledger says otherwise, so the
        mismatch is refused instead: the ``sale`` reference belongs to
        ``origin="sale_return"`` alone.
        """
        product = ProductFactory()
        actor = _administrator()
        activate_stock_control(product, count=40, actor=actor)
        with pytest.raises(EntrySaleReferenceNotAllowedError):
            register_entry(
                product,
                quantity=5,
                origin=EntryOrigin.GENERAL,
                actor=actor,
                sale=cast(Sale, SaleFactory(vendor=_vendor())),
            )
        assert StockLevel.objects.get(product=product).quantity == 40
        assert StockMovement.objects.filter(product=product).count() == 1
        assert not StockMovement.objects.filter(
            product=product, sale__isnull=False
        ).exists()


@pytest.mark.django_db
class TestRegisterSaleLinkedEntry:
    """A closed-generation return re-enters as an entry that keeps its origin (FR-041).

    Merchandise a Sale deducted under a *closed* generation cannot come
    back as a ``sale_return``: that would reach into history that is over
    (BR-031), and the sale-return service refuses it with the typed
    ``PriorGenerationReturnError``. The door is
    ``register_entry(origin="sale_return")`` - a positive ``receipt`` of
    the generation in force carrying the ``sale`` commercial reference and
    a mandatory note identifying it - judged against
    ``prior_quota = prior_deduction - reentered``, the units that Sale
    deducted in closed generations and has not already re-entered, and
    additionally bounded by ``outstanding`` so a restocking edit in the
    current generation cannot widen it. It is therefore never a
    ``sale_return``, never feeds the pending formula, and a second entry
    meets whatever the first one left. A Sale whose deduction lives in the
    generation in force is refused with
    ``EntryCurrentGenerationSaleError``: those units belong to
    ``record_sale_return``.
    """

    @pytest.mark.parametrize("note", ["", "   "])
    def test_sale_linked_entry_when_the_note_is_missing_should_raise(
        self, note: str
    ) -> None:
        """An entry that keeps the commercial reference must also name it in words.

        A ``receipt`` row without a note is a reference the business
        cannot read later, so the service refuses before anything is
        written: no movement, no balance change, no audit row.
        """
        product = ProductFactory()
        administrator = _administrator()
        vendor = _vendor()
        sale, _level = _prior_generation_sale(
            product, deducted=10, administrator=administrator, vendor=vendor
        )
        with pytest.raises(EntryNoteRequiredError):
            register_entry(
                product,
                quantity=5,
                origin=EntryOrigin.SALE_RETURN,
                actor=administrator,
                note=note,
                sale=sale,
            )
        assert StockLevel.objects.get(product=product).quantity == 10
        assert not StockMovement.objects.filter(
            product=product, kind=StockMovement.Kind.RECEIPT
        ).exists()
        assert not AuditLog.objects.filter(
            action=AuditLog.Action.STOCK_ENTRY_REGISTERED, entity_id=product.pk
        ).exists()

    def test_sale_linked_entry_when_the_sale_reference_is_missing_should_raise(
        self,
    ) -> None:
        """Without the Sale there is no commercial origin, so there is no entry."""
        product = ProductFactory()
        administrator = _administrator()
        _prior_generation_sale(
            product, deducted=10, administrator=administrator, vendor=_vendor()
        )
        with pytest.raises(EntrySaleReferenceRequiredError):
            register_entry(
                product,
                quantity=5,
                origin=EntryOrigin.SALE_RETURN,
                actor=administrator,
                note="Devolución de ruta",
                sale=None,
            )
        assert StockLevel.objects.get(product=product).quantity == 10
        assert StockMovement.objects.filter(product=product).count() == 3
        assert not AuditLog.objects.filter(
            action=AuditLog.Action.STOCK_ENTRY_REGISTERED, entity_id=product.pk
        ).exists()

    def test_sale_linked_entry_when_the_sale_does_not_exist_should_raise(
        self,
    ) -> None:
        """A Sale reference that is not in the database invents no stock.

        The service resolves the reference before believing it: an
        instance that was never persisted carries a primary key but no
        history, so there is nothing to re-enter.
        """
        product = ProductFactory()
        administrator = _administrator()
        _prior_generation_sale(
            product, deducted=10, administrator=administrator, vendor=_vendor()
        )
        unsaved_sale = cast(Sale, SaleFactory.build())
        with pytest.raises(EntrySaleNotFoundError) as excinfo:
            register_entry(
                product,
                quantity=5,
                origin=EntryOrigin.SALE_RETURN,
                actor=administrator,
                note="Devolución de ruta",
                sale=unsaved_sale,
            )
        assert excinfo.value.sale_id == unsaved_sale.pk
        assert StockLevel.objects.get(product=product).quantity == 10
        assert not StockMovement.objects.filter(
            product=product, kind=StockMovement.Kind.RECEIPT
        ).exists()

    def test_sale_linked_entry_when_the_sale_never_deducted_the_product_should_raise(
        self,
    ) -> None:
        """The deduction must be real: no deduction, nothing to bring back."""
        product = ProductFactory()
        administrator = _administrator()
        activate_stock_control(product, count=40, actor=administrator)
        never_deducted = cast(Sale, SaleFactory(vendor=_vendor()))
        with pytest.raises(EntryDeductionNotFoundError) as excinfo:
            register_entry(
                product,
                quantity=5,
                origin=EntryOrigin.SALE_RETURN,
                actor=administrator,
                note="Devolución de ruta",
                sale=never_deducted,
            )
        assert excinfo.value.sale_id == never_deducted.pk
        assert excinfo.value.product_name == product.name
        assert StockLevel.objects.get(product=product).quantity == 40
        assert not StockMovement.objects.filter(
            product=product, kind=StockMovement.Kind.RECEIPT
        ).exists()

    def test_sale_linked_entry_when_the_sale_is_cancelled_should_still_reenter(
        self,
    ) -> None:
        """A cancelled prior-generation Sale still re-enters as a receipt.

        The cancellation restitutes only the current generation, so this
        closed-generation deduction stays owed physically: merchandise may
        still walk back in, and it does so as a ``receipt`` of the
        generation in force carrying the Sale as commercial origin - never
        as a ``sale_return``, never touching that Sale's pending (ADR 0021
        / BR-031). The cancelled Sale is left exactly as it was.
        """
        product = ProductFactory()
        administrator = _administrator()
        vendor = _vendor()
        sale, _level = _prior_generation_sale(
            product, deducted=10, administrator=administrator, vendor=vendor
        )
        cancelled = cancel_sale(
            sale=sale,
            actor=vendor,
            reason=Sale.CancellationReason.ERROR_AL_REGISTRAR,
        )
        movement = register_entry(
            product,
            quantity=6,
            origin=EntryOrigin.SALE_RETURN,
            actor=administrator,
            note="Devolución de ruta tras la anulación",
            sale=cancelled,
        )
        assert movement.kind == StockMovement.Kind.RECEIPT
        assert movement.delta == 6
        assert movement.sale_id == sale.pk
        assert movement.control_generation == 2
        assert pending_deduction(sale, product) == 0
        assert StockLevel.objects.get(product=product).quantity == 16
        assert _ledger_sum(product) == 16
        cancelled.refresh_from_db()
        assert cancelled.status == Sale.Status.CANCELLED
        assert cancelled.version == 2  # the cancellation only

    def test_sale_linked_entry_when_it_exceeds_the_prior_quota_should_raise(
        self,
    ) -> None:
        """The quota is what the Sale still owes: 10 sold, 10 may come back."""
        product = ProductFactory()
        administrator = _administrator()
        sale, _level = _prior_generation_sale(
            product, deducted=10, administrator=administrator, vendor=_vendor()
        )
        with pytest.raises(EntryExceedsReentryQuotaError) as excinfo:
            register_entry(
                product,
                quantity=11,
                origin=EntryOrigin.SALE_RETURN,
                actor=administrator,
                note="Devolución de ruta",
                sale=sale,
            )
        assert excinfo.value.requested == 11
        assert excinfo.value.quota == 10
        assert StockLevel.objects.get(product=product).quantity == 10
        assert StockMovement.objects.filter(product=product).count() == 3
        assert not AuditLog.objects.filter(
            action=AuditLog.Action.STOCK_ENTRY_REGISTERED, entity_id=product.pk
        ).exists()

    def test_sale_linked_entry_when_a_second_entry_lands_should_cap_by_what_remains(
        self,
    ) -> None:
        """Double counting is impossible: 10 sold, 6 then 4 in, nothing else.

        The cap is what has *not* come back yet (historical deduction
        minus prior linked reentries), so the second entry meets only
        what the first one left, and the third has an empty quota.
        """
        product = ProductFactory()
        administrator = _administrator()
        sale, _level = _prior_generation_sale(
            product, deducted=10, administrator=administrator, vendor=_vendor()
        )
        register_entry(
            product,
            quantity=6,
            origin=EntryOrigin.SALE_RETURN,
            actor=administrator,
            note="Devolución parcial",
            sale=sale,
        )
        register_entry(
            product,
            quantity=4,
            origin=EntryOrigin.SALE_RETURN,
            actor=administrator,
            note="Devolución restante",
            sale=sale,
        )
        with pytest.raises(EntryExceedsReentryQuotaError) as excinfo:
            register_entry(
                product,
                quantity=1,
                origin=EntryOrigin.SALE_RETURN,
                actor=administrator,
                note="Devolución de más",
                sale=sale,
            )
        assert excinfo.value.requested == 1
        assert excinfo.value.quota == 0
        level = StockLevel.objects.get(product=product)
        assert level.quantity == 20  # 10 reopened, +6 and +4 from the two entries
        assert (
            StockMovement.objects.filter(
                product=product, kind=StockMovement.Kind.RECEIPT
            ).count()
            == 2
        )
        assert _ledger_sum(product) == 20

    def test_sale_linked_entry_should_leave_the_pending_deduction_untouched(
        self,
    ) -> None:
        """The entry contributes to the ledger and to nothing else, pending included.

        The pending is computed from the Sale's lifecycle kinds only
        (scoped *by name*), so the ``receipt`` row - however much it
        carries the Sale - never enters that arithmetic: measured before
        and after the entry, the value does not move and the lifecycle
        set does not grow, even though the Sale gained a movement.
        """
        product = ProductFactory()
        administrator = _administrator()
        sale, _level = _prior_generation_sale(
            product, deducted=10, administrator=administrator, vendor=_vendor()
        )
        lifecycle = StockMovement.objects.filter(
            sale=sale, product=product, kind__in=PENDING_DEDUCTION_KINDS
        )
        pending_before = pending_deduction(sale, product)
        lifecycle_before = lifecycle.count()
        movement = register_entry(
            product,
            quantity=10,
            origin=EntryOrigin.SALE_RETURN,
            actor=administrator,
            note="Devolución completa",
            sale=sale,
        )
        pending_after = pending_deduction(sale, product)
        assert pending_before == pending_after == 0
        assert lifecycle.count() == lifecycle_before == 1  # the original sale only
        assert movement.kind == StockMovement.Kind.RECEIPT
        assert movement.sale_id == sale.pk
        assert not lifecycle.filter(kind=StockMovement.Kind.SALE_RETURN).exists()

    def test_sale_linked_entry_when_the_sale_predates_the_generation_should_restock(
        self,
    ) -> None:
        """The accepted entry is a positive ``receipt`` of the current generation."""
        product = ProductFactory()
        administrator = _administrator()
        sale, level = _prior_generation_sale(
            product, deducted=10, administrator=administrator, vendor=_vendor()
        )
        movement = register_entry(
            product,
            quantity=6,
            origin=EntryOrigin.SALE_RETURN,
            actor=administrator,
            note="Devolución de la ruta 12",
            sale=sale,
        )
        reloaded = StockLevel.objects.get(product=product)
        assert movement.kind == StockMovement.Kind.RECEIPT
        assert movement.delta == 6
        assert movement.balance_after == 16
        assert movement.sale_id == sale.pk
        assert movement.actor_id == administrator.pk
        assert movement.note == "Devolución de la ruta 12"
        assert movement.control_generation == level.control_generation == 2
        assert movement.seq == 4  # initial, sale, reactivation, entry
        assert reloaded.quantity == 16
        assert _ledger_sum(product) == 16

    def test_sale_linked_entry_when_control_is_frozen_should_raise(self) -> None:
        """A frozen balance accepts no movement, closed generation or not."""
        product = ProductFactory()
        administrator = _administrator()
        sale, _level = _prior_generation_sale(
            product, deducted=10, administrator=administrator, vendor=_vendor()
        )
        deactivate_stock_control(product, actor=administrator)
        with pytest.raises(StockControlInactiveError):
            register_entry(
                product,
                quantity=3,
                origin=EntryOrigin.SALE_RETURN,
                actor=administrator,
                note="Devolución de ruta",
                sale=sale,
            )
        assert StockLevel.objects.get(product=product).quantity == 10
        assert StockMovement.objects.filter(product=product).count() == 3

    def test_sale_linked_entry_when_control_was_never_activated_should_raise(
        self,
    ) -> None:
        """A Product nobody counted has no generation in force to enter stock into."""
        product = ProductFactory()
        with pytest.raises(StockControlInactiveError):
            register_entry(
                product,
                quantity=3,
                origin=EntryOrigin.SALE_RETURN,
                actor=_administrator(),
                note="Devolución de ruta",
                sale=cast(Sale, SaleFactory(vendor=_vendor())),
            )
        assert not StockLevel.objects.filter(product=product).exists()
        assert not StockMovement.objects.filter(product=product).exists()

    def test_sale_linked_entry_when_it_succeeds_should_emit_the_audit_row(
        self,
    ) -> None:
        """STOCK_ENTRY_REGISTERED carries actor, Product and the movement's Sale.

        The audit row is the stock vocabulary's own - the ADR fixes six
        stock actions and none of them is a dedicated "sale-linked entry"
        one - so the Sale of origin it needs is on the movement the row
        describes: same Product, same before/after balances, same
        transaction.
        """
        product = ProductFactory()
        administrator = _administrator()
        sale, _level = _prior_generation_sale(
            product, deducted=10, administrator=administrator, vendor=_vendor()
        )
        register_entry(
            product,
            quantity=6,
            origin=EntryOrigin.SALE_RETURN,
            actor=administrator,
            note="Devolución de la ruta 12",
            sale=sale,
        )
        row = AuditLog.objects.get(
            action=AuditLog.Action.STOCK_ENTRY_REGISTERED, entity_id=product.pk
        )
        movement = StockMovement.objects.get(
            product=product, kind=StockMovement.Kind.RECEIPT
        )
        assert row.user_id == administrator.pk
        assert row.entity_type == "products.product"
        assert row.field == "stock_quantity"
        assert row.old_value == "10"
        assert row.new_value == "16"
        assert int(row.new_value) - int(row.old_value) == movement.delta
        assert movement.sale_id == sale.pk

    def test_sale_linked_entry_when_the_audit_write_fails_should_write_nothing(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Movement and audit row land together or not at all."""
        product = ProductFactory()
        administrator = _administrator()
        sale, _level = _prior_generation_sale(
            product, deducted=10, administrator=administrator, vendor=_vendor()
        )
        monkeypatch.setattr("apps.inventory.services.log_action", _explode_audit_log)
        with pytest.raises(AuditLogWriteError), transaction.atomic():
            register_entry(
                product,
                quantity=6,
                origin=EntryOrigin.SALE_RETURN,
                actor=administrator,
                note="Devolución de ruta",
                sale=sale,
            )
        assert StockLevel.objects.get(product=product).quantity == 10
        assert not StockMovement.objects.filter(
            product=product, kind=StockMovement.Kind.RECEIPT
        ).exists()

    def test_sale_linked_entry_when_the_balance_write_fails_should_write_nothing(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A failed balance write aborts the entry before any audit row exists."""
        product = ProductFactory()
        administrator = _administrator()
        sale, _level = _prior_generation_sale(
            product, deducted=10, administrator=administrator, vendor=_vendor()
        )
        monkeypatch.setattr(StockLevel, "save", _explode_balance_save)
        with pytest.raises(IntegrityError), transaction.atomic():
            register_entry(
                product,
                quantity=6,
                origin=EntryOrigin.SALE_RETURN,
                actor=administrator,
                note="Devolución de ruta",
                sale=sale,
            )
        assert StockLevel.objects.get(product=product).quantity == 10
        assert not StockMovement.objects.filter(
            product=product, kind=StockMovement.Kind.RECEIPT
        ).exists()
        assert not AuditLog.objects.filter(
            action=AuditLog.Action.STOCK_ENTRY_REGISTERED, entity_id=product.pk
        ).exists()


@pytest.mark.django_db
class TestSaleLinkedEntryQuota:
    """The read seam of the closed-generation door (BR-031).

    ``sale_linked_entry_quota`` mirrors ``pending_deduction`` for the other
    return door. It answers ``max(0, min(prior_quota, outstanding))``:
    only units the Sale deducted in *closed* generations and has not
    already re-entered, never more than the Sale still owes physically.
    Pinning the seam independently of the writer is what keeps the two
    numbers from silently drifting into each other's territory.
    """

    def test_sale_linked_entry_quota_when_the_deduction_is_prior_should_return_it(
        self,
    ) -> None:
        """A Sale that deducted 10 under a closed generation has 10 to re-enter."""
        product = ProductFactory()
        administrator = _administrator()
        sale, _level = _prior_generation_sale(
            product, deducted=10, administrator=administrator, vendor=_vendor()
        )
        assert sale_linked_entry_quota(sale, product) == 10

    def test_sale_linked_entry_quota_when_everything_already_came_back_should_be_zero(
        self,
    ) -> None:
        """Re-entered units are subtracted: nothing left, nothing offered."""
        product = ProductFactory()
        administrator = _administrator()
        sale, _level = _prior_generation_sale(
            product, deducted=10, administrator=administrator, vendor=_vendor()
        )
        register_entry(
            product,
            quantity=10,
            origin=EntryOrigin.SALE_RETURN,
            actor=administrator,
            note="Devolución completa",
            sale=sale,
        )
        assert sale_linked_entry_quota(sale, product) == 0

    def test_sale_linked_entry_quota_when_the_deduction_is_current_should_be_zero(
        self,
    ) -> None:
        """The entry door never sees the current generation's pending."""
        product = ProductFactory()
        administrator = _administrator()
        sale, _level = _controlled_sale(
            product, deducted=10, administrator=administrator, vendor=_vendor()
        )
        assert pending_deduction(sale, product) == 10
        assert sale_linked_entry_quota(sale, product) == 0

    def test_sale_linked_entry_quota_when_pending_is_negative_should_cap_by_outstanding(
        self,
    ) -> None:
        """A historical restock narrows the entry to what the Sale still owes.

        The Sale deducted 10 in a closed generation, but a pre-ADR-0021
        positive ``sale_modification`` in the current one already brought 8
        back. The capped writer can no longer produce that row, so the test
        seeds it directly. Only 2 of the historical deduction is still out in
        the world, so the entry may re-enter at most 2 even though
        ``prior_quota`` is still 10.
        """
        product = ProductFactory()
        administrator = _administrator()
        vendor = _vendor()
        sale, _level = _prior_generation_sale(
            product, deducted=10, administrator=administrator, vendor=vendor
        )
        seed_historical_restock(sale, product, units=8, actor=vendor)
        assert pending_deduction(sale, product) == -8
        assert sale_linked_entry_quota(sale, product) == 2

    def test_sale_linked_entry_quota_when_never_controlled_should_be_zero(
        self,
    ) -> None:
        """No generation in force means no quota to read."""
        sale = cast(Sale, SaleFactory(vendor=_vendor()))
        assert sale_linked_entry_quota(sale, ProductFactory()) == 0


@pytest.mark.django_db
class TestReturnDoorSeparation:
    """Each return door spends only its own quota, in any order (BR-030 / BR-031).

    B' splits what a Sale still owes into two numbers that are never
    interchangeable: ``pending`` (units deducted in the generation in
    force, spent by ``record_sale_return``) and ``prior_quota`` (units
    deducted in closed generations and not re-entered, spent by
    ``register_entry(origin="sale_return")``, capped by ``outstanding``). A
    mixed Sale - one that deducted in a closed generation and again in the
    current one - is the case that proves the separation, because both
    numbers are non-zero and each door must see exactly its own.
    """

    def test_mixed_sale_should_report_each_quota_separately(self) -> None:
        """A Sale that deducted in both generations has two different caps."""
        product = ProductFactory()
        administrator = _administrator()
        sale, _level = _mixed_generation_sale(
            product,
            deducted=10,
            added=6,
            administrator=administrator,
            vendor=_vendor(),
        )
        assert pending_deduction(sale, product) == 6
        assert sale_linked_entry_quota(sale, product) == 10

    def test_return_door_when_prior_entry_lands_first_should_leave_pending_untouched(
        self,
    ) -> None:
        """Entry then return: the entry spends prior units, the pending stays whole."""
        product = ProductFactory()
        administrator = _administrator()
        sale, _level = _mixed_generation_sale(
            product,
            deducted=10,
            added=6,
            administrator=administrator,
            vendor=_vendor(),
        )
        register_entry(
            product,
            quantity=4,
            origin=EntryOrigin.SALE_RETURN,
            actor=administrator,
            note="Devolución de la generación cerrada",
            sale=sale,
        )
        assert pending_deduction(sale, product) == 6
        assert sale_linked_entry_quota(sale, product) == 6
        record_sale_return(sale, product, quantity=6, actor=administrator)
        assert pending_deduction(sale, product) == 0
        register_entry(
            product,
            quantity=6,
            origin=EntryOrigin.SALE_RETURN,
            actor=administrator,
            note="Devolución restante de la generación cerrada",
            sale=sale,
        )
        assert sale_linked_entry_quota(sale, product) == 0
        with pytest.raises(EntryExceedsReentryQuotaError) as excinfo:
            register_entry(
                product,
                quantity=1,
                origin=EntryOrigin.SALE_RETURN,
                actor=administrator,
                note="Devolución de más",
                sale=sale,
            )
        assert excinfo.value.quota == 0
        with pytest.raises(SaleReturnExceedsPendingError) as return_excinfo:
            record_sale_return(sale, product, quantity=1, actor=administrator)
        assert return_excinfo.value.pending == 0
        level = StockLevel.objects.get(product=product)
        assert level.quantity == 20
        assert _ledger_sum(product) == 20

    def test_return_door_when_current_return_is_first_should_leave_prior_quota(
        self,
    ) -> None:
        """Return then entry: the return spends the pending, prior units stay whole."""
        product = ProductFactory()
        administrator = _administrator()
        sale, _level = _mixed_generation_sale(
            product,
            deducted=10,
            added=6,
            administrator=administrator,
            vendor=_vendor(),
        )
        record_sale_return(sale, product, quantity=6, actor=administrator)
        assert pending_deduction(sale, product) == 0
        assert sale_linked_entry_quota(sale, product) == 10
        register_entry(
            product,
            quantity=10,
            origin=EntryOrigin.SALE_RETURN,
            actor=administrator,
            note="Devolución de la generación cerrada",
            sale=sale,
        )
        assert sale_linked_entry_quota(sale, product) == 0
        with pytest.raises(EntryExceedsReentryQuotaError) as excinfo:
            register_entry(
                product,
                quantity=1,
                origin=EntryOrigin.SALE_RETURN,
                actor=administrator,
                note="Devolución de más",
                sale=sale,
            )
        assert excinfo.value.quota == 0
        with pytest.raises(SaleReturnExceedsPendingError) as return_excinfo:
            record_sale_return(sale, product, quantity=1, actor=administrator)
        assert return_excinfo.value.pending == 0
        level = StockLevel.objects.get(product=product)
        assert level.quantity == 20
        assert _ledger_sum(product) == 20

    def test_return_doors_when_interleaved_should_each_consume_only_its_own_quota(
        self,
    ) -> None:
        """Alternating the two doors never borrows from the other's number."""
        product = ProductFactory()
        administrator = _administrator()
        sale, _level = _mixed_generation_sale(
            product,
            deducted=10,
            added=8,
            administrator=administrator,
            vendor=_vendor(),
        )
        # pending 8, prior quota 10, outstanding 18; the edit left the
        # shelf with 2 units.
        register_entry(
            product,
            quantity=3,
            origin=EntryOrigin.SALE_RETURN,
            actor=administrator,
            note="Entrada 1",
            sale=sale,
        )
        assert sale_linked_entry_quota(sale, product) == 7
        assert pending_deduction(sale, product) == 8
        record_sale_return(sale, product, quantity=5, actor=administrator)
        assert pending_deduction(sale, product) == 3
        assert sale_linked_entry_quota(sale, product) == 7
        register_entry(
            product,
            quantity=2,
            origin=EntryOrigin.SALE_RETURN,
            actor=administrator,
            note="Entrada 2",
            sale=sale,
        )
        assert sale_linked_entry_quota(sale, product) == 5
        record_sale_return(sale, product, quantity=3, actor=administrator)
        assert pending_deduction(sale, product) == 0
        assert sale_linked_entry_quota(sale, product) == 5
        register_entry(
            product,
            quantity=5,
            origin=EntryOrigin.SALE_RETURN,
            actor=administrator,
            note="Entrada 3",
            sale=sale,
        )
        assert sale_linked_entry_quota(sale, product) == 0
        assert pending_deduction(sale, product) == 0
        level = StockLevel.objects.get(product=product)
        assert level.quantity == 20
        assert _ledger_sum(product) == 20

    def test_return_door_when_each_exceeds_its_quota_should_refuse_independently(
        self,
    ) -> None:
        """The pending and the prior quota are two ceilings, not one pool."""
        product = ProductFactory()
        administrator = _administrator()
        sale, _level = _mixed_generation_sale(
            product,
            deducted=10,
            added=6,
            administrator=administrator,
            vendor=_vendor(),
        )
        with pytest.raises(SaleReturnExceedsPendingError) as excinfo:
            record_sale_return(sale, product, quantity=7, actor=administrator)
        assert excinfo.value.requested == 7
        assert excinfo.value.pending == 6
        with pytest.raises(EntryExceedsReentryQuotaError) as entry_excinfo:
            register_entry(
                product,
                quantity=11,
                origin=EntryOrigin.SALE_RETURN,
                actor=administrator,
                note="Devolución de más",
                sale=sale,
            )
        assert entry_excinfo.value.requested == 11
        assert entry_excinfo.value.quota == 10
        # Neither refusal wrote anything: the shelf still holds the edit's 4.
        assert StockLevel.objects.get(product=product).quantity == 4
        register_entry(
            product,
            quantity=10,
            origin=EntryOrigin.SALE_RETURN,
            actor=administrator,
            note="Devolución de la generación cerrada",
            sale=sale,
        )
        record_sale_return(sale, product, quantity=6, actor=administrator)
        assert StockLevel.objects.get(product=product).quantity == 20
        assert _ledger_sum(product) == 20

    def test_sale_linked_entry_when_the_sale_only_deducted_now_should_raise(
        self,
    ) -> None:
        """No prior deduction means the entry door names the right door."""
        product = ProductFactory()
        administrator = _administrator()
        sale, _level = _controlled_sale(
            product, deducted=10, administrator=administrator, vendor=_vendor()
        )
        with pytest.raises(EntryCurrentGenerationSaleError) as excinfo:
            register_entry(
                product,
                quantity=1,
                origin=EntryOrigin.SALE_RETURN,
                actor=administrator,
                note="Devolución de ruta",
                sale=sale,
            )
        assert excinfo.value.product_name == product.name
        assert excinfo.value.sale_id == sale.pk
        assert StockLevel.objects.get(product=product).quantity == 10
        assert not StockMovement.objects.filter(
            product=product, kind=StockMovement.Kind.RECEIPT
        ).exists()
        assert pending_deduction(sale, product) == 10

    def test_sale_linked_entry_when_the_prior_deduction_is_net_zero_should_raise(
        self,
    ) -> None:
        """A prior deduction already returned inside its generation is gone.

        The Sale deducted 10 in generation 1 and the full 10 walked back
        before control closed, so the *net* prior deduction is zero even
        though lifecycle history exists. The entry door must refuse with
        the typed current-generation error, not offer units that are no
        longer out.
        """
        product = ProductFactory()
        administrator = _administrator()
        vendor = _vendor()
        sale, _level = _controlled_sale(
            product, deducted=10, administrator=administrator, vendor=vendor
        )
        record_sale_return(sale, product, quantity=10, actor=administrator)
        deactivate_stock_control(product, actor=administrator)
        activate_stock_control(product, count=20, actor=administrator)
        assert pending_deduction(sale, product) == 0
        assert sale_linked_entry_quota(sale, product) == 0
        with pytest.raises(EntryCurrentGenerationSaleError):
            register_entry(
                product,
                quantity=1,
                origin=EntryOrigin.SALE_RETURN,
                actor=administrator,
                note="Devolución de ruta",
                sale=sale,
            )

    def test_sale_linked_entry_when_prior_quota_is_exhausted_should_raise_quota_error(
        self,
    ) -> None:
        """Prior deductions existed, so exhaustion is not the typed door error."""
        product = ProductFactory()
        administrator = _administrator()
        sale, _level = _prior_generation_sale(
            product, deducted=10, administrator=administrator, vendor=_vendor()
        )
        register_entry(
            product,
            quantity=10,
            origin=EntryOrigin.SALE_RETURN,
            actor=administrator,
            note="Devolución completa",
            sale=sale,
        )
        with pytest.raises(EntryExceedsReentryQuotaError) as excinfo:
            register_entry(
                product,
                quantity=1,
                origin=EntryOrigin.SALE_RETURN,
                actor=administrator,
                note="Devolución de más",
                sale=sale,
            )
        assert excinfo.value.quota == 0

    def test_sale_linked_entry_when_pending_is_negative_should_cap_by_outstanding(
        self,
    ) -> None:
        """The entry never brings back more than the Sale still owes.

        The Sale deducted 10 in a closed generation and a pre-ADR-0021
        positive modification already returned 8, so ``prior_quota`` is still
        10 but only 2 units are physically attributable to the Sale. The
        capped writer can no longer produce that historical row, so it is
        seeded directly. The entry is capped at 2 and, once they come back,
        refuses everything else - including units the prior quota would still
        nominally allow.
        """
        product = ProductFactory()
        administrator = _administrator()
        vendor = _vendor()
        sale, _level = _prior_generation_sale(
            product, deducted=10, administrator=administrator, vendor=vendor
        )
        seed_historical_restock(sale, product, units=8, actor=vendor)
        assert pending_deduction(sale, product) == -8
        assert sale_linked_entry_quota(sale, product) == 2
        with pytest.raises(EntryExceedsReentryQuotaError) as excinfo:
            register_entry(
                product,
                quantity=3,
                origin=EntryOrigin.SALE_RETURN,
                actor=administrator,
                note="Devolución de más",
                sale=sale,
            )
        assert excinfo.value.requested == 3
        assert excinfo.value.quota == 2
        register_entry(
            product,
            quantity=2,
            origin=EntryOrigin.SALE_RETURN,
            actor=administrator,
            note="Devolución de lo que queda",
            sale=sale,
        )
        assert sale_linked_entry_quota(sale, product) == 0
        with pytest.raises(EntryExceedsReentryQuotaError) as excinfo:
            register_entry(
                product,
                quantity=1,
                origin=EntryOrigin.SALE_RETURN,
                actor=administrator,
                note="Devolución de más",
                sale=sale,
            )
        assert excinfo.value.quota == 0
        level = StockLevel.objects.get(product=product)
        assert level.quantity == 20
        assert _ledger_sum(product) == 20

    def test_sale_linked_entry_when_replayed_after_success_should_not_reenter_twice(
        self,
    ) -> None:
        """A retry meets the quota the first attempt left, so it cannot duplicate.

        The return doors carry no ``operation_id`` by design; their replay
        protection is the quota itself, read under the balance lock. The
        identifier-reuse contract (``already_applied`` / ``conflict``)
        belongs to the counting door and is pinned in
        ``TestRegisterCount``.
        """
        product = ProductFactory()
        administrator = _administrator()
        sale, _level = _prior_generation_sale(
            product, deducted=10, administrator=administrator, vendor=_vendor()
        )
        register_entry(
            product,
            quantity=6,
            origin=EntryOrigin.SALE_RETURN,
            actor=administrator,
            note="Devolución parcial",
            sale=sale,
        )
        with pytest.raises(EntryExceedsReentryQuotaError) as excinfo:
            register_entry(
                product,
                quantity=6,
                origin=EntryOrigin.SALE_RETURN,
                actor=administrator,
                note="Reintento de la misma devolución",
                sale=sale,
            )
        assert excinfo.value.quota == 4
        assert (
            StockMovement.objects.filter(
                product=product, kind=StockMovement.Kind.RECEIPT
            ).count()
            == 1
        )
        assert StockLevel.objects.get(product=product).quantity == 16

    def test_record_sale_return_when_replayed_after_success_should_not_return_twice(
        self,
    ) -> None:
        """A retried return meets an empty pending instead of restocking again."""
        product = ProductFactory()
        administrator = _administrator()
        sale, _level = _controlled_sale(
            product, deducted=10, administrator=administrator, vendor=_vendor()
        )
        record_sale_return(sale, product, quantity=10, actor=administrator)
        with pytest.raises(SaleReturnExceedsPendingError) as excinfo:
            record_sale_return(sale, product, quantity=10, actor=administrator)
        assert excinfo.value.pending == 0
        assert (
            StockMovement.objects.filter(
                product=product, kind=StockMovement.Kind.SALE_RETURN
            ).count()
            == 1
        )
        assert StockLevel.objects.get(product=product).quantity == 20


@pytest.mark.django_db
class TestRegisterLoss:
    """Losses: merchandise physically leaving, with the mandatory author."""

    def test_register_loss_should_decrease_the_balance_with_a_negative_movement(
        self,
    ) -> None:
        """A loss exits the ledger with the physical sign of the change."""
        product = ProductFactory()
        actor = _administrator()
        activate_stock_control(product, count=40, actor=actor)
        movement = register_loss(product, quantity=6, actor=actor, note="Dañado")
        assert movement.kind == StockMovement.Kind.LOSS
        assert movement.delta == -6
        assert movement.balance_after == 34
        assert movement.note == "Dañado"
        assert movement.actor_id == actor.pk
        assert StockLevel.objects.get(product=product).quantity == 34

    def test_register_loss_when_it_succeeds_should_emit_the_audit_row_atomically(
        self,
    ) -> None:
        """STOCK_LOSS_REGISTERED carries actor, Product and before/after."""
        product = ProductFactory()
        actor = _administrator()
        activate_stock_control(product, count=40, actor=actor)
        register_loss(product, quantity=6, actor=actor)
        row = AuditLog.objects.get(
            action=AuditLog.Action.STOCK_LOSS_REGISTERED,
            entity_id=product.pk,
        )
        assert row.user_id == actor.pk
        assert row.entity_type == "products.product"
        assert row.field == "stock_quantity"
        assert row.old_value == "40"
        assert row.new_value == "34"

    def test_register_loss_when_it_exceeds_the_balance_should_raise(self) -> None:
        """A loss of units that are not there is refused by the service.

        The database check on ``balance_after`` would reject the row too,
        but a physical shortage of evidence is a domain fact: the caller
        gets a typed error naming the balance it started from, and the
        ledger and audit trail stay untouched.
        """
        product = ProductFactory()
        actor = _administrator()
        activate_stock_control(product, count=40, actor=actor)
        with pytest.raises(StockBalanceWouldGoNegativeError) as excinfo:
            register_loss(product, quantity=50, actor=actor)
        assert excinfo.value.balance == 40
        assert StockLevel.objects.get(product=product).quantity == 40
        assert StockMovement.objects.filter(product=product).count() == 1
        assert not AuditLog.objects.filter(
            action=AuditLog.Action.STOCK_LOSS_REGISTERED, entity_id=product.pk
        ).exists()

    @pytest.mark.parametrize("quantity", _NON_POSITIVE_WHOLE_QUANTITY)
    def test_register_loss_when_quantity_is_not_a_positive_whole_int_should_raise(
        self, quantity: object
    ) -> None:
        """A loss is whole units above zero: zero would not be a loss."""
        product = ProductFactory()
        actor = _administrator()
        activate_stock_control(product, count=40, actor=actor)
        with pytest.raises(InvalidStockQuantityError):
            register_loss(product, quantity=cast(int, quantity), actor=actor)
        assert StockLevel.objects.get(product=product).quantity == 40
        assert StockMovement.objects.filter(product=product).count() == 1

    def test_register_loss_when_control_is_frozen_should_raise(self) -> None:
        """A frozen balance accepts no further movement, whoever asks."""
        product = ProductFactory()
        actor = _administrator()
        activate_stock_control(product, count=40, actor=actor)
        deactivate_stock_control(product, actor=actor)
        with pytest.raises(StockControlInactiveError):
            register_loss(product, quantity=6, actor=actor)
        assert StockLevel.objects.get(product=product).quantity == 40
        assert StockMovement.objects.filter(product=product).count() == 1

    def test_register_loss_when_the_audit_write_fails_should_write_nothing(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A failed audit row aborts the loss: no movement, no balance."""
        product = ProductFactory()
        actor = _administrator()
        activate_stock_control(product, count=40, actor=actor)
        monkeypatch.setattr("apps.inventory.services.log_action", _explode_audit_log)
        with pytest.raises(AuditLogWriteError), transaction.atomic():
            register_loss(product, quantity=6, actor=actor)
        assert StockLevel.objects.get(product=product).quantity == 40
        assert StockMovement.objects.filter(product=product).count() == 1


@pytest.mark.django_db
class TestRegisterCorrection:
    """Corrections: a discovered discrepancy fixed explicitly, with its sign."""

    def test_register_correction_with_a_positive_delta_should_raise_the_balance(
        self,
    ) -> None:
        """Counted more than the balance said: merchandise was there."""
        product = ProductFactory()
        actor = _administrator()
        activate_stock_control(product, count=40, actor=actor)
        movement = register_correction(product, delta=3, actor=actor)
        assert movement.kind == StockMovement.Kind.CORRECTION
        assert movement.delta == 3
        assert movement.balance_after == 43
        assert StockLevel.objects.get(product=product).quantity == 43

    def test_register_correction_with_a_negative_delta_should_lower_the_balance(
        self,
    ) -> None:
        """Counted less than the balance said: the sign follows reality."""
        product = ProductFactory()
        actor = _administrator()
        activate_stock_control(product, count=40, actor=actor)
        movement = register_correction(
            product, delta=-5, actor=actor, note="Conteo físico"
        )
        assert movement.delta == -5
        assert movement.balance_after == 35
        assert movement.note == "Conteo físico"
        assert StockLevel.objects.get(product=product).quantity == 35

    def test_register_correction_when_the_count_matched_should_record_a_zero_delta(
        self,
    ) -> None:
        """A verified balance stays in the ledger as evidence, not as a no-op."""
        product = ProductFactory()
        actor = _administrator()
        activate_stock_control(product, count=40, actor=actor)
        movement = register_correction(product, delta=0, actor=actor)
        assert movement.delta == 0
        assert movement.balance_after == 40
        assert StockLevel.objects.get(product=product).quantity == 40

    def test_register_correction_when_it_succeeds_should_emit_the_audit_row(
        self,
    ) -> None:
        """STOCK_ADJUSTMENT_REGISTERED carries actor, Product, before/after."""
        product = ProductFactory()
        actor = _administrator()
        activate_stock_control(product, count=40, actor=actor)
        register_correction(product, delta=-5, actor=actor)
        row = AuditLog.objects.get(
            action=AuditLog.Action.STOCK_ADJUSTMENT_REGISTERED,
            entity_id=product.pk,
        )
        assert row.user_id == actor.pk
        assert row.entity_type == "products.product"
        assert row.field == "stock_quantity"
        assert row.old_value == "40"
        assert row.new_value == "35"

    def test_register_correction_when_it_exceeds_the_balance_should_raise(
        self,
    ) -> None:
        """A correction cannot invent units that are not physically there."""
        product = ProductFactory()
        actor = _administrator()
        activate_stock_control(product, count=40, actor=actor)
        with pytest.raises(StockBalanceWouldGoNegativeError) as excinfo:
            register_correction(product, delta=-41, actor=actor)
        assert excinfo.value.delta == -41
        assert StockLevel.objects.get(product=product).quantity == 40
        assert StockMovement.objects.filter(product=product).count() == 1
        assert not AuditLog.objects.filter(
            action=AuditLog.Action.STOCK_ADJUSTMENT_REGISTERED,
            entity_id=product.pk,
        ).exists()

    @pytest.mark.parametrize("delta", _NON_WHOLE_INT_DELTA)
    def test_register_correction_when_delta_is_not_a_whole_int_should_raise(
        self, delta: object
    ) -> None:
        """Only whole units move stock: fractions, strings, bools, None refused."""
        product = ProductFactory()
        actor = _administrator()
        activate_stock_control(product, count=40, actor=actor)
        with pytest.raises(InvalidStockDeltaError):
            register_correction(product, delta=cast(int, delta), actor=actor)
        assert StockLevel.objects.get(product=product).quantity == 40
        assert StockMovement.objects.filter(product=product).count() == 1

    def test_register_correction_when_control_was_never_activated_should_raise(
        self,
    ) -> None:
        """There is no balance to correct on a Product nobody counted."""
        product = ProductFactory()
        with pytest.raises(StockControlInactiveError):
            register_correction(product, delta=3, actor=_administrator())
        assert not StockLevel.objects.filter(product=product).exists()
        assert not StockMovement.objects.filter(product=product).exists()

    def test_register_correction_when_the_audit_write_fails_should_write_nothing(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A failed audit row aborts the correction: no movement, no balance."""
        product = ProductFactory()
        actor = _administrator()
        activate_stock_control(product, count=40, actor=actor)
        monkeypatch.setattr("apps.inventory.services.log_action", _explode_audit_log)
        with pytest.raises(AuditLogWriteError), transaction.atomic():
            register_correction(product, delta=-5, actor=actor)
        assert StockLevel.objects.get(product=product).quantity == 40
        assert StockMovement.objects.filter(product=product).count() == 1


@pytest.mark.django_db
class TestManualOperationsKeepTheLedgerCoherent:
    """Whatever sequence the Administrator runs, the ledger still adds up."""

    def test_manual_operations_after_a_mixed_sequence_should_keep_the_invariant(
        self,
    ) -> None:
        """``quantity == SUM(delta)`` holds after entries, losses, corrections."""
        product = ProductFactory()
        untouched = ProductFactory()
        actor = _administrator()
        activate_stock_control(product, count=40, actor=actor)
        activate_stock_control(untouched, count=7, actor=actor)
        register_entry(product, quantity=12, origin=EntryOrigin.GENERAL, actor=actor)
        register_loss(product, quantity=6, actor=actor, note="Vencido")
        register_correction(product, delta=-3, actor=actor)
        register_entry(product, quantity=2, origin=EntryOrigin.GENERAL, actor=actor)
        register_loss(product, quantity=5, actor=actor)
        register_correction(product, delta=4, actor=actor)
        assert StockLevel.objects.get(product=product).quantity == 44
        assert _ledger_sum(product) == 44
        # A neighbouring Product's balance is untouched by its sibling's traffic.
        assert StockLevel.objects.get(product=untouched).quantity == 7

    def test_manual_operations_should_never_attach_a_sale_reference(self) -> None:
        """These paths know nothing about a Sale: only sales link one."""
        product = ProductFactory()
        actor = _administrator()
        activate_stock_control(product, count=40, actor=actor)
        register_entry(product, quantity=3, origin=EntryOrigin.GENERAL, actor=actor)
        register_loss(product, quantity=1, actor=actor)
        register_correction(product, delta=-2, actor=actor)
        movements = StockMovement.objects.filter(product=product)
        assert not movements.exclude(sale__isnull=True).exists()


@pytest.mark.django_db
class TestPendingDeduction:
    """The pending formula: that Sale's lifecycle kinds, current generation only.

    ``pending = -SUM(delta)`` over the Sale's ``sale``,
    ``sale_modification`` and ``sale_return`` movements for the Product in
    the control generation in force (BR-028 / BR-030). The scoping is the
    rule, not an implementation detail: a ``receipt`` row carrying the
    Sale as commercial origin and a closed generation's deduction are both
    outside it by name. This is the cap of ``record_sale_return`` and of
    nothing else - the linked entry door reads
    ``sale_linked_entry_quota``, so the two doors never spend the same
    units.
    """

    def test_pending_deduction_when_a_sale_deducted_should_negate_the_sum(
        self,
    ) -> None:
        """A Sale that deducted 10 units has 10 pending for that Product."""
        product = ProductFactory()
        administrator = _administrator()
        sale, _level = _controlled_sale(
            product, deducted=10, administrator=administrator, vendor=_vendor()
        )
        assert pending_deduction(sale, product) == 10

    def test_pending_deduction_when_a_return_already_landed_should_count_what_remains(
        self,
    ) -> None:
        """A return consumes pending: 10 sold, 4 returned, 6 still deductible."""
        product = ProductFactory()
        administrator = _administrator()
        vendor = _vendor()
        sale, _level = _controlled_sale(
            product, deducted=10, administrator=administrator, vendor=vendor
        )
        record_sale_return(sale, product, quantity=4, actor=administrator)
        assert pending_deduction(sale, product) == 6

    def test_pending_deduction_when_a_modification_restocked_should_reduce_it(
        self,
    ) -> None:
        """A restocking edit gives merchandise back, so the pending shrinks.

        The physical delta of an edit is what counts, not the line's final
        quantity: reducing a line by 4 units returns 4 to the shelf and
        leaves 6 of the Sale's 10 still deducted.
        """
        product = cast(Product, ProductFactory())
        administrator = _administrator()
        vendor = _vendor()
        sale, _level = _controlled_sale(
            product, deducted=10, administrator=administrator, vendor=vendor
        )
        adjust_stock_for_sale_modification(
            sale=sale, changes=[(product, 4)], actor=vendor
        )
        assert pending_deduction(sale, product) == 6

    def test_pending_deduction_when_a_receipt_carries_the_sale_should_not_leak(
        self,
    ) -> None:
        """A ``receipt`` row's ``sale`` is commercial origin, not participation.

        The formula is scoped to the lifecycle kinds *by name*
        (ADR 0016 / ADR 0021): a physical entry that happens to carry the
        Sale as its origin must never read as merchandise leaving the Sale
        again. So
        the pending stays 10 after the entry, the full 10 can still be
        returned afterwards, and the entry's units never count as a
        ``sale_return`` of that Sale. Since B' the service refuses to
        write this combination by rule (a linked receipt belongs to a
        closed-generation deduction, and this Sale deducted in the
        generation in force, so it would raise
        ``EntryCurrentGenerationSaleError``), which is exactly why the row
        is seeded through the model here: the formula's boundary must hold
        even for a row the current writers would not produce.
        """
        product = ProductFactory()
        administrator = _administrator()
        vendor = _vendor()
        sale, level = _controlled_sale(
            product, deducted=10, administrator=administrator, vendor=vendor
        )
        StockMovement.objects.create(
            product=product,
            kind=StockMovement.Kind.RECEIPT,
            delta=5,
            balance_after=15,
            seq=3,
            control_generation=level.control_generation,
            sale=sale,
            actor=administrator,
        )
        # The direct model write above moves the ledger but not the cached
        # balance; the sale-linked entry service writes both together.
        # Moving it here keeps the test's world coherent (quantity ==
        # SUM(delta)).
        StockLevel.objects.filter(product=product).update(quantity=15)
        assert pending_deduction(sale, product) == 10
        record_sale_return(sale, product, quantity=10, actor=administrator)
        returns = StockMovement.objects.filter(
            product=product, kind=StockMovement.Kind.SALE_RETURN
        )
        assert list(returns.values_list("delta", flat=True)) == [10]
        assert pending_deduction(sale, product) == 0
        assert StockLevel.objects.get(product=product).quantity == 25

    def test_pending_deduction_when_the_sale_predates_the_generation_should_be_zero(
        self,
    ) -> None:
        """A Sale that deducted under a closed generation owes nothing now.

        Generations close without deleting anything, and the pending is a
        current-generation number by definition (BR-028): the historical
        deduction stays visible in the ledger and stays outside the cap.
        """
        product = ProductFactory()
        administrator = _administrator()
        vendor = _vendor()
        sale, _level = _controlled_sale(
            product, deducted=10, administrator=administrator, vendor=vendor
        )
        deactivate_stock_control(product, actor=administrator)
        reactivated = activate_stock_control(product, count=5, actor=administrator)
        assert reactivated.control_generation == 2
        assert pending_deduction(sale, product) == 0

    def test_pending_deduction_when_control_was_never_activated_should_be_zero(
        self,
    ) -> None:
        """Nothing was ever deducted for a Product nobody counted."""
        assert pending_deduction(SaleFactory(vendor=_vendor()), ProductFactory()) == 0


@pytest.mark.django_db
class TestSaleStockReconciliation:
    """The modification writer and the cancellation share one physical result.

    Removing every line through the reconciliation seam and cancelling the
    whole Sale must put the same units back on the shelf when the pending
    equals the line quantity (AC-15). The test applies the line's whole
    quantity as the writer's positive adjustment - the modification-level
    equivalent of dropping it - and cancels a sibling Sale, then compares
    the resulting balances.
    """

    def test_reconciliation_when_pending_equals_the_line_should_match_cancellation(
        self,
    ) -> None:
        """Both roads restock the Sale's full current-generation pending."""
        administrator = _administrator()
        vendor = _vendor()
        reconciled_product = ProductFactory()
        cancelled_product = ProductFactory()
        reconciled_sale, reconciled_level = _controlled_sale(
            reconciled_product,
            deducted=3,
            administrator=administrator,
            vendor=vendor,
        )
        cancelled_sale, cancelled_level = _controlled_sale(
            cancelled_product,
            deducted=3,
            administrator=administrator,
            vendor=vendor,
        )

        adjust_stock_for_sale_modification(
            sale=reconciled_sale, changes=[(reconciled_product, 3)], actor=vendor
        )
        cancel_sale(
            sale=cancelled_sale,
            actor=vendor,
            reason=Sale.CancellationReason.VENTA_DUPLICADA,
        )

        reconciled_level.refresh_from_db()
        cancelled_level.refresh_from_db()
        assert reconciled_level.quantity == cancelled_level.quantity == 6
        assert pending_deduction(reconciled_sale, reconciled_product) == 0
        assert pending_deduction(cancelled_sale, cancelled_product) == 0
        assert (
            StockMovement.objects.get(
                sale=reconciled_sale, kind=StockMovement.Kind.SALE_MODIFICATION
            ).delta
            == 3
        )
        assert (
            StockMovement.objects.get(
                sale=cancelled_sale, kind=StockMovement.Kind.SALE_CANCELLATION
            ).delta
            == 3
        )

    def test_reconciliation_when_pending_is_below_the_line_should_cap_both(
        self,
    ) -> None:
        """Both roads stop at the pending, not at the line's commercial quantity."""
        administrator = _administrator()
        vendor = _vendor()
        reconciled_product = ProductFactory()
        cancelled_product = ProductFactory()
        reconciled_sale, reconciled_level = _controlled_sale(
            reconciled_product,
            deducted=5,
            administrator=administrator,
            vendor=vendor,
        )
        cancelled_sale, cancelled_level = _controlled_sale(
            cancelled_product,
            deducted=5,
            administrator=administrator,
            vendor=vendor,
        )
        record_sale_return(
            reconciled_sale, reconciled_product, quantity=4, actor=administrator
        )
        record_sale_return(
            cancelled_sale, cancelled_product, quantity=4, actor=administrator
        )
        assert pending_deduction(reconciled_sale, reconciled_product) == 1
        assert pending_deduction(cancelled_sale, cancelled_product) == 1

        adjust_stock_for_sale_modification(
            sale=reconciled_sale, changes=[(reconciled_product, 5)], actor=vendor
        )
        cancel_sale(
            sale=cancelled_sale,
            actor=vendor,
            reason=Sale.CancellationReason.VENTA_DUPLICADA,
        )

        reconciled_level.refresh_from_db()
        cancelled_level.refresh_from_db()
        assert reconciled_level.quantity == cancelled_level.quantity == 10
        assert pending_deduction(reconciled_sale, reconciled_product) == 0
        assert pending_deduction(cancelled_sale, cancelled_product) == 0
        assert (
            StockMovement.objects.get(
                sale=reconciled_sale, kind=StockMovement.Kind.SALE_MODIFICATION
            ).delta
            == 1
        )
        assert (
            StockMovement.objects.get(
                sale=cancelled_sale, kind=StockMovement.Kind.SALE_CANCELLATION
            ).delta
            == 1
        )


@pytest.mark.django_db
class TestRecordSaleReturn:
    """A return consumes the Sale's pending deduction, audited, atomically (FR-040).

    The cap is the whole rule (BR-030): what the Sale still has deducted
    in the current generation is all a return may bring back, so an
    over-return never reaches the ledger and a second return meets
    whatever pending the first one left. A Sale from a closed generation
    is refused with the typed prior-generation error (BR-031) - that
    merchandise re-enters stock through the ``sale_return`` entry path,
    never as a ``sale_return``.
    """

    def test_record_sale_return_when_the_pending_allows_it_should_restock(
        self,
    ) -> None:
        """The accepted return is a positive ``sale_return`` movement."""
        product = ProductFactory()
        administrator = _administrator()
        sale, _level = _controlled_sale(
            product, deducted=10, administrator=administrator, vendor=_vendor()
        )
        movement = record_sale_return(
            sale, product, quantity=4, actor=administrator, note="Daño en ruta"
        )
        level = StockLevel.objects.get(product=product)
        assert movement.kind == StockMovement.Kind.SALE_RETURN
        assert movement.delta == 4
        assert movement.balance_after == 14
        assert movement.sale_id == sale.pk
        assert movement.actor_id == administrator.pk
        assert movement.note == "Daño en ruta"
        assert movement.control_generation == 1
        assert movement.seq == 3  # activation, sale, return
        assert level.quantity == 14
        assert _ledger_sum(product) == 14

    def test_record_sale_return_when_a_second_return_lands_should_cap_by_what_remains(
        self,
    ) -> None:
        """10 sold and 4 returned leaves 6: the next 5 fits, the one after does not.

        The cap is the remaining pending (BR-030), not the original sold
        quantity, so a second return meets only what the first one left.
        """
        product = ProductFactory()
        administrator = _administrator()
        sale, _level = _controlled_sale(
            product, deducted=10, administrator=administrator, vendor=_vendor()
        )
        record_sale_return(sale, product, quantity=4, actor=administrator)
        assert pending_deduction(sale, product) == 6
        record_sale_return(sale, product, quantity=5, actor=administrator)
        assert pending_deduction(sale, product) == 1
        with pytest.raises(SaleReturnExceedsPendingError):
            record_sale_return(sale, product, quantity=2, actor=administrator)
        assert StockLevel.objects.get(product=product).quantity == 19
        assert (
            StockMovement.objects.filter(
                product=product, kind=StockMovement.Kind.SALE_RETURN
            ).count()
            == 2
        )

    def test_record_sale_return_when_it_exceeds_the_pending_should_write_nothing(
        self,
    ) -> None:
        """The rejection leaves no movement, no balance change and no audit row."""
        product = ProductFactory()
        administrator = _administrator()
        sale, _level = _controlled_sale(
            product, deducted=10, administrator=administrator, vendor=_vendor()
        )
        with pytest.raises(SaleReturnExceedsPendingError) as excinfo:
            record_sale_return(sale, product, quantity=11, actor=administrator)
        assert excinfo.value.requested == 11
        assert excinfo.value.pending == 10
        assert not StockMovement.objects.filter(
            product=product, kind=StockMovement.Kind.SALE_RETURN
        ).exists()
        assert StockLevel.objects.get(product=product).quantity == 10
        assert not AuditLog.objects.filter(
            action=AuditLog.Action.STOCK_ENTRY_REGISTERED, entity_id=product.pk
        ).exists()

    def test_record_sale_return_when_nothing_is_pending_should_refuse_any_return(
        self,
    ) -> None:
        """A fully returned Sale has a pending of zero: nothing else may come back."""
        product = ProductFactory()
        administrator = _administrator()
        sale, _level = _controlled_sale(
            product, deducted=10, administrator=administrator, vendor=_vendor()
        )
        record_sale_return(sale, product, quantity=10, actor=administrator)
        with pytest.raises(SaleReturnExceedsPendingError) as excinfo:
            record_sale_return(sale, product, quantity=1, actor=administrator)
        assert excinfo.value.pending == 0
        assert StockLevel.objects.get(product=product).quantity == 20

    def test_record_sale_return_when_a_restock_broke_the_pending_should_refuse(
        self,
    ) -> None:
        """A historical restock in the generation in force leaves a negative pending.

        A *foreseen* consequence of two approved rules, not an invalid
        state created by the capped writer: the restock physically happened
        in the generation in force, so ADR 0016 stamps it there, while
        BR-028 scopes the pending to the current generation. Since ADR 0021
        the modification writer can no longer produce a positive delta above
        the pending, so the over-restock is seeded directly as the historical
        row it would be. The Sale *does* have a current-generation lifecycle
        movement, so the classification is the over-return cap judged against
        the pending as computed (-4), never the prior-generation error; and
        every attempt is refused before any write. The commercial truth stays
        in the ledger across generations: 10 sold, 4 restocked, 6 units
        still out in the world.
        """
        product = cast(Product, ProductFactory())
        administrator = _administrator()
        vendor = _vendor()
        sale, _level = _controlled_sale(
            product, deducted=10, administrator=administrator, vendor=vendor
        )
        deactivate_stock_control(product, actor=administrator)
        activate_stock_control(product, count=20, actor=administrator)
        seed_historical_restock(sale, product, units=4, actor=vendor)
        assert pending_deduction(sale, product) == -4
        with pytest.raises(SaleReturnExceedsPendingError) as excinfo:
            record_sale_return(sale, product, quantity=1, actor=administrator)
        assert excinfo.value.requested == 1
        assert excinfo.value.pending == -4
        assert not StockMovement.objects.filter(
            product=product, kind=StockMovement.Kind.SALE_RETURN
        ).exists()
        # The Sale's all-generation net is the true outstanding quantity:
        # -10 (closed generation) + 4 (restocked now) = 6 units still out.
        net = sum(
            StockMovement.objects.filter(
                sale=sale, product=product, kind__in=PENDING_DEDUCTION_KINDS
            ).values_list("delta", flat=True)
        )
        assert net == -6
        # And the physical ledger stays coherent around all of it.
        level = StockLevel.objects.get(product=product)
        assert _ledger_sum(product) == level.quantity

    def test_record_sale_return_when_control_is_frozen_should_refuse_a_prior_generation_sale(  # noqa: E501
        self,
    ) -> None:
        """Frozen control outranks the generation boundary in the refusal order.

        The ticket pins the order - control state before the generation
        boundary. A Sale whose deduction sits in a closed generation and
        whose control has since frozen again is refused as *frozen*:
        there is no generation in force to judge a boundary against, and
        nothing may write either way.
        """
        product = ProductFactory()
        administrator = _administrator()
        vendor = _vendor()
        sale, _level = _controlled_sale(
            product, deducted=10, administrator=administrator, vendor=vendor
        )
        deactivate_stock_control(product, actor=administrator)
        activate_stock_control(product, count=20, actor=administrator)
        deactivate_stock_control(product, actor=administrator)  # frozen again
        with pytest.raises(StockControlInactiveError):
            record_sale_return(sale, product, quantity=3, actor=administrator)
        assert not StockMovement.objects.filter(
            product=product, kind=StockMovement.Kind.SALE_RETURN
        ).exists()

    def test_record_sale_return_when_the_sale_predates_the_generation_should_raise(
        self,
    ) -> None:
        """A closed generation's deduction is refused, loudly and without a trace."""
        product = ProductFactory()
        administrator = _administrator()
        sale, _level = _controlled_sale(
            product, deducted=10, administrator=administrator, vendor=_vendor()
        )
        deactivate_stock_control(product, actor=administrator)
        activate_stock_control(product, count=5, actor=administrator)
        with pytest.raises(PriorGenerationReturnError) as excinfo:
            record_sale_return(sale, product, quantity=3, actor=administrator)
        assert excinfo.value.sale_id == sale.pk
        assert excinfo.value.product_name == product.name
        assert not StockMovement.objects.filter(
            product=product, kind=StockMovement.Kind.SALE_RETURN
        ).exists()
        assert StockLevel.objects.get(product=product).quantity == 5
        assert not AuditLog.objects.filter(
            action=AuditLog.Action.STOCK_ENTRY_REGISTERED, entity_id=product.pk
        ).exists()

    def test_record_sale_return_when_control_is_frozen_should_raise(self) -> None:
        """A frozen balance accepts no movement, current generation or not."""
        product = ProductFactory()
        administrator = _administrator()
        sale, _level = _controlled_sale(
            product, deducted=10, administrator=administrator, vendor=_vendor()
        )
        deactivate_stock_control(product, actor=administrator)
        with pytest.raises(StockControlInactiveError):
            record_sale_return(sale, product, quantity=3, actor=administrator)
        assert not StockMovement.objects.filter(
            product=product, kind=StockMovement.Kind.SALE_RETURN
        ).exists()

    def test_record_sale_return_when_the_sale_is_cancelled_should_refuse(
        self,
    ) -> None:
        """The cancellation already restituted the pending; nothing is returnable.

        ADR 0021 reversed the old rule: cancelling restocks the
        current-generation pending in its own transaction, so the explicit
        return door finds a pending of zero and refuses with the message that
        names the cancellation. The cancelled Sale is left untouched and no
        second movement appears.
        """
        product = ProductFactory()
        administrator = _administrator()
        vendor = _vendor()
        sale, _level = _controlled_sale(
            product, deducted=10, administrator=administrator, vendor=vendor
        )
        cancelled = cancel_sale(
            sale=sale,
            actor=vendor,
            reason=Sale.CancellationReason.ERROR_AL_REGISTRAR,
        )
        assert StockLevel.objects.get(product=product).quantity == 20
        with pytest.raises(SaleReturnExceedsPendingError) as excinfo:
            record_sale_return(
                sale=cancelled, product=product, quantity=4, actor=administrator
            )
        assert excinfo.value.pending == 0
        assert "la anulación ya restituyó sus unidades" in str(excinfo.value)
        assert not StockMovement.objects.filter(
            product=product, kind=StockMovement.Kind.SALE_RETURN
        ).exists()
        assert _ledger_sum(product) == 20
        cancelled.refresh_from_db()
        assert cancelled.status == Sale.Status.CANCELLED
        assert cancelled.version == 2  # the cancellation only

    def test_record_sale_return_when_control_was_never_activated_should_raise(
        self,
    ) -> None:
        """A Product nobody counted has no balance to receive the merchandise."""
        product = ProductFactory()
        with pytest.raises(StockControlInactiveError):
            record_sale_return(
                SaleFactory(vendor=_vendor()),
                product,
                quantity=3,
                actor=_administrator(),
            )
        assert not StockLevel.objects.filter(product=product).exists()

    @pytest.mark.parametrize("quantity", _NON_POSITIVE_WHOLE_QUANTITY)
    def test_record_sale_return_when_quantity_is_not_a_positive_whole_int_should_raise(
        self, quantity: object
    ) -> None:
        """Returns are whole units above zero, exactly like every manual quantity."""
        product = ProductFactory()
        administrator = _administrator()
        sale, _level = _controlled_sale(
            product, deducted=10, administrator=administrator, vendor=_vendor()
        )
        with pytest.raises(InvalidStockQuantityError):
            record_sale_return(
                sale, product, quantity=cast(int, quantity), actor=administrator
            )
        assert StockLevel.objects.get(product=product).quantity == 10

    def test_record_sale_return_when_it_succeeds_should_emit_the_audit_row(
        self,
    ) -> None:
        """STOCK_ENTRY_REGISTERED identifies product, quantity, actor and Sale.

        The row is the stock vocabulary's own (a return physically is
        merchandise entering the warehouse) and it carries no redundant
        field: the movement it describes names the Sale of origin, and the
        audited before/after balances are exactly that movement's delta.
        """
        product = ProductFactory()
        administrator = _administrator()
        sale, _level = _controlled_sale(
            product, deducted=10, administrator=administrator, vendor=_vendor()
        )
        record_sale_return(sale, product, quantity=4, actor=administrator)
        row = AuditLog.objects.get(
            action=AuditLog.Action.STOCK_ENTRY_REGISTERED, entity_id=product.pk
        )
        movement = StockMovement.objects.get(
            product=product, kind=StockMovement.Kind.SALE_RETURN
        )
        assert row.user_id == administrator.pk
        assert row.entity_type == "products.product"
        assert row.field == "stock_quantity"
        assert row.old_value == "10"
        assert row.new_value == "14"
        assert int(row.new_value) - int(row.old_value) == movement.delta
        assert movement.sale_id == sale.pk

    def test_record_sale_return_when_the_audit_write_fails_should_write_nothing(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Movement and audit row land together or not at all."""
        product = ProductFactory()
        administrator = _administrator()
        sale, _level = _controlled_sale(
            product, deducted=10, administrator=administrator, vendor=_vendor()
        )
        monkeypatch.setattr("apps.inventory.services.log_action", _explode_audit_log)
        with pytest.raises(AuditLogWriteError), transaction.atomic():
            record_sale_return(sale, product, quantity=4, actor=administrator)
        assert StockLevel.objects.get(product=product).quantity == 10
        assert not StockMovement.objects.filter(
            product=product, kind=StockMovement.Kind.SALE_RETURN
        ).exists()

    def test_record_sale_return_when_the_balance_write_fails_should_write_nothing(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A failed balance write aborts the return before any audit row exists.

        The movement is written first and the audit row last, so this is
        the other half of the same atomicity: whatever already ran inside
        the transaction is reverted with it.
        """
        product = ProductFactory()
        administrator = _administrator()
        sale, _level = _controlled_sale(
            product, deducted=10, administrator=administrator, vendor=_vendor()
        )
        monkeypatch.setattr(StockLevel, "save", _explode_balance_save)
        with pytest.raises(IntegrityError), transaction.atomic():
            record_sale_return(sale, product, quantity=4, actor=administrator)
        assert StockLevel.objects.get(product=product).quantity == 10
        assert not StockMovement.objects.filter(
            product=product, kind=StockMovement.Kind.SALE_RETURN
        ).exists()
        assert not AuditLog.objects.filter(
            action=AuditLog.Action.STOCK_ENTRY_REGISTERED, entity_id=product.pk
        ).exists()


@pytest.mark.django_db(transaction=True)
class TestRecordSaleReturnConcurrency:
    """Two racing returns can never both consume the same last units.

    Uses the real test database transactionally (``transaction=True``)
    so each worker talks to PostgreSQL over its own connection,
    mirroring the stock races of tickets 03-04. The two returns contend
    on the same Sale, Product and pending: the Sale deducted 10 and each
    attempt wants 6, so under *any* serialization exactly one may consume
    the pending and the loser must be refused whole. The ``StockLevel``
    row lock is what serializes them - the guarantee
    ``record_sale_return``'s docstring claims, proved here against real
    PostgreSQL per the spec's Testing Decisions.
    """

    @pytest.mark.django_db(transaction=True)
    def test_racing_returns_should_never_both_consume_the_same_pending(
        self,
    ) -> None:
        """Exactly one return lands; the loser sees what the winner left."""
        sync_permission_catalog()
        administrator = _administrator()
        vendor = _vendor()
        product = ProductFactory(name="Papas Limón")
        # ``deduct_stock_for_sale`` takes its StockLevel lock inside the
        # caller's transaction (in production, the sale transaction of
        # ADR 0003), so the setup provides one exactly like that caller.
        with transaction.atomic():
            sale, _level = _controlled_sale(
                product, deducted=10, administrator=administrator, vendor=vendor
            )

        barrier = Barrier(2)
        accepted: list[int] = []
        rejected: list[SaleReturnExceedsPendingError] = []
        unexpected: list[BaseException] = []

        def attempt() -> None:
            connections.close_all()
            try:
                barrier.wait()
                record_sale_return(sale, product, quantity=6, actor=administrator)
                accepted.append(1)
            except SaleReturnExceedsPendingError as exc:
                rejected.append(exc)
            except BaseException as exc:  # pragma: no cover - unexpected
                unexpected.append(exc)
            finally:
                connections.close_all()

        threads = [Thread(target=attempt), Thread(target=attempt)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=60)

        assert not unexpected, f"unexpected failure (deadlock?): {unexpected}"
        assert not any(thread.is_alive() for thread in threads)
        assert len(accepted) == 1, "exactly one return may consume the pending"
        assert len(rejected) == 1, "the loser must be refused, not merged"
        # The loser judged against the winner's committed result: 10 - 6 = 4.
        assert rejected[0].requested == 6
        assert rejected[0].pending == 4
        level = StockLevel.objects.get(product=product)
        assert level.quantity == 16  # 10 after the sale, +6 from the winner
        assert _ledger_sum(product) == 16
        assert list(
            StockMovement.objects.filter(
                product=product, kind=StockMovement.Kind.SALE_RETURN
            ).values_list("delta", flat=True)
        ) == [6]


@pytest.mark.django_db(transaction=True)
class TestRegisterSaleLinkedEntryConcurrency:
    """Racing entries can never both re-enter the same closed-generation units.

    Uses the real test database transactionally (``transaction=True``) so
    each worker talks to PostgreSQL over its own connection, like the
    other stock races. The Sale deducted 10 under generation 1 and each
    attempt wants 6, so under any serialization exactly one may consume
    the prior quota and the loser must be refused whole against what the
    winner left. The ``StockLevel`` row lock is what serializes them.
    """

    @pytest.mark.django_db(transaction=True)
    def test_racing_entries_should_never_both_reenter_the_same_units(self) -> None:
        """Exactly one entry lands; the loser sees the remaining 4."""
        sync_permission_catalog()
        administrator = _administrator()
        vendor = _vendor()
        product = ProductFactory(name="Papas Limón")
        # ``deduct_stock_for_sale`` takes its StockLevel lock inside the
        # caller's transaction (in production, the sale transaction of
        # ADR 0003), so the setup provides one exactly like that caller.
        with transaction.atomic():
            sale, _level = _prior_generation_sale(
                product, deducted=10, administrator=administrator, vendor=vendor
            )

        barrier = Barrier(2)
        accepted: list[int] = []
        rejected: list[EntryExceedsReentryQuotaError] = []
        unexpected: list[BaseException] = []

        def attempt() -> None:
            connections.close_all()
            try:
                barrier.wait()
                register_entry(
                    product,
                    quantity=6,
                    origin=EntryOrigin.SALE_RETURN,
                    actor=administrator,
                    note="Devolución de ruta",
                    sale=sale,
                )
                accepted.append(1)
            except EntryExceedsReentryQuotaError as exc:
                rejected.append(exc)
            except BaseException as exc:  # pragma: no cover - unexpected
                unexpected.append(exc)
            finally:
                connections.close_all()

        threads = [Thread(target=attempt), Thread(target=attempt)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=60)

        assert not unexpected, f"unexpected failure (deadlock?): {unexpected}"
        assert not any(thread.is_alive() for thread in threads)
        assert len(accepted) == 1, "exactly one entry may consume the prior quota"
        assert len(rejected) == 1, "the loser must be refused, not merged"
        # The loser judged against the winner's committed result: 10 - 6 = 4.
        assert rejected[0].requested == 6
        assert rejected[0].quota == 4
        level = StockLevel.objects.get(product=product)
        assert level.quantity == 16  # 10 after the sale, +6 from the winner
        assert _ledger_sum(product) == 16
        assert list(
            StockMovement.objects.filter(
                product=product, kind=StockMovement.Kind.RECEIPT
            ).values_list("delta", flat=True)
        ) == [6]

    @pytest.mark.django_db(transaction=True)
    def test_racing_return_and_entry_should_each_spend_only_its_own_quota(
        self,
    ) -> None:
        """Both doors serialize on the same row and still spend different units.

        The mixed Sale has 10 pending and 10 prior units, so a return of 10
        and an entry of 10 are each within their own cap and neither
        consumes the other's. Under either order both succeed, and the
        ledger ends at the original 20 - which is exactly the no-double-
        counting guarantee the separation exists to provide.
        """
        sync_permission_catalog()
        administrator = _administrator()
        vendor = _vendor()
        product = ProductFactory(name="Papas Limón")
        with transaction.atomic():
            sale, _level = _mixed_generation_sale(
                product,
                deducted=10,
                added=10,
                administrator=administrator,
                vendor=vendor,
            )
        assert pending_deduction(sale, product) == 10
        assert sale_linked_entry_quota(sale, product) == 10

        barrier = Barrier(2)
        outcomes: list[str] = []
        unexpected: list[BaseException] = []

        def attempt(kind: str) -> None:
            connections.close_all()
            try:
                barrier.wait()
                if kind == "return":
                    record_sale_return(sale, product, quantity=10, actor=administrator)
                else:
                    register_entry(
                        product,
                        quantity=10,
                        origin=EntryOrigin.SALE_RETURN,
                        actor=administrator,
                        note="Devolución de la generación cerrada",
                        sale=sale,
                    )
                outcomes.append(kind)
            except BaseException as exc:  # pragma: no cover - unexpected
                unexpected.append(exc)
            finally:
                connections.close_all()

        threads = [
            Thread(target=attempt, args=("return",)),
            Thread(target=attempt, args=("entry",)),
        ]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=60)

        assert not unexpected, f"unexpected failure (deadlock?): {unexpected}"
        assert not any(thread.is_alive() for thread in threads)
        assert sorted(outcomes) == ["entry", "return"]
        assert pending_deduction(sale, product) == 0
        assert sale_linked_entry_quota(sale, product) == 0
        level = StockLevel.objects.get(product=product)
        assert level.quantity == 20
        assert _ledger_sum(product) == 20


@pytest.mark.django_db
class TestRegisterCount:
    """The individual count of FR-039: one Product, one audited recount.

    A recount sets the balance to the counted units through a
    ``count_adjustment`` movement whose delta carries the physical sign -
    zero included, because "counted and it matched" is evidence (ADR
    0016). Given an ``operation_id`` the call is idempotent per Product:
    a replay whose recorded content still matches is reported as
    ``already_applied``, and one that would record something different is
    reported as a ``conflict`` instead of being merged silently.
    Without an operation id every call is its own, independent count.
    """

    def test_register_count_when_the_count_matches_should_record_a_zero_delta(
        self,
    ) -> None:
        """ "I counted and it matched" stays in the ledger as evidence."""
        product = ProductFactory()
        administrator = _administrator()
        activate_stock_control(product, count=40, actor=administrator)

        result = register_count(product, count=40, actor=administrator)

        movement = result.movement
        assert result.outcome == CountOutcome.APPLIED
        assert movement is not None
        assert movement.kind == StockMovement.Kind.COUNT_ADJUSTMENT
        assert movement.delta == 0
        assert movement.balance_after == 40
        assert StockLevel.objects.get(product=product).quantity == 40
        assert _ledger_sum(product) == 40

    def test_register_count_when_the_count_exceeds_the_balance_should_raise_it(
        self,
    ) -> None:
        """More units on the shelf than the balance claims is a positive delta."""
        product = ProductFactory()
        administrator = _administrator()
        activate_stock_control(product, count=40, actor=administrator)

        result = register_count(product, count=45, actor=administrator)

        movement = result.movement
        assert movement is not None
        assert movement.delta == 5
        assert movement.balance_after == 45
        assert StockLevel.objects.get(product=product).quantity == 45
        assert _ledger_sum(product) == 45

    def test_register_count_when_the_count_is_below_the_balance_should_lower_it(
        self,
    ) -> None:
        """Fewer units on the shelf is a negative delta - the physical sign."""
        product = ProductFactory()
        administrator = _administrator()
        activate_stock_control(product, count=40, actor=administrator)

        result = register_count(product, count=37, actor=administrator)

        movement = result.movement
        assert movement is not None
        assert movement.delta == -3
        assert movement.balance_after == 37
        assert StockLevel.objects.get(product=product).quantity == 37
        assert _ledger_sum(product) == 37

    @pytest.mark.parametrize("count", _NON_WHOLE_NON_NEGATIVE_COUNT)
    def test_register_count_when_the_count_is_invalid_should_write_nothing(
        self, count: object
    ) -> None:
        """A count is whole, non-negative units: never rounded, never guessed."""
        product = ProductFactory()
        administrator = _administrator()
        activate_stock_control(product, count=40, actor=administrator)

        with pytest.raises(InvalidStockCountError):
            register_count(product, count=cast(int, count), actor=administrator)

        assert StockLevel.objects.get(product=product).quantity == 40
        assert StockMovement.objects.filter(product=product).count() == 1
        assert not AuditLog.objects.filter(
            action=AuditLog.Action.STOCK_ADJUSTMENT_REGISTERED,
            entity_id=product.pk,
        ).exists()

    def test_register_count_when_control_is_frozen_should_write_nothing(
        self,
    ) -> None:
        """A frozen balance accepts no recount: the generation is closed."""
        product = ProductFactory()
        administrator = _administrator()
        activate_stock_control(product, count=40, actor=administrator)
        deactivate_stock_control(product, actor=administrator)

        with pytest.raises(StockControlInactiveError):
            register_count(product, count=45, actor=administrator)

        assert StockLevel.objects.get(product=product).quantity == 40
        assert StockMovement.objects.filter(product=product).count() == 1

    def test_register_count_when_control_was_never_activated_should_raise(
        self,
    ) -> None:
        """A Product nobody counted has no balance a recount could move."""
        product = ProductFactory()
        with pytest.raises(StockControlInactiveError):
            register_count(product, count=5, actor=_administrator())
        assert not StockLevel.objects.filter(product=product).exists()

    def test_register_count_when_it_applies_should_emit_the_audit_row(
        self,
    ) -> None:
        """The count is evidence: actor, Product and before/after balance."""
        product = ProductFactory()
        administrator = _administrator()
        activate_stock_control(product, count=40, actor=administrator)

        register_count(product, count=45, actor=administrator)

        row = AuditLog.objects.get(
            action=AuditLog.Action.STOCK_ADJUSTMENT_REGISTERED,
            entity_id=product.pk,
        )
        assert row.user_id == administrator.pk
        assert row.entity_type == "products.product"
        assert row.field == "stock_quantity"
        assert row.old_value == "40"
        assert row.new_value == "45"

    def test_register_count_when_the_audit_write_fails_should_write_nothing(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Movement, balance and audit row land together or not at all."""
        product = ProductFactory()
        administrator = _administrator()
        activate_stock_control(product, count=40, actor=administrator)
        monkeypatch.setattr("apps.inventory.services.log_action", _explode_audit_log)

        with pytest.raises(AuditLogWriteError), transaction.atomic():
            register_count(product, count=45, actor=administrator)

        assert StockLevel.objects.get(product=product).quantity == 40
        assert StockMovement.objects.filter(product=product).count() == 1
        assert not AuditLog.objects.filter(
            action=AuditLog.Action.STOCK_ADJUSTMENT_REGISTERED,
            entity_id=product.pk,
        ).exists()

    def test_register_count_when_replayed_with_equal_content_should_be_already_applied(
        self,
    ) -> None:
        """The same operation and the same content apply exactly once."""
        product = ProductFactory()
        administrator = _administrator()
        activate_stock_control(product, count=40, actor=administrator)
        operation = uuid.uuid4()

        first = register_count(
            product, count=45, actor=administrator, operation_id=operation
        )
        replay = register_count(
            product, count=45, actor=administrator, operation_id=operation
        )

        movement = replay.movement
        assert first.outcome == CountOutcome.APPLIED
        assert replay.outcome == CountOutcome.ALREADY_APPLIED
        assert movement is not None
        assert first.movement is not None
        assert movement.pk == first.movement.pk
        assert (
            StockMovement.objects.filter(
                product=product, kind=StockMovement.Kind.COUNT_ADJUSTMENT
            ).count()
            == 1
        )
        assert StockLevel.objects.get(product=product).quantity == 45
        assert (
            AuditLog.objects.filter(
                action=AuditLog.Action.STOCK_ADJUSTMENT_REGISTERED,
                entity_id=product.pk,
            ).count()
            == 1
        )

    def test_register_count_when_replayed_with_another_count_should_conflict(
        self,
    ) -> None:
        """A different count for the same operation is reported, never merged."""
        product = ProductFactory()
        administrator = _administrator()
        activate_stock_control(product, count=40, actor=administrator)
        operation = uuid.uuid4()
        register_count(product, count=45, actor=administrator, operation_id=operation)

        replay = register_count(
            product, count=46, actor=administrator, operation_id=operation
        )

        assert replay.outcome == CountOutcome.CONFLICT
        assert replay.message
        assert (
            StockMovement.objects.filter(
                product=product, kind=StockMovement.Kind.COUNT_ADJUSTMENT
            ).count()
            == 1
        )
        assert StockLevel.objects.get(product=product).quantity == 45

    def test_register_count_when_replayed_with_another_note_should_conflict(
        self,
    ) -> None:
        """The note is part of what the count says, so it is compared too."""
        product = ProductFactory()
        administrator = _administrator()
        activate_stock_control(product, count=40, actor=administrator)
        operation = uuid.uuid4()
        register_count(
            product,
            count=45,
            actor=administrator,
            note="Conteo de la estantería A",
            operation_id=operation,
        )

        replay = register_count(
            product,
            count=45,
            actor=administrator,
            note="Conteo de la estantería B",
            operation_id=operation,
        )

        assert replay.outcome == CountOutcome.CONFLICT
        assert (
            StockMovement.objects.filter(
                product=product, kind=StockMovement.Kind.COUNT_ADJUSTMENT
            ).count()
            == 1
        )

    def test_register_count_when_replayed_by_another_actor_should_conflict(
        self,
    ) -> None:
        """Another Administrator reusing the operation claims no count of theirs."""
        product = ProductFactory()
        administrator = _administrator()
        activate_stock_control(product, count=40, actor=administrator)
        operation = uuid.uuid4()
        register_count(product, count=45, actor=administrator, operation_id=operation)

        replay = register_count(
            product, count=45, actor=_administrator(), operation_id=operation
        )

        assert replay.outcome == CountOutcome.CONFLICT
        movement = StockMovement.objects.get(
            product=product, kind=StockMovement.Kind.COUNT_ADJUSTMENT
        )
        assert movement.actor_id == administrator.pk

    def test_register_count_without_an_operation_id_should_apply_every_call(
        self,
    ) -> None:
        """Two recounts of one Product are two movements, never deduplicated."""
        product = ProductFactory()
        administrator = _administrator()
        activate_stock_control(product, count=40, actor=administrator)

        first = register_count(product, count=42, actor=administrator)
        second = register_count(product, count=41, actor=administrator)

        assert first.outcome == CountOutcome.APPLIED
        assert second.outcome == CountOutcome.APPLIED
        movements = StockMovement.objects.filter(
            product=product, kind=StockMovement.Kind.COUNT_ADJUSTMENT
        )
        assert movements.count() == 2
        assert not movements.filter(operation_id__isnull=False).exists()
        assert StockLevel.objects.get(product=product).quantity == 41


@pytest.mark.django_db
class TestRegisterBatchCounts:
    """The batch of BR-032: one transaction per Product, four categories.

    A shelf walk is submitted as many counts under one operation id, and
    every submitted row comes back with exactly one category - applied,
    already applied, conflict or error - so one Product that refuses the
    recount never discards the ones that counted correctly. Deduplication
    is per (operation, Product) and its classification is identical
    whether the row was found by the pre-read or by the uniqueness
    constraint itself.
    """

    def test_register_batch_counts_when_all_counts_are_valid_should_apply_them(
        self,
    ) -> None:
        """Every row is classified, in input order, and tagged with the operation."""
        administrator = _administrator()
        first = ProductFactory(name="Papas Limón")
        second = ProductFactory(name="Galletas Dulces")
        third = ProductFactory(name="Gaseosas Cola")
        activate_stock_control(first, count=10, actor=administrator)
        activate_stock_control(second, count=20, actor=administrator)
        activate_stock_control(third, count=30, actor=administrator)

        result = register_batch_counts(
            [(first, 13), (second, 17), (third, 30)], actor=administrator
        )

        assert len(result.rows) == 3
        assert [row.outcome for row in result.rows] == [
            CountOutcome.APPLIED,
            CountOutcome.APPLIED,
            CountOutcome.APPLIED,
        ]
        assert [row.product.pk for row in result.rows] == [
            first.pk,
            second.pk,
            third.pk,
        ]
        assert len(result.applied) == 3
        assert not result.already_applied
        assert not result.conflicts
        assert not result.errors
        for product, expected in ((first, 13), (second, 17), (third, 30)):
            movement = StockMovement.objects.get(
                product=product, kind=StockMovement.Kind.COUNT_ADJUSTMENT
            )
            assert StockLevel.objects.get(product=product).quantity == expected
            assert movement.balance_after == expected
            assert movement.operation_id == result.operation_id
            assert movement.actor_id == administrator.pk
            assert _ledger_sum(product) == expected

    def test_register_batch_counts_when_a_count_matches_should_record_zero_delta(
        self,
    ) -> None:
        """A counted balance that already matched still earns its evidence row."""
        administrator = _administrator()
        product = ProductFactory()
        activate_stock_control(product, count=40, actor=administrator)

        result = register_batch_counts([(product, 40)], actor=administrator)

        row = result.rows[0]
        movement = row.movement
        assert row.outcome == CountOutcome.APPLIED
        assert movement is not None
        assert movement.delta == 0
        assert movement.balance_after == 40
        assert StockLevel.objects.get(product=product).quantity == 40
        assert _ledger_sum(product) == 40
        assert AuditLog.objects.filter(
            action=AuditLog.Action.STOCK_ADJUSTMENT_REGISTERED,
            entity_id=product.pk,
        ).exists()

    def test_register_batch_counts_when_replayed_should_report_every_row_applied(
        self,
    ) -> None:
        """A replayed batch is idempotent: same operation, no second movement."""
        administrator = _administrator()
        first = ProductFactory(name="Papas Limón")
        second = ProductFactory(name="Galletas Dulces")
        activate_stock_control(first, count=10, actor=administrator)
        activate_stock_control(second, count=20, actor=administrator)
        counts = [(first, 13), (second, 17)]
        operation = uuid.uuid4()

        register_batch_counts(counts, actor=administrator, operation_id=operation)
        replay = register_batch_counts(
            counts, actor=administrator, operation_id=operation
        )

        assert replay.operation_id == operation
        assert [row.outcome for row in replay.rows] == [
            CountOutcome.ALREADY_APPLIED,
            CountOutcome.ALREADY_APPLIED,
        ]
        for product, expected in ((first, 13), (second, 17)):
            assert (
                StockMovement.objects.filter(
                    product=product, kind=StockMovement.Kind.COUNT_ADJUSTMENT
                ).count()
                == 1
            )
            assert StockLevel.objects.get(product=product).quantity == expected
            assert (
                AuditLog.objects.filter(
                    action=AuditLog.Action.STOCK_ADJUSTMENT_REGISTERED,
                    entity_id=product.pk,
                ).count()
                == 1
            )

    def test_register_batch_counts_when_a_replayed_row_differs_should_conflict(
        self,
    ) -> None:
        """The same operation with another count is reported per Product."""
        administrator = _administrator()
        changed = ProductFactory(name="Papas Limón")
        unchanged = ProductFactory(name="Galletas Dulces")
        activate_stock_control(changed, count=10, actor=administrator)
        activate_stock_control(unchanged, count=20, actor=administrator)
        operation = uuid.uuid4()
        register_batch_counts(
            [(changed, 12), (unchanged, 22)],
            actor=administrator,
            operation_id=operation,
        )

        result = register_batch_counts(
            [(changed, 13), (unchanged, 22)],
            actor=administrator,
            operation_id=operation,
        )

        assert [row.outcome for row in result.rows] == [
            CountOutcome.CONFLICT,
            CountOutcome.ALREADY_APPLIED,
        ]
        assert result.rows[0].message
        assert StockLevel.objects.get(product=changed).quantity == 12
        assert (
            StockMovement.objects.filter(
                product=changed, kind=StockMovement.Kind.COUNT_ADJUSTMENT
            ).count()
            == 1
        )

    def test_register_batch_counts_when_a_row_fails_should_keep_the_applied_rows(
        self,
    ) -> None:
        """A mixed batch leaves the valid rows applied and reports the rest.

        The three refused-or-applied states travel together on purpose:
        one row applies, one Product is under a frozen control (an error)
        and one was already counted under this operation with a different
        number (a conflict). None of the two failures may revert the row
        that counted correctly (BR-032).
        """
        administrator = _administrator()
        applied = ProductFactory(name="Papas Limón")
        frozen = ProductFactory(name="Galletas Dulces")
        counted = ProductFactory(name="Gaseosas Cola")
        activate_stock_control(applied, count=10, actor=administrator)
        activate_stock_control(frozen, count=20, actor=administrator)
        activate_stock_control(counted, count=30, actor=administrator)
        deactivate_stock_control(frozen, actor=administrator)
        operation = uuid.uuid4()
        register_batch_counts(
            [(counted, 33)], actor=administrator, operation_id=operation
        )

        result = register_batch_counts(
            [(applied, 14), (frozen, 21), (counted, 34)],
            actor=administrator,
            operation_id=operation,
        )

        assert len(result.rows) == 3
        assert [row.outcome for row in result.rows] == [
            CountOutcome.APPLIED,
            CountOutcome.ERROR,
            CountOutcome.CONFLICT,
        ]
        assert len(result.applied) + len(result.already_applied) + len(
            result.conflicts
        ) + len(result.errors) == len(result.rows)
        assert result.rows[1].message != ""
        assert result.rows[2].message != ""
        # The applied row survived both failures.
        assert StockLevel.objects.get(product=applied).quantity == 14
        # The frozen Product kept its balance and gained no movement.
        assert StockLevel.objects.get(product=frozen).quantity == 20
        assert not StockMovement.objects.filter(
            product=frozen, kind=StockMovement.Kind.COUNT_ADJUSTMENT
        ).exists()
        # The conflicting Product kept the count the operation already recorded.
        assert StockLevel.objects.get(product=counted).quantity == 33
        assert (
            StockMovement.objects.filter(
                product=counted, kind=StockMovement.Kind.COUNT_ADJUSTMENT
            ).count()
            == 1
        )

    def test_register_batch_counts_when_a_product_has_no_balance_should_report_error(
        self,
    ) -> None:
        """A Product nobody controls is a per-product error, not a batch failure."""
        administrator = _administrator()
        uncontrolled = ProductFactory(name="Papas Limón")
        controlled = ProductFactory(name="Galletas Dulces")
        activate_stock_control(controlled, count=10, actor=administrator)

        result = register_batch_counts(
            [(uncontrolled, 5), (controlled, 11)], actor=administrator
        )

        assert [row.outcome for row in result.rows] == [
            CountOutcome.ERROR,
            CountOutcome.APPLIED,
        ]
        assert "control de existencias" in result.rows[0].message
        assert not StockLevel.objects.filter(product=uncontrolled).exists()
        assert not StockMovement.objects.filter(product=uncontrolled).exists()
        assert StockLevel.objects.get(product=controlled).quantity == 11

    def test_register_batch_counts_when_a_product_repeats_should_conflict_each_row(
        self,
    ) -> None:
        """Two counts for one Product in one request: no row decides between them."""
        administrator = _administrator()
        repeated = ProductFactory(name="Papas Limón")
        other = ProductFactory(name="Galletas Dulces")
        activate_stock_control(repeated, count=10, actor=administrator)
        activate_stock_control(other, count=20, actor=administrator)

        result = register_batch_counts(
            [(repeated, 11), (repeated, 12), (other, 21)], actor=administrator
        )

        assert [row.outcome for row in result.rows] == [
            CountOutcome.CONFLICT,
            CountOutcome.CONFLICT,
            CountOutcome.APPLIED,
        ]
        assert all(row.message for row in result.rows[:2])
        assert not StockMovement.objects.filter(
            product=repeated, kind=StockMovement.Kind.COUNT_ADJUSTMENT
        ).exists()
        assert StockLevel.objects.get(product=repeated).quantity == 10
        assert StockLevel.objects.get(product=other).quantity == 21

    def test_register_batch_counts_when_one_audit_write_fails_should_leave_nothing(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """An aborted row leaves neither movement nor audit, nor a moved balance."""
        administrator = _administrator()
        product = ProductFactory(name="Papas Limón")
        doomed = ProductFactory(name="Galletas Dulces")
        activate_stock_control(product, count=10, actor=administrator)
        activate_stock_control(doomed, count=20, actor=administrator)
        doomed_pk = doomed.pk

        def fail_only_for_the_doomed_product(**kwargs: object) -> AuditLog:
            if kwargs.get("entity_id") == doomed_pk:
                raise AuditLogWriteError()
            return log_action(**kwargs)

        monkeypatch.setattr(
            "apps.inventory.services.log_action", fail_only_for_the_doomed_product
        )

        result = register_batch_counts(
            [(product, 14), (doomed, 24)], actor=administrator
        )

        assert [row.outcome for row in result.rows] == [
            CountOutcome.APPLIED,
            CountOutcome.ERROR,
        ]
        assert result.rows[1].movement is None
        assert StockLevel.objects.get(product=doomed).quantity == 20
        assert not StockMovement.objects.filter(
            product=doomed, kind=StockMovement.Kind.COUNT_ADJUSTMENT
        ).exists()
        assert not AuditLog.objects.filter(
            action=AuditLog.Action.STOCK_ADJUSTMENT_REGISTERED,
            entity_id=doomed.pk,
        ).exists()
        # The row before it committed with its own audit evidence.
        assert StockLevel.objects.get(product=product).quantity == 14
        assert AuditLog.objects.filter(
            action=AuditLog.Action.STOCK_ADJUSTMENT_REGISTERED,
            entity_id=product.pk,
        ).exists()

    def test_register_batch_counts_when_submitted_empty_should_return_no_rows(
        self,
    ) -> None:
        """Nothing to count is nothing to classify - not an error."""
        result = register_batch_counts([], actor=_administrator())

        assert result.rows == ()
        assert isinstance(result.operation_id, uuid.UUID)


@pytest.mark.django_db(transaction=True)
class TestRegisterBatchCountsConcurrency:
    """Two racing replays of one batch can never double-apply a count (BR-032).

    Uses the real test database transactionally (``transaction=True``)
    so each worker talks to PostgreSQL over its own connection, mirroring
    the stock races of tickets 03-05. Both threads replay the *same*
    operation id with the *same* counts: the ``(operation_id, product)``
    uniqueness is what must resolve them, and whichever way a row loses -
    found by its pre-read or refused by the constraint - it has to be
    classified against the winner's committed content, never applied a
    second time.
    """

    @pytest.mark.django_db(transaction=True)
    def test_racing_replays_of_the_same_batch_should_not_double_apply(
        self,
    ) -> None:
        """Each Product is applied exactly once; the losing row reports the replay."""
        sync_permission_catalog()
        administrator = _administrator()
        first = ProductFactory(name="Papas Limón")
        second = ProductFactory(name="Galletas Dulces")
        with transaction.atomic():
            activate_stock_control(first, count=10, actor=administrator)
            activate_stock_control(second, count=20, actor=administrator)

        operation = uuid.uuid4()
        counts = [(first, 13), (second, 17)]
        barrier = Barrier(2)
        results: list[BatchCountResult] = []
        unexpected: list[BaseException] = []

        def replay() -> None:
            connections.close_all()
            try:
                barrier.wait()
                results.append(
                    register_batch_counts(
                        counts, actor=administrator, operation_id=operation
                    )
                )
            except BaseException as exc:  # pragma: no cover - unexpected
                unexpected.append(exc)
            finally:
                connections.close_all()

        threads = [Thread(target=replay), Thread(target=replay)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=60)

        assert not unexpected, f"unexpected failure (deadlock?): {unexpected}"
        assert not any(thread.is_alive() for thread in threads)
        assert len(results) == 2
        for product, expected in ((first, 13), (second, 17)):
            # One transaction per Product means the threads may split the
            # wins (each applying a different Product), so the invariant is
            # asserted per Product and never as a thread-level pattern:
            # whoever wins the row applies it exactly once, and the other -
            # by pre-read or by constraint collision - reports the replay.
            outcomes = [
                row.outcome
                for result in results
                for row in result.rows
                if row.product.pk == product.pk
            ]
            assert outcomes.count(CountOutcome.APPLIED) == 1
            assert outcomes.count(CountOutcome.ALREADY_APPLIED) == 1
            assert (
                StockMovement.objects.filter(
                    product=product, kind=StockMovement.Kind.COUNT_ADJUSTMENT
                ).count()
                == 1
            ), "a replay may never double-apply a count"
            assert StockLevel.objects.get(product=product).quantity == expected
            assert _ledger_sum(product) == expected


@pytest.mark.django_db
class TestCheckStockConsistency:
    """The check compares the balance against the ledger, read-only (ticket 08).

    Every inconsistency is seeded the only way it can exist in this
    system - the services always move balance and ledger together, so a
    divergence is a direct tamper of the balance column and a corruption
    is a movement appended with a resulting balance that ignores its
    predecessor. The check itself must never write to either.
    """

    def test_check_when_ledger_matches_balance_should_report_consistent(
        self,
    ) -> None:
        """A balance equal to the sum of its deltas is the coherent case."""
        product = ProductFactory()
        administrator = _administrator()
        activate_stock_control(product, count=10, actor=administrator)

        result = check_stock_consistency(product, actor=administrator)

        assert result.verdict == ConsistencyVerdict.CONSISTENT
        assert result.stored_balance == 10
        assert result.ledger_sum == 10

    def test_check_when_balance_was_tampered_should_report_repairable_divergence(
        self,
    ) -> None:
        """A wrong balance over a coherent chain is classified as repairable.

        The verdict carries both numbers so a caller - and the audit row -
        sees exactly what disagreed: the cached 99 against the ledger's 10.
        """
        product = ProductFactory()
        administrator = _administrator()
        activate_stock_control(product, count=10, actor=administrator)
        _seed_balance_divergence(product, tampered_balance=99)

        result = check_stock_consistency(product, actor=administrator)

        assert result.verdict == ConsistencyVerdict.BALANCE_DIVERGENCE
        assert result.stored_balance == 99
        assert result.ledger_sum == 10

    def test_check_when_resulting_balance_was_broken_should_report_chain_corruption(
        self,
    ) -> None:
        """A stored resulting balance ignoring its predecessor breaks the chain.

        Seeded with a zero-delta movement (so the sum still matches and
        the break is *only* in the stored chain), which is what makes the
        classification unambiguous.
        """
        product = ProductFactory()
        administrator = _administrator()
        activate_stock_control(product, count=10, actor=administrator)
        _seed_chain_corruption(product, broken_balance_after=999)

        result = check_stock_consistency(product, actor=administrator)

        assert result.verdict == ConsistencyVerdict.CHAIN_CORRUPTION

    def test_check_when_movement_is_beyond_generation_should_report_orphans(
        self,
    ) -> None:
        """A movement the generation in force cannot reconcile is an orphan."""
        product = ProductFactory()
        administrator = _administrator()
        activate_stock_control(product, count=10, actor=administrator)
        _seed_orphan_beyond_generation(product)

        result = check_stock_consistency(product, actor=administrator)

        assert result.verdict == ConsistencyVerdict.ORPHAN_MOVEMENTS

    def test_check_when_movement_has_no_balance_row_should_report_orphans(
        self,
    ) -> None:
        """A movement with nothing to reconcile against reports no balance.

        The Product was never controlled, yet the ledger has a row for it:
        that is not "never activated" (which refuses) but unreconcilable
        history - an orphan, with no stored balance to name.
        """
        product = ProductFactory()
        administrator = _administrator()
        _seed_movement_without_a_level(product)

        result = check_stock_consistency(product, actor=administrator)

        assert result.verdict == ConsistencyVerdict.ORPHAN_MOVEMENTS
        assert result.stored_balance is None
        assert result.ledger_sum == 5

    def test_check_when_product_was_never_controlled_should_raise(self) -> None:
        """No balance and no movements means there is nothing to check."""
        product = ProductFactory()
        with pytest.raises(StockControlInactiveError):
            check_stock_consistency(product, actor=_administrator())

    def test_check_when_control_is_frozen_should_check_the_frozen_balance(
        self,
    ) -> None:
        """The invariant has no is_active qualifier: history must always agree."""
        product = ProductFactory()
        administrator = _administrator()
        activate_stock_control(product, count=10, actor=administrator)
        deactivate_stock_control(product, actor=administrator)

        result = check_stock_consistency(product, actor=administrator)

        assert result.verdict == ConsistencyVerdict.CONSISTENT
        assert result.stored_balance == 10

    def test_check_when_chain_is_broken_and_balance_diverges_should_report_the_chain(
        self,
    ) -> None:
        """Corruption outranks divergence: the ledger itself cannot be trusted."""
        product = ProductFactory()
        administrator = _administrator()
        activate_stock_control(product, count=10, actor=administrator)
        _seed_chain_corruption(product, broken_balance_after=999)
        _seed_balance_divergence(product, tampered_balance=50)

        result = check_stock_consistency(product, actor=administrator)

        assert result.verdict == ConsistencyVerdict.CHAIN_CORRUPTION

    def test_check_when_verdict_is_consistent_should_audit_it(self) -> None:
        """The verdict lands on the Product's timeline, attributed to the actor."""
        product = ProductFactory()
        administrator = _administrator()
        activate_stock_control(product, count=10, actor=administrator)

        check_stock_consistency(product, actor=administrator)

        row = AuditLog.objects.get(
            action=AuditLog.Action.STOCK_INTEGRITY_CHECKED, entity_id=product.pk
        )
        assert row.user_id == administrator.pk
        assert row.entity_type == "products.product"
        assert row.field == "stock_integrity.consistent"
        assert row.old_value == "10"
        assert row.new_value == "10"

    def test_check_when_verdict_is_divergence_should_audit_both_numbers(
        self,
    ) -> None:
        """The audit row records the stored balance and the ledger's truth."""
        product = ProductFactory()
        administrator = _administrator()
        activate_stock_control(product, count=10, actor=administrator)
        _seed_balance_divergence(product, tampered_balance=99)

        check_stock_consistency(product, actor=administrator)

        row = AuditLog.objects.get(
            action=AuditLog.Action.STOCK_INTEGRITY_CHECKED, entity_id=product.pk
        )
        assert row.field == "stock_integrity.balance_divergence"
        assert row.old_value == "99"
        assert row.new_value == "10"

    def test_check_when_orphan_has_no_balance_should_audit_a_null_old_value(
        self,
    ) -> None:
        """An orphan over a balance-less Product records the absence honestly."""
        product = ProductFactory()
        administrator = _administrator()
        _seed_movement_without_a_level(product)

        check_stock_consistency(product, actor=administrator)

        row = AuditLog.objects.get(
            action=AuditLog.Action.STOCK_INTEGRITY_CHECKED, entity_id=product.pk
        )
        assert row.field == "stock_integrity.orphan_movements"
        assert row.old_value is None
        assert row.new_value == "5"

    def test_check_when_triggering_transaction_aborts_should_leave_no_verdict(
        self,
    ) -> None:
        """The verdict row and the operation that triggered it land together.

        The check opens no transaction of its own beyond the one wrapping
        its statement and its audit row, so an abort of the enclosing
        operation takes the verdict with it - never a verdict claiming a
        change that was rolled back.
        """
        product = ProductFactory()
        administrator = _administrator()
        activate_stock_control(product, count=10, actor=administrator)

        def _check_then_abort() -> None:
            with transaction.atomic():
                check_stock_consistency(product, actor=administrator)
                raise RuntimeError("the triggering operation aborts")

        with pytest.raises(RuntimeError):
            _check_then_abort()
        assert not AuditLog.objects.filter(
            action=AuditLog.Action.STOCK_INTEGRITY_CHECKED, entity_id=product.pk
        ).exists()

    def test_check_should_write_neither_a_movement_nor_the_balance(self) -> None:
        """The check is read-only apart from its own verdict row (ticket 08)."""
        product = ProductFactory()
        administrator = _administrator()
        activate_stock_control(product, count=10, actor=administrator)
        _seed_balance_divergence(product, tampered_balance=99)

        check_stock_consistency(product, actor=administrator)

        # The divergence is still there: reporting it changed nothing.
        assert StockLevel.objects.get(product=product).quantity == 99
        assert StockMovement.objects.filter(product=product).count() == 1


@pytest.mark.django_db
class TestRepairStockBalance:
    """Repair recomputes a divergent balance from the ledger, explicitly.

    The movement chain is the truth (ADR 0016), so a balance that
    disagrees with it is fixed by rewriting the *balance* - the one and
    only path in the codebase that may do so without appending a
    movement, and never an automatic one. A ledger that disagrees with
    *itself* has no truth to recompute from and refuses repair.
    """

    def test_repair_when_balance_diverged_should_recompute_from_ledger_sum(
        self,
    ) -> None:
        """The repaired balance equals SUM(delta), taken from the ledger."""
        product = ProductFactory()
        administrator = _administrator()
        activate_stock_control(product, count=10, actor=administrator)
        _seed_balance_divergence(product, tampered_balance=99)

        level = repair_stock_balance(product, actor=administrator)

        assert level.quantity == 10
        assert level.quantity == _ledger_sum(product)
        assert StockLevel.objects.get(product=product).quantity == 10

    def test_repair_when_balance_diverged_should_attribute_and_audit_the_repair(
        self,
    ) -> None:
        """The adjustment row names the actor and the before/after balance."""
        product = ProductFactory()
        administrator = _administrator()
        activate_stock_control(product, count=10, actor=administrator)
        _seed_balance_divergence(product, tampered_balance=99)

        repair_stock_balance(product, actor=administrator)

        row = AuditLog.objects.get(
            action=AuditLog.Action.STOCK_ADJUSTMENT_REGISTERED, entity_id=product.pk
        )
        assert row.user_id == administrator.pk
        assert row.entity_type == "products.product"
        assert row.field == "stock_quantity"
        assert row.old_value == "99"
        assert row.new_value == "10"

    def test_repair_when_balance_diverged_should_audit_the_verdict_too(
        self,
    ) -> None:
        """The repair triggers the check: both rows land in one transaction."""
        product = ProductFactory()
        administrator = _administrator()
        activate_stock_control(product, count=10, actor=administrator)
        _seed_balance_divergence(product, tampered_balance=99)

        repair_stock_balance(product, actor=administrator)

        verdict = AuditLog.objects.get(
            action=AuditLog.Action.STOCK_INTEGRITY_CHECKED, entity_id=product.pk
        )
        assert verdict.field == "stock_integrity.balance_divergence"
        assert verdict.old_value == "99"
        assert verdict.new_value == "10"

    def test_repair_when_ledger_is_coherent_should_be_a_no_op(self) -> None:
        """A consistent Product needs no adjustment and gets no audit row."""
        product = ProductFactory()
        administrator = _administrator()
        activate_stock_control(product, count=10, actor=administrator)

        level = repair_stock_balance(product, actor=administrator)

        assert level.quantity == 10
        assert not AuditLog.objects.filter(
            action=AuditLog.Action.STOCK_ADJUSTMENT_REGISTERED, entity_id=product.pk
        ).exists()

    def test_repair_when_chain_is_corrupt_should_refuse_with_typed_error(
        self,
    ) -> None:
        """A broken chain has no trustworthy truth to recompute from."""
        product = ProductFactory()
        administrator = _administrator()
        activate_stock_control(product, count=10, actor=administrator)
        _seed_chain_corruption(product, broken_balance_after=999)

        with pytest.raises(StockLedgerCorruptError) as excinfo:
            repair_stock_balance(product, actor=administrator)

        assert excinfo.value.verdict == ConsistencyVerdict.CHAIN_CORRUPTION
        assert excinfo.value.product_name == product.name

    def test_repair_when_chain_is_corrupt_should_write_nothing(self) -> None:
        """The refusal keeps the balance, the ledger and the audit trail intact."""
        product = ProductFactory()
        administrator = _administrator()
        activate_stock_control(product, count=10, actor=administrator)
        _seed_chain_corruption(product, broken_balance_after=999)

        with pytest.raises(StockLedgerCorruptError):
            repair_stock_balance(product, actor=administrator)

        assert StockLevel.objects.get(product=product).quantity == 10
        assert StockMovement.objects.filter(product=product).count() == 2
        # Even the verdict row rolls back with the refusal: an incident is
        # not "repaired" and not silently recorded as handled either.
        assert not AuditLog.objects.filter(
            action=AuditLog.Action.STOCK_INTEGRITY_CHECKED, entity_id=product.pk
        ).exists()
        assert not AuditLog.objects.filter(
            action=AuditLog.Action.STOCK_ADJUSTMENT_REGISTERED, entity_id=product.pk
        ).exists()

    def test_repair_when_movements_are_orphaned_should_refuse_with_typed_error(
        self,
    ) -> None:
        """Orphaned movements refuse with the same typed ledger-corruption error."""
        product = ProductFactory()
        administrator = _administrator()
        activate_stock_control(product, count=10, actor=administrator)
        _seed_orphan_beyond_generation(product)

        with pytest.raises(StockLedgerCorruptError) as excinfo:
            repair_stock_balance(product, actor=administrator)

        assert excinfo.value.verdict == ConsistencyVerdict.ORPHAN_MOVEMENTS
        assert StockLevel.objects.get(product=product).quantity == 10
        assert not AuditLog.objects.filter(
            action=AuditLog.Action.STOCK_ADJUSTMENT_REGISTERED, entity_id=product.pk
        ).exists()

    def test_repair_when_product_was_never_controlled_should_raise(self) -> None:
        """There is no balance to repair before control is activated."""
        product = ProductFactory()
        with pytest.raises(StockControlInactiveError):
            repair_stock_balance(product, actor=_administrator())

    def test_repair_when_control_is_frozen_should_repair_the_frozen_balance(
        self,
    ) -> None:
        """The invariant survives deactivation, so the repair does too."""
        product = ProductFactory()
        administrator = _administrator()
        activate_stock_control(product, count=10, actor=administrator)
        deactivate_stock_control(product, actor=administrator)
        _seed_balance_divergence(product, tampered_balance=99)

        level = repair_stock_balance(product, actor=administrator)

        assert level.quantity == 10
        assert level.is_active is False

    def test_repair_when_balance_write_fails_should_leave_no_audit_row(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The adjustment row lands with the recomputation or not at all."""
        product = ProductFactory()
        administrator = _administrator()
        activate_stock_control(product, count=10, actor=administrator)
        _seed_balance_divergence(product, tampered_balance=99)
        monkeypatch.setattr(StockLevel, "save", _explode_balance_save)
        with pytest.raises(IntegrityError), transaction.atomic():
            repair_stock_balance(product, actor=administrator)
        assert StockLevel.objects.get(product=product).quantity == 99
        assert not AuditLog.objects.filter(
            action=AuditLog.Action.STOCK_ADJUSTMENT_REGISTERED, entity_id=product.pk
        ).exists()
        assert not AuditLog.objects.filter(
            action=AuditLog.Action.STOCK_INTEGRITY_CHECKED, entity_id=product.pk
        ).exists()

    def test_repair_should_never_append_a_movement(self) -> None:
        """The ledger is evidence: repair rewrites the cache, never the history.

        This is the "no automatic repair path" invariant in executable
        form - recomputation touches only the balance column, so
        ``SUM(delta)`` of the untouched ledger remains the truth the next
        check reads.
        """
        product = ProductFactory()
        administrator = _administrator()
        activate_stock_control(product, count=10, actor=administrator)
        _seed_balance_divergence(product, tampered_balance=99)

        repair_stock_balance(product, actor=administrator)

        assert StockMovement.objects.filter(product=product).count() == 1
        movement = StockMovement.objects.get(product=product)
        assert movement.kind == StockMovement.Kind.INITIAL
        assert movement.balance_after == 10


@pytest.mark.django_db(transaction=True)
class TestCheckStockConsistencyConcurrency:
    """The check never blocks a concurrent writer, nor waits for one (ticket 08).

    Uses the real test database transactionally (``transaction=True``)
    so each worker talks to PostgreSQL over its own connection, mirroring
    the stock races of tickets 03-07. Both directions of "no lock
    contention while concurrent operations run" get one test each: the
    check must not queue behind a writer holding the ``StockLevel`` row
    lock - the very lock every movement writer takes (ADR 0016) - and a
    writer must not queue behind a check whose verdict transaction is
    still open. The first direction is what makes "the verdict is audited
    in the same transaction as the operation that triggered it" usable:
    an operation may ask for the verdict without being serialized against
    unrelated writers, and the numbers it gets are the committed ones.
    """

    @pytest.mark.django_db(transaction=True)
    def test_check_when_writer_holds_balance_lock_should_not_wait(self) -> None:
        """The check finishes while the lock is held and reads committed state."""
        sync_permission_catalog()
        administrator = _administrator()
        product = ProductFactory(name="Papas Limón")
        with transaction.atomic():
            activate_stock_control(product, count=10, actor=administrator)

        locked = Event()
        release = Event()
        results: list[ConsistencyCheckResult] = []
        unexpected: list[BaseException] = []

        def hold_the_lock() -> None:
            connections.close_all()
            try:
                with transaction.atomic():
                    level = StockLevel.objects.select_for_update().get(product=product)
                    # An uncommitted tamper: if the check could see this, it
                    # would report a divergence instead of the committed
                    # truth, and if it waited, it would not return at all.
                    level.quantity = 999
                    level.save(update_fields=["quantity"])
                    locked.set()
                    if not release.wait(timeout=60):  # pragma: no cover - guard
                        raise AssertionError("the release signal never arrived")
                    transaction.set_rollback(True)
            except BaseException as exc:  # pragma: no cover - unexpected
                unexpected.append(exc)
                locked.set()
            finally:
                connections.close_all()

        def run_the_check() -> None:
            connections.close_all()
            try:
                results.append(check_stock_consistency(product, actor=administrator))
            except BaseException as exc:  # pragma: no cover - unexpected
                unexpected.append(exc)
            finally:
                connections.close_all()

        holder = Thread(target=hold_the_lock)
        holder.start()
        try:
            assert locked.wait(timeout=60), "the holder never took the row lock"
            worker = Thread(target=run_the_check)
            worker.start()
            worker.join(timeout=15)
            # The proof: the check returned while the writer still held the
            # lock, so its statement took no lock of its own.
            assert not worker.is_alive(), "the check waited on the row lock"
        finally:
            release.set()
            holder.join(timeout=60)

        assert not unexpected, f"unexpected failure: {unexpected}"
        (result,) = results
        # MVCC: the check read the committed balance, never the writer's
        # uncommitted 999, and the holder's rollback left the real state.
        assert result.verdict == ConsistencyVerdict.CONSISTENT
        assert result.stored_balance == 10
        assert StockLevel.objects.get(product=product).quantity == 10

    @pytest.mark.django_db(transaction=True)
    def test_check_while_in_flight_should_not_delay_a_movement_writer(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A manual writer proceeds while the check's verdict transaction is open.

        The mirror of the test above, and the other half of the
        acceptance criterion: not only does the check never wait for a
        writer, a writer never waits for the check. The check is parked
        *inside* its own transaction - its verdict audit write does not
        return until the writer has had its turn - and while it hangs
        there ``register_entry`` must complete: the statement's SELECTs
        hold no row lock, so an open check is invisible to a writer.
        """
        sync_permission_catalog()
        administrator = _administrator()
        product = ProductFactory(name="Papas Limón")
        with transaction.atomic():
            activate_stock_control(product, count=10, actor=administrator)

        in_flight = Event()
        writer_done = Event()
        results: list[ConsistencyCheckResult] = []
        unexpected: list[BaseException] = []

        def gate_the_verdict(**kwargs: Any) -> AuditLog:
            # Park only the *check's* verdict write - the writer's own
            # audit row must keep flowing, or the gate would be the very
            # contention the test is looking for.
            if kwargs.get("action") == AuditLog.Action.STOCK_INTEGRITY_CHECKED:
                in_flight.set()
                if not writer_done.wait(timeout=60):  # pragma: no cover - guard
                    raise AssertionError("the release signal never arrived")
            return log_action(**kwargs)

        def run_the_check() -> None:
            connections.close_all()
            try:
                results.append(check_stock_consistency(product, actor=administrator))
            except BaseException as exc:  # pragma: no cover - unexpected
                unexpected.append(exc)
            finally:
                connections.close_all()

        def run_the_writer() -> None:
            connections.close_all()
            try:
                register_entry(
                    product,
                    quantity=3,
                    origin=EntryOrigin.GENERAL,
                    actor=administrator,
                )
            except BaseException as exc:  # pragma: no cover - unexpected
                unexpected.append(exc)
            finally:
                connections.close_all()

        monkeypatch.setattr("apps.inventory.services.log_action", gate_the_verdict)
        checker = Thread(target=run_the_check)
        writer: Thread | None = None
        checker.start()
        try:
            assert in_flight.wait(timeout=60), "the check never opened its transaction"
            writer = Thread(target=run_the_writer)
            writer.start()
            writer.join(timeout=15)
            # The proof: the entry committed while the check still held an
            # open transaction, so an in-flight check takes no lock a
            # writer could wait on.
            assert not writer.is_alive(), "the movement writer waited on the check"
            assert checker.is_alive(), "the check must still be parked for the proof"
        finally:
            writer_done.set()
            checker.join(timeout=60)
            if writer is not None:
                writer.join(timeout=60)

        assert not unexpected, f"unexpected failure: {unexpected}"
        (result,) = results
        # The statement ran before the writer (that is where the check is
        # parked), so its snapshot is the pre-entry balance - the verdict
        # is a point-in-time reading, not a live feed.
        assert result.verdict == ConsistencyVerdict.CONSISTENT
        assert result.stored_balance == 10
        # Both audit rows landed: the entry the writer committed and the
        # verdict the check parked - in that order, neither lost.
        assert StockLevel.objects.get(product=product).quantity == 13
        assert AuditLog.objects.filter(
            action=AuditLog.Action.STOCK_ENTRY_REGISTERED, entity_id=product.pk
        ).exists()
        assert AuditLog.objects.filter(
            action=AuditLog.Action.STOCK_INTEGRITY_CHECKED, entity_id=product.pk
        ).exists()


#: ``(quantity, min_level, is_control_active, expected state)`` over the whole
#: value matrix the parity must survive: no balance row at all, a frozen row
#: (control deactivated), a controlled zero, a zero minimum, a quantity at and
#: below the minimum and one above it. A ``None`` quantity means "the Product
#: has no ``StockLevel`` row"; every other cell is opened through the
#: activation seam, so the ledger keeps explaining the balance classified.
_STOCK_STATE_MATRIX: tuple[tuple[int | None, int | None, bool, StockState], ...] = (
    (None, None, False, StockState.UNCONTROLLED),
    (5, 3, False, StockState.UNCONTROLLED),
    (0, 0, False, StockState.UNCONTROLLED),
    (0, 0, True, StockState.OUT_OF_STOCK),
    (0, 5, True, StockState.OUT_OF_STOCK),
    (1, 1, True, StockState.LOW),
    (5, 5, True, StockState.LOW),
    (5, 10, True, StockState.LOW),
    (1, 0, True, StockState.NORMAL),
    (5, 0, True, StockState.NORMAL),
    (10, 5, True, StockState.NORMAL),
)


class TestStockStatePredicate:
    """The one stock-state vocabulary, decided by the pure predicate.

    ``uncontrolled`` is a fact about the *control*, never about the
    quantity: it short-circuits on the control flag, so an absent balance
    and a frozen zero both stay "Sin control" and never "Agotado" (FR-044,
    BR-034). ``min_level == 0`` means "never warn", so only a controlled
    zero reports ``out_of_stock``.
    """

    @pytest.mark.parametrize(
        ("quantity", "min_level", "is_control_active", "expected"),
        _STOCK_STATE_MATRIX,
        ids=[
            f"{quantity}-{min_level}-{'active' if active else 'inactive'}"
            for quantity, min_level, active, _ in _STOCK_STATE_MATRIX
        ],
    )
    def test_predicate_should_classify_the_value_matrix(
        self,
        quantity: int | None,
        min_level: int | None,
        is_control_active: bool,
        expected: StockState,
    ) -> None:
        assert (
            stock_state(quantity, min_level, is_control_active=is_control_active)
            == expected
        )

    def test_predicate_when_control_is_inactive_should_ignore_a_frozen_zero(
        self,
    ) -> None:
        """A deactivated balance of zero is unknown stock, not sold-out stock."""
        assert stock_state(0, 0, is_control_active=False) is StockState.UNCONTROLLED


@pytest.mark.django_db
class TestStockStateAnnotation:
    """``with_stock_state`` classifies in SQL exactly as the predicate does.

    Lists, chip counters, the badge and the dashboard filter and count in
    the database, so the annotation is the same rule rather than a second
    reading of it - which is what the parity matrix below proves.
    """

    def _controlled(
        self,
        quantity: int | None,
        min_level: int | None,
        *,
        is_active: bool,
        administrator: User,
    ) -> Product:
        """Return a Product whose balance row carries exactly the given values.

        The balance is opened through the activation seam, so the ledger
        keeps explaining it; only ``min_level`` is written directly,
        because no service owns that column until ``set_minimum_level``
        lands. A ``None`` quantity returns an uncontrolled Product with no
        balance row at all.
        """
        product = cast(Product, ProductFactory())
        if quantity is None:
            return product
        activate_stock_control(product, count=quantity, actor=administrator)
        StockLevel.objects.filter(product=product).update(min_level=min_level or 0)
        if not is_active:
            deactivate_stock_control(product, actor=administrator)
        return product

    def test_annotation_should_agree_with_the_predicate_over_the_value_matrix(
        self,
    ) -> None:
        administrator = _administrator()
        cells = [
            (
                self._controlled(
                    quantity,
                    min_level,
                    is_active=control_active,
                    administrator=administrator,
                ),
                quantity,
                min_level,
                control_active,
            )
            for quantity, min_level, control_active, _ in _STOCK_STATE_MATRIX
        ]
        annotated = {
            product.pk: StockState(product.stock_state)
            for product in with_stock_state(
                Product.objects.filter(pk__in=[product.pk for product, *_ in cells])
            )
        }

        for product, quantity, min_level, control_active in cells:
            assert annotated[product.pk] == stock_state(
                quantity, min_level, is_control_active=control_active
            ), f"the annotation and the predicate disagree for {product.name}"
