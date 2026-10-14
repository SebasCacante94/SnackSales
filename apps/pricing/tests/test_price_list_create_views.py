"""Tests for the Administrator price-list create screen (pricing:create, T04).

The "Nueva lista de precios" flow at ``/listas-de-precios/nueva/``, gated by
``price_lists.create`` and rendered inside the Application Shell with
``active_nav = "pricing:admin_list"``. The form exposes exactly two editable
fields - a required name and an optional free-form code (FR-026) - and
``is_active``/``is_default`` are never fields, so a tampered POST cannot create
a list in any state other than the domain's own "always active, never default"
(``create_pricelist``).

The create screen is the only one that shows the active-quota occupancy,
because it is the only one where the answer changes what is possible: at
``MAX_ACTIVE_PRICELISTS``/``MAX_ACTIVE_PRICELISTS`` the submit is disabled
preventively and the page says why. That block is UX, not enforcement - a POST
that reaches the screen with a full quota is still rejected by
``create_pricelist`` with ``PriceListMaxActiveError`` and presented inline, so
the service stays the authority, and the screen offers no "create it inactive"
back door.

Success is POST -> redirect -> GET to ``pricing:detail`` with a confirmation
message; domain rejections re-render the same page with inline errors
preserving the submitted values. The audit row is the service's, never the
view's.

The test database always contains the one active default list seeded by data
migration ``0005``, and the default list counts toward the quota, so the quota
helpers here fill the remaining slots with ``PriceListFactory`` instead of
deleting the seed.
"""

import re
from typing import cast

import pytest
from django.test import Client as DjangoTestClient
from django.urls import reverse

from apps.accounts.models import User
from apps.accounts.tests.factories import AdminFactory
from apps.audit.models import AuditLog
from apps.pricing.models import MAX_ACTIVE_PRICELISTS, PriceList
from apps.pricing.tests.factories import PriceListFactory
from apps.pricing.tests.http_auth import _admin_with, _login

pytestmark = pytest.mark.django_db

_ACTIVE_NAV_RE = re.compile(r'<main id="main-content"[^>]*\sdata-active-nav="([^"]*)"')

NAME_ERROR_MESSAGE = "El nombre de la lista de precios es obligatorio."
SUCCESS_MESSAGE = "Lista de precios creada correctamente."

NEW_NAME = "Lista Mayorista Papel"


def _create_url() -> str:
    return reverse("pricing:create")


def _detail_url(pk: object) -> str:
    return reverse("pricing:detail", args=[pk])


def _create_data(**overrides: object) -> dict[str, object]:
    """Return valid create POST data, overridable per field."""
    data: dict[str, object] = {"name": NEW_NAME, "code": ""}
    data.update(overrides)
    return data


def _fill_quota() -> int:
    """Fill the active quota and return the resulting active count.

    The seeded default list is one active list, so ``MAX_ACTIVE_PRICELISTS - 1``
    more reach the ceiling. An inactive list is created as well: it must
    consume no quota, which is exactly what the count below proves.
    """
    PriceListFactory(is_active=False)
    for index in range(MAX_ACTIVE_PRICELISTS - 1):
        PriceListFactory(name=f"Ocupada {index}")
    return PriceList.objects.filter(is_active=True).count()


def _submit_tag(markup: str, label: str) -> str:
    """Return the opening tag of the button whose text is exactly ``label``.

    The templates wrap long attributes across lines (following the
    Clients/Products form style), so ``disabled`` never sits next to the label
    in the raw markup. Scoping to that button's own opening tag is what makes
    "the submit is disabled" an assertion about the submit and not about
    anything else on the page.
    """
    match = re.search(
        rf"<button\b[^>]*>\s*{re.escape(label)}\s*</button>", markup, re.DOTALL
    )
    assert match is not None, f"No button labelled {label!r} was rendered"
    return markup[match.start() : markup.index(">", match.start()) + 1]


