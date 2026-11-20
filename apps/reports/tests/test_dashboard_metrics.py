"""Tests for the dashboard's aggregation functions.

Each section of the dashboard is computed by its own function -
``sales_section`` (valid Sales of the selected period's window: ``active`` +
``modified``, cancelled Sales excluded by their current status),
``clients_section`` and ``products_section`` (the active catalog counts) - and
only the authorized ones are invoked by the composition point
(``dashboard_sections``, covered in ``test_dashboard_sections.py``). Windows
are resolved in the configured local time zone (America/Bogota), so a Sale from
outside the window - or from the wrong side of a local midnight - must never
leak in.

The sales figure also carries its comparison against the equivalent previous
window (absolute delta, signed percentage) and the period's average per valid
sale - both computed inside this same aggregation, so they always share its
window, its status set and its permission.

What each figure *means* on screen is asserted in the Dashboard's HTTP suite;
what each one *computes* is asserted here.
"""

import re
from datetime import UTC, date, datetime, timedelta
from typing import cast

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from apps.customers.tests.factories import ClientFactory
from apps.products.tests.factories import ProductFactory
from apps.reports.services import (
    PERIOD_CHOICES,
    clients_section,
    period_windows,
    products_section,
    sales_section,
)
from apps.sales.models import Sale
from apps.sales.tests.factories import SaleFactory
from tests.dates import local_instant

pytestmark = pytest.mark.django_db

ALL_PERIODS = [choice.slug for choice in PERIOD_CHOICES]


def _local_now() -> datetime:
    return timezone.localtime()


def _sale_in_previous_month() -> None:
    """Force an existing Sale's created_at into the previous month."""
    sale = SaleFactory()
    first_of_month = _local_now().replace(
        day=1, hour=0, minute=0, second=0, microsecond=0
    )
    previous_month_start = first_of_month - timedelta(days=1)
    Sale.objects.filter(pk=sale.pk).update(
        created_at=previous_month_start - timedelta(days=1)
    )


def _sale_in_current_month(**kwargs: object) -> Sale:
    return cast(Sale, SaleFactory(**kwargs))


def test_sections_when_no_data_should_all_be_zero() -> None:
    sales = sales_section()
    clients = clients_section()
    products = products_section()

    assert sales.count == 0
    assert sales.total == 0
    # Nothing to divide by, on either side: the screen's dash for the average,
    # and for a percentage whose previous window holds no figure either.
    assert sales.average is None
    assert sales.count_change.delta == 0
    assert sales.count_change.percent == "—"
    assert sales.count_change.percent_label == "Sin datos del período anterior"
    assert sales.count_change.has_comparison is False
    assert sales.total_change.delta == 0
    assert sales.total_change.percent == "—"
    assert sales.total_change.percent_label == "Sin datos del período anterior"
    assert sales.total_change.has_comparison is False
    assert sales.average is None
    assert sales.average_change.delta == 0
    assert sales.average_change.percent == "—"
    assert sales.average_change.percent_label == "Sin datos del período anterior"
    assert clients.count == 0
    assert products.count == 0


def test_sales_section_should_count_only_current_month_sales() -> None:
    _sale_in_current_month(total=2000)
    _sale_in_current_month(total=3000)
    _sale_in_previous_month()

    sales = sales_section()

    assert sales.count == 2
    assert sales.total == 5000


def test_sales_section_should_include_only_active_and_modified_sales() -> None:
    """A cancelled Sale is excluded by its current status (ADR 0021)."""
    _sale_in_current_month(status=Sale.Status.ACTIVE, total=1000)
    _sale_in_current_month(status=Sale.Status.MODIFIED, total=2000)
    _sale_in_current_month(status=Sale.Status.CANCELLED, total=3000)

    sales = sales_section()

    assert sales.count == 2
    assert sales.total == 3000


def test_sales_section_when_only_cancelled_sales_exist_should_report_zero() -> None:
    _sale_in_current_month(status=Sale.Status.CANCELLED, total=3000)

    sales = sales_section()

    assert sales.count == 0
    assert sales.total == 0
    assert sales.average is None


def test_catalog_sections_should_count_only_active_clients_and_products() -> None:
    ClientFactory(is_active=True)
    ClientFactory(is_active=False)
    ProductFactory(is_active=True)
    ProductFactory(is_active=False)

    assert clients_section().count == 1
    assert products_section().count == 1


