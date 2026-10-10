"""HTTP tests for the redesigned permission-toggle screen (ticket 09).

The screen is a custom Django view (not Django Admin) because it needs an
interaction model Admin cannot express: one revoke/restore switch per eligible
permission, with an HTMX row swap and a PRG fallback. These tests pin the
access gate (``users.permissions``), the 404 target guard, the six eligible
rows only, revoke/restore-only POSTs, the fragment vs PRG response shapes,
revocation metadata (date and optional audit author), the absence of the
removed legacy, and that the query count is bounded regardless of how many
permissions are revoked.
"""

import re
from typing import cast

import pytest
from django.contrib.auth.models import Group, Permission
from django.contrib.messages import get_messages
from django.db import connection
from django.test import Client
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from apps.accounts.models import User, UserPermissionOverride
from apps.accounts.permissions import (
    DEFAULT_GROUP_NAME,
    GENERAL_USER_ELIGIBLE_PERMISSIONS,
    clear_user_permission,
    has_permission,
)
from apps.accounts.tests.factories import AdminFactory, UserFactory, VendorFactory
from apps.accounts.tests.http_auth import _admin_with, _login
from apps.audit.models import AuditLog
from tests.markup import confirm_trigger_count, page_body

#: The exact copy the screen must show, pinned verbatim by ticket 09.
INTRO = (
    "Estos son los permisos base de Usuario general. Puedes revocar "
    "individualmente los que no quieras que tenga. Puedes restaurarlos en "
    "cualquier momento."
)


def _url(user: User) -> str:
    """Return the permission screen URL for ``user``."""
    return reverse("accounts:user_permissions", args=[user.pk])


def _row(markup: str, codename: str) -> str:
    """Return the rendered ``<tr>`` for ``codename`` (rows never nest)."""
    match = re.search(
        rf'<tr[^>]*data-permission-row="{re.escape(codename)}".*?</tr>',
        markup,
        re.DOTALL,
    )
    assert match is not None, f"no rendered row for {codename}"
    return match.group(0)


def _general_user() -> User:
    """Return a General User explicitly joined to the ``Usuario general`` group."""
    return cast(User, UserFactory(groups=[Group.objects.get(name=DEFAULT_GROUP_NAME)]))


def _permission(codename: str) -> Permission:
    """Return the seeded catalog Permission row for ``codename``."""
    return Permission.objects.get(codename=codename)


@pytest.mark.django_db
class TestUserPermissionsViewAccess:
    """GET and POST are gated by ``users.permissions``; the target is guarded."""

    def test_anonymous_should_be_redirected_to_login(self) -> None:
        """Unauthenticated visitors are sent to the login page."""
        response = Client().get(_url(_general_user()))
        assert response.status_code == 302
        assert "login" in response["Location"]

    def test_vendor_without_permission_should_get_403(self) -> None:
        """A logged-in Vendor without users.permissions is denied."""
        vendor = cast(User, VendorFactory())
        assert _login(vendor).get(_url(_general_user())).status_code == 403

    def test_administrator_with_permission_should_get_200(self) -> None:
        """A non-superuser Administrator holding users.permissions passes."""
        admin = _admin_with("users.permissions")
        assert _login(admin).get(_url(_general_user())).status_code == 200

    def test_missing_user_should_return_404(self) -> None:
        """An unknown target user is a 404, not a 200."""
        admin = _admin_with("users.permissions")
        response = _login(admin).get(
            reverse(
                "accounts:user_permissions",
                args=["00000000-0000-7000-8000-000000000000"],
            )
        )
        assert response.status_code == 404

    def test_administrator_target_should_return_404(self) -> None:
        """A non-General target (an Administrator) is not manageable."""
        target = cast(User, AdminFactory(is_superuser=False))
        admin = _admin_with("users.permissions")
        assert _login(admin).get(_url(target)).status_code == 404

    def test_superuser_target_should_return_404(self) -> None:
        """A superuser target is never manageable."""
        target = cast(User, AdminFactory())
        admin = _admin_with("users.permissions")
        assert _login(admin).get(_url(target)).status_code == 404

    def test_actor_target_should_return_404(self) -> None:
        """The actor can never target themselves, even if also a General User."""
        actor = cast(
            User,
            VendorFactory(user_permissions=[_permission("users.permissions")]),
        )
        assert _login(actor).get(_url(actor)).status_code == 404

    def test_403_and_404_are_not_confused(self) -> None:
        """Missing permission is 403; a non-manageable target is 404."""
        without_permission = _admin_with("users.view")
        target = cast(User, AdminFactory(is_superuser=False))
        assert _login(without_permission).get(_url(target)).status_code == 403

    def test_post_without_permission_should_get_403(self) -> None:
        """The gate covers POST too: no permission means no write."""
        target = _general_user()
        vendor = cast(User, VendorFactory())
        response = _login(vendor).post(
            _url(target), {"permission": "sales.create", "action": "revoke"}
        )
        assert response.status_code == 403
        assert not UserPermissionOverride.objects.filter(user=target).exists()


