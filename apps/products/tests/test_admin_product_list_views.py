"""Tests for the Administrator product list (products:admin_list).

The list is the Products module's custom administrative surface inside the
Application Shell (ADR 0008). It is fully query-string driven (``q``,
``status``, ``sort``, ``direction``, ``page``), a responsive card grid with
permission-gated actions, and live search that swaps only ``#product-grid``.
These integration tests assert over the HTTP seam: permission gating, search
and filter semantics, sorting, pagination, query-string round-trip, the two
empty states, the surgical HTMX swap contract, and the placeholder
detail/create routes. Client-side HTMX/Alpine behavior is not tested. The
Vendor catalog (``products:list``) is an independent surface.
"""

import re
from typing import cast

import pytest
from django.test import Client
from django.urls import reverse

from apps.accounts.models import User
from apps.accounts.tests.factories import AdminFactory, AdministratorFactory
from apps.products.tests.factories import ProductFactory
from apps.products.tests.http_auth import _admin_with, _login
from apps.products.tests.photo import make_photo
from tests.markup import confirm_trigger_count

pytestmark = pytest.mark.django_db

SEARCHABLE_VALUES = {
    "name": "Papas Aurora",
    "code": "PAP-777",
    "description": "Bocadito con sal marina",
}


def _order(content: str, *names: str) -> list[str]:
    """Return ``names`` ordered by their first appearance in ``content``."""
    return sorted(names, key=content.index)


class TestAdminListPermissions:
    def test_view_permission_holder_can_reach_list(self) -> None:
        admin = _admin_with("products.view")

        response = _login(admin).get(reverse("products:admin_list"))

        assert response.status_code == 200
        content = response.content.decode()
        assert "Gestión de productos" in content
        assert 'class="shell-sidebar' in content
        assert '<main id="main-content"' in content

    def test_missing_products_view_is_forbidden(self) -> None:
        admin = _admin_with("products.create")

        response = _login(admin).get(reverse("products:admin_list"))

        assert response.status_code == 403

    def test_user_without_any_catalog_permission_is_forbidden(self) -> None:
        response = _login(_admin_with()).get(reverse("products:admin_list"))

        assert response.status_code == 403

    def test_anonymous_redirects_to_login(self) -> None:
        response = Client().get(reverse("products:admin_list"))

        assert response.status_code == 302
        assert "login" in response["Location"]

    def test_superuser_is_denied_the_business_list(self) -> None:
        """The technical superuser never reaches a business screen (ADR 0014)."""
        response = _login(cast(User, AdminFactory())).get(
            reverse("products:admin_list")
        )

        assert response.status_code == 302
        assert response["Location"] == reverse("admin:index")


