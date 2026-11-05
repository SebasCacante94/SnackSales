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
from unittest.mock import patch

import pytest
from django.db import IntegrityError, OperationalError, connections, transaction
from django.utils import timezone

from apps.accounts.permissions import sync_permission_catalog
from apps.accounts.tests.factories import AdministratorFactory, VendorFactory
from apps.audit.models import AuditLog
from apps.customers.models import Client
from apps.customers.services import deactivate_client
from apps.customers.tests.factories import ClientFactory
from apps.inventory.exceptions import InsufficientStockError, StockContentionError
from apps.inventory.models import StockLevel, StockMovement
from apps.inventory.services import activate_stock_control
from apps.pricing.exceptions import UnresolvablePriceError
from apps.pricing.models import DEFAULT_PRICELIST_NAME, PriceList, PriceListItem
from apps.pricing.services import (
    add_pricelist_item,
    create_pricelist,
    update_pricelist_item,
)
from apps.pricing.tests.factories import default_price_list
from apps.products.models import Product
from apps.products.services import deactivate_product
from apps.products.tests.factories import ProductFactory
from apps.sales.exceptions import (
    ConfirmationAttemptNotOwnedError,
    EmptySaleItemsError,
    InactiveClientError,
    InactiveProductForSaleError,
    InvalidQuantityError,
    QuantityAboveMaximumError,
)
from apps.sales.models import (
    MAX_ITEM_QUANTITY,
    Receipt,
    ReceiptSequence,
    Sale,
    SaleConfirmationAttempt,
    SaleItem,
)
from apps.sales.services import (
    addable_products_for_sale,
    begin_confirmation_attempt,
    current_price_for,
    register_sale,
    require_active_client,
    sale_cart_summary_for,
)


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
            actor=vendor,
            client=client,
            items=[
                {"product": chip1, "quantity": 2},
                {"product": chip2, "quantity": 1},
            ],
        )

        assert Sale.objects.count() == 1
        assert sale.status == Sale.Status.ACTIVE
        assert sale.client_id == client.pk
        assert sale.vendor_id == vendor.pk
        assert sale.total == 5000

        by_product = {item.product_id: item for item in sale.items.all()}
        assert set(by_product) == {chip1.pk, chip2.pk}
        assert by_product[chip1.pk].quantity == 2
        assert by_product[chip1.pk].unit_price == 1500
        assert by_product[chip1.pk].subtotal == 3000
        assert by_product[chip2.pk].quantity == 1
        assert by_product[chip2.pk].unit_price == 2000
        assert by_product[chip2.pk].subtotal == 2000

        receipt = sale.receipt
        assert receipt.sale_id == sale.pk
        assert receipt.number == f"{year}-00001"
        assert ReceiptSequence.objects.get(year=year).last_number == 1

    def test_register_should_use_client_pricelist_over_default(self) -> None:
        """The Client's assigned list price wins over the default's."""
        vendor = VendorFactory()
        product = ProductFactory()
        client_list = create_pricelist(name="Lista del Cliente")
        add_pricelist_item(client_list, product, 1500)
        add_pricelist_item(default_price_list(), product, 2000)
        client = ClientFactory(price_list=client_list)

        sale = register_sale(
            actor=vendor,
            client=client,
            items=[{"product": product, "quantity": 1}],
        )

        item = SaleItem.objects.get(sale=sale, product=product)
        assert item.unit_price == 1500

    def test_register_should_fallback_to_default_pricelist_price(self) -> None:
        """A product missing from the Client's list prices from the default."""
        vendor = VendorFactory()
        product = ProductFactory()
        client_list = create_pricelist(name="Lista del Cliente")
        add_pricelist_item(default_price_list(), product, 2000)
        client = ClientFactory(price_list=client_list)

        sale = register_sale(
            actor=vendor,
            client=client,
            items=[{"product": product, "quantity": 1}],
        )

        item = SaleItem.objects.get(sale=sale, product=product)
        assert item.unit_price == 2000

    def test_register_should_freeze_unit_price_after_pricelist_change(
        self,
    ) -> None:
        """SaleItem unit_price never recalculates from later price changes."""
        vendor = VendorFactory()
        client = ClientFactory()
        product = ProductFactory()
        item_row = add_pricelist_item(client.price_list, product, 1500)

        sale = register_sale(
            actor=vendor,
            client=client,
            items=[{"product": product, "quantity": 2}],
        )

        sale_item = SaleItem.objects.get(sale=sale, product=product)
        assert sale_item.unit_price == 1500

        update_pricelist_item(item_row, product=product, price=1800)
        sale_item.refresh_from_db()
        assert sale_item.unit_price == 1500

    def test_register_should_generate_sequential_receipt_numbers(self) -> None:
        """Each registration consumes the next number for the current year."""
        vendor = VendorFactory()
        client = ClientFactory()
        product = ProductFactory()
        add_pricelist_item(client.price_list, product, 1500)
        year = _current_year()

        first = register_sale(
            actor=vendor,
            client=client,
            items=[{"product": product, "quantity": 1}],
        )
        second = register_sale(
            actor=vendor,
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
            actor=vendor,
            client=client,
            items=[{"product": product, "quantity": 1}],
        )

        fake_2027 = datetime.datetime(
            2027, 6, 15, 10, 0, 0, tzinfo=timezone.get_current_timezone()
        )
        with patch("apps.sales.services.timezone.localtime", return_value=fake_2027):
            sale_2027 = register_sale(
                actor=vendor,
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
                actor=vendor,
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
                actor=vendor,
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
                actor=vendor,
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
                actor=vendor,
                client=client,
                items=[{"product": product, "quantity": True}],
            )

        assert not Sale.objects.exists()
        assert not ReceiptSequence.objects.exists()

    def test_register_when_quantity_above_maximum_should_raise(self) -> None:
        """A line above the per-line cap is rejected before any write."""
        vendor = VendorFactory()
        client = ClientFactory()
        product = ProductFactory()
        add_pricelist_item(client.price_list, product, 1500)

        with pytest.raises(QuantityAboveMaximumError):
            register_sale(
                actor=vendor,
                client=client,
                items=[{"product": product, "quantity": MAX_ITEM_QUANTITY + 1}],
            )

        assert not Sale.objects.exists()
        assert not ReceiptSequence.objects.exists()

    def test_register_when_quantity_at_maximum_should_succeed(self) -> None:
        """The cap is an inclusive bound, not an exclusive one."""
        vendor = VendorFactory()
        client = ClientFactory()
        product = ProductFactory()
        add_pricelist_item(client.price_list, product, 1500)

        sale = register_sale(
            actor=vendor,
            client=client,
            items=[{"product": product, "quantity": MAX_ITEM_QUANTITY}],
        )

        assert sale.total == 1500 * MAX_ITEM_QUANTITY

    def test_register_when_items_empty_should_raise_and_persist_nothing(
        self,
    ) -> None:
        """A sale without products has no meaning and is rejected."""
        vendor = VendorFactory()
        client = ClientFactory()

        with pytest.raises(EmptySaleItemsError):
            register_sale(actor=vendor, client=client, items=[])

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
                actor=vendor,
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

    def test_register_should_reject_deactivated_product(self) -> None:
        """A Product deactivated between cart and confirmation blocks the sale.

        Prices are re-resolved inside the transaction, and the Product is
        re-checked there too, so a sale is never registered with a product the
        business has retired.
        """
        vendor = VendorFactory()
        client = ClientFactory()
        product = ProductFactory()
        add_pricelist_item(client.price_list, product, 1500)
        deactivate_product(product)

        with pytest.raises(InactiveProductForSaleError):
            register_sale(
                actor=vendor,
                client=client,
                items=[{"product": product, "quantity": 1}],
            )

        assert not Sale.objects.exists()

    def test_failure_after_partial_writes_rolls_back_everything(self) -> None:
        """A failure on a later line rolls back the earlier ones and the receipt.

        The second product is left without a price, so resolution raises after
        the first line was already inserted. Nothing may survive: not the
        Sale, not the first SaleItem, and not a burned receipt number.
        """
        vendor = VendorFactory()
        client = ClientFactory()
        priced = ProductFactory()
        unpriced = ProductFactory()
        add_pricelist_item(client.price_list, priced, 1500)

        with pytest.raises(UnresolvablePriceError):
            register_sale(
                actor=vendor,
                client=client,
                items=[
                    {"product": priced, "quantity": 2},
                    {"product": unpriced, "quantity": 1},
                ],
            )

        assert not Sale.objects.exists()
        assert not SaleItem.objects.exists()
        assert not Receipt.objects.exists()
        assert not ReceiptSequence.objects.exists()


