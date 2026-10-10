"""HTTP-seam tests for the General User status toggle (ticket 07).

``POST /usuarios/<uuid>/estado/`` (accounts:users_toggle_status) drives the
idempotent ``deactivate_user``/``activate_user`` services behind the single
shared Alpine confirmation modal (the shell's ``status_modal.html``). The
endpoint accepts ``action=activate|deactivate`` and ``scope=list|detail``,
is gated by the ``users.deactivate`` catalog permission, returns 400 for an
invalid or missing ``action``/``scope``, 404 for an unknown or non-manageable
User UUID (regardless of ``action``/``scope``), and 405 for any non-POST
method. Each real transition emits exactly one atomic USER_DEACTIVATED /
USER_ACTIVATED audit row with the acting Administrator; repeated same-state
POSTs are no-ops with no duplicate audit and no phantom write. ``scope=list``
swaps the shared row fragment; ``scope=detail`` swaps the status area with an
inline confirmation message. No second modal and no native confirmation are
introduced anywhere.
"""

import re
from typing import cast
from uuid import uuid4

import pytest
from django.test import Client as DjangoTestClient
from django.urls import reverse

from apps.accounts.models import User
from apps.accounts.tests.factories import AdminFactory, VendorFactory
from apps.accounts.tests.http_auth import PASSWORD, _admin_with, _login
from apps.audit.models import AuditLog
from tests.markup import confirm_trigger_count

pytestmark = pytest.mark.django_db


def _toggle_url(pk: object) -> str:
    return reverse("accounts:users_toggle_status", args=[pk])


def _toggle_data(**overrides: str) -> dict[str, str]:
    """Return canonical toggle POST data, overridable per parameter."""
    data = {"action": "deactivate", "scope": "list"}
    data.update(overrides)
    return data


def _inactive_pending_user() -> User:
    """Return an inactive General User whose password is not usable."""
    vendor = cast(User, VendorFactory(is_active=False))
    vendor.set_unusable_password()
    vendor.save(update_fields=["password"])
    return vendor


class TestTogglePermissions:
    """The endpoint is gated by ``users.deactivate`` in both directions."""

    def test_deactivate_without_users_deactivate_is_forbidden(self) -> None:
        admin = _admin_with("users.view")
        vendor = cast(User, VendorFactory())

        response = _login(admin).post(
            _toggle_url(vendor.pk), _toggle_data(action="deactivate")
        )

        assert response.status_code == 403
        vendor.refresh_from_db()
        assert vendor.is_active is True

    def test_activate_without_users_deactivate_is_forbidden(self) -> None:
        admin = _admin_with("users.view")
        vendor = cast(User, VendorFactory(is_active=False))

        response = _login(admin).post(
            _toggle_url(vendor.pk), _toggle_data(action="activate")
        )

        assert response.status_code == 403
        vendor.refresh_from_db()
        assert vendor.is_active is False

    def test_anonymous_redirects_to_login(self) -> None:
        vendor = cast(User, VendorFactory())

        response = DjangoTestClient().post(_toggle_url(vendor.pk), _toggle_data())

        assert response.status_code == 302
        assert "login" in response["Location"]


class TestToggleTransitions:
    """A real transition persists the new state and one audit row."""

    def test_deactivate_makes_active_user_inactive(self) -> None:
        admin = _admin_with("users.deactivate")
        vendor = cast(User, VendorFactory())

        response = _login(admin).post(
            _toggle_url(vendor.pk), _toggle_data(action="deactivate")
        )

        assert response.status_code == 200
        vendor.refresh_from_db()
        assert vendor.is_active is False

    def test_activate_makes_inactive_user_active(self) -> None:
        admin = _admin_with("users.deactivate")
        vendor = cast(User, VendorFactory(is_active=False))

        response = _login(admin).post(
            _toggle_url(vendor.pk), _toggle_data(action="activate")
        )

        assert response.status_code == 200
        vendor.refresh_from_db()
        assert vendor.is_active is True

    def test_deactivate_emits_single_audit_row_with_actor(self) -> None:
        admin = _admin_with("users.deactivate")
        vendor = cast(User, VendorFactory())

        response = _login(admin).post(
            _toggle_url(vendor.pk), _toggle_data(action="deactivate")
        )

        assert response.status_code == 200
        rows = AuditLog.objects.filter(
            action=AuditLog.Action.USER_DEACTIVATED,
            entity_type="accounts.user",
            entity_id=vendor.pk,
        )
        assert rows.count() == 1
        row = rows.get()
        assert row.user_id == admin.pk
        assert row.field == "is_active"
        assert row.old_value == "true"
        assert row.new_value == "false"

    def test_activate_emits_single_audit_row_with_actor(self) -> None:
        admin = _admin_with("users.deactivate")
        vendor = cast(User, VendorFactory(is_active=False))

        response = _login(admin).post(
            _toggle_url(vendor.pk), _toggle_data(action="activate")
        )

        assert response.status_code == 200
        rows = AuditLog.objects.filter(
            action=AuditLog.Action.USER_ACTIVATED,
            entity_type="accounts.user",
            entity_id=vendor.pk,
        )
        assert rows.count() == 1
        row = rows.get()
        assert row.user_id == admin.pk
        assert row.field == "is_active"
        assert row.old_value == "false"
        assert row.new_value == "true"


