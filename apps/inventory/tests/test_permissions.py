"""Authorization tests for the manual inventory services (tickets 01-02, 05-08).

Manual stock writes are Administrator-only through the ``inventory.*``
catalog codenames (ADR 0016, BR-033), enforced **in the service layer**:
every case here invokes the service directly with otherwise valid
arguments - no presentation exists to hide behind - and the denial must
happen before any row is written. The control lifecycle and the
per-product minimum require ``inventory.configure``; entries (both
origins), losses, corrections, counts (individual and batch) and sale
returns require ``inventory.adjust``; the consistency check requires
``inventory.view``
and its repair requires ``inventory.adjust``. Catalog seeding itself is
a separate suite (``apps/accounts/tests/test_permission_catalog_seeding.py``);
this module only proves effective authorization at the service seam.
"""

from __future__ import annotations

from typing import cast

import pytest

from apps.accounts.models import User
from apps.accounts.tests.factories import (
    AdminFactory,
    AdministratorFactory,
    VendorFactory,
)
from apps.audit.models import AuditLog
from apps.inventory.exceptions import InventoryPermissionDeniedError
from apps.inventory.models import (
    ConsistencyVerdict,
    CountOutcome,
    EntryOrigin,
    StockLevel,
    StockMovement,
)
from apps.inventory.services import (
    INVENTORY_ADJUST_CODENAME,
    INVENTORY_CONFIGURE_CODENAME,
    INVENTORY_VIEW_CODENAME,
    activate_stock_control,
    check_stock_consistency,
    deactivate_stock_control,
    deduct_stock_for_sale,
    record_sale_return,
    register_batch_counts,
    register_correction,
    register_count,
    register_entry,
    register_loss,
    repair_stock_balance,
    set_minimum_level,
)
from apps.products.models import Product
from apps.products.tests.factories import ProductFactory
from apps.sales.models import Sale
from apps.sales.tests.factories import SaleFactory


def _deducted_sale(product: Product, administrator: User, vendor: User) -> Sale:
    """Return a Sale that really deducted ``product`` under opened control.

    The sanctioned setup for a return attempt: control is activated
    through the service (a ``StockLevel`` without its bridging movement
    would be incoherent) and the deduction rides
    ``deduct_stock_for_sale``, so the arguments handed to
    ``record_sale_return`` are otherwise valid and the permission is the
    only possible refusal. A Sale of 10 units against a balance of 20
    leaves the pending at 10 - the state every case here judges.
    """
    activate_stock_control(product, count=20, actor=administrator)
    sale = cast(Sale, SaleFactory(vendor=vendor))
    deduct_stock_for_sale(sale=sale, lines=[(product, 10)], actor=vendor)
    return sale


def _closed_generation_sale(
    product: Product, administrator: User, vendor: User
) -> Sale:
    """Return a Sale whose deduction sits in a closed control generation.

    The sanctioned setup for a sale-linked entry attempt: control opens
    through the service, the deduction rides ``deduct_stock_for_sale`` and
    the generation is then closed and reopened with a fresh physical
    count, so every argument handed to ``register_entry`` is valid and
    the permission is the only possible refusal. A Sale of 10 units
    against a reopened balance of 10 leaves the prior-generation quota
    at 10 - the state every case here judges. (The service suite's own
    helper builds the same world with a configurable deduction and
    returns the ``StockLevel`` too; the names stay distinct so one never
    means two shapes.)
    """
    activate_stock_control(product, count=20, actor=administrator)
    sale = cast(Sale, SaleFactory(vendor=vendor))
    deduct_stock_for_sale(sale=sale, lines=[(product, 10)], actor=vendor)
    deactivate_stock_control(product, actor=administrator)
    activate_stock_control(product, count=10, actor=administrator)
    return sale


