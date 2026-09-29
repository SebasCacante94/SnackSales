"""Tests for the Administrator client update screen (customers:update).

The "Editar cliente" flow at ``/clientes/<uuid>/editar/``, gated by
``customers.update`` and rendered inside the Application Shell with
``active_nav = "customers:admin_list"``. The form preloads the Client's
current values, never exposes ``is_active``, persists display fields through
``update_client`` (granular CLIENT_UPDATED per changed field) and routes a
changed PriceList through ``assign_client_pricelist`` (CLIENT_PRICELIST_CHANGED,
active-target rule) in the same transaction. Domain rejection re-renders the
same page preserving submitted data - never a bare error or a 500.
"""

from typing import cast
from uuid import uuid4

import pytest
from django.test import Client as DjangoTestClient
from django.urls import reverse

from apps.accounts.models import User
from apps.accounts.tests.factories import AdminFactory
from apps.audit.models import AuditLog
from apps.customers.exceptions import NIT_INVALID_MESSAGE, PHONE_INVALID_MESSAGE
from apps.customers.models import Client
from apps.customers.tests.factories import ClientFactory
from apps.customers.tests.test_admin_list_views import _admin_with, _login
from apps.customers.tests.test_client_create_views import (
    _ACTIVE_NAV_RE,
    NAME_ERROR_MESSAGE,
    REQUIRED_NAME_FIELDS,
)
from apps.pricing.tests.factories import PriceListFactory

pytestmark = pytest.mark.django_db

EDITABLE_FIELDS = (
    "business_name",
    "first_name",
    "second_name",
    "first_last_name",
    "second_last_name",
    "code",
    "phone",
    "address",
    "municipality",
    "department",
    "contact_info",
    "nit",
    "price_list",
)

INACTIVE_PRICE_LIST_ERROR = "está inactiva y no puede asignarse a un cliente."


def _update_url(pk: object) -> str:
    return reverse("customers:update", args=[pk])


def _detail_url(pk: object) -> str:
    return reverse("customers:detail", args=[pk])


def _update_data(client: Client, **overrides: str) -> dict[str, str]:
    """Return valid update POST data mirroring the Client, overridable."""
    data = {name: str(getattr(client, name)) for name in EDITABLE_FIELDS}
    data["price_list"] = str(client.price_list.pk)
    data.update(overrides)
    return data


def _updated_rows(client: Client) -> list[AuditLog]:
    """Return the CLIENT_UPDATED audit rows for ``client``, ordered by field."""
    return list(
        AuditLog.objects.filter(
            action=AuditLog.Action.CLIENT_UPDATED,
            entity_type="customers.client",
            entity_id=client.pk,
        ).order_by("field")
    )


class TestUpdatePermissions:
    """Access is gated by the ``customers.update`` catalog permission."""

    def test_update_permission_holder_can_reach_edit_form(self) -> None:
        admin = _admin_with("customers.update")
        client_obj = ClientFactory()

        response = _login(admin).get(_update_url(client_obj.pk))

        assert response.status_code == 200

    def test_get_without_customers_update_is_forbidden(self) -> None:
        admin = _admin_with("customers.view")
        client_obj = ClientFactory()

        response = _login(admin).get(_update_url(client_obj.pk))

        assert response.status_code == 403

    def test_post_without_customers_update_is_forbidden(self) -> None:
        admin = _admin_with("customers.view")
        client_obj = ClientFactory()

        response = _login(admin).post(
            _update_url(client_obj.pk), _update_data(client_obj)
        )

        assert response.status_code == 403

    def test_user_without_any_catalog_permission_is_forbidden(self) -> None:
        client_obj = ClientFactory()

        response = _login(_admin_with()).get(_update_url(client_obj.pk))

        assert response.status_code == 403

    def test_anonymous_redirects_to_login(self) -> None:
        client_obj = ClientFactory()

        response = DjangoTestClient().get(_update_url(client_obj.pk))

        assert response.status_code == 302
        assert "login" in response["Location"]


