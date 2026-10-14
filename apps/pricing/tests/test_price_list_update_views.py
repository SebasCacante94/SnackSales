"""Tests for the Administrator price-list edit screen (pricing:update, T04).

The "Editar lista de precios" flow at ``/listas-de-precios/<uuid>/editar/``,
gated by ``price_lists.update`` and rendered inside the Application Shell with
``active_nav = "pricing:admin_list"``. The GET preloads the list's current
name and code; those are the only two editable fields, so ``is_active`` and
``is_default`` are never form fields and a tampered POST cannot move a list's
state or its default role. That is not just a form decision: ``update_pricelist``
saves ``name``/``code`` with ``update_fields`` and the state has its own
operations (the ticket 06 endpoints and ``set_default_pricelist``), so the two
screens can never disagree about who owns a flag.

Both active and inactive lists are editable, the default list included: editing
a name or a code is data hygiene, not a state change, and the screen writes
only what the form exposes. The screen shows no quota occupancy, because
editing never changes the active count.

Success is POST -> redirect -> GET to ``pricing:detail`` with a confirmation
message; the domain rejection re-renders the same page with the service's
message inline and the submitted values preserved. The per-field
``PRICE_LIST_UPDATED`` audit rows are the service's, never the view's.
"""

import re
from typing import cast
from uuid import uuid4

import pytest
from django.test import Client as DjangoTestClient
from django.urls import reverse

from apps.accounts.models import User
from apps.accounts.tests.factories import AdminFactory
from apps.audit.models import AuditLog
from apps.pricing.models import PriceList
from apps.pricing.tests.factories import PriceListFactory
from apps.pricing.tests.http_auth import _admin_with, _login

pytestmark = pytest.mark.django_db

_ACTIVE_NAV_RE = re.compile(r'<main id="main-content"[^>]*\sdata-active-nav="([^"]*)"')

NAME_ERROR_MESSAGE = "El nombre de la lista de precios es obligatorio."
SUCCESS_MESSAGE = "Lista de precios actualizada correctamente."

UPDATED_NAME = "Lista Mayorista Papel Premium"


def _update_url(pk: object) -> str:
    return reverse("pricing:update", args=[pk])


def _detail_url(pk: object) -> str:
    return reverse("pricing:detail", args=[pk])


def _update_data(**overrides: object) -> dict[str, object]:
    """Return valid update POST data, overridable per field."""
    data: dict[str, object] = {"name": UPDATED_NAME, "code": "MAY-02"}
    data.update(overrides)
    return data


def _edited(**overrides: object) -> tuple[PriceList, str]:
    """Return a PriceList to edit plus the edit URL, as this test needs them.

    ``cast`` because factory_boy's stubs type the call as returning the factory
    class, while the instance it builds is a ``PriceList``.
    """
    price_list = cast(PriceList, PriceListFactory(**overrides))
    return price_list, _update_url(price_list.pk)


def _input_value(content: str, field: str) -> str:
    """Return the rendered value of the text input named ``field``.

    Reading the value from the input's own tag is what makes the preload and
    the value-preservation assertions about the field the Administrator sees,
    instead of about any occurrence of the string somewhere on the page.
    """
    match = re.search(rf'<input\b[^>]*\bname="{field}"[^>]*>', content)
    assert match is not None, f"No input named {field!r} was rendered"
    value = re.search(r'value="([^"]*)"', match.group())
    return value.group(1) if value else ""


class TestUpdatePermissions:
    """Access is gated by the ``price_lists.update`` catalog permission."""

    def test_update_permission_holder_can_reach_form(self) -> None:
        admin = _admin_with("price_lists.update")

        response = _login(admin).get(_edited()[1])

        assert response.status_code == 200

    def test_missing_price_lists_update_is_forbidden(self) -> None:
        admin = _admin_with("price_lists.view", "price_lists.create")

        response = _login(admin).get(_edited()[1])

        assert response.status_code == 403

    def test_user_without_any_catalog_permission_is_forbidden(self) -> None:
        response = _login(_admin_with()).get(_edited()[1])

        assert response.status_code == 403

    def test_anonymous_redirects_to_login(self) -> None:
        response = DjangoTestClient().get(_edited()[1])

        assert response.status_code == 302
        assert "login" in response["Location"]

    def test_post_without_the_codename_is_forbidden(self) -> None:
        admin = _admin_with("price_lists.create")
        price_list = PriceListFactory(name="Sin permiso")

        response = _login(admin).post(_update_url(price_list.pk), _update_data())

        assert response.status_code == 403
        price_list.refresh_from_db()
        assert price_list.name == "Sin permiso"

    def test_superuser_is_denied_the_business_form(self) -> None:
        """The technical superuser never reaches a business screen (ADR 0014)."""
        response = _login(cast(User, AdminFactory())).get(_edited()[1])

        assert response.status_code == 302
        assert response["Location"] == reverse("admin:index")