@pytest.mark.django_db
class TestUsuarioGeneralIsDeniedManualInventory:
    """A Vendor (Usuario general) is refused every manual inventory call."""

    def test_activate_when_actor_is_usuario_general_should_deny(self) -> None:
        """Direct invocation with valid arguments is denied in the service."""
        product = ProductFactory()
        with pytest.raises(InventoryPermissionDeniedError) as excinfo:
            activate_stock_control(product, count=10, actor=cast(User, VendorFactory()))
        assert excinfo.value.codename == INVENTORY_CONFIGURE_CODENAME

    def test_activate_when_actor_is_usuario_general_should_write_nothing(self) -> None:
        """The refusal happens before any balance, movement or audit row."""
        product = ProductFactory()
        with pytest.raises(InventoryPermissionDeniedError):
            activate_stock_control(product, count=10, actor=cast(User, VendorFactory()))
        assert not StockLevel.objects.filter(product=product).exists()
        assert not StockMovement.objects.filter(product=product).exists()

    def test_deactivate_when_actor_is_usuario_general_should_deny(self) -> None:
        """Freezing a balance is equally out of a Vendor's reach."""
        product = ProductFactory()
        with pytest.raises(InventoryPermissionDeniedError):
            deactivate_stock_control(product, actor=cast(User, VendorFactory()))

    def test_deactivate_when_actor_is_usuario_general_should_leave_the_balance(
        self,
    ) -> None:
        """A denied deactivation cannot freeze a balance it cannot reach."""
        product = ProductFactory()
        administrator = cast(User, AdministratorFactory())
        activate_stock_control(product, count=10, actor=administrator)
        with pytest.raises(InventoryPermissionDeniedError):
            deactivate_stock_control(product, actor=cast(User, VendorFactory()))
        assert StockLevel.objects.get(product=product).is_active is True

    def test_activate_when_actor_is_none_should_deny(self) -> None:
        """A manual stock change is a human act: no actor, no operation."""
        product = ProductFactory()
        with pytest.raises(InventoryPermissionDeniedError):
            activate_stock_control(product, count=10, actor=None)

    def test_activate_when_actor_is_inactive_should_deny(self) -> None:
        """Holding the group means nothing once the account is deactivated."""
        vendor = cast(User, VendorFactory(is_active=False))
        with pytest.raises(InventoryPermissionDeniedError):
            activate_stock_control(ProductFactory(), count=10, actor=vendor)

    def test_set_minimum_when_actor_is_usuario_general_should_deny(self) -> None:
        """Configuring a threshold is ``inventory.configure``, refused here."""
        product = ProductFactory()
        activate_stock_control(
            product, count=10, actor=cast(User, AdministratorFactory())
        )
        with pytest.raises(InventoryPermissionDeniedError) as excinfo:
            set_minimum_level(product, min_level=5, actor=cast(User, VendorFactory()))
        assert excinfo.value.codename == INVENTORY_CONFIGURE_CODENAME
        assert StockLevel.objects.get(product=product).min_level == 0
        assert not AuditLog.objects.filter(
            action=AuditLog.Action.STOCK_MINIMUM_LEVEL_CHANGED, entity_id=product.pk
        ).exists()

    def test_set_minimum_when_actor_is_none_should_deny(self) -> None:
        """Configuring a threshold is a human act: no actor, no operation."""
        product = ProductFactory()
        activate_stock_control(
            product, count=10, actor=cast(User, AdministratorFactory())
        )
        with pytest.raises(InventoryPermissionDeniedError):
            set_minimum_level(product, min_level=5, actor=None)
        assert StockLevel.objects.get(product=product).min_level == 0

    def test_set_minimum_when_actor_is_inactive_should_deny(self) -> None:
        """A deactivated account keeps no inventory permission either."""
        product = ProductFactory()
        activate_stock_control(
            product, count=10, actor=cast(User, AdministratorFactory())
        )
        inactive = cast(User, VendorFactory(is_active=False))
        with pytest.raises(InventoryPermissionDeniedError):
            set_minimum_level(product, min_level=5, actor=inactive)
        assert StockLevel.objects.get(product=product).min_level == 0

    def test_register_entry_when_actor_is_usuario_general_should_deny(self) -> None:
        """An arrival is a manual write: the Vendor is refused in the service."""
        product = ProductFactory()
        activate_stock_control(
            product, count=10, actor=cast(User, AdministratorFactory())
        )
        with pytest.raises(InventoryPermissionDeniedError) as excinfo:
            register_entry(
                product,
                quantity=5,
                origin=EntryOrigin.GENERAL,
                actor=cast(User, VendorFactory()),
            )
        assert excinfo.value.codename == INVENTORY_ADJUST_CODENAME
        assert StockLevel.objects.get(product=product).quantity == 10
        assert StockMovement.objects.filter(product=product).count() == 1

    def test_register_loss_when_actor_is_usuario_general_should_deny(self) -> None:
        """A Vendor cannot move stock down either - no presentation to hide."""
        product = ProductFactory()
        activate_stock_control(
            product, count=10, actor=cast(User, AdministratorFactory())
        )
        with pytest.raises(InventoryPermissionDeniedError) as excinfo:
            register_loss(product, quantity=4, actor=cast(User, VendorFactory()))
        assert excinfo.value.codename == INVENTORY_ADJUST_CODENAME
        assert StockLevel.objects.get(product=product).quantity == 10

    def test_register_correction_when_actor_is_usuario_general_should_deny(
        self,
    ) -> None:
        """Correcting a balance is equally out of a Vendor's reach."""
        product = ProductFactory()
        activate_stock_control(
            product, count=10, actor=cast(User, AdministratorFactory())
        )
        with pytest.raises(InventoryPermissionDeniedError) as excinfo:
            register_correction(product, delta=-3, actor=cast(User, VendorFactory()))
        assert excinfo.value.codename == INVENTORY_ADJUST_CODENAME
        assert StockLevel.objects.get(product=product).quantity == 10
        assert StockMovement.objects.filter(product=product).count() == 1

    def test_record_sale_return_when_actor_is_usuario_general_should_deny(
        self,
    ) -> None:
        """Bringing merchandise back is a manual write, denied in the service.

        The setup is otherwise valid - a controlled Product a Sale really
        deducted - so the refusal is the permission, not the arguments.
        """
        product = cast(Product, ProductFactory())
        administrator = cast(User, AdministratorFactory())
        vendor = cast(User, VendorFactory())
        sale = _deducted_sale(product, administrator, vendor)
        with pytest.raises(InventoryPermissionDeniedError) as excinfo:
            record_sale_return(
                sale, product, quantity=4, actor=cast(User, VendorFactory())
            )
        assert excinfo.value.codename == INVENTORY_ADJUST_CODENAME
        assert StockLevel.objects.get(product=product).quantity == 10
        assert not StockMovement.objects.filter(
            product=product, kind=StockMovement.Kind.SALE_RETURN
        ).exists()
        assert not AuditLog.objects.filter(
            action=AuditLog.Action.STOCK_ENTRY_REGISTERED, entity_id=product.pk
        ).exists()

    def test_record_sale_return_when_actor_is_none_should_deny(self) -> None:
        """No actor, no operation: a return is always attributable to a human."""
        product = cast(Product, ProductFactory())
        administrator = cast(User, AdministratorFactory())
        vendor = cast(User, VendorFactory())
        sale = _deducted_sale(product, administrator, vendor)
        with pytest.raises(InventoryPermissionDeniedError):
            record_sale_return(sale, product, quantity=4, actor=None)
        assert StockLevel.objects.get(product=product).quantity == 10
        assert not StockMovement.objects.filter(
            product=product, kind=StockMovement.Kind.SALE_RETURN
        ).exists()

    def test_sale_linked_entry_when_actor_is_usuario_general_should_deny(
        self,
    ) -> None:
        """Re-entering merchandise for a Sale is a manual write, denied in the service.

        The setup is otherwise valid - a controlled Product a Sale really
        deducted under a closed generation, a non-empty note - so the
        refusal is the permission, not the arguments.
        """
        product = cast(Product, ProductFactory())
        administrator = cast(User, AdministratorFactory())
        vendor = cast(User, VendorFactory())
        sale = _closed_generation_sale(product, administrator, vendor)
        with pytest.raises(InventoryPermissionDeniedError) as excinfo:
            register_entry(
                product,
                quantity=4,
                origin=EntryOrigin.SALE_RETURN,
                actor=cast(User, VendorFactory()),
                note="Devolución de ruta",
                sale=sale,
            )
        assert excinfo.value.codename == INVENTORY_ADJUST_CODENAME
        assert StockLevel.objects.get(product=product).quantity == 10
        assert not StockMovement.objects.filter(
            product=product, kind=StockMovement.Kind.RECEIPT
        ).exists()
        assert not AuditLog.objects.filter(
            action=AuditLog.Action.STOCK_ENTRY_REGISTERED, entity_id=product.pk
        ).exists()

    def test_sale_linked_entry_when_actor_is_none_should_deny(self) -> None:
        """No actor, no operation: an entry is always attributable to a human."""
        product = cast(Product, ProductFactory())
        administrator = cast(User, AdministratorFactory())
        vendor = cast(User, VendorFactory())
        sale = _closed_generation_sale(product, administrator, vendor)
        with pytest.raises(InventoryPermissionDeniedError):
            register_entry(
                product,
                quantity=4,
                origin=EntryOrigin.SALE_RETURN,
                actor=None,
                note="Devolución de ruta",
                sale=sale,
            )
        assert StockLevel.objects.get(product=product).quantity == 10
        assert not StockMovement.objects.filter(
            product=product, kind=StockMovement.Kind.RECEIPT
        ).exists()

    def test_register_entry_when_actor_is_none_should_deny(self) -> None:
        """A manual stock change is a human act: no actor, no operation."""
        product = ProductFactory()
        activate_stock_control(
            product, count=10, actor=cast(User, AdministratorFactory())
        )
        with pytest.raises(InventoryPermissionDeniedError):
            register_entry(product, quantity=5, origin=EntryOrigin.GENERAL, actor=None)
        assert StockLevel.objects.get(product=product).quantity == 10

    def test_register_entry_when_actor_is_inactive_should_deny(self) -> None:
        """A deactivated account keeps no inventory permission either."""
        product = ProductFactory()
        activate_stock_control(
            product, count=10, actor=cast(User, AdministratorFactory())
        )
        vendor = cast(User, VendorFactory(is_active=False))
        with pytest.raises(InventoryPermissionDeniedError):
            register_entry(
                product, quantity=5, origin=EntryOrigin.GENERAL, actor=vendor
            )
        assert StockLevel.objects.get(product=product).quantity == 10

    def test_register_count_when_actor_is_usuario_general_should_deny(self) -> None:
        """Counting a shelf is a manual write: refused in the service itself."""
        product = ProductFactory()
        activate_stock_control(
            product, count=10, actor=cast(User, AdministratorFactory())
        )
        with pytest.raises(InventoryPermissionDeniedError) as excinfo:
            register_count(product, count=12, actor=cast(User, VendorFactory()))
        assert excinfo.value.codename == INVENTORY_ADJUST_CODENAME
        assert StockLevel.objects.get(product=product).quantity == 10
        assert StockMovement.objects.filter(product=product).count() == 1

    def test_register_count_when_actor_is_none_should_deny(self) -> None:
        """No actor, no operation: a recount is always attributable to a human."""
        product = ProductFactory()
        activate_stock_control(
            product, count=10, actor=cast(User, AdministratorFactory())
        )
        with pytest.raises(InventoryPermissionDeniedError):
            register_count(product, count=12, actor=None)
        assert StockLevel.objects.get(product=product).quantity == 10

    def test_register_batch_counts_when_actor_is_usuario_general_should_deny(
        self,
    ) -> None:
        """A whole shelf walk is refused before a single row is classified."""
        product = ProductFactory()
        activate_stock_control(
            product, count=10, actor=cast(User, AdministratorFactory())
        )
        with pytest.raises(InventoryPermissionDeniedError) as excinfo:
            register_batch_counts([(product, 12)], actor=cast(User, VendorFactory()))
        assert excinfo.value.codename == INVENTORY_ADJUST_CODENAME
        assert StockLevel.objects.get(product=product).quantity == 10
        assert StockMovement.objects.filter(product=product).count() == 1
        assert not AuditLog.objects.filter(
            action=AuditLog.Action.STOCK_ADJUSTMENT_REGISTERED,
            entity_id=product.pk,
        ).exists()

    def test_register_batch_counts_when_actor_is_none_should_deny(self) -> None:
        """The batch is a human act too: no actor, no rows classified."""
        product = ProductFactory()
        activate_stock_control(
            product, count=10, actor=cast(User, AdministratorFactory())
        )
        with pytest.raises(InventoryPermissionDeniedError):
            register_batch_counts([(product, 12)], actor=None)
        assert StockLevel.objects.get(product=product).quantity == 10
        assert StockMovement.objects.filter(product=product).count() == 1

    def test_check_consistency_when_actor_is_usuario_general_should_deny(
        self,
    ) -> None:
        """Reading the verdict is a catalogued capability, not free knowledge.

        The setup is otherwise valid - a controlled Product with a
        coherent ledger - so the refusal is the permission, not the
        arguments, and no verdict row is emitted for a denied actor.
        """
        product = ProductFactory()
        activate_stock_control(
            product, count=10, actor=cast(User, AdministratorFactory())
        )
        with pytest.raises(InventoryPermissionDeniedError) as excinfo:
            check_stock_consistency(product, actor=cast(User, VendorFactory()))
        assert excinfo.value.codename == INVENTORY_VIEW_CODENAME
        assert not AuditLog.objects.filter(
            action=AuditLog.Action.STOCK_INTEGRITY_CHECKED, entity_id=product.pk
        ).exists()

    def test_check_consistency_when_actor_is_none_should_deny(self) -> None:
        """A verdict always names who ran it: no actor, no check."""
        product = ProductFactory()
        activate_stock_control(
            product, count=10, actor=cast(User, AdministratorFactory())
        )
        with pytest.raises(InventoryPermissionDeniedError):
            check_stock_consistency(product, actor=None)
        assert not AuditLog.objects.filter(
            action=AuditLog.Action.STOCK_INTEGRITY_CHECKED, entity_id=product.pk
        ).exists()

    def test_repair_when_actor_is_usuario_general_should_deny(self) -> None:
        """Repairing a balance is a manual write: refused in the service.

        The Product really is divergent (the balance was tampered with),
        so without the permission gate the repair would succeed - the
        denial, not the state, is what leaves the balance untouched.
        """
        product = ProductFactory()
        administrator = cast(User, AdministratorFactory())
        activate_stock_control(product, count=10, actor=administrator)
        StockLevel.objects.filter(product=product).update(quantity=99)
        with pytest.raises(InventoryPermissionDeniedError) as excinfo:
            repair_stock_balance(product, actor=cast(User, VendorFactory()))
        assert excinfo.value.codename == INVENTORY_ADJUST_CODENAME
        assert StockLevel.objects.get(product=product).quantity == 99
        assert not AuditLog.objects.filter(
            action=AuditLog.Action.STOCK_ADJUSTMENT_REGISTERED, entity_id=product.pk
        ).exists()

    def test_repair_when_actor_is_none_should_deny(self) -> None:
        """A balance rewrite is always attributable to a human."""
        product = ProductFactory()
        administrator = cast(User, AdministratorFactory())
        activate_stock_control(product, count=10, actor=administrator)
        StockLevel.objects.filter(product=product).update(quantity=99)
        with pytest.raises(InventoryPermissionDeniedError):
            repair_stock_balance(product, actor=None)
        assert StockLevel.objects.get(product=product).quantity == 99


