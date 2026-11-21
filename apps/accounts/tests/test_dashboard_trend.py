"""The dashboard's daily trend over HTTP (seam S1).

The trend is the sales surface drawn rather than counted: for "Últimos 7
días" and "Este mes" the Administrator gets an interactive Chart.js bar chart
- vendored, loaded only by this screen - plus the equivalent data table that
makes the same numbers reachable by keyboard and screen reader. "Hoy" draws
nothing (a single point is not a trend), a window that is entirely zero shows
its empty state instead of a flat chart, and the section answers to the same
``sales.view_all`` gate as the cards.

What each figure *computes* is asserted in ``reports`` (seam S2) and the
payload's formatting in ``apps/reports/tests/test_trend_chart.py``; what the
screen *shows* - the canvas contract, the vendored runtime, the payload/table
parity and the table - is asserted here.
"""

import json
import re
from datetime import date, timedelta
from html import unescape
from typing import Any, cast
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
from tests.markup import page_head
from tests.sessions import screen_markup, signed_in_as

pytestmark = pytest.mark.django_db

#: The copy the trend owns, written out rather than imported: a renamed or
#: reworded label must fail here, not pass because both sides moved together.
TREND_HEADING = "Importe diario de ventas vigentes"
TREND_ARIA_LABEL = "Tendencia diaria del importe de ventas vigentes"
TREND_DESCRIPTION = (
    "Cada barra es el importe de las ventas vigentes en un día del período."
)
TREND_EMPTY_STATE = (
    "No hay ventas vigentes en este período, así que no hay tendencia que mostrar."
)
TABLE_SUMMARY = "Ver los valores por día"
COUNT_COLUMN_HEADER = "Ventas vigentes"
ACTIONS_COLUMN_HEADER = "Acciones"
READOUT_INVITATION = "Selecciona un día en la gráfica para ver su detalle."
READOUT_DAY_LABEL = "Día seleccionado"
DAY_LINK_LABEL = "Ver ventas del día"
NO_JAVASCRIPT_NOTICE = (
    "La gráfica interactiva necesita JavaScript. Los valores por día siguen "
    "disponibles en la tabla «Ver los valores por día»."
)
CHART_FALLBACK_MESSAGE = (
    "No se pudo cargar la gráfica interactiva. Los valores por día siguen "
    "disponibles en la tabla «Ver los valores por día»."
)

#: The server-rendered day link, matched in both the row helper and the count
#: assertions. The bootstrap also carries this selector as a string, so counting
#: ``data-trend-day-link`` occurrences directly would include the script.
DAY_LINK_TAG = re.compile(r"<a\b[^>]*\bdata-trend-day-link\b[^>]*>", re.DOTALL)

#: The one approved chart runtime, at its vendored path (ADR 0020). The shell
#: helper is a different asset and deliberately not the library.
CHART_SOURCE = "/static/vendor/chart.js/4.6.1/chart.umd.min.js"
CHART_HELPER_SOURCE = "/static/js/charts.js"
CHART_PAYLOAD_ID = "trend-chart-data"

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


def _chart_payload(region: str) -> dict[str, Any]:
    """Return the chart's JSON payload exactly as the browser will read it.

    ``json_script`` renders the structure into a ``type="application/json"``
    script; parsing it back is what proves the screen ships the contract the
    bootstrap consumes, not merely that the Python builder produced a dict.
    """
    match = re.search(
        rf'<script id="{re.escape(CHART_PAYLOAD_ID)}" type="application/json">'
        rf"(.*?)</script>",
        region,
        re.DOTALL,
    )
    assert match is not None, "the trend has no chart payload"
    return cast(dict[str, Any], json.loads(match.group(1)))


def _canvas_opening_tag(region: str) -> str:
    """Return the trend canvas's opening tag, attributes included."""
    match = re.search(r"<canvas\b[^>]*>", region, re.DOTALL)
    assert match is not None, "the trend has no canvas"
    return match.group(0)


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


def _day_link_opening_tag(region: str, day: date) -> str:
    """Return the opening tag of the day link inside ``day``'s table row."""
    row = _row_for_day(region, day)
    match = DAY_LINK_TAG.search(row)
    assert match is not None, f"the table row for {day:%d/%m/%Y} has no day link"
    return match.group(0)


def _day_link_href(region: str, day: date) -> str:
    """Return the day link's browser-facing ``href``, entities unescaped."""
    tag = _day_link_opening_tag(region, day)
    match = re.search(r'\bhref="([^"]+)"', tag)
    assert match is not None, "the day link carries no href"
    return unescape(match.group(1))