@pytest.mark.django_db
class TestRegisterSaleFrozenData:
    """The Receipt's identifying data is captured at registration (ADR 0010).

    A later edit to the Client or the Product must not rewrite an issued
    receipt, so the values the document shows are frozen on the rows the
    transaction creates.
    """

    def test_register_should_freeze_client_and_vendor_identifiers(self) -> None:
        """Client and vendor identifying data is copied onto the Sale."""
        vendor = VendorFactory(first_name="Ana", last_name="Restrepo")
        client = ClientFactory(
            business_name="Donde Pepe",
            nit="900123456-7",
            address="Calle 10 #20-30",
            department="Antioquia",
            municipality="Medellín",
            phone="+573001112233",
        )
        product = ProductFactory(name="Papas Limón", code="PAP-LIM")
        add_pricelist_item(client.price_list, product, 1500)

        sale = register_sale(
            actor=vendor,
            client=client,
            items=[{"product": product, "quantity": 2}],
        )

        assert sale.client_business_name == "Donde Pepe"
        assert sale.client_nit == "900123456-7"
        assert sale.client_address == "Calle 10 #20-30"
        assert sale.client_department == "Antioquia"
        assert sale.client_municipality == "Medellín"
        assert sale.client_phone == "+573001112233"
        assert sale.vendor_full_name == "Ana Restrepo"
        item = sale.items.get()
        assert item.product_name == "Papas Limón"
        assert item.product_code == "PAP-LIM"

    def test_register_should_survive_later_client_relocation(self) -> None:
        """Moving the Client afterwards does not rewrite the frozen location."""
        vendor = VendorFactory()
        client_obj = ClientFactory(department="Antioquia", municipality="Medellín")
        product = ProductFactory(name="Papas Limón")
        add_pricelist_item(client_obj.price_list, product, 1500)
        sale = register_sale(
            actor=vendor,
            client=client_obj,
            items=[{"product": product, "quantity": 1}],
        )

        relocated = Client.objects.get(pk=client_obj.pk)
        relocated.department = "Cundinamarca"
        relocated.municipality = "Bogotá D.C."
        relocated.save(update_fields=["department", "municipality"])

        sale.refresh_from_db()
        assert sale.client_department == "Antioquia"
        assert sale.client_municipality == "Medellín"

    def test_register_should_survive_later_client_rename(self) -> None:
        """Renaming the Client afterwards does not rewrite the frozen copy."""
        vendor = VendorFactory()
        client_obj = ClientFactory(business_name="Donde Pepe")
        product = ProductFactory(name="Papas Limón")
        add_pricelist_item(client_obj.price_list, product, 1500)
        sale = register_sale(
            actor=vendor,
            client=client_obj,
            items=[{"product": product, "quantity": 1}],
        )

        renamed = Client.objects.get(pk=client_obj.pk)
        renamed.business_name = "Donde Jose"
        renamed.save(update_fields=["business_name"])

        sale.refresh_from_db()
        assert sale.client_business_name == "Donde Pepe"
        assert sale.client.display_name == "Donde Jose"

    def test_register_should_survive_later_product_rename(self) -> None:
        """Renaming the Product afterwards does not rewrite the frozen copy."""
        vendor = VendorFactory()
        client = ClientFactory()
        product = ProductFactory(name="Papas Limón", code="PAP-LIM")
        add_pricelist_item(client.price_list, product, 1500)
        sale = register_sale(
            actor=vendor,
            client=client,
            items=[{"product": product, "quantity": 1}],
        )

        renamed = Product.objects.get(pk=product.pk)
        renamed.name = "Papas Original"
        renamed.save(update_fields=["name"])

        sale.refresh_from_db()
        assert sale.items.get().product_name == "Papas Limón"

    def test_register_should_not_store_a_price_list_snapshot(self) -> None:
        """No PriceList copy is frozen: the requirement does not ask for one.

        The receipt does not display a price list, and nothing else needs it,
        so storing one would be a snapshot with no consumer.
        """
        vendor = VendorFactory()
        client = ClientFactory()
        product = ProductFactory()
        add_pricelist_item(client.price_list, product, 1500)
        sale = register_sale(
            actor=vendor,
            client=client,
            items=[{"product": product, "quantity": 1}],
        )

        assert not hasattr(sale, "price_list")


