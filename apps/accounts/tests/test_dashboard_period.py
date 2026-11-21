"""The dashboard period selector and its figures over HTTP (seam S1).

``GET /panel/?periodo=...`` *is* the whole interface: the query string is
validated against a closed list, an unusable value falls back to "Este mes"
with a 200, and each window decides the two sales figures the cards render.
Nothing about the selection lives in a session or in client-side state, so a
reload, the back button or a URL sent to a colleague always shows the period
the URL names.
"""

import re
from datetime import timedelta
from typing import cast
from unittest import mock

import pytest
from django.contrib.auth.models import Permission
from django.http import HttpResponse
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import User, UserPermissionOverride
from apps.accounts.tests.factories import AdministratorFactory, VendorFactory
from apps.customers.tests.factories import ClientFactory
from apps.products.tests.factories import ProductFactory
from apps.reports.services import PERIOD_CHOICES
from apps.sales.models import Sale
from apps.sales.tests.factories import SaleFactory
from tests.dates import local_instant
from tests.sessions import screen_markup, signed_in_as

pytestmark = pytest.mark.django_db

#: The visible label each period slug must wear while it is the active one.
#: Copy assertions are deliberately written out rather than imported from
#: PERIOD_CHOICES: a translation slip in the service must fail here, not
#: pass because both sides changed together. The slugs are *not* copied -
#: ALL_PERIODS below follows the closed list itself.
LABEL_BY_PERIOD = {
    "hoy": "Hoy",
    "7dias": "Últimos 7 días",
    "mes": "Este mes",
}

ALL_PERIODS = [choice.slug for choice in PERIOD_CHOICES]


def _dashboard(query: str = "") -> HttpResponse:
    """GET ``/panel/`` as a business Administrator, with ``query`` appended."""
    http = signed_in_as(cast(User, AdministratorFactory()))
    return cast("HttpResponse", http.get(f"{reverse('accounts:dashboard')}{query}"))


def _period_nav(body: str) -> str:
    """Return the period selector's own markup, nothing else on the screen."""
    start = body.find('<nav aria-label="Período')
    assert start != -1, "the dashboard has no period selector"
    end = body.find("</nav>", start)
    assert end != -1, "the period selector is not closed"
    return body[start:end]


def _active_period_label(body: str) -> str:
    """Return the label of the chip marked as the current period."""
    match = re.search(
        r'<span[^>]*aria-current="true"[^>]*>\s*(?P<label>[^<]+?)\s*</span>', body
    )
    assert match is not None, "no period chip is marked as current"
    return match.group("label")


def _card_value(body: str, label: str) -> str:
    """Return the figure rendered right under a metric card's own label.

    The cards read as a label paragraph followed by the figure, so slicing
    that pair keeps an assertion bound to one card: a page carrying three
    figures cannot answer "is the average a dash?" with a bare substring that
    any other card's value would satisfy.
    """
    match = re.search(
        rf"{re.escape(label)}</p>\s*<p[^>]*>(?P<value>[^<]+?)</p>",
        body,
    )
    assert match is not None, f"no metric card labelled {label!r}"
    return match.group("value")


def _card_for(body: str, label: str) -> str:
    """Return the card markup that carries a metric's own label.

    The card is the nearest ``<div>`` before the label and its closing tag
    after the value. Reading the container, not just the words, is what pins
    the UIX-105 surface rule: the same white card must wrap the figure in
    every period, not only in the one that happened to be checked.
    """
    position = body.find(f">{label}</p>")
    assert position != -1, f"no metric card labelled {label!r}"
    start = body.rfind("<div", 0, position)
    end = body.find("</div>", position)
    assert start != -1, f"metric card {label!r} does not open"
    assert end != -1, f"metric card {label!r} is not closed"
    return body[start:end]