class TestObjectResolution:
    """Both active and inactive Clients can be edited; unknown UUIDs 404."""

    def test_active_client_can_be_edited(self) -> None:
        client_obj = ClientFactory()

        response = _login(_admin_with("customers.update")).get(
            _update_url(client_obj.pk)
        )

        assert response.status_code == 200

    def test_inactive_client_can_be_edited(self) -> None:
        client_obj = ClientFactory(is_active=False)

        response = _login(_admin_with("customers.update")).get(
            _update_url(client_obj.pk)
        )

        assert response.status_code == 200
        assert "Inactivo" in response.content.decode()

    def test_unknown_uuid_returns_404(self) -> None:
        response = _login(_admin_with("customers.update")).get(_update_url(uuid4()))

        assert response.status_code == 404

    def test_unknown_uuid_on_post_returns_404(self) -> None:
        response = _login(_admin_with("customers.update")).post(
            _update_url(uuid4()), _update_data(ClientFactory())
        )

        assert response.status_code == 404


class TestUpdateShell:
    """Application Shell and active_nav contract."""

    def test_renders_inside_application_shell(self) -> None:
        client_obj = ClientFactory()

        response = _login(_admin_with("customers.update")).get(
            _update_url(client_obj.pk)
        )
        content = response.content.decode()

        assert 'class="shell-sidebar' in content
        assert '<main id="main-content"' in content

    def test_active_nav_is_customers_admin_list(self) -> None:
        client_obj = ClientFactory()

        response = _login(_admin_with("customers.update")).get(
            _update_url(client_obj.pk)
        )
        content = response.content.decode()

        match = _ACTIVE_NAV_RE.search(content)
        assert match is not None
        assert match.group(1) == "customers:admin_list"

    def test_exactly_one_sidebar_item_highlighted(self) -> None:
        superuser = cast(User, AdminFactory())
        client_obj = ClientFactory()

        response = _login(superuser).get(_update_url(client_obj.pk))
        content = response.content.decode()

        assert content.count('data-nav-name="customers:admin_list"') == 1


class TestUpdateFormRender:
    """The rendered form carries current values and never exposes is_active."""

    def test_current_values_preloaded(self) -> None:
        client_obj = ClientFactory(
            business_name="Tienda Aurora",
            first_name="Marcela",
            code="CLI-500",
            municipality="Medellín",
        )

        response = _login(_admin_with("customers.update")).get(
            _update_url(client_obj.pk)
        )
        content = response.content.decode()

        assert 'value="Tienda Aurora"' in content
        assert 'value="Marcela"' in content
        assert 'value="CLI-500"' in content
        assert 'value="Medellín"' in content
        assert f'<option value="{client_obj.price_list.pk}" selected>' in content

    def test_all_editable_fields_present(self) -> None:
        client_obj = ClientFactory()

        response = _login(_admin_with("customers.update")).get(
            _update_url(client_obj.pk)
        )
        content = response.content.decode()

        assert content.count('<input type="hidden" name="csrfmiddlewaretoken"') >= 1, (
            "csrf token must be rendered inside the form"
        )
        for name in EDITABLE_FIELDS:
            assert f'name="{name}"' in content, name

    def test_is_active_is_never_a_form_field(self) -> None:
        client_obj = ClientFactory()

        response = _login(_admin_with("customers.update")).get(
            _update_url(client_obj.pk)
        )
        content = response.content.decode()

        assert 'name="is_active"' not in content
        assert 'name="status"' not in content

    def test_form_declares_post_with_csrf(self) -> None:
        client_obj = ClientFactory()

        response = _login(_admin_with("customers.update")).get(
            _update_url(client_obj.pk)
        )
        content = response.content.decode()

        assert 'method="post"' in content
        assert 'name="csrfmiddlewaretoken"' in content


class TestIsActiveNotEditable:
    """is_active is never writable, even through a tampered POST."""

    def test_tampered_is_active_post_does_not_deactivate_active_client(self) -> None:
        client = ClientFactory()

        response = _login(_admin_with("customers.update")).post(
            _update_url(client.pk), _update_data(client, is_active="0")
        )

        assert response.status_code == 302
        client.refresh_from_db()
        assert client.is_active is True

    def test_tampered_is_active_post_does_not_reactivate_inactive_client(self) -> None:
        client = ClientFactory(is_active=False)

        response = _login(_admin_with("customers.update")).post(
            _update_url(client.pk), _update_data(client, is_active="1")
        )

        assert response.status_code == 302
        client.refresh_from_db()
        assert client.is_active is False