class TestToggleIdempotency:
    """Repeating a state the User already holds is a write-free no-op."""

    def test_repeated_deactivate_is_noop_write_and_audit(self) -> None:
        admin = _admin_with("users.deactivate")
        vendor = cast(User, VendorFactory())
        http = _login(admin)
        url = _toggle_url(vendor.pk)

        first = http.post(url, _toggle_data(action="deactivate"))
        assert first.status_code == 200
        assert (
            AuditLog.objects.filter(action=AuditLog.Action.USER_DEACTIVATED).count()
            == 1
        )

        second = http.post(url, _toggle_data(action="deactivate"))
        assert second.status_code == 200
        vendor.refresh_from_db()
        assert vendor.is_active is False
        assert (
            AuditLog.objects.filter(action=AuditLog.Action.USER_DEACTIVATED).count()
            == 1
        )

    def test_repeated_activate_is_noop_write_and_audit(self) -> None:
        admin = _admin_with("users.deactivate")
        vendor = cast(User, VendorFactory(is_active=False))
        http = _login(admin)
        url = _toggle_url(vendor.pk)

        first = http.post(url, _toggle_data(action="activate"))
        assert first.status_code == 200
        assert (
            AuditLog.objects.filter(action=AuditLog.Action.USER_ACTIVATED).count() == 1
        )

        second = http.post(url, _toggle_data(action="activate"))
        assert second.status_code == 200
        vendor.refresh_from_db()
        assert vendor.is_active is True
        assert (
            AuditLog.objects.filter(action=AuditLog.Action.USER_ACTIVATED).count() == 1
        )


class TestToggleHttpSemantics:
    """HTTP contract: 400 for bad input, 404 for unknown UUID, 405 otherwise."""

    def test_invalid_action_returns_400(self) -> None:
        admin = _admin_with("users.deactivate")
        vendor = cast(User, VendorFactory())

        response = _login(admin).post(
            _toggle_url(vendor.pk), _toggle_data(action="explode")
        )

        assert response.status_code == 400
        vendor.refresh_from_db()
        assert vendor.is_active is True

    def test_missing_action_returns_400(self) -> None:
        admin = _admin_with("users.deactivate")
        vendor = cast(User, VendorFactory())

        response = _login(admin).post(_toggle_url(vendor.pk), _toggle_data(action=""))

        assert response.status_code == 400

    def test_invalid_scope_returns_400(self) -> None:
        admin = _admin_with("users.deactivate")
        vendor = cast(User, VendorFactory())

        response = _login(admin).post(_toggle_url(vendor.pk), _toggle_data(scope="top"))

        assert response.status_code == 400
        vendor.refresh_from_db()
        assert vendor.is_active is True

    def test_missing_scope_returns_400(self) -> None:
        admin = _admin_with("users.deactivate")
        vendor = cast(User, VendorFactory())

        response = _login(admin).post(_toggle_url(vendor.pk), _toggle_data(scope=""))

        assert response.status_code == 400

    def test_unknown_uuid_returns_404(self) -> None:
        admin = _admin_with("users.deactivate")

        response = _login(admin).post(_toggle_url(uuid4()), _toggle_data())

        assert response.status_code == 404

    def test_non_general_target_returns_404(self) -> None:
        admin = _admin_with("users.deactivate")
        target = cast(User, AdminFactory(is_superuser=False))

        response = _login(admin).post(_toggle_url(target.pk), _toggle_data())

        assert response.status_code == 404

    def test_unknown_uuid_takes_precedence_over_invalid_action(self) -> None:
        admin = _admin_with("users.deactivate")

        response = _login(admin).post(
            _toggle_url(uuid4()), _toggle_data(action="explode")
        )

        assert response.status_code == 404

    def test_get_returns_405_and_does_not_change_state(self) -> None:
        admin = _admin_with("users.deactivate")
        vendor = cast(User, VendorFactory())

        response = _login(admin).get(_toggle_url(vendor.pk))

        assert response.status_code == 405
        assert response["Allow"] == "POST"
        vendor.refresh_from_db()
        assert vendor.is_active is True


