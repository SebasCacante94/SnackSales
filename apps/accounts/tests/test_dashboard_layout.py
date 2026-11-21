"""The desktop composition of the Administrator dashboard (UIX-106).

The screen used to be one narrow column capped at ``max-w-4xl``: the rankings
and the inventory health were pushed below a long scroll even on a desktop,
and the module grid repeated the permanent sidebar at the foot of the page.
UIX-106 widens the container, pairs the two rankings and the operational
summaries in a two-column grid from ``lg``, and keeps the module grid only
where the sidebar is a drawer. This module pins that layout contract over
HTTP; the data and authorization contracts stay in their own suites.
"""

from __future__ import annotations

import re

import pytest
from django.urls import reverse

from apps.accounts.models import User
from apps.accounts.navigation import ADMIN_MODULE_NAV
from apps.accounts.tests.factories import AdministratorFactory
from apps.inventory.services import activate_stock_control
from apps.products.tests.factories import ProductFactory
from tests.permissions import revoke_permission
from tests.sessions import dashboard_response, screen_markup

pytestmark = pytest.mark.django_db


def _dashboard_body(administrator: User, query: str = "") -> str:
    """Return the dashboard's own markup for an administrator."""
    return screen_markup(dashboard_response(administrator, query))


class TestDashboardDesktopGrid:
    """The widened container and the full-width rows that open the screen."""

    def test_when_rendered_should_use_the_widened_container(self) -> None:
        body = _dashboard_body(AdministratorFactory())

        assert re.search(r'<div class="max-w-6xl mx-auto"[^>]*>', body)
        assert "max-w-4xl" not in body

    def test_the_dashboard_should_opt_out_of_scroll_anchoring(self) -> None:
        """BUG-113/UIX-119: a period change must not land the page scrolled.

        The period fragment replaces blocks whose height follows the data.
        Browser scroll anchoring used to keep a lower element fixed and leave
        the view displaced after the first period click; the dashboard root
        opts out so the top stays where the reader left it.
        """
        body = _dashboard_body(AdministratorFactory())

        assert (
            'class="max-w-6xl mx-auto" hx-history="false" '
            'style="overflow-anchor: none"' in body
        )

    def test_when_rendered_should_build_one_grid_that_pairs_from_lg(self) -> None:
        body = _dashboard_body(AdministratorFactory())

        assert '<div class="grid grid-cols-1 gap-6 lg:grid-cols-2">' in body

    def test_sales_kpis_when_rendered_should_stack_then_triple(self) -> None:
        body = _dashboard_body(AdministratorFactory())

        assert (
            '<div class="grid grid-cols-1 md:grid-cols-3 gap-4 lg:col-span-full">'
            in body
        )
        assert "col-span-2 md:col-span-1" not in body

    def test_trend_when_present_should_take_the_full_row(self) -> None:
        body = _dashboard_body(AdministratorFactory(), "?periodo=7dias")

        assert re.search(
            r'<div id="dashboard-trend-slot" class="lg:col-span-full">\s*'
            r'<section id="trend-section"',
            body,
        )


class TestHistoryNavigation:
    """UIX-107: Back/Forward re-renders the dashboard instead of reviving it.

    htmx's history snapshot stores markup, not a running chart: restoring it
    would bring back a blank canvas and leave the selection panel and the
    containers out of step until a manual reload. The dashboard therefore
    opts out of the snapshot, and the shell caches only ``#main-content`` so
    a fresh history request never re-inserts the shell or its one-time
    scripts.
    """

    def test_dashboard_should_opt_out_of_the_htmx_history_snapshot(self) -> None:
        response = dashboard_response(AdministratorFactory())
        body = screen_markup(response)

        assert 'hx-history="false"' in body

    def test_shell_should_restore_only_the_main_region(self) -> None:
        response = dashboard_response(AdministratorFactory())
        page = response.content.decode()

        main_tag = re.search(r'<main id="main-content"[^>]*>', page)
        assert main_tag is not None
        assert "hx-history-elt" in main_tag.group(0)

    def test_dashboard_should_purge_its_own_legacy_history_entries(self) -> None:
        """UIX-109: an entry saved before ``hx-history="false"`` must not win.

        htmx does not delete entries when a page opts out, so the dashboard
        removes its own path (all period variants) from the cache on render.
        Without it, Back restores the snapshot under the previous page's shell
        and the reload repairs the header, which is exactly the flash.
        """
        body = screen_markup(dashboard_response(AdministratorFactory()))

        assert "htmx-history-cache" in body
        assert "entry.url.split('?')[0] !== path" in body


