"""ADR 0020: the vendored chart runtime and its two-level loading contract.

No JavaScript harness is added, so the lifecycle promises Chart.js makes to
the Application Shell are pinned where they live: the vendored artifact's
provenance and hash, the chart-agnostic helper in ``static/js/charts.js``, and
the bootstrap inside the trend partial. The HTTP suite in ``apps.accounts``
asserts what a response ships; this module asserts that the shipped sources
still honor the contract they are shipped for.

The browser acceptance checklist covers the behavior these sources are meant
to produce (hover, touch, HTMX navigation, period changes, Back/Forward,
JavaScript disabled, blocked library).
"""

from __future__ import annotations

import hashlib
import re
from pathlib import Path

from django.conf import settings

ROOT = Path(settings.BASE_DIR)
VENDOR = ROOT / "static" / "vendor" / "chart.js" / "4.6.1"
HELPER = ROOT / "static" / "js" / "charts.js"
CHART_PARTIAL = ROOT / "templates" / "reports" / "_trend_chart.html"
TREND_SECTION = ROOT / "templates" / "reports" / "_trend_section.html"
TREND_TAG = ROOT / "apps" / "reports" / "templatetags" / "trend.py"
BASE_TEMPLATE = ROOT / "templates" / "base.html"


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


class TestVendoredArtifact:
    """Version, license, hash and provenance - no CDN, no package manager."""

    def test_the_bundle_should_match_the_recorded_sha256(self) -> None:
        digest = hashlib.sha256((VENDOR / "chart.umd.min.js").read_bytes()).hexdigest()

        assert digest.lower() in _read(VENDOR / "SHA256SUMS").lower()

    def test_the_bundle_should_ship_its_license(self) -> None:
        assert _read(VENDOR / "LICENSE").startswith("The MIT License (MIT)")

    def test_the_readme_should_record_version_source_and_license(self) -> None:
        readme = _read(VENDOR / "README.md")

        assert "chart.js@4.6.1" in readme
        assert "chart.umd.min.js" in readme
        assert "unpkg.com/chart.js@4.6.1" in readme
        assert "MIT" in readme

    def test_the_vendored_directory_should_hold_only_the_expected_files(self) -> None:
        """A Node toolchain would appear here as a package manifest or tree."""
        assert {entry.name for entry in VENDOR.iterdir()} == {
            "README.md",
            "SHA256SUMS",
            "LICENSE",
            "chart.umd.min.js",
        }


class TestShellHelper:
    """One small, chart-agnostic helper; the library is fetched only by it."""

    def test_the_shell_should_load_the_helper_synchronously(self) -> None:
        base = _read(BASE_TEMPLATE)

        # The exact synchronous tag: no defer/async, so an inline content
        # script finds the helper while the parser is still running.
        assert "<script src=\"{% static 'js/charts.js' %}\"></script>" in base

    def test_the_helper_should_not_declare_the_library(self) -> None:
        helper = _read(HELPER)

        assert "chart.umd.min.js" not in helper
        assert "vendor/chart.js" not in helper

    def test_the_helper_should_memoize_the_one_injection(self) -> None:
        helper = _read(HELPER)

        assert "if (pending) {" in helper
        assert "pending = new Promise" in helper
        assert "forget();" in helper

    def test_the_helper_should_not_wait_forever_for_the_runtime(self) -> None:
        """A hung request must become the fallback, not a permanently blank page."""
        helper = _read(HELPER)

        assert "var LOAD_TIMEOUT_MS = 10000;" in helper
        assert "global.setTimeout(function () {" in helper
        assert "global.clearTimeout(timer);" in helper
        assert "SnacksalesCharts.load: the runtime timed out" in helper
        assert "if (settled) return;" in helper

    def test_the_helper_should_install_one_cleanup_listener(self) -> None:
        helper = _read(HELPER)

        assert helper.count("addEventListener('htmx:beforeCleanupElement'") == 1
        assert "global.Chart.getChart" in helper
        assert "chart.destroy()" in helper

    def test_the_helper_should_expose_only_the_load_door(self) -> None:
        helper = _read(HELPER)

        assert "global.SnacksalesCharts = { load: load };" in helper