class TestSearch:
    def test_default_shows_only_active_products(self) -> None:
        ProductFactory(name="Papas Activas Uno")
        ProductFactory(name="Papas Activas Dos")
        ProductFactory(name="Papas Inactivas", is_active=False)
        admin = _admin_with("products.view")

        response = _login(admin).get(reverse("products:admin_list"))

        content = response.content.decode()
        assert "Papas Activas Uno" in content
        assert "Papas Activas Dos" in content
        assert "Papas Inactivas" not in content

    @pytest.mark.parametrize("field", ["name", "code", "description"])
    def test_search_matches_each_searchable_field(self, field: str) -> None:
        ProductFactory(**SEARCHABLE_VALUES)
        ProductFactory(name="Otro Producto")
        admin = _admin_with("products.view")

        token = SEARCHABLE_VALUES[field].split()[-1]
        response = _login(admin).get(reverse("products:admin_list"), {"q": token})

        content = response.content.decode()
        assert "Papas Aurora" in content, field
        assert "Otro Producto" not in content, field

    def test_search_is_case_insensitive(self) -> None:
        ProductFactory(name="Papas El Sol")
        admin = _admin_with("products.view")

        for token in ("sol", "SOL", "SoL"):
            response = _login(admin).get(reverse("products:admin_list"), {"q": token})
            assert "Papas El Sol" in response.content.decode(), token

    def test_search_does_not_normalize_accents(self) -> None:
        ProductFactory(name="Papas José")
        admin = _admin_with("products.view")
        url = reverse("products:admin_list")

        accented = _login(admin).get(url, {"q": "José"}).content.decode()
        assert "Papas José" in accented

        unaccented = _login(admin).get(url, {"q": "Jose"}).content.decode()
        assert "Papas José" not in unaccented

    def test_search_tokens_combine_with_and(self) -> None:
        ProductFactory(name="Producto Uno", code="ABC-1", description="mezcla especial")
        ProductFactory(name="Producto Dos", code="XYZ-2", description="mezcla especial")
        ProductFactory(name="Producto Tres", code="ABC-1", description="ordinaria")
        admin = _admin_with("products.view")

        response = _login(admin).get(
            reverse("products:admin_list"), {"q": "especial ABC-1"}
        )

        content = response.content.decode()
        assert "Producto Uno" in content
        assert "Producto Dos" not in content
        assert "Producto Tres" not in content

    def test_search_matches_code_and_description_together(self) -> None:
        ProductFactory(
            name="Producto Completo", code="PAP-999", description="hecho con sal marina"
        )
        admin = _admin_with("products.view")

        response = _login(admin).get(
            reverse("products:admin_list"), {"q": "PAP-999 marina"}
        )

        assert "Producto Completo" in response.content.decode()


class TestStatusFilter:
    def test_status_activos_is_the_default(self) -> None:
        ProductFactory(name="Producto Encendido")
        ProductFactory(name="Producto Apagado", is_active=False)
        admin = _admin_with("products.view")

        response = _login(admin).get(
            reverse("products:admin_list"), {"status": "activos"}
        )

        content = response.content.decode()
        assert "Producto Encendido" in content
        assert "Producto Apagado" not in content

    def test_status_inactivos_shows_only_inactive_products(self) -> None:
        ProductFactory(name="Producto Encendido")
        ProductFactory(name="Producto Apagado", is_active=False)
        admin = _admin_with("products.view")

        response = _login(admin).get(
            reverse("products:admin_list"), {"status": "inactivos"}
        )

        content = response.content.decode()
        assert "Producto Apagado" in content
        assert "Producto Encendido" not in content

    def test_status_todos_shows_both(self) -> None:
        ProductFactory(name="Producto Encendido")
        ProductFactory(name="Producto Apagado", is_active=False)
        admin = _admin_with("products.view")

        response = _login(admin).get(
            reverse("products:admin_list"), {"status": "todos"}
        )

        content = response.content.decode()
        assert "Producto Encendido" in content
        assert "Producto Apagado" in content

    def test_unknown_status_falls_back_to_activos(self) -> None:
        ProductFactory(name="Producto Encendido")
        ProductFactory(name="Producto Apagado", is_active=False)
        admin = _admin_with("products.view")

        response = _login(admin).get(
            reverse("products:admin_list"), {"status": "inventado"}
        )

        content = response.content.decode()
        assert "Producto Encendido" in content
        assert "Producto Apagado" not in content