class TestUpdatePlacement:
    """The screen lives in the shell, on the module's own sidebar item."""

    def test_renders_inside_application_shell(self) -> None:
        admin = _admin_with("price_lists.update")

        response = _login(admin).get(_edited()[1])
        content = response.content.decode()

        assert 'class="shell-sidebar' in content
        assert 'class="shell-header' in content
        assert content.count("<main") == 1

    def test_page_declares_active_nav_and_page_title(self) -> None:
        admin = _admin_with("price_lists.update")

        content = _login(admin).get(_edited()[1]).content.decode()

        match = _ACTIVE_NAV_RE.search(content)
        assert match is not None
        assert match.group(1) == "pricing:admin_list"
        assert 'data-page-title="Editar lista de precios"' in content

    def test_sidebar_item_for_the_module_is_highlighted(
        self, administrador: User
    ) -> None:
        content = _login(administrador).get(_edited()[1]).content.decode()

        assert 'data-nav-name="pricing:admin_list"' in content
        assert content.count('data-nav-name="pricing:admin_list"') == 1

    def test_back_link_returns_to_the_module_list(self) -> None:
        admin = _admin_with("price_lists.update")

        content = _login(admin).get(_edited()[1]).content.decode()

        assert f'href="{reverse("pricing:admin_list")}"' in content
        assert "Volver a Gestión de listas de precios" in content

    def test_cancel_action_links_back_to_the_list_detail(self) -> None:
        admin = _admin_with("price_lists.update")
        price_list, url = _edited()

        content = _login(admin).get(url).content.decode()

        assert "Cancelar" in content
        assert _detail_url(price_list.pk) in content


class TestUpdateFormRender:
    """The form preloads the list and exposes the edit contract, nothing more."""

    def test_form_preloads_the_current_name_and_code(self) -> None:
        admin = _admin_with("price_lists.update")
        price_list = PriceListFactory(name="Lista Actual", code="ACT-01")

        content = _login(admin).get(_update_url(price_list.pk)).content.decode()

        assert _input_value(content, "name") == price_list.name
        assert _input_value(content, "code") == price_list.code

    def test_empty_code_is_preloaded_as_empty(self) -> None:
        """An optional code must not pre-fill a placeholder that would be saved."""
        admin = _admin_with("price_lists.update")
        price_list = PriceListFactory(code="")

        content = _login(admin).get(_update_url(price_list.pk)).content.decode()

        assert _input_value(content, "code") == ""

    def test_both_editable_fields_are_present(self) -> None:
        admin = _admin_with("price_lists.update")

        content = _login(admin).get(_edited()[1]).content.decode()

        assert 'name="csrfmiddlewaretoken"' in content
        for name in ("name", "code"):
            assert f'name="{name}"' in content, name

    def test_lifecycle_flags_are_never_form_fields(self) -> None:
        admin = _admin_with("price_lists.update")

        content = _login(admin).get(_edited()[1]).content.decode()

        assert 'name="is_active"' not in content
        assert 'name="is_default"' not in content
        assert 'name="status"' not in content
        assert 'type="checkbox"' not in content

    def test_form_posts_with_csrf(self) -> None:
        admin = _admin_with("price_lists.update")

        content = _login(admin).get(_edited()[1]).content.decode()

        assert 'method="post"' in content
        assert 'name="csrfmiddlewaretoken"' in content

    def test_no_quota_occupancy_is_shown(self) -> None:
        """Editing cannot change the active count, so it shows no occupancy."""
        admin = _admin_with("price_lists.update")

        content = _login(admin).get(_edited()[1]).content.decode()

        assert "listas activas" not in content

    def test_inactive_list_is_editable_and_says_it_is_inactive(self) -> None:
        """An inactive list is data being prepared, never read-only."""
        admin = _admin_with("price_lists.update")
        _, url = _edited(name="Lista Apagada", is_active=False)

        content = _login(admin).get(url).content.decode()

        assert 'name="name"' in content
        assert "Inactiva" in content

    def test_default_list_is_editable(self) -> None:
        """The default list is untouchable only as to state and default role.

        Renaming it is data hygiene: the blocking rules (BR-013/BR-014) protect
        its *state* and its default role, and those live behind the state
        endpoints, never behind this screen.
        """
        admin = _admin_with("price_lists.update")
        default = PriceList.objects.get(is_default=True)

        response = _login(admin).get(_update_url(default.pk))

        assert response.status_code == 200
        assert 'name="name"' in response.content.decode()


