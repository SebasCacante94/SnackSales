"""The Dashboard's Existencias section over HTTP (seam S1, ticket 10).

An Administrator holding ``inventory.view`` sees two alert counters and the
note of Products under active control, each one linking to Existencias with
the filter that shows its rows. The section is instantaneous - the period
chips move the sales figures, never these - and it disappears, without its
aggregation, for every viewer who lacks the permission. The badge and the two
alert counters are two renderings of one population, so the shell's number
must equal their sum on the same page load.
"""

from __future__ import annotations

import re
from typing import cast
from unittest import mock

import pytest
from django.urls import reverse

from apps.accounts.models import User
from apps.accounts.tests.factories import AdministratorFactory
from apps.inventory.services import activate_stock_control, set_minimum_level
from apps.products.tests.factories import ProductFactory
from apps.reports.services import InventorySection
from tests.permissions import revoke_permission
from tests.sessions import dashboard_response, screen_markup

pytestmark = pytest.mark.django_db

STOCKS_URL = reverse("inventory:stocks")

#: The copy the section owns, written out rather than imported: a renamed or
#: reworded label must fail here, not pass because both sides moved together.
OUT_OF_STOCK_LABEL = "Agotados"
LOW_LABEL = "Existencia baja"
TOTAL_NOTE_SUFFIX = "con control activo"


def _inventory_region(markup: str) -> str:
    """Return the rendered Existencias section, or "" when it is absent."""
    marker = 'id="dashboard-inventory"'
    found = markup.find(marker)
    if found == -1:
        return ""
    start = markup.rfind("<section", 0, found)
    end = markup.find("</section>", found) + len("</section>")
    return markup[start:end]


def _figure(region: str, name: str) -> str:
    """Return the rendered value of one figure, or "" when it is absent."""
    match = re.search(
        rf'data-inventory-figure="{name}"[^>]*>([^<]*)<',
        region,
    )
    return match.group(1).strip() if match is not None else ""


class TestInventorySectionRendering:
    """The section shows the three figures and their way into Existencias."""

    def test_inventory_section_when_holder_has_counts_should_show_the_figures(
        self, administrador: User
    ) -> None:
        activate_stock_control(
            ProductFactory(name="Agotadas"), count=0, actor=administrador
        )
        activate_stock_control(
            ProductFactory(name="Agotadas dos"), count=0, actor=administrador
        )
        low = ProductFactory(name="Bajas")
        activate_stock_control(low, count=2, actor=administrador)
        set_minimum_level(low, min_level=5, actor=administrador)
        activate_stock_control(
            ProductFactory(name="Normales"), count=20, actor=administrador
        )
        ProductFactory(name="Sin control", is_active=True)

        response = dashboard_response(administrador)
        region = _inventory_region(screen_markup(response))

        assert response.context["sections"].inventory == InventorySection(
            out_of_stock=2, low=1, total=4
        )
        assert "Existencias" in region
        assert OUT_OF_STOCK_LABEL in region
        assert LOW_LABEL in region
        assert _figure(region, "out_of_stock") == "2"
        assert _figure(region, "low") == "1"
        assert "4 productos con control activo" in region

    def test_inventory_counters_should_link_to_their_filtered_list(
        self, administrador: User
    ) -> None:
        activate_stock_control(
            ProductFactory(name="Agotadas"), count=0, actor=administrador
        )

        region = _inventory_region(screen_markup(dashboard_response(administrador)))

        assert f'href="{STOCKS_URL}?state=out_of_stock"' in region
        assert f'href="{STOCKS_URL}?state=low"' in region
        # The note links to the unfiltered list: the documented way out of the
        # total, which has no chip of its own.
        assert f'href="{STOCKS_URL}"' in region

    def test_inventory_note_when_one_product_alerts_should_use_the_singular(
        self, administrador: User
    ) -> None:
        activate_stock_control(
            ProductFactory(name="Agotadas"), count=0, actor=administrador
        )

        region = _inventory_region(screen_markup(dashboard_response(administrador)))

        assert "1 producto con control activo" in region

    def test_inventory_section_when_period_changes_should_keep_its_counters(
        self, administrador: User
    ) -> None:
        activate_stock_control(
            ProductFactory(name="Agotadas"), count=0, actor=administrador
        )

        for period in ("hoy", "7dias", "mes"):
            response = dashboard_response(administrador, f"?periodo={period}")
            region = _inventory_region(screen_markup(response))

            assert _figure(region, "out_of_stock") == "1"
            assert _figure(region, "low") == "0"


