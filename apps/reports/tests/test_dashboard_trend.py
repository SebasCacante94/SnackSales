"""The dashboard's daily trend aggregation (seam S2).

``trend_section`` answers the one question the trend draws: how much was
registered and how many Sales were registered on each business-local day of
the selected window. Both figures come from the same grouped statement, so
they always cover the same records. It is a sales figure like the others -
same window, same valid-sale status set (``active`` + ``modified``; cancelled
Sales excluded) and the same ``sales.view_all`` gate at the composition point
- and it only exists where a trend can exist at all: ``hoy`` covers a single
day, and a single point is not a trend, so the provider answers ``None``
without issuing a query.

What the chart *says* on screen is asserted in the Dashboard's HTTP suite;
what it *computes* is asserted here.
"""

from datetime import UTC, date, timedelta

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext

from apps.reports.services import TrendSection, trend_section
from apps.sales.models import Sale
from apps.sales.tests.factories import SaleFactory
from tests.dates import local_instant

pytestmark = pytest.mark.django_db

#: A pinned reference day, so bucket counts never depend on the day the
#: suite runs: the 20th leaves "mes" a 20-day window to assert against, and
#: the month-boundary rules are exercised with the same pinning the
#: comparison tests use.
TODAY = date(2026, 10, 20)


def _trend(period: str) -> TrendSection:
    """Compute the trend for ``period`` and insist it exists."""
    trend = trend_section(period, today=TODAY)
    assert trend is not None, f"{period!r} should render a trend"
    return trend


def _totals_by_day(trend: TrendSection) -> dict[date, int]:
    """Return the buckets keyed by day, the shape most assertions read."""
    return {bucket.day: bucket.total for bucket in trend.buckets}


def _counts_by_day(trend: TrendSection) -> dict[date, int]:
    """Return the valid-Sale counts keyed by day, like the totals."""
    return {bucket.day: bucket.count for bucket in trend.buckets}


class TestTrendWindow:
    """The trend covers the days the window has actually lived."""

    def test_when_period_is_hoy_should_answer_no_trend_and_no_query(self) -> None:
        """One point is not a trend, so the period itself leaves it out."""
        SaleFactory(created_at=local_instant(TODAY), total=1250)

        with CaptureQueriesContext(connection) as queries:
            trend = trend_section("hoy", today=TODAY)

        assert trend is None
        assert len(queries) == 0

    def test_when_first_day_of_the_month_should_answer_no_trend(self) -> None:
        """On the 1st "mes" still holds one day - the same single point."""
        first_of_month = TODAY.replace(day=1)
        SaleFactory(created_at=local_instant(first_of_month), total=1250)

        assert trend_section("mes", today=first_of_month) is None

    def test_when_7dias_should_return_one_bucket_per_day_of_the_window(self) -> None:
        """Exactly seven days: day minus six is in, day minus seven is out."""
        SaleFactory(created_at=local_instant(TODAY), total=1250)
        SaleFactory(created_at=local_instant(TODAY - timedelta(days=6)), total=600)
        SaleFactory(created_at=local_instant(TODAY - timedelta(days=7)), total=999_000)

        trend = _trend("7dias")

        assert [bucket.day for bucket in trend.buckets] == [
            TODAY - timedelta(days=offset) for offset in range(6, -1, -1)
        ]
        totals = _totals_by_day(trend)
        assert totals[TODAY] == 1250
        assert totals[TODAY - timedelta(days=6)] == 600

    def test_when_mes_should_cover_the_first_day_through_today_only(self) -> None:
        """Day 1..today: the month's tail is not drawn as future zero days."""
        month_start = TODAY.replace(day=1)
        SaleFactory(created_at=local_instant(month_start), total=700)
        # Yesterday of the month before: outside the window, and the window
        # is the same one the cards aggregate.
        SaleFactory(
            created_at=local_instant(month_start - timedelta(days=1)), total=900
        )

        trend = _trend("mes")

        assert len(trend.buckets) == TODAY.day
        assert trend.buckets[0].day == month_start
        assert trend.buckets[-1].day == TODAY
        assert _totals_by_day(trend)[month_start] == 700

    def test_should_leave_an_explicit_zero_bucket_for_a_day_without_sales(self) -> None:
        """A day without Sales is a bucket of zero, never a hole in the series."""
        SaleFactory(created_at=local_instant(TODAY), total=1250)

        trend = _trend("7dias")

        assert [bucket.total for bucket in trend.buckets] == [0, 0, 0, 0, 0, 0, 1250]