def _card_change(body: str, label: str) -> str:
    """Return the variation line a metric card prints under its value.

    Scoped to the card on purpose: three cards carry similar sentences, and a
    page-wide substring could not tell the amount's line from the average's.
    The whole ``<p>`` is returned so a test can assert both its text and its
    semantic colour classes.
    """
    card = _card_for(body, label)
    paragraphs = re.findall(r"<p(?P<attrs>[^>]*)>(?P<text>.*?)</p>", card, re.DOTALL)
    assert len(paragraphs) >= 3, f"the card {label!r} has no variation line"
    attrs, text = paragraphs[-1]
    return f"<p{attrs}>{text}</p>"


#: Written out rather than imported from the service: a renamed or reworded
#: label must fail here, not pass because both sides moved together.
AVERAGE_LABEL = "Valor promedio por venta vigente"
COMPARISON_NOTE = (
    "No incluye ventas anuladas · Variación vs. período anterior equivalente"
)
NO_DATA_LABEL = "Sin datos del período anterior"
CARD_CLASSES = ("bg-white", "border-gray-300", "rounded-xl", "p-5", "shadow-sm")


class TestPeriodFallback:
    """A stale or hand-edited link keeps answering 200 with "Este mes"."""

    @pytest.mark.parametrize(
        "query",
        ["", "?periodo=", "?periodo=desconocido", "?periodo=MES", "?periodo=hoyy"],
        ids=["sin parametro", "vacio", "desconocido", "mayusculas", "typos"],
    )
    def test_dashboard_when_period_is_unusable_should_answer_200_with_the_default(
        self, query: str
    ) -> None:
        response = _dashboard(query)

        assert response.status_code == 200
        assert response.context["period"] == "mes"
        assert _active_period_label(screen_markup(response)) == LABEL_BY_PERIOD["mes"]


class TestPeriodSelector:
    """The selector marks the period on screen and encodes it in the URL."""

    @pytest.mark.parametrize("period", ALL_PERIODS)
    def test_selector_when_period_requested_should_mark_exactly_that_chip(
        self, period: str
    ) -> None:
        body = screen_markup(_dashboard(f"?periodo={period}"))

        assert _active_period_label(body) == LABEL_BY_PERIOD[period]
        assert body.count('aria-current="true"') == 1

    def test_selector_should_request_the_period_fragment_with_a_full_page_fallback(
        self,
    ) -> None:
        """The chip is an in-place OOB request with a plain GET fallback.

        ``href`` keeps the whole screen usable without JavaScript; the
        explicit ``hx-get`` targets the fragment endpoint, opts out of the
        shell's ``#main-content`` select with ``hx-select="unset"`` and lets
        only the OOB blocks swap. ``hx-push-url`` still records the clean
        period URL, so a reload, the back button and a shared link read back
        the same window.
        """
        nav = _period_nav(screen_markup(_dashboard("?periodo=hoy")))

        assert 'href="/panel/?periodo=7dias"' in nav
        assert 'href="/panel/?periodo=mes"' in nav
        assert 'hx-get="/panel/periodos/?periodo=7dias&amp;chart=0"' in nav
        assert 'hx-get="/panel/periodos/?periodo=mes&amp;chart=0"' in nav
        assert 'hx-target="#main-content"' in nav
        assert 'hx-select="unset"' in nav
        assert 'hx-swap="none"' in nav
        assert 'hx-boost="false"' in nav
        assert 'hx-push-url="/panel/?periodo=7dias"' in nav
        assert "hx-post" not in nav

    def test_selector_when_the_same_url_is_reloaded_should_mark_the_same_period(
        self,
    ) -> None:
        """Selection survives a refresh: it is re-read from the URL every time."""
        first = screen_markup(_dashboard("?periodo=7dias"))
        second = screen_markup(_dashboard("?periodo=7dias"))

        assert _active_period_label(first) == _active_period_label(second)
        assert _active_period_label(second) == LABEL_BY_PERIOD["7dias"]

    def test_selector_when_going_back_to_a_previous_url_should_mark_that_period(
        self,
    ) -> None:
        """The back button is just another request for an already-seen URL.

        Selection lives in the query string alone - no session key, no
        client-side state - so revisiting a period reads it back exactly,
        and the visit in between leaves nothing behind.
        """
        http = signed_in_as(cast(User, AdministratorFactory()))
        url = reverse("accounts:dashboard")

        first = cast("HttpResponse", http.get(f"{url}?periodo=hoy"))
        other = cast("HttpResponse", http.get(f"{url}?periodo=mes"))
        back = cast("HttpResponse", http.get(f"{url}?periodo=hoy"))

        assert _active_period_label(screen_markup(first)) == LABEL_BY_PERIOD["hoy"]
        assert _active_period_label(screen_markup(other)) == LABEL_BY_PERIOD["mes"]
        assert _active_period_label(screen_markup(back)) == LABEL_BY_PERIOD["hoy"]


