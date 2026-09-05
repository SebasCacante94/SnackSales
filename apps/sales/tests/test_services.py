"""Tests for the sales services (ticket 07).

``register_sale`` is the canonical atomic multi-model write of the system
(ADR 0003): it creates the Sale, its SaleItems (with prices frozen at
confirmation time, BR-005), and the Receipt with a sequential YYYY-NNNNN
number - all in one transaction. These tests cover the happy path, price
resolution and freezing, receipt numbering including a real concurrency
race, and the rejection paths (inactive client, unresolvable price,
invalid item input).
"""

import datetime
import threading
from decimal import Decimal
from unittest.mock import patch

import pytest
from django.db import IntegrityError, connections
from django.utils import timezone

from apps.accounts.tests.factories import VendorFactory
from apps.customers.services import deactivate_client
from apps.customers.tests.factories import ClientFactory
from apps.pricing.exceptions import UnresolvablePriceError
from apps.pricing.models import DEFAULT_PRICELIST_NAME, PriceList
from apps.pricing.services import (
    add_pricelist_item,
    create_pricelist,
    update_pricelist_item,
)
from apps.products.tests.factories import ProductFactory
from apps.sales.exceptions import (
    EmptySaleItemsError,
    InactiveClientError,
    InvalidQuantityError,
)
from apps.sales.models import Receipt, ReceiptSequence, Sale, SaleItem
from apps.sales.services import register_sale


def _default_pricelist() -> PriceList:
    """Return the default PriceList seeded by the bootstrap migration."""
    return PriceList.objects.get(is_default=True)


def _ensure_default_pricelist() -> PriceList:
    """Ensure exactly one active default PriceList exists and return it.

    Django's ``TransactionTestCase`` flushes the whole database after every
    ``transaction=True`` test, so the migration-seeded default is absent when
    such a test runs. Mirror the reconciliation pattern the pricing quota
    tests use: build the default from scratch here instead of assuming the
    seed survived.
    """
    PriceList.objects.exclude(is_default=True).delete()
    default = PriceList.objects.filter(is_default=True).first()
    if default is None:
        default = PriceList.objects.create(
            name=DEFAULT_PRICELIST_NAME, is_default=True, is_active=True
        )
    else:
        default.is_active = True
        default.save(update_fields=["is_active"])
    return default


def _current_year() -> int:
    """Return the current calendar year in the configured timezone."""
    return timezone.localtime(timezone.now()).year


