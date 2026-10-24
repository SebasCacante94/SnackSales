"""Tests for the inventory services (activation cycle + manual operations).

The services are the authority for the whole domain. The activation-cycle
classes cover the control-generation cycle: an activation with a physical
count opens generation 1 (or reopens a new one on reactivation) bridging
the frozen balance through an ``initial`` movement, and a deactivation
freezes the balance without deleting anything. The manual-operation
classes cover the physical events that move stock outside of sales -
general entries, losses and corrections - each writing one audited
movement whose physical sign matches the change it records. Every state
change is audited in the same transaction.

Setup goes through the services themselves: the only coherent way to
build a controlled Product is the activation seam, so the inventory app
ships no factory for its models (see ``test_models.py``).
"""

from __future__ import annotations

from typing import cast

import pytest
from django.db import transaction

from apps.accounts.models import User
from apps.accounts.tests.factories import AdministratorFactory
from apps.audit.exceptions import AuditLogWriteError
from apps.audit.models import AuditLog
from apps.inventory.exceptions import (
    InvalidEntryOriginError,
    InvalidStockCountError,
    InvalidStockDeltaError,
    InvalidStockQuantityError,
    StockBalanceWouldGoNegativeError,
    StockControlAlreadyActiveError,
    StockControlInactiveError,
)
from apps.inventory.models import EntryOrigin, StockLevel, StockMovement
from apps.inventory.services import (
    activate_stock_control,
    deactivate_stock_control,
    is_control_active,
    register_correction,
    register_entry,
    register_loss,
)
from apps.products.models import Product
from apps.products.tests.factories import ProductFactory


def _administrator() -> User:
    """Return the business Administrator that may operate stock control."""
    return cast(User, AdministratorFactory())


def _ledger_sum(product: Product) -> int:
    """Return the sum of the product's movement deltas (the balance invariant)."""
    return sum(
        StockMovement.objects.filter(product=product).values_list("delta", flat=True)
    )


def _explode_audit_log(**_: object) -> AuditLog:
    """Stand in for ``log_action`` so the audit write fails inside the transaction."""
    raise AuditLogWriteError()


_NON_POSITIVE_WHOLE_QUANTITY = [0, -3, 2.5, "5", True, None]
_NON_WHOLE_INT_DELTA = [2.5, "5", True, None]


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

    def test_activate_when_a_concurrent_first_activation_landed_should_raise(
        self,
    ) -> None:
        """A row inserted past the pre-check still trips the one-to-one guard.

        The re-read below emulates the interleaving where two first
        activations both observe "no balance yet": the second insert trips
        the database's one-to-one uniqueness and is surfaced as the same
        domain error a sequential double activation produces, never as a
        raw ``IntegrityError``.
        """
        product = ProductFactory()
        StockLevel.objects.create(product=product, quantity=7)
        with pytest.raises(StockControlAlreadyActiveError):
            activate_stock_control(product, count=5, actor=_administrator())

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

    @pytest.mark.parametrize("origin", [None, "", "almacen", EntryOrigin.SALE_RETURN])
    def test_register_entry_when_origin_is_not_a_general_arrival_should_raise(
        self, origin: str | None
    ) -> None:
        """An entry without an accepted origin is refused, never recorded.

        ``sale_return`` is refused for now on purpose: the sale-linked
        path must validate its Sale reference, note and quota (ticket 06)
        before it may write anything, and an entry that skips those checks
        would be an unexplainable number in the ledger.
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
