"""Tests for the accounts Django Admin configuration.

These are integration tests: the non-HTTP ones exercise ``UserAdmin.
save_model`` / ``save_related`` directly (the service-routing seams), and
the HTTP ones go through the real ``_changeform_view`` to prove the whole
edit flow persists memberships and emits the expected audit rows.

The admin no longer diffs or writes anything itself (AGENTS.md section 3):
``save_model`` delegates to ``update_user`` plus
``activate_user``/``deactivate_user`` for ``is_active`` toggles, and
``save_related`` delegates membership writes to ``apply_user_permissions``.
These tests pin that wiring so the audit behavior cannot silently regress
into presentation-layer code.
"""

from typing import cast
from unittest import mock

import pytest
from django.contrib.admin.sites import site
from django.contrib.auth.models import Group, Permission
from django.contrib.contenttypes.models import ContentType
from django.http import HttpRequest
from django.test import Client as AdminClient
from django.urls import reverse

from apps.accounts.admin import UserAdmin
from apps.accounts.models import User
from apps.accounts.services import create_user
from apps.accounts.tests.factories import AdminFactory, UserFactory
from apps.accounts.tests.hook_requests import request_for
from apps.audit.models import AuditLog


def _make_admin() -> UserAdmin:
    """Return a UserAdmin instance for exercising admin methods."""
    return UserAdmin(model=User, admin_site=site)


def _actor_request() -> HttpRequest:
    """Return an HttpRequest bound to a fresh admin user (the audit actor)."""
    return request_for(cast(User, AdminFactory()))


@pytest.mark.django_db
class TestUserAdminSaveModel:
    """``save_model`` routes User writes through the services."""

    def test_save_model_when_adding_should_route_through_create_user(self) -> None:
        """A new User goes through create_user and emits one USER_CREATED row."""
        obj = User(
            email="vendor@example.com",
            first_name="Ana",
            last_name="Gómez",
            is_active=True,
            is_staff=False,
            is_superuser=False,
        )
        _make_admin().save_model(_actor_request(), obj, mock.MagicMock(), change=False)

        obj.refresh_from_db()
        rows = AuditLog.objects.filter(
            action=AuditLog.Action.USER_CREATED,
            entity_type="accounts.user",
            entity_id=obj.pk,
        )
        assert rows.count() == 1
        assert obj.email == "vendor@example.com"

    def test_save_model_when_editing_unchanged_should_emit_no_rows(self) -> None:
        """Submitting an unchanged record performs no write and no audit rows."""
        existing = create_user(
            email="vendor@example.com",
            first_name="Ana",
            last_name="Gómez",
            actor=AdminFactory(),
        )
        obj = User.objects.get(pk=existing.pk)
        before = AuditLog.objects.count()
        _make_admin().save_model(_actor_request(), obj, mock.MagicMock(), change=True)
        existing.refresh_from_db()
        assert AuditLog.objects.count() == before
        assert existing.first_name == "Ana"

    def test_save_model_when_editing_identity_should_emit_one_row_per_field(
        self,
    ) -> None:
        """Identity edits emit a USER_UPDATED row per changed field."""
        existing = create_user(
            email="vendor@example.com",
            first_name="Ana",
            last_name="Gómez",
            actor=AdminFactory(),
        )
        obj = User.objects.get(pk=existing.pk)
        obj.first_name = "Ana María"
        obj.last_name = "Gómez Ruiz"
        _make_admin().save_model(_actor_request(), obj, mock.MagicMock(), change=True)

        existing.refresh_from_db()
        assert existing.first_name == "Ana María"
        assert existing.last_name == "Gómez Ruiz"
        rows = AuditLog.objects.filter(
            action=AuditLog.Action.USER_UPDATED, entity_id=existing.pk
        )
        by_field = {row.field: row for row in rows}
        assert set(by_field) == {"first_name", "last_name"}
        assert by_field["first_name"].old_value == "Ana"
        assert by_field["first_name"].new_value == "Ana María"

    def test_save_model_when_toggling_staff_should_emit_permission_changed(
        self,
    ) -> None:
        """is_staff / is_superuser toggles are PERMISSION_CHANGED, not USER_UPDATED."""
        existing = create_user(
            email="vendor@example.com",
            first_name="Ana",
            last_name="Gómez",
            actor=AdminFactory(),
        )
        obj = User.objects.get(pk=existing.pk)
        obj.is_staff = True
        _make_admin().save_model(_actor_request(), obj, mock.MagicMock(), change=True)

        existing.refresh_from_db()
        assert existing.is_staff is True
        row = AuditLog.objects.get(
            action=AuditLog.Action.PERMISSION_CHANGED,
            entity_id=existing.pk,
            field="is_staff",
        )
        assert (row.old_value, row.new_value) == ("false", "true")

    def test_save_model_when_deactivating_should_route_through_deactivate_user(
        self,
    ) -> None:
        """An is_active toggle routes through the semantic deactivate service."""
        existing = create_user(
            email="vendor@example.com",
            first_name="Ana",
            last_name="Gómez",
            actor=AdminFactory(),
        )
        obj = User.objects.get(pk=existing.pk)
        obj.is_active = False
        _make_admin().save_model(_actor_request(), obj, mock.MagicMock(), change=True)

        existing.refresh_from_db()
        assert existing.is_active is False
        assert (
            AuditLog.objects.filter(
                action=AuditLog.Action.USER_DEACTIVATED, entity_id=existing.pk
            ).count()
            == 1
        )
        assert not AuditLog.objects.filter(
            action=AuditLog.Action.USER_UPDATED, entity_id=existing.pk
        ).exists()