@pytest.mark.django_db
class TestAdministratorCanOperateStockControl:
    """The business Administrator (Administrador group) is the real operator."""

    def test_activate_when_actor_is_administrator_should_proceed(self) -> None:
        """A non-superuser Administrator holds inventory.configure by rule."""
        product = ProductFactory()
        level = activate_stock_control(
            product, count=10, actor=cast(User, AdministratorFactory())
        )
        assert level.is_active is True

    def test_activate_when_actor_is_superuser_should_proceed(self) -> None:
        """The technical superuser bypasses the catalog (existing contract).

        It is not a business role (ADR 0014), so business screens never
        present it; the bypass lives in ``has_permission`` and the service
        consults that single authority rather than re-deciding.
        """
        product = ProductFactory()
        level = activate_stock_control(
            product, count=10, actor=cast(User, AdminFactory())
        )
        assert level.is_active is True

    def test_set_minimum_when_actor_is_administrator_should_proceed(self) -> None:
        """A non-superuser Administrator holds inventory.configure by rule."""
        product = ProductFactory()
        administrator = cast(User, AdministratorFactory())
        activate_stock_control(product, count=10, actor=administrator)

        result = set_minimum_level(product, min_level=5, actor=administrator)

        assert result.changed is True
        assert result.level.min_level == 5


