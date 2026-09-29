"""Tests for the Administrator client create screen (customers:create).

The "Nuevo cliente" flow at ``/clientes/nuevo/``, gated by ``customers.create``
and rendered inside the Application Shell with
``active_nav = "customers:admin_list"``. The form preselects the domain's
default PriceList, validates the three required names through the service
(``ClientNameRequiredError``), and on success persists through
``create_client`` then PRG-redirects to the Client detail with a
confirmation message. Domain rejection re-renders the same page preserving
the entered data - never a bare error or a 500.
"""

import json
import re
from typing import cast

import pytest
from django.http import HttpResponse
from django.test import Client as DjangoTestClient
from django.urls import reverse

from apps.accounts.models import User
from apps.accounts.tests.factories import AdminFactory
from apps.audit.models import AuditLog
from apps.customers.exceptions import (
    MUNICIPALITY_WITHOUT_DEPARTMENT_MESSAGE,
    NIT_INVALID_MESSAGE,
    PHONE_INVALID_MESSAGE,
)
from apps.customers.models import Client
from apps.customers.tests.test_admin_list_views import _admin_with, _login
from apps.pricing.models import PriceList
from apps.pricing.tests.factories import PriceListFactory

pytestmark = pytest.mark.django_db

_ACTIVE_NAV_RE = re.compile(r'<main id="main-content"[^>]*\sdata-active-nav="([^"]*)"')

REQUIRED_NAME_FIELDS = ("business_name", "first_name", "first_last_name")

OPTIONAL_FIELDS = (
    "second_name",
    "second_last_name",
    "code",
    "phone",
    "address",
    "municipality",
    "department",
    "contact_info",
    "nit",
)

NAME_ERROR_MESSAGE = "El nombre del cliente es obligatorio."
DEFAULT_LIST_ERROR_MESSAGE = "No se encontró una lista de precios predeterminada."


def _create_url() -> str:
    return reverse("customers:create")


def _detail_url(pk: str) -> str:
    return reverse("customers:detail", args=[pk])


def _create_data(**overrides: str) -> dict[str, str]:
    """Return valid create POST data, overridable per field."""
    data: dict[str, str] = {
        "business_name": "Tienda Nueva",
        "first_name": "Juan",
        "first_last_name": "Pérez",
    }
    data.update(overrides)
    return data


class TestCreatePermissions:
    """Access is gated by the ``customers.create`` catalog permission."""

    def test_create_permission_holder_can_reach_form(self) -> None:
        admin = _admin_with("customers.create")

        response = _login(admin).get(_create_url())

        assert response.status_code == 200

    def test_missing_customers_create_is_forbidden(self) -> None:
        admin = _admin_with("customers.view")

        response = _login(admin).get(_create_url())

        assert response.status_code == 403

    def test_user_without_any_catalog_permission_is_forbidden(self) -> None:
        response = _login(_admin_with()).get(_create_url())

        assert response.status_code == 403

    def test_anonymous_redirects_to_login(self) -> None:
        response = DjangoTestClient().get(_create_url())

        assert response.status_code == 302
        assert "login" in response["Location"]


class TestCreateShell:
    """Application Shell and active_nav contract."""

    def test_renders_inside_application_shell(self) -> None:
        admin = _admin_with("customers.create")

        response = _login(admin).get(_create_url())
        content = response.content.decode()

        assert 'class="shell-sidebar' in content
        assert '<main id="main-content"' in content

    def test_active_nav_is_customers_admin_list(self) -> None:
        admin = _admin_with("customers.create")

        response = _login(admin).get(_create_url())
        content = response.content.decode()

        match = _ACTIVE_NAV_RE.search(content)
        assert match is not None
        assert match.group(1) == "customers:admin_list"

    def test_exactly_one_sidebar_item_highlighted(self) -> None:
        superuser = cast(User, AdminFactory())

        response = _login(superuser).get(_create_url())
        content = response.content.decode()

        assert content.count('data-nav-name="customers:admin_list"') == 1


