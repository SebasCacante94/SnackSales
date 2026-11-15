"""HTTP-seam tests for the Existencias list (``inventory:stocks``), ticket 01.

The first inventory screen is a read-only list: one row per Product,
classified by the single ``stock_state`` definition whose predicate/parity
matrix lives in ``apps/inventory/tests/test_services.py`` (seam S1), and
rendered inside the Application Shell. These tests pin the ticket's contract
over the HTTP seam - the server-side permission gate, the shell placement,
the row vocabulary and its attention ordering, the chips whose counters must
equal the rows their own filter returns under the active search, the two
distinct empty states, the correlated "Último movimiento", and a query count
that does not grow with the catalog (seam S2 of
``docs/ui-specs/inventory-admin.md``).
"""

from __future__ import annotations

import re
from typing import cast

import pytest
from django.db import connection
from django.test import Client
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from apps.accounts.models import User
from apps.accounts.tests.factories import (
    AdminFactory,
    AdministratorFactory,
    VendorFactory,
)
from apps.inventory.tests.http_auth import _admin_with, _login
from apps.inventory.tests.stock_list_support import (
    _CHIP_NAV_RE,
    URL,
    _cells,
    _chip_counts,
    _controlled,
    _html,
    _row_for,
    _tbody,
)
from apps.products.tests.factories import ProductFactory
from tests.markup import confirm_trigger_count, control_opening_tag, page_body

pytestmark = pytest.mark.django_db

_ACTIVE_NAV_RE = re.compile(r'<main id="main-content"[^>]*\sdata-active-nav="([^"]*)"')
_ACTIVE_CHIP_RE = re.compile(
    r'<span aria-current="true"[^>]*>\s*([^<]+?)\s*</span>', re.DOTALL
)
_MOVEMENT_STAMP_RE = re.compile(r"\b\d{2}/\d{2}/\d{4} \d{2}:\d{2}\b")


def _active_nav_state(html: str) -> tuple[str, int]:
    """Return ``(active_nav, matching sidebar links)`` from rendered HTML.

    The sidebar highlight is applied client-side by Alpine from the exact
    ``data-nav-name``/``data-active-nav`` pair, so the server-rendered
    contract to assert is: ``<main>`` declares the active nav and exactly one
    sidebar link carries that same name.
    """
    match = _ACTIVE_NAV_RE.search(html)
    assert match is not None, "main#main-content must declare data-active-nav"
    active = match.group(1)
    return active, html.count(f'data-nav-name="{active}"')


def _active_chip(html: str) -> str:
    """Return the label and counter of the chip marked as current."""
    match = _ACTIVE_CHIP_RE.search(page_body(html))
    assert match is not None, "exactly one chip must be marked aria-current"
    return match.group(1)


class TestStockListPermissions:
    """The screen is gated by ``inventory.view`` on the server, every request."""

    def test_inventory_view_holder_can_reach_the_list(self) -> None:
        response = _login(_admin_with("inventory.view")).get(URL)

        assert response.status_code == 200
        content = response.content.decode()
        assert "Existencias" in content
        assert 'class="shell-sidebar' in content
        assert '<main id="main-content"' in content

    def test_missing_inventory_view_is_forbidden(self) -> None:
        response = _login(_admin_with("users.view")).get(URL)

        assert response.status_code == 403

    def test_user_without_any_catalog_permission_is_forbidden(self) -> None:
        response = _login(_admin_with()).get(URL)

        assert response.status_code == 403

    def test_anonymous_user_is_redirected_to_login(self) -> None:
        response = Client().get(URL)

        assert response.status_code == 302
        assert "login" in response["Location"]

    def test_usuario_general_is_forbidden(self) -> None:
        response = _login(VendorFactory()).get(URL)

        assert response.status_code == 403

    def test_technical_superuser_is_redirected_to_admin(self) -> None:
        """The business routes deny the technical superuser (ADR 0014)."""
        response = _login(AdminFactory()).get(URL)

        assert response.status_code == 302
        assert "/admin/" in response["Location"]

    def test_route_is_the_agreed_one(self) -> None:
        assert URL == "/inventario/"