@pytest.mark.django_db
class TestAdministratorCanAdjustStock:
    """The business Administrator (Administrador group) is the real operator.

    ``inventory.adjust`` is seeded for that group by ``accounts.0007``, so
    entries, losses, corrections and sale returns are reachable without
    any second permission system (BR-033).
    """

    def test_register_entry_when_actor_is_administrator_should_proceed(self) -> None:
        """A non-superuser Administrator holds inventory.adjust by rule."""
        product = ProductFactory()
        administrator = cast(User, AdministratorFactory())
        activate_stock_control(product, count=10, actor=administrator)
        movement = register_entry(
            product, quantity=5, origin=EntryOrigin.GENERAL, actor=administrator
        )
        assert movement.delta == 5
        assert StockLevel.objects.get(product=product).quantity == 15

    def test_register_loss_when_actor_is_administrator_should_proceed(self) -> None:
        """The same operator may take merchandise out of the ledger."""
        product = ProductFactory()
        administrator = cast(User, AdministratorFactory())
        activate_stock_control(product, count=10, actor=administrator)
        movement = register_loss(product, quantity=4, actor=administrator)
        assert movement.delta == -4

    def test_register_correction_when_actor_is_administrator_should_proceed(
        self,
    ) -> None:
        """And may correct a discovered discrepancy with its physical sign."""
        product = ProductFactory()
        administrator = cast(User, AdministratorFactory())
        activate_stock_control(product, count=10, actor=administrator)
        movement = register_correction(product, delta=-3, actor=administrator)
        assert movement.delta == -3
        assert StockLevel.objects.get(product=product).quantity == 7

    def test_record_sale_return_when_actor_is_administrator_should_proceed(
        self,
    ) -> None:
        """The same operator may bring merchandise back against a Sale."""
        product = cast(Product, ProductFactory())
        administrator = cast(User, AdministratorFactory())
        vendor = cast(User, VendorFactory())
        sale = _deducted_sale(product, administrator, vendor)
        movement = record_sale_return(sale, product, quantity=4, actor=administrator)
        assert movement.delta == 4
        assert movement.sale_id == sale.pk
        assert StockLevel.objects.get(product=product).quantity == 14

    def test_sale_linked_entry_when_actor_is_administrator_should_proceed(
        self,
    ) -> None:
        """And may re-enter merchandise of a Sale from a closed generation.

        Same codename, same operator, different door: the movement is a
        ``receipt`` of the generation in force that keeps the Sale as its
        commercial origin (FR-041), never a ``sale_return``.
        """
        product = cast(Product, ProductFactory())
        administrator = cast(User, AdministratorFactory())
        vendor = cast(User, VendorFactory())
        sale = _closed_generation_sale(product, administrator, vendor)
        movement = register_entry(
            product,
            quantity=4,
            origin=EntryOrigin.SALE_RETURN,
            actor=administrator,
            note="Devolución de ruta",
            sale=sale,
        )
        assert movement.kind == StockMovement.Kind.RECEIPT
        assert movement.delta == 4
        assert movement.sale_id == sale.pk
        assert StockLevel.objects.get(product=product).quantity == 14

    def test_register_count_when_actor_is_administrator_should_proceed(self) -> None:
        """The same operator may recount a Product (FR-039, individual form)."""
        product = ProductFactory()
        administrator = cast(User, AdministratorFactory())
        activate_stock_control(product, count=10, actor=administrator)

        result = register_count(product, count=13, actor=administrator)

        assert result.outcome == CountOutcome.APPLIED
        assert StockLevel.objects.get(product=product).quantity == 13

    def test_register_batch_counts_when_actor_is_administrator_should_proceed(
        self,
    ) -> None:
        """And may recount a whole shelf in one operation (FR-039, batch form)."""
        product = ProductFactory()
        other = ProductFactory()
        administrator = cast(User, AdministratorFactory())
        activate_stock_control(product, count=10, actor=administrator)
        activate_stock_control(other, count=20, actor=administrator)

        result = register_batch_counts(
            [(product, 13), (other, 18)], actor=administrator
        )

        assert [row.outcome for row in result.rows] == [
            CountOutcome.APPLIED,
            CountOutcome.APPLIED,
        ]
        assert StockLevel.objects.get(product=product).quantity == 13
        assert StockLevel.objects.get(product=other).quantity == 18


