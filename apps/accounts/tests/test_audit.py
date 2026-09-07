"""Audit-wiring tests for the accounts domain (ticket 11).

Every auditable account operation must emit its semantic AuditLog row
with the acting Administrator as ``user`` and the affected User as the
``entity`` (``actor != subject``). No-op (idempotent) operations must
produce zero rows, and a failure while recording the audit row must
abort the business write (the two rows share one transaction).
"""

import pytest

from apps.accounts.models import User
from apps.accounts.services import activate_user, create_user, deactivate_user
from apps.accounts.tests.factories import AdminFactory
from apps.audit.models import AuditLog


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
