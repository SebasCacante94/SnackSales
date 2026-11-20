"""Tests for the sales modification and cancellation services.

``modify_sale`` applies a target state to an existing Sale in place
(ADR 0005): existing SaleItems keep their frozen ``unit_price`` and may have
their quantity changed (BR-005), lines the Vendor no longer wants are
removed, new lines are priced at modification time with the current
resolution rules, and the status moves to ``modified`` only on a genuine
change. ``cancel_sale`` is a status-only, idempotent transition that requires
a reason and leaves items and Receipt untouched.

Both enforce, in the service layer rather than in the UI, that the actor
effectively holds the catalog codename for the operation (``sales.update`` /
``sales.cancel``) and that a Vendor may only act on their own Sales unless
they hold Administrator powers (BR-007 / FR-021). ``modify_sale`` also
carries an optimistic-concurrency check: a submission made against a
``version`` that has moved on is rejected instead of overwriting the other
edit.

Stock follows the physical truth of both moves (ADR 0016 / ADR 0021): a
modification adjusts every touched line with the sign of its change inside
the edit's own transaction, and a cancellation restitutes the Sale's
current-generation pending as one positive ``sale_cancellation`` movement
per Product - the same result as removing every line would produce.
"""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from threading import Barrier, Thread
from unittest.mock import patch

import pytest
from django.db import connections
from django.utils import timezone

from apps.accounts.permissions import sync_permission_catalog
from apps.accounts.tests.factories import (
    AdminFactory,
    AdministratorFactory,
    UserFactory,
    VendorFactory,
)
from apps.audit.models import AuditLog
from apps.customers.services import deactivate_client
from apps.customers.tests.factories import ClientFactory
from apps.inventory.exceptions import InsufficientStockError
from apps.inventory.models import StockLevel, StockMovement
from apps.inventory.services import (
    activate_stock_control,
    deactivate_stock_control,
    pending_deduction,
    record_sale_return,
    sale_linked_entry_quota,
)
from apps.pricing.exceptions import UnresolvablePriceError
from apps.pricing.models import PriceList, PriceListItem
from apps.pricing.services import (
    add_pricelist_item,
    create_pricelist,
    remove_pricelist_item,
    update_pricelist_item,
)
from apps.products.services import deactivate_product
from apps.products.tests.factories import ProductFactory
from apps.sales.exceptions import (
    CannotModifyCancelledSaleError,
    EmptySaleItemsError,
    InactiveClientForModificationError,
    InactiveProductForSaleError,
    InvalidCancellationReasonError,
    ProductAlreadyInSaleError,
    QuantityAboveMaximumError,
    SaleNotOwnedByVendorError,
    SaleOperationNotPermittedError,
    SaleVersionConflictError,
    UnresolvablePriceForIncreaseError,
)
from apps.sales.models import (
    MAX_ITEM_QUANTITY,
    Receipt,
    ReceiptSequence,
    Sale,
    SaleItem,
)
from apps.sales.services import (
    cancel_sale,
    modify_sale,
    register_sale,
)
from apps.sales.tests.sale_setup import register_sale_with_lines


def _default_pricelist() -> PriceList:
    """Return the default PriceList seeded by the bootstrap migration."""
    return PriceList.objects.get(is_default=True)


def _backdate_updated_at(sale: Sale) -> datetime:
    """Move the stored ``updated_at`` a day back so a later touch is visible.

    Registration already stamps ``updated_at`` and the test runs in
    microseconds, so comparing two ``now`` values would not tell a real
    update from a coincidence. Backdating gives the assertion a bound the
    service has to cross only when it actually writes the row.
    """
    moment = timezone.now() - timedelta(days=1)
    Sale.objects.filter(pk=sale.pk).update(updated_at=moment)
    sale.refresh_from_db()
    return moment


@pytest.mark.django_db
class TestIsAdministrator:
    """Obsolete helper removed."""


@pytest.mark.django_db
class TestCancelSale:
    """Cancellation is a status-only, idempotent, ownership-checked move."""

    def test_cancel_should_set_status_to_cancelled(self) -> None:
        """An active Sale becomes cancelled after the owning Vendor cancels it."""
        vendor = VendorFactory()
        client = ClientFactory()
        product = ProductFactory()
        sale = register_sale_with_lines(
            actor=vendor, client=client, lines=[(product, 1, 1500)]
        )
        assert sale.status == Sale.Status.ACTIVE

        cancel_sale(
            sale=sale, actor=vendor, reason=Sale.CancellationReason.VENTA_DUPLICADA
        )

        assert sale.status == Sale.Status.CANCELLED

    def test_cancel_should_be_idempotent_when_already_cancelled(self) -> None:
        """Cancelling an already-cancelled Sale is a no-op, never an error."""
        vendor = VendorFactory()
        client = ClientFactory()
        product = ProductFactory()
        sale = register_sale_with_lines(
            actor=vendor, client=client, lines=[(product, 1, 1500)]
        )
        cancel_sale(
            sale=sale, actor=vendor, reason=Sale.CancellationReason.VENTA_DUPLICADA
        )

        again = cancel_sale(
            sale=sale, actor=vendor, reason=Sale.CancellationReason.VENTA_DUPLICADA
        )

        assert again.status == Sale.Status.CANCELLED

    def test_cancel_should_reject_when_vendor_is_not_owner(self) -> None:
        """Another Vendor cannot cancel a Sale they did not register (BR-007)."""
        vendor = VendorFactory()
        other_vendor = VendorFactory()
        client = ClientFactory()
        product = ProductFactory()
        sale = register_sale_with_lines(
            actor=vendor, client=client, lines=[(product, 1, 1500)]
        )

        with pytest.raises(SaleNotOwnedByVendorError):
            cancel_sale(
                sale=sale,
                actor=other_vendor,
                reason=Sale.CancellationReason.VENTA_DUPLICADA,
            )

        assert Sale.objects.get(pk=sale.pk).status == Sale.Status.ACTIVE

    def test_cancel_should_allow_administrator_to_cancel_any_sale(self) -> None:
        """A superuser Administrator may cancel any Vendor's Sale (FR-021)."""
        vendor = VendorFactory()
        admin = AdminFactory()
        client = ClientFactory()
        product = ProductFactory()
        sale = register_sale_with_lines(
            actor=vendor, client=client, lines=[(product, 1, 1500)]
        )

        cancel_sale(
            sale=sale, actor=admin, reason=Sale.CancellationReason.VENTA_DUPLICADA
        )

        assert sale.status == Sale.Status.CANCELLED

    def test_cancel_should_allow_group_administrator_to_cancel_any_sale(
        self,
    ) -> None:
        """A non-superuser member of the Administrador group may cancel any Sale."""
        vendor = VendorFactory()
        admin = AdministratorFactory()
        client = ClientFactory()
        product = ProductFactory()
        sale = register_sale_with_lines(
            actor=vendor, client=client, lines=[(product, 1, 1500)]
        )

        cancel_sale(
            sale=sale, actor=admin, reason=Sale.CancellationReason.VENTA_DUPLICADA
        )

        assert sale.status == Sale.Status.CANCELLED

    def test_cancel_should_not_touch_sale_items_or_receipt(self) -> None:
        """Cancellation keeps the items (frozen prices) and the Receipt."""
        vendor = VendorFactory()
        client = ClientFactory()
        product = ProductFactory()
        sale = register_sale_with_lines(
            actor=vendor, client=client, lines=[(product, 2, 1500)]
        )
        item = SaleItem.objects.get(sale=sale, product=product)
        receipt = Receipt.objects.get(sale=sale)

        cancel_sale(
            sale=sale, actor=vendor, reason=Sale.CancellationReason.VENTA_DUPLICADA
        )

        item.refresh_from_db()
        receipt.refresh_from_db()
        assert item.quantity == 2
        assert item.unit_price == 1500
        assert Receipt.objects.filter(sale=sale).exists()

    def test_cancel_should_set_status_to_cancelled_for_modified_sale(self) -> None:
        """A modified Sale can be cancelled and becomes read-only."""
        vendor = VendorFactory()
        client = ClientFactory()
        product = ProductFactory()
        sale = register_sale_with_lines(
            actor=vendor, client=client, lines=[(product, 2, 1500)]
        )
        item = SaleItem.objects.get(sale=sale, product=product)
        modify_sale(
            sale=sale,
            actor=vendor,
            items=[{"item": item, "product": None, "quantity": 3}],
        )
        sale.refresh_from_db()
        assert sale.status == Sale.Status.MODIFIED

        cancel_sale(
            sale=sale, actor=vendor, reason=Sale.CancellationReason.VENTA_DUPLICADA
        )

        assert sale.status == Sale.Status.CANCELLED
        assert SaleItem.objects.filter(sale=sale).count() == 1


@pytest.mark.django_db
class TestModifySaleOwnership:
    """Modification is restricted to the registering Vendor or an Administrator."""

    def test_modify_should_reject_when_vendor_is_not_owner(self) -> None:
        """Another Vendor cannot modify a Sale they did not register (BR-007)."""
        vendor = VendorFactory()
        other_vendor = VendorFactory()
        client = ClientFactory()
        product = ProductFactory()
        sale = register_sale_with_lines(
            actor=vendor, client=client, lines=[(product, 2, 1500)]
        )
        item = SaleItem.objects.get(sale=sale, product=product)

        with pytest.raises(SaleNotOwnedByVendorError):
            modify_sale(
                sale=sale,
                actor=other_vendor,
                items=[{"item": item, "product": None, "quantity": 3}],
            )

        assert Sale.objects.get(pk=sale.pk).status == Sale.Status.ACTIVE

    def test_modify_should_allow_administrator_to_modify_any_sale(self) -> None:
        """A superuser Administrator may modify any Vendor's Sale (FR-021)."""
        vendor = VendorFactory()
        admin = AdminFactory()
        client = ClientFactory()
        product = ProductFactory()
        sale = register_sale_with_lines(
            actor=vendor, client=client, lines=[(product, 2, 1500)]
        )
        item = SaleItem.objects.get(sale=sale, product=product)

        sale = modify_sale(
            sale=sale,
            actor=admin,
            items=[{"item": item, "product": None, "quantity": 3}],
        )

        assert sale.status == Sale.Status.MODIFIED
        assert sale.total == 4500


