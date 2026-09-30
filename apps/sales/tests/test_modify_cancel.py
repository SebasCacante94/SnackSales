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
"""

from concurrent.futures import ThreadPoolExecutor
from typing import Any

import pytest
from django.contrib.auth.models import Group
from django.db import connections

from apps.accounts.models import User
from apps.accounts.permissions import sync_permission_catalog
from apps.accounts.tests.factories import (
    AdminFactory,
    UserFactory,
    VendorFactory,
)
from apps.customers.models import Client
from apps.customers.tests.factories import ClientFactory
from apps.pricing.exceptions import UnresolvablePriceError
from apps.pricing.models import PriceList, PriceListItem
from apps.pricing.services import (
    add_pricelist_item,
    create_pricelist,
    update_pricelist_item,
)
from apps.products.services import deactivate_product
from apps.products.tests.factories import ProductFactory
from apps.sales.exceptions import (
    CannotModifyCancelledSaleError,
    EmptySaleItemsError,
    InactiveProductForSaleError,
    InvalidCancellationReasonError,
    ProductAlreadyInSaleError,
    QuantityAboveMaximumError,
    SaleNotOwnedByVendorError,
    SaleOperationNotPermittedError,
    SaleVersionConflictError,
)
from apps.sales.models import (
    MAX_ITEM_QUANTITY,
    Receipt,
    ReceiptSequence,
    Sale,
    SaleItem,
)
from apps.sales.services import (
    ADMINISTRATOR_GROUP_NAME,
    cancel_sale,
    is_administrator,
    modify_sale,
    register_sale,
)


def _default_pricelist() -> PriceList:
    """Return the default PriceList seeded by the bootstrap migration."""
    return PriceList.objects.get(is_default=True)


def _register_active_sale(
    *,
    actor: User,
    client: Client,
    lines: list[tuple[Any, int, int]],
) -> Sale:
    """Register an active Sale through the service, pricing its product lines.

    Each tuple in ``lines`` is ``(product, quantity, price)``; the price is
    added to the Client's assigned PriceList so resolution succeeds at
    registration time (BR-006). Tests use the service path rather than
    ``SaleFactory`` so the Sale comes with items, a frozen unit_price, an
    atomic Receipt, and the resulting receipt sequence (ADR 0003). The
    product slot is typed loosely because factory-boy models are statically
    their factory class; at runtime it is always a ``Product``.
    """
    for product, _quantity, price in lines:
        add_pricelist_item(client.price_list, product, price)
    return register_sale(
        actor=actor,
        client=client,
        items=[
            {"product": product, "quantity": quantity}
            for product, quantity, _price in lines
        ],
    )


@pytest.mark.django_db
class TestIsAdministrator:
    """Membership of administrator powers over sales (superuser or group)."""

    def test_is_administrator_when_superuser_should_return_true(self) -> None:
        """A superuser always holds administrator powers."""
        admin = AdminFactory()

        assert is_administrator(admin) is True

    def test_is_administrator_when_not_superuser_should_return_false(self) -> None:
        """A plain Vendor without the Administrador group is not an administrator."""
        vendor = VendorFactory()

        assert is_administrator(vendor) is False

    def test_is_administrator_when_in_administrator_group_should_return_true(
        self,
    ) -> None:
        """Membership in the Administrador group grants administrator powers."""
        group, _ = Group.objects.get_or_create(name=ADMINISTRATOR_GROUP_NAME)
        vendor = VendorFactory(groups=[group])

        assert is_administrator(vendor) is True

    def test_is_administrator_when_in_other_group_should_return_false(self) -> None:
        """A non-administrator group does not grant administrator powers."""
        group = Group.objects.create(name="Otro grupo")
        vendor = VendorFactory(groups=[group])

        assert is_administrator(vendor) is False


@pytest.mark.django_db
class TestCancelSale:
    """Cancellation is a status-only, idempotent, ownership-checked move."""

    def test_cancel_should_set_status_to_cancelled(self) -> None:
        """An active Sale becomes cancelled after the owning Vendor cancels it."""
        vendor = VendorFactory()
        client = ClientFactory()
        product = ProductFactory()
        sale = _register_active_sale(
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
        sale = _register_active_sale(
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
        sale = _register_active_sale(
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
        sale = _register_active_sale(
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
        group, _ = Group.objects.get_or_create(name=ADMINISTRATOR_GROUP_NAME)
        group_admin = VendorFactory(groups=[group])
        client = ClientFactory()
        product = ProductFactory()
        sale = _register_active_sale(
            actor=vendor, client=client, lines=[(product, 1, 1500)]
        )

        cancel_sale(
            sale=sale, actor=group_admin, reason=Sale.CancellationReason.VENTA_DUPLICADA
        )

        assert sale.status == Sale.Status.CANCELLED

    def test_cancel_should_not_touch_sale_items_or_receipt(self) -> None:
        """Cancellation keeps the items (frozen prices) and the Receipt."""
        vendor = VendorFactory()
        client = ClientFactory()
        product = ProductFactory()
        sale = _register_active_sale(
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
        sale = _register_active_sale(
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
        sale = _register_active_sale(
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
        sale = _register_active_sale(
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
        sale = _register_active_sale(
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
        sale = _register_active_sale(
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
        sale = _register_active_sale(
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
        sale = _register_active_sale(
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
        sale = _register_active_sale(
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
        sale = _register_active_sale(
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
        sale = _register_active_sale(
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
        sale = _register_active_sale(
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
        sale = _register_active_sale(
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
        sale = _register_active_sale(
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
        sale = _register_active_sale(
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
        sale = _register_active_sale(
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
        sale = _register_active_sale(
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
        sale = _register_active_sale(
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
        sale = _register_active_sale(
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
        sale = _register_active_sale(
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
        sale = _register_active_sale(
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

        sale = _register_active_sale(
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
class TestModifySalePermissions:
    """The catalog codename is the authority, not the visibility of a button."""

    def test_modify_should_reject_when_actor_lacks_sales_update(self) -> None:
        """A User without ``sales.update`` is denied at the service call."""
        vendor = VendorFactory()
        outsider = UserFactory()
        client = ClientFactory()
        product = ProductFactory()
        sale = _register_active_sale(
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

        assert excinfo.value.codename == "sales.update"
        assert SaleItem.objects.get(sale=sale, product=product).quantity == 2

    def test_modify_should_allow_owner_holding_sales_update(self) -> None:
        """The base ``Usuario general`` grant is enough for a Vendor to edit."""
        vendor = VendorFactory()
        client = ClientFactory()
        product = ProductFactory()
        sale = _register_active_sale(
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
        sale = _register_active_sale(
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
        sale = _register_active_sale(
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
        sale = _register_active_sale(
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
        sale = _register_active_sale(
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
        sale = _register_active_sale(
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
        sale = _register_active_sale(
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
        sale = _register_active_sale(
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
        sale = _register_active_sale(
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
        sale = _register_active_sale(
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
        sale = _register_active_sale(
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
        sale = _register_active_sale(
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
        sale = _register_active_sale(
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
        sale = _register_active_sale(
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
        sale = _register_active_sale(
            actor=vendor, client=client, lines=[(product, 1, 1500)]
        )
        outsider.groups.clear()

        with pytest.raises(SaleOperationNotPermittedError) as excinfo:
            cancel_sale(
                sale=sale,
                actor=outsider,
                reason=Sale.CancellationReason.VENTA_DUPLICADA,
            )

        assert excinfo.value.codename == "sales.cancel"
        assert Sale.objects.get(pk=sale.pk).status == Sale.Status.ACTIVE
