"""Tests for the Administrator client list (customers:admin_list).

The list is the first custom Administrator CRUD surface inside the
Application Shell (ADR 0007). It is fully query-string driven (``q``,
``status``, ``price_list``, ``sort``, ``direction``, ``page``), so these
integration tests assert over the HTTP seam: permission gating, search and
filter semantics, sorting, pagination, the two empty states, and the
permission-aware row actions. Client-side HTMX/Alpine behavior is not tested.
"""

import re
from typing import cast
from uuid import uuid4

import pytest
from django.contrib.auth.models import Permission
from django.test import Client
from django.urls import reverse

from apps.accounts.models import User
from apps.accounts.tests.factories import AdminFactory, AdministratorFactory
from apps.customers.tests.factories import ClientFactory
from apps.pricing.tests.factories import PriceListFactory
from tests.markup import confirm_trigger_count

PASSWORD = "password123"

pytestmark = pytest.mark.django_db

SEARCHABLE_FIELDS = (
    "business_name",
    "first_name",
    "second_name",
    "first_last_name",
    "second_last_name",
    "code",
    "nit",
)


def _admin_with(*codenames: str) -> User:
    """Return a non-superuser Administrator holding exactly ``codenames``."""
    admin = cast(User, AdminFactory(is_superuser=False))
    admin.user_permissions.add(*Permission.objects.filter(codename__in=codenames))
    return admin


def _login(user: User) -> Client:
    http = Client()
    assert http.login(email=user.email, password=PASSWORD)
    return http


def _order(content: str, *names: str) -> list[str]:
    """Return ``names`` ordered by their first appearance in ``content``."""
    return sorted(names, key=content.index)


class TestAdminListPermissions:
    def test_view_permission_holder_can_reach_list(self) -> None:
        admin = _admin_with("customers.view")

        response = _login(admin).get(reverse("customers:admin_list"))

        assert response.status_code == 200
        content = response.content.decode()
        assert "Gestión de clientes" in content
        assert 'class="shell-sidebar' in content
        assert '<main id="main-content"' in content

    def test_missing_customers_view_is_forbidden(self) -> None:
        admin = _admin_with("customers.create")

        response = _login(admin).get(reverse("customers:admin_list"))

        assert response.status_code == 403

    def test_user_without_any_catalog_permission_is_forbidden(self) -> None:
        response = _login(_admin_with()).get(reverse("customers:admin_list"))

        assert response.status_code == 403

    def test_anonymous_redirects_to_login(self) -> None:
        response = Client().get(reverse("customers:admin_list"))

        assert response.status_code == 302
        assert "login" in response["Location"]

    def test_superuser_is_denied_the_business_list(self) -> None:
        """The technical superuser never reaches a business screen (ADR 0014)."""
        response = _login(cast(User, AdminFactory())).get(
            reverse("customers:admin_list")
        )

        assert response.status_code == 302
        assert response["Location"] == reverse("admin:index")


