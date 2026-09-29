"""Tests for the customers Django Admin configuration.

These are integration tests: the non-HTTP ones exercise ``ClientAdmin.
save_model`` directly (the service-routing seam), and the HTTP ones go
through the real ``_changeform_view`` to prove that domain errors rejected
by the services render as friendly form errors (HTTP 200) rather than 500.
"""

from typing import cast
from unittest import mock

import pytest
from django.contrib.admin.sites import site
from django.http import HttpRequest
from django.test import Client as AdminClient
from django.urls import reverse

from apps.accounts.models import User
from apps.accounts.tests.factories import AdminFactory
from apps.audit.models import AuditLog
from apps.customers.admin import ClientAdmin
from apps.customers.exceptions import PHONE_INVALID_MESSAGE
from apps.customers.models import Client
from apps.customers.services import create_client
from apps.pricing.models import PriceList


def _make_admin() -> ClientAdmin:
    """Return a ClientAdmin instance for exercising admin methods."""
    return ClientAdmin(model=Client, admin_site=site)


def _admin_http_request() -> HttpRequest:
    """Return an HttpRequest bound to a fresh admin user (the audit actor)."""
    request = HttpRequest()
    request.user = cast(User, AdminFactory())
    return request


def _client_form_data(
    *,
    business_name: str = "Tienda El Sol",
    first_name: str = "Juan",
    first_last_name: str = "Pérez",
    second_name: str = "",
    second_last_name: str = "",
    code: str = "",
    phone: str = "",
    address: str = "",
    municipality: str = "",
    department: str = "",
    contact_info: str = "",
    nit: str = "",
    price_list: PriceList | None = None,
) -> dict[str, str]:
    """Build a valid POST payload for the Client add/change admin form."""
    data: dict[str, str] = {
        "business_name": business_name,
        "first_name": first_name,
        "second_name": second_name,
        "first_last_name": first_last_name,
        "second_last_name": second_last_name,
        "code": code,
        "phone": phone,
        "address": address,
        "municipality": municipality,
        "department": department,
        "contact_info": contact_info,
        "nit": nit,
        "_save": "Guardar",
    }
    if price_list is not None:
        data["price_list"] = str(price_list.pk)
    return data