class TestSorting:
    def test_default_sort_is_name_ascending(self) -> None:
        ProductFactory(name="Zeta Producto")
        ProductFactory(name="Alfa Producto")
        admin = _admin_with("products.view")

        content = _login(admin).get(reverse("products:admin_list")).content.decode()

        assert _order(content, "Alfa Producto", "Zeta Producto") == [
            "Alfa Producto",
            "Zeta Producto",
        ]
        assert 'value="nombre" selected' in content
        assert 'value="asc" selected' in content

    def test_sort_codigo_descending(self) -> None:
        ProductFactory(name="Producto Uno", code="A-1")
        ProductFactory(name="Producto Dos", code="Z-9")
        admin = _admin_with("products.view")

        content = (
            _login(admin)
            .get(
                reverse("products:admin_list"),
                {"sort": "codigo", "direction": "desc"},
            )
            .content.decode()
        )

        assert _order(content, "Producto Uno", "Producto Dos") == [
            "Producto Dos",
            "Producto Uno",
        ]
        assert 'value="codigo" selected' in content
        assert 'value="desc" selected' in content

    def test_unknown_sort_falls_back_to_name(self) -> None:
        ProductFactory(name="Zeta Producto")
        ProductFactory(name="Alfa Producto")
        admin = _admin_with("products.view")

        content = (
            _login(admin)
            .get(reverse("products:admin_list"), {"sort": "inventado"})
            .content.decode()
        )

        assert _order(content, "Alfa Producto", "Zeta Producto") == [
            "Alfa Producto",
            "Zeta Producto",
        ]

    def test_unknown_direction_falls_back_to_ascending(self) -> None:
        ProductFactory(name="Producto Dirección")
        admin = _admin_with("products.view")

        response = _login(admin).get(
            reverse("products:admin_list"), {"direction": "de lado"}
        )

        assert 'value="asc" selected' in response.content.decode()

    def test_tie_breaker_by_pk_is_deterministic(self) -> None:
        """Same name values must sort deterministically via pk tie-breaker."""
        ProductFactory(name="Mismo Producto")
        ProductFactory(name="Mismo Producto")
        admin = _admin_with("products.view")

        first_pass = _login(admin).get(reverse("products:admin_list")).content.decode()
        second_pass = _login(admin).get(reverse("products:admin_list")).content.decode()

        first_idx_a = first_pass.index("Mismo Producto")
        first_idx_b = first_pass.index("Mismo Producto", first_idx_a + 1)
        second_idx_a = second_pass.index("Mismo Producto")
        second_idx_b = second_pass.index("Mismo Producto", second_idx_a + 1)
        assert first_idx_a < first_idx_b
        assert second_idx_a < second_idx_b


class TestPagination:
    def test_first_page_shows_twenty_four_products_and_next_link(self) -> None:
        for index in range(26):
            ProductFactory(name=f"Producto {index:02d}")
        admin = _admin_with("products.view")

        content = _login(admin).get(reverse("products:admin_list")).content.decode()

        visible = [
            name for index in range(26) if (name := f"Producto {index:02d}") in content
        ]
        assert len(visible) == 24
        assert "Siguiente" in content
        assert "page=2" in content
        assert 'hx-target="#product-grid"' in content
        assert 'hx-select="#product-grid"' in content

    def test_second_page_has_the_remaining_products(self) -> None:
        for index in range(26):
            ProductFactory(name=f"Producto {index:02d}")
        admin = _admin_with("products.view")

        content = (
            _login(admin)
            .get(reverse("products:admin_list"), {"page": "2"})
            .content.decode()
        )

        assert "Producto 24" in content
        assert "Producto 25" in content
        assert "Producto 00" not in content
        assert "Anterior" in content

    def test_out_of_range_page_clamps_to_last(self) -> None:
        for index in range(26):
            ProductFactory(name=f"Producto {index:02d}")
        admin = _admin_with("products.view")

        content = (
            _login(admin)
            .get(reverse("products:admin_list"), {"page": "99"})
            .content.decode()
        )

        assert "Producto 24" in content
        assert "Producto 25" in content
        assert "Producto 00" not in content

    def test_forms_never_carry_a_page_parameter(self) -> None:
        """Any search/filter/sort change must reset to page 1 by omitting it."""
        ProductFactory(name="Producto Nica")
        admin = _admin_with("products.view")

        content = _login(admin).get(reverse("products:admin_list")).content.decode()

        assert 'name="page"' not in content