class TestTrendBootstrap:
    """One instance per chart, destroyed with its canvas, no orphan on navigation."""

    def test_the_bootstrap_should_fetch_the_library_through_the_helper(self) -> None:
        partial = _read(CHART_PARTIAL)

        assert "window.SnacksalesCharts" in partial
        assert "helper.load(" in partial
        assert "data-chart-src" in partial

    def test_the_bootstrap_should_abort_when_the_canvas_is_already_gone(self) -> None:
        assert "if (!canvas.isConnected) return;" in _read(CHART_PARTIAL)

    def test_the_bootstrap_should_release_an_instance_before_creating_one(self) -> None:
        partial = _read(CHART_PARTIAL)

        assert "var chart = null;" in partial
        assert "chart = new Chart(canvas," in partial
        assert "Chart.getChart(canvas)" in partial
        assert "existing.destroy()" in partial

    def test_the_tooltip_should_read_the_server_labels_only(self) -> None:
        partial = _read(CHART_PARTIAL)

        assert "day.long_label" in partial
        assert "day.amount_label" in partial
        assert "day.count_label" in partial
        assert "toLocaleString" not in partial

    def test_the_chart_should_select_the_nearest_column_on_touch(self) -> None:
        partial = _read(CHART_PARTIAL)

        assert "interaction: { mode: 'index', intersect: false, axis: 'x' }" in partial
        assert "maintainAspectRatio: false" in partial

    def test_the_bootstrap_should_render_a_fallback_when_it_cannot_start(self) -> None:
        partial = _read(CHART_PARTIAL)

        assert "data-trend-chart-fallback" in partial
        assert "showFallback()" in partial
        # A throw inside the resolved branch (a rejected constructor, a
        # runtime mismatch) also has to reach the fallback instead of leaving
        # an empty canvas with no message.
        assert "} catch (error) {" in partial
        assert "if (chart) chart.destroy();" in partial

    def test_the_chart_should_only_be_revealed_with_a_runtime(self) -> None:
        """Without JavaScript the page must not wait on a script that never runs."""
        partial = _read(CHART_PARTIAL)

        assert "<noscript>" in partial
        assert "La gráfica interactiva necesita JavaScript." in partial
        assert "Ver los valores por día" in partial
        # The region and the readout ship hidden; only a resolved runtime
        # reveals them, and the fallback hides both again.
        assert re.search(
            r"<div\b[^>]*\bdata-trend-chart-region\b[^>]*\bhidden\b", partial
        )
        assert re.search(r"<div\b[^>]*\bdata-trend-readout\b[^>]*\bhidden\b", partial)
        assert "if (region) region.hidden = false;" in partial
        assert "if (readout) readout.hidden = false;" in partial
        assert "if (readout) readout.hidden = true;" in partial