class TestUpdateSuccess:
    """A valid POST persists via the service and PRG-redirects to detail."""

    def test_single_field_update_persists(self) -> None:
        client = ClientFactory(business_name="Tienda Aurora", phone="3001234567")

        _login(_admin_with("customers.update")).post(
            _update_url(client.pk), _update_data(client, phone="3007654321")
        )

        client.refresh_from_db()
        assert client.phone == "+573007654321"
        assert client.business_name == "Tienda Aurora"

    def test_multiple_field_update_persists(self) -> None:
        client = ClientFactory(
            business_name="Tienda Aurora",
            phone="3001234567",
            municipality="MEDELLÍN",
            department="ANTIOQUIA",
        )

        _login(_admin_with("customers.update")).post(
            _update_url(client.pk),
            _update_data(
                client,
                business_name="Tienda Renovada",
                phone="3007654321",
                municipality="MANIZALES",
                department="CALDAS",
            ),
        )

        client.refresh_from_db()
        assert client.business_name == "Tienda Renovada"
        assert client.phone == "+573007654321"
        assert client.municipality == "MANIZALES"
        assert client.department == "CALDAS"

    def test_inactive_client_display_fields_can_be_updated(self) -> None:
        client = ClientFactory(is_active=False, phone="3001234567")

        _login(_admin_with("customers.update")).post(
            _update_url(client.pk), _update_data(client, phone="3001112223")
        )

        client.refresh_from_db()
        assert client.phone == "+573001112223"
        assert client.is_active is False

    def test_success_redirects_to_client_detail(self) -> None:
        client = ClientFactory()

        response = _login(_admin_with("customers.update")).post(
            _update_url(client.pk), _update_data(client, phone="3002223334")
        )

        assert response.status_code == 302
        assert response["Location"].endswith(_detail_url(str(client.pk)))

    def test_confirmation_message_after_redirect(self) -> None:
        client = ClientFactory()
        http = _login(_admin_with("customers.update", "customers.view"))

        response = http.post(
            _update_url(client.pk), _update_data(client, phone="3004445556")
        )
        followed = http.get(response["Location"])

        assert "Cliente actualizado correctamente" in followed.content.decode()


class TestGranularAudit:
    """CLIENT_UPDATED is emitted granularly, one row per actually changed field."""

    def test_single_field_change_emits_one_granular_row(self) -> None:
        client = ClientFactory(business_name="Tienda Aurora", phone="3001234567")
        admin = _admin_with("customers.update")

        _login(admin).post(
            _update_url(client.pk), _update_data(client, phone="3007654321")
        )

        rows = _updated_rows(client)
        assert len(rows) == 1
        assert rows[0].field == "phone"
        assert rows[0].old_value == "3001234567"
        assert rows[0].new_value == "+573007654321"
        assert rows[0].user_id == admin.pk

    def test_multiple_field_changes_emit_one_row_per_changed_field(self) -> None:
        client = ClientFactory(
            business_name="Tienda Aurora",
            code="CLI-100",
            phone="3001234567",
            # A valid canonical pair: the POST mirrors the Client's current
            # values, so a half-populated location would be rejected by BR-018
            # and none of the edits would land.
            municipality="MEDELLÍN",
            department="ANTIOQUIA",
        )
        admin = _admin_with("customers.update")

        _login(admin).post(
            _update_url(client.pk),
            _update_data(
                client,
                business_name="Tienda Renovada",
                code="CLI-200",
                phone="3007654321",
            ),
        )

        rows = _updated_rows(client)
        assert len(rows) == 3
        assert {row.field for row in rows} == {"business_name", "code", "phone"}

    def test_unchanged_fields_emit_no_rows(self) -> None:
        client = ClientFactory(
            business_name="Tienda Aurora",
            municipality="MEDELLÍN",
            department="ANTIOQUIA",
        )

        _login(_admin_with("customers.update")).post(
            _update_url(client.pk), _update_data(client, phone="3007654321")
        )

        rows = _updated_rows(client)
        assert len(rows) == 1
        assert rows[0].field == "phone"

    def test_noop_submission_emits_no_audit(self) -> None:
        client = ClientFactory()

        _login(_admin_with("customers.update")).post(
            _update_url(client.pk), _update_data(client)
        )

        assert _updated_rows(client) == []