@pytest.mark.django_db
class TestClientAdminSaveModel:
    """Tests that ``save_model`` routes writes through the services."""

    def test_save_model_when_adding_should_route_through_create_client(
        self, default_pricelist: PriceList
    ) -> None:
        """New Clients created via save_model go through create_client()."""
        obj = Client(
            business_name="Tienda Nueva",
            first_name="Ana",
            first_last_name="Gómez",
            price_list=default_pricelist,
        )
        admin_instance = _make_admin()
        admin_instance.save_model(
            _admin_http_request(),
            obj,
            mock.MagicMock(changed_data=[]),
            change=False,
        )
        assert obj.pk is not None
        persisted = Client.objects.get(pk=obj.pk)
        assert persisted.business_name == "Tienda Nueva"
        assert persisted.is_active is True
        assert persisted.price_list == default_pricelist

    def test_save_model_when_adding_should_sync_full_persisted_state_to_obj(
        self,
    ) -> None:
        """After create, ``obj`` mirrors the persisted instance (bug 3)."""
        other_list = PriceList.objects.create(name="Lista Otro", is_active=True)
        obj = Client(
            business_name="Tienda Sincronizada",
            first_name="Luis",
            first_last_name="Rojas",
            price_list=other_list,
        )
        admin_instance = _make_admin()
        admin_instance.save_model(
            _admin_http_request(),
            obj,
            mock.MagicMock(changed_data=[]),
            change=False,
        )
        persisted = Client.objects.get(pk=obj.pk)
        assert obj.pk == persisted.pk
        assert obj.created_at == persisted.created_at
        assert obj.is_active is persisted.is_active
        assert obj.price_list == persisted.price_list

    def test_save_model_when_editing_preserves_and_reassigns_price_list(
        self, default_pricelist: PriceList
    ) -> None:
        """Editing through the admin persists a real price-list reassignment.

        This is the regression for the A->B reassignment bug: the form-bound
        ``obj`` already carries the NEW price_list, so the service must be
        given the persisted row so its idempotency check compares against the
        real database state and actually persists B.
        """
        other_list = PriceList.objects.create(name="Lista B", is_active=True)
        client = create_client(
            business_name="Tienda A",
            first_name="Juan",
            first_last_name="Pérez",
            price_list=default_pricelist,
        )
        admin_instance = _make_admin()

        # obj = the form-bound instance, already mutated with the new value.
        obj = Client.objects.get(pk=client.pk)
        obj.business_name = "Tienda Editada"
        obj.price_list = other_list

        form = mock.MagicMock(changed_data=["price_list"])
        admin_instance.save_model(_admin_http_request(), obj, form, change=True)

        client.refresh_from_db()
        assert client.price_list == other_list
        assert client.business_name == "Tienda Editada"

    def test_save_model_when_scalar_edit_should_emit_one_row_per_changed_field(
        self, default_pricelist: PriceList
    ) -> None:
        """A scalar edit through the admin emits a CLIENT_UPDATED row per field.

        Regression: the form-bound ``obj`` already carries the NEW values,
        so passing it straight to ``update_client`` diffed each field
        against itself and emitted zero rows. The admin must re-fetch the
        persisted row so the service can see what actually changed.
        """
        client = create_client(
            business_name="Tienda A",
            first_name="Juan",
            first_last_name="Pérez",
            price_list=default_pricelist,
        )
        admin_instance = _make_admin()
        obj = Client.objects.get(pk=client.pk)  # form-bound instance
        obj.business_name = "Tienda El Sol Renovada"
        obj.phone = "3001234567"

        admin_instance.save_model(
            _admin_http_request(), obj, mock.MagicMock(), change=True
        )

        client.refresh_from_db()
        assert client.business_name == "Tienda El Sol Renovada"
        assert client.phone == "+573001234567"
        rows = AuditLog.objects.filter(
            action=AuditLog.Action.CLIENT_UPDATED, entity_id=client.pk
        )
        by_field = {row.field: row for row in rows}
        assert set(by_field) == {"business_name", "phone"}
        assert by_field["business_name"].old_value == "Tienda A"
        assert by_field["business_name"].new_value == "Tienda El Sol Renovada"

    def test_save_model_when_reassigning_to_same_list_is_idempotent(
        self, default_pricelist: PriceList
    ) -> None:
        """Reassigning A->A through save_model is a no-op update."""
        client = create_client(
            business_name="Tienda",
            first_name="Juan",
            first_last_name="Pérez",
            price_list=default_pricelist,
        )
        admin_instance = _make_admin()
        obj = Client.objects.get(pk=client.pk)
        # Form reports price_list as changed, but the target equals current.
        form = mock.MagicMock(changed_data=["price_list"])
        from django.db import connection
        from django.test.utils import CaptureQueriesContext

        with CaptureQueriesContext(connection) as ctx:
            admin_instance.save_model(_admin_http_request(), obj, form, change=True)

        client.refresh_from_db()
        assert client.price_list == default_pricelist
        # The price_list column is not written when target is unchanged. The
        # persisted row must carry the same list, and no UPDATE touches it;
        # an UPDATE with "price_list" in its SQL would indicate a spurious
        # reassignment write.
        for query in ctx.captured_queries:
            sql = query["sql"]
            assert "price_list" not in sql or "UPDATE" not in sql

    def test_save_model_when_reassigning_to_inactive_list_should_raise_domain_error(
        self, default_pricelist: PriceList
    ) -> None:
        """An inactive target PriceList is rejected by the service."""
        inactive = PriceList.objects.create(name="Inactiva", is_active=False)
        client = create_client(
            business_name="Tienda",
            first_name="Juan",
            first_last_name="Pérez",
            price_list=default_pricelist,
        )
        admin_instance = _make_admin()
        obj = Client.objects.get(pk=client.pk)
        obj.price_list = inactive
        form = mock.MagicMock(changed_data=["price_list"])

        from django.core.exceptions import ValidationError

        with pytest.raises(ValidationError):
            admin_instance.save_model(_admin_http_request(), obj, form, change=True)

        client.refresh_from_db()
        assert client.price_list == default_pricelist