class TestUpdateSuccess:
    """A valid POST persists through update_pricelist and PRG-redirects."""

    def test_successful_update_persists_the_edited_fields(self) -> None:
        admin = _admin_with("price_lists.update")
        price_list = PriceListFactory(name="Lista Anterior", code="ANT-01")

        response = _login(admin).post(
            _update_url(price_list.pk),
            _update_data(name=UPDATED_NAME, code="MAY-02"),
        )

        assert response.status_code == 302
        price_list.refresh_from_db()
        assert price_list.name == UPDATED_NAME
        assert price_list.code == "MAY-02"

    def test_code_can_be_cleared(self) -> None:
        admin = _admin_with("price_lists.update")
        price_list = PriceListFactory(code="MAY-01")

        response = _login(admin).post(_update_url(price_list.pk), _update_data(code=""))

        assert response.status_code == 302
        price_list.refresh_from_db()
        assert price_list.code == ""

    def test_surrounding_whitespace_is_stripped(self) -> None:
        admin = _admin_with("price_lists.update")
        price_list = PriceListFactory(name="Lista Anterior")

        response = _login(admin).post(
            _update_url(price_list.pk),
            _update_data(name=f"  {UPDATED_NAME}  ", code="  MAY-02  "),
        )

        assert response.status_code == 302
        price_list.refresh_from_db()
        assert price_list.name == UPDATED_NAME
        assert price_list.code == "MAY-02"

    def test_active_state_is_untouched_by_an_edit(self) -> None:
        admin = _admin_with("price_lists.update")
        price_list, url = _edited(is_active=True)

        _login(admin).post(url, _update_data())

        price_list.refresh_from_db()
        assert price_list.is_active is True

    def test_inactive_list_stays_inactive_after_an_edit(self) -> None:
        admin = _admin_with("price_lists.update")
        price_list, url = _edited(is_active=False)

        _login(admin).post(url, _update_data())

        price_list.refresh_from_db()
        assert price_list.is_active is False
        assert price_list.name == UPDATED_NAME

    def test_default_role_is_untouched_by_an_edit(self) -> None:
        """Editing the one seeded default list never demotes it.

        Promoting another list is ``set_default_pricelist``'s exclusive job
        (ticket 06), so this screen must not be a second way to do it.
        """
        admin = _admin_with("price_lists.update")
        default = PriceList.objects.get(is_default=True)

        response = _login(admin).post(_update_url(default.pk), _update_data())

        assert response.status_code == 302
        default.refresh_from_db()
        assert default.name == UPDATED_NAME
        assert default.is_default is True
        assert PriceList.objects.filter(is_default=True).count() == 1

    def test_tampered_is_active_is_ignored(self) -> None:
        admin = _admin_with("price_lists.update")
        price_list, url = _edited(is_active=False)

        response = _login(admin).post(
            url, _update_data(is_active=True, status="activa")
        )

        assert response.status_code == 302
        price_list.refresh_from_db()
        assert price_list.is_active is False

    def test_tampered_is_default_is_ignored(self) -> None:
        admin = _admin_with("price_lists.update")
        default = PriceList.objects.get(is_default=True)

        response = _login(admin).post(
            _update_url(default.pk), _update_data(is_default=False)
        )

        assert response.status_code == 302
        default.refresh_from_db()
        assert default.is_default is True

    def test_redirect_points_to_the_edited_list_detail(self) -> None:
        admin = _admin_with("price_lists.update")
        price_list, url = _edited()

        response = _login(admin).post(url, _update_data())

        assert response["Location"].endswith(_detail_url(price_list.pk))

    def test_confirmation_message_appears_after_redirect(self) -> None:
        admin = _admin_with("price_lists.update", "price_lists.view")
        http = _login(admin)
        _, url = _edited()

        response = http.post(url, _update_data())
        followed = http.get(response["Location"])

        assert SUCCESS_MESSAGE in followed.content.decode()

    def test_per_field_audit_rows_record_the_actual_changes(self) -> None:
        admin = _admin_with("price_lists.update")
        price_list = PriceListFactory(name="Lista Anterior", code="ANT-01")

        _login(admin).post(_update_url(price_list.pk), _update_data())

        rows = {
            row.field: row
            for row in AuditLog.objects.filter(
                action=AuditLog.Action.PRICE_LIST_UPDATED,
                entity_type="pricing.pricelist",
                entity_id=price_list.pk,
            )
        }
        assert set(rows) == {"name", "code"}
        assert rows["name"].old_value == "Lista Anterior"
        assert rows["name"].new_value == UPDATED_NAME
        assert rows["code"].old_value == "ANT-01"
        assert rows["code"].new_value == "MAY-02"
        assert rows["name"].user_id == admin.pk

    def test_unchanged_fields_are_not_audited(self) -> None:
        """Only what actually changed is recorded, per ``update_pricelist``."""
        admin = _admin_with("price_lists.update")
        price_list = PriceListFactory(name="Lista Anterior", code="MAY-02")

        _login(admin).post(_update_url(price_list.pk), _update_data())

        rows = AuditLog.objects.filter(
            action=AuditLog.Action.PRICE_LIST_UPDATED,
            entity_type="pricing.pricelist",
            entity_id=price_list.pk,
        )
        assert [row.field for row in rows] == ["name"]

    def test_edit_emits_no_created_audit_row(self) -> None:
        """Editing is an update: the service, not the view, owns the action."""
        admin = _admin_with("price_lists.update")
        price_list, url = _edited()

        _login(admin).post(url, _update_data())

        assert not AuditLog.objects.filter(
            action=AuditLog.Action.PRICE_LIST_CREATED, entity_id=price_list.pk
        ).exists()


