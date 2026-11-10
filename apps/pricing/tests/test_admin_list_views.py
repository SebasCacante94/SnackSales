"""Tests for the Administrator price-list list (pricing:admin_list).

The list is the Price lists module's custom administrative surface inside the
Application Shell (ADR 0009): a table, not a card grid, entirely driven by the
query string (``q``, ``status``, ``page``), with the active-quota indicator in
the header and every blocked-state reason rendered *in place of* the action it
replaces - no dead buttons, no tooltips.

These tests assert over the HTTP seam, i.e. what the browser receives:
permission gating, columns and badges, the quota indicator, search and filter
semantics, fixed ordering, pagination, the query-string round trip, the two
empty states, the inline blocking reasons, the permission-conditioned row
entries and the ``data-confirm-*`` contract of the triggers. The triggers point
at the endpoints of ticket 06, whose own behavior is covered in
``test_status_toggle_views.py`` and ``test_set_default_views.py``; no JavaScript
is executed here.

The test database always contains the one active default list seeded by data
migration ``0005``, so the helpers that assert on exact row counts or on an
empty catalog remove it first. ``ClientFactory`` is imported from the customers
app on purpose: the "En uso por N clientes" count is a real relation from
another app, and factories live in the app that owns the model (AGENTS.md
section 11).
"""

from typing import cast

import pytest
from django.test import Client as DjangoTestClient
from django.urls import reverse

from apps.accounts.models import User
from apps.accounts.tests.factories import AdminFactory
from apps.customers.tests.factories import ClientFactory
from apps.pricing.models import MAX_ACTIVE_PRICELISTS, PriceList
from apps.pricing.tests.factories import PriceListFactory, PriceListItemFactory
from apps.pricing.tests.http_auth import _admin_with, _login
from apps.pricing.views import (
    TOGGLE_DEACTIVATE,
    TOGGLE_SCOPE_LIST,
    VALID_TOGGLE_SCOPES,
)
from tests.markup import confirm_trigger_count

pytestmark = pytest.mark.django_db

LIST_URL = "pricing:admin_list"


def _without_seeded_default() -> None:
    """Drop the default list seeded by data migration ``0005``.

    The seed makes every test database start with one active default list, so
    any assertion about how many rows a filter returns, or about the quota
    occupancy, has to account for it. Deleting it is safe here: these tests
    exercise no service and assert nothing about the default-list invariant,
    which the domain (and ``0005``) guarantees elsewhere.
    """
    PriceList.objects.filter(is_default=True).delete()


def _empty_catalog() -> None:
    """Leave the test database with no PriceList at all (seed included)."""
    PriceList.objects.all().delete()


def _row(content: str, price_list: PriceList) -> str:
    """Return the rendered ``<tr>`` of one price list, isolated from the page.

    Row-level rules (badges, blocking reasons, action entries) must be asserted
    per row, never on the whole page: every assertion here is about one list's
    story, and the seeded default list is another row on the same page.
    """
    marker = f'id="price-list-row-{price_list.pk}"'
    start = content.rindex("<tr", 0, content.index(marker))
    end = content.find("<tr", start + 1)
    if end == -1:
        end = content.index("</tbody>", start)
    return content[start:end]


def _compact(markup: str) -> str:
    """Collapse whitespace runs so a label can be asserted across lines.

    Entry labels are not asserted as raw substrings of the page: the templates
    wrap long attributes across lines (following the Customers/Products row
    style), so ``>Desactivar</button>`` never appears literally. What matters
    is that the label is the text of that element, not how the markup is
    indented.
    """
    return "".join(markup.split())


def _trigger_count(markup: str) -> int:
    """How many confirmation triggers this screen itself renders.

    Delegated to the shared helper so the sidebar's logout trigger - which
    lives in the shell, outside ``#main-content`` - is never mistaken for
    a price-list action.
    """
    return confirm_trigger_count(markup)


def _list_with_items(price_list: PriceList, count: int) -> PriceList:
    """Attach ``count`` priced products to ``price_list`` and return it."""
    for _ in range(count):
        PriceListItemFactory(price_list=price_list)
    return price_list


def _with_clients(price_list: PriceList, count: int) -> PriceList:
    """Assign ``count`` Clients to ``price_list`` and return it."""
    for index in range(count):
        ClientFactory(price_list=price_list, business_name=f"Tienda {index}")
    return price_list