class TestTrendDayResolution:
    """Buckets follow the business day, not the server's."""

    def test_a_sale_at_0030_local_should_land_on_the_local_day(self) -> None:
        """00:30 ``America/Bogota`` is 05:30 UTC of the same business day."""
        just_after_midnight = local_instant(TODAY, hour=0, minute=30)
        assert just_after_midnight.astimezone(UTC).hour == 5
        SaleFactory(created_at=just_after_midnight, total=700)
        SaleFactory(
            created_at=local_instant(TODAY - timedelta(days=1), hour=23, minute=59),
            total=999_000,
        )

        totals = _totals_by_day(_trend("7dias"))

        assert totals[TODAY] == 700
        assert totals[TODAY - timedelta(days=1)] == 999_000


class TestTrendAmounts:
    """The bucket amount is the same amount the cards show, per day."""

    def test_should_include_only_active_and_modified_sales(self) -> None:
        """A cancelled Sale adds neither amount nor count to the day."""
        for status in (Sale.Status.ACTIVE, Sale.Status.MODIFIED):
            SaleFactory(created_at=local_instant(TODAY), status=status, total=1000)
        SaleFactory(
            created_at=local_instant(TODAY),
            status=Sale.Status.CANCELLED,
            total=5000,
        )

        assert _totals_by_day(_trend("7dias"))[TODAY] == 2000

    def test_bucket_amounts_should_be_whole_pesos(self) -> None:
        """The type the ``money`` filter renders - an ``int``, never a float."""
        SaleFactory(created_at=local_instant(TODAY), total=1234)

        trend = _trend("7dias")

        assert all(isinstance(bucket.total, int) for bucket in trend.buckets)
        assert _totals_by_day(trend)[TODAY] == 1234

    def test_peak_should_be_the_largest_daily_amount(self) -> None:
        SaleFactory(created_at=local_instant(TODAY), total=4000)
        SaleFactory(created_at=local_instant(TODAY - timedelta(days=1)), total=1000)

        trend = _trend("7dias")

        assert trend.peak == 4000
        assert trend.has_sales is True

    def test_when_the_window_is_empty_should_answer_zero_buckets(self) -> None:
        """All zero is a computed answer, the screen's empty state - not ``None``."""
        trend = _trend("mes")

        assert [bucket.total for bucket in trend.buckets] == [0] * TODAY.day
        assert trend.peak == 0
        assert trend.has_sales is False


class TestTrendSummaryAnchors:
    """The maximum and the last day the chart labels and the summary name.

    Both the permanent chart label and the server-rendered summary line read
    these two anchors, so they can never point the Administrator at different
    days. Ties keep the earliest day: one deterministic representative of the
    largest value, not a label that moves depending on iteration order.
    """

    def test_peak_bucket_should_be_the_day_with_the_largest_amount(self) -> None:
        SaleFactory(created_at=local_instant(TODAY), total=4000)
        SaleFactory(created_at=local_instant(TODAY - timedelta(days=1)), total=1000)

        trend = _trend("7dias")

        assert trend.peak_bucket is not None
        assert trend.peak_bucket.day == TODAY
        assert trend.peak_bucket.total == 4000

    def test_peak_bucket_should_keep_the_earliest_day_when_the_largest_ties(
        self,
    ) -> None:
        tied = TODAY - timedelta(days=2)
        SaleFactory(created_at=local_instant(tied), total=4000)
        SaleFactory(created_at=local_instant(TODAY), total=4000)

        trend = _trend("7dias")

        assert trend.peak_bucket is not None
        assert trend.peak_bucket.day == tied

    def test_last_bucket_should_be_the_window_last_day_even_without_sales(
        self,
    ) -> None:
        SaleFactory(created_at=local_instant(TODAY - timedelta(days=1)), total=1000)

        trend = _trend("7dias")

        assert trend.last_bucket is not None
        assert trend.last_bucket.day == TODAY
        assert trend.last_bucket.total == 0
        assert trend.last_bucket.count == 0

    def test_when_the_window_holds_no_sales_should_answer_no_peak_bucket(
        self,
    ) -> None:
        """There is no maximum to mark; the screen renders its empty state."""
        trend = _trend("mes")

        assert trend.has_sales is False
        assert trend.peak_bucket is None
        assert trend.last_bucket is not None
        assert trend.last_bucket.day == TODAY