@pytest.mark.django_db
class TestModifySaleLifecycle:
    """Modification edits quantities, adds lines, and moves the status."""

    def test_modify_should_set_status_to_modified_when_quantity_changes(
        self,
    ) -> None:
        """Changing a quantity recomputes the total and sets status to modified."""
        vendor = VendorFactory()
        client = ClientFactory()
        product1 = ProductFactory()
        product2 = ProductFactory()
        sale = register_sale_with_lines(
            actor=vendor,
            client=client,
            lines=[(product1, 2, 1500), (product2, 1, 2000)],
        )
        item1 = SaleItem.objects.get(sale=sale, product=product1)
        item2 = SaleItem.objects.get(sale=sale, product=product2)
        assert sale.total == 5000

        sale = modify_sale(
            sale=sale,
            actor=vendor,
            items=[
                {"item": item1, "product": None, "quantity": 3},
                {"item": item2, "product": None, "quantity": 1},
            ],
        )

        assert sale.status == Sale.Status.MODIFIED
        assert sale.total == 6500

    def test_modify_should_not_change_status_when_nothing_changed(self) -> None:
        """Submitting the identical state leaves status and total untouched."""
        vendor = VendorFactory()
        client = ClientFactory()
        product1 = ProductFactory()
        sale = register_sale_with_lines(
            actor=vendor, client=client, lines=[(product1, 2, 1500)]
        )
        item1 = SaleItem.objects.get(sale=sale, product=product1)

        sale = modify_sale(
            sale=sale,
            actor=vendor,
            items=[{"item": item1, "product": None, "quantity": 2}],
        )

        assert sale.status == Sale.Status.ACTIVE
        assert sale.total == 3000

    def test_modify_should_freeze_original_unit_price(self) -> None:
        """Edited lines keep their frozen registration price (BR-005)."""
        vendor = VendorFactory()
        client = ClientFactory()
        product = ProductFactory()
        sale = register_sale_with_lines(
            actor=vendor, client=client, lines=[(product, 2, 1500)]
        )
        item = SaleItem.objects.get(sale=sale, product=product)

        modify_sale(
            sale=sale,
            actor=vendor,
            items=[{"item": item, "product": None, "quantity": 5}],
        )

        updated = SaleItem.objects.get(sale=sale, product=product)
        assert updated.quantity == 5
        assert updated.unit_price == 1500
        assert updated.subtotal == 7500

    def test_modify_should_add_new_product_with_current_price(self) -> None:
        """A new line is priced at modification time and the total recomputes."""
        vendor = VendorFactory()
        client = ClientFactory()
        product1 = ProductFactory()
        product2 = ProductFactory()
        sale = register_sale_with_lines(
            actor=vendor, client=client, lines=[(product1, 2, 1500)]
        )
        item1 = SaleItem.objects.get(sale=sale, product=product1)
        add_pricelist_item(client.price_list, product2, 2000)

        sale = modify_sale(
            sale=sale,
            actor=vendor,
            items=[
                {"item": item1, "product": None, "quantity": 2},
                {"item": None, "product": product2, "quantity": 1},
            ],
        )

        assert sale.status == Sale.Status.MODIFIED
        assert sale.total == 5000
        new_item = SaleItem.objects.get(sale=sale, product=product2)
        assert new_item.quantity == 1
        assert new_item.unit_price == 2000

    def test_modify_should_reject_adding_inactive_product(self) -> None:
        """A deactivated Product cannot be newly added to a Sale."""
        vendor = VendorFactory()
        client = ClientFactory()
        product1 = ProductFactory()
        product2 = ProductFactory()
        sale = register_sale_with_lines(
            actor=vendor, client=client, lines=[(product1, 2, 1500)]
        )
        item1 = SaleItem.objects.get(sale=sale, product=product1)
        add_pricelist_item(client.price_list, product2, 2000)
        deactivate_product(product2)

        with pytest.raises(InactiveProductForSaleError):
            modify_sale(
                sale=sale,
                actor=vendor,
                items=[
                    {"item": item1, "product": None, "quantity": 2},
                    {"item": None, "product": product2, "quantity": 1},
                ],
            )

        assert Sale.objects.get(pk=sale.pk).status == Sale.Status.ACTIVE

    def test_modify_should_keep_inactive_product_already_in_sale_editable(
        self,
    ) -> None:
        """A deactivated Product already on the Sale can still be reduced.

        The inactive-product rule restricts *new* volume of a product that is
        no longer offered: increasing its line would be selling more of
        something the business retired. Reducing an existing line, or
        removing it, is cleanup of an existing commitment, so it is allowed.
        """
        vendor = VendorFactory()
        client = ClientFactory()
        product = ProductFactory()
        sale = register_sale_with_lines(
            actor=vendor, client=client, lines=[(product, 2, 1500)]
        )
        item = SaleItem.objects.get(sale=sale, product=product)
        deactivate_product(product)

        sale = modify_sale(
            sale=sale,
            actor=vendor,
            items=[{"item": item, "product": None, "quantity": 1}],
        )

        assert sale.status == Sale.Status.MODIFIED
        assert sale.total == 1500
        updated = SaleItem.objects.get(sale=sale, product=product)
        assert updated.quantity == 1
        assert updated.unit_price == 1500

    def test_modify_should_reject_increasing_inactive_product_already_in_sale(
        self,
    ) -> None:
        """Increasing the line of a deactivated Product is refused (no new sales)."""
        vendor = VendorFactory()
        client = ClientFactory()
        product = ProductFactory()
        sale = register_sale_with_lines(
            actor=vendor, client=client, lines=[(product, 2, 1500)]
        )
        item = SaleItem.objects.get(sale=sale, product=product)
        deactivate_product(product)

        with pytest.raises(InactiveProductForSaleError):
            modify_sale(
                sale=sale,
                actor=vendor,
                items=[{"item": item, "product": None, "quantity": 4}],
            )

        assert SaleItem.objects.get(sale=sale, product=product).quantity == 2
        assert Sale.objects.get(pk=sale.pk).status == Sale.Status.ACTIVE

    def test_modify_should_remove_inactive_product_line(self) -> None:
        """A deactivated Product's line can be dropped entirely from the Sale."""
        vendor = VendorFactory()
        client = ClientFactory()
        product1 = ProductFactory()
        product2 = ProductFactory()
        sale = register_sale_with_lines(
            actor=vendor,
            client=client,
            lines=[(product1, 2, 1500), (product2, 1, 2000)],
        )
        item1 = SaleItem.objects.get(sale=sale, product=product1)
        deactivate_product(product2)

        sale = modify_sale(
            sale=sale,
            actor=vendor,
            items=[{"item": item1, "product": None, "quantity": 2}],
        )

        assert sale.total == 3000
        assert not SaleItem.objects.filter(sale=sale, product=product2).exists()

    def test_modify_should_reject_adding_product_already_in_sale(self) -> None:
        """A Product already on the Sale cannot be added as a new line."""
        vendor = VendorFactory()
        client = ClientFactory()
        product = ProductFactory()
        sale = register_sale_with_lines(
            actor=vendor, client=client, lines=[(product, 2, 1500)]
        )
        item = SaleItem.objects.get(sale=sale, product=product)

        with pytest.raises(ProductAlreadyInSaleError):
            modify_sale(
                sale=sale,
                actor=vendor,
                items=[
                    {"item": item, "product": None, "quantity": 2},
                    {"item": None, "product": product, "quantity": 1},
                ],
            )

        assert Sale.objects.get(pk=sale.pk).status == Sale.Status.ACTIVE

    def test_modify_should_remove_line_when_omitted_from_target(self) -> None:
        """A line dropped from the target state is deleted and the total recomputes."""
        vendor = VendorFactory()
        client = ClientFactory()
        product1 = ProductFactory()
        product2 = ProductFactory()
        sale = register_sale_with_lines(
            actor=vendor,
            client=client,
            lines=[(product1, 2, 1500), (product2, 1, 2000)],
        )
        item1 = SaleItem.objects.get(sale=sale, product=product1)

        sale = modify_sale(
            sale=sale,
            actor=vendor,
            items=[{"item": item1, "product": None, "quantity": 2}],
        )

        assert sale.status == Sale.Status.MODIFIED
        assert sale.total == 3000
        assert not SaleItem.objects.filter(sale=sale, product=product2).exists()
        assert SaleItem.objects.filter(sale=sale, product=product1).exists()

    def test_modify_should_reject_when_target_has_no_lines(self) -> None:
        """A Sale with no lines has no economic meaning, so the target is rejected."""
        vendor = VendorFactory()
        client = ClientFactory()
        product = ProductFactory()
        sale = register_sale_with_lines(
            actor=vendor, client=client, lines=[(product, 2, 1500)]
        )

        with pytest.raises(EmptySaleItemsError):
            modify_sale(sale=sale, actor=vendor, items=[])

        assert SaleItem.objects.get(sale=sale, product=product).quantity == 2
        assert sale.status == Sale.Status.ACTIVE

    def test_modify_should_reject_cancelled_sale(self) -> None:
        """A cancelled Sale is read-only and cannot be modified."""
        vendor = VendorFactory()
        client = ClientFactory()
        product = ProductFactory()
        sale = register_sale_with_lines(
            actor=vendor, client=client, lines=[(product, 2, 1500)]
        )
        item = SaleItem.objects.get(sale=sale, product=product)
        cancel_sale(
            sale=sale, actor=vendor, reason=Sale.CancellationReason.VENTA_DUPLICADA
        )

        with pytest.raises(CannotModifyCancelledSaleError):
            modify_sale(
                sale=sale,
                actor=vendor,
                items=[{"item": item, "product": None, "quantity": 3}],
            )


@pytest.mark.django_db
class TestModifySaleNoOp:
    """Submitting the current state leaves the Sale untouched."""

    def test_modify_noop_should_return_refreshed_sale_with_unchanged_status(
        self,
    ) -> None:
        """An unchanged target returns the Sale with ACTIVE status and total."""
        vendor = VendorFactory()
        client = ClientFactory()
        product = ProductFactory()
        sale = register_sale_with_lines(
            actor=vendor, client=client, lines=[(product, 2, 1500)]
        )
        item = SaleItem.objects.get(sale=sale, product=product)

        result = modify_sale(
            sale=sale,
            actor=vendor,
            items=[{"item": item, "product": None, "quantity": 2}],
        )

        assert result.status == Sale.Status.ACTIVE
        assert result.total == 3000
        assert SaleItem.objects.get(sale=sale, product=product).quantity == 2


@pytest.mark.django_db
class TestModifySaleAtomicity:
    """The recomputed total always equals the sum of its line subtotals."""

    def test_modify_should_recompute_total_correctly(self) -> None:
        """After a modification, total equals unit_price * quantity per line."""
        vendor = VendorFactory()
        client = ClientFactory()
        product1 = ProductFactory()
        product2 = ProductFactory()
        sale = register_sale_with_lines(
            actor=vendor,
            client=client,
            lines=[(product1, 2, 1500), (product2, 1, 2000)],
        )
        item1 = SaleItem.objects.get(sale=sale, product=product1)
        item2 = SaleItem.objects.get(sale=sale, product=product2)

        sale = modify_sale(
            sale=sale,
            actor=vendor,
            items=[
                {"item": item1, "product": None, "quantity": 3},
                {"item": item2, "product": None, "quantity": 2},
            ],
        )

        assert sale.total == 8500
        refreshed = Sale.objects.get(pk=sale.pk)
        computed = sum(
            (item.unit_price * item.quantity for item in refreshed.items.all()),
            0,
        )
        assert refreshed.total == computed
        assert refreshed.total == 8500

    def test_modify_should_rollback_on_failure_mid_modification(self) -> None:
        """A failure after partial writes rolls back everything inside the atomic block.

        Scenario: modify Product A's quantity (saved), then add Product C
        (inactive) which raises InactiveProductForSaleError. The atomic block
        must roll back Product A's quantity change too — no partial state.
        """
        vendor = VendorFactory()
        client = ClientFactory()
        product_a = ProductFactory()
        product_c = ProductFactory(is_active=False)
        sale = register_sale_with_lines(
            actor=vendor,
            client=client,
            lines=[(product_a, 2, 1500)],
        )
        item_a = SaleItem.objects.get(sale=sale, product=product_a)
        add_pricelist_item(client.price_list, product_c, 500)

        with pytest.raises(InactiveProductForSaleError):
            modify_sale(
                sale=sale,
                actor=vendor,
                items=[
                    {"item": item_a, "product": None, "quantity": 5},
                    {"item": None, "product": product_c, "quantity": 1},
                ],
            )

        item_a.refresh_from_db()
        assert item_a.quantity == 2
        assert item_a.subtotal == 3000
        sale.refresh_from_db()
        assert sale.total == 3000
        assert sale.status == Sale.Status.ACTIVE
        assert not SaleItem.objects.filter(sale=sale, product=product_c).exists()