def _input_value(markup: str, field: str) -> str:
    """Return the rendered value of the text input named ``field``.

    Reading the value from the input's own tag is what makes the
    value-preservation assertions about the field the Administrator typed into,
    instead of about any occurrence of the string somewhere on the page.
    """
    match = re.search(rf'<input\b[^>]*\bname="{field}"[^>]*>', markup)
    assert match is not None, f"No input named {field!r} was rendered"
    value = re.search(r'value="([^"]*)"', match.group())
    return value.group(1) if value else ""


class TestCreatePermissions:
    """Access is gated by the ``price_lists.create`` catalog permission."""

    def test_create_permission_holder_can_reach_form(self) -> None:
        admin = _admin_with("price_lists.create")

        response = _login(admin).get(_create_url())

        assert response.status_code == 200

    def test_missing_price_lists_create_is_forbidden(self) -> None:
        admin = _admin_with("price_lists.view", "price_lists.update")

        response = _login(admin).get(_create_url())

        assert response.status_code == 403

    def test_user_without_any_catalog_permission_is_forbidden(self) -> None:
        response = _login(_admin_with()).get(_create_url())

        assert response.status_code == 403

    def test_anonymous_redirects_to_login(self) -> None:
        response = DjangoTestClient().get(_create_url())

        assert response.status_code == 302
        assert "login" in response["Location"]

    def test_anonymous_post_redirects_to_login(self) -> None:
        response = DjangoTestClient().post(_create_url(), _create_data())

        assert response.status_code == 302
        assert "login" in response["Location"]
        assert not PriceList.objects.filter(name=NEW_NAME).exists()

    def test_post_without_the_codename_is_forbidden(self) -> None:
        admin = _admin_with("price_lists.view")

        response = _login(admin).post(_create_url(), _create_data())

        assert response.status_code == 403
        assert not PriceList.objects.filter(name=NEW_NAME).exists()

    def test_superuser_is_denied_the_business_form(self) -> None:
        """The technical superuser never reaches a business screen (ADR 0014)."""
        response = _login(cast(User, AdminFactory())).get(_create_url())

        assert response.status_code == 302
        assert response["Location"] == reverse("admin:index")


class TestCreatePlacement:
    """The screen lives in the shell, on the module's own sidebar item."""

    def test_renders_inside_application_shell(self) -> None:
        admin = _admin_with("price_lists.create")

        response = _login(admin).get(_create_url())
        content = response.content.decode()

        assert 'class="shell-sidebar' in content
        assert 'class="shell-header' in content
        assert content.count("<main") == 1

    def test_page_declares_active_nav_and_page_title(self) -> None:
        admin = _admin_with("price_lists.create")

        content = _login(admin).get(_create_url()).content.decode()

        match = _ACTIVE_NAV_RE.search(content)
        assert match is not None
        assert match.group(1) == "pricing:admin_list"
        assert 'data-page-title="Crear lista de precios"' in content

    def test_sidebar_item_for_the_module_is_highlighted(
        self, administrador: User
    ) -> None:
        content = _login(administrador).get(_create_url()).content.decode()

        assert 'data-nav-name="pricing:admin_list"' in content
        assert content.count('data-nav-name="pricing:admin_list"') == 1

    def test_back_link_returns_to_the_module_list(self) -> None:
        admin = _admin_with("price_lists.create")

        content = _login(admin).get(_create_url()).content.decode()

        assert f'href="{reverse("pricing:admin_list")}"' in content
        assert "Volver a Gestión de listas de precios" in content

    def test_cancel_action_links_back_to_the_module_list(self) -> None:
        admin = _admin_with("price_lists.create")

        content = _login(admin).get(_create_url()).content.decode()

        assert "Cancelar" in content
        assert reverse("pricing:admin_list") in content