@pytest.mark.django_db
class TestRegisterSaleIdempotency:
    """A repeated confirmation returns the first Sale instead of a second one."""

    def test_replay_should_return_the_same_sale(self) -> None:
        """Re-submitting the same key yields the original Sale."""
        vendor = VendorFactory()
        client = ClientFactory()
        product = ProductFactory()
        add_pricelist_item(client.price_list, product, 1500)
        items = [{"product": product, "quantity": 2}]

        begin_confirmation_attempt(actor=vendor, idempotency_key="key-1")
        first = register_sale(
            actor=vendor, client=client, items=items, idempotency_key="key-1"
        )
        second = register_sale(
            actor=vendor, client=client, items=items, idempotency_key="key-1"
        )

        assert second.pk == first.pk
        assert Sale.objects.count() == 1
        assert Receipt.objects.count() == 1
        assert SaleItem.objects.count() == 1
        assert (
            AuditLog.objects.filter(action=AuditLog.Action.SALE_REGISTERED).count() == 1
        )

    def test_replay_should_not_consume_a_second_receipt_number(self) -> None:
        """The sequence is untouched by a replay: no number is ever burned."""
        vendor = VendorFactory()
        client = ClientFactory()
        product = ProductFactory()
        add_pricelist_item(client.price_list, product, 1500)
        items = [{"product": product, "quantity": 1}]

        begin_confirmation_attempt(actor=vendor, idempotency_key="key-1")
        register_sale(actor=vendor, client=client, items=items, idempotency_key="key-1")
        register_sale(actor=vendor, client=client, items=items, idempotency_key="key-1")

        year = _current_year()
        assert ReceiptSequence.objects.get(year=year).last_number == 1
        assert Receipt.objects.get().number == f"{year}-00001"

    def test_replay_should_reject_another_vendors_key(self) -> None:
        """A key is only ever honoured for the actor who created it."""
        vendor = VendorFactory()
        other_vendor = VendorFactory()
        client = ClientFactory()
        product = ProductFactory()
        add_pricelist_item(client.price_list, product, 1500)
        items = [{"product": product, "quantity": 1}]
        begin_confirmation_attempt(actor=vendor, idempotency_key="key-1")
        first = register_sale(
            actor=vendor, client=client, items=items, idempotency_key="key-1"
        )

        with pytest.raises(ConfirmationAttemptNotOwnedError):
            register_sale(
                actor=other_vendor,
                client=client,
                items=items,
                idempotency_key="key-1",
            )

        assert Sale.objects.count() == 1
        assert first.vendor_id == vendor.pk
        assert SaleConfirmationAttempt.objects.get().actor_id == vendor.pk

    def test_different_keys_should_create_different_sales(self) -> None:
        """Distinct confirmations are distinct Sales: the key is not a lock."""
        vendor = VendorFactory()
        client = ClientFactory()
        product = ProductFactory()
        add_pricelist_item(client.price_list, product, 1500)
        items = [{"product": product, "quantity": 1}]

        begin_confirmation_attempt(actor=vendor, idempotency_key="key-1")
        begin_confirmation_attempt(actor=vendor, idempotency_key="key-2")
        first = register_sale(
            actor=vendor, client=client, items=items, idempotency_key="key-1"
        )
        second = register_sale(
            actor=vendor, client=client, items=items, idempotency_key="key-2"
        )

        assert first.pk != second.pk
        assert Sale.objects.count() == 2

    def test_register_without_key_should_always_create_a_sale(self) -> None:
        """``None`` skips the replay guard for direct service callers."""
        vendor = VendorFactory()
        client = ClientFactory()
        product = ProductFactory()
        add_pricelist_item(client.price_list, product, 1500)
        items = [{"product": product, "quantity": 1}]

        register_sale(actor=vendor, client=client, items=items)
        register_sale(actor=vendor, client=client, items=items)

        assert Sale.objects.count() == 2