def _readout_opening_tag(region: str) -> str:
    """Return the opening tag of the fixed readout below the chart."""
    match = re.search(r"<div\b[^>]*\bdata-trend-readout\b[^>]*>", region, re.DOTALL)
    assert match is not None, "the trend has no readout"
    return match.group(0)


def _summary_text(region: str) -> str:
    """Return the visible text of the server-rendered summary line.

    The line carries styled spans around the values, so the assertion reads
    what the Administrator reads: tags stripped, whitespace collapsed.
    """
    match = re.search(
        r"<p\b[^>]*\bdata-trend-summary\b[^>]*>(.*?)</p>",
        region,
        re.DOTALL,
    )
    assert match is not None, "the trend has no summary line"
    text = re.sub(r"<[^>]+>", " ", match.group(1))
    return re.sub(r"\s+", " ", text).strip()


def _noscript_block(region: str) -> str:
    """Return the trend's own no-JavaScript explanation."""
    match = re.search(r"<noscript>(.*?)</noscript>", region, re.DOTALL)
    assert match is not None, "the trend has no noscript explanation"
    return match.group(1)


def _day_link_count(region: str) -> int:
    """Count the server-rendered day links, not the bootstrap's selector."""
    return len(DAY_LINK_TAG.findall(region))


class TestTrendChartIsDrawnForTheRightPeriods:
    """A trend needs more than one day, and only two periods have that."""

    def test_dashboard_when_period_is_7dias_should_draw_seven_daily_bars(
        self,
    ) -> None:
        today = timezone.localdate()
        SaleFactory(created_at=local_instant(today), total=1250)

        region = _trend_region(screen_markup(_dashboard("?periodo=7dias")))

        canvas = _canvas_opening_tag(region)
        assert 'role="img"' in canvas
        assert f'aria-label="{TREND_ARIA_LABEL}"' in canvas
        # The accessible description is a real element the chart points at,
        # not a longer label squeezed into one attribute.
        assert 'aria-describedby="trend-description"' in region
        assert 'id="trend-description"' in region
        assert TREND_DESCRIPTION in region
        payload = _chart_payload(region)
        assert len(payload["days"]) == 7
        assert payload["days"][-1]["day"] == today.isoformat()

    def test_dashboard_when_period_is_hoy_should_render_no_chart(self) -> None:
        SaleFactory(total=1250)

        response = _dashboard("?periodo=hoy")

        sections = response.context["sections"]
        assert sections.trend is None
        assert sections.sales is not None
        body = screen_markup(response)
        assert "trend-section" not in body
        assert 'role="img"' not in body
        assert "<canvas" not in body
        assert CHART_SOURCE not in response.content.decode()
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
        payload = _chart_payload(region)
        assert len(payload["days"]) == PINNED_TODAY.day
        assert payload["days"][0]["day"] == PINNED_TODAY.replace(day=1).isoformat()
        assert payload["days"][-1]["day"] == PINNED_TODAY.isoformat()
        assert _has_cell(region, f"{PINNED_TODAY:%d/%m/%Y}")

    def test_dashboard_for_a_vendor_should_render_no_chart(self) -> None:
        """The workspace never grows a chart, whatever the period says."""
        http = signed_in_as(cast(User, VendorFactory()))

        response = http.get(f"{reverse('accounts:dashboard')}?periodo=7dias")

        body = screen_markup(response)
        assert "trend-section" not in body
        assert TREND_HEADING not in body
        assert "data-trend-chart" not in body
        assert CHART_PAYLOAD_ID not in body
        # The shell ships the helper, never the library: a Vendor screen
        # downloads zero chart bytes (ADR 0020).
        assert CHART_SOURCE not in response.content.decode()


