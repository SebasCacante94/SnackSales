"""HTTP tests for the user permission-management screen (ticket 12).

The screen is a custom Django view (not Django Admin) because it needs an
interaction model Admin cannot express: a catalog table with per-row
grant/revoke/restore actions. These tests pin the access gate
(``users.permissions``), the rendered output, and that POST actions flow
through the permission services with audit and PRG redirects.
"""

from typing import cast

import pytest
from django.contrib.auth.models import Group, Permission
from django.contrib.messages import get_messages
from django.test import Client
from django.urls import reverse

from apps.accounts.models import User, UserPermissionOverride
from apps.accounts.permissions import (
    ADMINISTRATOR_GROUP_NAME,
    DEFAULT_GROUP_NAME,
    PERMISSIONS_MANAGEMENT_CODENAME,
    has_permission,
    sync_permission_catalog,
)
from apps.accounts.tests.factories import UserFactory
from apps.audit.models import AuditLog


@pytest.mark.django_db
class TestUserPermissionsViewAccess:
    """Access is gated by the ``users.permissions`` catalog permission."""

    def test_anonymous_should_be_redirected_to_login(self) -> None:
        """Unauthenticated visitors are sent to the login page."""
        target = UserFactory()
        url = reverse("accounts:user_permissions", args=[str(target.pk)])
        response = Client().get(url)
        assert response.status_code == 302
        assert "login" in response["Location"]

    def test_vendor_without_permission_should_get_403(self) -> None:
        """A logged-in Vendor without users.permissions is denied."""
        target = UserFactory()
        vendor = UserFactory()
        client = Client()
        client.force_login(vendor)
        url = reverse("accounts:user_permissions", args=[str(target.pk)])
        assert client.get(url).status_code == 403

    def test_administrator_with_permission_should_get_200(self) -> None:
        """A non-superuser Administrator holding users.permissions passes."""
        sync_permission_catalog()
        target = UserFactory()
        administrator = UserFactory(
            groups=[Group.objects.get(name=ADMINISTRATOR_GROUP_NAME)]
        )
        client = Client()
        client.force_login(administrator)
        url = reverse("accounts:user_permissions", args=[str(target.pk)])
        assert client.get(url).status_code == 200

    def test_missing_user_should_return_404(self) -> None:
        """An unknown target user is a 404, not a 200."""
        sync_permission_catalog()
        administrator = UserFactory(
            groups=[Group.objects.get(name=ADMINISTRATOR_GROUP_NAME)]
        )
        client = Client()
        client.force_login(administrator)
        url = reverse(
            "accounts:user_permissions",
            args=["00000000-0000-7000-8000-000000000000"],
        )
        assert client.get(url).status_code == 404


@pytest.mark.django_db
class TestUserPermissionsViewRender:
    """The screen renders the catalog with source, state, and actions."""

    def _granted_view(self) -> tuple[Client, User]:
        """Return a logged-in management-capable client and the target user."""
        sync_permission_catalog()
        target = UserFactory()
        administrator = UserFactory(
            groups=[Group.objects.get(name=ADMINISTRATOR_GROUP_NAME)]
        )
        client = Client()
        client.force_login(administrator)
        return client, cast(User, target)

    def test_page_should_render_catalog_sections_and_rows(self) -> None:
        """All six sections and all 28 catalog rows are present."""
        client, target = self._granted_view()
        response = client.get(
            reverse("accounts:user_permissions", args=[str(target.pk)])
        )
        content = response.content.decode()
        for title in (
            "Ventas",
            "Clientes",
            "Productos",
            "Listas de precios",
            "Usuarios",
            "Auditoría",
        ):
            assert title in content
        assert content.count('<input type="hidden" name="permission"') == 28
        assert target.get_full_name() in content
        assert "Otorgar" in content

    def test_page_should_show_superuser_banner(self) -> None:
        """Superuser targets display the bypass banner instead of a bare count."""
        sync_permission_catalog()
        superuser = UserFactory(
            is_superuser=True,
            groups=[Group.objects.get(name=ADMINISTRATOR_GROUP_NAME)],
        )
        client = Client()
        client.force_login(superuser)
        response = client.get(
            reverse("accounts:user_permissions", args=[str(superuser.pk)])
        )
        assert "superusuario" in response.content.decode()

    def test_page_should_show_effective_grant_state(self) -> None:
        """An effectively held permission shows Otorgar/Restaurar state controls."""
        sync_permission_catalog()
        target = UserFactory(groups=[Group.objects.get(name=ADMINISTRATOR_GROUP_NAME)])
        administrator = UserFactory(
            groups=[Group.objects.get(name=ADMINISTRATOR_GROUP_NAME)]
        )
        client = Client()
        client.force_login(administrator)
        response = client.get(
            reverse("accounts:user_permissions", args=[str(target.pk)])
        )
        content = response.content.decode()
        assert "Efectivo" in content
        assert "Revocar" in content
        assert 'value="restore"' not in content  # no overrides to restore

    def test_page_should_show_restore_for_an_overridden_permission(self) -> None:
        """A revoked permission surfaces a Restaurar button."""
        sync_permission_catalog()
        target = UserFactory(groups=[Group.objects.get(name=DEFAULT_GROUP_NAME)])
        from apps.accounts.permissions import clear_user_permission

        clear_user_permission(
            target, "sales.create", actor=UserFactory(is_superuser=True)
        )
        administrator = UserFactory(
            groups=[Group.objects.get(name=ADMINISTRATOR_GROUP_NAME)]
        )
        client = Client()
        client.force_login(administrator)
        response = client.get(
            reverse("accounts:user_permissions", args=[str(target.pk)])
        )
        assert 'value="restore"' in response.content.decode()


