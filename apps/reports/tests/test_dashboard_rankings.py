"""The dashboard's top-5 rankings (seam S2).

The two rankings are sales figures like the cards above them: the same
window, the same valid-sale status set (``active`` + ``modified``; cancelled
Sales excluded) and the same ``sales.view_all`` gate at the composition point.
What each one adds is an ordering - vendors by amount, products by units -
and, for the vendors, the dates the deep link to the Administrator's sales
list has to carry.

Two rules keep the rankings honest rather than merely sortable, and both are
asserted here:

* a row that cannot be linked is still shown (a deactivated vendor sold in
  the period, and that sale is history nobody may hide), and
* no link is offered that would not work - the sales list's vendor filter
  only accepts active users, and the filter form refuses a future date, so
  a link that ignored either would open a list the Administrator did not ask
  for.

What the screen *says* is asserted in the Dashboard's HTTP suite; what it
*computes* is asserted here.
"""

from datetime import date, timedelta
from unittest import mock

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext

from apps.accounts.tests.factories import AdministratorFactory, VendorFactory
from apps.products.tests.factories import ProductFactory
from apps.reports.services import (
    RANKING_LIMIT,
    clients_section,
    dashboard_sections,
    product_ranking_section,
    products_section,
    sales_section,
    trend_section,
    vendor_ranking_section,
)
from apps.sales.models import Sale
from apps.sales.tests.factories import SaleFactory, SaleItemFactory
from tests.dates import local_instant
from tests.permissions import revoke_permission

pytestmark = pytest.mark.django_db

#: A pinned reference day, so the window assertions never depend on the day
#: the suite runs: the 20th leaves "mes" a 20-day window, and the last day
#: of that month is in the future - which is exactly the case the deep link
#: has to clamp.
TODAY = date(2026, 10, 20)