@pytest.mark.django_db
class TestModifySalePriceResolution:
    """New lines resolve their price through the current rules (BR-004/BR-006)."""

    def test_modify_should_resolve_new_product_price_from_client_list(
        self,
    ) -> None:
        """The Client's assigned list wins over the default for new lines."""
        vendor = VendorFactory()
        client_list = create_pricelist(name="Lista del Cliente")
        client = ClientFactory(price_list=client_list)
        product1 = ProductFactory()
        product2 = ProductFactory()
        add_pricelist_item(client_list, product2, 2000)
        add_pricelist_item(_default_pricelist(), product2, 2500)
        sale = register_sale_with_lines(
            actor=vendor, client=client, lines=[(product1, 2, 1500)]
        )
        item1 = SaleItem.objects.get(sale=sale, product=product1)

        modify_sale(
            sale=sale,
            actor=vendor,
            items=[
                {"item": item1, "product": None, "quantity": 2},
                {"item": None, "product": product2, "quantity": 1},
            ],
        )

        new_item = SaleItem.objects.get(sale=sale, product=product2)
        assert new_item.unit_price == 2000
        assert sale.total == 5000

    def test_modify_should_reject_when_new_product_has_no_price(self) -> None:
        """A Product without a resolvable price cannot be added (BR-006)."""
        vendor = VendorFactory()
        client = ClientFactory()
        product1 = ProductFactory()
        product3 = ProductFactory()
        sale = register_sale_with_lines(
            actor=vendor, client=client, lines=[(product1, 2, 1500)]
        )
        item1 = SaleItem.objects.get(sale=sale, product=product1)

        with pytest.raises(UnresolvablePriceError):
            modify_sale(
                sale=sale,
                actor=vendor,
                items=[
                    {"item": item1, "product": None, "quantity": 2},
                    {"item": None, "product": product3, "quantity": 1},
                ],
            )

        assert not SaleItem.objects.filter(sale=sale, product=product3).exists()

    def test_modify_should_freeze_original_price_when_current_price_differs(
        self,
    ) -> None:
        """BR-005 explicit: existing line keeps registration price even if
        the Product's current price changed; a newly added line uses the
        current price via resolve_price().

        Scenario:
        - Product A registered at 1000, then its current price rises to 1500.
        - Product B has a current price of 2000.
        - Modify the sale: increase Product A's quantity, add Product B.
        - Product A's unit_price must stay 1000; Product B must use 2000.
        """
        vendor = VendorFactory()
        client = ClientFactory()
        product_a = ProductFactory(name="Papas Clásicas")
        product_b = ProductFactory(name="Papas BBQ")

        sale = register_sale_with_lines(
            actor=vendor,
            client=client,
            lines=[(product_a, 2, 1000)],
        )
        item_a = SaleItem.objects.get(sale=sale, product=product_a)

        # Product A's price rises AFTER the sale was registered.
        existing_price_item = PriceListItem.objects.get(
            price_list=client.price_list, product=product_a
        )
        update_pricelist_item(existing_price_item, product=product_a, price=1500)
        add_pricelist_item(client.price_list, product_b, 2000)

        sale = modify_sale(
            sale=sale,
            actor=vendor,
            items=[
                {"item": item_a, "product": None, "quantity": 4},
                {"item": None, "product": product_b, "quantity": 1},
            ],
        )

        assert sale.status == Sale.Status.MODIFIED
        updated_a = SaleItem.objects.get(sale=sale, product=product_a)
        new_b = SaleItem.objects.get(sale=sale, product=product_b)
        assert updated_a.unit_price == 1000, "Existing line frozen"
        assert updated_a.quantity == 4
        assert updated_a.subtotal == 4000
        assert new_b.unit_price == 2000, "New line uses current price"
        assert new_b.quantity == 1
        assert new_b.subtotal == 2000
        assert sale.total == 6000


@pytest.mark.django_db
class TestModifyCorrectionVersusNewUnits:
    """BR-024: corrections are always allowed; added units are not.

    Keeping, reducing or removing an existing line is a correction. Growing
    a line or adding a Product is a new-unit operation and requires an active
    Product, a current price and an active Client. An increased line keeps
    its frozen price for every unit; the current price only permits the
    increase. An inactive Client rejects the whole target as soon as it adds
    units, even when corrections travel with it, and no rejection leaves the
    Sale, its audit trail, its version or the stock touched.
    """

    def test_modify_when_increasing_active_priced_line_should_keep_frozen_price(
        self,
    ) -> None:
        """The acceptance case: 5 units at 1000 grown to 7 keep all at 1000."""
        vendor = VendorFactory()
        client = ClientFactory()
        product = ProductFactory(name="Papas Clásicas")
        sale = register_sale_with_lines(
            actor=vendor, client=client, lines=[(product, 5, 1000)]
        )
        item = SaleItem.objects.get(sale=sale, product=product)
        price_item = PriceListItem.objects.get(
            price_list=client.price_list, product=product
        )
        update_pricelist_item(price_item, product=product, price=1200)

        sale = modify_sale(
            sale=sale,
            actor=vendor,
            items=[{"item": item, "product": None, "quantity": 7}],
        )

        updated = SaleItem.objects.get(sale=sale, product=product)
        assert updated.quantity == 7
        assert updated.unit_price == 1000
        assert updated.subtotal == 7000
        assert sale.total == 7000
        assert SaleItem.objects.filter(sale=sale).count() == 1

    def test_modify_when_increasing_line_without_current_price_should_reject_whole(
        self,
    ) -> None:
        """An unpriced line cannot grow and the rejection writes nothing."""
        admin = AdministratorFactory()
        vendor = VendorFactory()
        client = ClientFactory()
        product = ProductFactory(name="Papas Limón")
        level = activate_stock_control(product, count=10, actor=admin)
        sale = register_sale_with_lines(
            actor=vendor, client=client, lines=[(product, 2, 1500)]
        )
        level.refresh_from_db()
        assert level.quantity == 8
        item = SaleItem.objects.get(sale=sale, product=product)
        remove_pricelist_item(
            PriceListItem.objects.get(price_list=client.price_list, product=product)
        )
        audit_before = AuditLog.objects.filter(entity_id=sale.pk).count()

        with pytest.raises(UnresolvablePriceForIncreaseError):
            modify_sale(
                sale=sale,
                actor=vendor,
                items=[{"item": item, "product": None, "quantity": 4}],
            )

        stored = Sale.objects.get(pk=sale.pk)
        assert stored.status == Sale.Status.ACTIVE
        assert stored.version == 1
        assert stored.total == 3000
        assert SaleItem.objects.get(pk=item.pk).quantity == 2
        assert AuditLog.objects.filter(entity_id=sale.pk).count() == audit_before
        assert not AuditLog.objects.filter(
            action=AuditLog.Action.SALE_MODIFIED, entity_id=sale.pk
        ).exists()
        level.refresh_from_db()
        assert level.quantity == 8
        assert not StockMovement.objects.filter(
            product=product, kind=StockMovement.Kind.SALE_MODIFICATION
        ).exists()

    def test_modify_when_keeping_unpriced_line_should_be_allowed(self) -> None:
        """A correction with no change remains a valid target without a price."""
        vendor = VendorFactory()
        client = ClientFactory()
        product = ProductFactory(name="Papas Limón")
        sale = register_sale_with_lines(
            actor=vendor, client=client, lines=[(product, 2, 1500)]
        )
        item = SaleItem.objects.get(sale=sale, product=product)
        remove_pricelist_item(
            PriceListItem.objects.get(price_list=client.price_list, product=product)
        )

        result = modify_sale(
            sale=sale,
            actor=vendor,
            items=[{"item": item, "product": None, "quantity": 2}],
        )

        assert result.status == Sale.Status.ACTIVE
        assert SaleItem.objects.get(pk=item.pk).unit_price == 1500
        assert not AuditLog.objects.filter(
            action=AuditLog.Action.SALE_MODIFIED, entity_id=sale.pk
        ).exists()

    def test_modify_when_reducing_unpriced_line_should_restock_with_control(
        self,
    ) -> None:
        """Reducing an unpriced line is a correction and still returns stock."""
        admin = AdministratorFactory()
        vendor = VendorFactory()
        client = ClientFactory()
        product = ProductFactory(name="Papas Limón")
        level = activate_stock_control(product, count=10, actor=admin)
        sale = register_sale_with_lines(
            actor=vendor, client=client, lines=[(product, 3, 1500)]
        )
        item = SaleItem.objects.get(sale=sale, product=product)
        remove_pricelist_item(
            PriceListItem.objects.get(price_list=client.price_list, product=product)
        )

        modify_sale(
            sale=sale,
            actor=vendor,
            items=[{"item": item, "product": None, "quantity": 1}],
        )

        level.refresh_from_db()
        assert level.quantity == 9
        movement = StockMovement.objects.get(
            product=product, kind=StockMovement.Kind.SALE_MODIFICATION
        )
        assert movement.delta == 2
        assert SaleItem.objects.get(pk=item.pk).quantity == 1

    def test_modify_when_removing_unpriced_line_should_be_allowed(self) -> None:
        """An unpriced existing line can be dropped like any correction."""
        vendor = VendorFactory()
        client = ClientFactory()
        kept_product = ProductFactory(name="Papas Limón")
        dropped_product = ProductFactory(name="Papas BBQ")
        sale = register_sale_with_lines(
            actor=vendor,
            client=client,
            lines=[(kept_product, 2, 1500), (dropped_product, 1, 2000)],
        )
        kept_item = SaleItem.objects.get(sale=sale, product=kept_product)
        remove_pricelist_item(
            PriceListItem.objects.get(
                price_list=client.price_list, product=dropped_product
            )
        )

        sale = modify_sale(
            sale=sale,
            actor=vendor,
            items=[{"item": kept_item, "product": None, "quantity": 2}],
        )

        assert sale.status == Sale.Status.MODIFIED
        assert sale.total == 3000
        assert not SaleItem.objects.filter(sale=sale, product=dropped_product).exists()

    def test_modify_when_client_inactive_should_allow_keeping_line(self) -> None:
        """An inactive Client still permits the no-op correction."""
        vendor = VendorFactory()
        client = ClientFactory()
        product = ProductFactory(name="Papas Limón")
        sale = register_sale_with_lines(
            actor=vendor, client=client, lines=[(product, 2, 1500)]
        )
        item = SaleItem.objects.get(sale=sale, product=product)
        deactivate_client(client)

        result = modify_sale(
            sale=sale,
            actor=vendor,
            items=[{"item": item, "product": None, "quantity": 2}],
        )

        assert result.status == Sale.Status.ACTIVE
        assert result.version == 1
        assert SaleItem.objects.get(pk=item.pk).quantity == 2

    def test_modify_when_client_inactive_should_allow_reducing_and_restock(
        self,
    ) -> None:
        """Reducing for an inactive Client is a correction, stock included."""
        admin = AdministratorFactory()
        vendor = VendorFactory()
        client = ClientFactory()
        product = ProductFactory(name="Papas Limón")
        level = activate_stock_control(product, count=10, actor=admin)
        sale = register_sale_with_lines(
            actor=vendor, client=client, lines=[(product, 3, 1500)]
        )
        item = SaleItem.objects.get(sale=sale, product=product)
        deactivate_client(client)

        sale = modify_sale(
            sale=sale,
            actor=vendor,
            items=[{"item": item, "product": None, "quantity": 1}],
        )

        assert sale.status == Sale.Status.MODIFIED
        assert sale.total == 1500
        level.refresh_from_db()
        assert level.quantity == 9
        movement = StockMovement.objects.get(
            product=product, kind=StockMovement.Kind.SALE_MODIFICATION
        )
        assert movement.delta == 2

    def test_modify_when_client_inactive_should_allow_removing_line(self) -> None:
        """An inactive Client still permits removing a historical line."""
        vendor = VendorFactory()
        client = ClientFactory()
        kept_product = ProductFactory(name="Papas Limón")
        dropped_product = ProductFactory(name="Papas BBQ")
        sale = register_sale_with_lines(
            actor=vendor,
            client=client,
            lines=[(kept_product, 2, 1500), (dropped_product, 1, 2000)],
        )
        kept_item = SaleItem.objects.get(sale=sale, product=kept_product)
        deactivate_client(client)

        sale = modify_sale(
            sale=sale,
            actor=vendor,
            items=[{"item": kept_item, "product": None, "quantity": 2}],
        )

        assert sale.status == Sale.Status.MODIFIED
        assert sale.total == 3000
        assert not SaleItem.objects.filter(sale=sale, product=dropped_product).exists()

    def test_modify_when_client_inactive_should_reject_increase_whole(self) -> None:
        """Increasing for an inactive Client is a new-unit operation refused whole."""
        vendor = VendorFactory()
        client = ClientFactory()
        product = ProductFactory(name="Papas Limón")
        sale = register_sale_with_lines(
            actor=vendor, client=client, lines=[(product, 2, 1500)]
        )
        item = SaleItem.objects.get(sale=sale, product=product)
        deactivate_client(client)
        audit_before = AuditLog.objects.filter(entity_id=sale.pk).count()

        with pytest.raises(InactiveClientForModificationError):
            modify_sale(
                sale=sale,
                actor=vendor,
                items=[{"item": item, "product": None, "quantity": 4}],
            )

        stored = Sale.objects.get(pk=sale.pk)
        assert stored.status == Sale.Status.ACTIVE
        assert stored.version == 1
        assert stored.total == 3000
        assert SaleItem.objects.get(pk=item.pk).quantity == 2
        assert AuditLog.objects.filter(entity_id=sale.pk).count() == audit_before

    def test_modify_when_client_inactive_should_reject_addition_whole(self) -> None:
        """A new Product is a new commercial act a closed Client cannot receive."""
        vendor = VendorFactory()
        client = ClientFactory()
        existing_product = ProductFactory(name="Papas Limón")
        added_product = ProductFactory(name="Papas BBQ")
        sale = register_sale_with_lines(
            actor=vendor, client=client, lines=[(existing_product, 2, 1500)]
        )
        existing_item = SaleItem.objects.get(sale=sale, product=existing_product)
        add_pricelist_item(client.price_list, added_product, 2000)
        deactivate_client(client)
        audit_before = AuditLog.objects.filter(entity_id=sale.pk).count()

        with pytest.raises(InactiveClientForModificationError):
            modify_sale(
                sale=sale,
                actor=vendor,
                items=[
                    {"item": existing_item, "product": None, "quantity": 2},
                    {"item": None, "product": added_product, "quantity": 1},
                ],
            )

        stored = Sale.objects.get(pk=sale.pk)
        assert stored.status == Sale.Status.ACTIVE
        assert stored.version == 1
        assert not SaleItem.objects.filter(sale=sale, product=added_product).exists()
        assert AuditLog.objects.filter(entity_id=sale.pk).count() == audit_before

    def test_modify_when_client_inactive_and_mixing_should_reject_whole(
        self,
    ) -> None:
        """A mixed target is refused whole: no line, audit, version or stock changes."""
        admin = AdministratorFactory()
        vendor = VendorFactory()
        client = ClientFactory()
        reduced_product = ProductFactory(name="Papas Limón")
        added_product = ProductFactory(name="Papas BBQ")
        reduced_level = activate_stock_control(reduced_product, count=10, actor=admin)
        added_level = activate_stock_control(added_product, count=10, actor=admin)
        sale = register_sale_with_lines(
            actor=vendor, client=client, lines=[(reduced_product, 3, 1500)]
        )
        reduced_item = SaleItem.objects.get(sale=sale, product=reduced_product)
        add_pricelist_item(client.price_list, added_product, 2000)
        deactivate_client(client)
        audit_before = AuditLog.objects.filter(entity_id=sale.pk).count()
        reduced_level.refresh_from_db()
        added_level.refresh_from_db()
        assert reduced_level.quantity == 7
        assert added_level.quantity == 10

        with pytest.raises(InactiveClientForModificationError):
            modify_sale(
                sale=sale,
                actor=vendor,
                items=[
                    {"item": reduced_item, "product": None, "quantity": 1},
                    {"item": None, "product": added_product, "quantity": 2},
                ],
            )

        stored = Sale.objects.get(pk=sale.pk)
        assert stored.status == Sale.Status.ACTIVE
        assert stored.version == 1
        assert stored.total == 4500
        assert SaleItem.objects.get(pk=reduced_item.pk).quantity == 3
        assert not SaleItem.objects.filter(sale=sale, product=added_product).exists()
        assert AuditLog.objects.filter(entity_id=sale.pk).count() == audit_before
        assert not AuditLog.objects.filter(
            action=AuditLog.Action.SALE_MODIFIED, entity_id=sale.pk
        ).exists()
        reduced_level.refresh_from_db()
        added_level.refresh_from_db()
        assert reduced_level.quantity == 7
        assert added_level.quantity == 10
        assert not StockMovement.objects.filter(
            kind=StockMovement.Kind.SALE_MODIFICATION, sale=sale
        ).exists()