@pytest.mark.django_db
class TestRegisterSale:
    """Tests for the atomic sale registration service."""

    def test_register_should_create_sale_items_and_receipt_atomically(
        self,
    ) -> None:
        """A confirmed sale creates Sale + SaleItems + Receipt in one go."""
        vendor = VendorFactory()
        client = ClientFactory()
        chip1 = ProductFactory(name="Papas Limón")
        chip2 = ProductFactory(name="Papas BBQ")
        add_pricelist_item(client.price_list, chip1, 1500)
        add_pricelist_item(client.price_list, chip2, 2000)
        year = _current_year()

        sale = register_sale(
            vendor=vendor,
            client=client,
            items=[
                {"product": chip1, "quantity": 2},
                {"product": chip2, "quantity": 1},
            ],
            render_snapshot=lambda _s: "<p>comprobante</p>",
        )

        assert Sale.objects.count() == 1
        assert sale.status == Sale.Status.ACTIVE
        assert sale.client_id == client.pk
        assert sale.vendor_id == vendor.pk
        assert sale.total == Decimal("5000")

        by_product = {item.product_id: item for item in sale.items.all()}
        assert set(by_product) == {chip1.pk, chip2.pk}
        assert by_product[chip1.pk].quantity == 2
        assert by_product[chip1.pk].unit_price == Decimal("1500")
        assert by_product[chip1.pk].subtotal == Decimal("3000")
        assert by_product[chip2.pk].quantity == 1
        assert by_product[chip2.pk].unit_price == Decimal("2000")
        assert by_product[chip2.pk].subtotal == Decimal("2000")

        receipt = sale.receipt
        assert receipt.sale_id == sale.pk
        assert receipt.number == f"{year}-00001"
        assert receipt.html_content == "<p>comprobante</p>"
        assert ReceiptSequence.objects.get(year=year).last_number == 1

    def test_register_should_use_client_pricelist_over_default(self) -> None:
        """The Client's assigned list price wins over the default's."""
        vendor = VendorFactory()
        product = ProductFactory()
        client_list = create_pricelist(name="Lista del Cliente")
        add_pricelist_item(client_list, product, 1500)
        add_pricelist_item(_default_pricelist(), product, 2000)
        client = ClientFactory(price_list=client_list)

        sale = register_sale(
            vendor=vendor,
            client=client,
            items=[{"product": product, "quantity": 1}],
        )

        item = SaleItem.objects.get(sale=sale, product=product)
        assert item.unit_price == Decimal("1500")

    def test_register_should_fallback_to_default_pricelist_price(self) -> None:
        """A product missing from the Client's list prices from the default."""
        vendor = VendorFactory()
        product = ProductFactory()
        client_list = create_pricelist(name="Lista del Cliente")
        add_pricelist_item(_default_pricelist(), product, 2000)
        client = ClientFactory(price_list=client_list)

        sale = register_sale(
            vendor=vendor,
            client=client,
            items=[{"product": product, "quantity": 1}],
        )

        item = SaleItem.objects.get(sale=sale, product=product)
        assert item.unit_price == Decimal("2000")

    def test_register_should_freeze_unit_price_after_pricelist_change(
        self,
    ) -> None:
        """SaleItem unit_price never recalculates from later price changes."""
        vendor = VendorFactory()
        client = ClientFactory()
        product = ProductFactory()
        item_row = add_pricelist_item(client.price_list, product, 1500)

        sale = register_sale(
            vendor=vendor,
            client=client,
            items=[{"product": product, "quantity": 2}],
        )

        sale_item = SaleItem.objects.get(sale=sale, product=product)
        assert sale_item.unit_price == Decimal("1500")

        update_pricelist_item(item_row, product=product, price=1800)
        sale_item.refresh_from_db()
        assert sale_item.unit_price == Decimal("1500")

    def test_register_should_generate_sequential_receipt_numbers(self) -> None:
        """Each registration consumes the next number for the current year."""
        vendor = VendorFactory()
        client = ClientFactory()
        product = ProductFactory()
        add_pricelist_item(client.price_list, product, 1500)
        year = _current_year()

        first = register_sale(
            vendor=vendor,
            client=client,
            items=[{"product": product, "quantity": 1}],
        )
        second = register_sale(
            vendor=vendor,
            client=client,
            items=[{"product": product, "quantity": 2}],
        )

        assert first.receipt.number == f"{year}-00001"
        assert second.receipt.number == f"{year}-00002"
        assert ReceiptSequence.objects.get(year=year).last_number == 2

    def test_register_when_year_differs_should_generate_independent_sequences(
        self,
    ) -> None:
        """Sales in different years produce independent receipt sequences."""
        vendor = VendorFactory()
        client = ClientFactory()
        product = ProductFactory()
        add_pricelist_item(client.price_list, product, 1500)
        current_year = _current_year()

        sale_2026 = register_sale(
            vendor=vendor,
            client=client,
            items=[{"product": product, "quantity": 1}],
        )

        fake_2027 = datetime.datetime(
            2027, 6, 15, 10, 0, 0, tzinfo=timezone.get_current_timezone()
        )
        with patch("apps.sales.services.timezone.localtime", return_value=fake_2027):
            sale_2027 = register_sale(
                vendor=vendor,
                client=client,
                items=[{"product": product, "quantity": 1}],
            )

        assert sale_2026.receipt.number == f"{current_year}-00001"
        assert sale_2027.receipt.number == "2027-00001"
        assert ReceiptSequence.objects.get(year=current_year).last_number == 1
        assert ReceiptSequence.objects.get(year=2027).last_number == 1

    def test_register_when_client_inactive_should_raise_and_persist_nothing(
        self,
    ) -> None:
        """A client deactivated between selection and confirmation blocks."""
        vendor = VendorFactory()
        client = ClientFactory()
        product = ProductFactory()
        add_pricelist_item(client.price_list, product, 1500)
        deactivate_client(client)

        with pytest.raises(InactiveClientError):
            register_sale(
                vendor=vendor,
                client=client,
                items=[{"product": product, "quantity": 1}],
            )

        assert not Sale.objects.exists()
        assert not Receipt.objects.exists()
        assert not ReceiptSequence.objects.exists()

    def test_register_when_price_missing_should_raise_and_rollback(
        self,
    ) -> None:
        """A product without resolvable price fails atomically (BR-006)."""
        vendor = VendorFactory()
        client = ClientFactory()
        product = ProductFactory()

        with pytest.raises(UnresolvablePriceError):
            register_sale(
                vendor=vendor,
                client=client,
                items=[{"product": product, "quantity": 1}],
            )

        assert not Sale.objects.exists()
        assert not Receipt.objects.exists()
        assert not ReceiptSequence.objects.exists()

    def test_register_when_quantity_invalid_should_raise_and_persist_nothing(
        self,
    ) -> None:
        """A non-positive quantity is rejected before any write."""
        vendor = VendorFactory()
        client = ClientFactory()
        product = ProductFactory()
        add_pricelist_item(client.price_list, product, 1500)

        with pytest.raises(InvalidQuantityError):
            register_sale(
                vendor=vendor,
                client=client,
                items=[{"product": product, "quantity": 0}],
            )

        assert not Sale.objects.exists()
        assert not ReceiptSequence.objects.exists()

    def test_register_when_quantity_is_boolean_should_raise(self) -> None:
        """A boolean quantity (True/False) is rejected despite being an int subclass."""
        vendor = VendorFactory()
        client = ClientFactory()
        product = ProductFactory()
        add_pricelist_item(client.price_list, product, 1500)

        with pytest.raises(InvalidQuantityError):
            register_sale(
                vendor=vendor,
                client=client,
                items=[{"product": product, "quantity": True}],
            )

        assert not Sale.objects.exists()
        assert not ReceiptSequence.objects.exists()

    def test_register_when_items_empty_should_raise_and_persist_nothing(
        self,
    ) -> None:
        """A sale without products has no meaning and is rejected."""
        vendor = VendorFactory()
        client = ClientFactory()

        with pytest.raises(EmptySaleItemsError):
            register_sale(vendor=vendor, client=client, items=[])

        assert not Sale.objects.exists()
        assert not ReceiptSequence.objects.exists()

    def test_register_when_product_duplicated_should_raise_integrity_error(
        self,
    ) -> None:
        """A Product may appear only once per Sale (unique sale+product)."""
        vendor = VendorFactory()
        client = ClientFactory()
        product = ProductFactory()
        add_pricelist_item(client.price_list, product, 1500)

        with pytest.raises(IntegrityError):
            register_sale(
                vendor=vendor,
                client=client,
                items=[
                    {"product": product, "quantity": 1},
                    {"product": product, "quantity": 2},
                ],
            )

        assert not Sale.objects.exists()