class TestCreateFormRender:
    """The rendered form exposes the full creation contract."""

    def test_default_price_list_is_preselected(
        self, default_pricelist: PriceList
    ) -> None:
        admin = _admin_with("customers.create")

        response = _login(admin).get(_create_url())
        content = response.content.decode()

        assert f'<option value="{default_pricelist.pk}" selected>' in content

    def test_all_creation_fields_present(self) -> None:
        admin = _admin_with("customers.create")

        response = _login(admin).get(_create_url())
        content = response.content.decode()

        expected = [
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
        ]
        assert content.count('<input type="hidden" name="csrfmiddlewaretoken"') >= 1, (
            "csrf token must be rendered inside the form"
        )
        for name in expected:
            assert f'name="{name}"' in content, name

    def test_status_is_not_a_form_field(self) -> None:
        admin = _admin_with("customers.create")

        response = _login(admin).get(_create_url())
        content = response.content.decode()

        assert 'name="status"' not in content
        assert 'name="is_active"' not in content


class TestRequiredNameValidation:
    """Blank/whitespace names fail inline with the service's message."""

    @pytest.mark.parametrize("field", REQUIRED_NAME_FIELDS)
    def test_missing_required_name_shows_service_error_inline(self, field: str) -> None:
        admin = _admin_with("customers.create")
        data = _create_data(**{field: ""})

        response = _login(admin).post(_create_url(), data)
        content = response.content.decode()

        assert response.status_code == 200
        assert NAME_ERROR_MESSAGE in content
        assert f'id="id_{field}"' in content
        assert "Traceback" not in content
        assert not Client.objects.exists()

    @pytest.mark.parametrize("field", REQUIRED_NAME_FIELDS)
    def test_whitespace_required_name_shows_service_error_inline(
        self, field: str
    ) -> None:
        admin = _admin_with("customers.create")
        data = _create_data(**{field: "   "})

        response = _login(admin).post(_create_url(), data)
        content = response.content.decode()

        assert response.status_code == 200
        assert NAME_ERROR_MESSAGE in content
        assert not Client.objects.exists()

    def test_blank_name_never_creates_a_client(self) -> None:
        admin = _admin_with("customers.create")
        before = Client.objects.count()

        response = _login(admin).post(_create_url(), _create_data(business_name=""))
        assert response.status_code == 200
        assert Client.objects.count() == before


class TestCreateSuccess:
    """A valid POST persists through create_client and PRG-redirects."""

    def test_successful_create_persists_client_with_default_price_list(
        self, default_pricelist: PriceList
    ) -> None:
        admin = _admin_with("customers.create")

        response = _login(admin).post(_create_url(), _create_data())

        assert response.status_code == 302
        client = Client.objects.get()
        assert client.business_name == "Tienda Nueva"
        assert client.first_name == "Juan"
        assert client.first_last_name == "Pérez"
        assert client.is_active is True
        assert client.price_list == default_pricelist

    def test_create_with_explicit_price_list_persists_chosen_list(self) -> None:
        admin = _admin_with("customers.create")
        other = PriceListFactory(name="Lista Especial")

        response = _login(admin).post(
            _create_url(),
            _create_data(price_list=str(other.pk)),
        )

        assert response.status_code == 302
        created = Client.objects.get()
        assert created.price_list == other

    def test_create_without_price_list_still_resolves_default(
        self, default_pricelist: PriceList
    ) -> None:
        admin = _admin_with("customers.create")

        response = _login(admin).post(_create_url(), _create_data())

        assert response.status_code == 302
        assert Client.objects.get().price_list == default_pricelist

    def test_optional_fields_absent_do_not_block_creation(self) -> None:
        admin = _admin_with("customers.create")

        response = _login(admin).post(
            _create_url(),
            dict.fromkeys(OPTIONAL_FIELDS, "") | _create_data(),
        )

        assert response.status_code == 302
        created = Client.objects.get()
        assert created.business_name == "Tienda Nueva"
        for key in OPTIONAL_FIELDS:
            assert getattr(created, key) == "", key

    def test_redirect_points_to_new_client_detail(self) -> None:
        admin = _admin_with("customers.create")

        response = _login(admin).post(_create_url(), _create_data())

        assert response.status_code == 302
        created = Client.objects.get()
        assert response["Location"].endswith(_detail_url(str(created.pk)))

    def test_confirmation_message_appears_after_redirect(self) -> None:
        admin = _admin_with("customers.create", "customers.view")
        http = _login(admin)

        response = http.post(_create_url(), _create_data())
        followed = http.get(response["Location"])

        assert "Cliente creado correctamente" in followed.content.decode()

    def test_client_created_audit_row_emitted_exactly_once(self) -> None:
        admin = _admin_with("customers.create")

        response = _login(admin).post(_create_url(), _create_data())

        assert response.status_code == 302
        created = Client.objects.get()
        rows = AuditLog.objects.filter(
            action=AuditLog.Action.CLIENT_CREATED,
            entity_type="customers.client",
            entity_id=created.pk,
        )
        assert rows.count() == 1
        assert rows.get().user_id == admin.pk

    def test_successful_post_does_not_render_the_form_again(self) -> None:
        admin = _admin_with("customers.create")

        response = _login(admin).post(_create_url(), _create_data())

        assert response.status_code == 302