@pytest.mark.django_db
class TestUserAdminSaveRelated:
    """``save_related`` routes membership writes through the service."""

    def _change_form(
        self,
        user: User,
        *,
        groups: tuple[Group, ...] = (),
        permissions: tuple[Permission, ...] = (),
    ) -> mock.MagicMock:
        form = mock.MagicMock()
        form.instance = User.objects.get(pk=user.pk)
        form.cleaned_data = {
            "groups": list(groups),
            "user_permissions": list(permissions),
        }
        return form

    def test_save_related_when_membership_unchanged_should_emit_no_rows(
        self,
    ) -> None:
        """An unchanged membership selection emits no PERMISSION_CHANGED rows."""
        existing = create_user(
            email="vendor@example.com",
            first_name="Ana",
            last_name="Gómez",
            actor=AdminFactory(),
        )
        before = AuditLog.objects.count()
        admin = _make_admin()
        admin.save_related(_actor_request(), self._change_form(existing), [], True)
        assert AuditLog.objects.count() == before

    def test_save_related_when_adding_group_and_permission_should_emit_rows(
        self,
    ) -> None:
        """Group and permission grants each emit one PERMISSION_CHANGED row."""
        existing = create_user(
            email="vendor@example.com",
            first_name="Ana",
            last_name="Gómez",
            actor=AdminFactory(),
        )
        group = Group.objects.create(name="Vendedor")
        permission = Permission.objects.create(
            codename="sales.create_test",
            name="Puede registrar ventas",
            content_type=ContentType.objects.get_for_model(User),
        )
        form = self._change_form(existing, groups=(group,), permissions=(permission,))
        admin = _make_admin()
        admin.save_related(_actor_request(), form, [], True)

        existing.refresh_from_db()
        assert list(existing.groups.values_list("name", flat=True)) == ["Vendedor"]
        assert set(existing.user_permissions.values_list("codename", flat=True)) == {
            "sales.create_test"
        }
        rows = AuditLog.objects.filter(
            action=AuditLog.Action.PERMISSION_CHANGED, entity_id=existing.pk
        )
        by_field = {row.field: row for row in rows}
        assert set(by_field) == {"group.Vendedor", "permission.sales.create_test"}
        assert by_field["group.Vendedor"].old_value == "false"
        assert by_field["group.Vendedor"].new_value == "true"

    def test_save_related_when_removing_group_should_emit_row(self) -> None:
        """A revoked group membership emits a PERMISSION_CHANGED row (true->false)."""
        existing = create_user(
            email="vendor@example.com",
            first_name="Ana",
            last_name="Gómez",
            actor=AdminFactory(),
        )
        group = Group.objects.create(name="Vendedor")
        existing.groups.add(group)
        admin = _make_admin()
        admin.save_related(_actor_request(), self._change_form(existing), [], True)

        existing.refresh_from_db()
        assert not existing.groups.exists()
        row = AuditLog.objects.get(
            action=AuditLog.Action.PERMISSION_CHANGED,
            entity_id=existing.pk,
            field="group.Vendedor",
        )
        assert (row.old_value, row.new_value) == ("true", "false")