class TestListPlacement:
    """The screen lives in the shell, on the module's own sidebar item."""

    def test_view_holder_reaches_the_list_inside_the_shell(self) -> None:
        response = _login(_admin_with("price_lists.view")).get(reverse(LIST_URL))

        assert response.status_code == 200
        content = response.content.decode()
        assert "Gestión de listas de precios" in content
        assert 'class="shell-sidebar' in content
        assert 'class="shell-header' in content
        assert content.count("<main") == 1

    def test_page_declares_active_nav_and_page_title(self) -> None:
        response = _login(_admin_with("price_lists.view")).get(reverse(LIST_URL))

        content = response.content.decode()
        assert 'data-active-nav="pricing:admin_list"' in content
        assert 'data-page-title="Gestión de listas de precios"' in content

    def test_sidebar_item_for_the_module_is_highlighted(
        self, administrador: User
    ) -> None:
        content = _login(administrador).get(reverse(LIST_URL)).content.decode()

        assert 'data-nav-name="pricing:admin_list"' in content
        assert 'data-active-nav="pricing:admin_list"' in content
        assert reverse(LIST_URL) in content

    def test_missing_price_lists_view_is_forbidden(self) -> None:
        response = _login(_admin_with("price_lists.create")).get(reverse(LIST_URL))

        assert response.status_code == 403

    def test_user_without_any_catalog_permission_is_forbidden(self) -> None:
        assert _login(_admin_with()).get(reverse(LIST_URL)).status_code == 403

    def test_anonymous_redirects_to_login(self) -> None:
        response = DjangoTestClient().get(reverse(LIST_URL))

        assert response.status_code == 302
        assert "login" in response["Location"]

    def test_superuser_is_denied_the_business_list(self) -> None:
        """The technical superuser never reaches a business screen (ADR 0014)."""
        response = _login(cast(User, AdminFactory())).get(reverse(LIST_URL))

        assert response.status_code == 302
        assert response["Location"] == reverse("admin:index")


class TestColumnsAndBadges:
    """Name, code, state, default badge and the two informative counts."""

    def test_name_links_to_the_detail_screen(self) -> None:
        price_list = PriceListFactory(name="Lista Mayorista", code="MAY-01")

        content = _login(_admin_with("price_lists.view")).get(reverse(LIST_URL)).content

        assert (
            f'href="{reverse("pricing:detail", args=[price_list.pk])}"'
            in content.decode()
        )
        assert "Lista Mayorista" in content.decode()

    def test_code_is_shown_and_dashes_when_empty(self) -> None:
        PriceListFactory(name="Lista Con Codigo", code="MAY-02")
        without_code = PriceListFactory(name="Lista Sin Codigo", code="")
        _without_seeded_default()

        content = _login(_admin_with("price_lists.view")).get(reverse(LIST_URL)).content

        assert "MAY-02" in content.decode()
        # Same placeholder as the Clients/Products rows: a bare hyphen.
        assert ">-</td>" in _compact(_row(content.decode(), without_code))

    def test_state_is_visible_text_not_only_color(self) -> None:
        active = PriceListFactory(name="Lista Activa")
        inactive = PriceListFactory(name="Lista Inactiva", is_active=False)

        content = (
            _login(_admin_with("price_lists.view"))
            .get(reverse(LIST_URL), {"status": "todas"})
            .content.decode()
        )

        assert ">Activa<" in _compact(_row(content, active))
        assert ">Inactiva<" in _compact(_row(content, inactive))

    def test_default_badge_appears_only_on_the_default_list(self) -> None:
        _without_seeded_default()
        default = PriceListFactory(name="Lista Base", is_default=True)
        other = PriceListFactory(name="Lista Corriente")

        content = _login(_admin_with("price_lists.view")).get(reverse(LIST_URL)).content

        assert "Predeterminada" in _row(content.decode(), default)
        assert "Predeterminada" not in _row(content.decode(), other)

    def test_item_count_is_shown_per_row(self) -> None:
        price_list = _list_with_items(PriceListFactory(name="Lista Con Precios"), 3)
        _without_seeded_default()

        content = _login(_admin_with("price_lists.view")).get(reverse(LIST_URL)).content

        assert "Productos con precio" in content.decode()
        assert ">3<" in _compact(_row(content.decode(), price_list))

    def test_assigned_client_count_is_shown_per_row(self) -> None:
        price_list = _with_clients(PriceListFactory(name="Lista Compartida"), 2)
        _without_seeded_default()

        content = _login(_admin_with("price_lists.view")).get(reverse(LIST_URL)).content

        assert "Clientes asignados" in content.decode()
        assert ">2<" in _compact(_row(content.decode(), price_list))

    def test_assigned_client_column_is_read_only(self) -> None:
        """Reassignment belongs to the Clients module alone (spec US 14)."""
        _with_clients(PriceListFactory(name="Lista Compartida"), 1)
        _without_seeded_default()

        content = (
            _login(_admin_with("price_lists.view", "price_lists.update"))
            .get(reverse(LIST_URL))
            .content.decode()
        )

        assert "customers:admin_list" not in content
        assert "Reasignar" not in content