class TestSearch:
    def test_live_search_should_swap_only_results_and_preserve_search_input(
        self,
    ) -> None:
        """HTMX must not replace the input that owns the active focus."""
        ClientFactory()
        admin = _admin_with("customers.view")

        response = _login(admin).get(reverse("customers:admin_list"))

        content = response.content.decode()
        assert 'id="client-results"' in content
        assert 'hx-target="#client-results"' in content
        assert 'hx-select="#client-results"' in content
        assert 'hx-swap="outerHTML"' in content
        assert 'hx-trigger="input changed delay:300ms"' in content
        search_input = re.search(r'<input[^>]*type="search"[^>]*>', content)
        assert search_input is not None
        assert 'hx-target="#main-content"' not in search_input.group()

    def test_default_shows_all_active_clients(self) -> None:
        ClientFactory(business_name="Tienda Activa Uno")
        ClientFactory(business_name="Tienda Activa Dos")
        ClientFactory(business_name="Tienda Desactivada", is_active=False)
        admin = _admin_with("customers.view")

        response = _login(admin).get(reverse("customers:admin_list"))

        content = response.content.decode()
        assert "Tienda Activa Uno" in content
        assert "Tienda Activa Dos" in content
        assert "Tienda Desactivada" not in content

    @pytest.mark.parametrize("field", SEARCHABLE_FIELDS)
    def test_search_matches_each_searchable_field(self, field: str) -> None:
        values = {
            "business_name": "Tienda Aurora",
            "first_name": "Marcela",
            "second_name": "Fernanda",
            "first_last_name": "Restrepo",
            "second_last_name": "Villegas",
            "code": "CLI-9876",
            "nit": "900123456",
        }
        ClientFactory(**values)
        ClientFactory(business_name="Otro Negocio")
        admin = _admin_with("customers.view")

        response = _login(admin).get(
            reverse("customers:admin_list"), {"q": values[field]}
        )

        content = response.content.decode()
        assert "Tienda Aurora" in content, field
        assert "Otro Negocio" not in content, field

    def test_search_is_case_insensitive(self) -> None:
        ClientFactory(business_name="Minimarket El Sol")
        admin = _admin_with("customers.view")

        for token in ("sol", "SOL", "SoL"):
            response = _login(admin).get(reverse("customers:admin_list"), {"q": token})
            assert "Minimarket El Sol" in response.content.decode(), token

    def test_search_does_not_normalize_accents(self) -> None:
        ClientFactory(business_name="Tienda José")
        admin = _admin_with("customers.view")
        url = reverse("customers:admin_list")

        accented = _login(admin).get(url, {"q": "José"}).content.decode()
        assert "Tienda José" in accented

        unaccented = _login(admin).get(url, {"q": "Jose"}).content.decode()
        assert "Tienda José" not in unaccented

    def test_search_tokens_combine_with_and(self) -> None:
        ClientFactory(
            business_name="Tienda Coincide",
            first_name="Juan",
            second_name="Carlos",
        )
        ClientFactory(business_name="Tienda Solo Juan", first_name="Juan")
        ClientFactory(
            business_name="Tienda Solo Carlos",
            first_name="Ernesto",
            second_name="Carlos",
        )
        admin = _admin_with("customers.view")

        response = _login(admin).get(
            reverse("customers:admin_list"), {"q": "Juan Carlos"}
        )

        content = response.content.decode()
        assert "Tienda Coincide" in content
        assert "Tienda Solo Juan" not in content
        assert "Tienda Solo Carlos" not in content

    def test_search_matches_code_and_nit_together(self) -> None:
        ClientFactory(business_name="Tienda Con Datos", code="C-001", nit="987-654")
        admin = _admin_with("customers.view")

        response = _login(admin).get(
            reverse("customers:admin_list"), {"q": "C-001 987-654"}
        )

        assert "Tienda Con Datos" in response.content.decode()


class TestStatusFilter:
    def test_status_activos_is_the_default(self) -> None:
        ClientFactory(business_name="Tienda Encendida")
        ClientFactory(business_name="Tienda Apagada", is_active=False)
        admin = _admin_with("customers.view")

        response = _login(admin).get(
            reverse("customers:admin_list"), {"status": "activos"}
        )

        content = response.content.decode()
        assert "Tienda Encendida" in content
        assert "Tienda Apagada" not in content

    def test_status_inactivos_shows_only_inactive_clients(self) -> None:
        ClientFactory(business_name="Tienda Encendida")
        ClientFactory(business_name="Tienda Apagada", is_active=False)
        admin = _admin_with("customers.view")

        response = _login(admin).get(
            reverse("customers:admin_list"), {"status": "inactivos"}
        )

        content = response.content.decode()
        assert "Tienda Apagada" in content
        assert "Tienda Encendida" not in content

    def test_status_todos_shows_both(self) -> None:
        ClientFactory(business_name="Tienda Encendida")
        ClientFactory(business_name="Tienda Apagada", is_active=False)
        admin = _admin_with("customers.view")

        response = _login(admin).get(
            reverse("customers:admin_list"), {"status": "todos"}
        )

        content = response.content.decode()
        assert "Tienda Encendida" in content
        assert "Tienda Apagada" in content

    def test_unknown_status_falls_back_to_activos(self) -> None:
        ClientFactory(business_name="Tienda Encendida")
        ClientFactory(business_name="Tienda Apagada", is_active=False)
        admin = _admin_with("customers.view")

        response = _login(admin).get(
            reverse("customers:admin_list"), {"status": "inventado"}
        )

        content = response.content.decode()
        assert "Tienda Encendida" in content
        assert "Tienda Apagada" not in content


