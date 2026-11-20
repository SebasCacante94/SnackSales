"""Direct database-level tests for the inventory models' constraints.

The agreed constraints (ADR 0016, "Database constraints do the real
work") are exercised here by writing rows
straight through the ORM - bypassing every service - so each rejection is
proven to come from the database itself, not from service validation.

These rows are written directly on purpose: a constraint test that goes
through ``activate_stock_control`` would only prove the service behaves,
which is the services suite's job. The inventory models intentionally have
no factories: a ``StockLevel`` row without its bridging ``initial`` movement
would be a divergent, incoherent state, and the only sanctioned way to
build a valid one is the activation service (covered in
``test_services.py``).
"""

from __future__ import annotations

import uuid

import pytest
from django.db import IntegrityError, transaction

from apps.accounts.tests.factories import UserFactory
from apps.inventory.exceptions import StockMovementWriteError
from apps.inventory.models import StockLevel, StockMovement
from apps.products.tests.factories import ProductFactory
from apps.sales.tests.factories import SaleFactory


def _valid_movement(**overrides: object) -> dict[str, object]:
    """Return the minimal field set of a movement the database accepts.

    Every constraint test overrides exactly the aspect it exercises, so the
    baseline is declared once instead of being re-typed per test.
    """
    fields: dict[str, object] = {
        "product": ProductFactory(),
        "kind": StockMovement.Kind.CORRECTION,
        "delta": 0,
        "balance_after": 0,
        "seq": 1,
        "control_generation": 1,
    }
    fields.update(overrides)
    return fields


@pytest.mark.django_db
class TestStockLevelConstraints:
    """StockLevel: non-negative balance, minimum level and generation floor."""

    def test_negative_quantity_should_be_rejected_by_the_database(self) -> None:
        """A negative balance cannot be stored, even bypassing the service."""
        product = ProductFactory()
        with pytest.raises(IntegrityError), transaction.atomic():
            StockLevel.objects.create(product=product, quantity=-1)

    def test_zero_quantity_should_be_accepted_by_the_database(self) -> None:
        """Zero is a legal balance (an activation count may be zero)."""
        level = StockLevel.objects.create(product=ProductFactory(), quantity=0)
        assert level.quantity == 0

    def test_negative_min_level_should_be_rejected_by_the_database(self) -> None:
        """A negative minimum level has no physical meaning."""
        with pytest.raises(IntegrityError), transaction.atomic():
            StockLevel.objects.create(product=ProductFactory(), min_level=-1)

    def test_control_generation_below_one_should_be_rejected_by_the_database(
        self,
    ) -> None:
        """Generations are counted from 1, so 0 cannot be stored."""
        with pytest.raises(IntegrityError), transaction.atomic():
            StockLevel.objects.create(product=ProductFactory(), control_generation=0)

    def test_second_level_when_the_product_has_one_should_be_rejected(self) -> None:
        """One Product has at most one StockLevel (one-to-one)."""
        product = ProductFactory()
        StockLevel.objects.create(product=product)
        with pytest.raises(IntegrityError), transaction.atomic():
            StockLevel.objects.create(product=product)