@pytest.mark.django_db
class TestModifySalePermissions:
    """The catalog codename is the authority, not the visibility of a button."""

    def test_modify_should_reject_when_actor_lacks_sales_update(self) -> None:
        """A User without ``sales.update`` is denied at the service call."""
        vendor = VendorFactory()
        outsider = UserFactory()
        client = ClientFactory()
        product = ProductFactory()
        sale = register_sale_with_lines(
            actor=vendor, client=client, lines=[(product, 2, 1500)]
        )
        item = SaleItem.objects.get(sale=sale, product=product)
        outsider.groups.clear()

        with pytest.raises(SaleOperationNotPermittedError) as excinfo:
            modify_sale(
                sale=sale,
                actor=outsider,
                items=[{"item": item, "product": None, "quantity": 3}],
            )

        assert excinfo.value.codename == "sales.update_own"
        assert SaleItem.objects.get(sale=sale, product=product).quantity == 2

    def test_modify_should_allow_owner_holding_sales_update(self) -> None:
        """The base ``Usuario general`` grant is enough for a Vendor to edit."""
        vendor = VendorFactory()
        client = ClientFactory()
        product = ProductFactory()
        sale = register_sale_with_lines(
            actor=vendor, client=client, lines=[(product, 2, 1500)]
        )
        item = SaleItem.objects.get(sale=sale, product=product)

        sale = modify_sale(
            sale=sale,
            actor=vendor,
            items=[{"item": item, "product": None, "quantity": 3}],
        )

        assert sale.status == Sale.Status.MODIFIED


@pytest.mark.django_db
class TestModifySaleVersion:
    """``expected_version`` rejects a save made against a stale screen."""

    def test_modify_should_increment_version_on_real_change(self) -> None:
        """A genuine change bumps the version so other screens notice."""
        vendor = VendorFactory()
        client = ClientFactory()
        product = ProductFactory()
        sale = register_sale_with_lines(
            actor=vendor, client=client, lines=[(product, 2, 1500)]
        )
        item = SaleItem.objects.get(sale=sale, product=product)
        assert sale.version == 1

        sale = modify_sale(
            sale=sale,
            actor=vendor,
            items=[{"item": item, "product": None, "quantity": 3}],
        )

        assert sale.version == 2
        assert Sale.objects.get(pk=sale.pk).version == 2

    def test_modify_should_not_increment_version_when_nothing_changed(self) -> None:
        """A no-op must not look like a change to a concurrent screen."""
        vendor = VendorFactory()
        client = ClientFactory()
        product = ProductFactory()
        sale = register_sale_with_lines(
            actor=vendor, client=client, lines=[(product, 2, 1500)]
        )
        item = SaleItem.objects.get(sale=sale, product=product)

        sale = modify_sale(
            sale=sale,
            actor=vendor,
            items=[{"item": item, "product": None, "quantity": 2}],
        )

        assert sale.version == 1

    def test_modify_should_reject_when_expected_version_is_stale(self) -> None:
        """A submission built on an old screen is refused, not merged."""
        vendor = VendorFactory()
        client = ClientFactory()
        product1 = ProductFactory()
        product2 = ProductFactory()
        sale = register_sale_with_lines(
            actor=vendor,
            client=client,
            lines=[(product1, 2, 1500), (product2, 1, 2000)],
        )
        item1 = SaleItem.objects.get(sale=sale, product=product1)
        item2 = SaleItem.objects.get(sale=sale, product=product2)
        stale_version = sale.version
        # Someone else edits first.
        modify_sale(
            sale=sale,
            actor=vendor,
            items=[
                {"item": item1, "product": None, "quantity": 3},
                {"item": item2, "product": None, "quantity": 1},
            ],
        )

        with pytest.raises(SaleVersionConflictError) as excinfo:
            modify_sale(
                sale=sale,
                actor=vendor,
                items=[{"item": item2, "product": None, "quantity": 4}],
                expected_version=stale_version,
            )

        assert excinfo.value.expected == stale_version
        assert excinfo.value.current == 2
        assert SaleItem.objects.get(sale=sale, product=product2).quantity == 1

    def test_modify_should_accept_when_expected_version_matches(self) -> None:
        """The same version the screen read is accepted."""
        vendor = VendorFactory()
        client = ClientFactory()
        product = ProductFactory()
        sale = register_sale_with_lines(
            actor=vendor, client=client, lines=[(product, 2, 1500)]
        )
        item = SaleItem.objects.get(sale=sale, product=product)

        sale = modify_sale(
            sale=sale,
            actor=vendor,
            items=[{"item": item, "product": None, "quantity": 3}],
            expected_version=sale.version,
        )

        assert sale.version == 2

    def test_modify_should_skip_version_check_when_not_provided(self) -> None:
        """``None`` keeps direct service callers (tests, scripts) simple."""
        vendor = VendorFactory()
        client = ClientFactory()
        product = ProductFactory()
        sale = register_sale_with_lines(
            actor=vendor, client=client, lines=[(product, 2, 1500)]
        )
        item = SaleItem.objects.get(sale=sale, product=product)

        sale = modify_sale(
            sale=sale,
            actor=vendor,
            items=[{"item": item, "product": None, "quantity": 4}],
            expected_version=None,
        )

        assert sale.status == Sale.Status.MODIFIED