class TestRegisterSaleIdempotencyConcurrency:
    """Two racing confirmations with one key must register exactly one Sale.

    Uses the real test database transactionally (``transaction=True``) so each
    worker thread talks to PostgreSQL over its own connection. The
    ``SaleConfirmationAttempt`` row lock is the arbiter (ADR 0017): the loser
    waits on it, then reads the attempt ``confirmed`` with the winner's Sale
    and returns that same Sale instead of registering a second one.
    """

    @pytest.mark.django_db(transaction=True)
    def test_concurrent_same_key_should_register_exactly_one_sale(self) -> None:
        """A double-tapped confirmation does not duplicate the sale."""
        SaleConfirmationAttempt.objects.all().delete()
        Sale.objects.all().delete()
        ReceiptSequence.objects.all().delete()
        # ``transaction=True`` flushes the DB after each such test, so the
        # migration-seeded Groups can be gone before this one runs. ``register_sale``
        # now enforces ``sales.create``, so the Vendor's grant must be re-seeded.
        sync_permission_catalog()
        default = _ensure_default_pricelist()
        vendor = VendorFactory()
        client = ClientFactory(price_list=default)
        product = ProductFactory()
        add_pricelist_item(default, product, 1500)
        begin_confirmation_attempt(actor=vendor, idempotency_key="race-key")

        count = 2
        barrier = threading.Barrier(count)
        thread_errors: list[BaseException] = []
        sale_ids: list[object] = []

        def register() -> None:
            connections.close_all()
            try:
                barrier.wait()
                sale = register_sale(
                    actor=vendor,
                    client=client,
                    items=[{"product": product, "quantity": 1}],
                    idempotency_key="race-key",
                )
                sale_ids.append(sale.pk)
            except BaseException as exc:  # pragma: no cover - unexpected
                thread_errors.append(exc)
            finally:
                connections.close_all()

        try:
            threads = [threading.Thread(target=register) for _ in range(count)]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join(timeout=60)

            assert not thread_errors
            assert not any(thread.is_alive() for thread in threads)
            assert len(set(sale_ids)) == 1, "both calls must see the same Sale"
            assert Sale.objects.count() == 1
            assert SaleItem.objects.count() == 1
            assert Receipt.objects.count() == 1
            assert (
                AuditLog.objects.filter(action=AuditLog.Action.SALE_REGISTERED).count()
                == 1
            )
            year = _current_year()
            assert ReceiptSequence.objects.get(year=year).last_number == 1
            attempt = SaleConfirmationAttempt.objects.get()
            assert attempt.status == SaleConfirmationAttempt.Status.CONFIRMED
            assert attempt.sale_id == Sale.objects.get().pk
        finally:
            SaleConfirmationAttempt.objects.all().delete()
            Sale.objects.all().delete()
            ReceiptSequence.objects.all().delete()
            client.delete()
            vendor.delete()
            product.delete()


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
        # Same order-dependent flush as the idempotency race above: re-seed the
        # Groups so the Vendor really holds ``sales.create`` inside the threads.
        sync_permission_catalog()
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
                    actor=vendor,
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


def _wrapped_db_error(sqlstate: str) -> OperationalError:
    """Build a Django ``OperationalError`` whose cause carries a SQLSTATE.

    Mirrors how a PostgreSQL error surfaces out of ``transaction.atomic()``:
    the Django wrapper drops the code, but the original psycopg error stays on
    ``__cause__`` carrying ``sqlstate`` - which is exactly what the contention
    translator reads. Used to exercise the selective translation without
    needing to trigger a real deadlock on demand.
    """
    cause = Exception("database error")
    cause.sqlstate = sqlstate
    error = OperationalError("database error")
    error.__cause__ = cause
    return error