class TestUpdateRejection:
    """A rejected save re-renders inline, preserving the submitted values."""

    def test_blank_name_shows_the_domain_message_inline_and_changes_nothing(
        self,
    ) -> None:
        admin = _admin_with("price_lists.update")
        price_list = PriceListFactory(name="Lista Anterior", code="ANT-01")

        response = _login(admin).post(
            _update_url(price_list.pk), _update_data(name="", code="MAY-99")
        )
        content = response.content.decode()

        assert response.status_code == 200
        assert NAME_ERROR_MESSAGE in content
        assert "Traceback" not in content
        price_list.refresh_from_db()
        assert price_list.name == "Lista Anterior"
        assert price_list.code == "ANT-01"

    def test_whitespace_only_name_shows_the_domain_message_inline(self) -> None:
        admin = _admin_with("price_lists.update")
        price_list = PriceListFactory(name="Lista Anterior")

        response = _login(admin).post(
            _update_url(price_list.pk), _update_data(name="   ")
        )

        assert response.status_code == 200
        assert NAME_ERROR_MESSAGE in response.content.decode()
        price_list.refresh_from_db()
        assert price_list.name == "Lista Anterior"

    def test_name_error_is_attached_to_the_name_field(self) -> None:
        admin = _admin_with("price_lists.update")
        _, url = _edited()

        content = _login(admin).post(url, _update_data(name="")).content.decode()

        assert 'for="id_name"' in content
        assert NAME_ERROR_MESSAGE in content

    def test_entered_data_preserved_after_name_rejection(self) -> None:
        admin = _admin_with("price_lists.update")
        price_list, url = _edited(name="Lista Anterior")

        content = (
            _login(admin)
            .post(url, _update_data(name="", code="MAY-777"))
            .content.decode()
        )

        assert 'value="MAY-777"' in content
        assert NAME_ERROR_MESSAGE in content
        price_list.refresh_from_db()
        assert price_list.code == ""

    def test_rejected_save_emits_no_audit_row(self) -> None:
        admin = _admin_with("price_lists.update")
        price_list, url = _edited(name="Lista Anterior")

        _login(admin).post(url, _update_data(name=""))

        assert not AuditLog.objects.filter(
            action=AuditLog.Action.PRICE_LIST_UPDATED, entity_id=price_list.pk
        ).exists()

    def test_oversized_name_is_rejected_by_the_form(self) -> None:
        """Shape validation stays in the form (the model's max_length)."""
        admin = _admin_with("price_lists.update")
        price_list = PriceListFactory(name="Lista Anterior")

        response = _login(admin).post(
            _update_url(price_list.pk), _update_data(name="x" * 201)
        )

        assert response.status_code == 200
        price_list.refresh_from_db()
        assert price_list.name == "Lista Anterior"


class TestUpdateHttpBehavior:
    """HTTP semantics: an unknown UUID 404s, a GET never mutates."""

    def test_unknown_uuid_returns_404(self) -> None:
        admin = _admin_with("price_lists.update")

        response = _login(admin).get(_update_url(uuid4()))

        assert response.status_code == 404

    def test_unknown_uuid_post_returns_404(self) -> None:
        admin = _admin_with("price_lists.update")

        response = _login(admin).post(_update_url(uuid4()), _update_data())

        assert response.status_code == 404
        assert not PriceList.objects.filter(name=UPDATED_NAME).exists()

    def test_get_does_not_change_the_price_list(self) -> None:
        admin = _admin_with("price_lists.update")
        price_list, url = _edited(name="Lista Anterior", code="ANT-01")

        _login(admin).get(url)

        price_list.refresh_from_db()
        assert price_list.name == "Lista Anterior"
        assert price_list.code == "ANT-01"