class TestConcurrentModifyVersionConflict:
    """Two real concurrent modifications cannot both win on one version.

    The sequential test above proves the guard rejects a *stale* version; this
    one proves the guard also holds when the two submissions are genuinely
    simultaneous, which is the case the row lock exists for. Uses the real
    test database transactionally (``transaction=True``) so each worker thread
    reaches PostgreSQL on its own connection and ``SELECT ... FOR UPDATE``
    really serializes them.
    """

    @pytest.mark.django_db(transaction=True)
    def test_concurrent_modifications_on_same_version_should_accept_one(
        self,
    ) -> None:
        """Exactly one writer lands; the other is refused as a version conflict."""
        Sale.objects.all().delete()
        ReceiptSequence.objects.all().delete()
        # TransactionTestCase flushes the whole DB after each ``transaction=True``
        # test, so the migration-seeded Groups may be gone by the time this test
        # runs (order-dependent). Re-seed conservatively, like the pricing quota
        # tests do for the default PriceList, so the Vendor's ``sales.update``
        # grant never depends on prior-collection luck.
        sync_permission_catalog()
        vendor = VendorFactory()
        client = ClientFactory()
        product1 = ProductFactory()
        product2 = ProductFactory()
        sale = register_sale_with_lines(
            actor=vendor,
            client=client,
            lines=[(product1, 2, 1500), (product2, 1, 2000)],
        )
        starting_version = sale.version
        # Both screens read the same version and change a different line, so
        # whichever loses must be a genuine lost-update, not a no-op. The
        # original quantities are what the canvas of the rejection preserves.
        targets = [
            {"product": product1, "quantity": 3},
            {"product": product2, "quantity": 5},
        ]
        original_quantities = {
            product1.pk: 2,
            product2.pk: 1,
        }

        def modify(index: int) -> None:
            connections.close_all()
            try:
                target = targets[index]
                other = targets[1 - index]
                item = SaleItem.objects.get(sale=sale, product=target["product"])
                other_item = SaleItem.objects.get(sale=sale, product=other["product"])
                # The service takes the full target state: every surviving
                # line is present, with only ``index``'s quantity changed.
                modify_sale(
                    sale=Sale.objects.get(pk=sale.pk),
                    actor=vendor,
                    items=[
                        {"item": item, "product": None, "quantity": target["quantity"]},
                        {
                            "item": other_item,
                            "product": None,
                            "quantity": original_quantities[other["product"].pk],
                        },
                    ],
                    expected_version=starting_version,
                )
            finally:
                connections.close_all()

        errors: list[BaseException] = []
        accepted: list[int] = []
        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [pool.submit(modify, index) for index in (0, 1)]
            for _index, future in enumerate(futures):
                try:
                    future.result(timeout=60)
                except SaleVersionConflictError as exc:
                    errors.append(exc)
                else:
                    accepted.append(_index)

        try:
            assert len(accepted) == 1, "exactly one writer may land"
            assert len(errors) == 1, "the loser must be refused, not merged"
            conflict = errors[0]
            assert isinstance(conflict, SaleVersionConflictError)
            assert conflict.expected == starting_version
            assert conflict.current == starting_version + 1

            # No silent loss: the winner's line kept its new quantity and the
            # line the loser edited was left exactly as the winner left it.
            stored = Sale.objects.get(pk=sale.pk)
            assert stored.version == starting_version + 1
            assert SaleItem.objects.count() == 2
            winner_index = accepted[0]
            loser_index = 1 - accepted[0]
            winner_target = targets[winner_index]
            loser_target = targets[loser_index]
            assert (
                SaleItem.objects.get(
                    sale=sale, product=winner_target["product"]
                ).quantity
                == winner_target["quantity"]
            )
            # The loser's line never changed: it keeps its original quantity,
            # proving the lost update was refused rather than merged.
            assert (
                SaleItem.objects.get(
                    sale=sale, product=loser_target["product"]
                ).quantity
                == original_quantities[loser_target["product"].pk]
            )
        finally:
            Sale.objects.all().delete()
            ReceiptSequence.objects.all().delete()
            client.delete()
            vendor.delete()
            product1.delete()
            product2.delete()


@pytest.mark.django_db
class TestQuantityCeiling:
    """The per-line cap is a business rule owned by the service."""

    def test_modify_should_reject_quantity_above_maximum(self) -> None:
        """A line above ``MAX_ITEM_QUANTITY`` is refused with the cap stated."""
        vendor = VendorFactory()
        client = ClientFactory()
        product = ProductFactory()
        sale = register_sale_with_lines(
            actor=vendor, client=client, lines=[(product, 1, 1500)]
        )
        item = SaleItem.objects.get(sale=sale, product=product)

        with pytest.raises(QuantityAboveMaximumError) as excinfo:
            modify_sale(
                sale=sale,
                actor=vendor,
                items=[
                    {"item": item, "product": None, "quantity": MAX_ITEM_QUANTITY + 1}
                ],
            )

        assert excinfo.value.maximum == MAX_ITEM_QUANTITY
        assert SaleItem.objects.get(sale=sale, product=product).quantity == 1

    def test_modify_should_accept_quantity_at_maximum(self) -> None:
        """The cap itself is a legal quantity, not an exclusive bound."""
        vendor = VendorFactory()
        client = ClientFactory()
        product = ProductFactory()
        sale = register_sale_with_lines(
            actor=vendor, client=client, lines=[(product, 1, 1500)]
        )
        item = SaleItem.objects.get(sale=sale, product=product)

        sale = modify_sale(
            sale=sale,
            actor=vendor,
            items=[{"item": item, "product": None, "quantity": MAX_ITEM_QUANTITY}],
        )

        assert sale.total == 1500 * MAX_ITEM_QUANTITY


@pytest.mark.django_db
class TestCancelSaleReason:
    """A cancellation records why, and ``otro`` needs an explanation."""

    def test_cancel_should_store_reason_and_notes(self) -> None:
        """Reason and note are persisted on the cancelled Sale."""
        vendor = VendorFactory()
        client = ClientFactory()
        product = ProductFactory()
        sale = register_sale_with_lines(
            actor=vendor, client=client, lines=[(product, 1, 1500)]
        )

        cancel_sale(
            sale=sale,
            actor=vendor,
            reason=Sale.CancellationReason.OTHER,
            notes="  El cliente devolvio la mercancia.  ",
        )

        sale.refresh_from_db()
        assert sale.cancel_reason == Sale.CancellationReason.OTHER
        assert sale.cancel_notes == "El cliente devolvio la mercancia."

    def test_cancel_should_reject_other_without_notes(self) -> None:
        """``otro`` with no note is an unexplainable cancellation."""
        vendor = VendorFactory()
        client = ClientFactory()
        product = ProductFactory()
        sale = register_sale_with_lines(
            actor=vendor, client=client, lines=[(product, 1, 1500)]
        )

        with pytest.raises(InvalidCancellationReasonError):
            cancel_sale(
                sale=sale,
                actor=vendor,
                reason=Sale.CancellationReason.OTHER,
                notes="   ",
            )

        assert Sale.objects.get(pk=sale.pk).status == Sale.Status.ACTIVE

    def test_cancel_should_reject_reason_outside_vocabulary(self) -> None:
        """A reason outside the closed vocabulary is not accepted."""
        vendor = VendorFactory()
        client = ClientFactory()
        product = ProductFactory()
        sale = register_sale_with_lines(
            actor=vendor, client=client, lines=[(product, 1, 1500)]
        )

        with pytest.raises(InvalidCancellationReasonError):
            cancel_sale(sale=sale, actor=vendor, reason="porque_si")

        assert Sale.objects.get(pk=sale.pk).status == Sale.Status.ACTIVE

    def test_cancel_should_increment_version_on_transition(self) -> None:
        """The state change is a real change, so the version moves."""
        vendor = VendorFactory()
        client = ClientFactory()
        product = ProductFactory()
        sale = register_sale_with_lines(
            actor=vendor, client=client, lines=[(product, 1, 1500)]
        )
        assert sale.version == 1

        cancel_sale(
            sale=sale,
            actor=vendor,
            reason=Sale.CancellationReason.VENTA_DUPLICADA,
        )

        assert sale.version == 2
        assert Sale.objects.get(pk=sale.pk).version == 2

    def test_cancel_should_not_increment_version_when_already_cancelled(
        self,
    ) -> None:
        """The idempotent second submit does not manufacture a change."""
        vendor = VendorFactory()
        client = ClientFactory()
        product = ProductFactory()
        sale = register_sale_with_lines(
            actor=vendor, client=client, lines=[(product, 1, 1500)]
        )
        cancel_sale(
            sale=sale,
            actor=vendor,
            reason=Sale.CancellationReason.VENTA_DUPLICADA,
        )

        cancel_sale(
            sale=sale,
            actor=vendor,
            reason=Sale.CancellationReason.VENTA_DUPLICADA,
        )

        assert Sale.objects.get(pk=sale.pk).version == 2

    def test_cancel_should_reject_when_actor_lacks_sales_cancel(self) -> None:
        """A User without ``sales.cancel`` is denied at the service call."""
        vendor = VendorFactory()
        outsider = UserFactory()
        client = ClientFactory()
        product = ProductFactory()
        sale = register_sale_with_lines(
            actor=vendor, client=client, lines=[(product, 1, 1500)]
        )
        outsider.groups.clear()

        with pytest.raises(SaleOperationNotPermittedError) as excinfo:
            cancel_sale(
                sale=sale,
                actor=outsider,
                reason=Sale.CancellationReason.VENTA_DUPLICADA,
            )

        assert excinfo.value.codename == "sales.cancel_own"
        assert Sale.objects.get(pk=sale.pk).status == Sale.Status.ACTIVE