class TestPeriodFigures:
    """Each window decides the sales figures; the catalog counts do not move."""

    def test_dashboard_when_period_is_hoy_should_count_only_the_local_day(
        self,
    ) -> None:
        today = timezone.localdate()
        SaleFactory(created_at=local_instant(today), total=1250)
        SaleFactory(created_at=local_instant(today - timedelta(days=1)), total=999_000)

        response = _dashboard("?periodo=hoy")

        sections = response.context["sections"]
        assert sections.sales.count == 1
        assert sections.sales.total == 1250

    def test_dashboard_when_period_is_7dias_should_count_the_last_seven_days(
        self,
    ) -> None:
        today = timezone.localdate()
        SaleFactory(created_at=local_instant(today - timedelta(days=6)), total=600)
        SaleFactory(created_at=local_instant(today - timedelta(days=7)), total=700_000)

        response = _dashboard("?periodo=7dias")

        sections = response.context["sections"]
        assert sections.sales.count == 1
        assert sections.sales.total == 600

    def test_dashboard_when_period_is_mes_should_count_the_calendar_month(
        self,
    ) -> None:
        """The default window, unchanged: this month in, last month out."""
        month_start = timezone.localdate().replace(day=1)
        SaleFactory(created_at=local_instant(month_start), total=2000)
        SaleFactory(
            created_at=local_instant(month_start - timedelta(days=1)), total=999_000
        )

        response = _dashboard("?periodo=mes")

        sections = response.context["sections"]
        assert sections.sales.count == 1
        assert sections.sales.total == 2000

    def test_dashboard_when_the_window_holds_only_cancelled_sales_should_render_zero(
        self,
    ) -> None:
        """A cancelled Sale is excluded by its current status (ADR 0021)."""
        today = timezone.localdate()
        SaleFactory(
            created_at=local_instant(today),
            status=Sale.Status.CANCELLED,
            total=999_000,
        )

        response = _dashboard("?periodo=hoy")

        sections = response.context["sections"]
        assert sections.sales.count == 0
        assert sections.sales.total == 0
        body = screen_markup(response)
        assert _card_value(body, "Importe de ventas vigentes") == "$ 0"
        assert _card_value(body, "Ventas vigentes") == "0"

    def test_dashboard_when_the_window_is_empty_should_render_zeroes_never_blank(
        self,
    ) -> None:
        """ "No sales" and "could not calculate" must not look the same."""
        response = _dashboard("?periodo=hoy")

        sections = response.context["sections"]
        assert sections.sales.count == 0
        assert sections.sales.total == 0

        body = screen_markup(response)
        assert ">0</p>" in body
        assert "$ 0" in body

    @pytest.mark.parametrize("period", ALL_PERIODS)
    def test_catalog_cards_when_period_changes_should_keep_the_snapshot(
        self, period: str
    ) -> None:
        """Active Client/Product counts are instantaneous, never a window."""
        ClientFactory(is_active=True)
        ProductFactory(is_active=True)

        response = _dashboard(f"?periodo={period}")

        sections = response.context["sections"]
        assert sections.clients.count == 1
        assert sections.products.count == 1

        body = screen_markup(response)
        assert "Clientes activos" in body
        assert "Productos activos" in body


