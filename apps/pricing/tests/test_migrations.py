"""Tests for pricing data migrations and the bootstrap default list.

Covers the two data migrations that carry business guarantees:

- ``0005_ensure_default_pricelist``: creates the single initial default
  PriceList. It must be idempotent (re-running it must not duplicate the
  default) and must create exactly one default with the agreed name when
  run on a fresh database.
- ``0006_alter_pricelistitem_price``: converts ``PriceListItem.price`` from
  ``DecimalField`` (COP with cents) to integer pesos. PostgreSQL's implicit
  numeric-to-integer cast would otherwise ROUND fractional values, so the
  migration refuses to run while fractional prices exist instead of silently
  corrupting them. Both the guard logic and the real apply/reject behavior
  over an existing database are verified here.
"""

from decimal import Decimal
from importlib import import_module
from typing import Any, cast

import pytest
from django.apps import apps as django_apps
from django.db import connection
from django.db.migrations.executor import MigrationExecutor

from apps.pricing.models import (
    DEFAULT_PRICELIST_NAME,
    PriceList,
    PriceListItem,
)

PRICING_BEFORE_0006 = ("pricing", "0005_ensure_default_pricelist")
PRICING_0006 = ("pricing", "0006_alter_pricelistitem_price")

bootstrap_module = cast(
    Any, import_module("apps.pricing.migrations.0005_ensure_default_pricelist")
)
guard_module = cast(
    Any, import_module("apps.pricing.migrations.0006_alter_pricelistitem_price")
)


def _run_bootstrap(apps: Any = django_apps) -> None:
    """Invoke the 0005 bootstrap data migration with test-friendly args."""
    bootstrap_module.ensure_default_pricelist(cast(Any, apps), cast(Any, None))


def _migration_executor() -> MigrationExecutor:
    """Build a fresh MigrationExecutor against the test database."""
    executor = MigrationExecutor(connection)
    executor.loader.build_graph()
    return executor


def _migrate(targets: list[tuple[str, str]]) -> None:
    """Migrate the test database to the given targets with a fresh executor.

    A new executor is built for every step so the loader re-reads the applied
    migrations from the database: reusing one executor would keep a stale
    ``applied_migrations`` view and treat a re-apply as a no-op.
    """
    _migration_executor().migrate(targets)


def _project_state(targets: list[tuple[str, str]]) -> Any:
    """Return the project state (historical models) for the given targets."""
    return _migration_executor().loader.project_state(targets)


class TestBootstrapDefaultPriceList:
    """Tests for the 0005 ensure-default data migration."""

    @pytest.mark.django_db
    def test_bootstrap_should_create_exactly_one_default_on_empty_schema(self) -> None:
        """Run on an empty pricing table, the bootstrap creates one default."""
        PriceList.objects.all().delete()
        _run_bootstrap()
        assert PriceList.objects.filter(is_default=True).count() == 1
        default = PriceList.objects.get(is_default=True)
        assert default.name == DEFAULT_PRICELIST_NAME
        assert default.items.count() == 0

    @pytest.mark.django_db
    def test_reapplying_bootstrap_should_not_duplicate_default(self) -> None:
        """Re-running the bootstrap mechanism is idempotent."""
        assert PriceList.objects.filter(is_default=True).count() == 1
        _run_bootstrap()
        _run_bootstrap()
        assert PriceList.objects.filter(is_default=True).count() == 1
        assert PriceList.objects.get(is_default=True).name == DEFAULT_PRICELIST_NAME


def _restore_default_seed() -> None:
    """Restore the single active default PriceList the suite's other tests need.

    These tests run with ``transaction=True`` and un-apply then re-apply the
    pricing migrations, which leaves the ``pricing_pricelist`` table in an
    unpredictable state (it can end up empty). Other suites rely on the seed
    created by the ``0005`` data migration, so after re-reaching the leaf the
    single active default is re-created here if it is missing.
    """
    PriceList.objects.exclude(is_default=True).delete()
    default = PriceList.objects.filter(is_default=True).first()
    if default is None:
        PriceList.objects.create(
            name=DEFAULT_PRICELIST_NAME, is_default=True, is_active=True
        )
    else:
        default.is_active = True
        default.save(update_fields=["is_active"])


class _FakePriceItem:
    """Duck-typed stand-in for a historical PriceListItem row."""

    def __init__(self, pk: str, price: Decimal) -> None:
        self.pk = pk
        self.price = price