class TestDomainErrorMapping:
    """Domain rejects produce form errors, never a 500."""

    def test_no_default_price_list_on_get_shows_visible_error(
        self, default_pricelist: PriceList
    ) -> None:
        default_pricelist.delete()
        admin = _admin_with("customers.create")

        response = _login(admin).get(_create_url())
        content = response.content.decode()

        assert response.status_code == 200
        assert DEFAULT_LIST_ERROR_MESSAGE in content
        assert "Traceback" not in content

    def test_no_default_price_list_on_post_shows_inline_error_and_creates_nothing(
        self, default_pricelist: PriceList
    ) -> None:
        default_pricelist.delete()
        admin = _admin_with("customers.create")

        response = _login(admin).post(_create_url(), _create_data())
        content = response.content.decode()

        assert response.status_code == 200
        assert DEFAULT_LIST_ERROR_MESSAGE in content
        assert "Traceback" not in content
        assert not Client.objects.exists()

    def test_client_name_required_error_never_produces_500(self) -> None:
        admin = _admin_with("customers.create")

        response = _login(admin).post(_create_url(), _create_data(business_name=""))
        content = response.content.decode()

        assert response.status_code == 200
        assert "Traceback" not in content
        assert NAME_ERROR_MESSAGE in content


class TestPreserveStateOnRejection:
    """A rejected save keeps everything the Administrator entered."""

    def test_entered_data_preserved_after_rejection(self) -> None:
        admin = _admin_with("customers.create")
        data = _create_data(business_name="", code="CLI-777", phone="3001234567")

        response = _login(admin).post(_create_url(), data)
        content = response.content.decode()

        assert response.status_code == 200
        assert 'value="CLI-777"' in content
        assert 'value="3001234567"' in content
        assert NAME_ERROR_MESSAGE in content
        assert not Client.objects.exists()

    def test_price_list_selection_preserved_after_rejection(self) -> None:
        admin = _admin_with("customers.create")
        other = PriceListFactory(name="Lista Conservada")
        data = _create_data(business_name="", price_list=str(other.pk))

        response = _login(admin).post(_create_url(), data)
        content = response.content.decode()

        assert response.status_code == 200
        assert f'<option value="{other.pk}" selected>' in content
        assert not Client.objects.exists()


class TestCreateNavigation:
    """Back affordance keeps the flow inside Gestión de clientes."""

    def test_back_link_points_to_admin_list(self) -> None:
        admin = _admin_with("customers.create")

        response = _login(admin).get(_create_url())
        content = response.content.decode()

        assert reverse("customers:admin_list") in content