class TestTrendSelectionAndReadout:
    """Selection is a text state, and the day link is copied from the table.

    The canvas is not a keyboard surface, so this class pins only the code
    seams the browser checklist exercises: the click callback that fixes the
    selection, the bar highlight, the announced readout built from
    server-formatted labels, and the row-link copy that keeps URLs out of the
    payload.
    """

    def test_the_bootstrap_should_fix_the_selection_of_the_clicked_bar(self) -> None:
        partial = _read(CHART_PARTIAL)

        assert "onClick: function (event, elements, instance)" in partial
        assert "selectDay(elements[0].index);" in partial
        assert "function selectDay(index)" in partial

    def test_a_click_outside_the_plot_should_not_select_the_last_hovered_bar(
        self,
    ) -> None:
        partial = _read(CHART_PARTIAL)

        assert "var area = instance.chartArea;" in partial
        assert "event.x < area.left" in partial
        assert "event.x > area.right" in partial
        assert "event.y < area.top" in partial
        assert "event.y > area.bottom" in partial

    def test_the_selected_bar_should_be_highlighted_beyond_colour_alone(self) -> None:
        partial = _read(CHART_PARTIAL)

        assert "var BAR_COLOR = '#2563eb';" in partial
        assert "var SELECTED_BAR_COLOR = '#1e40af';" in partial
        assert "function barColors()" in partial
        assert "backgroundColor: barColors()," in partial
        assert "chart.data.datasets[0].backgroundColor = barColors();" in partial
        assert "chart.update('none');" in partial
        # The readout, not the paint, is what announces the selection.
        assert "Día seleccionado" in partial
        assert 'aria-live="polite"' in partial
        assert 'aria-atomic="true"' in partial

    def test_each_day_column_should_afford_hover_and_click(self) -> None:
        """UIX-105: a hand cursor and a lighter bar over the whole column.

        The chart says it is interactive, so the pointer must say it too: the
        hover callback covers the plot area (not only the painted bar), the
        dataset lightens the hovered column, and leaving the canvas restores
        the normal cursor. The darker selected bar remains the selection echo.
        """
        partial = _read(CHART_PARTIAL)

        assert "var HOVER_BAR_COLOR = '#1d4ed8';" in partial
        assert "hoverBackgroundColor: HOVER_BAR_COLOR," in partial
        assert "onHover: function (event, elements, instance)" in partial
        assert "canvas.style.cursor =" in partial
        assert "? 'pointer' : 'default';" in partial
        assert "canvas.addEventListener('mouseleave'" in partial
        assert "canvas.style.cursor = 'default';" in partial

    def test_the_readout_should_start_with_an_invitation(self) -> None:
        partial = _read(CHART_PARTIAL)

        assert "Selecciona un día en la gráfica para ver su detalle." in partial
        assert "data-trend-readout-empty" in partial
        assert "data-trend-readout-detail" in partial
        assert "readoutEmpty.hidden = true;" in partial
        assert "readoutDetail.hidden = false;" in partial

    def test_the_readout_should_show_server_formatted_date_amount_and_count(
        self,
    ) -> None:
        partial = _read(CHART_PARTIAL)

        assert "data-trend-readout-date" in partial
        assert "data-trend-readout-amount" in partial
        assert "data-trend-readout-count" in partial
        assert "readoutDate.textContent = day.long_label;" in partial
        assert "readoutAmount.textContent = day.amount_label;" in partial
        assert "readoutCount.textContent = day.count_label;" in partial
        assert "toLocaleString" not in partial

    def test_the_readout_link_should_copy_the_matching_row_href(self) -> None:
        partial = _read(CHART_PARTIAL)

        assert "function rowLinkFor(day)" in partial
        assert '[data-trend-day="' in partial
        assert "row.querySelector('[data-trend-day-link]')" in partial
        assert "rowLink.getAttribute('href')" in partial
        assert "readoutLink.href = href;" in partial
        assert "readoutLinkWrapper.hidden = false;" in partial

    def test_the_readout_link_should_stay_hidden_when_the_row_has_no_link(
        self,
    ) -> None:
        partial = _read(CHART_PARTIAL)

        # The anchor keeps its ``inline-flex`` utility, so the hidden state
        # lives on its wrapper: an author display class would otherwise beat
        # the user agent's ``[hidden]`` rule.
        assert "data-trend-readout-link-wrapper" in partial
        assert "readoutLinkWrapper.hidden = true;" in partial
        assert "readoutLink.removeAttribute('href');" in partial

    def test_the_table_rows_should_not_be_chart_controllers(self) -> None:
        partial = _read(CHART_PARTIAL)

        assert "row.addEventListener" not in partial
        assert "data-trend-selected" not in partial
        assert "aria-selected" not in partial