@pytest.mark.django_db
class TestUserPermissionsViewRender:
    """The screen renders the six eligible rows and nothing else."""

    def test_page_renders_exactly_the_six_eligible_rows(self) -> None:
        target = _general_user()
        admin = _admin_with("users.permissions")
        body = page_body(_login(admin).get(_url(target)).content.decode())
        assert body.count('data-permission-row="') == 6
        for codename in GENERAL_USER_ELIGIBLE_PERMISSIONS:
            assert f'data-permission-row="{codename}"' in body

    def test_page_omits_ineligible_catalog_rows(self) -> None:
        target = _general_user()
        admin = _admin_with("users.permissions")
        body = page_body(_login(admin).get(_url(target)).content.decode())
        for codename in (
            "sales.view_all",
            "sales.update_all",
            "sales.cancel_all",
            "sales.export",
            "customers.create",
            "price_lists.view",
            "users.view",
            "audit.view",
        ):
            assert f'data-permission-row="{codename}"' not in body

    def test_page_shows_the_intro_copy(self) -> None:
        target = _general_user()
        admin = _admin_with("users.permissions")
        body = page_body(_login(admin).get(_url(target)).content.decode())
        assert INTRO in body

    def test_default_rows_are_switch_on_and_ask_to_revoke(self) -> None:
        """Without overrides every eligible permission is effective (on)."""
        target = _general_user()
        admin = _admin_with("users.permissions")
        body = page_body(_login(admin).get(_url(target)).content.decode())
        assert body.count('role="switch"') == 6
        assert body.count('aria-checked="true"') == 6
        assert body.count('value="revoke"') == 6
        assert 'value="restore"' not in body

    def test_revoked_row_is_switch_off_and_asks_to_restore(self) -> None:
        target = _general_user()
        UserPermissionOverride.objects.create(
            user=target, permission=_permission("sales.create")
        )
        admin = _admin_with("users.permissions")
        body = page_body(_login(admin).get(_url(target)).content.decode())
        row = _row(body, "sales.create")
        assert 'aria-checked="false"' in row
        assert 'value="restore"' in row
        assert 'value="revoke"' not in row
        assert body.count('aria-checked="true"') == 5

    def test_revoked_row_shows_date_and_audit_author(self) -> None:
        target = _general_user()
        actor = _admin_with("users.permissions")
        clear_user_permission(target, "sales.create", actor=actor)
        body = page_body(_login(actor).get(_url(target)).content.decode())
        row = _row(body, "sales.create")
        assert "Revocado el" in row
        assert f"por {actor.get_full_name()}" in row

    def test_revoked_row_without_audit_omits_the_author(self) -> None:
        target = _general_user()
        UserPermissionOverride.objects.create(
            user=target, permission=_permission("sales.create")
        )
        admin = _admin_with("users.permissions")
        body = page_body(_login(admin).get(_url(target)).content.decode())
        row = _row(body, "sales.create")
        assert "Revocado el" in row
        assert admin.get_full_name() not in row

    def test_removed_legacy_is_absent(self) -> None:
        target = _general_user()
        admin = _admin_with("users.permissions")
        full = _login(admin).get(_url(target)).content.decode()
        body = page_body(full)
        assert "superusuario" not in body
        assert "efectivos" not in body
        assert "Otorgar" not in body
        assert 'value="grant"' not in body
        assert "Sin asignar" not in body
        assert "Efectivo" not in body
        assert "Guardar" not in body
        assert confirm_trigger_count(full) == 0
        assert "Ver ficha del usuario" not in body
        assert reverse("admin:accounts_user_changelist") not in body

    def test_query_count_is_bounded_regardless_of_revocations(self) -> None:
        """Rendering N revoked rows costs a constant number of queries."""
        admin = _admin_with("users.permissions")
        http = _login(admin)

        lean = _general_user()
        for codename in ("sales.create", "products.view"):
            UserPermissionOverride.objects.create(
                user=lean, permission=_permission(codename)
            )

        loaded = _general_user()
        for codename in GENERAL_USER_ELIGIBLE_PERMISSIONS:
            UserPermissionOverride.objects.create(
                user=loaded, permission=_permission(codename)
            )

        with CaptureQueriesContext(connection) as baseline:
            http.get(_url(lean))
        with CaptureQueriesContext(connection) as inflated:
            http.get(_url(loaded))

        assert len(inflated.captured_queries) == len(baseline.captured_queries)