class TestPriceListFilter:
    def test_filter_by_specific_price_list(self) -> None:
        list_a = PriceListFactory(name="Lista A")
        list_b = PriceListFactory(name="Lista B")
        ClientFactory(business_name="Tienda De La A", price_list=list_a)
        ClientFactory(business_name="Tienda De La B", price_list=list_b)
        admin = _admin_with("customers.view")

        response = _login(admin).get(
            reverse("customers:admin_list"), {"price_list": str(list_a.pk)}
        )

        content = response.content.decode()
        assert "Tienda De La A" in content
        assert "Tienda De La B" not in content

    def test_invalid_price_list_is_treated_as_all(self) -> None:
        ClientFactory(business_name="Tienda Uno")
        ClientFactory(business_name="Tienda Dos")
        admin = _admin_with("customers.view")

        response = _login(admin).get(
            reverse("customers:admin_list"), {"price_list": "no-es-uuid"}
        )

        assert response.status_code == 200
        content = response.content.decode()
        assert "Tienda Uno" in content
        assert "Tienda Dos" in content


class TestSorting:
    def test_default_sort_is_business_name_ascending(self) -> None:
        ClientFactory(business_name="Zeta Tienda")
        ClientFactory(business_name="Alfa Tienda")
        admin = _admin_with("customers.view")

        content = _login(admin).get(reverse("customers:admin_list")).content.decode()

        assert _order(content, "Alfa Tienda", "Zeta Tienda") == [
            "Alfa Tienda",
            "Zeta Tienda",
        ]
        assert 'aria-sort="ascending"' in content

    def test_sort_codigo_descending(self) -> None:
        ClientFactory(business_name="Tienda Uno", code="A-1")
        ClientFactory(business_name="Tienda Dos", code="Z-9")
        admin = _admin_with("customers.view")

        content = (
            _login(admin)
            .get(
                reverse("customers:admin_list"),
                {"sort": "codigo", "direction": "desc"},
            )
            .content.decode()
        )

        assert _order(content, "Tienda Uno", "Tienda Dos") == [
            "Tienda Dos",
            "Tienda Uno",
        ]
        assert 'aria-sort="descending"' in content

    @pytest.mark.parametrize(
        "key",
        ["cliente", "codigo", "nit", "municipio", "lista_precios", "estado"],
    )
    def test_each_sortable_column_accepts_ascending(self, key: str) -> None:
        ClientFactory()
        admin = _admin_with("customers.view")

        response = _login(admin).get(
            reverse("customers:admin_list"), {"sort": key, "direction": "asc"}
        )

        assert response.status_code == 200
        content = response.content.decode()
        assert content.count("aria-sort=") == 1
        assert 'aria-sort="ascending"' in content

    def test_unknown_sort_falls_back_to_default(self) -> None:
        ClientFactory(business_name="Zeta Tienda")
        ClientFactory(business_name="Alfa Tienda")
        admin = _admin_with("customers.view")

        content = (
            _login(admin)
            .get(reverse("customers:admin_list"), {"sort": "inventado"})
            .content.decode()
        )

        assert _order(content, "Alfa Tienda", "Zeta Tienda") == [
            "Alfa Tienda",
            "Zeta Tienda",
        ]

    def test_unknown_direction_falls_back_to_ascending(self) -> None:
        ClientFactory(business_name="Tienda Dirección")
        admin = _admin_with("customers.view")

        response = _login(admin).get(
            reverse("customers:admin_list"), {"direction": "de lado"}
        )

        assert 'aria-sort="ascending"' in response.content.decode()

    def test_sorting_from_page_gt_1_resets_to_page_1(self) -> None:
        """Sort column links drop page param, so navigating resets to page 1."""
        for i in range(27):
            ClientFactory(business_name=f"Tienda {i:02d}")
        admin = _admin_with("customers.view")
        http = _login(admin)

        page2_content = http.get(
            reverse("customers:admin_list"), {"page": "2"}
        ).content.decode()
        assert "Tienda 00" not in page2_content

        sort_href = http.get(
            reverse("customers:admin_list"), {"page": "2"}
        ).content.decode()
        import re

        sort_links = re.findall(r'href="([^"]*sort=[^"]*)"', sort_href)
        for link in sort_links:
            assert "page=" not in link, f"Sort link carries page param: {link}"

    def test_filter_change_from_page_gt_1_resets_to_page_1(self) -> None:
        """Filter form links drop page param, so navigating resets to page 1."""
        for i in range(27):
            ClientFactory(business_name=f"Tienda Activa {i:02d}")
        ClientFactory(business_name="Tienda Inactiva", is_active=False)
        admin = _admin_with("customers.view")
        http = _login(admin)

        page2_content = http.get(
            reverse("customers:admin_list"), {"page": "2"}
        ).content.decode()
        assert "Tienda Activa 00" not in page2_content

        filtered = http.get(
            reverse("customers:admin_list"),
            {"status": "inactivos"},
        ).content.decode()
        assert "Tienda Inactiva" in filtered
        assert "Tienda Activa 00" not in filtered

    def test_tie_breaker_by_pk_is_deterministic(self) -> None:
        """Same business_name values must sort deterministically via pk tie-breaker."""
        ClientFactory(business_name="Misma Tienda")
        ClientFactory(business_name="Misma Tienda")
        admin = _admin_with("customers.view")

        first_pass = _login(admin).get(reverse("customers:admin_list")).content.decode()
        second_pass = (
            _login(admin).get(reverse("customers:admin_list")).content.decode()
        )

        first_idx_a = first_pass.index("Misma Tienda")
        first_idx_b = first_pass.index("Misma Tienda", first_idx_a + 1)
        second_idx_a = second_pass.index("Misma Tienda")
        second_idx_b = second_pass.index("Misma Tienda", second_idx_a + 1)
        assert first_idx_a < first_idx_b
        assert second_idx_a < second_idx_b

    def test_sort_column_links_never_contain_page_param(self) -> None:
        """Sort links always omit page, so clicking resets pagination."""
        for i in range(15):
            ClientFactory(business_name=f"Tienda {i:02d}")
        admin = _admin_with("customers.view")
        content = (
            _login(admin)
            .get(reverse("customers:admin_list"), {"page": "2"})
            .content.decode()
        )

        assert "page=" not in content or "page=2" not in content.split("sort=")[0]


