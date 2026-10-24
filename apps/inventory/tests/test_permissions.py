"""Authorization tests for the manual inventory services (ticket 01).

Manual stock writes are Administrator-only through the ``inventory.*``
catalog codenames (ADR 0016, BR-033), enforced **in the service layer**:
every case here invokes the service directly with otherwise valid
arguments - no presentation exists to hide behind - and the denial must
happen before any row is written. Catalog seeding itself is a separate
suite (``apps/accounts/tests/test_permission_catalog_seeding.py``);
this module only proves effective authorization at the service seam.
"""

from __future__ import annotations

from typing import cast

import pytest

from apps.accounts.models import User
from apps.accounts.tests.factories import AdministratorFactory, VendorFactory
from apps.inventory.exceptions import InventoryPermissionDeniedError
from apps.inventory.models import StockLevel, StockMovement
from apps.inventory.services import activate_stock_control, deactivate_stock_control
from apps.products.tests.factories import ProductFactory

INVENTORY_CONFIGURE_CODENAME = "inventory.configure"


@pytest.mark.django_db
class TestUsuarioGeneralIsDeniedManualInventory:
    """A Vendor (Usuario general) is refused every manual inventory call."""

    def test_activate_when_actor_is_usuario_general_should_deny(self) -> None:
        """Direct invocation with valid arguments is denied in the service."""
        product = ProductFactory()
        with pytest.raises(InventoryPermissionDeniedError) as excinfo:
            activate_stock_control(product, count=10, actor=cast(User, VendorFactory()))
        assert excinfo.value.codename == INVENTORY_CONFIGURE_CODENAME

    def test_activate_denial_should_write_nothing(self) -> None:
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

    def test_deactivate_denial_should_leave_an_active_balance_untouched(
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
        from apps.accounts.tests.factories import AdminFactory

        product = ProductFactory()
        level = activate_stock_control(
            product, count=10, actor=cast(User, AdminFactory())
        )
        assert level.is_active is True