@pytest.mark.django_db
class TestMovementSignConstraints:
    """The kinds that fix a direction dictate their delta's sign."""

    def test_sale_with_positive_delta_should_be_rejected_by_the_database(self) -> None:
        """Selling merchandise is a physical exit: the delta cannot be positive."""
        with pytest.raises(IntegrityError), transaction.atomic():
            StockMovement.objects.create(**_valid_movement(kind="sale", delta=5))

    def test_sale_with_negative_delta_should_be_accepted_by_the_database(self) -> None:
        """A negative delta is the physical sign of a sale."""
        movement = StockMovement.objects.create(
            **_valid_movement(kind="sale", delta=-5, balance_after=5)
        )
        assert movement.delta == -5

    def test_loss_with_positive_delta_should_be_rejected_by_the_database(self) -> None:
        """A loss is merchandise leaving: it cannot increase the balance."""
        with pytest.raises(IntegrityError), transaction.atomic():
            StockMovement.objects.create(**_valid_movement(kind="loss", delta=3))

    def test_sale_return_with_negative_delta_should_be_rejected_by_the_database(
        self,
    ) -> None:
        """A return brings merchandise back: the delta cannot be negative."""
        with pytest.raises(IntegrityError), transaction.atomic():
            StockMovement.objects.create(
                **_valid_movement(kind="sale_return", delta=-2)
            )

    def test_sale_cancellation_with_negative_delta_should_be_rejected_by_the_database(
        self,
    ) -> None:
        """Restituting a cancellation brings merchandise back: no negatives."""
        with pytest.raises(IntegrityError), transaction.atomic():
            StockMovement.objects.create(
                **_valid_movement(kind="sale_cancellation", delta=-2, balance_after=8),
                sale=SaleFactory(),
            )

    def test_sale_cancellation_with_zero_delta_should_be_rejected_by_the_database(
        self,
    ) -> None:
        """A cancellation with nothing pending writes no row at all."""
        with pytest.raises(IntegrityError), transaction.atomic():
            StockMovement.objects.create(
                **_valid_movement(kind="sale_cancellation", delta=0),
                sale=SaleFactory(),
            )

    def test_sale_cancellation_with_positive_delta_should_be_accepted(
        self,
    ) -> None:
        """A positive delta is the physical sign of a restitution."""
        movement = StockMovement.objects.create(
            **_valid_movement(kind="sale_cancellation", delta=3, balance_after=13),
            sale=SaleFactory(),
        )
        assert movement.delta == 3

    def test_receipt_with_negative_delta_should_be_rejected_by_the_database(
        self,
    ) -> None:
        """A physical entry cannot decrease the balance."""
        with pytest.raises(IntegrityError), transaction.atomic():
            StockMovement.objects.create(**_valid_movement(kind="receipt", delta=-1))

    def test_sale_modification_with_either_sign_should_be_accepted(self) -> None:
        """A modification carries the sign of the physical change, both ways."""
        added = StockMovement.objects.create(
            **_valid_movement(kind="sale_modification", delta=-4, balance_after=6)
        )
        reduced = StockMovement.objects.create(
            **_valid_movement(
                kind="sale_modification", delta=4, balance_after=10, seq=2
            )
        )
        assert (added.delta, reduced.delta) == (-4, 4)

    def test_correction_with_either_sign_should_be_accepted(self) -> None:
        """A correction fixes a discrepancy in either direction."""
        up = StockMovement.objects.create(
            **_valid_movement(kind="correction", delta=2, balance_after=2)
        )
        down = StockMovement.objects.create(
            **_valid_movement(kind="correction", delta=-2, seq=2)
        )
        assert (up.delta, down.delta) == (2, -2)

    def test_zero_delta_initial_should_be_accepted_by_the_database(self) -> None:
        """An activation count matching the frozen balance is information."""
        movement = StockMovement.objects.create(
            **_valid_movement(kind="initial", delta=0)
        )
        assert movement.delta == 0

    def test_zero_delta_count_adjustment_should_be_accepted_by_the_database(
        self,
    ) -> None:
        """ "I counted and it matched" stays in the ledger as evidence."""
        movement = StockMovement.objects.create(
            **_valid_movement(kind="count_adjustment", delta=0)
        )
        assert movement.delta == 0


@pytest.mark.django_db
class TestMovementSaleReferenceConstraint:
    """A ``sale`` reference is storable only on the four compatible kinds."""

    def test_sale_reference_on_sale_should_be_accepted(self) -> None:
        """A sale movement may name its Sale."""
        movement = StockMovement.objects.create(
            **_valid_movement(kind="sale", delta=-1, balance_after=9),
            sale=SaleFactory(),
        )
        assert movement.sale is not None

    def test_sale_reference_on_correction_should_be_rejected(self) -> None:
        """A correction is not a lifecycle participation of a Sale."""
        with pytest.raises(IntegrityError), transaction.atomic():
            StockMovement.objects.create(
                **_valid_movement(kind="correction", delta=1, balance_after=1),
                sale=SaleFactory(),
            )

    def test_sale_reference_on_initial_should_be_rejected(self) -> None:
        """An activation count never references a Sale."""
        with pytest.raises(IntegrityError), transaction.atomic():
            StockMovement.objects.create(
                **_valid_movement(kind="initial", delta=1, balance_after=1),
                sale=SaleFactory(),
            )

    def test_sale_reference_on_receipt_should_be_accepted(self) -> None:
        """A receipt may carry a commercial origin reference."""
        movement = StockMovement.objects.create(
            **_valid_movement(kind="receipt", delta=1, balance_after=1),
            sale=SaleFactory(),
        )
        assert movement.sale is not None

    def test_sale_reference_on_sale_cancellation_should_be_accepted(self) -> None:
        """The cancellation is lifecycle participation and always names its Sale."""
        movement = StockMovement.objects.create(
            **_valid_movement(kind="sale_cancellation", delta=1, balance_after=1),
            sale=SaleFactory(),
        )
        assert movement.sale is not None

    def test_sale_cancellation_without_a_sale_should_be_rejected(self) -> None:
        """A restitution with no Sale to restitute is not a cancellation."""
        with pytest.raises(IntegrityError), transaction.atomic():
            StockMovement.objects.create(
                **_valid_movement(kind="sale_cancellation", delta=1, balance_after=1)
            )