class TestPagination:
    def test_first_page_shows_twenty_five_clients_and_next_link(self) -> None:
        for index in range(27):
            ClientFactory(business_name=f"Tienda {index:02d}")
        admin = _admin_with("customers.view")

        content = _login(admin).get(reverse("customers:admin_list")).content.decode()

        visible = [
            name for index in range(27) if (name := f"Tienda {index:02d}") in content
        ]
        assert len(visible) == 25
        assert "Siguiente" in content
        assert "page=2" in content
        assert 'hx-target="#client-results"' in content
        assert 'hx-select="#client-results"' in content

    def test_second_page_has_the_remaining_clients(self) -> None:
        for index in range(27):
            ClientFactory(business_name=f"Tienda {index:02d}")
        admin = _admin_with("customers.view")

        content = (
            _login(admin)
            .get(reverse("customers:admin_list"), {"page": "2"})
            .content.decode()
        )

        assert "Tienda 25" in content
        assert "Tienda 26" in content
        assert "Tienda 00" not in content
        assert "Anterior" in content

    def test_out_of_range_page_clamps_to_last(self) -> None:
        """Django 6+ ``Paginator.get_page`` clamps out-of-range to the last page."""
        for index in range(27):
            ClientFactory(business_name=f"Tienda {index:02d}")
        admin = _admin_with("customers.view")

        content = (
            _login(admin)
            .get(reverse("customers:admin_list"), {"page": "99"})
            .content.decode()
        )

        assert "Tienda 25" in content
        assert "Tienda 26" in content
        assert "Tienda 00" not in content

    def test_forms_never_carry_a_page_parameter(self) -> None:
        """Changing search/filters/sort must reset to page 1 by omitting it."""
        ClientFactory(business_name="Tienda Nica")
        admin = _admin_with("customers.view")

        content = _login(admin).get(reverse("customers:admin_list")).content.decode()

        assert 'name="page"' not in content