class TestShellIntegration:
    """The screen lives in the Application Shell with its nav item active."""

    def test_declares_active_nav_and_highlights_inventory_item(self) -> None:
        html = _html(cast(User, AdministratorFactory()))

        assert _active_nav_state(html) == ("inventory:stocks", 1)

    def test_page_title_is_declared(self) -> None:
        html = _html(cast(User, AdministratorFactory()))

        assert 'data-page-title="Existencias"' in html

    def test_sidebar_offers_the_inventory_entry(self) -> None:
        html = _html(cast(User, AdministratorFactory()))

        assert "Inventario" in html
        assert 'data-nav-name="inventory:stocks"' in html


class TestRowRendering:
    """One row per Product, including the inactive and the uncontrolled."""

    def test_inactive_product_should_stack_catalog_and_stock_badges_in_state_cell(
        self,
    ) -> None:
        administrator = cast(User, AdministratorFactory())
        product = ProductFactory(name="Papas Inactivas", is_active=False)
        _controlled(product, 20, actor=administrator)

        html = _html(administrator)
        state_cell = _cells(_row_for(html, "Papas Inactivas"))[3]

        assert 'data-stock-state="normal"' in state_cell
        assert "Producto inactivo" in state_cell
        assert "flex-col" in state_cell
        assert "gap-1" in state_cell

    def test_stock_table_should_constrain_the_state_column(self) -> None:
        ProductFactory(name="Papas")
        html = _html(cast(User, AdministratorFactory()))

        assert re.search(
            r'<th scope="col" class="[^"]*\bw-32\b[^"]*">Estado</th>', html
        )

    def test_stock_table_should_reserve_the_product_column_width(self) -> None:
        """UIX-086: the draft pill must not push the numeric columns right."""
        ProductFactory(name="Papas")
        html = _html(cast(User, AdministratorFactory()))
        row = _row_for(html, "Papas")

        assert re.search(
            r'<th scope="col" class="[^"]*\bw-64\b[^"]*min-w-\[240px\][^"]*">'
            r"Producto</th>",
            html,
        )
        first_cell = re.search(r"<td[^>]*>", row)
        assert first_cell is not None
        assert "w-64" in first_cell.group(0)
        assert "min-w-[240px]" in first_cell.group(0)

    def test_every_product_gets_a_row(self) -> None:
        ProductFactory(name="Papas Clásicas")
        ProductFactory(name="Galletas Saladas", is_active=False)
        ProductFactory(name="Yogur Natural")

        html = _html(cast(User, AdministratorFactory()))

        assert _tbody(html).count("<tr") == 3
        for name in ("Papas Clásicas", "Galletas Saladas", "Yogur Natural"):
            assert name in _tbody(html)

    def test_each_row_should_carry_exactly_one_state_chip(self) -> None:
        administrator = cast(User, AdministratorFactory())
        _controlled(ProductFactory(name="Papas Agotadas"), 0, actor=administrator)
        _controlled(
            ProductFactory(name="Galletas Bajas"), 3, min_level=5, actor=administrator
        )
        _controlled(ProductFactory(name="Queso Fresco"), 20, actor=administrator)
        ProductFactory(name="Yogur Natural")

        html = _html(administrator)

        for name in (
            "Papas Agotadas",
            "Galletas Bajas",
            "Queso Fresco",
            "Yogur Natural",
        ):
            cell = _cells(_row_for(html, name))[3]
            present = [
                label
                for label in ("Agotado", "Existencia baja", "Normal", "Sin control")
                if label in cell
            ]
            assert len(present) == 1, f"{name} carries {present}"

    def test_uncontrolled_row_should_render_sin_control_and_no_balance(self) -> None:
        ProductFactory(name="Yogur Natural")

        cells = _cells(
            _row_for(_html(cast(User, AdministratorFactory())), "Yogur Natural")
        )

        assert cells[1] == "—"
        assert cells[2] == "—"
        assert "Sin control" in cells[3]
        assert "Agotado" not in cells[3]
        assert "0" not in cells[1]

    def test_controlled_zero_should_render_agotado(self) -> None:
        administrator = cast(User, AdministratorFactory())
        _controlled(ProductFactory(name="Papas Agotadas"), 0, actor=administrator)

        cells = _cells(_row_for(_html(administrator), "Papas Agotadas"))

        assert cells[1] == "0"
        assert "Agotado" in cells[3]

    def test_minimum_zero_should_never_render_low(self) -> None:
        administrator = cast(User, AdministratorFactory())
        _controlled(ProductFactory(name="Galletas Sin Mínimo"), 7, actor=administrator)

        cells = _cells(_row_for(_html(administrator), "Galletas Sin Mínimo"))

        assert cells[2] == "0"
        assert "Normal" in cells[3]
        assert "Existencia baja" not in cells[3]

    def test_quantity_at_the_minimum_should_render_existencia_baja(self) -> None:
        administrator = cast(User, AdministratorFactory())
        _controlled(
            ProductFactory(name="Yogur Al Límite"), 5, min_level=5, actor=administrator
        )

        cells = _cells(_row_for(_html(administrator), "Yogur Al Límite"))

        assert "Existencia baja" in cells[3]

    def test_quantity_above_the_minimum_should_render_normal(self) -> None:
        administrator = cast(User, AdministratorFactory())
        _controlled(
            ProductFactory(name="Queso Fresco"), 6, min_level=5, actor=administrator
        )

        cells = _cells(_row_for(_html(administrator), "Queso Fresco"))

        assert "Normal" in cells[3]

    def test_balance_above_a_thousand_should_use_dot_grouping(self) -> None:
        administrator = cast(User, AdministratorFactory())
        _controlled(ProductFactory(name="Papas Económicas"), 1250, actor=administrator)

        cells = _cells(_row_for(_html(administrator), "Papas Económicas"))

        assert cells[1] == "1.250"
        assert cells[2] == "0"

    def test_inactive_product_should_stay_visible_and_be_marked(self) -> None:
        administrator = cast(User, AdministratorFactory())
        _controlled(
            ProductFactory(name="Galletas Finas", is_active=False),
            8,
            actor=administrator,
        )

        row = _row_for(_html(administrator), "Galletas Finas")
        cells = _cells(row)

        assert "opacity-60" in row
        assert "Producto inactivo" in cells[3]
        assert "Normal" in cells[3]
        assert cells[1] == "8"

    def test_code_should_render_as_a_secondary_line(self) -> None:
        ProductFactory(name="Papas Clásicas", code="PAP-001")

        cells = _cells(
            _row_for(_html(cast(User, AdministratorFactory())), "Papas Clásicas")
        )

        assert "Papas Clásicas" in cells[0]
        assert "PAP-001" in cells[0]

    def test_last_movement_should_read_the_ledger(self) -> None:
        administrator = cast(User, AdministratorFactory())
        _controlled(ProductFactory(name="Papas Clásicas"), 10, actor=administrator)

        cells = _cells(_row_for(_html(administrator), "Papas Clásicas"))

        assert _MOVEMENT_STAMP_RE.search(cells[4]) is not None

    def test_last_movement_without_movements_should_render_a_dash(self) -> None:
        ProductFactory(name="Yogur Natural")

        cells = _cells(
            _row_for(_html(cast(User, AdministratorFactory())), "Yogur Natural")
        )

        assert cells[4] == "—"

    def test_actions_column_should_offer_only_history_to_a_view_only_holder(
        self,
    ) -> None:
        """A ``inventory.view`` holder is offered only the read-only ledger.

        The column itself ships with ticket 01; Configurar (ticket 02) and the
        physical operations (ticket 03) are gated on their own codenames, so a
        ``view``-only viewer is offered no operation. Historial (ticket 08) is
        the exception by design: reading the ledger is what ``inventory.view``
        grants, so it stays visible while every write control is absent.
        """
        administrator = cast(User, AdministratorFactory())
        _controlled(ProductFactory(name="Papas Clásicas"), 10, actor=administrator)

        html = _html(_admin_with("inventory.view"))

        actions = _cells(_row_for(html, "Papas Clásicas"))[5]
        assert "Acciones" in page_body(html)
        assert "Historial" in actions
        assert "Configurar" not in actions
        assert "Conteo" not in actions
        assert "Entrada" not in actions
        assert "Corrección" not in actions
        assert "Activar control" not in actions

    def test_uncontrolled_row_should_offer_history_to_a_view_only_holder(self) -> None:
        """A frozen generation stays readable, but no write control is offered."""
        ProductFactory(name="Yogur Natural")

        html = _html(_admin_with("inventory.view"))

        actions = _cells(_row_for(html, "Yogur Natural"))[5]
        assert "Historial" in actions
        assert "Activar control" not in actions
        assert "Configurar" not in actions

    def test_screen_should_offer_no_confirmation_trigger(self) -> None:
        administrator = cast(User, AdministratorFactory())
        _controlled(ProductFactory(name="Papas Clásicas"), 10, actor=administrator)

        assert confirm_trigger_count(_html(administrator)) == 0