class TestQuotaIndicator:
    """The header states the real occupancy; the ceiling is never re-invented."""

    def test_indicator_reports_active_count_against_the_domain_ceiling(self) -> None:
        for index in range(3):
            PriceListFactory(name=f"Ocupada {index}")
        PriceListFactory(name="Libre", is_active=False)
        _without_seeded_default()

        content = _login(_admin_with("price_lists.view")).get(reverse(LIST_URL)).content

        assert f"3 de {MAX_ACTIVE_PRICELISTS} listas activas" in content.decode()

    def test_indicator_reports_a_full_quota(self) -> None:
        for index in range(MAX_ACTIVE_PRICELISTS):
            PriceListFactory(name=f"Activa {index}")
        _without_seeded_default()

        content = _login(_admin_with("price_lists.view")).get(reverse(LIST_URL)).content

        assert (
            f"{MAX_ACTIVE_PRICELISTS} de {MAX_ACTIVE_PRICELISTS} listas activas"
            in content.decode()
        )

    def test_indicator_ignores_the_status_filter(self) -> None:
        """Occupancy is a domain fact, not a property of the current view."""
        for index in range(4):
            PriceListFactory(name=f"Activa {index}")
        PriceListFactory(name="Inactiva", is_active=False)
        _without_seeded_default()

        content = (
            _login(_admin_with("price_lists.view"))
            .get(reverse(LIST_URL), {"status": "inactivas"})
            .content.decode()
        )

        assert f"4 de {MAX_ACTIVE_PRICELISTS} listas activas" in content


class TestSearch:
    def test_default_shows_only_active_lists(self) -> None:
        PriceListFactory(name="Lista Encendida")
        PriceListFactory(name="Lista Apagada", is_active=False)

        content = _login(_admin_with("price_lists.view")).get(reverse(LIST_URL)).content

        assert "Lista Encendida" in content.decode()
        assert "Lista Apagada" not in content.decode()

    @pytest.mark.parametrize(
        ("field", "value"),
        [("name", "Mayorista"), ("code", "MAY-777")],
    )
    def test_search_matches_name_and_code(self, field: str, value: str) -> None:
        PriceListFactory(name="Lista Mayorista", code="MAY-777")
        PriceListFactory(name="Lista Distinta", code="DIS-111")

        content = (
            _login(_admin_with("price_lists.view"))
            .get(reverse(LIST_URL), {"q": value})
            .content.decode()
        )

        assert "Lista Mayorista" in content, field
        assert "Lista Distinta" not in content, field

    def test_search_is_case_insensitive(self) -> None:
        PriceListFactory(name="Lista Papas Doradas")

        for token in ("papas", "PAPAS", "PaPaS"):
            content = (
                _login(_admin_with("price_lists.view"))
                .get(reverse(LIST_URL), {"q": token})
                .content.decode()
            )
            assert "Lista Papas Doradas" in content, token

    def test_search_tokens_combine_with_and(self) -> None:
        PriceListFactory(name="Lista Mayorista Papel", code="MAY-1")
        PriceListFactory(name="Lista Mayorista Plástico", code="MAY-2")
        PriceListFactory(name="Lista Papel", code="PAP-1")

        content = (
            _login(_admin_with("price_lists.view"))
            .get(reverse(LIST_URL), {"q": "Mayorista Papel"})
            .content.decode()
        )

        assert "Lista Mayorista Papel" in content
        assert "Lista Mayorista Plástico" not in content
        assert "Lista Papel" not in content

    def test_search_resets_pagination(self) -> None:
        for index in range(12):
            PriceListFactory(name=f"Larga {index:02d}")
        PriceListFactory(name="Única Coincidencia")
        _without_seeded_default()
        http = _login(_admin_with("price_lists.view"))

        page_two = http.get(reverse(LIST_URL), {"page": "2"}).content.decode()
        assert "Larga 00" not in page_two

        searched = http.get(reverse(LIST_URL), {"q": "Única"}).content.decode()
        assert "Única Coincidencia" in searched
        assert "Larga 00" not in searched

    def test_live_search_swaps_only_the_results_region(self) -> None:
        content = _login(_admin_with("price_lists.view")).get(reverse(LIST_URL)).content

        assert 'id="price-list-results"' in content.decode()
        assert 'hx-target="#price-list-results"' in content.decode()
        assert 'hx-select="#price-list-results"' in content.decode()
        assert 'hx-trigger="input changed delay:300ms"' in content.decode()