class TestMetricCopy:
    """What the cards say has to match what they actually contain."""

    def test_amounts_should_use_the_application_money_format(self) -> None:
        SaleFactory(created_at=local_instant(timezone.localdate()), total=1250)

        body = screen_markup(_dashboard("?periodo=hoy"))

        assert "$ 1.250" in body
        # The retired generic rendering: a peso sign glued to a bare number.
        assert "$1250" not in body

    def test_sales_labels_should_be_short_and_state_the_valid_sale_rule_once(
        self,
    ) -> None:
        """UIX-105: three short labels plus one legend, not seven caveats."""
        body = screen_markup(_dashboard())

        assert "Importe de ventas vigentes</p>" in body
        assert "Ventas vigentes</p>" in body
        assert "Valor promedio por venta vigente</p>" in body
        # The one legend beside the period chips states the exclusion.
        assert body.count("No incluye ventas anuladas") == 1
        assert "Incluye ventas anuladas" not in body
        # The old repeated parenthetical is gone from every heading and card.
        assert "(incluye anuladas)" not in body
        # Neither figure may read as revenue: no "vendido", no "del mes".
        assert "Total vendido" not in body
        assert "Ventas del mes" not in body
        for forbidden in ("Ingresos", "Recaudo", "Recaudado"):
            assert forbidden not in body


class TestCardSurfaces:
    """UIX-105: one white card per surface in every period.

    The same KPI grid, the daily chart and each ranking keep the same
    container whether the selected window is Hoy, Últimos 7 días or Este mes.
    The container is asserted on markup, not remembered from a browser check:
    a later condition that drops the classes fails here.
    """

    @pytest.mark.parametrize("period", ALL_PERIODS)
    def test_kpi_cards_should_share_the_same_white_container(self, period: str) -> None:
        body = screen_markup(_dashboard(f"?periodo={period}"))

        for label in ("Importe de ventas vigentes", "Ventas vigentes", AVERAGE_LABEL):
            card = _card_for(body, label)
            for css_class in CARD_CLASSES:
                assert css_class in card, f"{label!r} is missing {css_class!r}"

    @pytest.mark.parametrize("period", ["7dias", "mes"])
    def test_chart_and_rankings_should_sit_in_white_cards(self, period: str) -> None:
        today = timezone.localdate()
        SaleFactory(created_at=local_instant(today), total=1250)

        if period == "mes":
            # The first day of a month has a single bucket and draws no
            # chart by design; pin a mid-month reference so the surface rule
            # is exercised on the render that actually has one.
            with mock.patch(
                "apps.reports.services.timezone.localdate",
                return_value=today.replace(day=20),
            ):
                body = screen_markup(_dashboard("?periodo=mes"))
        else:
            body = screen_markup(_dashboard(f"?periodo={period}"))

        for section_id in (
            "trend-section",
            "vendor-ranking-section",
            "product-ranking-section",
        ):
            start = body.find(f'<section id="{section_id}"')
            assert start != -1, f"{section_id} is absent from {period}"
            end = body.find(">", start)
            opening_tag = body[start:end]
            for css_class in CARD_CLASSES:
                assert css_class in opening_tag, (
                    f"{section_id} is missing {css_class!r} in {period}"
                )