class TestCountDraftMarker:
    """An unsent count is browser state; the list marks its row client-side."""

    def test_adjust_holder_should_get_the_local_draft_marker_contract(self) -> None:
        administrator = _admin_with("inventory.view", "inventory.adjust")
        product = ProductFactory(name="Papas Limón")
        _controlled(product, 10, actor=AdministratorFactory())

        html = _html(administrator)
        body = page_body(html)
        row = _row_for(html, "Papas Limón")

        prefix = f"inventory.count.draft.{administrator.pk}.individual:"
        assert f"""x-data="stockDrafts({{prefix: '{prefix}'}})""" in body
        assert "function stockDrafts" in body
        assert "data-count-draft-badge" in row
        assert f"hasDraft('{product.pk}')" in row
        assert "Borrador" in row
        assert "Conteo en borrador" not in row
        assert f'href="/inventario/{product.pk}/conteo/"' in row
        assert 'title="Retomar conteo en borrador"' in row
        assert 'aria-label="Retomar conteo en borrador"' in row
        assert "hover:bg-amber-200" in row
        assert "transition-colors" in row
        conteo_link = re.search(r"<a\b[^>]*>\s*Conteo\b", row, re.DOTALL)
        assert conteo_link is not None
        assert "inline-flex" in conteo_link.group(0)
        assert "items-center" in conteo_link.group(0)
        assert "gap-1.5" in conteo_link.group(0)
        dot = re.search(r"<span[^>]*data-count-draft-dot[^>]*>", row)
        assert dot is not None, "the Conteo action must carry the amber dot"
        assert "w-2" in dot.group(0)
        assert "h-2" in dot.group(0)
        assert "rounded-full" in dot.group(0)
        assert "bg-amber-500" in dot.group(0)
        assert "ml-1.5" not in dot.group(0)
        assert "align-middle" not in dot.group(0)
        assert "sessionStorage" in body

    def test_the_draft_shortcut_should_keep_the_filtered_list_state(self) -> None:
        """The shortcut returns to the same list the operator was reading."""
        administrator = _admin_with("inventory.view", "inventory.adjust")
        product = ProductFactory(name="Papas Limón")
        _controlled(product, 10, actor=AdministratorFactory())

        html = _html(administrator, {"q": "papas", "state": "normal"})
        row = _row_for(html, "Papas Limón")

        assert (
            f'href="/inventario/{product.pk}/conteo/?state=normal&amp;q=papas"' in row
        )

    def test_an_htmx_region_swap_should_re_render_the_shortcut_and_its_dot(
        self,
    ) -> None:
        """The marker belongs to the swapped region, so Alpine rescans it."""
        administrator = _admin_with(
            "inventory.view", "inventory.adjust", "inventory.configure"
        )
        product = ProductFactory(name="Papas Limón")
        _controlled(product, 10, actor=AdministratorFactory())

        response = _login(administrator).get(
            reverse("inventory:configure", args=[product.pk]),
            HTTP_HX_REQUEST="true",
        )
        body = response.content.decode()

        assert response.status_code == 200
        assert "stockDrafts" in body
        assert "data-count-draft-badge" in body
        assert "data-count-draft-dot" in body
        assert "Borrador" in body

    def test_view_only_holder_should_not_pay_for_the_draft_marker(self) -> None:
        administrator = _admin_with("inventory.view")
        product = ProductFactory(name="Papas Limón")
        _controlled(product, 10, actor=AdministratorFactory())

        html = _html(administrator)
        body = page_body(html)

        assert "stockDrafts" not in body
        assert "data-count-draft-badge" not in body
        assert "data-count-draft-dot" not in body
        assert "sessionStorage" not in body