class TestHttpBehavior:
    """HTTP semantics: GET only presents the form, POST creates."""

    def test_get_does_not_create_a_client(self) -> None:
        admin = _admin_with("customers.create")

        _login(admin).get(_create_url())

        assert not Client.objects.exists()

    def test_form_declares_post_with_csrf(self) -> None:
        admin = _admin_with("customers.create")

        response = _login(admin).get(_create_url())
        content = response.content.decode()

        assert 'method="post"' in content
        assert 'name="csrfmiddlewaretoken"' in content

    def test_get_renders_form_without_creating_a_client(self) -> None:
        admin = _admin_with("customers.create")

        response = _login(admin).get(_create_url())

        assert response.status_code == 200
        assert not Client.objects.exists()


class TestContactFieldValidation:
    """Invalid NIT/phone values fail inline (BR-017) on create too."""

    def test_invalid_phone_shows_inline_error_and_does_not_persist(self) -> None:
        admin = _admin_with("customers.create")

        response = _login(admin).post(_create_url(), _create_data(phone="300999"))
        content = response.content.decode()

        assert response.status_code == 200
        assert PHONE_INVALID_MESSAGE in content
        assert "Traceback" not in content
        assert not Client.objects.exists()

    def test_invalid_nit_shows_inline_error_and_does_not_persist(self) -> None:
        admin = _admin_with("customers.create")

        response = _login(admin).post(_create_url(), _create_data(nit="900123456-7"))
        content = response.content.decode()

        assert response.status_code == 200
        assert NIT_INVALID_MESSAGE in content
        assert "Traceback" not in content
        assert not Client.objects.exists()

    def test_valid_phone_and_nit_persist_normalized(self) -> None:
        admin = _admin_with("customers.create")

        response = _login(admin).post(
            _create_url(),
            _create_data(phone="300-765-4321", nit="900.123.456-8"),
        )

        assert response.status_code == 302
        created = Client.objects.get()
        assert created.phone == "+573007654321"
        assert created.nit == "9001234568"


def _page_html(response: HttpResponse) -> str:
    """Return the response body as text."""
    return response.content.decode()


_DIVIPOLA_PAYLOAD_RE = re.compile(
    r'<script[^>]*id="divipola-territories"[^>]*>(.*?)</script>', re.DOTALL
)


def _catalog_from_page(html: str) -> dict[str, list[str]]:
    """Return the catalog the page ships, decoded the way a browser decodes it.

    ``json_script`` escapes non-ASCII and HTML-significant characters as
    ``\\uXXXX``, so the raw markup holds ``BOGOT\\u00c1, D.C.`` where the
    browser's ``JSON.parse`` yields ``BOGOTÁ, D.C.``. Parsing here instead of
    matching escaped text keeps the assertion on what the cascade will actually
    receive.
    """
    match = _DIVIPOLA_PAYLOAD_RE.search(html)
    assert match is not None, "the page must ship the catalog for the cascade"
    return cast(dict[str, list[str]], json.loads(match.group(1)))


