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

        assert "interaction: { mode: 'index', intersect: false }" in partial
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
