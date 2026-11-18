"""The dashboard's daily trend chart over HTTP (seam S1).

The trend is the sales surface drawn rather than counted: for "Últimos 7
días" and "Este mes" the Administrator gets an inline SVG the server
generated - no charting library and no JavaScript of its own - plus the
equivalent data table that makes the same numbers reachable by keyboard and
screen reader. "Hoy" draws nothing (a single point is not a trend), a
window that is entirely zero shows its empty state instead of a flat chart,
and the section answers to the same ``sales.view_all`` gate as the cards.

What each figure *computes* is asserted in ``reports`` (seam S2); what the
screen *shows* - the drawing, its accessible name and the table - is
asserted here.
"""

import re
from datetime import date, timedelta
from typing import cast
from unittest import mock

import pytest
from django.contrib.auth.models import Permission
from django.http import HttpResponse
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import User, UserPermissionOverride
from apps.accounts.tests.factories import AdministratorFactory, VendorFactory
from apps.sales.models import Sale
from apps.sales.tests.factories import SaleFactory
from tests.dates import local_instant
from tests.sessions import screen_markup, signed_in_as

pytestmark = pytest.mark.django_db

#: The copy the trend owns, written out rather than imported: a renamed or
#: reworded label must fail here, not pass because both sides moved together.
TREND_HEADING = "Importe diario de ventas registradas (incluye anuladas)"
TREND_ARIA_LABEL = (
    "Tendencia diaria del importe de ventas registradas (incluye anuladas)"
)
TREND_DESCRIPTION = (
    "Cada barra es el importe de las ventas registradas en un día del "
    "período, con las anuladas incluidas."
)
TREND_EMPTY_STATE = (
    "No hay ventas registradas en este período, así que no hay tendencia que mostrar."
)
TABLE_SUMMARY = "Ver los valores por día"
COUNT_COLUMN_HEADER = "Ventas registradas"
CANCELLED_INCLUDED_NOTE = "El importe y la cantidad incluyen las ventas anuladas."
VALUE_BAR_FILL = 'fill="#2563eb"'

#: The pinned reference day of the "mes" test. The month view cannot be
#: asserted on an arbitrary day of the month - on the 1st it is a single
#: bucket, which draws no chart by design - so the business-local date is
#: pinned here rather than freezing time (dashboard extension, testing
#: decisions: date helpers may be patched, no time-freezing library).
PINNED_TODAY = date(2026, 10, 20)


def _dashboard(query: str = "", *, user: User | None = None) -> HttpResponse:
    """GET ``/panel/`` as a business Administrator, with ``query`` appended."""
    viewer = user if user is not None else cast(User, AdministratorFactory())
    http = signed_in_as(viewer)
    return cast("HttpResponse", http.get(f"{reverse('accounts:dashboard')}{query}"))


def _trend_region(markup: str) -> str:
    """Return just the trend section's own markup, nothing else on the screen.

    The section is the only ``#trend-section`` on the page, so slicing it
    keeps a copy assertion from reading the sidebar or the cards above it.
    """
    start = markup.find('<section id="trend-section"')
    assert start != -1, "the dashboard has no trend section"
    end = markup.find("</section>", start)
    assert end != -1, "the trend section is not closed"
    return markup[start:end]


def _has_cell(region: str, text: str) -> bool:
    """Whether the region holds a table cell whose whole content is ``text``.

    The cells carry styling classes, so a literal ``<td>$ 1.250</td>`` would
    never match; the assertion stays on the value while tolerating the markup
    around it.
    """
    return (
        re.search(
            rf"<(?:td|th)[^>]*>\s*{re.escape(text)}\s*</(?:td|th)>",
            region,
        )
        is not None
    )


def _has_column_header(region: str, text: str) -> bool:
    """Whether the region holds a ``scope="col"`` header for ``text``.

    The column header must be announced as a column header, not merely be a
    cell carrying the words - screen readers navigate tables by scope.
    """
    return (
        re.search(
            rf'<th scope="col"[^>]*>\s*{re.escape(text)}\s*</th>',
            region,
        )
        is not None
    )


