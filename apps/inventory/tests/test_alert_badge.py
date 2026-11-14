"""HTTP- and service-seam tests for the sidebar inventory alert badge (ticket 09).

The badge is the only inventory signal outside the module: the Inventario
entry carries the number of Products that are under active control,
commercially active, and out of stock or low (FR-045). These tests pin the
ticket's contract at the two seams it establishes:

- the **service seam**: ``alert_count`` counts exactly the two alert states
  over the shared ``with_stock_state`` classification, never an uncontrolled
  Product and never a commercially inactive one, in one statement;
- the **HTTP seam**: the number reaches the shell's Inventario entry with an
  accessible label, disappears at zero while keeping its Out-of-Band target,
  is never computed for a viewer without ``inventory.view`` or on an in-shell
  HTMX navigation, and costs one count on a full page load (S9 of
  ``docs/ui-specs/inventory-admin.md``). The module's own fragment saves
  refresh the badge Out-of-Band instead (BUG-074), pinned by the expansion and
  adjustment suites.

The full-page measurements use the Usuarios list rather than the Dashboard:
it is a plain shell screen with no inventory aggregation of its own, so the
only statement touching the stock tables is the badge's own.
"""

from __future__ import annotations

import re
from typing import cast

import pytest
from django.contrib.auth.models import Permission
from django.db import connection
from django.test import Client
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from apps.accounts.models import User, UserPermissionOverride
from apps.accounts.tests.factories import AdministratorFactory, VendorFactory
from apps.inventory.presentation import build_alert_badge
from apps.inventory.services import (
    StockState,
    alert_count,
    deactivate_stock_control,
    with_stock_state,
)
from apps.inventory.tests.http_auth import _login
from apps.inventory.tests.stock_list_support import _controlled
from apps.products.models import Product
from apps.products.tests.factories import ProductFactory

#: A full shell screen with no inventory read of its own, so a captured
#: statement touching the stock tables can only be the badge's count.
USERS_LIST_URL = reverse("accounts:users_list")

#: The prefix of the inventory app's tables. The Usuarios list has no
#: inventory read of its own, so a captured statement naming one of them can
#: only be the badge's count.
INVENTORY_TABLE_PREFIX = "inventory_"

#: The accessible sentence every positive badge carries, e.g.
#: ``Inventario, 3 productos requieren atención``.
_BADGE_LABEL_RE = re.compile(r'aria-label="([^"]*atención)"')

#: The pinned pill: the only red element the sidebar renders.
_PILL_RE = re.compile(r'<span[^>]*class="[^"]*bg-red-600[^"]*"[^>]*>([^<]*)</span>')


def _sidebar(html: str) -> str:
    """Return the rendered shell sidebar, or "" when the page has none."""
    marker = 'id="shell-sidebar"'
    found = html.find(marker)
    if found == -1:
        return ""
    start = html.rfind("<aside", 0, found)
    end = html.find("</aside>", found) + len("</aside>")
    return html[start:end]


def _sidebar_entry(html: str, nav_name: str = "inventory:stocks") -> str:
    """Return the sidebar anchor of ``nav_name``, or "" when it is not rendered.

    The shell marks each navigation link with ``data-nav-name`` inside
    ``#shell-sidebar``; slicing the anchor keeps an assertion about the badge
    from matching an unrelated phrase elsewhere on the page.
    """
    marker = f'data-nav-name="{nav_name}"'
    found = html.find(marker)
    if found == -1:
        return ""
    start = html.rfind("<a ", 0, found)
    end = html.find("</a>", found) + len("</a>")
    return html[start:end]


def _badge_label(entry: str) -> str:
    """Return the accessible badge label inside one sidebar entry, or ""."""
    match = _BADGE_LABEL_RE.search(entry)
    return match.group(1) if match is not None else ""


def _pill_count(entry: str) -> str:
    """Return the visible number of the red pill inside one entry, or ""."""
    match = _PILL_RE.search(entry)
    return match.group(1).strip() if match is not None else ""