class TestCreateFormRender:
    """The rendered form exposes the creation contract and nothing more."""

    def test_both_editable_fields_are_present(self) -> None:
        admin = _admin_with("price_lists.create")

        content = _login(admin).get(_create_url()).content.decode()

        assert 'name="csrfmiddlewaretoken"' in content
        for name in ("name", "code"):
            assert f'name="{name}"' in content, name

    def test_name_is_marked_required_and_code_is_optional(self) -> None:
        admin = _admin_with("price_lists.create")

        content = _login(admin).get(_create_url()).content.decode()

        assert 'for="id_name"' in content
        assert 'for="id_code"' in content
        assert '<span class="text-red-600" aria-hidden="true">*</span>' in content
        assert "(opcional)" in content

    def test_lifecycle_flags_are_never_form_fields(self) -> None:
        admin = _admin_with("price_lists.create")

        content = _login(admin).get(_create_url()).content.decode()

        assert 'name="is_active"' not in content
        assert 'name="is_default"' not in content
        assert 'name="status"' not in content
        assert 'type="checkbox"' not in content

    def test_form_posts_with_csrf(self) -> None:
        admin = _admin_with("price_lists.create")

        content = _login(admin).get(_create_url()).content.decode()

        assert 'method="post"' in content
        assert 'name="csrfmiddlewaretoken"' in content

    def test_name_is_not_restricted_to_unique_values(self) -> None:
        """Two lists may share a name: the model imposes no uniqueness.

        The screen must not invent the rule either, so a duplicate name is
        accepted by the domain and by the form alike.
        """
        admin = _admin_with("price_lists.create")
        PriceListFactory(name=NEW_NAME)

        response = _login(admin).post(_create_url(), _create_data())

        assert response.status_code == 302
        assert PriceList.objects.filter(name=NEW_NAME).count() == 2

    def test_code_accepts_any_free_form_text(self) -> None:
        """FR-026 leaves the code format undecided: no validation, any text."""
        admin = _admin_with("price_lists.create")

        response = _login(admin).post(
            _create_url(), _create_data(code="mayorista papel / 2026")
        )

        assert response.status_code == 302
        assert PriceList.objects.get(name=NEW_NAME).code == "mayorista papel / 2026"


class TestCreateQuotaIndicator:
    """Occupancy is a domain fact, and the create screen is where it bites."""

    def test_indicator_counts_the_seeded_default_as_one_active_list(self) -> None:
        admin = _admin_with("price_lists.create")

        content = _login(admin).get(_create_url()).content.decode()

        assert f"1 de {MAX_ACTIVE_PRICELISTS} listas activas" in content

    def test_indicator_counts_only_active_lists(self) -> None:
        admin = _admin_with("price_lists.create")
        PriceListFactory()
        PriceListFactory(is_active=False)

        content = _login(admin).get(_create_url()).content.decode()

        assert f"2 de {MAX_ACTIVE_PRICELISTS} listas activas" in content

    def test_indicator_reports_a_full_quota(self) -> None:
        admin = _admin_with("price_lists.create")
        _fill_quota()

        content = _login(admin).get(_create_url()).content.decode()

        assert (
            f"{MAX_ACTIVE_PRICELISTS} de {MAX_ACTIVE_PRICELISTS} listas activas"
            in content
        )

    def test_available_quota_leaves_the_submit_usable(self) -> None:
        admin = _admin_with("price_lists.create")
        PriceListFactory()

        content = _login(admin).get(_create_url()).content.decode()

        assert "disabled" not in _submit_tag(content, "Crear lista")