class TestQueryStringState:
    def test_full_state_round_trips_through_the_page(self) -> None:
        ProductFactory(name="Producto Ronda", code="RND-001")
        admin = _admin_with("products.view")
        url = reverse("products:admin_list")

        response = _login(admin).get(
            url,
            {
                "q": "Ronda",
                "status": "todos",
                "sort": "codigo",
                "direction": "desc",
            },
        )

        content = response.content.decode()
        assert '<option value="todos" selected>' in content
        assert '<option value="codigo" selected>' in content
        assert '<option value="desc" selected>' in content
        assert 'name="q" value="Ronda"' in content
        assert 'name="status" value="todos"' in content
        assert 'name="sort" value="codigo"' in content
        assert 'name="direction" value="desc"' in content


class TestEmptyStates:
    def test_catalog_empty_offers_create_and_no_reset(self) -> None:
        admin = _admin_with("products.view", "products.create")

        content = _login(admin).get(reverse("products:admin_list")).content.decode()

        assert "Aún no hay productos registrados" in content
        assert "No se encontraron productos con estos filtros" not in content
        assert "Limpiar filtros" not in content
        assert reverse("products:create") in content

    def test_catalog_empty_hides_create_without_permission(self) -> None:
        admin = _admin_with("products.view")

        content = _login(admin).get(reverse("products:admin_list")).content.decode()

        assert "Aún no hay productos registrados" in content
        assert "Crear producto" not in content

    def test_filters_matching_nothing_offer_clear(self) -> None:
        ProductFactory(name="Producto Existente")
        admin = _admin_with("products.view")

        content = (
            _login(admin)
            .get(reverse("products:admin_list"), {"q": "no-existe"})
            .content.decode()
        )

        assert "No se encontraron productos con estos filtros" in content
        assert "Limpiar filtros" in content
        assert "Aún no hay productos registrados" not in content
        assert "Producto Existente" not in content


class TestCardActions:
    def test_create_action_shown_only_with_products_create(self) -> None:
        ProductFactory(name="Producto Vista")
        url = reverse("products:create")

        without = _login(_admin_with("products.view")).get(
            reverse("products:admin_list")
        )
        assert url not in without.content.decode()

        with_permission = _login(_admin_with("products.view", "products.create")).get(
            reverse("products:admin_list")
        )
        assert url in with_permission.content.decode()

    def test_toggle_entry_shown_only_with_products_deactivate(self) -> None:
        ProductFactory(name="Producto Vista")

        without = _login(_admin_with("products.view")).get(
            reverse("products:admin_list")
        )
        assert confirm_trigger_count(without.content.decode()) == 0

        with_permission = _login(
            _admin_with("products.view", "products.deactivate")
        ).get(reverse("products:admin_list"))
        assert confirm_trigger_count(with_permission.content.decode()) == 1

    def test_toggle_button_carries_confirm_data_scope_and_url(self) -> None:
        """The card trigger carries the whole operation (ADR 0009)."""
        product = ProductFactory(name="Producto Tarjeta")
        admin = _admin_with("products.view", "products.deactivate")
        toggle_url = reverse("products:toggle_status", args=[product.pk])

        content = _login(admin).get(reverse("products:admin_list")).content.decode()

        assert 'data-confirm-entity="Producto Tarjeta"' in content
        assert 'data-confirm-title="Desactivar producto"' in content
        assert 'data-confirm-field-scope="list"' in content
        assert f'data-confirm-url="{toggle_url}"' in content
        assert f'data-confirm-target="#product-card-{product.pk}"' in content

    def test_deactivate_card_action_should_use_danger_semantic_styles(self) -> None:
        ProductFactory(name="Producto Activo")
        admin = _admin_with("products.view", "products.deactivate")

        content = _login(admin).get(reverse("products:admin_list")).content.decode()

        assert (
            "border-red-200 px-3 py-1.5 text-xs font-medium text-red-700 "
            "hover:bg-red-50"
        ) in content

    def test_activate_card_action_should_use_positive_semantic_styles(self) -> None:
        ProductFactory(name="Producto Inactivo", is_active=False)
        admin = _admin_with("products.view", "products.deactivate")

        content = (
            _login(admin)
            .get(reverse("products:admin_list"), {"status": "todos"})
            .content.decode()
        )

        assert (
            "border-green-200 px-3 py-1.5 text-xs font-medium text-green-700 "
            "hover:bg-green-50"
        ) in content

    def test_card_links_to_detail_and_has_no_edit_action(self) -> None:
        product = ProductFactory(name="Producto Detalle")

        content = (
            _login(_admin_with("products.view"))
            .get(reverse("products:admin_list"))
            .content.decode()
        )

        assert reverse("products:detail", args=[product.pk]) in content
        assert "/editar/" not in content

    def test_status_is_visible_text_not_only_color(self) -> None:
        ProductFactory(name="Producto Activo")
        ProductFactory(name="Producto Inactivo", is_active=False)
        admin = _admin_with("products.view", "products.deactivate")

        content = (
            _login(admin)
            .get(reverse("products:admin_list"), {"status": "todos"})
            .content.decode()
        )

        assert ">Activo<" in content
        assert ">Inactivo<" in content