class TestVendorRanking:
    """The vendors of the window, by amount, in a stable order."""

    def test_when_amounts_differ_should_order_by_amount_descending(self) -> None:
        ana = VendorFactory(first_name="Ana", last_name="Ruiz")
        ben = VendorFactory(first_name="Ben", last_name="Soto")
        SaleFactory(vendor=ana, total=1000, created_at=local_instant(TODAY))
        SaleFactory(vendor=ben, total=3000, created_at=local_instant(TODAY))

        section = vendor_ranking_section("mes", today=TODAY)

        assert [row.vendor for row in section.rows] == [ben, ana]
        assert [row.total for row in section.rows] == [3000, 1000]

    def test_when_amounts_tie_should_order_by_name_ascending(self) -> None:
        zoe = VendorFactory(first_name="Zoe", last_name="Acosta")
        ana = VendorFactory(first_name="Ana", last_name="Ruiz")
        SaleFactory(vendor=zoe, total=2000, created_at=local_instant(TODAY))
        SaleFactory(vendor=ana, total=2000, created_at=local_instant(TODAY))

        section = vendor_ranking_section("mes", today=TODAY)

        assert [row.vendor for row in section.rows] == [ana, zoe]

    def test_when_there_are_more_than_five_vendors_should_keep_the_five_largest(
        self,
    ) -> None:
        vendors = [
            VendorFactory(first_name=f"Vendor{index}", last_name=f"Last{index}")
            for index in range(6)
        ]
        for index, vendor in enumerate(vendors):
            SaleFactory(
                vendor=vendor,
                total=1000 * (index + 1),
                created_at=local_instant(TODAY),
            )

        section = vendor_ranking_section("mes", today=TODAY)

        assert len(section.rows) == RANKING_LIMIT
        assert [row.total for row in section.rows] == [6000, 5000, 4000, 3000, 2000]

    @pytest.mark.parametrize(
        "status",
        [Sale.Status.ACTIVE, Sale.Status.MODIFIED],
    )
    def test_should_include_active_and_modified_sales(self, status: str) -> None:
        """The status set is the cards' status set: valid Sales count."""
        vendor = VendorFactory()
        SaleFactory(
            vendor=vendor,
            total=2500,
            status=status,
            created_at=local_instant(TODAY),
        )

        section = vendor_ranking_section("mes", today=TODAY)

        assert len(section.rows) == 1
        assert section.rows[0].total == 2500

    def test_when_the_only_sale_is_cancelled_should_not_rank_the_vendor(
        self,
    ) -> None:
        vendor = VendorFactory()
        SaleFactory(
            vendor=vendor,
            total=2500,
            status=Sale.Status.CANCELLED,
            created_at=local_instant(TODAY),
        )

        section = vendor_ranking_section("mes", today=TODAY)

        assert section.rows == ()

    def test_when_the_sale_is_outside_the_window_should_not_count_it(self) -> None:
        vendor = VendorFactory()
        SaleFactory(vendor=vendor, total=1000, created_at=local_instant(TODAY))
        SaleFactory(
            vendor=vendor,
            total=999_000,
            created_at=local_instant(TODAY - timedelta(days=40)),
        )

        section = vendor_ranking_section("mes", today=TODAY)

        assert len(section.rows) == 1
        assert section.rows[0].total == 1000

    def test_when_the_vendor_is_deactivated_should_keep_the_row_unlinked(self) -> None:
        """The sale happened; the row stays, but the link would not work.

        The sales list's vendor filter only accepts active users, so a link
        to a deactivated vendor opens the list *unfiltered* - worse than no
        link at all, because it looks like a filter.
        """
        vendor = VendorFactory(is_active=False)
        SaleFactory(vendor=vendor, total=1500, created_at=local_instant(TODAY))

        section = vendor_ranking_section("mes", today=TODAY)

        assert len(section.rows) == 1
        assert section.rows[0].vendor == vendor
        assert section.rows[0].is_filterable is False

    def test_when_the_vendor_is_active_should_offer_the_link(self) -> None:
        vendor = VendorFactory()
        SaleFactory(vendor=vendor, total=1500, created_at=local_instant(TODAY))

        section = vendor_ranking_section("mes", today=TODAY)

        assert section.rows[0].is_filterable is True

    def test_when_the_period_has_no_sales_should_return_no_rows(self) -> None:
        section = vendor_ranking_section("mes", today=TODAY)

        assert section.rows == ()

    def test_should_bound_the_link_to_the_days_the_window_shows(self) -> None:
        """The link carries the visible window, never a day the user cannot pick."""
        section = vendor_ranking_section("mes", today=TODAY)

        assert section.date_from == date(2026, 10, 1)
        # The month has 31 days, but the Administrator cannot ask the filter
        # for a day that has not happened: the last visible day is today.
        assert section.date_to == TODAY

    def test_when_the_period_is_7dias_should_bound_the_link_to_its_seven_days(
        self,
    ) -> None:
        section = vendor_ranking_section("7dias", today=TODAY)

        assert section.date_from == TODAY - timedelta(days=6)
        assert section.date_to == TODAY

    def test_when_the_period_is_hoy_should_bound_the_link_to_today(self) -> None:
        section = vendor_ranking_section("hoy", today=TODAY)

        assert section.date_from == TODAY
        assert section.date_to == TODAY

    def test_should_never_offer_a_date_after_today(self) -> None:
        """The filter form refuses a future date, so the link must not carry one."""
        for period in ("hoy", "7dias", "mes"):
            section = vendor_ranking_section(period, today=TODAY)

            assert section.date_to <= TODAY