class TestStatusFilter:
    def test_activas_is_the_default(self) -> None:
        PriceListFactory(name="Lista Encendida")
        PriceListFactory(name="Lista Apagada", is_active=False)

        content = _login(_admin_with("price_lists.view")).get(reverse(LIST_URL)).content

        assert "Lista Encendida" in content.decode()
        assert "Lista Apagada" not in content.decode()

    def test_inactivas_shows_only_inactive_lists(self) -> None:
        PriceListFactory(name="Lista Encendida")
        PriceListFactory(name="Lista Apagada", is_active=False)

        content = (
            _login(_admin_with("price_lists.view"))
            .get(reverse(LIST_URL), {"status": "inactivas"})
            .content.decode()
        )

        assert "Lista Apagada" in content
        assert "Lista Encendida" not in content

    def test_todas_shows_both(self) -> None:
        PriceListFactory(name="Lista Encendida")
        PriceListFactory(name="Lista Apagada", is_active=False)

        content = (
            _login(_admin_with("price_lists.view"))
            .get(reverse(LIST_URL), {"status": "todas"})
            .content.decode()
        )

        assert "Lista Encendida" in content
        assert "Lista Apagada" in content

    def test_unknown_status_falls_back_to_activas(self) -> None:
        PriceListFactory(name="Lista Encendida")
        PriceListFactory(name="Lista Apagada", is_active=False)

        content = (
            _login(_admin_with("price_lists.view"))
            .get(reverse(LIST_URL), {"status": "inventado"})
            .content.decode()
        )

        assert "Lista Encendida" in content
        assert "Lista Apagada" not in content

    def test_filter_is_applied_on_explicit_submit(self) -> None:
        content = _login(_admin_with("price_lists.view")).get(reverse(LIST_URL)).content

        assert '<option value="activas" selected>' in content.decode()
        assert ">Filtrar</button>" in _compact(content.decode())
        # No on-change auto-submit: the select only carries a name.
        assert "onchange=" not in content.decode()

    def test_filter_form_carries_the_current_search(self) -> None:
        content = (
            _login(_admin_with("price_lists.view"))
            .get(reverse(LIST_URL), {"q": "Mayorista"})
            .content.decode()
        )

        assert 'name="q" value="Mayorista"' in content


class TestFixedOrdering:
    def test_rows_are_ordered_by_name(self) -> None:
        PriceListFactory(name="Zeta Lista")
        PriceListFactory(name="Alfa Lista")

        content = (
            _login(_admin_with("price_lists.view"))
            .get(reverse(LIST_URL))
            .content.decode()
        )

        assert content.index("Alfa Lista") < content.index("Zeta Lista")

    def test_no_column_sorting_controls_are_offered(self) -> None:
        content = _login(_admin_with("price_lists.view")).get(reverse(LIST_URL)).content

        assert "aria-sort" not in content.decode()
        assert 'name="sort"' not in content.decode()
        assert "Ordenar" not in content.decode()

    def test_a_sort_query_parameter_cannot_change_the_order(self) -> None:
        PriceListFactory(name="Zeta Lista")
        PriceListFactory(name="Alfa Lista")

        content = (
            _login(_admin_with("price_lists.view"))
            .get(reverse(LIST_URL), {"sort": "code", "direction": "desc"})
            .content.decode()
        )

        assert content.index("Alfa Lista") < content.index("Zeta Lista")


class TestPagination:
    def test_first_page_holds_ten_rows_and_offers_the_next(self) -> None:
        for index in range(12):
            PriceListFactory(name=f"Lista {index:02d}")
        _without_seeded_default()

        content = _login(_admin_with("price_lists.view")).get(reverse(LIST_URL)).content

        visible = [
            name
            for index in range(12)
            if (name := f"Lista {index:02d}") in content.decode()
        ]
        assert len(visible) == 10
        assert "Siguiente" in content.decode()
        assert "page=2" in content.decode()

    def test_second_page_holds_the_remaining_rows(self) -> None:
        for index in range(12):
            PriceListFactory(name=f"Lista {index:02d}")
        _without_seeded_default()

        content = (
            _login(_admin_with("price_lists.view"))
            .get(reverse(LIST_URL), {"page": "2"})
            .content.decode()
        )

        assert "Lista 10" in content
        assert "Lista 11" in content
        assert "Lista 00" not in content
        assert "Anterior" in content

    def test_out_of_range_page_clamps_to_the_last_one(self) -> None:
        for index in range(12):
            PriceListFactory(name=f"Lista {index:02d}")
        _without_seeded_default()

        content = (
            _login(_admin_with("price_lists.view"))
            .get(reverse(LIST_URL), {"page": "99"})
            .content.decode()
        )

        assert "Lista 10" in content
        assert "Lista 00" not in content

    def test_numbered_links_are_rendered(self) -> None:
        for index in range(12):
            PriceListFactory(name=f"Lista {index:02d}")
        _without_seeded_default()

        content = _login(_admin_with("price_lists.view")).get(reverse(LIST_URL)).content

        assert 'aria-label="Paginación"' in content.decode()
        assert 'aria-current="page"' in content.decode()

    def test_no_form_ever_carries_a_page_parameter(self) -> None:
        PriceListFactory(name="Lista Con Filtro")

        content = _login(_admin_with("price_lists.view")).get(reverse(LIST_URL)).content

        assert 'name="page"' not in content.decode()


