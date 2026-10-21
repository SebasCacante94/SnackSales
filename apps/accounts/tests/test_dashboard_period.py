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