@pytest.mark.django_db
class TestCancellationUniquenessConstraint:
    """A Sale restitutes a given Product at most once (ADR 0021)."""

    def test_a_second_cancellation_for_the_same_sale_and_product_is_rejected(
        self,
    ) -> None:
        """Even a forgotten status guard cannot double the restitution."""
        product = ProductFactory()
        sale = SaleFactory()
        StockMovement.objects.create(
            **_valid_movement(
                product=product, kind="sale_cancellation", delta=1, balance_after=11
            ),
            sale=sale,
        )
        with pytest.raises(IntegrityError), transaction.atomic():
            StockMovement.objects.create(
                **_valid_movement(
                    product=product,
                    kind="sale_cancellation",
                    delta=1,
                    balance_after=12,
                    seq=2,
                ),
                sale=sale,
            )

    def test_the_same_sale_may_cancel_different_products(self) -> None:
        """A multi-line Sale restitutes one movement per Product."""
        sale = SaleFactory()
        StockMovement.objects.create(
            **_valid_movement(kind="sale_cancellation", delta=1, balance_after=1),
            sale=sale,
        )
        StockMovement.objects.create(
            **_valid_movement(
                kind="sale_cancellation", delta=1, balance_after=1, seq=2
            ),
            sale=sale,
        )
        assert (
            StockMovement.objects.filter(
                sale=sale, kind=StockMovement.Kind.SALE_CANCELLATION
            ).count()
            == 2
        )

    def test_the_same_product_may_be_cancelled_by_different_sales(self) -> None:
        """The uniqueness is per Sale, never per Product."""
        product = ProductFactory()
        StockMovement.objects.create(
            **_valid_movement(
                product=product, kind="sale_cancellation", delta=1, balance_after=1
            ),
            sale=SaleFactory(),
        )
        StockMovement.objects.create(
            **_valid_movement(
                product=product,
                kind="sale_cancellation",
                delta=1,
                balance_after=2,
                seq=2,
            ),
            sale=SaleFactory(),
        )
        assert (
            StockMovement.objects.filter(
                product=product, kind=StockMovement.Kind.SALE_CANCELLATION
            ).count()
            == 2
        )

    def test_other_sale_lifecycle_kinds_are_not_limited_by_the_partial_index(
        self,
    ) -> None:
        """A Sale may be modified more than once; only cancellation is unique."""
        product = ProductFactory()
        sale = SaleFactory()
        StockMovement.objects.create(
            **_valid_movement(
                product=product, kind="sale_modification", delta=1, balance_after=11
            ),
            sale=sale,
        )
        StockMovement.objects.create(
            **_valid_movement(
                product=product,
                kind="sale_modification",
                delta=-1,
                balance_after=10,
                seq=2,
            ),
            sale=sale,
        )
        assert StockMovement.objects.filter(sale=sale).count() == 2


@pytest.mark.django_db
class TestMovementIdempotencyConstraint:
    """The ``(operation_id, product)`` pair backs batch idempotency."""

    def test_duplicate_operation_and_product_should_be_rejected(self) -> None:
        """Replaying the same batch row for the same Product cannot double-apply."""
        product = ProductFactory()
        operation_id = uuid.uuid4()
        StockMovement.objects.create(
            **_valid_movement(product=product, operation_id=operation_id)
        )
        with pytest.raises(IntegrityError), transaction.atomic():
            StockMovement.objects.create(
                **_valid_movement(product=product, operation_id=operation_id)
            )

    def test_reusing_an_operation_id_when_the_products_differ_should_be_accepted(
        self,
    ) -> None:
        """One batch operation legitimately covers many Products."""
        operation_id = uuid.uuid4()
        StockMovement.objects.create(
            **_valid_movement(product=ProductFactory(), operation_id=operation_id)
        )
        StockMovement.objects.create(
            **_valid_movement(product=ProductFactory(), operation_id=operation_id)
        )

    def test_writing_movements_when_operation_id_is_null_should_not_collide(
        self,
    ) -> None:
        """Non-batch movements carry no operation id and never collide."""
        product = ProductFactory()
        StockMovement.objects.create(**_valid_movement(product=product))
        StockMovement.objects.create(**_valid_movement(product=product, seq=2))