class TestTrendChartDataContract:
    """The payload and the table describe the same days, amounts and counts."""

    def test_the_canvas_should_be_a_named_and_described_image_not_a_tab_stop(
        self,
    ) -> None:
        SaleFactory(created_at=local_instant(timezone.localdate()), total=1250)

        region = _trend_region(screen_markup(_dashboard("?periodo=7dias")))
        canvas = _canvas_opening_tag(region)

        assert 'role="img"' in canvas
        assert f'aria-label="{TREND_ARIA_LABEL}"' in canvas
        assert 'aria-describedby="trend-description"' in canvas
        # 31 tab stops would make the page worse: the table is the keyboard
        # path and carries the same values.
        assert "tabindex" not in canvas

    def test_the_canvas_should_point_at_the_one_vendored_runtime(self) -> None:
        SaleFactory(created_at=local_instant(timezone.localdate()), total=1250)

        response = _dashboard("?periodo=7dias")
        region = _trend_region(screen_markup(response))

        assert f'data-chart-src="{CHART_SOURCE}"' in _canvas_opening_tag(region)
        assert response.content.decode().count(CHART_SOURCE) == 1

    def test_the_tooltip_should_ship_as_a_hidden_dom_box_inside_the_chart(
        self,
    ) -> None:
        """The external tooltip starts hidden and is not canvas-drawn."""
        SaleFactory(created_at=local_instant(timezone.localdate()), total=1250)

        region = _trend_region(screen_markup(_dashboard("?periodo=7dias")))

        assert re.search(
            r"<div\b[^>]*\bdata-trend-tooltip\b[^>]*\bhidden\b[^>]*"
            r'aria-hidden="true"[^>]*>',
            region,
            re.DOTALL,
        ), "the trend tooltip must be a hidden, screen-reader-silent box"

    def test_the_payload_should_carry_server_formatted_day_amount_and_count(
        self,
    ) -> None:
        today = timezone.localdate()
        SaleFactory(
            created_at=local_instant(today), total=1250, status=Sale.Status.ACTIVE
        )
        SaleFactory(
            created_at=local_instant(today),
            total=700,
            status=Sale.Status.MODIFIED,
        )

        region = _trend_region(screen_markup(_dashboard("?periodo=7dias")))
        day = _chart_payload(region)["days"][-1]

        assert day["day"] == today.isoformat()
        assert day["long_label"] == f"{today:%d/%m/%Y}"
        assert day["short_label"] == f"{today:%d/%m}"
        assert day["amount"] == 1950
        assert day["amount_label"] == "$ 1.950"
        assert day["count"] == 2
        assert day["count_label"] == "Ventas vigentes: 2"

    def test_the_payload_and_the_table_should_agree_cell_for_cell(self) -> None:
        today = timezone.localdate()
        SaleFactory(created_at=local_instant(today), total=1250)
        SaleFactory(
            created_at=local_instant(today - timedelta(days=2)),
            status=Sale.Status.MODIFIED,
            total=4200,
        )

        region = _trend_region(screen_markup(_dashboard("?periodo=7dias")))
        for day in _chart_payload(region)["days"]:
            row = _row_for_day(region, date.fromisoformat(day["day"]))
            assert _has_cell(row, day["amount_label"])
            assert _has_cell(row, str(day["count"]))

    def test_the_y_axis_marks_should_be_formatted_by_the_server(self) -> None:
        SaleFactory(created_at=local_instant(timezone.localdate()), total=1250)

        ticks = _chart_payload(
            _trend_region(screen_markup(_dashboard("?periodo=7dias")))
        )["y_ticks"]

        assert ticks[0] == {"value": 0, "label": "$ 0"}
        assert ticks[-1]["value"] >= 1250
        assert all(tick["label"].startswith("$ ") for tick in ticks)

    def test_the_payload_should_carry_no_url(self) -> None:
        """The table's Django-rendered links are the only navigation."""
        SaleFactory(created_at=local_instant(timezone.localdate()), total=1250)

        payload = _chart_payload(
            _trend_region(screen_markup(_dashboard("?periodo=7dias")))
        )

        serialized = json.dumps(payload).lower()
        assert "http" not in serialized
        assert "url" not in serialized
        assert "/ventas" not in serialized


class TestTrendChartMatchesTheTable:
    """The drawing never flatters a day or hides one."""

    def test_a_day_without_sales_should_carry_a_zero_amount(self) -> None:
        today = timezone.localdate()
        SaleFactory(created_at=local_instant(today), total=1250)

        payload = _chart_payload(
            _trend_region(screen_markup(_dashboard("?periodo=7dias")))
        )
        amounts = {day["day"]: day["amount"] for day in payload["days"]}

        # Six empty days and today at its real amount: a day without Sales is
        # an explicit zero, never a missing entry.
        assert len(amounts) == 7
        assert amounts[today.isoformat()] == 1250
        assert all(
            amount == 0 for day, amount in amounts.items() if day != today.isoformat()
        )

    def test_a_day_with_a_small_amount_should_stay_a_distinct_non_zero_day(
        self,
    ) -> None:
        """A tiny day keeps its real value instead of fading into the peak.

        Rounding it away would make it indistinguishable from a day without
        Sales - the two must stay apart in the payload, as they already are in
        the table below the chart.
        """
        today = timezone.localdate()
        SaleFactory(created_at=local_instant(today), total=1_000_000)
        SaleFactory(created_at=local_instant(today - timedelta(days=1)), total=10)

        payload = _chart_payload(
            _trend_region(screen_markup(_dashboard("?periodo=7dias")))
        )

        assert payload["days"][-2]["amount"] == 10
        assert payload["days"][-1]["amount"] == 1_000_000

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