@pytest.mark.django_db
class TestClientAdminHttp:
    """HTTP integration tests through the real admin change/add views."""

    def _login(self) -> AdminClient:
        client = AdminClient()
        client.force_login(AdminFactory())
        return client

    def test_change_price_list_a_to_b_persists_b(
        self, default_pricelist: PriceList
    ) -> None:
        """POSTing a price-list change A->B persists B via the admin flow."""
        other_list = PriceList.objects.create(name="Lista B", is_active=True)
        client = create_client(
            business_name="Tienda A",
            first_name="Juan",
            first_last_name="Pérez",
            price_list=default_pricelist,
        )
        client_obj = self._login()
        url = reverse("admin:customers_client_change", args=[str(client.pk)])
        data = _client_form_data(
            business_name="Tienda Renombrada",
            price_list=other_list,
        )
        response = client_obj.post(url, data)
        assert response.status_code in (200, 302)
        client.refresh_from_db()
        assert client.price_list == other_list
        assert client.business_name == "Tienda Renombrada"
        assert client.is_active is True

    def test_change_price_list_a_to_a_is_idempotent(
        self, default_pricelist: PriceList
    ) -> None:
        """POSTing the same PriceList back leaves it unchanged."""
        client = create_client(
            business_name="Tienda",
            first_name="Juan",
            first_last_name="Pérez",
            price_list=default_pricelist,
        )
        client_obj = self._login()
        url = reverse("admin:customers_client_change", args=[str(client.pk)])
        data = _client_form_data(price_list=default_pricelist)
        response = client_obj.post(url, data)
        assert response.status_code in (200, 302)
        client.refresh_from_db()
        assert client.price_list == default_pricelist

    def test_change_to_inactive_price_list_should_render_form_error(
        self, default_pricelist: PriceList
    ) -> None:
        """Assigning an inactive PriceList shows a form error, not a 500."""
        inactive = PriceList.objects.create(name="Inactiva", is_active=False)
        client = create_client(
            business_name="Tienda",
            first_name="Juan",
            first_last_name="Pérez",
            price_list=default_pricelist,
        )
        client_obj = self._login()
        url = reverse("admin:customers_client_change", args=[str(client.pk)])
        data = _client_form_data(price_list=inactive)
        response = client_obj.post(url, data)
        assert response.status_code == 200
        assert b"no puede asignarse a un cliente" in response.content
        client.refresh_from_db()
        assert client.price_list == default_pricelist

    def test_change_other_fields_still_updated(
        self, default_pricelist: PriceList
    ) -> None:
        """Non-price-list fields keep updating through the admin (bug 3 update)."""
        client = create_client(
            business_name="Tienda",
            first_name="Juan",
            first_last_name="Pérez",
            price_list=default_pricelist,
        )
        client_obj = self._login()
        url = reverse("admin:customers_client_change", args=[str(client.pk)])
        data = _client_form_data(
            business_name="Tienda Editada",
            first_name="Carlos",
            first_last_name="Ramírez",
            second_name="Andrés",
            second_last_name="López",
            code="CL-001",
            phone="3000000000",
            municipality="Medellín",
            department="Antioquia",
            price_list=default_pricelist,
        )
        response = client_obj.post(url, data)
        assert response.status_code in (200, 302)
        client.refresh_from_db()
        assert client.business_name == "Tienda Editada"
        assert client.first_name == "Carlos"
        assert client.first_last_name == "Ramírez"
        assert client.second_name == "Andrés"
        assert client.second_last_name == "López"
        assert client.code == "CL-001"
        assert client.phone == "+573000000000"
        # Typed in mixed case; the service stores the catalog's own spelling
        # (BR-018), which is what the field must round-trip to.
        assert client.municipality == "MEDELLÍN"
        assert client.department == "ANTIOQUIA"

    def test_change_invalid_phone_should_render_form_error(
        self, default_pricelist: PriceList
    ) -> None:
        """An invalid phone is rejected by the service, rendering an error, not 500."""
        client = create_client(
            business_name="Tienda",
            first_name="Juan",
            first_last_name="Pérez",
            price_list=default_pricelist,
        )
        client_obj = self._login()
        url = reverse("admin:customers_client_change", args=[str(client.pk)])
        data = _client_form_data(phone="123", price_list=default_pricelist)
        response = client_obj.post(url, data)
        assert response.status_code == 200
        assert PHONE_INVALID_MESSAGE.encode("utf-8") in response.content
        client.refresh_from_db()
        assert client.phone == ""

    def test_change_municipality_without_department_should_render_form_error(
        self, default_pricelist: PriceList
    ) -> None:
        """The Admin writes through the same services, so BR-018 applies here
        too: a bare municipality is rejected with an error, not a 500."""
        client = create_client(
            business_name="Tienda",
            first_name="Juan",
            first_last_name="Pérez",
            price_list=default_pricelist,
        )
        client_obj = self._login()
        url = reverse("admin:customers_client_change", args=[str(client.pk)])

        response = client_obj.post(
            url,
            _client_form_data(municipality="MEDELLÍN", price_list=default_pricelist),
        )

        assert response.status_code == 200
        assert "también debes seleccionar el departamento".encode() in response.content
        client.refresh_from_db()
        assert client.municipality == ""

    def test_change_cross_department_pair_should_render_form_error(
        self, default_pricelist: PriceList
    ) -> None:
        """A municipality that exists, but not in the chosen department, is
        rejected: the pair is what must be valid."""
        client = create_client(
            business_name="Tienda",
            first_name="Juan",
            first_last_name="Pérez",
            price_list=default_pricelist,
        )
        client_obj = self._login()
        url = reverse("admin:customers_client_change", args=[str(client.pk)])

        response = client_obj.post(
            url,
            _client_form_data(
                department="CUNDINAMARCA",
                municipality="MEDELLÍN",
                price_list=default_pricelist,
            ),
        )

        assert response.status_code == 200
        assert b"no pertenece al departamento" in response.content
        client.refresh_from_db()
        assert client.department == ""
        assert client.municipality == ""

    def test_add_with_valid_pair_should_store_the_catalog_spelling(
        self, default_pricelist: PriceList
    ) -> None:
        client_obj = self._login()

        response = client_obj.post(
            reverse("admin:customers_client_add"),
            _client_form_data(
                business_name="Tienda Nueva",
                first_name="Ana",
                first_last_name="Ruiz",
                department="antioquia",
                municipality="medellin",
                price_list=default_pricelist,
            ),
        )

        assert response.status_code in (200, 302)
        client = Client.objects.get()
        assert client.department == "ANTIOQUIA"
        assert client.municipality == "MEDELLÍN"

    def test_add_with_blank_required_name_should_render_form_error(
        self, default_pricelist: PriceList
    ) -> None:
        """A blank required name renders a field-level form error, not 500."""
        client_obj = self._login()
        url = reverse("admin:customers_client_add")
        data = _client_form_data(business_name="", price_list=default_pricelist)
        response = client_obj.post(url, data)
        assert response.status_code == 200
        assert "Este campo es obligatorio." in response.content.decode("utf-8")
        assert not Client.objects.filter(business_name="").exists()

    def test_add_when_service_rejects_after_validation_should_render_error_not_500(
        self, default_pricelist: PriceList, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A domain error raised by create_client renders as a form error.

        This pins the Bug 2 fix: a service rejection after the form has already
        validated must show a user-visible error (HTTP 200), not a 500.
        """
        from apps.customers.exceptions import ClientNameRequiredError

        def reject_after_validation(
            *, business_name: str, price_list: PriceList, **_: object
        ) -> Client:
            del business_name, price_list
            raise ClientNameRequiredError()

        monkeypatch.setattr(
            "apps.customers.admin.create_client",
            reject_after_validation,
        )
        client_obj = self._login()
        url = reverse("admin:customers_client_add")
        data = _client_form_data(business_name="Tienda X", price_list=default_pricelist)
        response = client_obj.post(url, data)
        assert response.status_code == 200
        content = response.content.decode("utf-8")
        assert "El nombre del cliente es obligatorio." in content
        assert not Client.objects.filter(business_name="Tienda X").exists()