class TestPriceListChange:
    """A changed PriceList routes through assign_client_pricelist; otherwise not."""

    def test_pricelist_change_routes_through_assign_and_audits(self) -> None:
        client = ClientFactory()
        original = client.price_list
        new_list = PriceListFactory(name="Lista Nueva")
        admin = _admin_with("customers.update")

        response = _login(admin).post(
            _update_url(client.pk), _update_data(client, price_list=str(new_list.pk))
        )

        assert response.status_code == 302
        client.refresh_from_db()
        assert client.price_list == new_list
        rows = AuditLog.objects.filter(
            action=AuditLog.Action.CLIENT_PRICELIST_CHANGED,
            entity_type="customers.client",
            entity_id=client.pk,
        )
        assert rows.count() == 1
        row = rows.get()
        assert row.user_id == admin.pk
        assert row.field == "price_list"
        assert row.old_value == str(original.pk)
        assert row.new_value == str(new_list.pk)

    def test_pricelist_unchanged_emits_no_pricelist_changed(self) -> None:
        client = ClientFactory()
        original = client.price_list

        _login(_admin_with("customers.update")).post(
            _update_url(client.pk), _update_data(client)
        )

        client.refresh_from_db()
        assert client.price_list == original
        assert not AuditLog.objects.filter(
            action=AuditLog.Action.CLIENT_PRICELIST_CHANGED,
            entity_type="customers.client",
            entity_id=client.pk,
        ).exists()

    def test_inactive_client_can_be_reassigned(self) -> None:
        client = ClientFactory(is_active=False)
        new_list = PriceListFactory(name="Lista Destino")

        _login(_admin_with("customers.update")).post(
            _update_url(client.pk), _update_data(client, price_list=str(new_list.pk))
        )

        client.refresh_from_db()
        assert client.price_list == new_list
        assert client.is_active is False

    def test_inactive_pricelist_rejects_with_inline_error(self) -> None:
        client = ClientFactory()
        inactive = PriceListFactory(name="Lista Obsoleta", is_active=False)

        response = _login(_admin_with("customers.update")).post(
            _update_url(client.pk), _update_data(client, price_list=str(inactive.pk))
        )
        content = response.content.decode()

        assert response.status_code == 200
        assert f"La lista de precios &#x27;{inactive.name}&#x27;" in content
        assert INACTIVE_PRICE_LIST_ERROR in content
        assert "Traceback" not in content

    def test_inactive_pricelist_no_partial_changes_persisted(self) -> None:
        client = ClientFactory(business_name="Tienda Aurora", phone="3001234567")
        original_list = client.price_list
        inactive = PriceListFactory(is_active=False)

        response = _login(_admin_with("customers.update")).post(
            _update_url(client.pk),
            _update_data(
                client,
                business_name="Tienda Renovada",
                phone="3007654321",
                price_list=str(inactive.pk),
            ),
        )

        assert response.status_code == 200
        client.refresh_from_db()
        assert client.business_name == "Tienda Aurora"
        assert client.phone == "3001234567"
        assert client.price_list == original_list
        assert not AuditLog.objects.filter(entity_id=client.pk).exists()


class TestPreserveStateOnRejection:
    """A rejected write keeps everything the Administrator entered."""

    def test_pricelist_rejection_preserves_submitted_data_and_selection(self) -> None:
        client = ClientFactory(phone="3001234567")
        inactive = PriceListFactory(name="Lista Obsoleta", is_active=False)

        response = _login(_admin_with("customers.update")).post(
            _update_url(client.pk),
            _update_data(client, phone="3007654321", price_list=str(inactive.pk)),
        )
        content = response.content.decode()

        assert response.status_code == 200
        assert 'value="3007654321"' in content
        assert f'<option value="{inactive.pk}" selected>' in content

    def test_entered_data_preserved_after_name_rejection(self) -> None:
        client = ClientFactory()

        response = _login(_admin_with("customers.update")).post(
            _update_url(client.pk),
            _update_data(client, business_name="", phone="3007654321"),
        )

        assert response.status_code == 200
        assert 'value="3007654321"' in response.content.decode()
        assert NAME_ERROR_MESSAGE in response.content.decode()
        assert "teléfono ingresado" not in response.content.decode()