class TestTrendTableShowsTheValidSaleCount:
    """The count is visible beside the amount, covering the same Sales.

    The table is the exact alternative to the chart (US 40-42): each row
    carries the day, the amount and the number of valid Sales that amount
    covers, all read from the same service bucket, plus the visible rule that
    cancelled Sales are excluded from both figures.
    """

    def test_the_table_count_column_should_not_repeat_the_status_rule(self) -> None:
        """The count column stays; the exclusion rule lives once above.

        UIX-105 moved the status note to the page's single legend beside the
        period chips, so the trend must not state it again in its heading,
        description or footer.
        """
        SaleFactory(created_at=local_instant(timezone.localdate()), total=1250)

        region = _trend_region(screen_markup(_dashboard("?periodo=7dias")))

        assert _has_column_header(region, COUNT_COLUMN_HEADER)
        assert "No incluye ventas anuladas" not in region
        assert "(incluye anuladas)" not in region
        assert "anuladas incluidas" not in region.lower()
        assert "incluyen las ventas anuladas" not in region.lower()

    def test_a_day_should_show_the_count_of_valid_sales_its_amount_covers(
        self,
    ) -> None:
        """Active and modified Sales: two records, one amount."""
        today = timezone.localdate()
        for status in (Sale.Status.ACTIVE, Sale.Status.MODIFIED):
            SaleFactory(created_at=local_instant(today), status=status, total=1000)
        SaleFactory(
            created_at=local_instant(today),
            status=Sale.Status.CANCELLED,
            total=5000,
        )

        row = _row_for_day(
            _trend_region(screen_markup(_dashboard("?periodo=7dias"))), today
        )

        assert _has_cell(row, "$ 2.000")
        assert _has_cell(row, "2")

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

    def test_a_cancelled_sale_should_add_no_amount_and_no_count(self) -> None:
        today = timezone.localdate()
        # A valid Sale on another day keeps the chart and its table rendered.
        SaleFactory(
            created_at=local_instant(today - timedelta(days=1)),
            total=1250,
        )
        SaleFactory(
            created_at=local_instant(today),
            status=Sale.Status.CANCELLED,
            total=1700,
        )

        row = _row_for_day(
            _trend_region(screen_markup(_dashboard("?periodo=7dias"))), today
        )

        assert _has_cell(row, "$ 0")
        assert _has_cell(row, "0")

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
        """The chart data and the cards read the same window and valid statuses.

        Two cancelled Sales sit in the same days as a negative control: if the
        trend or the cards still counted them, the two totals would disagree
        with the valid rows they are built from.
        """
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


class TestTrendSummaryLine:
    """The permanent labels' values survive even when a label is hidden.

    The chart draws at most three permanent labels and drops the lowest
    priority one when they would collide. This server-rendered line is what
    makes that lossless: the maximum and the last value (with their dates)
    stay on the page, and both agree with the table row for the same day.
    """

    def test_the_summary_should_state_the_maximum_and_last_value_with_dates(
        self,
    ) -> None:
        today = timezone.localdate()
        peak_day = today - timedelta(days=2)
        SaleFactory(created_at=local_instant(peak_day), total=4200)
        SaleFactory(created_at=local_instant(today - timedelta(days=1)), total=500)
        SaleFactory(created_at=local_instant(today), total=1250)

        region = _trend_region(screen_markup(_dashboard("?periodo=7dias")))

        assert _summary_text(region) == (
            f"Máximo: $ 4.200 el {peak_day:%d/%m/%Y} · "
            f"Último: $ 1.250 el {today:%d/%m/%Y}"
        )

    def test_the_payload_should_mark_the_same_maximum_day_as_the_summary(
        self,
    ) -> None:
        today = timezone.localdate()
        peak_day = today - timedelta(days=2)
        SaleFactory(created_at=local_instant(peak_day), total=4200)
        SaleFactory(created_at=local_instant(today), total=1250)

        region = _trend_region(screen_markup(_dashboard("?periodo=7dias")))
        payload = _chart_payload(region)
        peak = payload["days"][payload["peak_index"]]

        assert peak["long_label"] == f"{peak_day:%d/%m/%Y}"
        assert (
            f"Máximo: {peak['amount_label']} el {peak['long_label']}"
            in _summary_text(region)
        )

    def test_the_summary_should_agree_with_the_table_rows_it_names(self) -> None:
        today = timezone.localdate()
        peak_day = today - timedelta(days=2)
        SaleFactory(created_at=local_instant(peak_day), total=4200)
        SaleFactory(created_at=local_instant(today), total=1250)

        region = _trend_region(screen_markup(_dashboard("?periodo=7dias")))

        assert _has_cell(_row_for_day(region, peak_day), "$ 4.200")
        assert _has_cell(_row_for_day(region, today), "$ 1.250")

    def test_a_last_day_without_sales_should_read_as_a_real_zero(self) -> None:
        """Today is always in the window: its zero is a value, not a blank."""
        today = timezone.localdate()
        SaleFactory(created_at=local_instant(today - timedelta(days=1)), total=1000)

        region = _trend_region(screen_markup(_dashboard("?periodo=7dias")))

        assert f"Último: $ 0 el {today:%d/%m/%Y}" in _summary_text(region)

    def test_the_summary_should_be_markup_that_survives_a_blocked_library(
        self,
    ) -> None:
        """It is server-rendered, so no library or script state can hide it."""
        SaleFactory(created_at=local_instant(timezone.localdate()), total=1250)

        region = _trend_region(screen_markup(_dashboard("?periodo=7dias")))

        assert "data-trend-summary" in region
        assert region.find("data-trend-summary") < region.find("<script")

    def test_the_summary_should_be_visually_hidden_not_repeated_under_the_axis(
        self,
    ) -> None:
        """UIX-105: the floating Máx./Últ. labels are the visible statement.

        The server line remains for assistive technology, because canvas
        labels are not text, but it no longer paints a second copy of the same
        two figures under the chart.
        """
        SaleFactory(created_at=local_instant(timezone.localdate()), total=1250)

        region = _trend_region(screen_markup(_dashboard("?periodo=7dias")))
        match = re.search(r"<p\b[^>]*\bdata-trend-summary\b[^>]*>", region, re.DOTALL)

        assert match is not None, "the trend has no summary line"
        assert "sr-only" in match.group(0)
        assert "mt-2" not in match.group(0)