@pytest.mark.django_db
class TestMovementChainFieldsConstraints:
    """The chain fields: resulting balance, sequence and generation floors."""

    def test_negative_balance_after_should_be_rejected_by_the_database(self) -> None:
        """A resulting negative balance violates the physical invariant."""
        with pytest.raises(IntegrityError), transaction.atomic():
            StockMovement.objects.create(**_valid_movement(balance_after=-1))

    def test_seq_below_one_should_be_rejected_by_the_database(self) -> None:
        """The per-product sequence is counted from 1."""
        with pytest.raises(IntegrityError), transaction.atomic():
            StockMovement.objects.create(**_valid_movement(seq=0))

    def test_control_generation_below_one_should_be_rejected_by_the_database(
        self,
    ) -> None:
        """A movement always belongs to a generation counted from 1."""
        with pytest.raises(IntegrityError), transaction.atomic():
            StockMovement.objects.create(**_valid_movement(control_generation=0))

    def test_actor_is_optional_at_the_database_level(self) -> None:
        """Model-level nullability keeps the service rule (mandatory actor)
        out of the schema; the movement itself must still be storable."""
        movement = StockMovement.objects.create(**_valid_movement())
        assert movement.actor_id is None

    def test_creating_a_movement_when_an_actor_is_given_should_store_it(self) -> None:
        """The actor is recorded verbatim as ledger evidence."""
        movement = StockMovement.objects.create(**_valid_movement(actor=UserFactory()))
        assert movement.actor_id is not None


@pytest.mark.django_db
class TestMovementAppendOnly:
    """The ledger is write-once: no update or delete code path exists.

    Mirrors ``AuditLog``'s immutability (ADR 0002): a movement is evidence
    of what physically happened, so neither the instance nor any bulk
    path may rewrite or remove it - only append the next one.
    """

    def test_saving_an_existing_movement_when_its_delta_was_edited_should_be_refused(
        self,
    ) -> None:
        """Editing a recorded delta would rewrite what the ledger said."""
        movement = StockMovement.objects.create(
            **_valid_movement(delta=3, balance_after=3)
        )
        movement.delta = 99
        with pytest.raises(StockMovementWriteError):
            movement.save()
        assert StockMovement.objects.get(pk=movement.pk).delta == 3

    def test_deleting_an_existing_movement_when_code_removes_it_should_be_refused(
        self,
    ) -> None:
        """Deleting evidence is as damaging as editing it."""
        movement = StockMovement.objects.create(**_valid_movement())
        with pytest.raises(StockMovementWriteError):
            movement.delete()
        assert StockMovement.objects.filter(pk=movement.pk).exists()

    def test_queryset_update_when_bulk_rewriting_deltas_should_be_refused(self) -> None:
        """``QuerySet.update`` would bypass the instance guard entirely."""
        StockMovement.objects.create(**_valid_movement())
        with pytest.raises(StockMovementWriteError):
            StockMovement.objects.all().update(delta=-99)

    def test_queryset_delete_when_bulk_removing_movements_should_be_refused(
        self,
    ) -> None:
        """``QuerySet.delete`` would bypass the instance guard entirely."""
        StockMovement.objects.create(**_valid_movement())
        with pytest.raises(StockMovementWriteError):
            StockMovement.objects.all().delete()
        assert StockMovement.objects.count() == 1

    def test_bulk_update_when_rewriting_a_recorded_movement_should_be_refused(
        self,
    ) -> None:
        """The other bulk rewrite path is closed for the same reason."""
        movement = StockMovement.objects.create(**_valid_movement())
        with pytest.raises(StockMovementWriteError):
            StockMovement.objects.bulk_update([movement], ["delta"])

    def test_bulk_create_when_seeding_movements_directly_should_be_refused(
        self,
    ) -> None:
        """Movements are appended one at a time, by the domain services."""
        with pytest.raises(StockMovementWriteError):
            StockMovement.objects.bulk_create([StockMovement(**_valid_movement())])

    def test_appending_a_new_movement_when_the_ledger_is_untouched_should_be_allowed(
        self,
    ) -> None:
        """The guard refuses rewriting, never appending - that is the ledger."""
        product = ProductFactory()
        first = StockMovement.objects.create(**_valid_movement(product=product))
        second = StockMovement.objects.create(**_valid_movement(product=product, seq=2))
        assert StockMovement.objects.filter(product=product).count() == 2
        assert (first.pk, second.pk) != (None, None)