@pytest.mark.django_db
class TestRegisterSaleStockDeduction:
    """Stock joins the sale transaction (ADR 0016): deduction, gap, all-or-nothing."""

    def test_register_should_deduct_controlled_product_within_sale_transaction(
        self,
    ) -> None:
        """A controlled line deducts its quantity and writes one sale movement."""
        admin = AdministratorFactory()
        vendor = VendorFactory()
        client = ClientFactory()
        product = ProductFactory(name="Papas Limón")
        add_pricelist_item(client.price_list, product, 1500)
        level = activate_stock_control(product, count=10, actor=admin)

        sale = register_sale(
            actor=vendor,
            client=client,
            items=[{"product": product, "quantity": 3}],
        )

        level.refresh_from_db()
        assert level.quantity == 7
        movement = StockMovement.objects.get(
            product=product, kind=StockMovement.Kind.SALE
        )
        assert movement.delta == -3
        assert movement.balance_after == 7
        assert movement.sale_id == sale.pk
        assert movement.actor_id == vendor.pk
        assert movement.control_generation == 1
        # The activation's initial movement plus this sale one keep the ledger
        # summing to the balance (the balance/ledger invariant).
        assert movement.seq == 2
        total = sum(
            StockMovement.objects.filter(product=product).values_list(
                "delta", flat=True
            )
        )
        assert total == level.quantity

    def test_register_should_leave_uncontrolled_product_untouched(self) -> None:
        """A Product without control generates no movement and never blocks."""
        vendor = VendorFactory()
        client = ClientFactory()
        product = ProductFactory()
        add_pricelist_item(client.price_list, product, 1500)

        register_sale(
            actor=vendor,
            client=client,
            items=[{"product": product, "quantity": 3}],
        )

        assert not StockLevel.objects.filter(product=product).exists()
        assert not StockMovement.objects.filter(product=product).exists()

    def test_register_should_deduct_only_controlled_lines_when_mixed(self) -> None:
        """Among mixed lines, only the controlled one moves stock."""
        admin = AdministratorFactory()
        vendor = VendorFactory()
        client = ClientFactory()
        controlled = ProductFactory(name="Controlado")
        uncontrolled = ProductFactory(name="Sin control")
        add_pricelist_item(client.price_list, controlled, 1500)
        add_pricelist_item(client.price_list, uncontrolled, 2000)
        level = activate_stock_control(controlled, count=10, actor=admin)

        register_sale(
            actor=vendor,
            client=client,
            items=[
                {"product": controlled, "quantity": 2},
                {"product": uncontrolled, "quantity": 3},
            ],
        )

        level.refresh_from_db()
        assert level.quantity == 8
        assert not StockMovement.objects.filter(product=uncontrolled).exists()

    def test_insufficient_stock_should_reject_whole_confirmation(self) -> None:
        """Insufficient stock rejects everything and names the shortfall."""
        admin = AdministratorFactory()
        vendor = VendorFactory()
        client = ClientFactory()
        product = ProductFactory(name="Papas Limón")
        add_pricelist_item(client.price_list, product, 1500)
        level = activate_stock_control(product, count=2, actor=admin)

        with pytest.raises(InsufficientStockError) as excinfo:
            register_sale(
                actor=vendor,
                client=client,
                items=[{"product": product, "quantity": 5}],
            )

        assert not Sale.objects.exists()
        assert not SaleItem.objects.exists()
        assert not Receipt.objects.exists()
        assert not ReceiptSequence.objects.exists()
        assert not StockMovement.objects.filter(
            product=product, kind=StockMovement.Kind.SALE
        ).exists()
        level.refresh_from_db()
        assert level.quantity == 2
        shortfall = excinfo.value.shortfalls[0]
        assert shortfall.product_name == "Papas Limón"
        assert shortfall.requested == 5
        assert shortfall.available == 2
        assert shortfall.shortfall == 3

    def test_insufficient_stock_should_name_every_deficient_product(self) -> None:
        """A confirmation short on several Products names each one."""
        admin = AdministratorFactory()
        vendor = VendorFactory()
        client = ClientFactory()
        a = ProductFactory(name="Producto A")
        b = ProductFactory(name="Producto B")
        add_pricelist_item(client.price_list, a, 1500)
        add_pricelist_item(client.price_list, b, 2000)
        activate_stock_control(a, count=1, actor=admin)
        activate_stock_control(b, count=4, actor=admin)

        with pytest.raises(InsufficientStockError) as excinfo:
            register_sale(
                actor=vendor,
                client=client,
                items=[
                    {"product": a, "quantity": 5},
                    {"product": b, "quantity": 6},
                ],
            )

        names = {s.product_name for s in excinfo.value.shortfalls}
        assert names == {"Producto A", "Producto B"}
        assert not Sale.objects.exists()

    def test_failure_after_stock_deduction_should_roll_back_stock(self) -> None:
        """A later failure rolls the deduction back: all-or-nothing.

        The receipt-number step is made to explode after the stock was already
        deducted, proving the deduction shares the Sale transaction rather than
        committing ahead of it (ADR 0003 + ADR 0016).
        """
        admin = AdministratorFactory()
        vendor = VendorFactory()
        client = ClientFactory()
        product = ProductFactory()
        add_pricelist_item(client.price_list, product, 1500)
        level = activate_stock_control(product, count=10, actor=admin)

        with (
            patch(
                "apps.sales.services._next_receipt_number",
                side_effect=RuntimeError("receipt boom"),
            ),
            pytest.raises(RuntimeError),
        ):
            register_sale(
                actor=vendor,
                client=client,
                items=[{"product": product, "quantity": 3}],
            )

        level.refresh_from_db()
        assert level.quantity == 10
        assert not Sale.objects.exists()
        assert not StockMovement.objects.filter(
            product=product, kind=StockMovement.Kind.SALE
        ).exists()