class TestOrdering:
    """Attention first, name inside each state: the order is the order of work."""

    def test_rows_should_order_by_state_then_name(self) -> None:
        administrator = cast(User, AdministratorFactory())
        _controlled(ProductFactory(name="Zeta Agotado"), 0, actor=administrator)
        _controlled(
            ProductFactory(name="Zeta Bajo"), 5, min_level=10, actor=administrator
        )
        _controlled(
            ProductFactory(name="Alfa Normal"), 20, min_level=5, actor=administrator
        )
        _controlled(
            ProductFactory(name="Zeta Normal"), 20, min_level=5, actor=administrator
        )
        ProductFactory(name="Alfa Sin Control")

        tbody = _tbody(_html(administrator))

        expected = [
            "Zeta Agotado",
            "Zeta Bajo",
            "Alfa Normal",
            "Zeta Normal",
            "Alfa Sin Control",
        ]
        positions = [tbody.index(name) for name in expected]
        assert positions == sorted(positions)


class TestChips:
    """The four filters, counting exactly what their own filter returns."""

    @staticmethod
    def _catalog(administrator: User) -> None:
        _controlled(ProductFactory(name="Papas Rojas"), 0, actor=administrator)
        _controlled(ProductFactory(name="Papas Amarillas"), 0, actor=administrator)
        _controlled(
            ProductFactory(name="Papas Crispy"), 3, min_level=5, actor=administrator
        )
        _controlled(
            ProductFactory(name="Papas Clásicas"), 20, min_level=5, actor=administrator
        )
        ProductFactory(name="Papas Naranja")

    def test_chips_should_render_the_four_agreed_filters(self) -> None:
        administrator = cast(User, AdministratorFactory())
        self._catalog(administrator)

        assert list(_chip_counts(_html(administrator))) == [
            "Todos",
            "Agotado",
            "Existencia baja",
            "Sin control",
        ]

    def test_counters_should_equal_the_rows_the_filter_returns(self) -> None:
        administrator = cast(User, AdministratorFactory())
        self._catalog(administrator)

        counts = _chip_counts(_html(administrator))

        assert counts == {
            "Todos": 5,
            "Agotado": 2,
            "Existencia baja": 1,
            "Sin control": 1,
        }
        for value, label in (
            ("out_of_stock", "Agotado"),
            ("low", "Existencia baja"),
            ("uncontrolled", "Sin control"),
        ):
            filtered = _html(administrator, {"state": value})
            assert _tbody(filtered).count("<tr") == counts[label]
        assert _tbody(_html(administrator, {"state": "normal"})).count("<tr") == 1

    def test_counters_should_follow_the_active_search(self) -> None:
        administrator = cast(User, AdministratorFactory())
        self._catalog(administrator)

        counts = _chip_counts(_html(administrator, {"q": "rojas"}))

        assert counts == {
            "Todos": 1,
            "Agotado": 1,
            "Existencia baja": 0,
            "Sin control": 0,
        }
        combined = _html(administrator, {"q": "papas", "state": "out_of_stock"})
        assert _tbody(combined).count("<tr") == 2

    def test_active_chip_should_be_marked_and_links_should_carry_the_search(
        self,
    ) -> None:
        administrator = cast(User, AdministratorFactory())
        self._catalog(administrator)

        html = _html(administrator, {"q": "papas", "state": "low"})

        assert _active_chip(html).startswith("Existencia baja")
        nav = _CHIP_NAV_RE.search(page_body(html))
        assert nav is not None
        for href in re.findall(r'<a href="([^"]+)"', nav.group(0)):
            assert "q=papas" in href

    def test_unknown_state_should_degrade_to_todos(self) -> None:
        administrator = cast(User, AdministratorFactory())
        self._catalog(administrator)

        html = _html(administrator, {"state": "no-such-state"})

        assert _active_chip(html).startswith("Todos")
        assert _tbody(html).count("<tr") == 5


