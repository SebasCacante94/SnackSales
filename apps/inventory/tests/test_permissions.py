"""Authorization tests for the manual inventory services (tickets 01-02).

Manual stock writes are Administrator-only through the ``inventory.*``
catalog codenames (ADR 0016, BR-033), enforced **in the service layer**:
every case here invokes the service directly with otherwise valid
arguments - no presentation exists to hide behind - and the denial must
happen before any row is written. The control lifecycle requires
``inventory.configure``; entries, losses and corrections require
``inventory.adjust``. Catalog seeding itself is a separate suite
(``apps/accounts/tests/test_permission_catalog_seeding.py``); this module
only proves effective authorization at the service seam.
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
from apps.inventory.exceptions import InventoryPermissionDeniedError
from apps.inventory.models import EntryOrigin, StockLevel, StockMovement
from apps.inventory.services import (
    INVENTORY_ADJUST_CODENAME,
    INVENTORY_CONFIGURE_CODENAME,
    activate_stock_control,
    deactivate_stock_control,
    register_correction,
    register_entry,
    register_loss,
)
from apps.products.tests.factories import ProductFactory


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


@pytest.mark.django_db
class TestAdministratorCanAdjustStock:
    """The business Administrator (Administrador group) is the real operator.

    ``inventory.adjust`` is seeded for that group by ``accounts.0007``, so
    entries, losses and corrections are reachable without any second
    permission system (BR-033).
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