@pytest.mark.django_db
class TestUserPermissionsViewActions:
    """POST applies one revoke/restore through the services."""

    def test_post_revoke_prg_redirects_and_records_override(self) -> None:
        target = _general_user()
        admin = _admin_with("users.permissions")
        response = _login(admin).post(
            _url(target), {"permission": "sales.create", "action": "revoke"}
        )

        assert response.status_code == 302
        assert response["Location"].endswith(_url(target))
        assert UserPermissionOverride.objects.filter(
            user=target, permission__codename="sales.create"
        ).exists()
        assert not has_permission(target, "sales.create")

    def test_post_restore_prg_redirects_and_clears_override(self) -> None:
        target = _general_user()
        actor = _admin_with("users.permissions")
        clear_user_permission(target, "sales.create", actor=actor)
        assert UserPermissionOverride.objects.filter(user=target).exists()

        response = _login(actor).post(
            _url(target), {"permission": "sales.create", "action": "restore"}
        )

        assert response.status_code == 302
        assert not UserPermissionOverride.objects.filter(user=target).exists()
        assert has_permission(target, "sales.create")

    def test_post_revoke_prg_shows_success_message(self) -> None:
        target = _general_user()
        admin = _admin_with("users.permissions")
        http = _login(admin)
        response = http.post(
            _url(target), {"permission": "sales.create", "action": "revoke"}
        )
        messages = list(get_messages(http.get(response["Location"]).wsgi_request))
        assert any("Permiso revocado" in str(message) for message in messages)

    def test_post_revoke_htmx_returns_the_updated_row_fragment(self) -> None:
        target = _general_user()
        admin = _admin_with("users.permissions")
        response = _login(admin).post(
            _url(target),
            {"permission": "sales.create", "action": "revoke"},
            HTTP_HX_REQUEST="true",
        )

        assert response.status_code == 200
        body = response.content.decode()
        assert "<html" not in body
        row = _row(body, "sales.create")
        assert 'aria-checked="false"' in row
        assert 'value="restore"' in row
        assert "Permiso revocado" in row
        assert UserPermissionOverride.objects.filter(
            user=target, permission__codename="sales.create"
        ).exists()

    def test_post_restore_htmx_returns_switch_on_again(self) -> None:
        target = _general_user()
        actor = _admin_with("users.permissions")
        clear_user_permission(target, "sales.create", actor=actor)

        response = _login(actor).post(
            _url(target),
            {"permission": "sales.create", "action": "restore"},
            HTTP_HX_REQUEST="true",
        )

        assert response.status_code == 200
        row = _row(response.content.decode(), "sales.create")
        assert 'aria-checked="true"' in row
        assert 'value="revoke"' in row
        assert "Permiso restaurado" in row

    def test_post_grant_is_rejected_and_changes_nothing(self) -> None:
        target = _general_user()
        admin = _admin_with("users.permissions")
        before = AuditLog.objects.filter(entity_id=target.pk).count()

        response = _login(admin).post(
            _url(target), {"permission": "sales.create", "action": "grant"}
        )

        assert response.status_code == 400
        assert not UserPermissionOverride.objects.filter(user=target).exists()
        assert not target.user_permissions.filter(codename="sales.create").exists()
        assert AuditLog.objects.filter(entity_id=target.pk).count() == before

    def test_post_invalid_action_is_rejected_and_changes_nothing(self) -> None:
        target = _general_user()
        admin = _admin_with("users.permissions")

        response = _login(admin).post(
            _url(target), {"permission": "sales.create", "action": "bogus"}
        )

        assert response.status_code == 400
        assert not UserPermissionOverride.objects.filter(user=target).exists()

    def test_post_ineligible_codename_is_rejected_and_changes_nothing(self) -> None:
        target = _general_user()
        admin = _admin_with("users.permissions")

        response = _login(admin).post(
            _url(target), {"permission": "sales.view_all", "action": "revoke"}
        )

        assert response.status_code == 400
        assert not UserPermissionOverride.objects.filter(user=target).exists()