class TestDashboardPairedRows:
    """Rankings and operational summaries share a row on desktop."""

    def test_rankings_when_present_should_render_vendor_before_product(self) -> None:
        body = _dashboard_body(AdministratorFactory(), "?periodo=7dias")

        vendor = body.index('id="vendor-ranking-section"')
        product = body.index('id="product-ranking-section"')

        assert vendor < product

    def test_operational_row_when_both_are_authorized_should_pair_their_cards(
        self,
    ) -> None:
        body = _dashboard_body(AdministratorFactory())

        inventory = body.index('id="dashboard-inventory"')
        catalog = body.index('id="dashboard-catalog"')

        assert inventory < catalog
        assert "Catálogo y clientes" in body
        assert "Clientes activos" in body
        assert "Productos activos" in body

    def test_operational_cards_when_both_are_present_should_not_span_the_row(
        self,
    ) -> None:
        body = _dashboard_body(AdministratorFactory())

        inventory_tag = re.search(
            r'<section id="dashboard-inventory"[^>]*class="([^"]*)"', body
        )
        catalog_tag = re.search(
            r'<section id="dashboard-catalog"[^>]*class="([^"]*)"', body
        )

        assert inventory_tag is not None
        assert catalog_tag is not None
        assert "bg-white" in inventory_tag.group(1)
        assert "bg-white" in catalog_tag.group(1)
        assert "lg:col-span-full" not in inventory_tag.group(1)
        assert "lg:col-span-full" not in catalog_tag.group(1)

    def test_inventory_card_when_catalog_is_absent_should_span_the_row(self) -> None:
        administrator = AdministratorFactory()
        revoke_permission(administrator, "customers.view")
        revoke_permission(administrator, "products.view")

        body = _dashboard_body(administrator)
        inventory_tag = re.search(
            r'<section id="dashboard-inventory"[^>]*class="([^"]*)"', body
        )

        assert inventory_tag is not None
        assert "lg:col-span-full" in inventory_tag.group(1)
        assert 'id="dashboard-catalog"' not in body

    def test_catalog_card_when_inventory_is_absent_should_span_the_row(self) -> None:
        administrator = AdministratorFactory()
        revoke_permission(administrator, "inventory.view")

        body = _dashboard_body(administrator)
        catalog_tag = re.search(
            r'<section id="dashboard-catalog"[^>]*class="([^"]*)"', body
        )

        assert catalog_tag is not None
        assert "lg:col-span-full" in catalog_tag.group(1)
        assert 'id="dashboard-inventory"' not in body


class TestInventoryAlertExit:
    """The grouped card links straight to Existencias when it has alerts."""

    def test_when_there_are_no_alerts_should_not_offer_the_exit(self) -> None:
        body = _dashboard_body(AdministratorFactory())

        assert "Ver existencias" not in body

    def test_when_an_alert_exists_should_link_to_the_stock_list(self) -> None:
        administrator = AdministratorFactory()
        activate_stock_control(
            ProductFactory(name="Agotado"), count=0, actor=administrator
        )

        body = _dashboard_body(administrator)
        link = re.search(r'<a href="([^"]*)"[^>]*>\s*Ver existencias\s*</a>', body)

        assert link is not None
        assert link.group(1) == reverse("inventory:stocks")


class TestModuleGridVisibility:
    """The module grid survives only where the sidebar is a drawer."""

    def test_when_desktop_should_hide_the_module_grid(self) -> None:
        body = _dashboard_body(AdministratorFactory())

        assert (
            '<section class="mt-6 lg:hidden" aria-labelledby="dashboard-admin-title">'
            in body
        )

    def test_when_hidden_should_keep_every_module_shortcut_for_mobile(self) -> None:
        body = _dashboard_body(AdministratorFactory())
        marker = 'aria-labelledby="dashboard-admin-title"'
        start = body.rindex("<section", 0, body.index(marker))
        end = body.index("</section>", start)
        grid = body[start:end]

        for item in ADMIN_MODULE_NAV:
            assert reverse(item.url_name) in grid
