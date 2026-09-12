"""Tests for the Administrator client detail (customers:detail).

Read-only detail screen for a single Client at ``/clientes/<uuid>/``, gated
by ``customers.view`` and rendered inside the Application Shell with
``active_nav = "customers:admin_list"``. Reached from a row in the
Gestión de clientes list (ticket 01).
"""

import re
from typing import cast
from uuid import uuid4

import pytest
from django.urls import reverse

from apps.accounts.models import User
from apps.accounts.tests.factories import AdminFactory
from apps.customers.tests.factories import ClientFactory
from apps.customers.tests.test_admin_list_views import _admin_with, _login
from apps.pricing.tests.factories import PriceListFactory

pytestmark = pytest.mark.django_db

_ACTIVE_NAV_RE = re.compile(r'<main id="main-content"[^>]*\sdata-active-nav="([^"]*)"')

# Label of each optional detail row in client_detail.html, keyed by model field.
FIELD_LABELS = {
    "phone": "Número de teléfono",
    "address": "Dirección",
    "contact_info": "Información de contacto",
    "municipality": "Municipio",
    "department": "Departamento",
    "nit": "NIT",
    "code": "Código",
}


def _detail_url(pk: str) -> str:
    return reverse("customers:detail", args=[pk])


def _dd_value(content: str, label: str) -> str:
    """Return the rendered value of the detail row labelled ``label``."""
    match = re.search(
        rf'{re.escape(label)}</dt>\s*<dd class="col-span-2 text-sm text-gray-900">'
        r"(.*?)</dd>",
        content,
        re.DOTALL,
    )
    assert match is not None, f"Detail row for label {label!r} not found"
    return match.group(1)


class TestClientDetailPermissions:
    """Permission gating: customers.view controls access."""

    def test_view_permission_holder_can_reach_detail(self) -> None:
        admin = _admin_with("customers.view")
        client_obj = ClientFactory()

        response = _login(admin).get(_detail_url(client_obj.pk))

        assert response.status_code == 200

    def test_missing_customers_view_is_forbidden(self) -> None:
        admin = _admin_with("customers.create")
        client_obj = ClientFactory()

        response = _login(admin).get(_detail_url(client_obj.pk))

        assert response.status_code == 403

    def test_user_without_any_catalog_permission_is_forbidden(self) -> None:
        client_obj = ClientFactory()

        response = _login(_admin_with()).get(_detail_url(client_obj.pk))

        assert response.status_code == 403


class TestClientDetailResolution:
    """Object resolution: active/inactive 200, missing 404."""

    def test_active_client_returns_200(self) -> None:
        admin = _admin_with("customers.view")
        client_obj = ClientFactory(is_active=True)

        response = _login(admin).get(_detail_url(client_obj.pk))

        assert response.status_code == 200

    def test_inactive_client_returns_200(self) -> None:
        admin = _admin_with("customers.view")
        client_obj = ClientFactory(is_active=False)

        response = _login(admin).get(_detail_url(client_obj.pk))

        assert response.status_code == 200

    def test_nonexistent_uuid_returns_404(self) -> None:
        admin = _admin_with("customers.view")
        fake_pk = uuid4()

        response = _login(admin).get(_detail_url(fake_pk))

        assert response.status_code == 404


class TestClientDetailShell:
    """Application Shell and active_nav contract."""

    def test_renders_inside_application_shell(self) -> None:
        admin = _admin_with("customers.view")
        client_obj = ClientFactory()

        response = _login(admin).get(_detail_url(client_obj.pk))
        content = response.content.decode()

        assert 'class="shell-sidebar' in content
        assert '<main id="main-content"' in content

    def test_active_nav_is_customers_admin_list(self) -> None:
        admin = _admin_with("customers.view")
        client_obj = ClientFactory()

        response = _login(admin).get(_detail_url(client_obj.pk))
        content = response.content.decode()

        match = _ACTIVE_NAV_RE.search(content)
        assert match is not None
        assert match.group(1) == "customers:admin_list"

    def test_exactly_one_sidebar_item_highlighted(self) -> None:
        admin = cast(User, AdminFactory())
        client_obj = ClientFactory()

        response = _login(admin).get(_detail_url(client_obj.pk))
        content = response.content.decode()

        assert content.count('data-nav-name="customers:admin_list"') == 1