class TestTrendSelectionReadout:
    """Selecting a day is a text state first and a colour second.

    The chart is a visual enhancement; the readout below it is the fixed,
    announced answer to "what day is this and where do I go?". It copies the
    URL from the matching table row, so the payload stays URL-free and the
    Django URL system remains the only author of the day link.
    """

    def test_the_readout_should_invite_a_selection_and_announce_changes(self) -> None:
        SaleFactory(created_at=local_instant(timezone.localdate()), total=1250)

        region = _trend_region(screen_markup(_dashboard("?periodo=7dias")))
        readout = _readout_opening_tag(region)

        assert 'aria-live="polite"' in readout
        assert 'aria-atomic="true"' in readout
        assert READOUT_INVITATION in region
        assert READOUT_DAY_LABEL in region
        assert re.search(
            r"<div\b[^>]*\bdata-trend-readout-link-wrapper\b[^>]*\bhidden\b[^>]*>",
            region,
        ), "the readout link must start hidden until a day is selected"

    def test_each_table_row_should_offer_its_own_accessible_day_link(self) -> None:
        today = timezone.localdate()
        SaleFactory(created_at=local_instant(today), total=1250)

        region = _trend_region(screen_markup(_dashboard("?periodo=7dias")))
        payload = _chart_payload(region)

        assert _has_column_header(region, ACTIONS_COLUMN_HEADER)
        assert len(DAY_LINK_TAG.findall(region)) == len(payload["days"])
        for entry in payload["days"]:
            day = date.fromisoformat(entry["day"])
            row = _row_for_day(region, day)
            tag = _day_link_opening_tag(region, day)
            href = _day_link_href(region, day)

            assert f'data-trend-day="{day.isoformat()}"' in row
            assert href == (
                f"{reverse('sales:admin_sales_list')}"
                f"?date_from={day.isoformat()}&date_to={day.isoformat()}"
            )
            assert f'aria-label="{DAY_LINK_LABEL} {day:%d/%m/%Y}"' in tag
            assert DAY_LINK_LABEL in row

    def test_a_day_without_sales_should_supply_the_zero_readout_values(self) -> None:
        """The readout copies these labels, so an empty day reads zero, not blank."""
        today = timezone.localdate()
        SaleFactory(created_at=local_instant(today), total=1250)

        payload = _chart_payload(
            _trend_region(screen_markup(_dashboard("?periodo=7dias")))
        )
        empty = next(day for day in payload["days"] if day["amount"] == 0)

        assert empty["amount_label"] == "$ 0"
        assert empty["count_label"] == "Ventas vigentes: 0"

    def test_the_day_link_should_open_the_list_filtered_to_that_day(self) -> None:
        today = timezone.localdate()
        sale_today = SaleFactory(created_at=local_instant(today, hour=10), total=1250)
        SaleFactory(
            created_at=local_instant(today - timedelta(days=1), hour=10),
            total=2000,
        )

        region = _trend_region(screen_markup(_dashboard("?periodo=7dias")))
        href = _day_link_href(region, today)
        http = signed_in_as(cast(User, AdministratorFactory()))

        response = http.get(href)

        assert response.status_code == 200
        assert [sale.pk for sale in response.context["sales"]] == [sale_today.pk]

    def test_the_day_link_should_still_require_sales_view_all(self) -> None:
        today = timezone.localdate()
        SaleFactory(created_at=local_instant(today), total=1250)

        region = _trend_region(screen_markup(_dashboard("?periodo=7dias")))
        href = _day_link_href(region, today)

        response = signed_in_as(cast(User, VendorFactory())).get(href)

        assert response.status_code == 403

    def test_the_readout_link_should_offer_a_44_px_touch_target(self) -> None:
        """Tailwind's ``min-h-11`` is 2.75rem = 44 px, stack-friendly."""
        SaleFactory(created_at=local_instant(timezone.localdate()), total=1250)

        region = _trend_region(screen_markup(_dashboard("?periodo=7dias")))
        match = re.search(
            r"<a\b[^>]*\bdata-trend-readout-link\b[^>]*>", region, re.DOTALL
        )
        assert match is not None, "the trend has no readout link"

        tag = match.group(0)
        assert "min-h-11" in tag
        assert "inline-flex" in tag
        assert "items-center" in tag

    def test_the_table_should_remain_independent_from_the_readout(self) -> None:
        today = timezone.localdate()
        SaleFactory(created_at=local_instant(today), total=1250)

        region = _trend_region(screen_markup(_dashboard("?periodo=7dias")))
        start = region.find("<table")
        assert start != -1, "the trend table is missing"
        end = region.find("</table>", start)
        assert end != -1, "the trend table is not closed"
        table = region[start:end]

        # A row is a data row with its own link: it carries no selected state
        # and no handler that could turn the table into a chart controller.
        assert "aria-selected" not in table
        assert "data-trend-selected" not in table
        assert "onclick=" not in table