def test_sales_section_when_current_month_boundary_should_not_leak() -> None:
    """A sale exactly one day after month end falls outside the window."""
    _sale_in_current_month()
    _sale_in_previous_month()
    sale = SaleFactory()
    Sale.objects.filter(pk=sale.pk).update(
        created_at=(
            _local_now().replace(day=1, hour=0, minute=0, second=0, microsecond=0)
            + timedelta(days=45)
        )
    )

    assert sales_section().count == 1


def test_sections_should_be_typed_and_money_as_whole_pesos() -> None:
    """Money stays a whole-peso ``int``: the type the ``money`` filter renders.

    ``Sale.total`` is an integer number of pesos (BR-021), so its sum is one
    too - the same contract ``apps.sales.templatetags.money`` accepts
    (``Price`` is ``int | str``) and the one the Administrator sale list
    already feeds that filter with. A ``Decimal`` here would not render as
    money at all: the filter rejects it rather than rounding it.
    """
    _sale_in_current_month(total=1234)
    _sale_in_current_month(total=766)

    sales = sales_section()
    clients = clients_section()
    products = products_section()

    assert isinstance(sales.total, int)
    assert sales.total == 2000
    assert isinstance(sales.count, int)
    assert isinstance(clients.count, int)
    assert isinstance(products.count, int)


def test_sales_section_when_period_is_hoy_should_count_only_the_local_day() -> None:
    """Only today's local day: yesterday's Sale never leaks into "Hoy"."""
    today = timezone.localdate()
    SaleFactory(created_at=local_instant(today), total=1250)
    SaleFactory(created_at=local_instant(today - timedelta(days=1)), total=999_000)

    sales = sales_section("hoy")

    assert sales.count == 1
    assert sales.total == 1250


def test_sales_section_when_0030_local_should_count_the_local_day() -> None:
    """00:30 ``America/Bogota`` is 05:30 UTC of the same business day."""
    today = timezone.localdate()
    just_after_midnight = local_instant(today, hour=0, minute=30)
    SaleFactory(created_at=just_after_midnight, total=700)
    SaleFactory(
        created_at=local_instant(today - timedelta(days=1), hour=23, minute=59),
        total=999_000,
    )

    # The offset the window is built on: the business day starts five hours
    # before UTC's, so an instant in the same UTC day is not the same day.
    as_utc = just_after_midnight.astimezone(UTC)
    assert (as_utc.hour, as_utc.minute) == (5, 30)

    sales = sales_section("hoy")

    assert sales.count == 1
    assert sales.total == 700


def test_sales_section_when_7dias_should_span_the_last_seven_days() -> None:
    """Day minus six is in, day minus seven is out: exactly seven days."""
    today = timezone.localdate()
    SaleFactory(created_at=local_instant(today - timedelta(days=6)), total=600)
    SaleFactory(created_at=local_instant(today - timedelta(days=7)), total=700_000)

    sales = sales_section("7dias")

    assert sales.count == 1
    assert sales.total == 600


def test_sales_section_when_mes_should_keep_the_calendar_month_rule() -> None:
    """The explicit slug is the very window the default argument had."""
    _sale_in_current_month(total=2000)
    _sale_in_previous_month()

    assert sales_section("mes").count == 1
    assert sales_section().count == sales_section("mes").count


def test_sales_section_when_period_has_no_sales_should_be_zero_not_blank() -> None:
    """An empty window answers a count and an amount of 0, never ``None``."""
    for period in ALL_PERIODS:
        sales = sales_section(period)

        assert sales.count == 0
        assert sales.total == 0
        assert sales.average is None
        assert sales.total_change.delta == 0
        assert sales.total_change.percent == "—"


def test_aggregations_when_measured_should_stay_within_the_query_budget() -> None:
    """The dashboard sections' own budget (<= 7), counted at the service seam.

    The full GET is hardened separately (dashboard ticket 07), and so is the
    composition point's permission read: what is measured here is the
    aggregation the sections are responsible for, and it must not grow with
    the number of Sale rows either.
    """
    SaleFactory(created_at=local_instant(timezone.localdate()))
    SaleFactory(created_at=local_instant(timezone.localdate(), hour=23))
    SaleFactory(
        created_at=local_instant(timezone.localdate()),
        status=Sale.Status.CANCELLED,
    )
    ClientFactory(is_active=True)
    ProductFactory(is_active=True)

    with CaptureQueriesContext(connection) as queries:
        sales_section("7dias")
        clients_section()
        products_section()

    assert len(queries) <= 7