def _row_for_day(region: str, day: date) -> str:
    """Return the table row of ``day`` from the trend's data table.

    Rows are day-labelled by their own ``scope="row"`` header, which is what
    keeps this helper from matching the table's header row.
    """
    match = re.search(
        rf"<tr[^>]*>\s*<th scope=\"row\"[^>]*>\s*"
        rf"{re.escape(f'{day:%d/%m/%Y}')}\s*</th>.*?</tr>",
        region,
        re.DOTALL,
    )
    assert match is not None, f"the trend table has no row for {day:%d/%m/%Y}"
    return match.group(0)


def _value_bar_heights(region: str) -> list[str]:
    """Return the drawn bar heights, in day order, straight from the SVG.

    The track rectangle of each column carries another fill, so matching on
    the value bar's own colour keeps the assertion on the bars the amount
    decides - never on the grey columns behind them.
    """
    return re.findall(rf'height="(\d+)" {re.escape(VALUE_BAR_FILL)}', region)


class TestTrendChartIsDrawnForTheRightPeriods:
    """A trend needs more than one day, and only two periods have that."""

    def test_dashboard_when_period_is_7dias_should_draw_seven_daily_bars(
        self,
    ) -> None:
        today = timezone.localdate()
        SaleFactory(created_at=local_instant(today), total=1250)

        region = _trend_region(screen_markup(_dashboard("?periodo=7dias")))

        assert 'role="img"' in region
        assert f'aria-label="{TREND_ARIA_LABEL}"' in region
        # The accessible description is a real element the chart points at,
        # not a longer label squeezed into one attribute.
        assert 'aria-describedby="trend-description"' in region
        assert 'id="trend-description"' in region
        assert TREND_DESCRIPTION in region
        assert len(_value_bar_heights(region)) == 7

    def test_dashboard_when_period_is_hoy_should_render_no_chart(self) -> None:
        SaleFactory(total=1250)

        response = _dashboard("?periodo=hoy")

        sections = response.context["sections"]
        assert sections.trend is None
        assert sections.sales is not None
        body = screen_markup(response)
        assert "trend-section" not in body
        assert 'role="img"' not in body
        assert TREND_HEADING not in body
        assert TABLE_SUMMARY not in body

    def test_dashboard_when_period_is_mes_should_draw_a_bucket_per_day_to_date(
        self,
    ) -> None:
        """Day 1..today, pinned: the window's length is the point of the test."""
        SaleFactory(created_at=local_instant(PINNED_TODAY.replace(day=5)), total=2000)

        with mock.patch(
            "apps.reports.services.timezone.localdate", return_value=PINNED_TODAY
        ):
            response = _dashboard("?periodo=mes")

        region = _trend_region(screen_markup(response))
        assert len(_value_bar_heights(region)) == PINNED_TODAY.day
        assert _has_cell(region, f"{PINNED_TODAY:%d/%m/%Y}")

    def test_dashboard_for_a_vendor_should_render_no_chart(self) -> None:
        """The workspace never grows a chart, whatever the period says."""
        http = signed_in_as(cast(User, VendorFactory()))

        response = http.get(f"{reverse('accounts:dashboard')}?periodo=7dias")

        body = screen_markup(response)
        assert "trend-section" not in body
        assert TREND_HEADING not in body