class TestSearch:
    """Case-insensitive substring over name and code, combined with the chip."""

    def test_search_should_match_the_name_case_insensitively(self) -> None:
        ProductFactory(name="Papas Clásicas")
        ProductFactory(name="Galletas Dulces")

        html = _html(cast(User, AdministratorFactory()), {"q": "PAPAS"})

        assert _tbody(html).count("<tr") == 1
        assert "Papas Clásicas" in _tbody(html)

    def test_search_should_match_the_code(self) -> None:
        ProductFactory(name="Papas Clásicas", code="PAP-001")
        ProductFactory(name="Galletas Dulces", code="GAL-002")

        html = _html(cast(User, AdministratorFactory()), {"q": "gal-00"})

        assert _tbody(html).count("<tr") == 1
        assert "Galletas Dulces" in _tbody(html)

    def test_search_should_match_one_literal_substring(self) -> None:
        """The ticket asks for a substring, not the sibling lists' token-AND.

        ``"papas rojas"`` is one phrase: only the Product carrying it
        matches, while a word-by-word match would also return the Product
        that merely holds both words in the other order.
        """
        ProductFactory(name="Papas Rojas Clásicas")
        ProductFactory(name="Rojas Papas Dulces")

        html = _html(cast(User, AdministratorFactory()), {"q": "papas rojas"})

        assert _tbody(html).count("<tr") == 1
        assert "Papas Rojas Clásicas" in _tbody(html)

    def test_links_should_encode_a_search_that_is_not_url_safe(self) -> None:
        """A space in the search must survive into the chip links."""
        administrator = cast(User, AdministratorFactory())
        ProductFactory(name="Papas Rojas")

        nav = _CHIP_NAV_RE.search(page_body(_html(administrator, {"q": "papas rojas"})))
        assert nav is not None
        hrefs = re.findall(r'<a href="([^"]+)"', nav.group(0))
        assert hrefs
        for href in hrefs:
            assert "q=papas+rojas" in href

        response = _login(administrator).get(hrefs[0])

        assert response.status_code == 200
        assert _chip_counts(response.content.decode())["Todos"] == 1

    def test_search_should_combine_with_the_chip(self) -> None:
        administrator = cast(User, AdministratorFactory())
        _controlled(ProductFactory(name="Papas Rojas"), 0, actor=administrator)
        _controlled(ProductFactory(name="Papas Crispy"), 20, actor=administrator)
        _controlled(ProductFactory(name="Galletas Rojas"), 0, actor=administrator)

        html = _html(administrator, {"q": "papas", "state": "out_of_stock"})

        assert _tbody(html).count("<tr") == 1
        assert "Papas Rojas" in _tbody(html)

    def test_search_should_swap_only_the_results_region(self) -> None:
        ProductFactory(name="Papas Clásicas")

        body = page_body(_html(cast(User, AdministratorFactory())))

        assert 'hx-target="#stock-results"' in body
        assert 'hx-select="#stock-results"' in body
        assert 'hx-include="closest form"' in body
        assert 'hx-trigger="input changed delay:300ms"' in body

    def test_search_form_should_carry_the_active_chip(self) -> None:
        administrator = cast(User, AdministratorFactory())
        _controlled(
            ProductFactory(name="Papas Rojas"), 3, min_level=5, actor=administrator
        )

        body = page_body(_html(administrator, {"state": "low"}))

        assert '<input type="hidden" name="state" value="low">' in body