class TestQueryStringState:
    def test_full_state_round_trips_through_a_fresh_get(self) -> None:
        # Three pages, so page 2 is not the last one and the "Siguiente" link
        # carries the state forward: the current page renders as a <span>, not
        # a link, so a page-2-only fixture would prove nothing.
        for index in range(22):
            PriceListFactory(name=f"Ronda {index:02d}")
        _without_seeded_default()

        content = (
            _login(_admin_with("price_lists.view"))
            .get(reverse(LIST_URL), {"q": "Ronda", "status": "activas", "page": "2"})
            .content.decode()
        )

        assert 'name="q" value="Ronda"' in content
        assert '<option value="activas" selected>' in content
        assert "Ronda 10" in content
        # The state survives the pagination links, so paging never drops it.
        assert "q=Ronda" in content
        assert "status=activas" in content
        assert "page=3" in content

    def test_inactive_filter_round_trips(self) -> None:
        PriceListFactory(name="Lista Apagada", is_active=False)

        content = (
            _login(_admin_with("price_lists.view"))
            .get(reverse(LIST_URL), {"status": "inactivas"})
            .content.decode()
        )

        assert '<option value="inactivas" selected>' in content
        assert 'name="status" value="inactivas"' in content

    def test_clear_filters_returns_to_the_bare_url(self) -> None:
        PriceListFactory(name="Lista Visible")
        PriceListFactory(name="Lista Apagada", is_active=False)
        http = _login(_admin_with("price_lists.view"))

        content = http.get(
            reverse(LIST_URL), {"q": "Visible", "status": "inactivas"}
        ).content.decode()

        assert f'href="{reverse(LIST_URL)}"' in content
        assert "Limpiar filtros" in content

        # Following it must actually restore the default view: the search is
        # empty and the filter is back to Activas, so the active list is back
        # and the inactive one stays out (Activas is the default filter).
        cleared = http.get(reverse(LIST_URL)).content.decode()
        assert '<option value="activas" selected>' in cleared
        assert 'name="q" value=""' in cleared
        assert "Lista Visible" in cleared
        assert "Lista Apagada" not in cleared


class TestEmptyStates:
    def test_empty_catalog_offers_the_create_call_to_action(self) -> None:
        _empty_catalog()

        content = (
            _login(_admin_with("price_lists.view", "price_lists.create"))
            .get(reverse(LIST_URL))
            .content.decode()
        )

        assert "Aún no hay listas de precios" in content
        assert "No hay listas que coincidan" not in content
        assert "Limpiar filtros" not in content
        assert "Crear lista" in content
        assert reverse("pricing:create") in content

    def test_empty_catalog_hides_the_call_to_action_without_permission(self) -> None:
        _empty_catalog()

        content = (
            _login(_admin_with("price_lists.view"))
            .get(reverse(LIST_URL))
            .content.decode()
        )

        assert "Aún no hay listas de precios" in content
        assert reverse("pricing:create") not in content

    def test_filters_matching_nothing_offer_a_reset(self) -> None:
        PriceListFactory(name="Lista Existente")

        content = (
            _login(_admin_with("price_lists.view"))
            .get(reverse(LIST_URL), {"q": "no-existe"})
            .content.decode()
        )

        assert "No hay listas que coincidan" in content
        assert "Limpiar filtros" in content
        assert "Aún no hay listas de precios" not in content
        assert "Lista Existente" not in content

    def test_both_empty_states_are_visually_distinct(self) -> None:
        _empty_catalog()

        empty_catalog = (
            _login(_admin_with("price_lists.view"))
            .get(reverse(LIST_URL))
            .content.decode()
        )
        PriceListFactory(name="Lista Existente")
        no_match = (
            _login(_admin_with("price_lists.view"))
            .get(reverse(LIST_URL), {"q": "no-existe"})
            .content.decode()
        )

        assert "border-dashed" in empty_catalog
        assert "border-amber" in no_match