class TestLocationCascadeFromCreateScreen:
    """The cascading location inputs, exercised through /clientes/nuevo/.

    This is the functional proof for T04, so every assertion goes through the
    real create screen: the GET renders what the browser will run, and the POST
    is the one the form actually submits. What the cascade *does* in a browser
    (filter the municipality list as the department is picked) has no DOM here,
    so the filtering is pinned where it is decided - the in-memory catalog the
    page ships - and the ARIA/keyboard wiring that drives it is asserted from
    the same HTML a browser would receive.
    """

    def test_create_url_is_the_new_client_screen(self) -> None:
        assert _create_url() == "/clientes/nuevo/"

    def test_get_renders_the_cascade_off_the_in_memory_catalog(self) -> None:
        html = _page_html(_login(_admin_with("customers.create")).get(_create_url()))

        # The whole catalog travels with the page: no request, no API.
        assert 'id="divipola-territories"' in html
        catalog = _catalog_from_page(html)
        assert sum(len(municipalities) for municipalities in catalog.values()) == 1122
        assert catalog["BOGOTÁ, D.C."] == ["BOGOTÁ, D.C."]
        assert "MEDELLÍN" in catalog["ANTIOQUIA"]
        assert "ZIPAQUIRÁ" in catalog["CUNDINAMARCA"]

    def test_get_offers_every_department_as_a_suggestion(self) -> None:
        html = _page_html(_login(_admin_with("customers.create")).get(_create_url()))

        assert "catalog: JSON.parse(" in html
        catalog = _catalog_from_page(html)
        assert len(catalog) == 33
        for department in ("ANTIOQUIA", "CUNDINAMARCA", "QUINDÍO", "VICHADA"):
            assert department in catalog

    def test_both_inputs_are_comboboxes_wired_to_one_cascade(self) -> None:
        html = _page_html(_login(_admin_with("customers.create")).get(_create_url()))

        assert 'role="combobox"' in html
        assert html.count('role="combobox"') == 2, "one combobox per location field"
        assert 'name="department"' in html
        assert 'name="municipality"' in html
        # The municipality list is derived from the chosen department, not from
        # a flat list: same name, two different option sets.
        assert "municipalityOptions" in html
        assert "this.catalog[this.pickedDepartment]" in html
        # Typing in the department drops a municipality picked for the old one.
        assert "this.municipality = ''" in html

    def test_municipality_is_unavailable_until_a_department_is_chosen(self) -> None:
        html = _page_html(_login(_admin_with("customers.create")).get(_create_url()))

        assert 'x-bind:disabled="!department.trim()"' in html
        assert "Selecciona primero el departamento" in html

    def test_department_is_offered_before_municipality(self) -> None:
        """A cascade that lists the dependent field first is not a cascade."""
        html = _page_html(_login(_admin_with("customers.create")).get(_create_url()))

        assert html.index('name="department"') < html.index('name="municipality"')

    def test_submitting_a_valid_pair_persists_the_catalog_spelling(self) -> None:
        admin = _admin_with("customers.create")

        response = _login(admin).post(
            _create_url(),
            _create_data(department="antioquia", municipality="medellin"),
        )

        assert response.status_code == 302
        created = Client.objects.get()
        assert created.department == "ANTIOQUIA"
        assert created.municipality == "MEDELLÍN"

    def test_submitting_a_municipality_without_a_department_is_rejected(
        self,
    ) -> None:
        response = _login(_admin_with("customers.create")).post(
            _create_url(), _create_data(municipality="MEDELLÍN")
        )
        html = _page_html(response)

        assert response.status_code == 200
        assert MUNICIPALITY_WITHOUT_DEPARTMENT_MESSAGE in html
        assert "Traceback" not in html
        assert not Client.objects.exists()

    def test_submitting_a_cross_department_municipality_is_rejected(self) -> None:
        response = _login(_admin_with("customers.create")).post(
            _create_url(),
            _create_data(department="CUNDINAMARCA", municipality="MEDELLÍN"),
        )
        html = _page_html(response)

        assert response.status_code == 200
        assert "no pertenece al departamento" in html
        assert not Client.objects.exists()

    def test_submitting_an_unknown_department_is_rejected(self) -> None:
        response = _login(_admin_with("customers.create")).post(
            _create_url(), _create_data(department="ANTIOQUIAYA")
        )
        html = _page_html(response)

        assert response.status_code == 200
        assert "no existe en el catálogo DIVIPOLA" in html
        assert not Client.objects.exists()

    def test_rejected_post_keeps_both_typed_values_for_correction(self) -> None:
        """The combobox values are re-rendered, so a rejected POST does not
        wipe what the Administrator picked."""
        response = _login(_admin_with("customers.create")).post(
            _create_url(),
            _create_data(department="CUNDINAMARCA", municipality="MEDELLÍN"),
        )
        html = _page_html(response)

        assert 'value="CUNDINAMARCA"' in html
        assert 'value="MEDELLÍN"' in html

    def test_department_only_submits_without_a_municipality(self) -> None:
        response = _login(_admin_with("customers.create")).post(
            _create_url(), _create_data(department="VICHADA")
        )

        assert response.status_code == 302
        created = Client.objects.get()
        assert created.department == "VICHADA"
        assert created.municipality == ""