class _FakeQuerySet:
    """Minimal stand-in returning a fixed list of rows."""

    def __init__(self, rows: list[_FakePriceItem]) -> None:
        self._rows = rows

    def all(self) -> list[_FakePriceItem]:
        return self._rows


class _FakeApps:
    """Stand-in app registry exposing a fake PriceListItem model."""

    def __init__(self, rows: list[_FakePriceItem]) -> None:
        self._model = type("PriceListItem", (), {"objects": _FakeQuerySet(rows)})

    def get_model(self, app_label: str, model_name: str) -> Any:
        del app_label, model_name
        return self._model


class TestDecimalToIntegerGuard:
    """Unit tests for the 0006 anti-rounding guard logic."""

    def test_guard_should_refuse_when_any_fractional_price_exists(self) -> None:
        """A single fractional row must abort the conversion."""
        rows = [
            _FakePriceItem("row-a", Decimal("50.50")),
            _FakePriceItem("row-b", Decimal("1250.00")),
        ]
        with pytest.raises(RuntimeError):
            guard_module.guard_no_fractional_prices(cast(Any, _FakeApps(rows)), None)

    def test_guard_should_pass_when_all_prices_are_whole(self) -> None:
        """Whole-peso values are safe to convert; the guard lets them through."""
        rows = [
            _FakePriceItem("row-a", Decimal("50.00")),
            _FakePriceItem("row-b", Decimal("1250")),
        ]
        guard_module.guard_no_fractional_prices(cast(Any, _FakeApps(rows)), None)


class TestMigration0006Apply:
    """End-to-end apply of 0006 over an existing (pre-0006) database."""

    @pytest.mark.django_db(transaction=True)
    def test_0006_should_refuse_conversion_when_fractional_prices_exist(self) -> None:
        """A database with a fractional price cannot advance to 0006."""
        target = [PRICING_BEFORE_0006]
        try:
            _migrate(target)
            historical = _project_state(target).apps
            item_cls = historical.get_model("pricing", "PriceListItem")
            price_list_cls = historical.get_model("pricing", "PriceList")
            product_cls = historical.get_model("products", "Product")
            item_cls.objects.all().delete()
            price_list_cls.objects.all().delete()
            default_list = price_list_cls.objects.create(
                name=DEFAULT_PRICELIST_NAME, is_default=True
            )
            product = product_cls.objects.create(name="Papas Fraction")
            item_cls.objects.create(
                price_list=default_list,
                product=product,
                price=Decimal("50.50"),
            )
            with pytest.raises(RuntimeError):
                _migrate([PRICING_0006])
        finally:
            leaf = _migration_executor().loader.graph.leaf_nodes()
            _project_state([PRICING_BEFORE_0006]).apps.get_model(
                "pricing", "PriceListItem"
            ).objects.all().delete()
            _migrate(leaf)
            _restore_default_seed()

    @pytest.mark.django_db(transaction=True)
    def test_0006_should_convert_whole_prices_without_loss(self) -> None:
        """Whole-peso Decimal values migrate to integers without corruption."""
        target = [PRICING_BEFORE_0006]
        try:
            _migrate(target)
            historical = _project_state(target).apps
            item_cls = historical.get_model("pricing", "PriceListItem")
            price_list_cls = historical.get_model("pricing", "PriceList")
            product_cls = historical.get_model("products", "Product")
            item_cls.objects.all().delete()
            price_list_cls.objects.all().delete()
            default_list = price_list_cls.objects.create(
                name=DEFAULT_PRICELIST_NAME, is_default=True
            )
            first_product = product_cls.objects.create(name="Papas 1250")
            second_product = product_cls.objects.create(name="Papas 50")
            first = item_cls.objects.create(
                price_list=default_list,
                product=first_product,
                price=Decimal("1250.00"),
            )
            second = item_cls.objects.create(
                price_list=default_list,
                product=second_product,
                price=Decimal("50.00"),
            )
            _migrate([PRICING_0006])
            first_row = PriceListItem.objects.get(pk=first.pk)
            second_row = PriceListItem.objects.get(pk=second.pk)
            assert first_row.price == 1250
            assert second_row.price == 50
            assert isinstance(first_row.price, int)
            assert isinstance(second_row.price, int)
        finally:
            leaf = _migration_executor().loader.graph.leaf_nodes()
            PriceListItem.objects.all().delete()
            _migrate(leaf)
            _restore_default_seed()
