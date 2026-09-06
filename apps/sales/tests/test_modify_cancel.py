"""Tests for the sales modification and cancellation services.

``modify_sale`` applies a target state to an existing Sale in place
(ADR 0005): original SaleItems are preserved (only their quantity may
change - the frozen unit_price never recalculates, BR-005), new lines are
priced at modification time with the current resolution rules, and the
status moves to ``modified`` only on a genuine change. ``cancel_sale`` is
a status-only, idempotent transition that leaves items and Receipt
untouched. Both enforce ownership in the service layer (BR-007 / FR-021):
a Vendor may only act on their own Sales unless they hold Administrator
powers.
"""

from decimal import Decimal
from typing import Any

import pytest
from django.contrib.auth.models import Group

from apps.accounts.models import User
from apps.accounts.tests.factories import AdminFactory, VendorFactory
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
    CannotRemoveExistingSaleItemError,
    InactiveProductForSaleError,
    ProductAlreadyInSaleError,
    SaleNotOwnedByVendorError,
)
from apps.sales.models import Receipt, Sale, SaleItem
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
    vendor: User,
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
        vendor=vendor,
        client=client,
        items=[
            {"product": product, "quantity": quantity}
            for product, quantity, _price in lines
        ],
        render_snapshot=lambda _sale: "<p>receipt</p>",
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
            vendor=vendor, client=client, lines=[(product, 1, 1500)]
        )
        assert sale.status == Sale.Status.ACTIVE

        cancel_sale(sale=sale, actor=vendor)

        assert sale.status == Sale.Status.CANCELLED

    def test_cancel_should_be_idempotent_when_already_cancelled(self) -> None:
        """Cancelling an already-cancelled Sale is a no-op, never an error."""
        vendor = VendorFactory()
        client = ClientFactory()
        product = ProductFactory()
        sale = _register_active_sale(
            vendor=vendor, client=client, lines=[(product, 1, 1500)]
        )
        cancel_sale(sale=sale, actor=vendor)

        again = cancel_sale(sale=sale, actor=vendor)

        assert again.status == Sale.Status.CANCELLED

    def test_cancel_should_reject_when_vendor_is_not_owner(self) -> None:
        """Another Vendor cannot cancel a Sale they did not register (BR-007)."""
        vendor = VendorFactory()
        other_vendor = VendorFactory()
        client = ClientFactory()
        product = ProductFactory()
        sale = _register_active_sale(
            vendor=vendor, client=client, lines=[(product, 1, 1500)]
        )

        with pytest.raises(SaleNotOwnedByVendorError):
            cancel_sale(sale=sale, actor=other_vendor)

        assert Sale.objects.get(pk=sale.pk).status == Sale.Status.ACTIVE

    def test_cancel_should_allow_administrator_to_cancel_any_sale(self) -> None:
        """A superuser Administrator may cancel any Vendor's Sale (FR-021)."""
        vendor = VendorFactory()
        admin = AdminFactory()
        client = ClientFactory()
        product = ProductFactory()
        sale = _register_active_sale(
            vendor=vendor, client=client, lines=[(product, 1, 1500)]
        )

        cancel_sale(sale=sale, actor=admin)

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
            vendor=vendor, client=client, lines=[(product, 1, 1500)]
        )

        cancel_sale(sale=sale, actor=group_admin)

        assert sale.status == Sale.Status.CANCELLED

    def test_cancel_should_not_touch_sale_items_or_receipt(self) -> None:
        """Cancellation keeps the items (frozen prices) and the Receipt."""
        vendor = VendorFactory()
        client = ClientFactory()
        product = ProductFactory()
        sale = _register_active_sale(
            vendor=vendor, client=client, lines=[(product, 2, 1500)]
        )
        item = SaleItem.objects.get(sale=sale, product=product)
        receipt = Receipt.objects.get(sale=sale)

        cancel_sale(sale=sale, actor=vendor)

        item.refresh_from_db()
        receipt.refresh_from_db()
        assert item.quantity == 2
        assert item.unit_price == Decimal("1500")
        assert Receipt.objects.filter(sale=sale).exists()

    def test_cancel_should_set_status_to_cancelled_for_modified_sale(self) -> None:
        """A modified Sale can be cancelled and becomes read-only."""
        vendor = VendorFactory()
        client = ClientFactory()
        product = ProductFactory()
        sale = _register_active_sale(
            vendor=vendor, client=client, lines=[(product, 2, 1500)]
        )
        item = SaleItem.objects.get(sale=sale, product=product)
        modify_sale(
            sale=sale,
            actor=vendor,
            items=[{"item": item, "product": None, "quantity": 3}],
        )
        sale.refresh_from_db()
        assert sale.status == Sale.Status.MODIFIED

        cancel_sale(sale=sale, actor=vendor)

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
            vendor=vendor, client=client, lines=[(product, 2, 1500)]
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
            vendor=vendor, client=client, lines=[(product, 2, 1500)]
        )
        item = SaleItem.objects.get(sale=sale, product=product)

        sale = modify_sale(
            sale=sale,
            actor=admin,
            items=[{"item": item, "product": None, "quantity": 3}],
        )

        assert sale.status == Sale.Status.MODIFIED
        assert sale.total == Decimal("4500")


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
            vendor=vendor,
            client=client,
            lines=[(product1, 2, 1500), (product2, 1, 2000)],
        )
        item1 = SaleItem.objects.get(sale=sale, product=product1)
        item2 = SaleItem.objects.get(sale=sale, product=product2)
        assert sale.total == Decimal("5000")

        sale = modify_sale(
            sale=sale,
            actor=vendor,
            items=[
                {"item": item1, "product": None, "quantity": 3},
                {"item": item2, "product": None, "quantity": 1},
            ],
        )

        assert sale.status == Sale.Status.MODIFIED
        assert sale.total == Decimal("6500")

    def test_modify_should_not_change_status_when_nothing_changed(self) -> None:
        """Submitting the identical state leaves status and total untouched."""
        vendor = VendorFactory()
        client = ClientFactory()
        product1 = ProductFactory()
        sale = _register_active_sale(
            vendor=vendor, client=client, lines=[(product1, 2, 1500)]
        )
        item1 = SaleItem.objects.get(sale=sale, product=product1)

        sale = modify_sale(
            sale=sale,
            actor=vendor,
            items=[{"item": item1, "product": None, "quantity": 2}],
        )

        assert sale.status == Sale.Status.ACTIVE
        assert sale.total == Decimal("3000")

    def test_modify_should_freeze_original_unit_price(self) -> None:
        """Edited lines keep their frozen registration price (BR-005)."""
        vendor = VendorFactory()
        client = ClientFactory()
        product = ProductFactory()
        sale = _register_active_sale(
            vendor=vendor, client=client, lines=[(product, 2, 1500)]
        )
        item = SaleItem.objects.get(sale=sale, product=product)

        modify_sale(
            sale=sale,
            actor=vendor,
            items=[{"item": item, "product": None, "quantity": 5}],
        )

        updated = SaleItem.objects.get(sale=sale, product=product)
        assert updated.quantity == 5
        assert updated.unit_price == Decimal("1500")
        assert updated.subtotal == Decimal("7500")

    def test_modify_should_add_new_product_with_current_price(self) -> None:
        """A new line is priced at modification time and the total recomputes."""
        vendor = VendorFactory()
        client = ClientFactory()
        product1 = ProductFactory()
        product2 = ProductFactory()
        sale = _register_active_sale(
            vendor=vendor, client=client, lines=[(product1, 2, 1500)]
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
        assert sale.total == Decimal("5000")
        new_item = SaleItem.objects.get(sale=sale, product=product2)
        assert new_item.quantity == 1
        assert new_item.unit_price == Decimal("2000")

    def test_modify_should_reject_adding_inactive_product(self) -> None:
        """A deactivated Product cannot be newly added to a Sale."""
        vendor = VendorFactory()
        client = ClientFactory()
        product1 = ProductFactory()
        product2 = ProductFactory()
        sale = _register_active_sale(
            vendor=vendor, client=client, lines=[(product1, 2, 1500)]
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
        """A deactivated Product already on the Sale stays as historical content.

        The inactive-product rule only restricts newly added lines: a Product
        that was part of the registered Sale remains editable (its quantity
        can change) even after deactivation, per ticket 09 / US 45.
        """
        vendor = VendorFactory()
        client = ClientFactory()
        product = ProductFactory()
        sale = _register_active_sale(
            vendor=vendor, client=client, lines=[(product, 2, 1500)]
        )
        item = SaleItem.objects.get(sale=sale, product=product)
        deactivate_product(product)

        sale = modify_sale(
            sale=sale,
            actor=vendor,
            items=[{"item": item, "product": None, "quantity": 4}],
        )

        assert sale.status == Sale.Status.MODIFIED
        assert sale.total == Decimal("6000")
        updated = SaleItem.objects.get(sale=sale, product=product)
        assert updated.quantity == 4
        assert updated.unit_price == Decimal("1500")

    def test_modify_should_reject_adding_product_already_in_sale(self) -> None:
        """A Product already on the Sale cannot be added as a new line."""
        vendor = VendorFactory()
        client = ClientFactory()
        product = ProductFactory()
        sale = _register_active_sale(
            vendor=vendor, client=client, lines=[(product, 2, 1500)]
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

    def test_modify_should_reject_removing_original_item(self) -> None:
        """Dropping an original SaleItem from the target state is rejected."""
        vendor = VendorFactory()
        client = ClientFactory()
        product1 = ProductFactory()
        product2 = ProductFactory()
        sale = _register_active_sale(
            vendor=vendor,
            client=client,
            lines=[(product1, 2, 1500), (product2, 1, 2000)],
        )
        item1 = SaleItem.objects.get(sale=sale, product=product1)

        with pytest.raises(CannotRemoveExistingSaleItemError):
            modify_sale(
                sale=sale,
                actor=vendor,
                items=[{"item": item1, "product": None, "quantity": 2}],
            )

        assert Sale.objects.get(pk=sale.pk).status == Sale.Status.ACTIVE

    def test_modify_should_reject_cancelled_sale(self) -> None:
        """A cancelled Sale is read-only and cannot be modified."""
        vendor = VendorFactory()
        client = ClientFactory()
        product = ProductFactory()
        sale = _register_active_sale(
            vendor=vendor, client=client, lines=[(product, 2, 1500)]
        )
        item = SaleItem.objects.get(sale=sale, product=product)
        cancel_sale(sale=sale, actor=vendor)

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
            vendor=vendor, client=client, lines=[(product, 2, 1500)]
        )
        item = SaleItem.objects.get(sale=sale, product=product)

        result = modify_sale(
            sale=sale,
            actor=vendor,
            items=[{"item": item, "product": None, "quantity": 2}],
        )

        assert result.status == Sale.Status.ACTIVE
        assert result.total == Decimal("3000")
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
            vendor=vendor,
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

        assert sale.total == Decimal("8500")
        refreshed = Sale.objects.get(pk=sale.pk)
        computed = sum(
            (item.unit_price * item.quantity for item in refreshed.items.all()),
            Decimal("0"),
        )
        assert refreshed.total == computed
        assert refreshed.total == Decimal("8500")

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
            vendor=vendor,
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
        assert item_a.subtotal == Decimal("3000")
        sale.refresh_from_db()
        assert sale.total == Decimal("3000")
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
            vendor=vendor, client=client, lines=[(product1, 2, 1500)]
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
        assert new_item.unit_price == Decimal("2000")
        assert sale.total == Decimal("5000")

    def test_modify_should_reject_when_new_product_has_no_price(self) -> None:
        """A Product without a resolvable price cannot be added (BR-006)."""
        vendor = VendorFactory()
        client = ClientFactory()
        product1 = ProductFactory()
        product3 = ProductFactory()
        sale = _register_active_sale(
            vendor=vendor, client=client, lines=[(product1, 2, 1500)]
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
            vendor=vendor,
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
        assert updated_a.unit_price == Decimal("1000"), "Existing line frozen"
        assert updated_a.quantity == 4
        assert updated_a.subtotal == Decimal("4000")
        assert new_b.unit_price == Decimal("2000"), "New line uses current price"
        assert new_b.quantity == 1
        assert new_b.subtotal == Decimal("2000")
        assert sale.total == Decimal("6000")