class TestToggleFragments:
    """scope=list swaps the row; scope=detail swaps the status area + flash.

    Both responses are bare fragments: no Application Shell, no sidebar,
    no ``data-active-nav`` - page navigation keeps ``active_nav`` on the
    full list/detail pages only.
    """

    def test_list_scope_returns_row_fragment_without_shell(self) -> None:
        admin = _admin_with("users.deactivate")
        vendor = cast(User, VendorFactory(first_name="Fila", last_name="Vendedor"))

        response = _login(admin).post(
            _toggle_url(vendor.pk), _toggle_data(action="deactivate", scope="list")
        )
        content = response.content.decode()

        assert f'id="user-row-{vendor.pk}"' in content
        assert "Fila Vendedor" in content
        assert "Inactivo" in content
        assert "Activar" in content
        assert 'class="shell-sidebar' not in content
        assert "data-active-nav" not in content
        assert "<main" not in content
        vendor.refresh_from_db()
        assert vendor.is_active is False

    def test_detail_scope_replaces_status_area_with_flash(self) -> None:
        admin = _admin_with("users.deactivate")
        vendor = cast(User, VendorFactory())

        response = _login(admin).post(
            _toggle_url(vendor.pk),
            _toggle_data(action="deactivate", scope="detail"),
        )
        content = response.content.decode()

        assert 'id="user-status-area"' in content
        assert "Inactivo" in content
        assert "Usuario desactivado." in content
        assert 'class="shell-sidebar' not in content
        assert "data-active-nav" not in content
        vendor.refresh_from_db()
        assert vendor.is_active is False

    def test_detail_noop_shows_no_change_flash(self) -> None:
        admin = _admin_with("users.deactivate")
        vendor = cast(User, VendorFactory(is_active=False))

        response = _login(admin).post(
            _toggle_url(vendor.pk),
            _toggle_data(action="deactivate", scope="detail"),
        )
        content = response.content.decode()

        assert response.status_code == 200
        assert 'id="user-status-area"' in content
        assert "El usuario ya se encontraba inactivo, no hay cambios." in content
        assert (
            AuditLog.objects.filter(action=AuditLog.Action.USER_DEACTIVATED).count()
            == 0
        )

    def test_detail_activate_shows_reactivado_flash(self) -> None:
        admin = _admin_with("users.deactivate")
        vendor = cast(User, VendorFactory(is_active=False))

        response = _login(admin).post(
            _toggle_url(vendor.pk),
            _toggle_data(action="activate", scope="detail"),
        )

        assert "Usuario reactivado." in response.content.decode()
        assert "Activo" in response.content.decode()

    def test_reactivation_without_usable_password_becomes_pending(self) -> None:
        admin = _admin_with("users.deactivate")
        vendor = _inactive_pending_user()

        response = _login(admin).post(
            _toggle_url(vendor.pk),
            _toggle_data(action="activate", scope="detail"),
        )
        content = response.content.decode()

        assert response.status_code == 200
        vendor.refresh_from_db()
        assert vendor.is_active is True
        assert "Invitación pendiente" in content
        assert not vendor.has_usable_password()