def _stock_statements(user: User) -> list[str]:
    """Return the inventory-table statements of one full Usuarios page load."""
    http = _login(user)
    with CaptureQueriesContext(connection) as queries:
        response = http.get(USERS_LIST_URL)
    assert response.status_code == 200
    return [
        query["sql"]
        for query in queries.captured_queries
        if INVENTORY_TABLE_PREFIX in query["sql"]
    ]


class TestBadgePresentation:
    """The render-ready badge: quiet at zero, grouped units, honest plural."""

    URL_NAME = "inventory:stocks"

    def test_badge_when_count_is_zero_should_render_nothing(self) -> None:
        assert build_alert_badge(0, url_name=self.URL_NAME) is None

    def test_label_when_one_product_alerts_should_use_the_singular_sentence(
        self,
    ) -> None:
        badge = build_alert_badge(1, url_name=self.URL_NAME)

        assert badge is not None
        assert badge.label == "1 producto requiere atención"

    def test_label_when_several_products_alert_should_use_the_plural_sentence(
        self,
    ) -> None:
        badge = build_alert_badge(3, url_name=self.URL_NAME)

        assert badge is not None
        assert badge.label == "3 productos requieren atención"

    def test_label_when_count_exceeds_a_thousand_should_use_the_unit_convention(
        self,
    ) -> None:
        badge = build_alert_badge(1250, url_name=self.URL_NAME)

        assert badge is not None
        assert badge.label == "1.250 productos requieren atención"


@pytest.mark.django_db
class TestAlertCount:
    """The badge's population, counted by the service over the shared state."""

    def test_every_state_when_present_should_count_only_out_of_stock_and_low(
        self,
    ) -> None:
        administrator = cast(User, AdministratorFactory())
        _controlled(ProductFactory(name="Papas Agotadas"), 0, actor=administrator)
        _controlled(
            ProductFactory(name="Papas Bajas"),
            2,
            min_level=5,
            actor=administrator,
        )
        _controlled(
            ProductFactory(name="Papas Normales"),
            20,
            min_level=5,
            actor=administrator,
        )
        ProductFactory(name="Papas Sin Control")

        assert alert_count() == 2

    def test_commercially_inactive_products_when_critical_should_not_alert(
        self,
    ) -> None:
        administrator = cast(User, AdministratorFactory())
        _controlled(
            ProductFactory(name="Agotadas Inactivas", is_active=False),
            0,
            actor=administrator,
        )
        _controlled(
            ProductFactory(name="Bajas Inactivas", is_active=False),
            1,
            min_level=3,
            actor=administrator,
        )
        _controlled(ProductFactory(name="Agotadas Activas"), 0, actor=administrator)

        assert alert_count() == 1

    def test_uncontrolled_product_when_quantity_is_unknown_should_not_alert(
        self,
    ) -> None:
        ProductFactory(name="Papas Sin Control")

        assert alert_count() == 0

    def test_deactivated_control_when_frozen_at_zero_should_not_alert(self) -> None:
        """A frozen zero is unknown stock, not sold-out stock (FR-044)."""
        administrator = cast(User, AdministratorFactory())
        product = cast(Product, ProductFactory(name="Papas Congeladas"))
        _controlled(product, 0, actor=administrator)
        deactivate_stock_control(product, actor=administrator)

        assert alert_count() == 0

    def test_minimum_zero_when_quantity_is_positive_should_not_alert(self) -> None:
        administrator = cast(User, AdministratorFactory())
        _controlled(
            ProductFactory(name="Papas Sin Mínimo"),
            4,
            actor=administrator,
        )

        assert alert_count() == 0

    def test_alert_count_when_measured_should_cost_one_statement(self) -> None:
        administrator = cast(User, AdministratorFactory())
        _controlled(ProductFactory(name="Papas Agotadas"), 0, actor=administrator)

        with CaptureQueriesContext(connection) as queries:
            alert_count()

        assert len(queries.captured_queries) == 1

    def test_badge_when_measured_should_equal_the_two_alert_counters_combined(
        self,
    ) -> None:
        """The badge is the dashboard's Agotados + Existencia baja, no third rule.

        Ticket 10's section draws its two counters from the same
        ``with_stock_state`` population; until it lands, this parity pins that
        the badge is exactly their sum rather than one of them or a superset.
        """
        administrator = cast(User, AdministratorFactory())
        _controlled(ProductFactory(name="Agotadas A"), 0, actor=administrator)
        _controlled(ProductFactory(name="Agotadas B"), 0, actor=administrator)
        _controlled(ProductFactory(name="Bajas A"), 2, min_level=5, actor=administrator)
        _controlled(ProductFactory(name="Normal"), 20, actor=administrator)
        ProductFactory(name="Sin Control")

        classified = with_stock_state(Product.objects.filter(is_active=True))
        out_of_stock = classified.filter(stock_state=StockState.OUT_OF_STOCK).count()
        low = classified.filter(stock_state=StockState.LOW).count()

        assert out_of_stock == 2
        assert low == 1
        assert alert_count() == out_of_stock + low