@pytest.mark.django_db
class TestRegisterSaleStockIdempotency:
    """An idempotent retry never deducts stock twice or burns a second number."""

    def test_idempotent_retry_should_not_deduct_stock_twice(self) -> None:
        """Replaying the same key leaves the balance and sequence untouched."""
        admin = AdministratorFactory()
        vendor = VendorFactory()
        client = ClientFactory()
        product = ProductFactory()
        add_pricelist_item(client.price_list, product, 1500)
        level = activate_stock_control(product, count=10, actor=admin)
        items = [{"product": product, "quantity": 3}]

        begin_confirmation_attempt(actor=vendor, idempotency_key="stock-key")
        first = register_sale(
            actor=vendor, client=client, items=items, idempotency_key="stock-key"
        )
        second = register_sale(
            actor=vendor, client=client, items=items, idempotency_key="stock-key"
        )

        assert first.pk == second.pk
        level.refresh_from_db()
        assert level.quantity == 7
        assert (
            StockMovement.objects.filter(
                product=product, kind=StockMovement.Kind.SALE
            ).count()
            == 1
        )
        assert ReceiptSequence.objects.get(year=_current_year()).last_number == 1


@pytest.mark.django_db
class TestStockContentionTranslation:
    """Only the contention and deadlock SQLSTATEs become the retryable error."""

    def test_deadlock_sqlstate_should_translate_to_stock_contention_error(
        self,
    ) -> None:
        """The ``40P01`` deadlock code becomes ``StockContentionError``."""
        vendor = VendorFactory()
        client = ClientFactory()
        product = ProductFactory()
        add_pricelist_item(client.price_list, product, 1500)

        with (
            patch(
                "apps.inventory.services._acquire_stock_locks",
                side_effect=_wrapped_db_error("40P01"),
            ),
            pytest.raises(StockContentionError),
        ):
            register_sale(
                actor=vendor,
                client=client,
                items=[{"product": product, "quantity": 1}],
            )

        assert not Sale.objects.exists()

    def test_lock_timeout_sqlstate_should_translate_to_stock_contention_error(
        self,
    ) -> None:
        """The ``55P03`` lock-timeout code becomes ``StockContentionError``."""
        vendor = VendorFactory()
        client = ClientFactory()
        product = ProductFactory()
        add_pricelist_item(client.price_list, product, 1500)

        with (
            patch(
                "apps.inventory.services._acquire_stock_locks",
                side_effect=_wrapped_db_error("55P03"),
            ),
            pytest.raises(StockContentionError),
        ):
            register_sale(
                actor=vendor,
                client=client,
                items=[{"product": product, "quantity": 1}],
            )

    def test_unrelated_database_error_should_surface_as_genuine_failure(
        self,
    ) -> None:
        """A non-contention code (``08006``) is never laundered into a retry."""
        vendor = VendorFactory()
        client = ClientFactory()
        product = ProductFactory()
        add_pricelist_item(client.price_list, product, 1500)

        with (
            patch(
                "apps.inventory.services._acquire_stock_locks",
                side_effect=_wrapped_db_error("08006"),
            ),
            pytest.raises(OperationalError) as excinfo,
        ):
            register_sale(
                actor=vendor,
                client=client,
                items=[{"product": product, "quantity": 1}],
            )

        assert not isinstance(excinfo.value, StockContentionError)