class TestTrendBarsTellTheTruth:
    """The drawing never flatters a day or hides one."""

    def test_a_day_without_sales_should_draw_a_zero_bar(self) -> None:
        today = timezone.localdate()
        SaleFactory(created_at=local_instant(today), total=1250)

        region = _trend_region(screen_markup(_dashboard("?periodo=7dias")))

        # Six empty days and today at full height: today is the window's
        # largest amount, and the scale is the largest amount by definition.
        assert _value_bar_heights(region) == ["0", "0", "0", "0", "0", "0", "140"]

    def test_a_day_with_a_small_amount_should_never_draw_as_empty(self) -> None:
        """A dollar next to the peak's mountain still leaves a visible mark.

        Rounding a tiny amount down to nothing would make it look exactly
        like a day without sales - the two must stay apart in the drawing,
        as they already are in the table below it.
        """
        today = timezone.localdate()
        SaleFactory(created_at=local_instant(today), total=1_000_000)
        SaleFactory(created_at=local_instant(today - timedelta(days=1)), total=10)

        heights = _value_bar_heights(
            _trend_region(screen_markup(_dashboard("?periodo=7dias")))
        )

        assert heights[-2] != "0"
        assert heights[-1] == "140"

    def test_the_table_should_carry_the_same_amounts_as_the_chart(self) -> None:
        today = timezone.localdate()
        SaleFactory(created_at=local_instant(today - timedelta(days=1)), total=2000)
        SaleFactory(created_at=local_instant(today), total=1250)

        region = _trend_region(screen_markup(_dashboard("?periodo=7dias")))

        # One row per day of the window, day-labelled in the business zone
        # and priced through the application's money filter.
        assert region.count('scope="row"') == 7
        assert _has_cell(region, f"{today:%d/%m/%Y}")
        assert _has_cell(region, "$ 1.250")
        assert _has_cell(region, "$ 2.000")
        assert _has_cell(region, "$ 0")

    def test_the_table_should_be_reachable_through_a_native_disclosure(self) -> None:
        """The equivalent data ships in the page, hidden behind ``<details>``.

        A native disclosure needs no script and no state: the keyboard opens
        it, a screen reader reads the table once opened, and a mouse keeps
        the dashboard compact until someone actually wants 31 day rows.
        """
        today = timezone.localdate()
        SaleFactory(created_at=local_instant(today), total=1250)

        region = _trend_region(screen_markup(_dashboard("?periodo=7dias")))

        assert "<details" in region
        assert TABLE_SUMMARY in region
        assert "<table" in region
        assert _has_cell(region, "Día")


class TestTrendTableShowsTheRegisteredSaleCount:
    """The count is visible beside the amount, covering the same Sales.

    The table is the exact alternative to the chart (US 40-42): each row
    carries the day, the amount and the number of registered Sales that amount
    covers, all read from the same service bucket, plus the visible note that
    cancelled Sales are included in both figures.
    """

    def test_the_table_should_carry_an_accessible_count_column_and_its_note(
        self,
    ) -> None:
        SaleFactory(created_at=local_instant(timezone.localdate()), total=1250)

        region = _trend_region(screen_markup(_dashboard("?periodo=7dias")))

        assert _has_column_header(region, COUNT_COLUMN_HEADER)
        assert CANCELLED_INCLUDED_NOTE in region

    def test_a_day_should_show_the_count_of_sales_its_amount_covers(self) -> None:
        """Active, modified and cancelled Sales: three records, one amount."""
        today = timezone.localdate()
        for status in (
            Sale.Status.ACTIVE,
            Sale.Status.MODIFIED,
            Sale.Status.CANCELLED,
        ):
            SaleFactory(created_at=local_instant(today), status=status, total=1000)

        row = _row_for_day(
            _trend_region(screen_markup(_dashboard("?periodo=7dias"))), today
        )

        assert _has_cell(row, "$ 3.000")
        assert _has_cell(row, "3")

    def test_a_modified_sale_should_show_one_sale_at_its_current_total(self) -> None:
        today = timezone.localdate()
        SaleFactory(
            created_at=local_instant(today),
            status=Sale.Status.MODIFIED,
            total=4200,
        )

        row = _row_for_day(
            _trend_region(screen_markup(_dashboard("?periodo=7dias"))), today
        )

        assert _has_cell(row, "$ 4.200")
        assert _has_cell(row, "1")

    def test_a_cancelled_sale_should_show_one_sale_and_keep_its_total(self) -> None:
        today = timezone.localdate()
        SaleFactory(
            created_at=local_instant(today),
            status=Sale.Status.CANCELLED,
            total=1700,
        )

        row = _row_for_day(
            _trend_region(screen_markup(_dashboard("?periodo=7dias"))), today
        )

        assert _has_cell(row, "$ 1.700")
        assert _has_cell(row, "1")

    def test_a_day_without_sales_should_show_zero_amount_and_zero_count(self) -> None:
        today = timezone.localdate()
        SaleFactory(created_at=local_instant(today), total=1250)
        empty_day = today - timedelta(days=1)

        row = _row_for_day(
            _trend_region(screen_markup(_dashboard("?periodo=7dias"))), empty_day
        )

        assert _has_cell(row, "$ 0")
        assert _has_cell(row, "0")

    def test_daily_counts_and_amounts_should_add_up_to_the_period_totals(
        self,
    ) -> None:
        """The table and the cards read the same window and the same status set."""
        today = timezone.localdate()
        for offset in range(2):
            day = today - timedelta(days=offset)
            SaleFactory(created_at=local_instant(day), total=1000)
            SaleFactory(
                created_at=local_instant(day),
                status=Sale.Status.CANCELLED,
                total=700,
            )

        response = _dashboard("?periodo=7dias")

        sections = response.context["sections"]
        assert sections.trend is not None
        assert sections.sales is not None
        assert sum(bucket.count for bucket in sections.trend.buckets) == (
            sections.sales.count
        )
        assert sum(bucket.total for bucket in sections.trend.buckets) == (
            sections.sales.total
        )