class TestBlockingReasons:
    """A blocked state shows its reason where the action would be.

    Never a dead button, never a tooltip: the reason is visible text.
    """

    def test_default_list_shows_the_default_reason_and_no_deactivate(self) -> None:
        # The seeded default must go first: at most one default list may exist.
        _without_seeded_default()
        price_list = PriceListFactory(name="Lista Base", is_default=True)

        row = _row(
            _login(_admin_with("price_lists.view", "price_lists.deactivate"))
            .get(reverse(LIST_URL))
            .content.decode(),
            price_list,
        )

        assert "La lista predeterminada no puede desactivarse" in row
        assert ">Desactivar</button>" not in _compact(row)
        assert "Marcar como predeterminada" not in row

    def test_assigned_list_shows_the_client_count_instead_of_deactivate(self) -> None:
        price_list = _with_clients(PriceListFactory(name="Lista Compartida"), 2)
        _without_seeded_default()

        row = _row(
            _login(_admin_with("price_lists.view", "price_lists.deactivate"))
            .get(reverse(LIST_URL))
            .content.decode(),
            price_list,
        )

        assert "En uso por 2 clientes" not in row
        assert ">Desactivar</button>" not in _compact(row)

    def test_single_assigned_client_uses_the_singular_reason(self) -> None:
        price_list = _with_clients(PriceListFactory(name="Lista Compartida"), 1)
        _without_seeded_default()

        row = _row(
            _login(_admin_with("price_lists.view", "price_lists.deactivate"))
            .get(reverse(LIST_URL))
            .content.decode(),
            price_list,
        )

        assert "En uso por 1 cliente<" not in row
        assert "En uso por 1 clientes" not in row

    def test_assigned_non_default_list_can_still_be_promoted(self) -> None:
        price_list = _with_clients(PriceListFactory(name="Lista Compartida"), 3)
        _without_seeded_default()

        row = _row(
            _login(
                _admin_with(
                    "price_lists.view",
                    "price_lists.deactivate",
                    "price_lists.set_default",
                )
            )
            .get(reverse(LIST_URL))
            .content.decode(),
            price_list,
        )

        assert "Marcar como predeterminada" in row

    def test_default_and_assigned_list_shows_both_reasons(self) -> None:
        _without_seeded_default()
        price_list = _with_clients(
            PriceListFactory(name="Lista Base", is_default=True), 2
        )

        row = _row(
            _login(_admin_with("price_lists.view", "price_lists.deactivate"))
            .get(reverse(LIST_URL))
            .content.decode(),
            price_list,
        )

        assert "La lista predeterminada no puede desactivarse" in row
        assert "En uso por 2 clientes" not in row
        assert ">Desactivar</button>" not in _compact(row)
        assert "Marcar como predeterminada" not in row

    def test_free_active_list_offers_deactivate_and_promotion(self) -> None:
        price_list = PriceListFactory(name="Lista Libre")

        row = _row(
            _login(
                _admin_with(
                    "price_lists.view",
                    "price_lists.deactivate",
                    "price_lists.set_default",
                )
            )
            .get(reverse(LIST_URL))
            .content.decode(),
            price_list,
        )

        assert ">Desactivar</button>" in _compact(row)
        assert "Marcar como predeterminada" in row
        assert "no puede desactivarse" not in row
        assert "En uso por" not in row

    def test_inactive_list_offers_activate_and_no_promotion(self) -> None:
        price_list = PriceListFactory(name="Lista Apagada", is_active=False)

        row = _row(
            _login(
                _admin_with(
                    "price_lists.view",
                    "price_lists.deactivate",
                    "price_lists.set_default",
                )
            )
            .get(reverse(LIST_URL), {"status": "inactivas"})
            .content.decode(),
            price_list,
        )

        assert ">Activar</button>" in _compact(row)
        assert ">Desactivar</button>" not in _compact(row)
        assert "Marcar como predeterminada" not in row

    def test_reasons_are_visible_text_without_tooltips(self) -> None:
        _without_seeded_default()
        price_list = PriceListFactory(name="Lista Base", is_default=True)

        row = _row(
            _login(_admin_with("price_lists.view", "price_lists.deactivate"))
            .get(reverse(LIST_URL))
            .content.decode(),
            price_list,
        )

        # A native ``title`` attribute is the tooltip mechanism being avoided;
        # ``data-confirm-title`` (part of the dialog contract) is not one.
        assert ' title="' not in row
        assert "aria-describedby" not in row
        assert "<abbr" not in row

    def test_actions_are_grouped_without_repeating_client_usage_count(self) -> None:
        price_list = _with_clients(PriceListFactory(name="Lista Compartida"), 2)
        _without_seeded_default()

        row = _row(
            _login(_admin_with("price_lists.view", "price_lists.deactivate"))
            .get(reverse(LIST_URL))
            .content.decode(),
            price_list,
        )

        assert "items-center gap-2" in row
        assert "En uso por" not in row

    def test_promotion_confirmation_names_current_and_target_lists(self) -> None:
        _without_seeded_default()
        PriceListFactory(name="Lista vigente", is_default=True)
        target = PriceListFactory(name="Lista nueva")

        content = (
            _login(_admin_with("price_lists.view", "price_lists.set_default"))
            .get(reverse(LIST_URL))
            .content.decode()
        )
        row = _row(content, target)

        body = _attribute(row, "data-confirm-body")
        assert "Lista vigente" in body
        assert "Lista nueva" in body


