"""Audit-wiring tests for the sales domain (ticket 11).

The sale lifecycle emits exactly the semantic rows (SALE_REGISTERED,
SALE_MODIFIED, SALE_CANCELLED) with the acting User as ``user`` and the
Sale as the ``entity``. ``register_sale`` records a single nulls row;
``modify_sale`` records one row per changed/new line; ``cancel_sale``
records a status transition; and no-op operations emit nothing.
"""

import pytest

from apps.accounts.tests.factories import VendorFactory
from apps.audit.models import AuditLog
from apps.customers.tests.factories import ClientFactory
from apps.pricing.models import PriceList
from apps.pricing.services import add_pricelist_item
from apps.products.tests.factories import ProductFactory
from apps.sales.models import Sale, SaleItem
from apps.sales.services import cancel_sale, modify_sale, register_sale


def _default_pricelist() -> PriceList:
    """Return the default PriceList seeded by the bootstrap migration."""
    return PriceList.objects.get(is_default=True)


@pytest.mark.django_db
class TestRegisterSaleAudit:
    """register_sale leaves exactly one SALE_REGISTERED row (the vendor acts)."""

    def test_register_should_record_single_row_with_actor_entity(self) -> None:
        """The Vendor is the actor; the Sale is the entity; fields are null."""
        vendor = VendorFactory()
        client = ClientFactory()
        product = ProductFactory()
        add_pricelist_item(client.price_list, product, 1500)
        sale = register_sale(
            actor=vendor,
            client=client,
            items=[{"product": product, "quantity": 2}],
        )
        rows = AuditLog.objects.filter(
            action=AuditLog.Action.SALE_REGISTERED,
            entity_type="sales.sale",
            entity_id=sale.pk,
        )
        assert rows.count() == 1
        row = rows.get()
        assert row.user_id == vendor.pk
        assert row.field is None
        assert row.old_value is None
        assert row.new_value is None

    def test_register_when_audit_fails_should_rollback_sale(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A failing audit write aborts the operation: no sale, no receipt."""
        from apps.audit.exceptions import AuditLogWriteError

        def explode(**_: object) -> AuditLog:
            raise AuditLogWriteError()

        vendor = VendorFactory()
        client = ClientFactory()
        product = ProductFactory()
        add_pricelist_item(client.price_list, product, 1500)
        monkeypatch.setattr(
            "apps.sales.services.log_action",
            explode,
        )
        with pytest.raises(AuditLogWriteError):
            register_sale(
                actor=vendor,
                client=client,
                items=[{"product": product, "quantity": 1}],
            )
        assert Sale.objects.count() == 0
        assert SaleItem.objects.count() == 0
        assert AuditLog.objects.filter(entity_type="sales.sale").count() == 0


@pytest.mark.django_db
class TestModifySaleAudit:
    """modify_sale records one SALE_MODIFIED row per changed/new line."""

    def _active_sale(self) -> tuple[Sale, object, object, object]:
        """Register an active one-line sale; return (sale, vendor, client, product)."""
        vendor = VendorFactory()
        client = ClientFactory()
        product = ProductFactory()
        add_pricelist_item(client.price_list, product, 1500)
        sale = register_sale(
            actor=vendor,
            client=client,
            items=[{"product": product, "quantity": 2}],
        )
        return sale, vendor, client, product

    def test_quantity_change_should_record_old_and_new(self) -> None:
        """Changing a line's quantity records the old->new quantity."""
        sale, vendor, _client, product = self._active_sale()
        item = SaleItem.objects.get(sale=sale, product=product)
        modify_sale(
            sale=sale,
            actor=vendor,
            items=[{"item": item, "product": None, "quantity": 5}],
        )
        rows = list(
            AuditLog.objects.filter(
                action=AuditLog.Action.SALE_MODIFIED, entity_id=sale.pk
            )
        )
        assert len(rows) == 1
        row = rows[0]
        assert row.user_id == vendor.pk
        assert row.field == f"item.{item.product_id}.quantity"
        assert (row.old_value, row.new_value) == ("2", "5")
        assert row.entity_type == "sales.sale"

    def test_new_line_should_record_quantity_and_unit_price(self) -> None:
        """Adding a product records quantity and unit_price against the product_id."""
        sale, vendor, client, _product = self._active_sale()
        existing = SaleItem.objects.get(sale=sale)
        new_product = ProductFactory()
        add_pricelist_item(client.price_list, new_product, 2000)
        modify_sale(
            sale=sale,
            actor=vendor,
            items=[
                {"item": existing, "product": None, "quantity": 2},
                {"item": None, "product": new_product, "quantity": 1},
            ],
        )
        rows = list(
            AuditLog.objects.filter(
                action=AuditLog.Action.SALE_MODIFIED, entity_id=sale.pk
            ).order_by("field")
        )
        assert len(rows) == 2
        by_field = {row.field: row.new_value for row in rows}
        assert by_field == {
            f"item.{new_product.pk}.quantity": "1",
            f"item.{new_product.pk}.unit_price": "2000",
        }
        assert all(row.user_id == vendor.pk for row in rows)
        for row in rows:
            assert row.entity_type == "sales.sale"

    def test_modify_when_nothing_changed_should_emit_no_rows(self) -> None:
        """Submitting the identical state is a no-op and records nothing."""
        sale, vendor, _client, product = self._active_sale()
        item = SaleItem.objects.get(sale=sale, product=product)
        assert sale.status == Sale.Status.ACTIVE
        modify_sale(
            sale=sale,
            actor=vendor,
            items=[{"item": item, "product": None, "quantity": item.quantity}],
        )
        assert sale.status == Sale.Status.ACTIVE
        assert (
            AuditLog.objects.filter(
                action=AuditLog.Action.SALE_MODIFIED, entity_id=sale.pk
            ).count()
            == 0
        )


@pytest.mark.django_db
class TestCancelSaleAudit:
    """cancel_sale records a status transition once per real cancellation."""

    def test_cancel_should_record_status_transition(self) -> None:
        """The previous status and 'cancelled' are both recorded."""
        vendor = VendorFactory()
        client = ClientFactory()
        product = ProductFactory()
        add_pricelist_item(client.price_list, product, 1500)
        sale = register_sale(
            actor=vendor,
            client=client,
            items=[{"product": product, "quantity": 1}],
        )
        cancel_sale(
            sale=sale,
            actor=vendor,
            reason=Sale.CancellationReason.ERROR_AL_REGISTRAR,
        )
        rows = AuditLog.objects.filter(
            action=AuditLog.Action.SALE_CANCELLED,
            entity_id=sale.pk,
            field="status",
        )
        assert rows.count() == 1
        row = rows.get()
        assert row.user_id == vendor.pk
        assert row.old_value == "active"
        assert row.new_value == "cancelled"
        assert row.entity_type == "sales.sale"

    def test_cancel_should_record_the_reason(self) -> None:
        """The reason is part of the record: an unexplained cancellation is
        not auditable."""
        vendor = VendorFactory()
        client = ClientFactory()
        product = ProductFactory()
        add_pricelist_item(client.price_list, product, 1500)
        sale = register_sale(
            actor=vendor,
            client=client,
            items=[{"product": product, "quantity": 1}],
        )

        cancel_sale(
            sale=sale,
            actor=vendor,
            reason=Sale.CancellationReason.OTHER,
            notes="El cliente devolvió la mercadería.",
        )

        rows = AuditLog.objects.filter(
            action=AuditLog.Action.SALE_CANCELLED, entity_id=sale.pk
        ).order_by("field")
        assert [row.field for row in rows] == [
            "cancel_notes",
            "cancel_reason",
            "status",
        ]
        by_field = {row.field: row for row in rows}
        assert by_field["cancel_reason"].new_value == Sale.CancellationReason.OTHER
        assert (
            by_field["cancel_notes"].new_value == "El cliente devolvió la mercadería."
        )

    def test_cancel_when_already_cancelled_should_emit_no_rows(self) -> None:
        """Cancelling a cancelled sale is a no-op and records nothing."""
        vendor = VendorFactory()
        client = ClientFactory()
        product = ProductFactory()
        add_pricelist_item(client.price_list, product, 1500)
        sale = register_sale(
            actor=vendor,
            client=client,
            items=[{"product": product, "quantity": 1}],
        )
        cancel_sale(
            sale=sale,
            actor=vendor,
            reason=Sale.CancellationReason.VENTA_DUPLICADA,
        )
        before = AuditLog.objects.filter(entity_type="sales.sale").count()
        cancel_sale(
            sale=sale,
            actor=vendor,
            reason=Sale.CancellationReason.VENTA_DUPLICADA,
        )
        assert AuditLog.objects.filter(entity_type="sales.sale").count() == before