class TestComparisonWithThePreviousPeriod:
    """Each sales card states its movement against the equivalent window."""

    def test_dashboard_should_render_the_delta_and_the_signed_percent(self) -> None:
        today = timezone.localdate()
        SaleFactory(created_at=local_instant(today), total=1250)
        SaleFactory(created_at=local_instant(today), total=750)
        SaleFactory(created_at=local_instant(today - timedelta(days=1)), total=500)

        body = screen_markup(_dashboard("?periodo=hoy"))

        # Count: 2 today against 1 yesterday.
        assert "+1 · +100,0 %" in body
        # Amount: 2000 against 500, printed with the application's money format.
        assert "+$ 1.500 · +300,0 %" in body

    def test_dashboard_should_render_a_negative_delta_with_its_sign(self) -> None:
        """A fall reads as a fall in text, never by colour or icon (US 61)."""
        today = timezone.localdate()
        SaleFactory(created_at=local_instant(today), total=250)
        SaleFactory(created_at=local_instant(today - timedelta(days=1)), total=1000)

        body = screen_markup(_dashboard("?periodo=hoy"))

        assert "-$ 750 · -75,0 %" in body
        # One Sale against one Sale: the count did not move at all.
        assert "0 · +0,0 %" in body

    def test_dashboard_when_the_previous_period_is_empty_should_explain_it(
        self,
    ) -> None:
        """No previous figure means no data to compare with - and no delta."""
        today = timezone.localdate()
        SaleFactory(created_at=local_instant(today), total=1250)

        body = screen_markup(_dashboard("?periodo=hoy"))

        for label in ("Importe de ventas vigentes", "Ventas vigentes", AVERAGE_LABEL):
            change = _card_change(body, label)
            assert NO_DATA_LABEL in change
            assert "text-gray-400" in change
            # UIX-107: the "no data" state carries no signed figure at all.
            assert "·" not in change
            assert "$" not in change
            assert "+" not in change
        assert "· —" not in body

    def test_dashboard_should_name_what_the_comparison_compares(self) -> None:
        body = screen_markup(_dashboard("?periodo=mes"))

        assert COMPARISON_NOTE in body


class TestVariationSemantics:
    """UIX-107: the variation line pairs its text with a semantic colour.

    Colour is never the only signal - every assertion also pins the signed
    text that states the same movement - but a fall must not look like a rise
    at a glance, and the card with no comparable base must not look like a
    real zero.
    """

    def test_a_rise_should_be_emerald_in_all_three_cards(self) -> None:
        today = timezone.localdate()
        SaleFactory(created_at=local_instant(today), total=1000)
        SaleFactory(created_at=local_instant(today), total=1000)
        SaleFactory(created_at=local_instant(today - timedelta(days=1)), total=500)

        body = screen_markup(_dashboard("?periodo=hoy"))

        for label in ("Importe de ventas vigentes", "Ventas vigentes", AVERAGE_LABEL):
            change = _card_change(body, label)
            assert "text-emerald-600" in change
            assert "font-medium" in change
            assert "text-red-600" not in change
            assert "text-gray-400" not in change
        assert "+$ 1.500 · +300,0 %" in _card_change(body, "Importe de ventas vigentes")
        assert "+1 · +100,0 %" in _card_change(body, "Ventas vigentes")
        assert "+$ 500 · +100,0 %" in _card_change(body, AVERAGE_LABEL)

    def test_a_fall_should_be_red_in_all_three_cards(self) -> None:
        today = timezone.localdate()
        SaleFactory(created_at=local_instant(today), total=250)
        SaleFactory(created_at=local_instant(today - timedelta(days=1)), total=1000)
        SaleFactory(created_at=local_instant(today - timedelta(days=1)), total=1000)

        body = screen_markup(_dashboard("?periodo=hoy"))

        for label in ("Importe de ventas vigentes", "Ventas vigentes", AVERAGE_LABEL):
            change = _card_change(body, label)
            assert "text-red-600" in change
            assert "font-medium" in change
            assert "text-emerald-600" not in change
        assert "-$ 1.750 · -87,5 %" in _card_change(body, "Importe de ventas vigentes")
        assert "-1 · -50,0 %" in _card_change(body, "Ventas vigentes")
        assert "-$ 750 · -75,0 %" in _card_change(body, AVERAGE_LABEL)

    def test_a_real_zero_movement_should_be_neutral_gray(self) -> None:
        """A comparable zero is not the same fact as "no previous data"."""
        today = timezone.localdate()
        SaleFactory(created_at=local_instant(today), total=1000)
        SaleFactory(created_at=local_instant(today - timedelta(days=1)), total=1000)

        body = screen_markup(_dashboard("?periodo=hoy"))

        for label in ("Importe de ventas vigentes", "Ventas vigentes", AVERAGE_LABEL):
            change = _card_change(body, label)
            assert "text-gray-400" in change
            assert "+0,0 %" in change
            assert NO_DATA_LABEL not in change
            assert "text-emerald-600" not in change
            assert "text-red-600" not in change
        assert "$ 0 · +0,0 %" in _card_change(body, "Importe de ventas vigentes")
        assert "0 · +0,0 %" in _card_change(body, "Ventas vigentes")