class TestProductRanking:
    """The products of the window, by units, in a stable order."""

    def test_should_order_by_units_then_amount_then_name(self) -> None:
        gaseosa = ProductFactory(name="Gaseosa")
        chocolate = ProductFactory(name="Chocolate")
        manzana = ProductFactory(name="Manzana")
        papitas = ProductFactory(name="Papitas")
        vendor = VendorFactory()
        sale = SaleFactory(vendor=vendor, total=19500, created_at=local_instant(TODAY))
        SaleItemFactory(sale=sale, product=gaseosa, quantity=9, unit_price=1000)
        SaleItemFactory(sale=sale, product=chocolate, quantity=3, unit_price=1500)
        SaleItemFactory(sale=sale, product=manzana, quantity=3, unit_price=1000)
        SaleItemFactory(sale=sale, product=papitas, quantity=3, unit_price=1000)

        section = product_ranking_section("mes", today=TODAY)

        assert [row.product for row in section.rows] == [
            gaseosa,
            chocolate,
            manzana,
            papitas,
        ]
        assert [row.units for row in section.rows] == [9, 3, 3, 3]
        assert [row.total for row in section.rows] == [9000, 4500, 3000, 3000]

    def test_when_there_are_more_than_five_products_should_keep_the_five_largest(
        self,
    ) -> None:
        vendor = VendorFactory()
        for index in range(6):
            product = ProductFactory(name=f"Producto {index}")
            SaleItemFactory(
                sale=SaleFactory(vendor=vendor, created_at=local_instant(TODAY)),
                product=product,
                quantity=index + 1,
                unit_price=1000,
            )

        section = product_ranking_section("mes", today=TODAY)

        assert len(section.rows) == RANKING_LIMIT
        assert [row.units for row in section.rows] == [6, 5, 4, 3, 2]

    @pytest.mark.parametrize(
        "status",
        [Sale.Status.ACTIVE, Sale.Status.MODIFIED],
    )
    def test_should_include_active_and_modified_sales(self, status: str) -> None:
        product = ProductFactory(name="Gaseosa")
        vendor = VendorFactory()
        sale = SaleFactory(
            vendor=vendor,
            total=3000,
            status=status,
            created_at=local_instant(TODAY),
        )
        SaleItemFactory(sale=sale, product=product, quantity=3, unit_price=1000)

        section = product_ranking_section("mes", today=TODAY)

        assert len(section.rows) == 1
        assert section.rows[0].units == 3
        assert section.rows[0].total == 3000

    def test_when_the_only_sale_is_cancelled_should_not_rank_the_product(
        self,
    ) -> None:
        product = ProductFactory(name="Gaseosa")
        vendor = VendorFactory()
        sale = SaleFactory(
            vendor=vendor,
            total=3000,
            status=Sale.Status.CANCELLED,
            created_at=local_instant(TODAY),
        )
        SaleItemFactory(sale=sale, product=product, quantity=3, unit_price=1000)

        section = product_ranking_section("mes", today=TODAY)

        assert section.rows == ()

    def test_when_valid_and_cancelled_sales_mix_should_sum_only_valid_units(
        self,
    ) -> None:
        """A cancelled line of the same Product must not inflate its row."""
        product = ProductFactory(name="Gaseosa")
        vendor = VendorFactory()
        valid = SaleFactory(
            vendor=vendor,
            total=2000,
            status=Sale.Status.MODIFIED,
            created_at=local_instant(TODAY),
        )
        SaleItemFactory(sale=valid, product=product, quantity=2, unit_price=1000)
        cancelled = SaleFactory(
            vendor=vendor,
            total=9000,
            status=Sale.Status.CANCELLED,
            created_at=local_instant(TODAY),
        )
        SaleItemFactory(sale=cancelled, product=product, quantity=9, unit_price=1000)

        section = product_ranking_section("mes", today=TODAY)

        assert len(section.rows) == 1
        assert section.rows[0].units == 2
        assert section.rows[0].total == 2000

    def test_when_another_sale_is_outside_the_window_should_not_inflate_the_units(
        self,
    ) -> None:
        """The window filters the lines the amount is computed from.

        If the aggregate ran over a second, unfiltered join, the units of
        every sale the product ever had would be added to the row.
        """
        product = ProductFactory(name="Gaseosa")
        vendor = VendorFactory()
        SaleItemFactory(
            sale=SaleFactory(vendor=vendor, created_at=local_instant(TODAY)),
            product=product,
            quantity=2,
            unit_price=1000,
        )
        SaleItemFactory(
            sale=SaleFactory(
                vendor=vendor,
                created_at=local_instant(TODAY - timedelta(days=40)),
            ),
            product=product,
            quantity=9,
            unit_price=1000,
        )

        section = product_ranking_section("mes", today=TODAY)

        assert len(section.rows) == 1
        assert section.rows[0].units == 2
        assert section.rows[0].total == 2000

    def test_when_the_period_has_no_sales_should_return_no_rows(self) -> None:
        section = product_ranking_section("mes", today=TODAY)

        assert section.rows == ()


class TestRankingsShareTheWindowOfTheCards:
    """Both rankings answer to the very window the cards answer to."""

    def test_vendor_ranking_should_add_up_to_the_amount_of_the_cards(self) -> None:
        vendor = VendorFactory()
        SaleFactory(vendor=vendor, total=1000, created_at=local_instant(TODAY))
        SaleFactory(
            vendor=vendor,
            total=500,
            status=Sale.Status.CANCELLED,
            created_at=local_instant(TODAY),
        )
        SaleFactory(
            vendor=vendor,
            total=999_000,
            created_at=local_instant(TODAY - timedelta(days=40)),
        )

        ranking = vendor_ranking_section("mes", today=TODAY)
        cards = sales_section("mes", today=TODAY)

        assert cards.count == 1
        assert cards.total == 1000
        assert sum(row.total for row in ranking.rows) == cards.total

    def test_product_ranking_should_add_up_to_the_amount_of_the_cards(self) -> None:
        product = ProductFactory(name="Gaseosa")
        vendor = VendorFactory()
        sale = SaleFactory(vendor=vendor, total=3000, created_at=local_instant(TODAY))
        SaleItemFactory(sale=sale, product=product, quantity=3, unit_price=1000)

        ranking = product_ranking_section("mes", today=TODAY)
        cards = sales_section("mes", today=TODAY)

        assert sum(row.total for row in ranking.rows) == cards.total