class TestPagination:
    """The Auditoría/Ventas pattern: numbered links that keep the state."""

    @staticmethod
    def _fill(administrator: User, quantity: int = 10) -> None:
        for index in range(30):
            _controlled(
                ProductFactory(name=f"Papas {index}"), quantity, actor=administrator
            )

    def test_first_page_should_hold_twenty_five_rows(self) -> None:
        administrator = cast(User, AdministratorFactory())
        self._fill(administrator)

        assert _tbody(_html(administrator)).count("<tr") == 25

    def test_second_page_should_hold_the_rest(self) -> None:
        administrator = cast(User, AdministratorFactory())
        self._fill(administrator)

        assert _tbody(_html(administrator, {"page": "2"})).count("<tr") == 5

    def test_page_links_should_preserve_search_and_chip(self) -> None:
        administrator = cast(User, AdministratorFactory())
        self._fill(administrator)

        html = _html(administrator, {"q": "papas", "state": "normal"})

        next_tag = control_opening_tag(page_body(html), label="Siguiente")
        assert "q=papas" in next_tag
        assert "state=normal" in next_tag
        assert "page=2" in next_tag
        assert 'hx-target="#stock-results"' in next_tag
        assert 'hx-select="#stock-results"' in next_tag
        assert 'hx-push-url="true"' in next_tag

    def test_page_beyond_the_range_should_render_the_last_one(self) -> None:
        administrator = cast(User, AdministratorFactory())
        self._fill(administrator)

        response = _login(administrator).get(URL, {"page": "999"})

        assert response.status_code == 200
        assert _tbody(response.content.decode()).count("<tr") == 5

    def test_query_count_should_not_grow_with_the_catalog(self) -> None:
        """One count, one annotated page, one grouped aggregate: never per row."""
        administrator = cast(User, AdministratorFactory())
        ProductFactory.create_batch(3)
        http = _login(administrator)
        http.get(URL)

        with CaptureQueriesContext(connection) as small:
            http.get(URL)
        ProductFactory.create_batch(30)
        with CaptureQueriesContext(connection) as large:
            http.get(URL)

        assert len(small.captured_queries) == len(large.captured_queries)


class TestEmptyStates:
    """Two empties, two replies: the catalog, or the filter."""

    def test_empty_catalog_should_render_the_neutral_note(self) -> None:
        body = page_body(_html(cast(User, AdministratorFactory())))

        assert "Todavía no hay productos registrados." in body
        assert "No hay productos que coincidan con el filtro." not in body
        assert '<input type="search"' not in body

    def test_empty_filter_should_point_back_to_the_full_list(self) -> None:
        ProductFactory(name="Papas Clásicas")

        body = page_body(_html(cast(User, AdministratorFactory()), {"q": "zzz"}))

        assert "No hay productos que coincidan con el filtro." in body
        assert "Todavía no hay productos registrados." not in body
        assert "Limpiar filtro" in body

    def test_empty_chip_should_render_the_filter_note(self) -> None:
        ProductFactory(name="Papas Clásicas")

        body = page_body(_html(cast(User, AdministratorFactory()), {"state": "low"}))

        assert "No hay productos que coincidan con el filtro." in body