class TestAverageFigure:
    """The average is its own figure, with the label that keeps it honest."""

    def test_dashboard_should_render_the_average_of_the_period(self) -> None:
        today = timezone.localdate()
        SaleFactory(created_at=local_instant(today), total=1000)
        SaleFactory(created_at=local_instant(today), total=1500)

        body = screen_markup(_dashboard("?periodo=hoy"))

        assert AVERAGE_LABEL in body
        assert _card_value(body, AVERAGE_LABEL) == "$ 1.250"

    def test_dashboard_when_there_are_no_sales_should_render_a_dash(self) -> None:
        """No sales is not a zero average: the card says so with a dash."""
        body = screen_markup(_dashboard("?periodo=hoy"))

        assert _card_value(body, AVERAGE_LABEL) == "—"
        # The rest of the empty period stays a figure, never a blank card.
        assert "$ 0" in body
        assert _card_value(body, "Importe de ventas vigentes") == "$ 0"

    def test_dashboard_average_should_ignore_the_previous_window(self) -> None:
        today = timezone.localdate()
        SaleFactory(created_at=local_instant(today), total=1000)
        SaleFactory(created_at=local_instant(today - timedelta(days=1)), total=9000)

        body = screen_markup(_dashboard("?periodo=hoy"))

        assert _card_value(body, AVERAGE_LABEL) == "$ 1.000"

    @pytest.mark.parametrize("period", ["7dias", "mes"])
    def test_average_card_should_keep_its_secondary_line_in_every_period(
        self, period: str
    ) -> None:
        """UIX-107: the third card no longer collapses on the windowed periods."""
        SaleFactory(created_at=local_instant(timezone.localdate()), total=1250)

        body = screen_markup(_dashboard(f"?periodo={period}"))

        change = _card_change(body, AVERAGE_LABEL)
        assert NO_DATA_LABEL in change
        assert "text-gray-400" in change

    def test_average_card_should_compare_its_own_value(self) -> None:
        """The average is compared as an average, not borrowed from the total."""
        today = timezone.localdate()
        SaleFactory(created_at=local_instant(today), total=1250)
        SaleFactory(created_at=local_instant(today - timedelta(days=7)), total=500)

        body = screen_markup(_dashboard("?periodo=7dias"))

        change = _card_change(body, AVERAGE_LABEL)
        assert "+$ 750 · +150,0 %" in change
        assert "text-emerald-600" in change


class TestPeriodDoesNotBreachTheRoleGate:
    """The parameter is data, never an alternative entrance."""

    def test_dashboard_for_a_vendor_with_periodo_should_render_the_workspace(
        self,
    ) -> None:
        http = signed_in_as(cast(User, VendorFactory()))

        response = http.get(f"{reverse('accounts:dashboard')}?periodo=hoy")

        assert response.status_code == 200
        body = screen_markup(response)
        assert "Nueva venta" in body
        assert "Importe de ventas vigentes" not in body
        assert "Período de las métricas" not in body
        # The comparison and the average are sales figures too: they never
        # reach a screen that computes no sales figures at all.
        assert AVERAGE_LABEL not in body
        assert COMPARISON_NOTE not in body