class TestInventorySectionRenderedScope:
    """The rendered figures share the service's catalog-active population."""

    def test_inventory_section_when_product_is_commercially_inactive_should_omit_it(
        self, administrador: User
    ) -> None:
        activate_stock_control(
            ProductFactory(name="Agotadas activas"), count=0, actor=administrador
        )
        activate_stock_control(
            ProductFactory(name="Agotadas inactivas", is_active=False),
            count=0,
            actor=administrador,
        )

        response = dashboard_response(administrador)
        region = _inventory_region(screen_markup(response))

        assert response.context["sections"].inventory == InventorySection(
            out_of_stock=1, low=0, total=1
        )
        assert _figure(region, "out_of_stock") == "1"
        assert "1 producto con control activo" in region

    def test_badge_when_rendered_with_the_section_should_equal_the_alert_counters(
        self, administrador: User
    ) -> None:
        activate_stock_control(
            ProductFactory(name="Agotadas A"), count=0, actor=administrador
        )
        activate_stock_control(
            ProductFactory(name="Agotadas B"), count=0, actor=administrador
        )
        low = ProductFactory(name="Bajas")
        activate_stock_control(low, count=2, actor=administrador)
        set_minimum_level(low, min_level=5, actor=administrador)

        response = dashboard_response(administrador)
        content = response.content.decode()

        assert "Inventario, 3 productos requieren atención" in content


class TestInventorySectionAuthorization:
    """``inventory.view`` decides the section before any inventory query."""

    def test_inventory_section_when_view_is_revoked_should_be_absent_and_uncomputed(
        self, administrador: User
    ) -> None:
        activate_stock_control(
            ProductFactory(name="Agotadas"), count=0, actor=administrador
        )
        revoke_permission(administrador, "inventory.view")

        with mock.patch("apps.reports.services.inventory_section") as aggregation:
            response = dashboard_response(administrador)

        assert response.status_code == 200
        aggregation.assert_not_called()
        assert response.context["sections"].inventory is None
        body = screen_markup(response)
        assert _inventory_region(body) == ""
        assert OUT_OF_STOCK_LABEL not in body
        assert LOW_LABEL not in body
        assert TOTAL_NOTE_SUFFIX not in body

    def test_inventory_section_when_viewer_is_a_vendor_should_be_absent(
        self, usuario_general: User
    ) -> None:
        activate_stock_control(
            ProductFactory(name="Agotadas"),
            count=0,
            actor=cast(User, AdministratorFactory()),
        )

        response = dashboard_response(usuario_general)

        assert response.status_code == 200
        assert _inventory_region(screen_markup(response)) == ""


class TestExistingSectionsRemainUnchanged:
    """The new section sits beside the old ones without moving them."""

    def test_existing_sections_when_inventory_is_present_should_render_unchanged(
        self, administrador: User
    ) -> None:
        activate_stock_control(
            ProductFactory(name="Agotadas"), count=0, actor=administrador
        )

        response = dashboard_response(administrador)
        body = screen_markup(response)

        assert "Importe de ventas registradas (incluye anuladas)" in body
        assert "Ventas registradas (incluye anuladas)" in body
        assert "Clientes activos" in body
        assert "Productos activos" in body
        assert "Administración" in body
        assert reverse("sales:admin_sales_list") in body