@pytest.mark.django_db
class TestSaleUpdatedAt:
    """``updated_at`` is the technical last-update timestamp (ticket 02A).

    It moves only when the Sale row really changes: a modification with a
    genuine difference, or the first cancellation. An unchanged submit and a
    repeated cancellation leave it (and the version, and the audit trail)
    alone. ``AuditLog`` remains the semantic who/when record; ``updated_at``
    never replaces it.
    """

    def test_modify_when_a_change_is_applied_should_touch_updated_at(self) -> None:
        """A genuine modification moves the technical timestamp."""
        vendor = VendorFactory()
        client = ClientFactory()
        product = ProductFactory()
        sale = register_sale_with_lines(
            actor=vendor, client=client, lines=[(product, 1, 1500)]
        )
        item = SaleItem.objects.get(sale=sale, product=product)
        previous = _backdate_updated_at(sale)
        before_change = timezone.now()

        modified = modify_sale(
            sale=sale,
            actor=vendor,
            items=[{"item": item, "product": None, "quantity": 2}],
        )

        stored = Sale.objects.get(pk=sale.pk)
        assert stored.updated_at > previous
        assert modified.updated_at == stored.updated_at
        audit_row = AuditLog.objects.get(
            action=AuditLog.Action.SALE_MODIFIED, entity_id=sale.pk
        )
        assert audit_row.user_id == vendor.pk
        assert audit_row.field == f"item.{product.pk}.quantity"
        assert (audit_row.old_value, audit_row.new_value) == ("1", "2")
        assert audit_row.created_at >= before_change

    def test_modify_when_nothing_changed_should_not_touch_updated_at(self) -> None:
        """An unchanged submit writes nothing: no timestamp, version or audit."""
        vendor = VendorFactory()
        client = ClientFactory()
        product = ProductFactory()
        sale = register_sale_with_lines(
            actor=vendor, client=client, lines=[(product, 1, 1500)]
        )
        item = SaleItem.objects.get(sale=sale, product=product)
        previous = _backdate_updated_at(sale)

        result = modify_sale(
            sale=sale,
            actor=vendor,
            items=[{"item": item, "product": None, "quantity": item.quantity}],
        )

        stored = Sale.objects.get(pk=sale.pk)
        assert stored.updated_at == previous
        assert result.updated_at == previous
        assert stored.version == 1
        assert (
            AuditLog.objects.filter(
                action=AuditLog.Action.SALE_MODIFIED, entity_id=sale.pk
            ).count()
            == 0
        )

    def test_cancel_when_transition_is_real_should_touch_updated_at(self) -> None:
        """The first cancellation moves the technical timestamp."""
        vendor = VendorFactory()
        client = ClientFactory()
        product = ProductFactory()
        sale = register_sale_with_lines(
            actor=vendor, client=client, lines=[(product, 1, 1500)]
        )
        previous = _backdate_updated_at(sale)
        before_change = timezone.now()

        cancelled = cancel_sale(
            sale=sale,
            actor=vendor,
            reason=Sale.CancellationReason.VENTA_DUPLICADA,
        )

        stored = Sale.objects.get(pk=sale.pk)
        assert stored.status == Sale.Status.CANCELLED
        assert stored.updated_at > previous
        assert cancelled.updated_at == stored.updated_at
        audit_row = AuditLog.objects.get(
            action=AuditLog.Action.SALE_CANCELLED,
            entity_id=sale.pk,
            field="status",
        )
        assert audit_row.user_id == vendor.pk
        assert (audit_row.old_value, audit_row.new_value) == (
            "active",
            Sale.Status.CANCELLED,
        )
        assert audit_row.created_at >= before_change

    def test_cancel_when_already_cancelled_should_not_touch_updated_at(self) -> None:
        """The idempotent second cancellation writes nothing at all."""
        vendor = VendorFactory()
        client = ClientFactory()
        product = ProductFactory()
        sale = register_sale_with_lines(
            actor=vendor, client=client, lines=[(product, 1, 1500)]
        )
        cancel_sale(
            sale=sale,
            actor=vendor,
            reason=Sale.CancellationReason.VENTA_DUPLICADA,
        )
        # A caller from a second tab may hold the pre-backdate instance; the
        # replay must still answer with the stored contract, not its copy.
        stale_caller = Sale.objects.get(pk=sale.pk)
        previous = _backdate_updated_at(sale)
        audit_before = AuditLog.objects.filter(entity_id=sale.pk).count()

        result = cancel_sale(
            sale=stale_caller,
            actor=vendor,
            reason=Sale.CancellationReason.VENTA_DUPLICADA,
        )

        stored = Sale.objects.get(pk=sale.pk)
        assert stored.updated_at == previous
        assert result.updated_at == previous
        assert result.version == 2
        assert stored.version == 2
        assert AuditLog.objects.filter(entity_id=sale.pk).count() == audit_before