class TestClientDetailRendering:
    """Rendered fields and visual state."""

    def test_business_name_rendered(self) -> None:
        admin = _admin_with("customers.view")
        client_obj = ClientFactory(business_name="La Tienda Feliz")

        response = _login(admin).get(_detail_url(client_obj.pk))
        content = response.content.decode()

        assert "La Tienda Feliz" in content

    def test_owner_full_name_rendered(self) -> None:
        admin = _admin_with("customers.view")
        client_obj = ClientFactory(
            first_name="Juan",
            second_name="Carlos",
            first_last_name="Perez",
            second_last_name="Lopez",
        )

        response = _login(admin).get(_detail_url(client_obj.pk))
        content = response.content.decode()

        assert "Juan" in content
        assert "Carlos" in content
        assert "Perez" in content
        assert "Lopez" in content

    def test_code_rendered(self) -> None:
        admin = _admin_with("customers.view")
        client_obj = ClientFactory(code="CLI-001")

        response = _login(admin).get(_detail_url(client_obj.pk))
        content = response.content.decode()

        assert "CLI-001" in content

    def test_nit_rendered(self) -> None:
        admin = _admin_with("customers.view")
        client_obj = ClientFactory(nit="900123456")

        response = _login(admin).get(_detail_url(client_obj.pk))
        content = response.content.decode()

        assert "900123456" in content

    def test_phone_rendered(self) -> None:
        admin = _admin_with("customers.view")
        client_obj = ClientFactory(phone="3001234567")

        response = _login(admin).get(_detail_url(client_obj.pk))
        content = response.content.decode()

        assert "3001234567" in content

    def test_address_rendered(self) -> None:
        admin = _admin_with("customers.view")
        client_obj = ClientFactory(address="Calle 45 #12-34")

        response = _login(admin).get(_detail_url(client_obj.pk))
        content = response.content.decode()

        assert "Calle 45 #12-34" in content

    def test_municipality_rendered(self) -> None:
        admin = _admin_with("customers.view")
        client_obj = ClientFactory(municipality="Bogotá")

        response = _login(admin).get(_detail_url(client_obj.pk))
        content = response.content.decode()

        assert "Bogotá" in content

    def test_department_rendered(self) -> None:
        admin = _admin_with("customers.view")
        client_obj = ClientFactory(department="Cundinamarca")

        response = _login(admin).get(_detail_url(client_obj.pk))
        content = response.content.decode()

        assert "Cundinamarca" in content

    def test_contact_info_rendered(self) -> None:
        admin = _admin_with("customers.view")
        client_obj = ClientFactory(contact_info="WhatsApp: 3001112233")

        response = _login(admin).get(_detail_url(client_obj.pk))
        content = response.content.decode()

        assert "WhatsApp: 3001112233" in content

    def test_pricelist_name_rendered(self) -> None:
        admin = _admin_with("customers.view")
        price_list = PriceListFactory(name="Lista Mayorista")
        client_obj = ClientFactory(price_list=price_list)

        response = _login(admin).get(_detail_url(client_obj.pk))
        content = response.content.decode()

        assert "Lista Mayorista" in content

    def test_created_at_rendered(self) -> None:
        admin = _admin_with("customers.view")
        client_obj = ClientFactory()

        response = _login(admin).get(_detail_url(client_obj.pk))
        content = response.content.decode()

        assert client_obj.created_at.strftime("%d/%m/%Y") in content


class TestClientDetailStatus:
    """Visual status indicators for active/inactive clients."""

    def test_active_client_shows_activo_badge(self) -> None:
        admin = _admin_with("customers.view")
        client_obj = ClientFactory(is_active=True)

        response = _login(admin).get(_detail_url(client_obj.pk))
        content = response.content.decode()

        assert "Activo" in content
        assert "Inactivo" not in content

    def test_inactive_client_shows_inactivo_badge(self) -> None:
        admin = _admin_with("customers.view")
        client_obj = ClientFactory(is_active=False)

        response = _login(admin).get(_detail_url(client_obj.pk))
        content = response.content.decode()

        assert "Inactivo" in content