@pytest.mark.django_db
class TestAdministratorCanCheckAndRepairStock:
    """The consistency door (ticket 08) is reachable by the Administrator.

    ``inventory.view`` - seeded for ``Administrador`` by ``accounts.0007``,
    and until this ticket the only catalog codename with no consuming
    service - is what the check requires; the repair rides
    ``inventory.adjust`` with the other manual writes (BR-033).
    """

    def test_check_consistency_when_actor_is_administrator_should_proceed(
        self,
    ) -> None:
        """A non-superuser Administrator holds inventory.view by rule."""
        product = ProductFactory()
        administrator = cast(User, AdministratorFactory())
        activate_stock_control(product, count=10, actor=administrator)

        result = check_stock_consistency(product, actor=administrator)

        assert result.verdict == ConsistencyVerdict.CONSISTENT

    def test_repair_when_actor_is_administrator_should_proceed(self) -> None:
        """And may recompute a divergent balance from the ledger."""
        product = ProductFactory()
        administrator = cast(User, AdministratorFactory())
        activate_stock_control(product, count=10, actor=administrator)
        StockLevel.objects.filter(product=product).update(quantity=99)

        level = repair_stock_balance(product, actor=administrator)

        assert level.quantity == 10
        assert AuditLog.objects.filter(
            action=AuditLog.Action.STOCK_ADJUSTMENT_REGISTERED,
            entity_id=product.pk,
            user_id=administrator.pk,
        ).exists()