class TestCreateQuotaFull:
    """A full quota is announced before submitting, and enforced on the POST."""

    def test_full_quota_disables_the_submit_and_says_why(self) -> None:
        admin = _admin_with("price_lists.create")
        _fill_quota()

        content = _login(admin).get(_create_url()).content.decode()

        assert "disabled" in _submit_tag(content, "Crear lista")
        # The exact phrase the spec's quota contract quotes: "at 5/5 the create
        # screen shows 'cupo agotado' and disables the submit preventively".
        assert "cupo agotado" in content
        assert "Desactiva una lista antes de crear otra" in content

    def test_full_quota_screen_offers_no_inactive_bypass(self) -> None:
        """No "create it inactive" affordance: it would bypass the ceiling."""
        admin = _admin_with("price_lists.create")
        _fill_quota()

        content = _login(admin).get(_create_url()).content.decode()

        assert 'name="is_active"' not in content
        assert 'type="checkbox"' not in content
        assert "<select" not in content

    def test_direct_post_at_full_quota_is_rejected_with_the_domain_message(
        self,
    ) -> None:
        admin = _admin_with("price_lists.create")
        _fill_quota()

        response = _login(admin).post(_create_url(), _create_data())
        content = response.content.decode()

        assert response.status_code == 200
        assert "No se pueden tener más de 5 listas de precios activas" in content
        assert "Traceback" not in content
        assert not PriceList.objects.filter(name=NEW_NAME).exists()

    def test_rejected_full_quota_post_creates_no_sixth_active_list(self) -> None:
        admin = _admin_with("price_lists.create")
        active_before = _fill_quota()

        _login(admin).post(_create_url(), _create_data())

        assert PriceList.objects.filter(is_active=True).count() == active_before

    def test_rejected_full_quota_post_creates_no_row_at_all(self) -> None:
        """A rejection must not leak a row, active or inactive (story 43)."""
        admin = _admin_with("price_lists.create")
        _fill_quota()
        total_before = PriceList.objects.count()

        _login(admin).post(_create_url(), _create_data())

        assert PriceList.objects.count() == total_before

    def test_rejected_full_quota_post_preserves_the_submitted_values(self) -> None:
        admin = _admin_with("price_lists.create")
        _fill_quota()

        content = (
            _login(admin)
            .post(_create_url(), _create_data(name=NEW_NAME, code="MAY-01"))
            .content.decode()
        )

        assert _input_value(content, "name") == NEW_NAME
        assert _input_value(content, "code") == "MAY-01"

    def test_a_freed_slot_lets_creation_succeed_again(self) -> None:
        """The block is the ceiling, not a one-way door: deactivating frees it."""
        admin = _admin_with("price_lists.create")
        _fill_quota()
        freed = PriceList.objects.get(name="Ocupada 0")
        freed.is_active = False
        freed.save(update_fields=["is_active"])

        response = _login(admin).post(_create_url(), _create_data())

        assert response.status_code == 302
        assert PriceList.objects.filter(name=NEW_NAME, is_active=True).exists()