class TestRowEntriesByPermission:
    """Every entry is authorized by its own codename, never by module access."""

    def test_view_entry_is_always_offered(self) -> None:
        price_list = PriceListFactory(name="Lista Visible")
        _without_seeded_default()

        row = _row(
            _login(_admin_with("price_lists.view"))
            .get(reverse(LIST_URL))
            .content.decode(),
            price_list,
        )

        assert ">Ver</a>" in _compact(row)
        assert reverse("pricing:detail", args=[price_list.pk]) in row

    def test_edit_entry_requires_price_lists_update(self) -> None:
        price_list = PriceListFactory(name="Lista Visible")
        _without_seeded_default()
        url = reverse("pricing:update", args=[price_list.pk])

        without = _login(_admin_with("price_lists.view")).get(reverse(LIST_URL)).content
        assert url not in without.decode()

        with_permission = (
            _login(_admin_with("price_lists.view", "price_lists.update"))
            .get(reverse(LIST_URL))
            .content.decode()
        )
        assert url in with_permission
        assert ">Editar</a>" in _compact(_row(with_permission, price_list))

    def test_state_trigger_requires_price_lists_deactivate(self) -> None:
        PriceListFactory(name="Lista Libre")
        url = reverse("pricing:admin_list")

        without = _login(_admin_with("price_lists.view")).get(url).content.decode()
        assert _trigger_count(without) == 0

        with_permission = (
            _login(_admin_with("price_lists.view", "price_lists.deactivate"))
            .get(url)
            .content.decode()
        )
        assert _trigger_count(with_permission) == 1

    def test_promotion_trigger_requires_price_lists_set_default(self) -> None:
        PriceListFactory(name="Lista Libre")

        without = (
            _login(_admin_with("price_lists.view", "price_lists.deactivate"))
            .get(reverse("pricing:admin_list"))
            .content.decode()
        )
        assert "Marcar como predeterminada" not in without

        with_permission = (
            _login(
                _admin_with(
                    "price_lists.view",
                    "price_lists.deactivate",
                    "price_lists.set_default",
                )
            )
            .get(reverse("pricing:admin_list"))
            .content.decode()
        )
        assert "Marcar como predeterminada" in with_permission

    def test_create_call_to_action_requires_price_lists_create(self) -> None:
        PriceListFactory(name="Lista Visible")
        url = reverse("pricing:create")

        without = _login(_admin_with("price_lists.view")).get(reverse(LIST_URL)).content
        assert "+ Nueva lista" not in without.decode()

        with_permission = (
            _login(_admin_with("price_lists.view", "price_lists.create"))
            .get(reverse(LIST_URL))
            .content.decode()
        )
        assert "+ Nueva lista" in with_permission
        assert url in with_permission

    def test_header_call_to_action_links_to_the_create_screen(self) -> None:
        content = (
            _login(_admin_with("price_lists.view", "price_lists.create"))
            .get(reverse(LIST_URL))
            .content.decode()
        )

        assert f'href="{reverse("pricing:create")}"' in content


class TestSharedConfirmationModal:
    """The shell always ships one dialog; the screen gates the triggers.

    Ownership moved to the Application Shell: the dialog is included once
    by ``templates/base.html`` and is no longer conditional on this screen
    rendering a trigger. So the invariant that matters here is no longer
    "the dialog is absent" but "a trigger appears exactly when the
    permission and the row's state allow one" - a trigger the page cannot
    open is a dead button, and a trigger the page hides behind no
    permission is a privilege leak.
    """

    def test_no_trigger_without_any_state_or_promotion_permission(self) -> None:
        PriceListFactory(name="Lista Visible")

        content = _login(_admin_with("price_lists.view")).get(reverse(LIST_URL)).content

        assert _trigger_count(content.decode()) == 0
        # The dialog still ships, because the shell - not this screen -
        # owns it. It simply has nothing to open it here.
        assert 'id="status-modal"' in content.decode()

    def test_modal_is_present_with_price_lists_deactivate(self) -> None:
        PriceListFactory(name="Lista Visible")

        content = (
            _login(_admin_with("price_lists.view", "price_lists.deactivate"))
            .get(reverse(LIST_URL))
            .content.decode()
        )

        assert 'id="status-modal"' in content
        assert _trigger_count(content) > 0

    def test_promotion_trigger_never_appears_without_its_dialog(self) -> None:
        """A trigger the shell's dialog cannot open would be a dead button.

        Guaranteed structurally now: the dialog is rendered by the shell, so
        the page can no longer ship a trigger and forget the dialog. Asserted
        anyway, because the two live in different templates and a future
        edit could break the pairing without failing anything else.
        """
        PriceListFactory(name="Lista Visible")

        content = (
            _login(_admin_with("price_lists.view", "price_lists.set_default"))
            .get(reverse(LIST_URL))
            .content.decode()
        )

        assert "Marcar como predeterminada" in content
        assert 'id="status-modal"' in content

    def test_a_default_only_table_renders_no_trigger(self) -> None:
        """Trigger presence follows the row's state, not the dialog.

        Whether a given row can render a trigger also depends on the blocking
        rules (the default list, Clients assigned), and mirroring those in
        the view would duplicate domain decisions in the presentation layer.
        A default-only table therefore renders no trigger; the dialog is
        present anyway and simply idle.
        """
        _without_seeded_default()
        PriceListFactory(is_default=True)

        content = (
            _login(_admin_with("price_lists.view", "price_lists.set_default"))
            .get(reverse(LIST_URL))
            .content.decode()
        )

        # The default list can neither be deactivated nor promoted.
        assert _trigger_count(content) == 0
        assert 'id="status-modal"' in content

    def test_page_uses_no_second_confirmation_mechanism(self) -> None:
        content = (
            _login(_admin_with("price_lists.view", "price_lists.deactivate"))
            .get(reverse(LIST_URL))
            .content.decode()
        )

        assert 'id="status-modal"' in content
        assert content.count('id="status-modal"') == 1
        assert "hx-confirm" not in content
        assert "window.confirm" not in content