@pytest.mark.django_db
class TestModifySaleStockAdjustment:
    """A modification moves stock with the sign of the physical change (FR-038).

    The stock section runs inside ``modify_sale``'s own transaction: each
    touched line contributes its physical delta, an untouched line
    contributes nothing, and an increase the shelf cannot cover rejects the
    edit as a whole. Controlled Products are set up through
    ``activate_stock_control`` - the sanctioned way to get a coherent
    balance plus its bridging movement, since a ``StockLevel`` without one
    would be incoherent and the inventory app ships no factory for it.
    """

    def test_modify_when_reducing_a_line_should_restock_the_difference(
        self,
    ) -> None:
        """Shrinking a controlled line credits exactly its difference back."""
        admin = AdministratorFactory()
        vendor = VendorFactory()
        client = ClientFactory()
        product = ProductFactory(name="Papas Limón")
        level = activate_stock_control(product, count=10, actor=admin)
        sale = register_sale_with_lines(
            actor=vendor, client=client, lines=[(product, 3, 1500)]
        )
        level.refresh_from_db()
        assert level.quantity == 7
        item = SaleItem.objects.get(sale=sale, product=product)

        modify_sale(
            sale=sale,
            actor=vendor,
            items=[{"item": item, "product": None, "quantity": 1}],
        )

        level.refresh_from_db()
        assert level.quantity == 9
        movement = StockMovement.objects.get(
            product=product, kind=StockMovement.Kind.SALE_MODIFICATION
        )
        assert movement.delta == 2
        assert movement.balance_after == 9
        assert movement.sale_id == sale.pk
        assert movement.actor_id == vendor.pk
        assert movement.control_generation == 1
        assert movement.seq == 3  # activation, sale, modification
        total = sum(
            StockMovement.objects.filter(product=product).values_list(
                "delta", flat=True
            )
        )
        assert total == level.quantity

    def test_modify_when_reducing_beyond_the_pending_should_apply_only_the_pending(
        self,
    ) -> None:
        """A reduction never restocks more than the Sale still has out (AC-23).

        The Sale sold 5 and 4 already came back physically, so only 1 unit
        is still deducted. Reducing the line from 5 to 1 is a commercial
        change of 4, but the ledger may only return the 1 pending unit; the
        Sale and its audit row still record the full commercial correction.
        """
        admin = AdministratorFactory()
        vendor = VendorFactory()
        client = ClientFactory()
        product = ProductFactory(name="Papas Limón")
        level = activate_stock_control(product, count=10, actor=admin)
        sale = register_sale_with_lines(
            actor=vendor, client=client, lines=[(product, 5, 1500)]
        )
        record_sale_return(sale, product, quantity=4, actor=admin)
        item = SaleItem.objects.get(sale=sale, product=product)
        assert pending_deduction(sale, product) == 1
        level.refresh_from_db()
        assert level.quantity == 9

        modify_sale(
            sale=sale,
            actor=vendor,
            items=[{"item": item, "product": None, "quantity": 1}],
        )

        level.refresh_from_db()
        assert level.quantity == 10
        assert pending_deduction(sale, product) == 0
        movement = StockMovement.objects.get(
            product=product, kind=StockMovement.Kind.SALE_MODIFICATION
        )
        assert movement.delta == 1
        assert movement.balance_after == 10
        assert SaleItem.objects.get(pk=item.pk).quantity == 1
        assert Sale.objects.get(pk=sale.pk).total == 1500
        row = AuditLog.objects.get(
            action=AuditLog.Action.SALE_MODIFIED,
            entity_id=sale.pk,
            field=f"item.{product.pk}.quantity",
        )
        assert (row.old_value, row.new_value) == ("5", "1")

    def test_modify_when_sale_predates_control_should_write_no_movement(self) -> None:
        """Reducing a line the Sale never deducted writes no movement (AC-22).

        Control was activated after registration, so the Sale has no pending
        in the generation in force. The correction still reaches the Sale,
        its total and the ``SALE_MODIFIED`` row; the ledger stays untouched.
        """
        vendor = VendorFactory()
        admin = AdministratorFactory()
        client = ClientFactory()
        product = ProductFactory(name="Papas Limón")
        sale = register_sale_with_lines(
            actor=vendor, client=client, lines=[(product, 3, 1500)]
        )
        level = activate_stock_control(product, count=10, actor=admin)
        item = SaleItem.objects.get(sale=sale, product=product)

        modify_sale(
            sale=sale,
            actor=vendor,
            items=[{"item": item, "product": None, "quantity": 1}],
        )

        level.refresh_from_db()
        assert level.quantity == 10
        assert pending_deduction(sale, product) == 0
        assert not StockMovement.objects.filter(
            product=product, kind=StockMovement.Kind.SALE_MODIFICATION
        ).exists()
        assert SaleItem.objects.get(pk=item.pk).quantity == 1
        stored = Sale.objects.get(pk=sale.pk)
        assert stored.version == 2
        assert stored.total == 1500
        assert AuditLog.objects.filter(
            action=AuditLog.Action.SALE_MODIFIED,
            entity_id=sale.pk,
            field=f"item.{product.pk}.quantity",
        ).exists()

    def test_modify_when_deduction_is_in_a_closed_generation_should_not_restock(
        self,
    ) -> None:
        """A reduction cannot reach a deduction whose generation already closed (AC-35).

        The fresh count that reopened the generation already re-established
        physical reality, so the correction writes no movement and leaves the
        linked-entry quota reading the same ``prior_deduction``. The operator
        declares any physical return through that door.
        """
        admin = AdministratorFactory()
        vendor = VendorFactory()
        client = ClientFactory()
        product = ProductFactory(name="Papas Limón")
        activate_stock_control(product, count=20, actor=admin)
        sale = register_sale_with_lines(
            actor=vendor, client=client, lines=[(product, 10, 1500)]
        )
        deactivate_stock_control(product, actor=admin)
        reopened = activate_stock_control(product, count=10, actor=admin)
        item = SaleItem.objects.get(sale=sale, product=product)
        quota_before = sale_linked_entry_quota(sale, product)
        assert quota_before == 10

        modify_sale(
            sale=sale,
            actor=vendor,
            items=[{"item": item, "product": None, "quantity": 5}],
        )

        reopened.refresh_from_db()
        assert reopened.quantity == 10
        assert pending_deduction(sale, product) == 0
        assert sale_linked_entry_quota(sale, product) == quota_before
        assert not StockMovement.objects.filter(
            product=product, kind=StockMovement.Kind.SALE_MODIFICATION
        ).exists()
        assert SaleItem.objects.get(pk=item.pk).quantity == 5
        assert Sale.objects.get(pk=sale.pk).version == 2

    def test_modify_when_removing_a_never_deducted_line_should_write_no_movement(
        self,
    ) -> None:
        """Dropping a line the Sale never deducted invents no stock either."""
        vendor = VendorFactory()
        admin = AdministratorFactory()
        client = ClientFactory()
        dropped = ProductFactory(name="Papas BBQ")
        kept = ProductFactory(name="Papas Limón")
        sale = register_sale_with_lines(
            actor=vendor,
            client=client,
            lines=[(dropped, 2, 1500), (kept, 1, 2000)],
        )
        level = activate_stock_control(dropped, count=10, actor=admin)
        kept_item = SaleItem.objects.get(sale=sale, product=kept)

        modify_sale(
            sale=sale,
            actor=vendor,
            items=[{"item": kept_item, "product": None, "quantity": 1}],
        )

        level.refresh_from_db()
        assert level.quantity == 10
        assert not StockMovement.objects.filter(
            product=dropped, kind=StockMovement.Kind.SALE_MODIFICATION
        ).exists()
        assert not SaleItem.objects.filter(sale=sale, product=dropped).exists()

    def test_modify_when_increasing_should_not_be_capped_by_the_pending(self) -> None:
        """An increase deducts its full physical delta, above the pending if needed."""
        admin = AdministratorFactory()
        vendor = VendorFactory()
        client = ClientFactory()
        product = ProductFactory(name="Papas Limón")
        level = activate_stock_control(product, count=10, actor=admin)
        sale = register_sale_with_lines(
            actor=vendor, client=client, lines=[(product, 2, 1500)]
        )
        item = SaleItem.objects.get(sale=sale, product=product)
        assert pending_deduction(sale, product) == 2

        modify_sale(
            sale=sale,
            actor=vendor,
            items=[{"item": item, "product": None, "quantity": 6}],
        )

        level.refresh_from_db()
        assert level.quantity == 4
        assert pending_deduction(sale, product) == 6
        movement = StockMovement.objects.get(
            product=product, kind=StockMovement.Kind.SALE_MODIFICATION
        )
        assert movement.delta == -4
        assert movement.balance_after == 4

    def test_modify_when_a_prior_sequence_changed_the_pending_should_read_the_net(
        self,
    ) -> None:
        """The cap reads the ledger's net pending after earlier edits.

        An increase in the generation in force creates pending, and a later
        reduction consumes it. Both movements already net into the number the
        next reduction is judged against.
        """
        admin = AdministratorFactory()
        vendor = VendorFactory()
        client = ClientFactory()
        product = ProductFactory(name="Papas Limón")
        level = activate_stock_control(product, count=10, actor=admin)
        sale = register_sale_with_lines(
            actor=vendor, client=client, lines=[(product, 2, 1500)]
        )
        item = SaleItem.objects.get(sale=sale, product=product)
        assert pending_deduction(sale, product) == 2

        modify_sale(
            sale=sale,
            actor=vendor,
            items=[{"item": item, "product": None, "quantity": 5}],
        )
        assert pending_deduction(sale, product) == 5
        modify_sale(
            sale=sale,
            actor=vendor,
            items=[{"item": item, "product": None, "quantity": 4}],
        )
        assert pending_deduction(sale, product) == 4
        modify_sale(
            sale=sale,
            actor=vendor,
            items=[{"item": item, "product": None, "quantity": 1}],
        )

        level.refresh_from_db()
        assert level.quantity == 9
        assert pending_deduction(sale, product) == 1
        movements = list(
            StockMovement.objects.filter(
                product=product, kind=StockMovement.Kind.SALE_MODIFICATION
            ).order_by("seq")
        )
        assert [movement.delta for movement in movements] == [-3, 1, 3]
        assert [movement.balance_after for movement in movements] == [5, 6, 9]

    def test_modify_when_removing_a_line_should_restock_the_whole_line(
        self,
    ) -> None:
        """Dropping a controlled line puts its whole quantity back on the shelf."""
        admin = AdministratorFactory()
        vendor = VendorFactory()
        client = ClientFactory()
        controlled = ProductFactory(name="Controlado")
        uncontrolled = ProductFactory(name="Sin control")
        level = activate_stock_control(controlled, count=10, actor=admin)
        sale = register_sale_with_lines(
            actor=vendor,
            client=client,
            lines=[(controlled, 2, 1500), (uncontrolled, 1, 2000)],
        )
        level.refresh_from_db()
        assert level.quantity == 8
        survivor = SaleItem.objects.get(sale=sale, product=uncontrolled)

        modify_sale(
            sale=sale,
            actor=vendor,
            items=[{"item": survivor, "product": None, "quantity": 1}],
        )

        level.refresh_from_db()
        assert level.quantity == 10
        movement = StockMovement.objects.get(
            product=controlled, kind=StockMovement.Kind.SALE_MODIFICATION
        )
        assert movement.delta == 2
        assert movement.balance_after == 10
        assert movement.sale_id == sale.pk
        assert not StockMovement.objects.filter(product=uncontrolled).exists()
        assert SaleItem.objects.filter(sale=sale).count() == 1

    def test_modify_when_adding_a_line_should_deduct_only_the_new_line(
        self,
    ) -> None:
        """A new controlled line deducts its own quantity; the rest stays put."""
        admin = AdministratorFactory()
        vendor = VendorFactory()
        client = ClientFactory()
        existing = ProductFactory(name="Ya estaba")
        added = ProductFactory(name="Recién agregado")
        existing_level = activate_stock_control(existing, count=10, actor=admin)
        added_level = activate_stock_control(added, count=5, actor=admin)
        sale = register_sale_with_lines(
            actor=vendor, client=client, lines=[(existing, 2, 1500)]
        )
        existing_item = SaleItem.objects.get(sale=sale, product=existing)
        add_pricelist_item(client.price_list, added, 2000)

        modify_sale(
            sale=sale,
            actor=vendor,
            items=[
                {"item": existing_item, "product": None, "quantity": 2},
                {"item": None, "product": added, "quantity": 3},
            ],
        )

        existing_level.refresh_from_db()
        added_level.refresh_from_db()
        assert existing_level.quantity == 8
        assert added_level.quantity == 2
        assert not StockMovement.objects.filter(
            product=existing, kind=StockMovement.Kind.SALE_MODIFICATION
        ).exists()
        movement = StockMovement.objects.get(
            product=added, kind=StockMovement.Kind.SALE_MODIFICATION
        )
        assert movement.delta == -3
        assert movement.balance_after == 2
        assert movement.sale_id == sale.pk

    def test_modify_when_increasing_a_line_should_deduct_only_the_difference(
        self,
    ) -> None:
        """Growing a controlled line takes only the extra units off the shelf."""
        admin = AdministratorFactory()
        vendor = VendorFactory()
        client = ClientFactory()
        product = ProductFactory(name="Papas Limón")
        level = activate_stock_control(product, count=10, actor=admin)
        sale = register_sale_with_lines(
            actor=vendor, client=client, lines=[(product, 3, 1500)]
        )
        level.refresh_from_db()
        assert level.quantity == 7
        item = SaleItem.objects.get(sale=sale, product=product)

        modify_sale(
            sale=sale,
            actor=vendor,
            items=[{"item": item, "product": None, "quantity": 5}],
        )

        level.refresh_from_db()
        assert level.quantity == 5
        movement = StockMovement.objects.get(
            product=product, kind=StockMovement.Kind.SALE_MODIFICATION
        )
        assert movement.delta == -2
        assert movement.balance_after == 5
        assert movement.sale_id == sale.pk

    def test_modify_when_a_line_is_unchanged_should_write_no_movement(
        self,
    ) -> None:
        """The surviving line nobody edited generates no movement at all."""
        admin = AdministratorFactory()
        vendor = VendorFactory()
        client = ClientFactory()
        edited = ProductFactory(name="Editado")
        untouched = ProductFactory(name="Intocado")
        edited_level = activate_stock_control(edited, count=10, actor=admin)
        untouched_level = activate_stock_control(untouched, count=10, actor=admin)
        sale = register_sale_with_lines(
            actor=vendor,
            client=client,
            lines=[(edited, 2, 1500), (untouched, 1, 2000)],
        )
        edited_item = SaleItem.objects.get(sale=sale, product=edited)
        untouched_item = SaleItem.objects.get(sale=sale, product=untouched)

        modify_sale(
            sale=sale,
            actor=vendor,
            items=[
                {"item": edited_item, "product": None, "quantity": 3},
                {"item": untouched_item, "product": None, "quantity": 1},
            ],
        )

        edited_level.refresh_from_db()
        untouched_level.refresh_from_db()
        assert edited_level.quantity == 7
        assert untouched_level.quantity == 9
        movements = list(
            StockMovement.objects.filter(kind=StockMovement.Kind.SALE_MODIFICATION)
        )
        assert [movement.product_id for movement in movements] == [edited.pk]
        assert movements[0].delta == -1

    def test_modify_when_control_is_deactivated_should_write_no_movement(
        self,
    ) -> None:
        """A frozen balance accepts no edit-driven movement (BR-028)."""
        admin = AdministratorFactory()
        vendor = VendorFactory()
        client = ClientFactory()
        product = ProductFactory(name="Papas Limón")
        level = activate_stock_control(product, count=10, actor=admin)
        sale = register_sale_with_lines(
            actor=vendor, client=client, lines=[(product, 3, 1500)]
        )
        deactivate_stock_control(product, actor=admin)
        item = SaleItem.objects.get(sale=sale, product=product)

        modify_sale(
            sale=sale,
            actor=vendor,
            items=[{"item": item, "product": None, "quantity": 1}],
        )

        level.refresh_from_db()
        assert level.is_active is False
        assert level.quantity == 7
        assert set(
            StockMovement.objects.filter(product=product).values_list("kind", flat=True)
        ) == {StockMovement.Kind.INITIAL, StockMovement.Kind.SALE}
        assert SaleItem.objects.get(pk=item.pk).quantity == 1
        assert Sale.objects.get(pk=sale.pk).version == 2

    def test_modify_when_product_is_uncontrolled_should_write_no_movement(
        self,
    ) -> None:
        """A Product nobody controls is never mentioned by the ledger."""
        vendor = VendorFactory()
        client = ClientFactory()
        product = ProductFactory(name="Sin control")
        sale = register_sale_with_lines(
            actor=vendor, client=client, lines=[(product, 2, 1500)]
        )
        item = SaleItem.objects.get(sale=sale, product=product)

        modify_sale(
            sale=sale,
            actor=vendor,
            items=[{"item": item, "product": None, "quantity": 4}],
        )

        assert not StockLevel.objects.filter(product=product).exists()
        assert not StockMovement.objects.filter(product=product).exists()
        assert SaleItem.objects.get(pk=item.pk).quantity == 4

    def test_modify_when_an_added_line_exceeds_stock_should_reject_whole_modification(
        self,
    ) -> None:
        """A new line the shelf cannot cover refuses the edit, shortfall and all."""
        admin = AdministratorFactory()
        vendor = VendorFactory()
        client = ClientFactory()
        existing = ProductFactory(name="Ya estaba")
        added = ProductFactory(name="Sin existencias")
        activate_stock_control(existing, count=10, actor=admin)
        added_level = activate_stock_control(added, count=1, actor=admin)
        sale = register_sale_with_lines(
            actor=vendor, client=client, lines=[(existing, 2, 1500)]
        )
        existing_item = SaleItem.objects.get(sale=sale, product=existing)
        add_pricelist_item(client.price_list, added, 2000)

        with pytest.raises(InsufficientStockError) as excinfo:
            modify_sale(
                sale=sale,
                actor=vendor,
                items=[
                    {"item": existing_item, "product": None, "quantity": 2},
                    {"item": None, "product": added, "quantity": 3},
                ],
            )

        shortfall = excinfo.value.shortfalls[0]
        assert shortfall.product_name == "Sin existencias"
        assert shortfall.requested == 3
        assert shortfall.available == 1
        assert shortfall.shortfall == 2
        # The Sale keeps its previous content and its previous version.
        stored = Sale.objects.get(pk=sale.pk)
        assert stored.version == 1
        assert stored.status == Sale.Status.ACTIVE
        assert stored.total == 3000
        assert SaleItem.objects.filter(sale=sale).count() == 1
        assert SaleItem.objects.get(pk=existing_item.pk).quantity == 2
        assert not StockMovement.objects.filter(
            product=added, kind=StockMovement.Kind.SALE_MODIFICATION
        ).exists()
        assert not StockMovement.objects.filter(
            product=existing, kind=StockMovement.Kind.SALE_MODIFICATION
        ).exists()
        assert not AuditLog.objects.filter(
            action=AuditLog.Action.SALE_MODIFIED, entity_id=sale.pk
        ).exists()
        added_level.refresh_from_db()
        assert added_level.quantity == 1

    def test_modify_when_increase_exceeds_stock_should_reject_whole_modification(
        self,
    ) -> None:
        """Growing past the balance refuses the edit and names the shortfall."""
        admin = AdministratorFactory()
        vendor = VendorFactory()
        client = ClientFactory()
        product = ProductFactory(name="Papas Limón")
        level = activate_stock_control(product, count=5, actor=admin)
        sale = register_sale_with_lines(
            actor=vendor, client=client, lines=[(product, 2, 1500)]
        )
        item = SaleItem.objects.get(sale=sale, product=product)
        level.refresh_from_db()
        assert level.quantity == 3

        with pytest.raises(InsufficientStockError) as excinfo:
            modify_sale(
                sale=sale,
                actor=vendor,
                items=[{"item": item, "product": None, "quantity": 10}],
            )

        shortfall = excinfo.value.shortfalls[0]
        assert shortfall.product_name == "Papas Limón"
        assert shortfall.requested == 8
        assert shortfall.available == 3
        assert shortfall.shortfall == 5
        level.refresh_from_db()
        assert level.quantity == 3
        assert SaleItem.objects.get(pk=item.pk).quantity == 2
        stored = Sale.objects.get(pk=sale.pk)
        assert stored.version == 1
        assert stored.status == Sale.Status.ACTIVE
        assert not StockMovement.objects.filter(
            product=product, kind=StockMovement.Kind.SALE_MODIFICATION
        ).exists()

    def test_modify_when_it_succeeds_should_land_movement_audit_and_version_together(
        self,
    ) -> None:
        """Movement, ``SALE_MODIFIED`` rows and the new version arrive together."""
        admin = AdministratorFactory()
        vendor = VendorFactory()
        client = ClientFactory()
        product = ProductFactory(name="Papas Limón")
        level = activate_stock_control(product, count=10, actor=admin)
        sale = register_sale_with_lines(
            actor=vendor, client=client, lines=[(product, 3, 1500)]
        )
        item = SaleItem.objects.get(sale=sale, product=product)

        modify_sale(
            sale=sale,
            actor=vendor,
            items=[{"item": item, "product": None, "quantity": 1}],
        )

        movement = StockMovement.objects.get(
            product=product, kind=StockMovement.Kind.SALE_MODIFICATION
        )
        assert movement.delta == 2
        row = AuditLog.objects.get(
            action=AuditLog.Action.SALE_MODIFIED,
            entity_id=sale.pk,
            field=f"item.{product.pk}.quantity",
        )
        assert row.user_id == vendor.pk
        assert (row.old_value, row.new_value) == ("3", "1")
        stored = Sale.objects.get(pk=sale.pk)
        assert stored.version == 2
        assert stored.status == Sale.Status.MODIFIED
        level.refresh_from_db()
        assert level.quantity == 9

    def test_failure_after_stock_adjustment_should_rollback_movement_audit_and_version(
        self,
    ) -> None:
        """The movement, the audit rows and the version land together or not at all.

        The final Sale write is made to explode *after* the stock section has
        already appended its movement, which proves the adjustment shares the
        edit's transaction instead of committing ahead of it (BR-029).
        """
        admin = AdministratorFactory()
        vendor = VendorFactory()
        client = ClientFactory()
        product = ProductFactory(name="Papas Limón")
        level = activate_stock_control(product, count=10, actor=admin)
        sale = register_sale_with_lines(
            actor=vendor, client=client, lines=[(product, 3, 1500)]
        )
        item = SaleItem.objects.get(sale=sale, product=product)

        with (
            patch.object(Sale, "save", side_effect=RuntimeError("sale save boom")),
            pytest.raises(RuntimeError),
        ):
            modify_sale(
                sale=sale,
                actor=vendor,
                items=[{"item": item, "product": None, "quantity": 1}],
            )

        level.refresh_from_db()
        assert level.quantity == 7
        assert not StockMovement.objects.filter(
            product=product, kind=StockMovement.Kind.SALE_MODIFICATION
        ).exists()
        assert not AuditLog.objects.filter(
            action=AuditLog.Action.SALE_MODIFIED, entity_id=sale.pk
        ).exists()
        stored = Sale.objects.get(pk=sale.pk)
        assert stored.version == 1
        assert stored.status == Sale.Status.ACTIVE
        assert stored.total == 4500
        assert SaleItem.objects.get(pk=item.pk).quantity == 3