def test_sales_section_when_measured_should_read_both_windows_in_one_query() -> None:
    """The comparison rides on the card's own read, never a second one.

    The two windows are disjoint ranges, so a filtered aggregate covers both in
    a single statement - what keeps the screen's query count independent of the
    new figure rather than doubling the most expensive read on the page.
    """
    SaleFactory(created_at=local_instant(timezone.localdate()))
    SaleFactory(created_at=local_instant(timezone.localdate() - timedelta(days=1)))
    SaleFactory(
        created_at=local_instant(timezone.localdate()),
        status=Sale.Status.CANCELLED,
    )

    with CaptureQueriesContext(connection) as queries:
        sales_section("7dias")

    assert len(queries) == 1


class TestComparisonWithTheEquivalentPreviousPeriod:
    """Every sales figure answers to the window it is compared against.

    Same window rules, same status set and same permission as the base cards -
    the comparison is part of the sales surface, never a second figure with its
    own rules - and a percentage that is always signed, one decimal, comma as
    the decimal separator, and never divides by zero.
    """

    def test_when_hoy_should_compare_against_the_previous_calendar_day(self) -> None:
        today = date(2026, 10, 20)
        SaleFactory(created_at=local_instant(today), total=1250)
        SaleFactory(created_at=local_instant(today - timedelta(days=1)), total=500)
        # Two days back: outside the previous day, so it belongs to neither
        # side of the comparison - leaking it would move every figure below.
        SaleFactory(created_at=local_instant(today - timedelta(days=2)), total=999_000)

        sales = sales_section("hoy", today=today)

        assert sales.count == 1
        assert sales.count_change.delta == 0
        assert sales.count_change.percent == "+0,0 %"
        assert sales.total_change.delta == 750
        assert sales.total_change.percent == "+150,0 %"

    def test_when_7dias_should_compare_against_the_seven_days_immediately_before(
        self,
    ) -> None:
        """Exactly seven days before: day minus 13 is in, day minus 14 is out."""
        today = date(2026, 10, 20)
        SaleFactory(created_at=local_instant(today - timedelta(days=6)), total=300)
        SaleFactory(created_at=local_instant(today - timedelta(days=7)), total=100)
        SaleFactory(created_at=local_instant(today - timedelta(days=13)), total=50)
        SaleFactory(created_at=local_instant(today - timedelta(days=14)), total=900)

        sales = sales_section("7dias", today=today)

        assert sales.count == 1
        assert sales.count_change.delta == -1
        assert sales.count_change.percent == "-50,0 %"
        assert sales.total_change.delta == 150
        assert sales.total_change.percent == "+100,0 %"

    def test_when_mes_should_compare_against_the_equivalent_days_of_the_previous_month(
        self,
    ) -> None:
        """Only the equivalent days count; the rest of the month before is out."""
        today = date(2026, 10, 20)
        SaleFactory(created_at=local_instant(date(2026, 10, 10)), total=1200)
        SaleFactory(created_at=local_instant(date(2026, 9, 10)), total=400)
        SaleFactory(created_at=local_instant(date(2026, 9, 25)), total=900)

        sales = sales_section("mes", today=today)

        assert sales.count == 1
        assert sales.count_change.delta == 0
        assert sales.count_change.percent == "+0,0 %"
        assert sales.total_change.delta == 800
        assert sales.total_change.percent == "+200,0 %"

    def test_when_day_31_against_a_30_day_month_should_never_overlap(self) -> None:
        """The cut keeps the two windows disjoint - no double-counted day.

        ``N = min(31, 30) = 30``, so the previous window closes on May 1st
        (exclusive): the May 1st Sale belongs to the month in progress alone.
        An uncapped comparison would have counted it twice.
        """
        today = date(2026, 5, 31)
        SaleFactory(created_at=local_instant(date(2026, 5, 1)), total=700)
        SaleFactory(created_at=local_instant(date(2026, 4, 15)), total=300)

        sales = sales_section("mes", today=today)

        assert sales.count == 1
        assert sales.count_change.delta == 0
        assert sales.count_change.percent == "+0,0 %"
        assert sales.total_change.delta == 400

    def test_when_the_month_starts_should_compare_exactly_one_day(self) -> None:
        """On the 1st the comparison is a single day, not the whole month before."""
        today = date(2026, 5, 1)
        SaleFactory(created_at=local_instant(date(2026, 5, 1)), total=250)
        SaleFactory(created_at=local_instant(date(2026, 4, 1)), total=100)
        SaleFactory(created_at=local_instant(date(2026, 4, 15)), total=900)

        sales = sales_section("mes", today=today)

        assert sales.count_change.delta == 0
        assert sales.total_change.delta == 150

    def test_when_the_previous_period_is_empty_should_render_a_dash_percent(
        self,
    ) -> None:
        """No previous figure means no data to compare with - never a +/-."""
        today = date(2026, 10, 20)
        SaleFactory(created_at=local_instant(today), total=1250)

        sales = sales_section("hoy", today=today)

        assert sales.count_change.delta == 1
        assert sales.count_change.percent == "—"
        assert sales.count_change.percent_label == "Sin datos del período anterior"
        assert sales.count_change.has_comparison is False
        assert sales.total_change.delta == 1250
        assert sales.total_change.percent == "—"
        assert sales.total_change.percent_label == "Sin datos del período anterior"
        assert sales.total_change.has_comparison is False

    @pytest.mark.parametrize(
        ("today_total", "previous_total", "percent"),
        [
            (4000, 1000, "+300,0 %"),
            (500, 1000, "-50,0 %"),
            (1000, 1000, "+0,0 %"),
            (4000, 3000, "+33,3 %"),
            (1000, 3000, "-66,7 %"),
        ],
        ids=["subida", "bajada", "sin_cambio", "un_decimal", "redondeo_hacia_arriba"],
    )
    def test_percent_should_be_signed_with_one_decimal_and_a_comma(
        self,
        today_total: int,
        previous_total: int,
        percent: str,
    ) -> None:
        today = date(2026, 10, 20)
        SaleFactory(created_at=local_instant(today), total=today_total)
        SaleFactory(
            created_at=local_instant(today - timedelta(days=1)),
            total=previous_total,
        )

        sales = sales_section("hoy", today=today)

        assert sales.total_change.percent == percent
        assert re.fullmatch(r"[+-]\d+,\d %", sales.total_change.percent)

    def test_count_percent_should_follow_the_same_format(self) -> None:
        """A count ratio is not a money ratio: same rules, whole numbers."""
        today = date(2026, 10, 20)
        for _ in range(4):
            SaleFactory(created_at=local_instant(today))
        for _ in range(3):
            SaleFactory(created_at=local_instant(today - timedelta(days=1)))

        sales = sales_section("hoy", today=today)

        assert sales.count_change.delta == 1
        assert sales.count_change.percent == "+33,3 %"

    @pytest.mark.parametrize("period", ALL_PERIODS)
    def test_comparison_should_use_the_same_window_and_statuses_as_the_cards(
        self,
        period: str,
    ) -> None:
        """Both windows count active and modified Sales only.

        The two current-window valid Sales and the one previous-window valid
        Sale are built by walking the very windows the cards aggregate, so a
        figure that drifted onto another window - or onto another status set -
        would show up as a delta that cannot be reconciled with those valid
        rows. The cancelled Sales on both sides must contribute nothing.
        """
        windows = period_windows(period)
        current = windows.current.start + timedelta(hours=12)
        previous = windows.previous.start + timedelta(hours=12)
        SaleFactory(created_at=current, status=Sale.Status.ACTIVE, total=1000)
        SaleFactory(created_at=current, status=Sale.Status.MODIFIED, total=1000)
        SaleFactory(created_at=current, status=Sale.Status.CANCELLED, total=1000)
        SaleFactory(created_at=previous, status=Sale.Status.ACTIVE, total=1000)
        SaleFactory(created_at=previous, status=Sale.Status.CANCELLED, total=2000)

        sales = sales_section(period)

        assert sales.count == 2
        assert sales.count_change.delta == 1
        assert sales.count_change.percent == "+100,0 %"
        assert sales.total_change.delta == 1000
        assert sales.total_change.percent == "+100,0 %"