class TestTrendPermanentLabels:
    """Maximum, last and selected values stay readable at every width.

    The chart draws at most three permanent labels and yields by priority
    (selected > maximum > last) when they would collide. Below 480 px only the
    selected label is drawn. The server-rendered summary line is what keeps
    the hidden values reachable, so dropping a label never drops data.
    """

    def test_the_bootstrap_should_name_the_three_anchors_with_server_labels(
        self,
    ) -> None:
        partial = _read(CHART_PARTIAL)

        assert "'Sel. ' + days[selectedIndex].amount_label" in partial
        assert "'Máx. ' + days[peakIndex].amount_label" in partial
        assert "'Últ. ' + days[days.length - 1].amount_label" in partial
        assert "toLocaleString" not in partial

    def test_the_maximum_label_should_read_the_server_peak_index(self) -> None:
        """The JS anchor and ``TrendSection.peak_bucket`` must not diverge."""
        partial = _read(CHART_PARTIAL)

        assert "peakIndex = nextPayload.peak_index;" in partial
        assert "days[peakIndex].amount_label" in partial
        assert "function maxDayIndex()" not in partial

    def test_the_selection_should_win_a_collision_before_maximum_and_last(
        self,
    ) -> None:
        partial = _read(CHART_PARTIAL)

        selected = partial.index("'Sel. '")
        maximum = partial.index("'Máx. '")
        last = partial.index("'Últ. '")
        assert selected < maximum < last

    def test_the_maximum_and_last_labels_should_stay_at_every_width(self) -> None:
        """UIX-105 retired the width rule that hid two of the three labels.

        The floating labels are the visible statement now that the duplicate
        summary line under the axis is gone; a narrow chart still gets all
        three candidates, and the collision rule below yields the lower
        priority one where there is no room. The table keeps every value.
        """
        partial = _read(CHART_PARTIAL)

        assert "COMPACT_CHART_WIDTH" not in partial
        assert (
            "if (compact && candidate.index !== selectedIndex) continue;" not in partial
        )
        assert "if (used.indexOf(candidate.index) !== -1) continue;" in partial

    def test_a_label_that_would_collide_should_be_skipped_not_overprinted(
        self,
    ) -> None:
        partial = _read(CHART_PARTIAL)

        assert "function overlaps(rect, placed)" in partial
        assert "if (!rect || overlaps(rect, placed)) continue;" in partial
        # One day may be the maximum, the last and the selected day at once:
        # it still receives one label, not three stacked copies.
        assert "used.indexOf(candidate.index) !== -1" in partial

    def test_a_label_should_stay_inside_the_chart_area_on_both_axes(
        self,
    ) -> None:
        partial = _read(CHART_PARTIAL)

        assert "var minCenterY = area.top + LABEL_HEIGHT / 2;" in partial
        assert "var maxCenterY = area.bottom - LABEL_HEIGHT / 2;" in partial
        assert "if (centerY < minCenterY) centerY = minCenterY;" in partial
        assert "if (centerY > maxCenterY) centerY = maxCenterY;" in partial

    def test_the_label_plugin_should_be_installed_on_the_chart(self) -> None:
        partial = _read(CHART_PARTIAL)

        assert "id: 'trendPermanentLabels'" in partial
        assert "afterDatasetsDraw: function (instance)" in partial
        assert "plugins: [permanentLabels]," in partial

    def test_the_summary_should_keep_both_anchors_when_labels_hide(self) -> None:
        partial = _read(CHART_PARTIAL)

        assert "data-trend-summary" in partial
        # Visually hidden since UIX-105 (the floating labels are the visible
        # statement), but still text for assistive technology.
        assert 'data-trend-summary class="sr-only"' in partial
        assert "trend.peak_bucket.total|money" in partial
        assert "trend.peak_bucket.day|date" in partial
        assert "trend.last_bucket.total|money" in partial
        assert "trend.last_bucket.day|date" in partial


class TestTrendMobileAndMotion:
    """The chart stays inside the phone and respects a motion preference."""

    def test_the_chart_should_respect_prefers_reduced_motion(self) -> None:
        partial = _read(CHART_PARTIAL)

        assert "'(prefers-reduced-motion: reduce)'" in partial
        assert "var reduceMotion =" in partial
        assert "animation: reduceMotion ? false :" in partial
        # Selection repaints without animating the bars at any preference.
        assert "chart.update('none');" in partial

    def test_the_x_axis_should_auto_skip_its_labels(self) -> None:
        partial = _read(CHART_PARTIAL)

        assert "autoSkip: true" in partial
        assert "maxRotation: 0" in partial

    def test_the_chart_should_fill_its_container_without_a_fixed_width(
        self,
    ) -> None:
        partial = _read(CHART_PARTIAL)

        assert "relative mt-2 h-56 w-full" in partial
        assert "maintainAspectRatio: false" in partial
        assert "overflow-x-auto" not in partial
        assert "overflow-x-scroll" not in partial

    def test_the_tooltip_should_be_an_external_box_clamped_inside_the_region(
        self,
    ) -> None:
        """A canvas tooltip can be cut at the edges; this one is DOM."""
        partial = _read(CHART_PARTIAL)

        assert "data-trend-tooltip" in partial
        assert 'aria-hidden="true"' in partial
        assert "enabled: false," in partial
        assert "external: externalTooltipHandler," in partial
        assert "function externalTooltipHandler(context)" in partial
        assert "var minLeft = width / 2 + 4;" in partial
        assert (
            "var maxLeft = Math.max(minLeft, regionWidth - width / 2 - 4);" in partial
        )
        assert "tooltip.style.left = left + 'px';" in partial
        assert "tooltip.style.top = top + 'px';" in partial
        assert "innerHTML" not in partial
        assert "toLocaleString" not in partial


class TestOldSvgIsRetired:
    """The server-drawn SVG and its geometry are gone with their tests."""

    def test_the_trend_partial_should_not_draw_svg_geometry(self) -> None:
        section = _read(TREND_SECTION)

        assert "<svg" not in section.lower()
        assert "viewbox" not in section.lower()

    def test_the_template_tag_should_not_keep_the_bar_geometry(self) -> None:
        tag = _read(TREND_TAG)

        for retired in ("TrendBar", "trend_bars", "CHART_WIDTH", "CHART_HEIGHT"):
            assert retired not in tag