class TestRegisterSaleStockConcurrency:
    """Racing confirmations can never drive a balance negative or deadlock.

    Uses the real test database transactionally (``transaction=True``) so each
    worker thread talks to PostgreSQL over its own connection. The four
    confirmations share one controlled Product and contend on its ``StockLevel``
    row; the ascending-Product lock order (ADR 0016) serializes them without a
    deadlock, and the balance can never go below zero.
    """

    @pytest.mark.django_db(transaction=True)
    def test_racing_confirmations_should_never_drive_balance_negative(self) -> None:
        """Concurrent confirmations against one balance stay non-negative."""
        sync_permission_catalog()
        default = _ensure_default_pricelist()
        admin = AdministratorFactory()
        vendor = VendorFactory()
        clients = [ClientFactory(price_list=default) for _ in range(4)]
        product = ProductFactory()
        add_pricelist_item(default, product, 1500)
        level = activate_stock_control(product, count=10, actor=admin)

        count = len(clients)
        barrier = threading.Barrier(count)
        successes: list[int] = []
        rejections: list[BaseException] = []
        unexpected: list[BaseException] = []

        def confirm(index: int) -> None:
            connections.close_all()
            try:
                barrier.wait()
                register_sale(
                    actor=vendor,
                    client=clients[index],
                    items=[{"product": product, "quantity": 3}],
                )
                successes.append(index)
            except InsufficientStockError as exc:
                rejections.append(exc)
            except BaseException as exc:  # pragma: no cover - unexpected
                unexpected.append(exc)
            finally:
                connections.close_all()

        threads = [threading.Thread(target=confirm, args=(i,)) for i in range(count)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=60)

        assert not unexpected, f"unexpected failure (deadlock?): {unexpected}"
        assert not any(thread.is_alive() for thread in threads)
        # 4 x 3 = 12 units requested against a balance of 10: exactly three
        # confirmations fit (9 units) and the fourth is refused as a whole.
        assert len(successes) == 3
        assert len(rejections) == 1
        level.refresh_from_db()
        assert level.quantity == 10 - 3 * len(successes)
        assert level.quantity >= 0
        assert StockMovement.objects.filter(
            product=product, kind=StockMovement.Kind.SALE
        ).count() == len(successes)
        total = sum(
            StockMovement.objects.filter(product=product).values_list(
                "delta", flat=True
            )
        )
        assert total == level.quantity

    @pytest.mark.django_db(transaction=True)
    def test_concurrent_sales_in_opposite_item_order_should_not_deadlock(
        self,
    ) -> None:
        """Locking StockLevel by ascending Product id removes the deadlock.

        Two confirmations share two controlled Products but present them in
        opposite item order. Because ``deduct_stock_for_sale`` sorts the Product
        ids before locking, both take the same ascending order and simply
        serialize; had it locked in item order, each thread would hold one
        Product and wait on the other, deadlocking. A real deadlock would
        surface (translated) into ``unexpected`` below and fail the test.
        """
        sync_permission_catalog()
        default = _ensure_default_pricelist()
        admin = AdministratorFactory()
        vendor = VendorFactory()
        clients = [ClientFactory(price_list=default) for _ in range(2)]
        product_a = ProductFactory(name="Producto A")
        product_b = ProductFactory(name="Producto B")
        add_pricelist_item(default, product_a, 1500)
        add_pricelist_item(default, product_b, 2000)
        level_a = activate_stock_control(product_a, count=10, actor=admin)
        level_b = activate_stock_control(product_b, count=10, actor=admin)

        item_orders = [
            [
                {"product": product_a, "quantity": 1},
                {"product": product_b, "quantity": 1},
            ],
            [
                {"product": product_b, "quantity": 1},
                {"product": product_a, "quantity": 1},
            ],
        ]
        barrier = threading.Barrier(2)
        unexpected: list[BaseException] = []

        def confirm(index: int) -> None:
            connections.close_all()
            try:
                barrier.wait()
                register_sale(
                    actor=vendor,
                    client=clients[index],
                    items=item_orders[index],
                )
            except BaseException as exc:  # pragma: no cover - unexpected
                unexpected.append(exc)
            finally:
                connections.close_all()

        threads = [threading.Thread(target=confirm, args=(i,)) for i in range(2)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=60)

        assert not unexpected, f"unexpected failure (deadlock?): {unexpected}"
        assert not any(thread.is_alive() for thread in threads)
        assert Sale.objects.count() == 2
        level_a.refresh_from_db()
        level_b.refresh_from_db()
        assert level_a.quantity == 8
        assert level_b.quantity == 8


class TestRegisterSaleStockLockTimeout:
    """A stock lock held by another transaction becomes the retryable error.

    Uses independent database connections: this test holds the ``StockLevel``
    row lock in one transaction while a racing confirmation tries to take it
    from another, hits the short lock timeout, and surfaces the typed,
    retryable ``StockContentionError`` (the real ``55P03`` path, ADR 0016).
    """

    @pytest.mark.django_db(transaction=True)
    def test_lock_held_by_another_transaction_should_translate_to_contention_error(
        self,
    ) -> None:
        """A held balance row times out into ``StockContentionError``."""
        sync_permission_catalog()
        default = _ensure_default_pricelist()
        admin = AdministratorFactory()
        vendor = VendorFactory()
        client = ClientFactory(price_list=default)
        product = ProductFactory()
        add_pricelist_item(default, product, 1500)
        level = activate_stock_control(product, count=10, actor=admin)

        errors: list[BaseException] = []

        def contend() -> None:
            connections.close_all()
            try:
                with patch("apps.inventory.services.STOCK_LOCK_TIMEOUT", "200ms"):
                    register_sale(
                        actor=vendor,
                        client=client,
                        items=[{"product": product, "quantity": 1}],
                    )
            except BaseException as exc:
                errors.append(exc)
            finally:
                connections.close_all()

        with transaction.atomic():
            # Hold the balance row lock from this connection so the racing
            # confirmation below cannot take it and times out.
            StockLevel.objects.select_for_update().get(pk=level.pk)
            thread = threading.Thread(target=contend)
            thread.start()
            thread.join(timeout=30)
            assert not thread.is_alive()

        assert len(errors) == 1
        assert isinstance(errors[0], StockContentionError)
        assert not Sale.objects.exists()
        level.refresh_from_db()
        assert level.quantity == 10