@pytest.mark.django_db
class TestCancelSaleRestitutesStock:
    """Cancelling restitutes the current-generation pending (ADR 0021).

    From the inventory's point of view, cancelling is removing every line of
    the Sale: the units it still has deducted walk back into the warehouse as
    one positive ``sale_cancellation`` movement per Product, and the balance
    returns to what it held before the sale deducted.
    """

    def test_cancel_should_restitute_the_pending_in_one_movement(self) -> None:
        """One sale line produces one cancellation movement of its pending."""
        admin = AdministratorFactory()
        vendor = VendorFactory()
        client = ClientFactory()
        product = ProductFactory(name="Papas Limón")
        level = activate_stock_control(product, count=10, actor=admin)
        sale = register_sale_with_lines(
            actor=vendor, client=client, lines=[(product, 3, 1500)]
        )
        level.refresh_from_db()
        assert level.quantity == 7

        cancel_sale(
            sale=sale,
            actor=vendor,
            reason=Sale.CancellationReason.VENTA_DUPLICADA,
        )

        level.refresh_from_db()
        assert level.quantity == 10
        movements = StockMovement.objects.filter(
            product=product, kind=StockMovement.Kind.SALE_CANCELLATION
        )
        assert movements.count() == 1
        movement = movements.get()
        assert movement.delta == 3
        assert movement.balance_after == 10
        assert movement.sale_id == sale.pk
        assert movement.actor_id == vendor.pk
        assert movement.control_generation == level.control_generation
        total = sum(
            StockMovement.objects.filter(product=product).values_list(
                "delta", flat=True
            )
        )
        assert total == level.quantity

    def test_cancel_of_a_modified_sale_should_restitute_the_net_pending(
        self,
    ) -> None:
        """The restitution is the net pending after the edit, not the original."""
        admin = AdministratorFactory()
        vendor = VendorFactory()
        client = ClientFactory()
        product = ProductFactory(name="Papas Limón")
        level = activate_stock_control(product, count=10, actor=admin)
        sale = register_sale_with_lines(
            actor=vendor, client=client, lines=[(product, 3, 1500)]
        )
        item = SaleItem.objects.get(sale=sale, product=product)
        modify_sale(
            sale=sale,
            actor=vendor,
            items=[{"item": item, "product": None, "quantity": 1}],
        )
        level.refresh_from_db()
        assert level.quantity == 9

        cancel_sale(
            sale=sale,
            actor=vendor,
            reason=Sale.CancellationReason.VENTA_DUPLICADA,
        )

        level.refresh_from_db()
        assert level.quantity == 10
        cancellation = StockMovement.objects.get(
            product=product, kind=StockMovement.Kind.SALE_CANCELLATION
        )
        assert cancellation.delta == 1
        assert cancellation.balance_after == 10
        assert (
            StockMovement.objects.filter(
                product=product, kind=StockMovement.Kind.SALE_MODIFICATION
            ).count()
            == 1
        )
        assert StockMovement.objects.filter(product=product).count() == 4
        total = sum(
            StockMovement.objects.filter(product=product).values_list(
                "delta", flat=True
            )
        )
        assert total == level.quantity


class TestModifySaleStockConcurrency:
    """A racing modification and confirmation can never drive a balance negative.

    Uses the real test database transactionally (``transaction=True``) so
    each worker talks to PostgreSQL over its own connection, mirroring the
    registration race of ticket 03. The two operations share one controlled
    Product and contend on its ``StockLevel`` row: the modification wants six
    more units and the confirmation five - eleven against the eight the shelf
    has - so under *any* serialization exactly one of them may land, the
    loser is refused as a whole, and the balance can never go below zero or
    lose the other writer's update.
    """

    @pytest.mark.django_db(transaction=True)
    def test_racing_modification_and_confirmation_should_never_drive_balance_negative(
        self,
    ) -> None:
        """Exactly one of the two lands and the ledger stays coherent."""
        sync_permission_catalog()
        admin = AdministratorFactory()
        vendor = VendorFactory()
        client = ClientFactory()
        product = ProductFactory(name="Papas Limón")
        level = activate_stock_control(product, count=10, actor=admin)
        sale = register_sale_with_lines(
            actor=vendor, client=client, lines=[(product, 2, 1500)]
        )
        level.refresh_from_db()
        assert level.quantity == 8

        barrier = Barrier(2)
        modified: list[int] = []
        registered: list[int] = []
        rejected: list[BaseException] = []
        unexpected: list[BaseException] = []

        def edit() -> None:
            connections.close_all()
            try:
                barrier.wait()
                target = SaleItem.objects.get(sale=sale, product=product)
                modify_sale(
                    sale=Sale.objects.get(pk=sale.pk),
                    actor=vendor,
                    items=[{"item": target, "product": None, "quantity": 8}],
                )
                modified.append(1)
            except InsufficientStockError as exc:
                rejected.append(exc)
            except BaseException as exc:  # pragma: no cover - unexpected
                unexpected.append(exc)
            finally:
                connections.close_all()

        def confirm() -> None:
            connections.close_all()
            try:
                barrier.wait()
                register_sale(
                    actor=vendor,
                    client=client,
                    items=[{"product": product, "quantity": 5}],
                )
                registered.append(1)
            except InsufficientStockError as exc:
                rejected.append(exc)
            except BaseException as exc:  # pragma: no cover - unexpected
                unexpected.append(exc)
            finally:
                connections.close_all()

        threads = [Thread(target=edit), Thread(target=confirm)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=60)

        assert not unexpected, f"unexpected failure (deadlock?): {unexpected}"
        assert not any(thread.is_alive() for thread in threads)
        assert len(modified) + len(registered) == 1, "exactly one may land"
        assert len(rejected) == 1, "the loser must be refused, not merged"

        level.refresh_from_db()
        assert level.quantity >= 0
        total = sum(
            StockMovement.objects.filter(product=product).values_list(
                "delta", flat=True
            )
        )
        assert total == level.quantity
        if modified:
            # The edit won: the confirmation was refused as a whole and no
            # second Sale exists to show for it.
            assert Sale.objects.count() == 1
            assert SaleItem.objects.get(sale=sale, product=product).quantity == 8
            assert Sale.objects.get(pk=sale.pk).version == 2
            assert level.quantity == 2
        else:
            # The confirmation won: the edit was refused whole, leaving the
            # line, the version and the balance exactly as they were.
            assert Sale.objects.count() == 2
            assert SaleItem.objects.get(sale=sale, product=product).quantity == 2
            assert Sale.objects.get(pk=sale.pk).version == 1
            assert level.quantity == 3
        assert StockMovement.objects.filter(
            product=product, kind=StockMovement.Kind.SALE_MODIFICATION
        ).count() == len(modified)