class TestTrendDegradesWithoutScripting:
    """The values, the table and its links never depend on the library.

    The chart is an enhancement. JavaScript disabled, the helper missing or
    Chart.js failing all end at the same place: an explanation, a fallback
    message and the server-rendered table with one day link per row.
    """

    def test_without_javascript_the_trend_should_explain_and_keep_the_table(
        self,
    ) -> None:
        SaleFactory(created_at=local_instant(timezone.localdate()), total=1250)

        region = _trend_region(screen_markup(_dashboard("?periodo=7dias")))
        noscript = _noscript_block(region)

        assert NO_JAVASCRIPT_NOTICE in noscript
        # The chart region ships hidden, but an empty placeholder reserves the
        # same height from the first paint and the readout invitation is
        # already in the flow: mounting the chart cannot grow the card
        # (BUG-110/UIX-116). Without JavaScript the noscript block hides the
        # placeholder and the readout, so nothing waits for a script that will
        # never run.
        assert re.search(
            r"<div\b[^>]*\bdata-trend-chart-region\b[^>]*\bhidden\b[^>]*>",
            region,
        ), "the chart region must start hidden"
        placeholder = re.search(
            r"<div\b[^>]*\bdata-trend-chart-placeholder\b[^>]*>",
            region,
        )
        assert placeholder is not None, "the chart area must reserve its height"
        assert " hidden" not in placeholder.group(0)
        assert 'aria-hidden="true"' in placeholder.group(0)
        assert re.search(
            r"<div\b[^>]*\bdata-trend-readout\b[^>]*>",
            region,
        ), "the readout must be in the flow while the runtime loads"
        # The JavaScript-disabled hiding lives in the shell's `html:not(.js)`
        # rule, not in a `<noscript><style>`: htmx parses swapped responses
        # inside a scripting-disabled <template>, where such a style would
        # become a real stylesheet on a live page (BUG-111/UIX-117).
        assert "<style>" not in noscript
        # The table and its links are server-rendered and stay reachable.
        assert "<details" in region
        assert TABLE_SUMMARY in region
        assert region.count('scope="row"') == 7
        assert _day_link_count(region) == 7

    def test_when_the_runtime_fails_the_trend_should_fall_back_and_keep_the_table(
        self,
    ) -> None:
        SaleFactory(created_at=local_instant(timezone.localdate()), total=1250)

        region = _trend_region(screen_markup(_dashboard("?periodo=7dias")))

        assert CHART_FALLBACK_MESSAGE in region
        assert re.search(
            r"<p\b[^>]*\bdata-trend-chart-fallback\b[^>]*\bhidden\b[^>]*>",
            region,
        ), "the fallback starts hidden and the bootstrap reveals it"
        assert _day_link_count(region) == 7