@pytest.mark.django_db
class TestRegisterSaleAtomicity:
    """Atomicity guarantees: if anything fails mid-operation, nothing persists."""

    def test_snapshot_failure_rolls_back_everything(self) -> None:
        """A render_snapshot failure rolls back Sale, SaleItems, Receipt, and
        receipt sequence number — nothing is left in the database.
        """

        def _explode(_sale: Sale) -> str:
            raise RuntimeError("rendering boom")

        vendor = VendorFactory()
        client = ClientFactory()
        product = ProductFactory()
        add_pricelist_item(client.price_list, product, 1500)

        with pytest.raises(RuntimeError, match="rendering boom"):
            register_sale(
                vendor=vendor,
                client=client,
                items=[{"product": product, "quantity": 2}],
                render_snapshot=_explode,
            )

        assert not Sale.objects.exists()
        assert not SaleItem.objects.exists()
        assert not Receipt.objects.exists()
        assert not ReceiptSequence.objects.exists()

    def test_callable_receives_the_persisted_sale(self) -> None:
        """The render_snapshot callable receives the persisted Sale and is
        called inside the atomic block."""
        captured_sales: list[Sale] = []

        def _capture(sale: Sale) -> str:
            captured_sales.append(sale)
            return "<p>ok</p>"

        vendor = VendorFactory()
        client = ClientFactory()
        product = ProductFactory()
        add_pricelist_item(client.price_list, product, 1500)

        sale = register_sale(
            vendor=vendor,
            client=client,
            items=[{"product": product, "quantity": 1}],
            render_snapshot=_capture,
        )

        assert len(captured_sales) == 1
        assert captured_sales[0].pk == sale.pk
        assert sale.receipt.html_content == "<p>ok</p>"


class TestReceiptNumberConcurrency:
    """Receipt numbering is safe under real concurrent registrations.

    Uses the real test database transactionally (``transaction=True``) so
    each worker thread talks to PostgreSQL over its own connection, exactly
    like concurrent HTTP requests. Each thread registers for its own Client,
    so the only shared write the threads contend on is the ``ReceiptSequence``
    row: its ``SELECT ... FOR UPDATE`` (ADR 0003) serializes number
    consumption, so N overlapping registrations must produce exactly the
    numbers 00001..0000N.
    """

    @pytest.mark.django_db(transaction=True)
    def test_concurrent_registrations_should_number_receipts_uniquely(
        self,
    ) -> None:
        """Racing registrations consume every number exactly once."""
        Sale.objects.all().delete()
        ReceiptSequence.objects.all().delete()
        default = _ensure_default_pricelist()
        vendor = VendorFactory()
        clients = [ClientFactory(price_list=default) for _ in range(4)]
        product = ProductFactory()
        add_pricelist_item(default, product, 1500)

        count = len(clients)
        barrier = threading.Barrier(count)
        thread_errors: list[BaseException] = []

        def register(index: int) -> None:
            connections.close_all()
            try:
                barrier.wait()
                register_sale(
                    vendor=vendor,
                    client=clients[index],
                    items=[{"product": product, "quantity": index + 1}],
                )
            except BaseException as exc:  # pragma: no cover - unexpected
                thread_errors.append(exc)
            finally:
                connections.close_all()

        try:
            threads = [
                threading.Thread(target=register, args=(i,)) for i in range(count)
            ]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join(timeout=60)

            assert not thread_errors
            assert not any(thread.is_alive() for thread in threads)

            year = _current_year()
            sequence = ReceiptSequence.objects.get(year=year)
            assert sequence.last_number == count
            receipts = list(Receipt.objects.order_by("number"))
            assert len(receipts) == count
            numbers = [int(receipt.number.split("-", 1)[1]) for receipt in receipts]
            assert sorted(numbers) == list(range(1, count + 1))
        finally:
            Sale.objects.all().delete()
            ReceiptSequence.objects.all().delete()
            for client in clients:
                client.delete()
            vendor.delete()
            product.delete()
