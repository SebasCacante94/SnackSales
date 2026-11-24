"""Service tests for ``update_own_profile`` (My Profile ticket 02).

The self-service seam lets a User persist only their own Nombre and Apellido
from the "Mi perfil" screen. It delegates to the existing ``update_user``,
handing it the User's *current* email and privilege flags so the narrow
signature is what keeps email, state, privileges, groups and permissions out
of reach (an adulterated POST with extra keys has no seam to reach them), and
a superuser never loses ``is_staff``/``is_superuser`` on save.

The per-field ``USER_UPDATED`` audit wiring of ``update_user`` is preserved
unchanged, one row per field that actually changed, with the User themselves
as the actor. A submission with no real change writes and audits nothing but
still returns normally.
"""

import inspect
from typing import cast
from unittest.mock import patch

import pytest

from apps.accounts.exceptions import UserNameRequiredError
from apps.accounts.models import User
from apps.accounts.services import update_own_profile
from apps.accounts.tests.factories import AdminFactory, VendorFactory
from apps.audit.models import AuditLog

pytestmark = pytest.mark.django_db


class TestUpdateOwnProfileIdentity:
    """The self-service seam persists Nombre and Apellido."""

    def test_names_when_changed_should_persist_them(self) -> None:
        user = cast(User, VendorFactory())

        result = update_own_profile(
            user, first_name="Ana", last_name="Gómez", actor=user
        )

        result.refresh_from_db()
        assert result.first_name == "Ana"
        assert result.last_name == "Gómez"

    def test_names_when_padded_with_whitespace_should_be_stripped(self) -> None:
        user = cast(User, VendorFactory())

        update_own_profile(
            user, first_name="  Ana María ", last_name="  Gómez  ", actor=user
        )

        user.refresh_from_db()
        assert user.first_name == "Ana María"
        assert user.last_name == "Gómez"


class TestUpdateOwnProfileNeverTouchesUnauthorizedData:
    """The narrow signature is the boundary: only the two name fields move."""

    def test_email_when_profile_updated_should_stay_untouched(self) -> None:
        user = cast(User, VendorFactory())
        old_email = user.email

        update_own_profile(user, first_name="Ana", last_name="Gómez", actor=user)

        user.refresh_from_db()
        assert user.email == old_email

    def test_superuser_when_updating_own_profile_should_keep_privileges(self) -> None:
        admin = cast(User, AdminFactory())
        assert admin.is_staff
        assert admin.is_superuser

        result = update_own_profile(
            admin, first_name="Ana", last_name="Gómez", actor=admin
        )

        result.refresh_from_db()
        assert result.is_staff is True
        assert result.is_superuser is True
        assert not AuditLog.objects.filter(
            action=AuditLog.Action.PERMISSION_CHANGED, entity_id=admin.pk
        ).exists()

    def test_staff_flag_when_administrator_without_superuser_should_stay_true(
        self,
    ) -> None:
        admin = cast(User, AdminFactory(is_superuser=False))

        result = update_own_profile(
            admin, first_name="Ana", last_name="Gómez", actor=admin
        )

        result.refresh_from_db()
        assert result.is_staff is True
        assert result.is_superuser is False
        assert not AuditLog.objects.filter(
            action=AuditLog.Action.PERMISSION_CHANGED, entity_id=admin.pk
        ).exists()

    def test_state_groups_and_password_when_profile_updated_should_stay_untouched(
        self,
    ) -> None:
        user = cast(User, VendorFactory())
        group_names_before = set(user.groups.values_list("name", flat=True))
        permission_codenames_before = set(
            user.user_permissions.values_list("codename", flat=True)
        )
        password_before = user.password

        update_own_profile(user, first_name="Ana", last_name="Gómez", actor=user)

        user.refresh_from_db()
        assert user.is_active is True
        assert set(user.groups.values_list("name", flat=True)) == group_names_before
        assert (
            set(user.user_permissions.values_list("codename", flat=True))
            == permission_codenames_before
        )
        assert user.password == password_before

    def test_signature_when_adulterated_should_exclude_unauthorized_fields(
        self,
    ) -> None:
        """The narrow signature is the boundary: extra keys have no seam.

        An adulterated POST cannot reach email, state, privileges, groups or
        permissions because the use case accepts none of them as arguments.
        """
        parameters = set(inspect.signature(update_own_profile).parameters)
        assert parameters == {"user", "first_name", "last_name", "actor"}


class TestUpdateOwnProfileAudit:
    """Per-field USER_UPDATED rows, actor = the User themselves."""

    def test_audit_when_names_change_should_record_each_field_with_actor(self) -> None:
        user = cast(User, VendorFactory())

        update_own_profile(user, first_name="Ana", last_name="Gómez", actor=user)

        rows = AuditLog.objects.filter(
            action=AuditLog.Action.USER_UPDATED,
            entity_type="accounts.user",
            entity_id=user.pk,
        )
        assert {row.field for row in rows} == {"first_name", "last_name"}
        assert all(row.user_id == user.pk for row in rows)

    def test_audit_when_only_one_field_changes_should_record_that_field(self) -> None:
        user = cast(User, VendorFactory())

        update_own_profile(
            user, first_name=user.first_name, last_name="Gómez", actor=user
        )

        rows = AuditLog.objects.filter(
            action=AuditLog.Action.USER_UPDATED, entity_id=user.pk
        )
        assert {row.field for row in rows} == {"last_name"}

    def test_audit_when_submission_is_unchanged_should_emit_no_rows(self) -> None:
        user = cast(User, VendorFactory())

        update_own_profile(
            user, first_name=user.first_name, last_name=user.last_name, actor=user
        )

        assert not AuditLog.objects.filter(
            action=AuditLog.Action.USER_UPDATED, entity_id=user.pk
        ).exists()

    def test_no_change_should_not_write_the_user_row(self) -> None:
        """UIX-124: an identical submission is a real no-op, not a redundant save."""
        user = cast(User, VendorFactory())

        with patch.object(User, "save", autospec=True) as save:
            update_own_profile(
                user,
                first_name=user.first_name,
                last_name=user.last_name,
                actor=user,
            )

        save.assert_not_called()

    def test_blank_name_when_submitted_should_raise_and_write_nothing(self) -> None:
        user = cast(User, VendorFactory())

        with pytest.raises(UserNameRequiredError):
            update_own_profile(user, first_name="   ", last_name="Gómez", actor=user)

        user.refresh_from_db()
        assert user.first_name != ""
        assert not AuditLog.objects.filter(entity_id=user.pk).exists()