class TestNameValidation:
    """Blank/whitespace names fail inline with the service's message."""

    @pytest.mark.parametrize("field", REQUIRED_NAME_FIELDS)
    def test_blank_required_name_shows_service_error_inline(self, field: str) -> None:
        client = ClientFactory(business_name="Tienda Aurora")

        response = _login(_admin_with("customers.update")).post(
            _update_url(client.pk), _update_data(client, **{field: ""})
        )
        content = response.content.decode()

        assert response.status_code == 200
        assert NAME_ERROR_MESSAGE in content
        assert f'id="id_{field}"' in content
        assert "Traceback" not in content
        client.refresh_from_db()
        assert client.business_name == "Tienda Aurora"

    @pytest.mark.parametrize("field", REQUIRED_NAME_FIELDS)
    def test_whitespace_required_name_shows_service_error_inline(
        self, field: str
    ) -> None:
        client = ClientFactory()

        response = _login(_admin_with("customers.update")).post(
            _update_url(client.pk), _update_data(client, **{field: "   "})
        )

        assert response.status_code == 200
        assert NAME_ERROR_MESSAGE in response.content.decode()

    def test_phone_change_not_persisted_when_name_rejected(self) -> None:
        client = ClientFactory(phone="3001234567")

        _login(_admin_with("customers.update")).post(
            _update_url(client.pk),
            _update_data(client, business_name="", phone="3007654321"),
        )

        client.refresh_from_db()
        assert client.phone == "3001234567"
        assert client.business_name != ""


class TestContactFieldValidation:
    """Invalid NIT/phone values fail inline (BR-017) and never persist."""

    def test_invalid_phone_shows_inline_error_and_preserves_value(self) -> None:
        client = ClientFactory(phone="3001234567")

        response = _login(_admin_with("customers.update")).post(
            _update_url(client.pk), _update_data(client, phone="300999")
        )
        content = response.content.decode()

        assert response.status_code == 200
        assert PHONE_INVALID_MESSAGE in content
        assert 'value="300999"' in content
        client.refresh_from_db()
        assert client.phone == "3001234567"

    def test_foreign_phone_rejected_with_inline_error(self) -> None:
        client = ClientFactory()

        response = _login(_admin_with("customers.update")).post(
            _update_url(client.pk), _update_data(client, phone="+34 600 123 456")
        )
        content = response.content.decode()

        assert response.status_code == 200
        assert PHONE_INVALID_MESSAGE in content
        client.refresh_from_db()
        assert client.phone == ""

    def test_invalid_nit_shows_inline_error_and_preserves_value(self) -> None:
        client = ClientFactory()

        response = _login(_admin_with("customers.update")).post(
            _update_url(client.pk), _update_data(client, nit="900123456-7")
        )
        content = response.content.decode()

        assert response.status_code == 200
        assert NIT_INVALID_MESSAGE in content
        assert 'value="900123456-7"' in content
        client.refresh_from_db()
        assert client.nit == ""

    def test_valid_phone_and_nit_persist_normalized(self) -> None:
        client = ClientFactory()

        response = _login(_admin_with("customers.update")).post(
            _update_url(client.pk),
            _update_data(client, phone="300-765-4321", nit="900.123.456-8"),
        )

        assert response.status_code == 302
        client.refresh_from_db()
        assert client.phone == "+573007654321"
        assert client.nit == "9001234568"


class TestUpdateNavigation:
    """Back and cancel affordances keep the flow inside Gestión de clientes."""

    def test_back_link_points_to_admin_list(self) -> None:
        client_obj = ClientFactory()

        response = _login(_admin_with("customers.update")).get(
            _update_url(client_obj.pk)
        )

        assert reverse("customers:admin_list") in response.content.decode()

    def test_cancel_link_points_to_client_detail(self) -> None:
        client_obj = ClientFactory()

        response = _login(_admin_with("customers.update")).get(
            _update_url(client_obj.pk)
        )

        assert _detail_url(str(client_obj.pk)) in response.content.decode()
