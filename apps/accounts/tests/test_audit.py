"""Audit-wiring tests for the accounts domain (ticket 11).

Every auditable account operation must emit its semantic AuditLog row
with the acting Administrator as ``user`` and the affected User as the
``entity`` (``actor != subject``). No-op (idempotent) operations must
produce zero rows, and a failure while recording the audit row must
abort the business write (the two rows share one transaction).
"""

import pytest
from django.contrib.auth.models import Group, Permission
from django.contrib.contenttypes.models import ContentType

from apps.accounts.models import User
from apps.accounts.services import (
    activate_user,
    apply_user_permissions,
    create_user,
    deactivate_user,
    update_user,
)
from apps.accounts.tests.factories import AdminFactory
from apps.audit.models import AuditLog


def _make_test_permission(codename: str, name: str | None = None) -> Permission:
    """Create a test permission attached to the User content type."""
    return Permission.objects.create(
        codename=codename,
        name=name or f"Test permission {codename}",
        content_type=ContentType.objects.get_for_model(User),
    )


@pytest.mark.django_db
class TestCreateUserAudit:
    """create_user always leaves exactly one USER_CREATED row."""

    def test_create_should_record_single_row_with_actor_and_entity(self) -> None:
        """The created User is the entity; the Administrator is the actor."""
        administrator = AdminFactory()
        created = create_user(
            email="vendor@example.com",
            first_name="Ana",
            last_name="Gómez",
            actor=administrator,
        )
        rows = AuditLog.objects.filter(
            action=AuditLog.Action.USER_CREATED,
            entity_type="accounts.user",
            entity_id=created.pk,
        )
        assert rows.count() == 1
        row = rows.get()
        assert row.user_id == administrator.pk
        assert row.field is None
        assert row.old_value is None
        assert row.new_value is None

    def test_create_without_actor_should_record_null_user(self) -> None:
        """System-created users record ``user=None`` (no actor)."""
        created = create_user(
            email="bootstrap@example.com",
            first_name="Boot",
            last_name="Strap",
        )
        row = AuditLog.objects.get(
            action=AuditLog.Action.USER_CREATED, entity_id=created.pk
        )
        assert row.user_id is None

    def test_create_when_audit_fails_should_rollback_user_creation(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A failing audit write aborts the operation: no user, no orphan row."""
        from apps.audit.exceptions import AuditLogWriteError

        def explode(**_: object) -> AuditLog:
            raise AuditLogWriteError()

        monkeypatch.setattr(
            "apps.accounts.services.log_action",
            explode,
        )
        with pytest.raises(AuditLogWriteError):
            create_user(
                email="poison@example.com",
                first_name="Ana",
                last_name="Gómez",
            )
        assert not User.objects.filter(email="poison@example.com").exists()
        assert AuditLog.objects.filter(entity_type="accounts.user").count() == 0


@pytest.mark.django_db
class TestUserActivationAudit:
    """deactivate_user/activate_user emit one row per real transition."""

    def test_deactivate_should_record_row_with_old_and_new_values(self) -> None:
        """Deactivation records is_active true->false against the entity."""
        administrator = AdminFactory()
        target = create_user(
            email="vendor@example.com",
            first_name="Ana",
            last_name="Gómez",
        )
        deactivate_user(target, actor=administrator)
        rows = AuditLog.objects.filter(
            action=AuditLog.Action.USER_DEACTIVATED, entity_id=target.pk
        )
        assert rows.count() == 1
        row = rows.get()
        assert row.user_id == administrator.pk
        assert row.field == "is_active"
        assert row.old_value == "true"
        assert row.new_value == "false"

    def test_deactivate_when_already_inactive_should_emit_no_rows(self) -> None:
        """Idempotent deactivation leaves zero audit rows."""
        target = create_user(
            email="vendor@example.com",
            first_name="Ana",
            last_name="Gómez",
        )
        deactivate_user(target, actor=AdminFactory())
        deactivate_user(target, actor=AdminFactory())
        assert (
            AuditLog.objects.filter(action=AuditLog.Action.USER_DEACTIVATED).count()
            == 1
        )

    def test_activate_should_record_row_and_reactivation_cycle_is_traceable(
        self,
    ) -> None:
        """Activating records false->true; the deactivate/activate pair is explicit."""
        target = create_user(
            email="vendor@example.com",
            first_name="Ana",
            last_name="Gómez",
        )
        deactivate_user(target, actor=AdminFactory())
        activate_user(target, actor=AdminFactory())
        actions = list(
            AuditLog.objects.filter(entity_id=target.pk)
            .order_by("created_at", "id")
            .values_list("action", "old_value", "new_value")
        )
        assert actions == [
            (AuditLog.Action.USER_CREATED, None, None),
            (AuditLog.Action.USER_DEACTIVATED, "true", "false"),
            (AuditLog.Action.USER_ACTIVATED, "false", "true"),
        ]


@pytest.mark.django_db
class TestUpdateUserAudit:
    """update_user emits USER_UPDATED/PERMISSION_CHANGED per changed field."""

    def test_update_single_field_should_emit_one_row(self) -> None:
        """Changing one field produces one audit row with old/new."""
        administrator = AdminFactory()
        target = create_user(
            email="vendor@example.com",
            first_name="Ana",
            last_name="Gómez",
        )
        update_user(
            target,
            email=target.email,
            first_name="Ana María",
            last_name=target.last_name,
            is_staff=target.is_staff,
            is_superuser=target.is_superuser,
            actor=administrator,
        )
        rows = AuditLog.objects.filter(
            action=AuditLog.Action.USER_UPDATED, entity_id=target.pk
        )
        assert rows.count() == 1
        row = rows.get()
        assert row.user_id == administrator.pk
        assert row.field == "first_name"
        assert row.old_value == "Ana"
        assert row.new_value == "Ana María"

    def test_update_multiple_fields_should_emit_one_row_per_field(self) -> None:
        """Changing multiple fields produces one row per changed field."""
        administrator = AdminFactory()
        target = create_user(
            email="vendor@example.com",
            first_name="Ana",
            last_name="Gómez",
        )
        update_user(
            target,
            email="new@example.com",
            first_name="Ana María",
            last_name="Gómez López",
            is_staff=target.is_staff,
            is_superuser=target.is_superuser,
            actor=administrator,
        )
        rows = list(
            AuditLog.objects.filter(
                action=AuditLog.Action.USER_UPDATED, entity_id=target.pk
            ).order_by("field")
        )
        assert len(rows) == 3
        by_field = {row.field: row for row in rows}
        assert set(by_field) == {"email", "first_name", "last_name"}
        assert by_field["email"].action == AuditLog.Action.USER_UPDATED
        assert by_field["first_name"].action == AuditLog.Action.USER_UPDATED
        assert by_field["last_name"].action == AuditLog.Action.USER_UPDATED

    def test_update_when_nothing_changed_should_emit_no_rows(self) -> None:
        """Re-submitting identical values writes no audit rows."""
        administrator = AdminFactory()
        target = create_user(
            email="vendor@example.com",
            first_name="Ana",
            last_name="Gómez",
        )
        update_user(
            target,
            email=target.email,
            first_name=target.first_name,
            last_name=target.last_name,
            is_staff=target.is_staff,
            is_superuser=target.is_superuser,
            actor=administrator,
        )
        assert (
            AuditLog.objects.filter(
                entity_type="accounts.user", entity_id=target.pk
            ).count()
            == 1  # only USER_CREATED
        )

    def test_is_staff_change_should_emit_permission_changed(self) -> None:
        """Toggling is_staff records PERMISSION_CHANGED, not USER_UPDATED."""
        administrator = AdminFactory()
        target = create_user(
            email="vendor@example.com",
            first_name="Ana",
            last_name="Gómez",
        )
        update_user(
            target,
            email=target.email,
            first_name=target.first_name,
            last_name=target.last_name,
            is_staff=True,
            is_superuser=target.is_superuser,
            actor=administrator,
        )
        rows = AuditLog.objects.filter(
            action=AuditLog.Action.PERMISSION_CHANGED, entity_id=target.pk
        )
        assert rows.count() == 1
        row = rows.get()
        assert row.field == "is_staff"
        assert row.old_value == "false"
        assert row.new_value == "true"

    def test_is_superuser_change_should_emit_permission_changed(self) -> None:
        """Toggling is_superuser records PERMISSION_CHANGED."""
        administrator = AdminFactory()
        target = create_user(
            email="vendor@example.com",
            first_name="Ana",
            last_name="Gómez",
        )
        update_user(
            target,
            email=target.email,
            first_name=target.first_name,
            last_name=target.last_name,
            is_staff=target.is_staff,
            is_superuser=True,
            actor=administrator,
        )
        rows = AuditLog.objects.filter(
            action=AuditLog.Action.PERMISSION_CHANGED, entity_id=target.pk
        )
        assert rows.count() == 1
        row = rows.get()
        assert row.field == "is_superuser"
        assert row.old_value == "false"
        assert row.new_value == "true"

    def test_update_without_actor_should_record_null_user(self) -> None:
        """System-initiated update records user=None."""
        target = create_user(
            email="vendor@example.com",
            first_name="Ana",
            last_name="Gómez",
        )
        update_user(
            target,
            email=target.email,
            first_name="Ana María",
            last_name=target.last_name,
            is_staff=target.is_staff,
            is_superuser=target.is_superuser,
        )
        row = AuditLog.objects.get(
            action=AuditLog.Action.USER_UPDATED, entity_id=target.pk
        )
        assert row.user_id is None


@pytest.mark.django_db
class TestApplyUserPermissionsAudit:
    """apply_user_permissions emits PERMISSION_CHANGED per group/permission change."""

    def test_add_group_should_emit_one_row(self) -> None:
        """Adding a group records PERMISSION_CHANGED with field=group.<name>."""
        administrator = AdminFactory()
        target = create_user(
            email="vendor@example.com",
            first_name="Ana",
            last_name="Gómez",
        )
        Group.objects.create(name="Administrador")
        apply_user_permissions(
            target,
            target_group_names={"Administrador"},
            target_permission_codenames=set(),
            actor=administrator,
        )
        rows = AuditLog.objects.filter(
            action=AuditLog.Action.PERMISSION_CHANGED,
            entity_id=target.pk,
            field="group.Administrador",
        )
        assert rows.count() == 1
        row = rows.get()
        assert row.user_id == administrator.pk
        assert row.old_value == "false"
        assert row.new_value == "true"

    def test_remove_group_should_emit_one_row(self) -> None:
        """Removing a group records PERMISSION_CHANGED with old=true new=false."""
        administrator = AdminFactory()
        target = create_user(
            email="vendor@example.com",
            first_name="Ana",
            last_name="Gómez",
        )
        group = Group.objects.create(name="Administrador")
        target.groups.add(group)
        apply_user_permissions(
            target,
            target_group_names=set(),
            target_permission_codenames=set(),
            actor=administrator,
        )
        rows = AuditLog.objects.filter(
            action=AuditLog.Action.PERMISSION_CHANGED,
            entity_id=target.pk,
            field="group.Administrador",
        )
        assert rows.count() == 1
        row = rows.get()
        assert row.old_value == "true"
        assert row.new_value == "false"

    def test_add_permission_should_emit_one_row(self) -> None:
        """Adding a user permission records PERMISSION_CHANGED with
        field=permission.<codename>."""
        administrator = AdminFactory()
        target = create_user(
            email="vendor@example.com",
            first_name="Ana",
            last_name="Gómez",
        )
        _make_test_permission("sales_create", "Puede registrar ventas")
        apply_user_permissions(
            target,
            target_group_names=set(),
            target_permission_codenames={"sales_create"},
            actor=administrator,
        )
        rows = AuditLog.objects.filter(
            action=AuditLog.Action.PERMISSION_CHANGED,
            entity_id=target.pk,
            field="permission.sales_create",
        )
        assert rows.count() == 1
        row = rows.get()
        assert row.user_id == administrator.pk
        assert row.old_value == "false"
        assert row.new_value == "true"

    def test_remove_permission_should_emit_one_row(self) -> None:
        """Removing a user permission records old=true new=false."""
        administrator = AdminFactory()
        target = create_user(
            email="vendor@example.com",
            first_name="Ana",
            last_name="Gómez",
        )
        perm = _make_test_permission("sales_create", "Puede registrar ventas")
        target.user_permissions.add(perm)
        apply_user_permissions(
            target,
            target_group_names=set(),
            target_permission_codenames=set(),
            actor=administrator,
        )
        rows = AuditLog.objects.filter(
            action=AuditLog.Action.PERMISSION_CHANGED,
            entity_id=target.pk,
            field="permission.sales_create",
        )
        assert rows.count() == 1
        row = rows.get()
        assert row.old_value == "true"
        assert row.new_value == "false"

    def test_multiple_groups_and_permissions_should_emit_rows_for_each(self) -> None:
        """Multiple group/permission changes produce one row per item."""
        administrator = AdminFactory()
        target = create_user(
            email="vendor@example.com",
            first_name="Ana",
            last_name="Gómez",
        )
        Group.objects.create(name="GroupA")
        Group.objects.create(name="GroupB")
        _make_test_permission("sales_create", "Puede registrar ventas")
        _make_test_permission("sales_view", "Puede ver ventas")
        apply_user_permissions(
            target,
            target_group_names={"GroupA", "GroupB"},
            target_permission_codenames={"sales_create", "sales_view"},
            actor=administrator,
        )
        rows = list(
            AuditLog.objects.filter(
                action=AuditLog.Action.PERMISSION_CHANGED, entity_id=target.pk
            ).order_by("field")
        )
        assert len(rows) == 4
        fields = {row.field for row in rows}
        assert fields == {
            "group.GroupA",
            "group.GroupB",
            "permission.sales_create",
            "permission.sales_view",
        }
        assert all(row.user_id == administrator.pk for row in rows)

    def test_when_nothing_changed_should_emit_no_rows(self) -> None:
        """Submitting the same groups/permissions emits zero rows."""
        administrator = AdminFactory()
        target = create_user(
            email="vendor@example.com",
            first_name="Ana",
            last_name="Gómez",
        )
        apply_user_permissions(
            target,
            target_group_names=set(),
            target_permission_codenames=set(),
            actor=administrator,
        )
        assert (
            AuditLog.objects.filter(
                action=AuditLog.Action.PERMISSION_CHANGED, entity_id=target.pk
            ).count()
            == 0
        )

    def test_actor_and_entity_are_correct(self) -> None:
        """Actor is the administrator; entity is the target user."""
        administrator = AdminFactory()
        target = create_user(
            email="vendor@example.com",
            first_name="Ana",
            last_name="Gómez",
        )
        Group.objects.create(name="Administrador")
        apply_user_permissions(
            target,
            target_group_names={"Administrador"},
            target_permission_codenames=set(),
            actor=administrator,
        )
        row = AuditLog.objects.get(
            action=AuditLog.Action.PERMISSION_CHANGED, entity_id=target.pk
        )
        assert row.user_id == administrator.pk
        assert row.entity_id == target.pk