class TestAveragePerValidSale:
    """The period amount over the period count, honest when there is nothing."""

    def test_average_should_divide_the_period_amount_by_the_period_count(
        self,
    ) -> None:
        today = date(2026, 10, 20)
        SaleFactory(created_at=local_instant(today), total=1000)
        SaleFactory(created_at=local_instant(today), total=1500)

        sales = sales_section("hoy", today=today)

        assert sales.average == 1250

    def test_average_when_the_window_has_no_sales_should_be_none(self) -> None:
        """``None`` is what the screen renders as its dash; ``0`` would lie."""
        sales = sales_section("hoy", today=date(2026, 10, 20))

        assert sales.average is None

    def test_average_should_ignore_the_previous_window(self) -> None:
        """The average is of *this* period: yesterday's takings never dilute it."""
        today = date(2026, 10, 20)
        SaleFactory(created_at=local_instant(today), total=1000)
        SaleFactory(created_at=local_instant(today - timedelta(days=1)), total=9000)

        sales = sales_section("hoy", today=today)

        assert sales.average == 1000

    def test_average_should_exclude_cancelled_sales(self) -> None:
        """The average covers the same valid Sales as its count and total."""
        today = date(2026, 10, 20)
        SaleFactory(created_at=local_instant(today), total=1000)
        SaleFactory(
            created_at=local_instant(today),
            status=Sale.Status.CANCELLED,
            total=3000,
        )

        sales = sales_section("hoy", today=today)

        assert sales.average == 1000
        assert sales.count == 1
        assert sales.total == 1000

    def test_average_rounding_should_be_a_whole_peso_of_display_only(self) -> None:
        """334 + 335 = 669 over 2 Sales is 334.5 - rounded up to whole pesos.

        The rounding is presentation only: the stored Sales are untouched, and
        the result stays the integer type the ``money`` filter renders.
        """
        today = date(2026, 10, 20)
        SaleFactory(created_at=local_instant(today), total=334)
        SaleFactory(created_at=local_instant(today), total=335)

        sales = sales_section("hoy", today=today)

        assert sales.average == 335
        assert isinstance(sales.average, int)

    def test_average_change_should_compare_both_window_averages(self) -> None:
        """UIX-107: the third card carries its own variation.

        Current window: 1000 + 1500 over two Sales = 1250. Previous window:
        one Sale of 500 = 500. The movement is 750 pesos, +150,0 % - the same
        comparison vocabulary the other two cards use.
        """
        today = date(2026, 10, 20)
        SaleFactory(created_at=local_instant(today), total=1000)
        SaleFactory(created_at=local_instant(today), total=1500)
        SaleFactory(created_at=local_instant(today - timedelta(days=1)), total=500)

        sales = sales_section("hoy", today=today)

        assert sales.average_change.delta == 750
        assert sales.average_change.percent == "+150,0 %"
        assert sales.average_change.has_comparison is True

    def test_average_change_when_both_averages_match_should_be_a_real_zero(
        self,
    ) -> None:
        """A zero movement is comparable: it keeps the delta and the 0,0 %."""
        today = date(2026, 10, 20)
        SaleFactory(created_at=local_instant(today), total=1000)
        SaleFactory(created_at=local_instant(today - timedelta(days=1)), total=1000)

        sales = sales_section("hoy", today=today)

        assert sales.average_change.delta == 0
        assert sales.average_change.percent == "+0,0 %"
        assert sales.average_change.has_comparison is True

    def test_average_change_when_the_previous_window_is_empty_should_have_no_base(
        self,
    ) -> None:
        """No previous Sales means no previous average to divide by."""
        today = date(2026, 10, 20)
        SaleFactory(created_at=local_instant(today), total=1250)

        sales = sales_section("hoy", today=today)

        assert sales.average_change.percent_label == "Sin datos del período anterior"
        assert sales.average_change.has_comparison is False

    def test_average_change_when_the_current_window_is_empty_should_read_the_drop(
        self,
    ) -> None:
        """Today's missing average compares as zero, not as "no comparison".

        The previous window did exist, so the movement is real and complete:
        the card shows the dash as its value and a -100,0 % fall beneath it.
        """
        today = date(2026, 10, 20)
        SaleFactory(created_at=local_instant(today - timedelta(days=1)), total=1000)

        sales = sales_section("hoy", today=today)

        assert sales.average is None
        assert sales.average_change.delta == -1000
        assert sales.average_change.percent == "-100,0 %"
        assert sales.average_change.has_comparison is True