class TestTrendAccessibleAlternative:
    """The complete accessible contract the screen ships for the chart.

    The canvas is a named image that adds no tab stop, the readout is a live
    region that announces the selection as text, and the table is the real
    keyboard path with one accessible day link per row.
    """

    def test_the_trend_should_ship_the_complete_accessible_contract(
        self,
    ) -> None:
        SaleFactory(created_at=local_instant(timezone.localdate()), total=1250)

        region = _trend_region(screen_markup(_dashboard("?periodo=7dias")))
        canvas = _canvas_opening_tag(region)
        readout = _readout_opening_tag(region)

        assert 'role="img"' in canvas
        assert f'aria-label="{TREND_ARIA_LABEL}"' in canvas
        assert 'aria-describedby="trend-description"' in canvas
        # The canvas is not a keyboard surface: 31 tab stops would make the
        # page worse, and the table already carries the values and actions.
        assert "tabindex" not in canvas
        assert "tabindex" not in region
        assert 'aria-live="polite"' in readout
        assert 'aria-atomic="true"' in readout
        for header in (
            "Día",
            "Importe de ventas vigentes",
            COUNT_COLUMN_HEADER,
            ACTIONS_COLUMN_HEADER,
        ):
            assert _has_column_header(region, header)
        assert _day_link_count(region) == 7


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
        assert "data-trend-summary" not in region
        assert 'role="img"' not in region
        assert "<canvas" not in region
        assert CHART_PAYLOAD_ID not in region
        assert "<table" not in region

    def test_dashboard_when_the_window_has_any_sale_should_render_the_chart(
        self,
    ) -> None:
        today = timezone.localdate()
        SaleFactory(created_at=local_instant(today), total=1250)

        region = _trend_region(screen_markup(_dashboard("?periodo=7dias")))

        assert TREND_EMPTY_STATE not in region
        assert 'role="img"' in region
        assert "<canvas" in region