@pytest.mark.django_db
class TestBadgeOnTheShell:
    """The number reaches the Inventario entry, and only there."""

    def test_holder_when_alerts_exist_should_see_the_count_on_the_entry(self) -> None:
        administrator = cast(User, AdministratorFactory())
        _controlled(ProductFactory(name="Papas Agotadas"), 0, actor=administrator)
        _controlled(
            ProductFactory(name="Papas Bajas"), 2, min_level=5, actor=administrator
        )
        _controlled(ProductFactory(name="Papas Normales"), 20, actor=administrator)

        html = _login(administrator).get(USERS_LIST_URL).content.decode()
        entry = _sidebar_entry(html)

        assert entry != ""
        assert _badge_label(entry) == "Inventario, 2 productos requieren atención"
        assert _pill_count(entry) == "2"

    def test_entry_when_one_product_alerts_should_read_as_a_single_product(
        self,
    ) -> None:
        administrator = cast(User, AdministratorFactory())
        _controlled(ProductFactory(name="Papas Agotadas"), 0, actor=administrator)

        entry = _sidebar_entry(
            _login(administrator).get(USERS_LIST_URL).content.decode()
        )

        assert _badge_label(entry) == "Inventario, 1 producto requiere atención"
        assert _pill_count(entry) == "1"

    def test_entry_when_no_product_alerts_should_render_without_a_badge(
        self,
    ) -> None:
        administrator = cast(User, AdministratorFactory())
        _controlled(ProductFactory(name="Papas Normales"), 20, actor=administrator)

        entry = _sidebar_entry(
            _login(administrator).get(USERS_LIST_URL).content.decode()
        )

        assert entry != ""
        assert _badge_label(entry) == ""
        assert _pill_count(entry) == ""

    def test_entry_without_alerts_should_still_render_the_oob_target(self) -> None:
        """BUG-074: a zero-count answer needs an element to replace.

        The Out-of-Band swap finds the badge by its stable id, so the wrapper
        must exist even when no pill is visible.
        """
        administrator = cast(User, AdministratorFactory())
        _controlled(ProductFactory(name="Papas Normales"), 20, actor=administrator)

        entry = _sidebar_entry(
            _login(administrator).get(USERS_LIST_URL).content.decode()
        )

        assert 'id="sidebar-inventory-badge"' in entry
        assert 'data-inventory-alert-count="0"' in entry
        assert 'data-inventory-alert-label=""' in entry

    def test_a_full_page_should_render_exactly_one_badge_target(self) -> None:
        """The OOB fragment belongs to the save answer, never to a full page."""
        administrator = cast(User, AdministratorFactory())
        _controlled(ProductFactory(name="Papas Agotadas"), 0, actor=administrator)

        html = _login(administrator).get(USERS_LIST_URL).content.decode()

        assert html.count('id="sidebar-inventory-badge"') == 1

    def test_sidebar_when_inventory_view_is_revoked_should_remove_the_entry_and_badge(
        self,
    ) -> None:
        administrator = cast(User, AdministratorFactory())
        _controlled(ProductFactory(name="Papas Agotadas"), 0, actor=administrator)
        UserPermissionOverride.objects.create(
            user=administrator,
            permission=Permission.objects.get(codename="inventory.view"),
        )

        html = _login(administrator).get(USERS_LIST_URL).content.decode()

        assert _sidebar(html) != ""
        assert _sidebar_entry(html) == ""
        assert "atención" not in _sidebar(html)

    def test_sidebar_when_viewer_is_a_vendor_should_show_no_inventory_entry_or_badge(
        self,
    ) -> None:
        administrator = cast(User, AdministratorFactory())
        _controlled(ProductFactory(name="Papas Agotadas"), 0, actor=administrator)

        html = (
            _login(VendorFactory()).get(reverse("accounts:dashboard")).content.decode()
        )

        assert _sidebar(html) != ""
        assert _sidebar_entry(html) == ""
        assert "atención" not in _sidebar(html)

    def test_entry_when_rendered_on_another_screen_should_carry_the_same_badge(
        self,
    ) -> None:
        """The badge is the shell's, not one screen's: every full load pays it."""
        administrator = cast(User, AdministratorFactory())
        _controlled(ProductFactory(name="Papas Agotadas"), 0, actor=administrator)

        entry = _sidebar_entry(
            _login(administrator).get(reverse("products:admin_list")).content.decode()
        )

        assert _badge_label(entry) == "Inventario, 1 producto requiere atención"