class TestCompositionPoint:
    """The rankings are decided by permission before any query runs."""

    def test_should_return_both_rankings_to_a_privileged_administrator(self) -> None:
        sections = dashboard_sections(AdministratorFactory(), "mes")

        assert sections.vendor_ranking is not None
        assert sections.product_ranking is not None

    def test_when_view_all_is_revoked_should_not_aggregate_the_rankings(self) -> None:
        administrator = AdministratorFactory()
        revoke_permission(administrator, "sales.view_all")

        with (
            mock.patch("apps.reports.services.vendor_ranking_section") as vendors,
            mock.patch("apps.reports.services.product_ranking_section") as products,
        ):
            sections = dashboard_sections(administrator)

        vendors.assert_not_called()
        products.assert_not_called()
        assert sections.vendor_ranking is None
        assert sections.product_ranking is None

    def test_when_products_view_is_revoked_should_keep_the_ranking_unlinked(
        self,
    ) -> None:
        """The catalog link is a *different* permission from the section's own.

        The ranking is a sales figure, so it survives a ``products.view``
        revoke; only the way out of it disappears.
        """
        administrator = AdministratorFactory()
        revoke_permission(administrator, "products.view")

        sections = dashboard_sections(administrator, "mes")

        assert sections.product_ranking is not None
        assert sections.product_ranking.can_view_catalog is False

    def test_when_products_view_is_held_should_offer_the_catalog_link(self) -> None:
        sections = dashboard_sections(AdministratorFactory(), "mes")

        assert sections.product_ranking is not None
        assert sections.product_ranking.can_view_catalog is True


class TestQueryBudget:
    """The rankings are two reads, and they do not grow with the row count."""

    def test_when_measured_should_cost_one_query_each(self) -> None:
        vendor = VendorFactory()
        product = ProductFactory(name="Gaseosa")
        sale = SaleFactory(vendor=vendor, created_at=local_instant(TODAY))
        SaleItemFactory(sale=sale, product=product, quantity=1, unit_price=1000)
        cancelled = SaleFactory(
            vendor=vendor,
            status=Sale.Status.CANCELLED,
            created_at=local_instant(TODAY),
        )
        SaleItemFactory(sale=cancelled, product=product, quantity=1, unit_price=1000)

        with CaptureQueriesContext(connection) as queries:
            vendor_ranking_section("mes", today=TODAY)
            product_ranking_section("mes", today=TODAY)

        assert len(queries) == 2

    def test_when_measured_should_stay_within_the_dashboard_budget(self) -> None:
        """Every aggregation of the screen together, still within the budget."""
        SaleFactory(created_at=local_instant(TODAY))

        with CaptureQueriesContext(connection) as queries:
            sales_section("7dias")
            trend_section("7dias", today=TODAY)
            clients_section()
            products_section()
            vendor_ranking_section("7dias", today=TODAY)
            product_ranking_section("7dias", today=TODAY)

        assert len(queries) <= 7

    def test_when_the_rows_grow_should_not_cost_more_queries(self) -> None:
        """A grouped read costs what its grouping costs, not what it returns.

        The budget's other half: the count must not follow the number of Sale
        rows, or a good month would quietly make the screen compete with the
        Vendors registering sales (spec, Performance).
        """
        vendor = VendorFactory()
        product = ProductFactory(name="Gaseosa")
        SaleItemFactory(
            sale=SaleFactory(vendor=vendor, created_at=local_instant(TODAY)),
            product=product,
            quantity=1,
            unit_price=1000,
        )

        def measure() -> int:
            with CaptureQueriesContext(connection) as queries:
                vendor_ranking_section("mes", today=TODAY)
                product_ranking_section("mes", today=TODAY)
            return len(queries)

        baseline = measure()
        for _ in range(12):
            SaleItemFactory(
                sale=SaleFactory(vendor=vendor, created_at=local_instant(TODAY)),
                product=product,
                quantity=1,
                unit_price=1000,
            )

        assert measure() == baseline


def test_rankings_should_not_depend_on_the_viewer_being_a_vendor() -> None:
    """Any account that registered a Sale is ranked, whoever it is.

    The Administrator can also register a Sale, and the sales list's vendor
    filter accepts any active User - a ranking that hid them would show a
    smaller total than the cards right above it.
    """
    administrator = AdministratorFactory()
    SaleFactory(vendor=administrator, total=1000, created_at=local_instant(TODAY))

    section = vendor_ranking_section("mes", today=TODAY)

    assert [row.vendor for row in section.rows] == [administrator]