class TestTrendCounts:
    """The count is the same record set as the amount, one per day.

    A modified Sale counts once at its current total, a cancelled Sale counts
    zero: the count answers "how many valid Sales does this amount cover?",
    never "how many records were ever registered".
    """

    def test_a_day_with_three_sales_should_count_them_once_each(self) -> None:
        for _ in range(3):
            SaleFactory(created_at=local_instant(TODAY, hour=12), total=1000)

        trend = _trend("7dias")

        assert _counts_by_day(trend)[TODAY] == 3
        assert _totals_by_day(trend)[TODAY] == 3000

    def test_active_and_modified_sales_should_both_be_counted(self) -> None:
        """The same status set as the amount: active + modified only."""
        for status in (Sale.Status.ACTIVE, Sale.Status.MODIFIED):
            SaleFactory(created_at=local_instant(TODAY), status=status, total=1000)
        SaleFactory(
            created_at=local_instant(TODAY),
            status=Sale.Status.CANCELLED,
            total=1000,
        )

        trend = _trend("7dias")

        assert _counts_by_day(trend)[TODAY] == 2
        assert _totals_by_day(trend)[TODAY] == 2000

    def test_a_modified_sale_should_count_once_at_its_current_total(self) -> None:
        SaleFactory(
            created_at=local_instant(TODAY),
            status=Sale.Status.MODIFIED,
            total=4200,
        )

        trend = _trend("7dias")

        assert _counts_by_day(trend)[TODAY] == 1
        assert _totals_by_day(trend)[TODAY] == 4200

    def test_a_cancelled_sale_should_count_zero_and_add_no_amount(self) -> None:
        SaleFactory(
            created_at=local_instant(TODAY), status=Sale.Status.CANCELLED, total=1700
        )

        trend = _trend("7dias")

        assert _counts_by_day(trend)[TODAY] == 0
        assert _totals_by_day(trend)[TODAY] == 0

    def test_a_day_without_sales_should_count_zero(self) -> None:
        """A zero count is explicit, like the zero amount beside it."""
        SaleFactory(created_at=local_instant(TODAY), total=1250)

        counts = _counts_by_day(_trend("7dias"))

        assert counts[TODAY] == 1
        assert counts[TODAY - timedelta(days=1)] == 0

    def test_daily_counts_and_amounts_should_cover_the_same_valid_sales(self) -> None:
        """Every valid Sale adding money to a day adds exactly one to its count."""
        SaleFactory(created_at=local_instant(TODAY), total=1250)
        SaleFactory(
            created_at=local_instant(TODAY),
            status=Sale.Status.CANCELLED,
            total=700,
        )

        trend = _trend("7dias")

        assert _counts_by_day(trend)[TODAY] == 1
        assert _totals_by_day(trend)[TODAY] == 1250


class TestTrendQueryCost:
    """One grouped read per window, whatever the number of Sales."""

    def test_should_aggregate_the_window_in_a_single_query(self) -> None:
        for offset in range(7):
            for _ in range(3):
                SaleFactory(
                    created_at=local_instant(TODAY - timedelta(days=offset), hour=12),
                    total=500,
                )
        SaleFactory(
            created_at=local_instant(TODAY),
            status=Sale.Status.CANCELLED,
            total=999_000,
        )

        with CaptureQueriesContext(connection) as queries:
            trend = _trend("7dias")

        assert len(queries) == 1
        assert sum(bucket.total for bucket in trend.buckets) == 21 * 500
        assert sum(bucket.count for bucket in trend.buckets) == 21
