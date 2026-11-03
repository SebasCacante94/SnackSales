"""The Dashboard's Existencias aggregation (seam S2, inventory-admin ticket 10).

The section answers three figures from one population: Products whose stock
control is active **and** that are commercially active. The two alert counters
are ``out_of_stock`` and ``low``; the note's total is every controlled state
that population holds, so it is exactly the denominator of those counters and
never a larger catalog. A commercially inactive Product with an active control
keeps its state in Existencias but enters none of the three figures, and an
uncontrolled Product is never "agotado" at all.

The grouping is one statement over the shipped ``with_stock_state``
classification. These tests pin the figures and the single-query cost at the
service seam; the rendered section and its permission gate live in the
Dashboard's HTTP suite.
"""

from __future__ import annotations

from typing import cast
from unittest import mock

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext

from apps.accounts.models import User
from apps.accounts.tests.factories import AdministratorFactory
from apps.inventory.services import (
    activate_stock_control,
    alert_count,
    deactivate_stock_control,
    set_minimum_level,
)
from apps.products.models import Product
from apps.products.tests.factories import ProductFactory
from apps.reports.services import (
    InventorySection,
    dashboard_sections,
    inventory_section,
)
from tests.permissions import revoke_permission

pytestmark = pytest.mark.django_db


def _low_stock_product(name: str, actor: User) -> Product:
    """Create a controlled Product at or below a positive minimum.

    Activation and the minimum are the sanctioned services, composed the same
    way the inventory screens do; the inventory app intentionally ships no
    factory for its own models because a hand-built balance would bypass the
    ledger the state is derived from.
    """
    product = cast(Product, ProductFactory(name=name))
    activate_stock_control(product, count=2, actor=actor)
    set_minimum_level(product, min_level=5, actor=actor)
    return product


class TestInventorySectionScope:
    """The three figures share one population and one state vocabulary."""

    def test_inventory_section_when_all_states_are_present_should_count_only_the_scope(
        self,
    ) -> None:
        administrator = cast(User, AdministratorFactory())
        activate_stock_control(
            ProductFactory(name="Agotadas"), count=0, actor=administrator
        )
        _low_stock_product("Bajas", administrator)
        activate_stock_control(
            ProductFactory(name="Normales"), count=20, actor=administrator
        )
        # No control at all: unknown stock, never one of the three figures.
        ProductFactory(name="Sin control", is_active=True)
        # Commercially inactive, even with an active control and a critical
        # balance: visible in Existencias, in none of these counters.
        activate_stock_control(
            ProductFactory(name="Agotadas inactivas", is_active=False),
            count=0,
            actor=administrator,
        )
        inactive_low = cast(
            Product,
            ProductFactory(name="Bajas inactivas", is_active=False),
        )
        activate_stock_control(inactive_low, count=1, actor=administrator)
        set_minimum_level(inactive_low, min_level=5, actor=administrator)
        # A frozen generation is uncontrolled, whatever it froze at.
        frozen = cast(Product, ProductFactory(name="Control congelado"))
        activate_stock_control(frozen, count=0, actor=administrator)
        deactivate_stock_control(frozen, actor=administrator)

        section = inventory_section()

        assert section == InventorySection(out_of_stock=1, low=1, total=3)
        assert section.alert_count == 2

    def test_inventory_section_when_the_catalog_is_empty_should_answer_zeroes(
        self,
    ) -> None:
        assert inventory_section() == InventorySection(out_of_stock=0, low=0, total=0)

    def test_alert_count_property_should_equal_the_shipped_badge_read(self) -> None:
        """The section and the badge draw their two counters from one population."""
        administrator = cast(User, AdministratorFactory())
        activate_stock_control(
            ProductFactory(name="Agotadas A"), count=0, actor=administrator
        )
        activate_stock_control(
            ProductFactory(name="Agotadas B"), count=0, actor=administrator
        )
        _low_stock_product("Bajas", administrator)
        activate_stock_control(
            ProductFactory(name="Normales"), count=20, actor=administrator
        )
        ProductFactory(name="Sin control", is_active=True)

        section = inventory_section()

        assert section.alert_count == alert_count()

    def test_inventory_section_when_measured_should_cost_one_grouped_statement(
        self,
    ) -> None:
        administrator = cast(User, AdministratorFactory())
        activate_stock_control(
            ProductFactory(name="Agotadas"), count=0, actor=administrator
        )
        _low_stock_product("Bajas", administrator)

        with CaptureQueriesContext(connection) as queries:
            inventory_section()

        assert len(queries.captured_queries) == 1

    def test_inventory_section_when_more_products_are_added_should_not_add_a_statement(
        self,
    ) -> None:
        administrator = cast(User, AdministratorFactory())
        activate_stock_control(
            ProductFactory(name="Agotadas"), count=0, actor=administrator
        )

        with CaptureQueriesContext(connection) as small:
            inventory_section()

        for index in range(10):
            activate_stock_control(
                ProductFactory(name=f"Producto {index}"),
                count=index,
                actor=administrator,
            )

        with CaptureQueriesContext(connection) as large:
            inventory_section()

        assert len(large.captured_queries) == len(small.captured_queries) == 1

    @pytest.mark.parametrize("period", ["hoy", "7dias", "mes"])
    def test_inventory_section_when_the_period_changes_should_keep_the_snapshot(
        self, period: str
    ) -> None:
        """Stock health has no window: the selected period moves no counter."""
        administrator = cast(User, AdministratorFactory())
        activate_stock_control(
            ProductFactory(name="Agotadas"), count=0, actor=administrator
        )

        section = dashboard_sections(administrator, period).inventory

        assert section == InventorySection(out_of_stock=1, low=0, total=1)


class TestInventorySectionGate:
    """``inventory.view`` decides the section before its aggregation runs."""

    def test_inventory_section_when_permission_is_held_should_be_returned(self) -> None:
        administrator = cast(User, AdministratorFactory())
        activate_stock_control(
            ProductFactory(name="Agotadas"), count=0, actor=administrator
        )

        sections = dashboard_sections(administrator)

        assert sections.inventory == InventorySection(out_of_stock=1, low=0, total=1)

    def test_inventory_section_when_view_is_revoked_should_not_be_aggregated(
        self,
    ) -> None:
        administrator = AdministratorFactory()
        revoke_permission(administrator, "inventory.view")

        with mock.patch("apps.reports.services.inventory_section") as aggregation:
            sections = dashboard_sections(administrator)

        aggregation.assert_not_called()
        assert sections.inventory is None

    def test_inventory_section_when_account_is_inactive_should_be_absent(self) -> None:
        administrator = AdministratorFactory()
        administrator.is_active = False

        with mock.patch("apps.reports.services.inventory_section") as aggregation:
            sections = dashboard_sections(administrator)

        aggregation.assert_not_called()
        assert sections.inventory is None