class TestTrendCopyIsHonestAndSelfContained:
    """What the chart says is what the chart contains - valid sales."""

    def test_heading_description_and_label_should_name_valid_sale_amounts(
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


class TestChartRuntimeContract:
    """One vendored runtime, on one screen, fetched through one helper.

    The old contract asserted the *absence* of a chart engine; ADR 0020
    replaced it with the boundaries of the approved one. No JavaScript
    harness is added: the helper's and the bootstrap's lifecycle guarantees
    are pinned at the source seam in ``tests/test_vendored_chart_runtime.py``
    and accepted in the browser checklist.
    """

    def test_the_screen_should_declare_only_the_vendored_chart_runtime(self) -> None:
        SaleFactory(created_at=local_instant(timezone.localdate()), total=1250)

        body = _dashboard("?periodo=7dias").content.decode()

        assert body.count(CHART_SOURCE) == 1
        for other_engine in ("highcharts", "echarts", "apexcharts", "plotly"):
            assert other_engine not in body.lower()

    def test_the_runtime_should_never_come_from_a_cdn(self) -> None:
        SaleFactory(created_at=local_instant(timezone.localdate()), total=1250)

        body = _dashboard("?periodo=7dias").content.decode()
        sources = re.findall(r'<script\b[^>]*\bsrc="([^"]+)"', body)

        chart_sources = [src for src in sources if "chart" in src.lower()]
        assert CHART_HELPER_SOURCE in chart_sources
        # The library is never a declared <script> - it is injected by the
        # helper from the vendored path in the canvas's data attribute - so a
        # CDN URL has no way in.
        assert all(src.startswith("/static/") for src in chart_sources)
        assert CHART_SOURCE not in sources
        assert f'data-chart-src="{CHART_SOURCE}"' in body

    def test_the_shell_should_load_the_helper_synchronously_but_not_the_library(
        self,
    ) -> None:
        head = page_head(_dashboard("?periodo=7dias").content.decode())

        assert f'<script src="{CHART_HELPER_SOURCE}"></script>' in head
        assert "vendor/chart.js" not in head

    def test_a_vendor_screen_should_download_no_chart_library_byte(self) -> None:
        http = signed_in_as(cast(User, VendorFactory()))

        full_page = http.get(reverse("accounts:dashboard")).content.decode()

        assert f'<script src="{CHART_HELPER_SOURCE}"></script>' in page_head(full_page)
        assert "vendor/chart.js" not in full_page
        # The shell stylesheet mentions the dashboard's selectors in its
        # no-JavaScript rule, so the assertion targets the chart itself: no
        # region, payload or canvas is rendered on a Vendor screen.
        assert "data-trend-chart-region" not in full_page
        assert "trend-chart-data" not in full_page
        assert "<canvas" not in full_page


class TestInPlacePeriodUpdate:
    """UIX-110 + BUG-112/UIX-118: a period change updates the mounted chart.

    The period chips request the fragment endpoint; the response carries OOB
    swaps for the summary, the rankings and the trend data (or the whole trend
    slot when the previous page had no chart). The chart card and its canvas
    are static, so the same Chart.js instance is updated in place with
    ``chart.update('none')``: no full ``#main-content`` swap, no preserved
    region and no canvas move.
    """

    def test_the_chart_shell_should_not_be_swapped(self) -> None:
        SaleFactory(created_at=local_instant(timezone.localdate()), total=1250)

        region = _trend_region(screen_markup(_dashboard("?periodo=7dias")))

        assert '<div id="trend-live">' in region
        assert "hx-preserve" not in region
        live = region.index('<div id="trend-live">')
        chat_region = region.index("data-trend-chart-region")
        readout = region.index("<div data-trend-readout")
        summary = region.index("data-trend-summary")
        payload = region.index('id="trend-chart-data"')
        bootstrap = region.index("window.SnacksalesTrend")
        assert live < chat_region < readout < summary < payload < bootstrap, (
            "the static shell holds the chart and readout; the data block "
            "carries the summary, payload and bootstrap"
        )

    def test_the_period_chips_should_request_the_fragment(self) -> None:
        SaleFactory(created_at=local_instant(timezone.localdate()), total=1250)

        body = screen_markup(_dashboard("?periodo=7dias"))

        assert 'hx-get="/panel/periodos/?periodo=mes&amp;chart=1"' in body
        assert 'hx-select="unset"' in body
        assert 'hx-swap="none"' in body
        assert 'hx-boost="false"' in body
        assert 'id="dashboard-period-summary"' in body
        assert 'id="dashboard-trend-slot"' in body
        assert 'id="dashboard-period-rankings"' in body
        assert 'id="trend-data"' in body

    def test_the_bootstrap_should_reuse_the_mounted_chart(self) -> None:
        SaleFactory(created_at=local_instant(timezone.localdate()), total=1250)

        region = _trend_region(screen_markup(_dashboard("?periodo=7dias")))

        assert (
            "window.SnacksalesTrend = createController(section, canvas, payload)"
            in region
        )
        assert "current.update(payload, section)" in region
        assert "chart.data.labels = days.map" in region
        assert "chart.data.datasets[0].data = days.map" in region
        assert "chart.options.scales.y.max = axisMax" in region
        assert "chart.options.scales.y.ticks.stepSize = axisStep" in region
        assert "resetReadout();" in region

    def test_a_period_change_should_repaint_without_animation(self) -> None:
        """BUG-110/UIX-116: no bar may slide while the cards already changed.

        ``chart.update('none')`` is the period path: the mounted instance
        replaces labels, values and axis marks and draws the new window in one
        frame. The selection repaint uses the same mode on purpose; what must
        never come back is the animated period update.
        """
        SaleFactory(created_at=local_instant(timezone.localdate()), total=1250)

        region = _trend_region(screen_markup(_dashboard("?periodo=7dias")))
        update_block = region[
            region.index("function update(nextPayload, nextSection)") : region.index(
                "function destroy()"
            )
        ]

        assert "chart.update('none');" in update_block
        assert "chart.update();" not in update_block

    def test_the_bootstrap_should_boot_with_the_fragment_swap(self) -> None:
        """The data block boots in the same task as its replacement.

        The chart card is static (BUG-112/UIX-118), so the script does not
        wait for an htmx after-swap or a preserved region: on a complete
        document it updates the mounted chart immediately. On a full page it
        waits for ``DOMContentLoaded``.
        """
        SaleFactory(created_at=local_instant(timezone.localdate()), total=1250)

        region = _trend_region(screen_markup(_dashboard("?periodo=7dias")))

        assert "document.addEventListener('DOMContentLoaded', boot);" in region
        assert "boot();" in region
        assert "htmx:afterSwap" not in region
        assert "setTimeout(boot" not in region

    def test_a_period_change_should_not_remount_the_canvas(self) -> None:
        """The preserved canvas is the one the chart is bound to.

        The bootstrap takes the canvas from the new section after htmx has
        moved the preserved region into it. The response's own canvas is
        discarded, so the element found here is the living one.
        """
        SaleFactory(created_at=local_instant(timezone.localdate()), total=1250)

        region = _trend_region(screen_markup(_dashboard("?periodo=7dias")))

        assert "current.canvas === canvas && canvas.isConnected" in region
        assert "if (current) current.destroy();" in region
        assert "var existing = Chart.getChart(canvas);" in region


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
        assert CHART_SOURCE not in response.content.decode()