@pytest.mark.django_db
class TestUserAdminPrivilegeFieldVisibility:
    """is_staff/is_superuser are hidden from non-superuser actors.

    The hiding is complementary: the real boundary is the ``update_user``
    guard, and since ADR 0014 a non-superuser cannot even reach the Admin
    console. The ``get_fieldsets`` hook is still exercised directly - both the
    add form (``obj is None`` -> ``add_fieldsets``) and the change form go
    through it - so the filtering cannot silently regress, and the superuser
    path is checked end to end over HTTP.
    """

    def _visible_fields(self, actor: User, obj: User | None = None) -> set[str]:
        admin = _make_admin()
        fieldsets = admin.get_fieldsets(request_for(actor), obj)
        return {field for _name, options in fieldsets for field in options["fields"]}

    def test_add_fieldsets_when_actor_is_not_superuser_should_hide_is_staff(
        self, administrador: User
    ) -> None:
        fields = self._visible_fields(administrador)

        assert "is_staff" not in fields
        assert "is_superuser" not in fields

    def test_change_fieldsets_when_actor_is_not_superuser_should_hide_privileges(
        self, administrador: User
    ) -> None:
        fields = self._visible_fields(administrador, UserFactory())

        assert "is_staff" not in fields
        assert "is_superuser" not in fields

    def test_fieldsets_when_actor_is_superuser_should_expose_privileges(self) -> None:
        superuser = cast(User, AdminFactory())

        assert "is_staff" in self._visible_fields(superuser)
        assert "is_staff" in self._visible_fields(superuser, UserFactory())
        assert "is_superuser" in self._visible_fields(superuser, UserFactory())

    def test_change_form_when_actor_is_superuser_should_expose_privilege_fields(
        self,
    ) -> None:
        target = UserFactory()
        http = AdminClient()
        http.force_login(AdminFactory())

        response = http.get(
            reverse("admin:accounts_user_change", args=[str(target.pk)])
        )

        assert response.status_code == 200
        content = response.content.decode()
        assert "id_is_staff" in content
        assert "id_is_superuser" in content

    def test_add_form_when_actor_is_superuser_should_expose_is_staff(self) -> None:
        http = AdminClient()
        http.force_login(AdminFactory())

        response = http.get(reverse("admin:accounts_user_add"))

        assert response.status_code == 200
        assert "id_is_staff" in response.content.decode()


@pytest.mark.django_db
class TestUserAdminActions:
    """The permission-management action moved to the custom screen (ticket 03).

    Managing a User's permissions is now the dedicated
    ``accounts:user_permissions`` screen, reachable from the Usuarios list, so
    the Admin changelist no longer offers the shortcut.
    """

    def test_manage_user_permissions_action_is_removed(self) -> None:
        admin = _make_admin()

        assert "manage_user_permissions" not in admin.get_actions(_actor_request())

    def test_state_change_actions_remain(self) -> None:
        admin = _make_admin()

        actions = admin.get_actions(_actor_request())
        assert "deactivate_selected" in actions
        assert "activate_selected" in actions


@pytest.mark.django_db
class TestUserAdminHttp:
    """HTTP integration through the real admin change view."""

    def test_http_change_assigning_group_persists_and_audits(self) -> None:
        """POSTing a group toggle through the change view persists and audits."""
        admin_client = AdminClient()
        admin_client.force_login(AdminFactory())
        user = User.objects.create_user(
            email="vendor@example.com",
            password="long-enough-password",
            first_name="Ana",
            last_name="Gómez",
        )
        group = Group.objects.create(name="Vendedor")
        url = reverse("admin:accounts_user_change", args=[str(user.pk)])
        data = {
            "email": user.email,
            "password": "",
            "first_name": user.first_name,
            "last_name": user.last_name,
            "is_active": ["on"] if user.is_active else [],
            "is_staff": ["on"] if user.is_staff else [],
            "is_superuser": ["on"] if user.is_superuser else [],
            "groups": [str(group.pk)],
            "user_permissions": [],
            "_save": "Guardar",
        }
        response = admin_client.post(url, data)
        assert response.status_code == 302
        user.refresh_from_db()
        assert list(user.groups.values_list("name", flat=True)) == ["Vendedor"]
        rows = AuditLog.objects.filter(
            action=AuditLog.Action.PERMISSION_CHANGED,
            entity_id=user.pk,
            field="group.Vendedor",
        )
        assert rows.count() == 1