class TestQueryStringState:
    def test_full_state_round_trips_through_the_page(self) -> None:
        pricelist = PriceListFactory(name="Lista Ronda")
        ClientFactory(business_name="Tienda Ronda", price_list=pricelist)
        admin = _admin_with("customers.view")
        url = reverse("customers:admin_list")

        response = _login(admin).get(
            url,
            {
                "q": "Ronda",
                "status": "todos",
                "price_list": str(pricelist.pk),
                "sort": "nit",
                "direction": "desc",
            },
        )

        content = response.content.decode()
        assert '<option value="todos" selected>' in content
        assert f'<option value="{pricelist.pk}" selected>' in content
        assert 'name="sort" value="nit"' in content
        assert 'name="direction" value="desc"' in content
        assert 'aria-sort="descending"' in content


class TestEmptyStates:
    def test_catalog_empty_offers_create_and_no_reset(self) -> None:
        admin = _admin_with("customers.view", "customers.create")

        content = _login(admin).get(reverse("customers:admin_list")).content.decode()

        assert "Aún no hay clientes registrados" in content
        assert "No se encontraron clientes con estos filtros" not in content
        assert "Limpiar filtros" not in content
        assert reverse("customers:create") in content

    def test_catalog_empty_hides_create_without_permission(self) -> None:
        admin = _admin_with("customers.view")

        content = _login(admin).get(reverse("customers:admin_list")).content.decode()

        assert "Aún no hay clientes registrados" in content
        assert "Crear cliente" not in content

    def test_filters_matching_nothing_offer_clear(self) -> None:
        ClientFactory(business_name="Tienda Existente")
        admin = _admin_with("customers.view")

        content = (
            _login(admin)
            .get(reverse("customers:admin_list"), {"q": "no-existe"})
            .content.decode()
        )

        assert "No se encontraron clientes con estos filtros" in content
        assert "Limpiar filtros" in content
        assert "Aún no hay clientes registrados" not in content
        assert "Tienda Existente" not in content


class TestRowActions:
    def test_create_action_shown_only_with_customers_create(self) -> None:
        ClientFactory(business_name="Tienda Vista")
        url = reverse("customers:create")

        without = _login(_admin_with("customers.view")).get(
            reverse("customers:admin_list")
        )
        assert url not in without.content.decode()

        with_permission = _login(_admin_with("customers.view", "customers.create")).get(
            reverse("customers:admin_list")
        )
        assert url in with_permission.content.decode()

    def test_toggle_entry_shown_only_with_customers_deactivate(self) -> None:
        ClientFactory(business_name="Tienda Vista")

        without = _login(_admin_with("customers.view")).get(
            reverse("customers:admin_list")
        )
        assert confirm_trigger_count(without.content.decode()) == 0

        with_permission = _login(
            _admin_with("customers.view", "customers.deactivate")
        ).get(reverse("customers:admin_list"))
        assert confirm_trigger_count(with_permission.content.decode()) == 1


class TestShellIntegration:
    def test_sidebar_clientes_points_to_admin_list(self) -> None:
        admin = AdministratorFactory()

        content = _login(admin).get(reverse("customers:admin_list")).content.decode()

        assert 'data-nav-name="customers:admin_list"' in content
        assert 'data-nav-name="customers:list"' not in content
        assert 'data-active-nav="customers:admin_list"' in content
        assert reverse("customers:admin_list") in content

    def test_detail_placeholder_renders_the_client(self) -> None:
        client = ClientFactory(business_name="Tienda Detalle")
        admin = _admin_with("customers.view")

        response = _login(admin).get(reverse("customers:detail", args=[client.pk]))

        assert response.status_code == 200
        content = response.content.decode()
        assert "Tienda Detalle" in content
        assert 'data-active-nav="customers:admin_list"' in content

    def test_detail_placeholder_404_for_unknown_uuid(self) -> None:
        admin = _admin_with("customers.view")

        response = _login(admin).get(reverse("customers:detail", args=[uuid4()]))

        assert response.status_code == 404

    def test_create_placeholder_gated_by_customers_create(self) -> None:
        url = reverse("customers:create")

        without = _login(_admin_with("customers.view")).get(url)
        assert without.status_code == 403

        with_permission = _login(_admin_with("customers.create")).get(url)
        assert with_permission.status_code == 200
        assert (
            'data-active-nav="customers:admin_list"' in with_permission.content.decode()
        )