class TestSharedModal:
    """The shell always ships one dialog; the screens gate the triggers.

    The dialog lives in ``templates/base.html``, so the invariant is
    trigger-gated: a toggle entry appears exactly when ``users.deactivate``
    is held, and never otherwise. Client-side Alpine/HTMX behavior is not
    tested.
    """

    def test_list_renders_no_trigger_without_permission(self) -> None:
        cast(User, VendorFactory())

        without = (
            _login(_admin_with("users.view"))
            .get(reverse("accounts:users_list"))
            .content.decode()
        )
        assert confirm_trigger_count(without) == 0

        with_permission = (
            _login(_admin_with("users.view", "users.deactivate"))
            .get(reverse("accounts:users_list"))
            .content.decode()
        )
        assert confirm_trigger_count(with_permission) > 0
        # The dialog is the shell's, so it is there either way.
        assert without.count('id="status-modal"') == 1

    def test_detail_renders_no_trigger_without_permission(self) -> None:
        vendor = cast(User, VendorFactory())
        url = reverse("accounts:users_detail", args=[vendor.pk])

        without = _login(_admin_with("users.view")).get(url).content.decode()
        assert confirm_trigger_count(without) == 0
        assert "Activo" in without

        with_permission = (
            _login(_admin_with("users.view", "users.deactivate"))
            .get(url)
            .content.decode()
        )
        assert confirm_trigger_count(with_permission) > 0

    def test_toggle_entries_carry_scope_and_toggle_url(self) -> None:
        admin = _admin_with("users.view", "users.deactivate")
        vendor = cast(User, VendorFactory())
        toggle_url = _toggle_url(vendor.pk)
        http = _login(admin)

        list_content = http.get(reverse("accounts:users_list")).content.decode()
        assert 'data-confirm-field-scope="list"' in list_content
        assert f'data-confirm-url="{toggle_url}"' in list_content
        assert f'data-confirm-target="#user-row-{vendor.pk}"' in list_content
        assert 'data-confirm-field-action="deactivate"' in list_content
        assert list_content.count(":hx-post") == 1

        detail_content = http.get(
            reverse("accounts:users_detail", args=[vendor.pk])
        ).content.decode()
        assert 'data-confirm-field-scope="detail"' in detail_content
        assert f'data-confirm-url="{toggle_url}"' in detail_content
        assert 'data-confirm-target="#user-status-area"' in detail_content
        assert detail_content.count(":hx-post") == 1

    def test_detail_carries_ticket_texts_and_danger_tone(self) -> None:
        admin = _admin_with("users.view", "users.deactivate")
        vendor = cast(User, VendorFactory())
        url = reverse("accounts:users_detail", args=[vendor.pk])

        content = _login(admin).get(url).content.decode()

        assert 'data-confirm-title="Desactivar usuario"' in content
        deactivate_body = (
            'data-confirm-body="No podrá iniciar sesión, '
            'pero su historial de ventas se conserva intacto."'
        )
        assert deactivate_body in content
        assert 'data-confirm-label="Desactivar"' in content
        assert 'data-confirm-tone="danger"' in content
        assert 'data-confirm-title="Activar usuario"' not in content

    def test_inactive_user_entry_confirms_activation_not_deactivation(self) -> None:
        """One text set per trigger: the partial renders the operation it performs."""
        admin = _admin_with("users.view", "users.deactivate")
        vendor = cast(User, VendorFactory(is_active=False))
        url = reverse("accounts:users_detail", args=[vendor.pk])

        content = _login(admin).get(url).content.decode()

        assert 'data-confirm-title="Activar usuario"' in content
        assert 'data-confirm-label="Activar"' in content
        assert 'data-confirm-field-action="activate"' in content
        assert 'data-confirm-body="Podrá volver a iniciar sesión."' in content
        assert 'data-confirm-title="Desactivar usuario"' not in content

    def test_page_uses_modal_not_native_confirm(self) -> None:
        admin = _admin_with("users.view", "users.deactivate")
        cast(User, VendorFactory())

        content = _login(admin).get(reverse("accounts:users_list")).content.decode()

        assert "hx-confirm" not in content
        assert "window.confirm" not in content
        assert "confirm(" not in content

    def test_pending_invitation_row_offers_deactivate_not_activate(self) -> None:
        """A pending user is active, so the toggle offers deactivation."""
        admin = _admin_with("users.view", "users.deactivate")
        vendor = cast(User, VendorFactory())
        vendor.set_unusable_password()
        vendor.save(update_fields=["password"])

        content = (
            _login(admin)
            .get(reverse("accounts:users_list"), {"status": "pendientes"})
            .content.decode()
        )

        assert 'data-confirm-field-action="deactivate"' in content
        assert 'data-confirm-field-action="activate"' not in content


class TestCsrf:
    """The modal form POST carries a CSRF token through the seam."""

    def test_post_without_csrf_token_is_forbidden(self) -> None:
        admin = _admin_with("users.deactivate")
        vendor = cast(User, VendorFactory())
        http = DjangoTestClient(enforce_csrf_checks=True)
        assert http.login(email=admin.email, password=PASSWORD)

        response = http.post(_toggle_url(vendor.pk), _toggle_data(action="deactivate"))

        assert response.status_code == 403
        vendor.refresh_from_db()
        assert vendor.is_active is True

    def test_post_with_valid_csrf_token_succeeds(self) -> None:
        admin = _admin_with("users.view", "users.deactivate")
        vendor = cast(User, VendorFactory())
        http = DjangoTestClient(enforce_csrf_checks=True)
        assert http.login(email=admin.email, password=PASSWORD)
        page = http.get(reverse("accounts:users_list")).content.decode()
        match = re.search(r'name="csrfmiddlewaretoken" value="([^"]+)"', page)
        assert match is not None

        response = http.post(
            _toggle_url(vendor.pk),
            _toggle_data(
                action="deactivate",
                **{"csrfmiddlewaretoken": match.group(1)},
            ),
        )

        assert response.status_code == 200
        vendor.refresh_from_db()
        assert vendor.is_active is False