class TestDashboardPeriodFragment:
    """BUG-112/UIX-118: the period fragment and its out-of-band blocks."""

    def _fragment(
        self, query: str = "?periodo=mes&chart=1", *, user: User | None = None
    ) -> HttpResponse:
        viewer = user if user is not None else cast(User, AdministratorFactory())
        http = signed_in_as(viewer)
        return cast(
            "HttpResponse",
            http.get(f"{reverse('accounts:dashboard_periods')}{query}"),
        )

    def test_the_fragment_should_require_an_administrator(self) -> None:
        http = signed_in_as(cast(User, VendorFactory()))

        response = http.get(f"{reverse('accounts:dashboard_periods')}?periodo=mes")

        assert response.status_code == 403

    def test_the_fragment_should_carry_only_the_period_blocks(self) -> None:
        today = timezone.localdate()
        SaleFactory(created_at=local_instant(today), total=1250)

        response = self._fragment("?periodo=7dias&chart=1")

        assert response.status_code == 200
        body = response.content.decode()
        assert "dashboard-period-summary" in body
        assert "dashboard-period-rankings" in body
        assert 'id="trend-data" hx-swap-oob="true"' in body
        assert "trend-chart-data" in body
        # It is a fragment, not a page: no shell and no second chart card.
        assert "<html" not in body
        assert "shell-sidebar" not in body
        assert 'id="dashboard-trend-slot"' not in body

    def test_chart_one_should_replace_only_the_trend_data(self) -> None:
        today = timezone.localdate()
        SaleFactory(created_at=local_instant(today), total=1250)

        body = self._fragment("?periodo=mes&chart=1").content.decode()

        assert 'id="trend-data" hx-swap-oob="true"' in body
        assert 'id="dashboard-trend-slot"' not in body
        assert "trend-chart-data" in body

    def test_chart_zero_should_replace_the_whole_trend_slot(self) -> None:
        today = timezone.localdate()
        SaleFactory(created_at=local_instant(today), total=1250)

        body = self._fragment("?periodo=mes&chart=0").content.decode()

        assert (
            'id="dashboard-trend-slot" class="lg:col-span-full" hx-swap-oob="true"'
            in body
        )
        assert 'id="trend-data" hx-swap-oob="true"' not in body
        assert "trend-chart-data" in body

    def test_hoy_should_remove_the_trend_slot(self) -> None:
        body = self._fragment("?periodo=hoy&chart=1").content.decode()

        assert 'id="dashboard-trend-slot" class="hidden" hx-swap-oob="true"' in body
        assert "trend-chart-data" not in body
        assert "trend-section" not in body

    def test_a_window_without_sales_should_render_the_empty_state_card(self) -> None:
        body = self._fragment("?periodo=7dias&chart=0").content.decode()

        assert (
            'id="dashboard-trend-slot" class="lg:col-span-full" hx-swap-oob="true"'
            in body
        )
        assert "No hay ventas vigentes en este período" in body
        assert "trend-chart-data" not in body

    def test_the_next_chips_should_carry_the_destination_chart_state(self) -> None:
        today = timezone.localdate()
        SaleFactory(created_at=local_instant(today), total=1250)

        with_chart = self._fragment("?periodo=mes&chart=1").content.decode()
        assert "?periodo=7dias&amp;chart=1" in with_chart
        assert "?periodo=hoy&amp;chart=1" in with_chart

        without_chart = self._fragment("?periodo=hoy&chart=0").content.decode()
        assert "?periodo=7dias&amp;chart=0" in without_chart
        assert "?periodo=mes&amp;chart=0" in without_chart

    def test_the_fragment_should_keep_the_sales_permission_gate(self) -> None:
        administrator = cast(User, AdministratorFactory())
        UserPermissionOverride.objects.create(
            user=administrator,
            permission=Permission.objects.get(codename="sales.view_all"),
        )
        SaleFactory(total=1250)

        response = self._fragment("?periodo=mes&chart=1", user=administrator)

        assert response.status_code == 200
        body = response.content.decode()
        assert "Importe de ventas vigentes" not in body
        assert "trend-chart-data" not in body
        assert 'id="dashboard-trend-slot" class="hidden"' in body