class TestTrendEmptyState:
    """An entirely zero window is a state to show, not a chart to flatten."""

    def test_dashboard_when_the_window_is_zero_should_render_the_empty_state(
        self,
    ) -> None:
        response = _dashboard("?periodo=7dias")

        sections = response.context["sections"]
        assert sections.trend is not None
        assert sections.trend.has_sales is False
        region = _trend_region(screen_markup(response))
        assert TREND_EMPTY_STATE in region
        assert 'role="img"' not in region
        assert "<table" not in region

    def test_dashboard_when_the_window_has_any_sale_should_render_the_chart(
        self,
    ) -> None:
        today = timezone.localdate()
        SaleFactory(created_at=local_instant(today), total=1250)

        region = _trend_region(screen_markup(_dashboard("?periodo=7dias")))

        assert TREND_EMPTY_STATE not in region
        assert 'role="img"' in region


class TestTrendCopyIsHonestAndSelfContained:
    """What the chart says is what the chart contains - registered sales."""

    def test_heading_description_and_label_should_name_registered_sale_amounts(
        self,
    ) -> None:
        today = timezone.localdate()
        SaleFactory(created_at=local_instant(today), total=1250)

        region = _trend_region(screen_markup(_dashboard("?periodo=7dias")))

        assert TREND_HEADING in region
        assert TREND_DESCRIPTION in region
        assert TREND_ARIA_LABEL in region

    def test_trend_copy_should_never_read_as_revenue(self) -> None:
        """The same honesty standard as the cards, word by word (US 44)."""
        region = _trend_region(screen_markup(_dashboard("?periodo=7dias"))).lower()

        for word in ("ingreso", "neto", "recaudado", "cobrado", "vendido"):
            assert word not in region

    def test_dashboard_should_draw_the_trend_without_any_chart_javascript(self) -> None:
        """Server-drawn SVG only: no library, no canvas, no script (US 42)."""
        body = screen_markup(_dashboard("?periodo=7dias")).lower()

        assert "<canvas" not in body
        assert "<script" not in body
        assert "chart.js" not in body
        assert "highcharts" not in body


class TestTrendAuthorization:
    """The chart is a sales figure: ``sales.view_all`` decides whether it
    exists, and the decision lands before the aggregation runs."""

    @mock.patch("apps.reports.services.trend_section")
    def test_should_not_aggregate_the_trend_when_sales_view_all_is_revoked(
        self, trend_aggregation: mock.Mock, administrador: User
    ) -> None:
        UserPermissionOverride.objects.create(
            user=administrador,
            permission=Permission.objects.get(codename="sales.view_all"),
        )
        SaleFactory(total=1250)

        response = _dashboard("?periodo=7dias", user=administrador)

        assert response.status_code == 200
        trend_aggregation.assert_not_called()
        assert response.context["sections"].trend is None
        body = screen_markup(response)
        assert "trend-section" not in body
        assert TREND_HEADING not in body
        assert 'role="img"' not in body
