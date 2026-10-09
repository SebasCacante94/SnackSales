"""Service tests for ``update_general_user`` (user-management ticket 06).

The service seam of the "Editar usuario" screen: it must persist Nombre,
Apellido and Correo through the existing ``update_user`` while forcing both
privilege flags to ``False`` (a no-op that never trips the ticket-02
guard) and never touching password, groups, permissions or ``is_active``.
The per-field ``USER_UPDATED`` audit wiring of ``update_user`` is preserved
unchanged, one row per field that actually changed.
"""

from typing import cast

import pytest

from apps.accounts.exceptions import UserNameRequiredError
from apps.accounts.models import User
from apps.accounts.services import update_general_user
from apps.accounts.tests.factories import AdminFactory, VendorFactory
from apps.audit.models import AuditLog

pytestmark = pytest.mark.django_db


def _non_superuser_actor() -> User:
    """Return a plain Administrator who is not a superuser."""
    return cast(User, AdminFactory(is_superuser=False))


class TestUpdateGeneralUserIdentity:
    """The wrapper persists the three editable identity fields."""

    def test_identity_fields_when_all_change_should_persist_them(self) -> None:
        vendor = VendorFactory()
        actor = _non_superuser_actor()

        result = update_general_user(
            vendor,
            email="nuevo@example.com",
            first_name="Ana",
            last_name="Gómez",
            actor=actor,
        )

        result.refresh_from_db()
        assert result.email == "nuevo@example.com"
        assert result.first_name == "Ana"
        assert result.last_name == "Gómez"

    def test_email_when_padded_with_whitespace_and_case_should_be_normalized(
        self,
    ) -> None:
        vendor = VendorFactory()

        update_general_user(
            vendor,
            email="  NUEVO@Example.COM ",
            first_name=vendor.first_name,
            last_name=vendor.last_name,
            actor=_non_superuser_actor(),
        )

        vendor.refresh_from_db()
        assert vendor.email == "nuevo@example.com"

    def test_names_when_padded_with_whitespace_should_be_stripped(self) -> None:
        vendor = VendorFactory()

        update_general_user(
            vendor,
            email=vendor.email,
            first_name="  Ana María ",
            last_name="  Gómez  ",
            actor=_non_superuser_actor(),
        )

        vendor.refresh_from_db()
        assert vendor.first_name == "Ana María"
        assert vendor.last_name == "Gómez"


class TestUpdateGeneralUserNeverTouchesState:
    """The wrapper keeps the scope narrow: identity only."""

    def test_privilege_flags_when_identity_edited_should_stay_false_without_auditing(
        self,
    ) -> None:
        """The ticket-02 guard fires only on real changes, never on this no-op."""
        vendor = VendorFactory()

        result = update_general_user(
            vendor,
            email="nuevo@example.com",
            first_name="Ana",
            last_name="Gómez",
            actor=_non_superuser_actor(),
        )

        assert result.is_staff is False
        assert result.is_superuser is False
        assert not AuditLog.objects.filter(
            action=AuditLog.Action.PERMISSION_CHANGED, entity_id=vendor.pk
        ).exists()

    def test_inactive_user_when_identity_edited_should_stay_inactive(self) -> None:
        """Editing an inactive General User does not reactivate the account."""
        vendor = VendorFactory(is_active=False)

        update_general_user(
            vendor,
            email=vendor.email,
            first_name=vendor.first_name,
            last_name=vendor.last_name,
            actor=_non_superuser_actor(),
        )

        vendor.refresh_from_db()
        assert vendor.is_active is False

    def test_password_groups_and_permissions_when_edited_should_stay_untouched(
        self,
    ) -> None:
        vendor = VendorFactory()
        group_names_before = set(vendor.groups.values_list("name", flat=True))
        permission_codenames_before = set(
            vendor.user_permissions.values_list("codename", flat=True)
        )
        password_before = vendor.password
        assert "Usuario general" in group_names_before

        update_general_user(
            vendor,
            email="nuevo@example.com",
            first_name="Ana",
            last_name="Gómez",
            actor=_non_superuser_actor(),
        )

        vendor.refresh_from_db()
        assert set(vendor.groups.values_list("name", flat=True)) == group_names_before
        assert (
            set(vendor.user_permissions.values_list("codename", flat=True))
            == permission_codenames_before
        )
        assert vendor.password == password_before

    def test_blank_name_when_submitted_should_raise_and_write_nothing(self) -> None:
        vendor = VendorFactory()

        with pytest.raises(UserNameRequiredError):
            update_general_user(
                vendor,
                email="nuevo@example.com",
                first_name="   ",
                last_name="Gómez",
                actor=_non_superuser_actor(),
            )

        vendor.refresh_from_db()
        assert vendor.email != "nuevo@example.com"
        assert vendor.first_name != ""


class TestUpdateGeneralUserAudit:
    """The per-field USER_UPDATED wiring of ``update_user`` is preserved."""

    def test_audit_when_fields_change_should_record_each_field_with_actor(self) -> None:
        vendor = VendorFactory()
        actor = _non_superuser_actor()

        update_general_user(
            vendor,
            email="nuevo@example.com",
            first_name="Ana",
            last_name="Gómez",
            actor=actor,
        )

        rows = AuditLog.objects.filter(
            action=AuditLog.Action.USER_UPDATED,
            entity_type="accounts.user",
            entity_id=vendor.pk,
        )
        assert {row.field for row in rows} == {"email", "first_name", "last_name"}
        assert all(row.user_id == actor.pk for row in rows)

    def test_audit_when_email_changes_should_record_old_and_new_value(self) -> None:
        vendor = VendorFactory()
        old_email = vendor.email

        update_general_user(
            vendor,
            email="cambio@example.com",
            first_name=vendor.first_name,
            last_name=vendor.last_name,
            actor=_non_superuser_actor(),
        )

        row = AuditLog.objects.get(
            action=AuditLog.Action.USER_UPDATED,
            entity_type="accounts.user",
            entity_id=vendor.pk,
            field="email",
        )
        assert row.old_value == old_email
        assert row.new_value == "cambio@example.com"

    def test_audit_when_submission_is_unchanged_should_emit_no_rows(self) -> None:
        vendor = VendorFactory()

        update_general_user(
            vendor,
            email=vendor.email,
            first_name=vendor.first_name,
            last_name=vendor.last_name,
            actor=_non_superuser_actor(),
        )

        assert not AuditLog.objects.filter(
            action=AuditLog.Action.USER_UPDATED, entity_id=vendor.pk
        ).exists()
