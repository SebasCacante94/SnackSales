"""Tests for the inventory activation-cycle services (ticket 01).

The services are the authority for the control-generation cycle: an
activation with a physical count opens generation 1 (or reopens a new one
on reactivation) bridging the frozen balance through an ``initial``
movement, and a deactivation freezes the balance without deleting
anything. Every state change is audited in the same transaction.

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
    InvalidStockCountError,
    StockControlAlreadyActiveError,
)
from apps.inventory.models import StockLevel, StockMovement
from apps.inventory.services import (
    activate_stock_control,
    deactivate_stock_control,
    is_control_active,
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

        def explode(**_: object) -> AuditLog:
            raise AuditLogWriteError()

        product = ProductFactory()
        monkeypatch.setattr("apps.inventory.services.log_action", explode)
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