class TestClientDetailOptionalFields:
    """Optional fields show 'No especificado' when empty, never None or blank."""

    @pytest.mark.parametrize("field_name", list(FIELD_LABELS))
    def test_empty_optional_field_shows_no_especificado(self, field_name: str) -> None:
        admin = _admin_with("customers.view")
        client_obj = ClientFactory(**{field_name: ""})

        response = _login(admin).get(_detail_url(client_obj.pk))
        content = response.content.decode()

        assert ">None<" not in content
        assert _dd_value(content, FIELD_LABELS[field_name]) == "No especificado"

    def test_populated_optional_field_shows_the_value(self) -> None:
        admin = _admin_with("customers.view")
        client_obj = ClientFactory(phone="3001234567")

        response = _login(admin).get(_detail_url(client_obj.pk))
        content = response.content.decode()

        assert _dd_value(content, "Número de teléfono") == "3001234567"


class TestClientDetailActions:
    """Action buttons visibility based on permissions."""

    def test_edit_button_visible_with_customers_update(self) -> None:
        admin = _admin_with("customers.view", "customers.update")
        client_obj = ClientFactory()

        response = _login(admin).get(_detail_url(client_obj.pk))
        content = response.content.decode()

        assert "Editar" in content

    def test_edit_button_hidden_without_customers_update(self) -> None:
        admin = _admin_with("customers.view")
        client_obj = ClientFactory()

        response = _login(admin).get(_detail_url(client_obj.pk))
        content = response.content.decode()

        assert "Editar" not in content

    def test_toggle_button_visible_with_customers_delete(self) -> None:
        admin = _admin_with("customers.view", "customers.delete")
        client_obj = ClientFactory()

        response = _login(admin).get(_detail_url(client_obj.pk))
        content = response.content.decode()

        # Either "Desactivar" or "Activar" should be present
        assert "Desactivar" in content or "Activar" in content

    def test_toggle_button_hidden_without_customers_delete(self) -> None:
        admin = _admin_with("customers.view")
        client_obj = ClientFactory()

        response = _login(admin).get(_detail_url(client_obj.pk))
        content = response.content.decode()

        assert "Desactivar" not in content
        assert "Activar" not in content


class TestClientDetailNavigation:
    """Back link and list-to-detail link contract."""

    def test_back_link_points_to_admin_list(self) -> None:
        admin = _admin_with("customers.view")
        client_obj = ClientFactory()

        response = _login(admin).get(_detail_url(client_obj.pk))
        content = response.content.decode()

        admin_list_url = reverse("customers:admin_list")
        assert admin_list_url in content

    def test_detail_accessible_by_direct_url(self) -> None:
        """Detail works by navigating directly, not only from the list."""
        admin = _admin_with("customers.view")
        client_obj = ClientFactory()

        response = _login(admin).get(_detail_url(client_obj.pk))

        assert response.status_code == 200


class TestUpdatePlaceholder:
    """The "Editar" destination is a placeholder until ticket 04."""

    def test_update_placeholder_requires_view_and_update(self) -> None:
        client_obj = ClientFactory()
        url = reverse("customers:update", args=[client_obj.pk])

        no_view = _login(_admin_with("customers.update")).get(url)
        assert no_view.status_code == 403

        no_update = _login(_admin_with("customers.view")).get(url)
        assert no_update.status_code == 403

        both = _login(_admin_with("customers.view", "customers.update")).get(url)
        assert both.status_code == 200

    def test_update_placeholder_404_for_unknown_uuid(self) -> None:
        admin = _admin_with("customers.view", "customers.update")
        fake_pk = uuid4()

        response = _login(admin).get(reverse("customers:update", args=[fake_pk]))

        assert response.status_code == 404

    def test_edit_link_targets_customers_update(self) -> None:
        admin = _admin_with("customers.view", "customers.update")
        client_obj = ClientFactory()

        response = _login(admin).get(_detail_url(client_obj.pk))
        content = response.content.decode()

        assert reverse("customers:update", args=[client_obj.pk]) in content