@pytest.mark.django_db
class TestUserPermissionsViewActions:
    """POST applies one permission action through the services (PRG + audit)."""

    def _management_setup(self) -> tuple[Client, User, User]:
        """Return (client, administrator, target) with the screen accessible."""
        sync_permission_catalog()
        administrator = UserFactory(
            groups=[Group.objects.get(name=ADMINISTRATOR_GROUP_NAME)]
        )
        target = UserFactory()
        client = Client()
        client.force_login(administrator)
        return client, cast(User, administrator), cast(User, target)

    def test_post_grant_should_persist_audit_and_redirect(self) -> None:
        """Granting a catalog permission persists, audits, and PRG-redirects."""
        client, _administrator, _ = self._management_setup()
        target = UserFactory(groups=[Group.objects.get(name=DEFAULT_GROUP_NAME)])
        UserPermissionOverride.objects.create(
            user=target,
            permission=Permission.objects.get(codename="sales.create"),
        )
        assert has_permission(target, "sales.create") is False
        url = reverse("accounts:user_permissions", args=[str(target.pk)])
        response = client.post(url, {"permission": "sales.create", "action": "grant"})
        assert response.status_code == 302
        assert response["Location"].endswith(url)
        target.refresh_from_db()
        assert target.user_permissions.filter(codename="sales.create").exists()
        assert (
            AuditLog.objects.filter(
                action=AuditLog.Action.PERMISSION_CHANGED,
                entity_id=target.pk,
                field="permission.sales.create",
            ).count()
            == 1
        )

    def test_post_revoke_should_add_override_and_redirect(self) -> None:
        """Revoking an inherited permission records an override (PRG)."""
        client, _administrator, _target = self._management_setup()
        target = UserFactory(groups=[Group.objects.get(name=DEFAULT_GROUP_NAME)])
        url = reverse("accounts:user_permissions", args=[str(target.pk)])
        response = client.post(url, {"permission": "sales.create", "action": "revoke"})
        assert response.status_code == 302
        assert UserPermissionOverride.objects.filter(
            user=target, permission__codename="sales.create"
        ).exists()
        assert not has_permission(target, "sales.create")

    def test_post_restore_should_clear_overrides_and_redirect(self) -> None:
        """Restoring a revoked permission removes the override (PRG)."""
        sync_permission_catalog()
        administrator = UserFactory(
            groups=[Group.objects.get(name=ADMINISTRATOR_GROUP_NAME)]
        )
        target = UserFactory(groups=[Group.objects.get(name=DEFAULT_GROUP_NAME)])
        from apps.accounts.permissions import clear_user_permission

        clear_user_permission(target, "sales.create", actor=administrator)
        assert UserPermissionOverride.objects.filter(user=target).exists()
        client = Client()
        client.force_login(administrator)
        url = reverse("accounts:user_permissions", args=[str(target.pk)])
        response = client.post(url, {"permission": "sales.create", "action": "restore"})
        assert response.status_code == 302
        assert not UserPermissionOverride.objects.filter(user=target).exists()
        assert has_permission(target, "sales.create")

    def test_post_invalid_action_should_show_error_and_change_nothing(self) -> None:
        """An unknown action is rejected with a message and no write."""
        client, _administrator, target = self._management_setup()
        url = reverse("accounts:user_permissions", args=[str(target.pk)])
        before = AuditLog.objects.filter(entity_id=target.pk).count()
        response = client.post(url, {"permission": "sales.create", "action": "bogus"})
        followed = client.get(response["Location"])
        messages = list(get_messages(followed.wsgi_request))
        assert any("inválida" in str(message) for message in messages)
        target.refresh_from_db()
        assert not target.user_permissions.filter(codename="sales.create").exists()
        assert not UserPermissionOverride.objects.filter(user=target).exists()
        assert AuditLog.objects.filter(entity_id=target.pk).count() == before

    def test_post_self_revoke_of_admin_permission_should_show_error(self) -> None:
        """The write-path guards reject an Administrator target from the UI.

        ``users.permissions`` (like the whole Administrador composition) is
        not eligible for the per-row write services, so revoking it targets
        the self-protection rule indirectly: the service raises
        ``PermissionNotEligibleForGroupError`` and no override is written.
        """
        client, administrator, _target = self._management_setup()
        url = reverse("accounts:user_permissions", args=[str(administrator.pk)])
        response = client.post(
            url,
            {"permission": PERMISSIONS_MANAGEMENT_CODENAME, "action": "revoke"},
        )
        followed = client.get(response["Location"])
        messages = list(get_messages(followed.wsgi_request))
        assert any(
            "no puede asignarse a un usuario general" in str(message)
            for message in messages
        )
        assert has_permission(administrator, PERMISSIONS_MANAGEMENT_CODENAME)