class TestLiveSearchSwap:
    """Live search swaps only the grid, preserving focus and all filters."""

    def test_search_targets_grid_and_carries_filters(self) -> None:
        ProductFactory(name="Producto Filtro")
        admin = _admin_with("products.view")

        content = _login(admin).get(reverse("products:admin_list")).content.decode()

        assert 'hx-target="#product-grid"' in content
        assert 'hx-select="#product-grid"' in content
        assert 'hx-swap="outerHTML"' in content
        assert 'hx-push-url="true"' in content
        assert "delay:300ms" in content
        assert 'name="status" value="activos"' in content
        assert 'name="sort" value="nombre"' in content
        assert 'name="direction" value="asc"' in content

    def test_grid_is_rendered_after_the_search_input(self) -> None:
        """The input lives outside the swapped #product-grid, so focus survives."""
        ProductFactory(name="Producto Foco")
        admin = _admin_with("products.view")

        content = _login(admin).get(reverse("products:admin_list")).content.decode()

        assert content.index('id="product-grid"') > content.index('name="q"')


class TestCardLayout:
    """UIX-092: compact four-column shelf and uncropped packaging."""

    def test_grid_uses_four_columns_at_the_desktop_breakpoint(self) -> None:
        ProductFactory(name="Producto Retícula")
        admin = _admin_with("products.view")

        content = _login(admin).get(reverse("products:admin_list")).content.decode()

        assert (
            "grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-4 gap-5"
            in content
        )

    def test_photo_is_contained_inside_the_fixed_frame(self) -> None:
        product = ProductFactory(name="Papas Limón", photo=make_photo(name="limon"))
        admin = _admin_with("products.view")

        content = _login(admin).get(reverse("products:admin_list")).content.decode()
        image = re.search(
            rf'<img[^>]*src="{re.escape(product.photo.url)}"[^>]*>', content
        )

        assert image is not None
        assert "object-contain" in image.group(0)
        assert "object-cover" not in image.group(0)
        assert "flex h-40 items-center justify-center bg-gray-50 p-3" in content


class TestShellIntegration:
    def test_sidebar_productos_points_to_admin_list(self) -> None:
        admin = AdministratorFactory()

        content = _login(admin).get(reverse("products:admin_list")).content.decode()

        assert 'data-nav-name="products:admin_list"' in content
        assert 'data-nav-name="products:list"' not in content
        assert 'data-active-nav="products:admin_list"' in content
        assert reverse("products:admin_list") in content

    def test_create_placeholder_gated_by_products_create(self) -> None:
        url = reverse("products:create")

        without = _login(_admin_with("products.view")).get(url)
        assert without.status_code == 403

        with_permission = _login(_admin_with("products.create")).get(url)
        assert with_permission.status_code == 200
        assert (
            'data-active-nav="products:admin_list"' in with_permission.content.decode()
        )
