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

import pytest
from django.http import HttpResponse
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import User
from apps.accounts.tests.factories import AdministratorFactory, VendorFactory
from apps.customers.tests.factories import ClientFactory
from apps.products.tests.factories import ProductFactory
from apps.reports.services import PERIOD_CHOICES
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


#: Written out rather than imported from the service: a renamed or reworded
#: label must fail here, not pass because both sides moved together.
AVERAGE_LABEL = "Valor promedio por venta registrada (incluye anuladas)"
COMPARISON_NOTE = "Variación vs. período anterior equivalente"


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

    def test_selector_should_offer_the_other_periods_as_plain_get_links(self) -> None:
        """Full-page GET navigation, so the address bar always tells the truth.

        The chips carry their period in the query string and add no HTMX of
        their own: what changes is the URL, which is exactly what a reload,
        the back button and a shared link read back.
        """
        nav = _period_nav(screen_markup(_dashboard("?periodo=hoy")))

        assert 'href="/panel/?periodo=7dias"' in nav
        assert 'href="/panel/?periodo=mes"' in nav
        assert "hx-get" not in nav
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

    def test_sales_labels_should_state_that_cancelled_sales_are_included(
        self,
    ) -> None:
        body = screen_markup(_dashboard())

        assert "Importe de ventas registradas (incluye anuladas)" in body
        assert "Ventas registradas (incluye anuladas)" in body
        # Neither figure may read as revenue: no "vendido", no "del mes".
        assert "Total vendido" not in body
        assert "Ventas del mes" not in body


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

    def test_dashboard_when_the_previous_period_is_empty_should_render_a_dash(
        self,
    ) -> None:
        """No previous figure means no percentage - and the delta still shows."""
        today = timezone.localdate()
        SaleFactory(created_at=local_instant(today), total=1250)

        body = screen_markup(_dashboard("?periodo=hoy"))

        assert "+1 · —" in body
        assert "+$ 1.250 · —" in body

    def test_dashboard_should_name_what_the_comparison_compares(self) -> None:
        body = screen_markup(_dashboard("?periodo=mes"))

        assert COMPARISON_NOTE in body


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
        assert (
            _card_value(body, "Importe de ventas registradas (incluye anuladas)")
            == "$ 0"
        )

    def test_dashboard_average_should_ignore_the_previous_window(self) -> None:
        today = timezone.localdate()
        SaleFactory(created_at=local_instant(today), total=1000)
        SaleFactory(created_at=local_instant(today - timedelta(days=1)), total=9000)

        body = screen_markup(_dashboard("?periodo=hoy"))

        assert _card_value(body, AVERAGE_LABEL) == "$ 1.000"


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
        assert "Importe de ventas registradas" not in body
        assert "Período de las métricas" not in body
        # The comparison and the average are sales figures too: they never
        # reach a screen that computes no sales figures at all.
        assert AVERAGE_LABEL not in body
        assert COMPARISON_NOTE not in body