@pytest.mark.django_db
class TestSaleCartSummaryFor:
    """The cart summary delegates price/availability decisions to services."""

    def test_should_resolve_prices_and_total(self) -> None:
        """Sellable lines carry the current price, subtotal, and running total."""
        client = ClientFactory()
        product = ProductFactory()
        add_pricelist_item(client.price_list, product, 1500)

        summary = sale_cart_summary_for(client, {str(product.pk): 2})

        assert len(summary["lines"]) == 1
        line = summary["lines"][0]
        assert line["product"].pk == product.pk
        assert line["quantity"] == 2
        assert line["unit_price"] == 1500
        assert line["subtotal"] == 3000
        assert summary["total"] == 3000
        assert summary["unavailable"] == []

    def test_should_flag_deactivated_product_as_unavailable(self) -> None:
        """A carted Product deactivated after being added is not priced."""
        client = ClientFactory()
        product = ProductFactory()
        add_pricelist_item(client.price_list, product, 1500)
        product.is_active = False
        product.save(update_fields=["is_active"])

        summary = sale_cart_summary_for(client, {str(product.pk): 1})

        assert summary["lines"] == []
        assert summary["total"] == 0
        assert summary["unavailable"] == [product]

    def test_should_flag_unpriced_product_as_unavailable(self) -> None:
        """A carted Product whose price disappears is not priced (BR-006)."""
        client = ClientFactory()
        product = ProductFactory()
        add_pricelist_item(client.price_list, product, 1500)
        PriceListItem.objects.filter(
            price_list=client.price_list, product=product
        ).delete()

        summary = sale_cart_summary_for(client, {str(product.pk): 1})

        assert summary["lines"] == []
        assert summary["total"] == 0
        assert summary["unavailable"] == [product]

    def test_should_skip_unknown_product_ids(self) -> None:
        """A carted id that resolves to no Product contributes nothing."""
        client = ClientFactory()
        product = ProductFactory()
        add_pricelist_item(client.price_list, product, 1500)

        summary = sale_cart_summary_for(
            client, {str(product.pk): 1, "00000000-0000-0000-0000-000000000000": 5}
        )

        assert len(summary["lines"]) == 1
        assert summary["unavailable"] == []


@pytest.mark.django_db
class TestRequireActiveClient:
    """A deactivated Client may not be selected for a sale (US 28)."""

    def test_should_accept_active_client(self) -> None:
        """An active Client passes the check."""
        require_active_client(ClientFactory())
        # no exception raised

    def test_should_reject_inactive_client(self) -> None:
        """A deactivated Client raises InactiveClientError."""
        client = ClientFactory(is_active=False)
        with pytest.raises(InactiveClientError):
            require_active_client(client)


@pytest.mark.django_db
class TestAddableProductsForSale:
    """Products on the Sale and already-added ones are not offered (US 43-44)."""

    def test_should_exclude_products_already_on_the_sale(self) -> None:
        """A Product already in the Sale is never offered for re-addition."""
        vendor = VendorFactory()
        client = ClientFactory()
        on_sale = ProductFactory(name="Papas Limón")
        free = ProductFactory(name="Papas BBQ")
        add_pricelist_item(client.price_list, on_sale, 1500)
        add_pricelist_item(client.price_list, free, 1800)
        sale = register_sale(
            actor=vendor, client=client, items=[{"product": on_sale, "quantity": 1}]
        )

        addable = addable_products_for_sale(sale)

        assert [p.name for p, _ in addable] == ["Papas BBQ"]

    def test_should_respect_exclude_set(self) -> None:
        """Products already added in this edit session are not offered twice."""
        vendor = VendorFactory()
        client = ClientFactory()
        first = ProductFactory(name="Papas Limón")
        second = ProductFactory(name="Papas BBQ")
        add_pricelist_item(client.price_list, first, 1500)
        add_pricelist_item(client.price_list, second, 1800)
        sale = register_sale(
            actor=vendor, client=client, items=[{"product": first, "quantity": 1}]
        )

        addable = addable_products_for_sale(sale, exclude={second.pk})

        assert addable == []

    def test_should_filter_by_search_term(self) -> None:
        """The substring search narrows the offered products."""
        vendor = VendorFactory()
        client = ClientFactory()
        first = ProductFactory(name="Papas Limón")
        second = ProductFactory(name="Chocoramo")
        add_pricelist_item(client.price_list, first, 1500)
        add_pricelist_item(client.price_list, second, 2000)
        sale = register_sale(
            actor=vendor, client=client, items=[{"product": first, "quantity": 1}]
        )

        addable = addable_products_for_sale(sale, search="choco")

        assert [p.name for p, _ in addable] == ["Chocoramo"]


@pytest.mark.django_db
class TestCurrentPriceFor:
    """The modify-page price read returns None instead of raising."""

    def test_should_return_resolved_price(self) -> None:
        """A priced Product returns its current COP price."""
        client = ClientFactory()
        product = ProductFactory()
        add_pricelist_item(client.price_list, product, 1500)

        assert current_price_for(client, product) == 1500

    def test_should_return_none_when_unpriced(self) -> None:
        """A Product without a resolvable price returns None, not an error."""
        client = ClientFactory()
        product = ProductFactory()
        PriceListItem.objects.filter(
            price_list=client.price_list, product=product
        ).delete()

        assert current_price_for(client, product) is None