class TestCreateSuccess:
    """A valid POST persists through create_pricelist and PRG-redirects."""

    def test_successful_create_persists_an_active_list(self) -> None:
        admin = _admin_with("price_lists.create")

        response = _login(admin).post(_create_url(), _create_data())

        assert response.status_code == 302
        created = PriceList.objects.get(name=NEW_NAME)
        assert created.is_active is True

    def test_created_list_is_never_the_default(self) -> None:
        admin = _admin_with("price_lists.create")

        _login(admin).post(_create_url(), _create_data())

        assert PriceList.objects.get(name=NEW_NAME).is_default is False

    def test_seeded_default_list_stays_the_only_default(self) -> None:
        admin = _admin_with("price_lists.create")

        _login(admin).post(_create_url(), _create_data())

        assert PriceList.objects.filter(is_default=True).count() == 1

    def test_surrounding_whitespace_is_stripped_from_name_and_code(self) -> None:
        admin = _admin_with("price_lists.create")

        response = _login(admin).post(
            _create_url(), _create_data(name=f"  {NEW_NAME}  ", code="  MAY-01  ")
        )

        assert response.status_code == 302
        created = PriceList.objects.get(name=NEW_NAME)
        assert created.code == "MAY-01"

    def test_missing_code_stores_the_empty_default(self) -> None:
        admin = _admin_with("price_lists.create")

        response = _login(admin).post(_create_url(), {"name": NEW_NAME})

        assert response.status_code == 302
        assert PriceList.objects.get(name=NEW_NAME).code == ""

    def test_tampered_lifecycle_flags_are_ignored(self) -> None:
        admin = _admin_with("price_lists.create")

        response = _login(admin).post(
            _create_url(),
            _create_data(is_active=False, is_default=True, status="inactive"),
        )

        assert response.status_code == 302
        created = PriceList.objects.get(name=NEW_NAME)
        assert created.is_active is True
        assert created.is_default is False

    def test_redirect_points_to_the_new_list_detail(self) -> None:
        admin = _admin_with("price_lists.create")

        response = _login(admin).post(_create_url(), _create_data())

        created = PriceList.objects.get(name=NEW_NAME)
        assert response["Location"].endswith(_detail_url(created.pk))

    def test_confirmation_message_appears_after_redirect(self) -> None:
        admin = _admin_with("price_lists.create", "price_lists.view")
        http = _login(admin)

        response = http.post(_create_url(), _create_data())
        followed = http.get(response["Location"])

        assert SUCCESS_MESSAGE in followed.content.decode()

    def test_price_list_created_audit_row_emitted_exactly_once(self) -> None:
        admin = _admin_with("price_lists.create")

        response = _login(admin).post(_create_url(), _create_data())

        assert response.status_code == 302
        created = PriceList.objects.get(name=NEW_NAME)
        rows = AuditLog.objects.filter(
            action=AuditLog.Action.PRICE_LIST_CREATED,
            entity_type="pricing.pricelist",
            entity_id=created.pk,
        )
        assert rows.count() == 1
        assert rows.get().user_id == admin.pk


class TestCreateRejection:
    """A rejected save re-renders inline, preserving the submitted values."""

    def test_blank_name_shows_the_domain_message_inline_and_creates_nothing(
        self,
    ) -> None:
        admin = _admin_with("price_lists.create")

        response = _login(admin).post(_create_url(), _create_data(name=""))
        content = response.content.decode()

        assert response.status_code == 200
        assert NAME_ERROR_MESSAGE in content
        assert "Traceback" not in content
        assert not PriceList.objects.filter(name="").exists()

    def test_whitespace_only_name_shows_the_domain_message_inline(self) -> None:
        admin = _admin_with("price_lists.create")

        response = _login(admin).post(_create_url(), _create_data(name="   "))
        content = response.content.decode()

        assert response.status_code == 200
        assert NAME_ERROR_MESSAGE in content
        assert not PriceList.objects.filter(name="   ").exists()

    def test_name_error_is_attached_to_the_name_field(self) -> None:
        admin = _admin_with("price_lists.create")

        content = (
            _login(admin).post(_create_url(), _create_data(name="")).content.decode()
        )

        assert 'for="id_name"' in content
        assert NAME_ERROR_MESSAGE in content

    def test_entered_data_preserved_after_name_rejection(self) -> None:
        admin = _admin_with("price_lists.create")

        content = (
            _login(admin)
            .post(_create_url(), _create_data(name="", code="MAY-777"))
            .content.decode()
        )

        assert _input_value(content, "code") == "MAY-777"
        assert NAME_ERROR_MESSAGE in content
        assert not PriceList.objects.filter(code="MAY-777").exists()


class TestCreateHttpBehavior:
    """HTTP semantics: GET only presents the form, POST creates."""

    def test_get_does_not_create_a_price_list(self) -> None:
        admin = _admin_with("price_lists.create")

        _login(admin).get(_create_url())

        assert not PriceList.objects.filter(name=NEW_NAME).exists()

    def test_oversized_name_is_rejected_by_the_form(self) -> None:
        """Shape validation stays in the form (the model's max_length)."""
        admin = _admin_with("price_lists.create")

        response = _login(admin).post(_create_url(), _create_data(name="x" * 201))

        assert response.status_code == 200
        assert not PriceList.objects.filter(name__startswith="xxx").exists()