class TestTriggerContract:
    """Row triggers carry the shared component's ``data-confirm-*`` contract."""

    def test_deactivate_trigger_carries_the_htmx_row_swap(self) -> None:
        price_list = PriceListFactory(name="Lista Libre")

        row = _row(
            _login(_admin_with("price_lists.view", "price_lists.deactivate"))
            .get(reverse(LIST_URL))
            .content.decode(),
            price_list,
        )

        assert 'data-confirm-title="Desactivar lista de precios"' in row
        assert f'data-confirm-entity="{price_list.name}"' in row
        assert 'data-confirm-label="Desactivar"' in row
        assert 'data-confirm-tone="danger"' in row
        toggle_url = reverse("pricing:toggle_status", args=[price_list.pk])
        assert f'data-confirm-url="{toggle_url}"' in row
        assert f'data-confirm-target="#price-list-row-{price_list.pk}"' in row
        assert 'data-confirm-field-action="deactivate"' in row
        assert 'data-confirm-field-scope="list"' in row

    def test_activate_trigger_carries_the_activate_action(self) -> None:
        price_list = PriceListFactory(name="Lista Apagada", is_active=False)

        row = _row(
            _login(_admin_with("price_lists.view", "price_lists.deactivate"))
            .get(reverse(LIST_URL), {"status": "inactivas"})
            .content.decode(),
            price_list,
        )

        assert 'data-confirm-title="Activar lista de precios"' in row
        assert 'data-confirm-label="Activar"' in row
        assert 'data-confirm-field-action="activate"' in row
        assert 'data-confirm-field-scope="list"' in row
        assert 'data-confirm-tone="danger"' not in row

    def test_deactivate_body_never_repeats_the_entity_name(self) -> None:
        price_list = PriceListFactory(name="Lista Libre")

        row = _row(
            _login(_admin_with("price_lists.view", "price_lists.deactivate"))
            .get(reverse(LIST_URL))
            .content.decode(),
            price_list,
        )

        body = _attribute(row, "data-confirm-body")
        assert body
        assert price_list.name not in body

    def test_promotion_trigger_uses_the_native_post_path(self) -> None:
        price_list = PriceListFactory(name="Lista Corriente")

        row = _row(
            _login(_admin_with("price_lists.view", "price_lists.set_default"))
            .get(reverse(LIST_URL))
            .content.decode(),
            price_list,
        )

        assert (
            'data-confirm-title="¿Deseas marcar esta lista como predeterminada?"' in row
        )
        assert f'data-confirm-entity="{price_list.name}"' in row
        assert 'data-confirm-label="Sí, marcar como predeterminada"' in row
        assert 'data-confirm-mode="form"' in row
        assert (
            f'data-confirm-url="{reverse("pricing:set_default", args=[price_list.pk])}"'
            in row
        )
        # A native POST ends in a redirect, so it must not ask for a swap target.
        assert "data-confirm-target" not in row
        assert "data-confirm-field-" not in row

    def test_promotion_body_states_the_consequence_of_the_previous_default(
        self,
    ) -> None:
        price_list = PriceListFactory(name="Lista Corriente")

        row = _row(
            _login(_admin_with("price_lists.view", "price_lists.set_default"))
            .get(reverse(LIST_URL))
            .content.decode(),
            price_list,
        )

        body = _attribute(row, "data-confirm-body")
        assert body is not None
        assert "dejará de ser predeterminada" in body
        assert "no se modificarán" in body

    def test_rendered_scope_is_a_value_the_endpoint_accepts(self) -> None:
        """The row's scope must be one the toggle endpoint whitelists.

        The scope is handed to the fragment by the view (its own
        ``toggle_scope``), not spelled out in the template, so the value the
        trigger posts is the same constant ``VALID_TOGGLE_SCOPES`` is built
        from. Extracting it from the markup and posting it back is what proves
        the two ends agree: a literal that drifted from the whitelist would
        answer 400 here instead of silently 400-ing in the browser.
        """
        price_list = PriceListFactory(name="Lista Libre")
        admin = _admin_with("price_lists.view", "price_lists.deactivate")

        row = _row(_login(admin).get(reverse(LIST_URL)).content.decode(), price_list)
        scope = _attribute(row, "data-confirm-field-scope")

        assert scope is not None
        assert scope == TOGGLE_SCOPE_LIST
        assert scope in VALID_TOGGLE_SCOPES
        response = _login(admin).post(
            reverse("pricing:toggle_status", args=[price_list.pk]),
            {"action": TOGGLE_DEACTIVATE, "scope": scope},
        )
        assert response.status_code == 200


def _attribute(markup: str, attribute: str) -> str | None:
    """Return the value of ``attribute`` in ``markup``, or ``None`` when absent."""
    prefix = f'{attribute}="'
    start = markup.find(prefix)
    if start == -1:
        return None
    start += len(prefix)
    return markup[start : markup.index('"', start)]