@pytest.mark.django_db
class TestBadgeCost:
    """One count per full load, none for a viewer who cannot see it."""

    def test_full_load_when_holder_should_count_the_badge_once(self) -> None:
        administrator = cast(User, AdministratorFactory())
        _controlled(ProductFactory(name="Papas Agotadas"), 0, actor=administrator)

        statements = _stock_statements(administrator)

        assert len(statements) == 1

    def test_full_load_when_alert_count_grows_should_not_add_statements(self) -> None:
        administrator = cast(User, AdministratorFactory())
        _controlled(ProductFactory(name="Papas Agotadas"), 0, actor=administrator)
        small = _stock_statements(administrator)

        for index in range(10):
            _controlled(
                ProductFactory(name=f"Papas Agotadas {index}"),
                0,
                actor=administrator,
            )

        assert _stock_statements(administrator) == small

    def test_full_load_when_inventory_view_is_revoked_should_pay_no_stock_query(
        self,
    ) -> None:
        administrator = cast(User, AdministratorFactory())
        _controlled(ProductFactory(name="Papas Agotadas"), 0, actor=administrator)
        UserPermissionOverride.objects.create(
            user=administrator,
            permission=Permission.objects.get(codename="inventory.view"),
        )

        assert _stock_statements(administrator) == []

    def test_badge_when_navigation_is_in_shell_should_neither_count_nor_render(
        self,
    ) -> None:
        """The accepted staleness: the shell never re-renders the sidebar.

        The boosted request carries the HTMX header, so the tag answers nothing,
        the count is skipped, and the client keeps the badge it already had
        until the next full page load. No polling, timer or refresh endpoint
        exists to do otherwise.
        """
        administrator = cast(User, AdministratorFactory())
        _controlled(ProductFactory(name="Papas Agotadas"), 0, actor=administrator)
        http = _login(administrator)

        with CaptureQueriesContext(connection) as queries:
            response = http.get(USERS_LIST_URL, HTTP_HX_REQUEST="true")

        assert response.status_code == 200
        assert not [
            query
            for query in queries.captured_queries
            if INVENTORY_TABLE_PREFIX in query["sql"]
        ]
        assert _badge_label(_sidebar_entry(response.content.decode())) == ""

    def test_badge_when_request_is_anonymous_should_not_render(self) -> None:
        administrator = cast(User, AdministratorFactory())
        _controlled(ProductFactory(name="Papas Agotadas"), 0, actor=administrator)

        response = Client().get(USERS_LIST_URL)

        assert response.status_code == 302
        assert "login" in response["Location"]
        assert _sidebar(response.content.decode()) == ""
