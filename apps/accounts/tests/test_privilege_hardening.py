"""Privilege-change guard on ``update_user`` (user-management ticket 02).

Only a superuser may flip ``is_staff`` / ``is_superuser``. The guard lives
in the service layer - the real boundary - so a crafted request that skips
the Admin form still cannot escalate. A no-op (resubmitting the current
value) is not a change and never trips the guard, which is what keeps the
forthcoming ``update_general_user`` (forcing both flags to ``False``) and
ordinary Admin edits working.

The Admin hiding of those fields is complementary and is tested separately.
"""

import pytest

from apps.accounts.exceptions import PrivilegeChangeNotAllowedError
from apps.accounts.models import User
from apps.accounts.services import update_user
from apps.accounts.tests.factories import AdminFactory, UserFactory
from apps.audit.models import AuditLog

pytestmark = pytest.mark.django_db


def _update(
    target: User,
    actor: User | None,
    *,
    is_staff: bool | None = None,
    is_superuser: bool | None = None,
) -> User:
    """Call ``update_user`` on ``target`` with its identity fields unchanged."""
    return update_user(
        target,
        email=target.email,
        first_name=target.first_name,
        last_name=target.last_name,
        is_staff=target.is_staff if is_staff is None else is_staff,
        is_superuser=target.is_superuser if is_superuser is None else is_superuser,
        actor=actor,
    )


class TestNonSuperuserCannotChangePrivileges:
    """A non-superuser actor (or no actor) may never escalate an account."""

    @pytest.mark.parametrize(
        ("is_staff", "is_superuser"),
        [(True, False), (False, True), (True, True)],
    )
    def test_changing_a_flag_when_actor_is_not_superuser_should_raise_and_write_nothing(
        self, administrador: User, is_staff: bool, is_superuser: bool
    ) -> None:
        target = UserFactory()

        with pytest.raises(PrivilegeChangeNotAllowedError):
            _update(target, administrador, is_staff=is_staff, is_superuser=is_superuser)

        target.refresh_from_db()
        assert target.is_staff is False
        assert target.is_superuser is False
        assert not AuditLog.objects.filter(
            action=AuditLog.Action.PERMISSION_CHANGED, entity_id=target.pk
        ).exists()

    def test_changing_a_flag_when_no_actor_should_raise(self) -> None:
        """A system-initiated call is not a superuser either."""
        target = UserFactory()

        with pytest.raises(PrivilegeChangeNotAllowedError):
            _update(target, None, is_staff=True)

        target.refresh_from_db()
        assert target.is_staff is False

    def test_resubmitting_the_same_flags_when_actor_is_not_superuser_should_not_raise(
        self, administrador: User
    ) -> None:
        """A no-op is not a change, so the Admin edit path keeps working."""
        target = UserFactory()

        result = _update(target, administrador, is_staff=False, is_superuser=False)

        assert result.is_staff is False
        assert result.is_superuser is False

    def test_editing_identity_and_forcing_flags_false_should_succeed(
        self, administrador: User
    ) -> None:
        """The ``update_general_user`` shape: flags stay at their defaults."""
        target = UserFactory()

        update_user(
            target,
            email="new@example.com",
            first_name="Ana María",
            last_name="Gómez",
            is_staff=False,
            is_superuser=False,
            actor=administrador,
        )

        target.refresh_from_db()
        assert target.email == "new@example.com"
        assert target.first_name == "Ana María"
        assert target.is_staff is False
        assert not AuditLog.objects.filter(
            action=AuditLog.Action.PERMISSION_CHANGED, entity_id=target.pk
        ).exists()
        assert AuditLog.objects.filter(
            action=AuditLog.Action.USER_UPDATED, entity_id=target.pk
        ).exists()


class TestSuperuserKeepsAdministrativeControl:
    """A superuser retains the intended administrative behavior."""

    def test_changing_privilege_flags_when_actor_is_superuser_should_succeed_and_audit(
        self,
    ) -> None:
        actor = AdminFactory()
        target = UserFactory()

        update_user(
            target,
            email=target.email,
            first_name=target.first_name,
            last_name=target.last_name,
            is_staff=True,
            is_superuser=True,
            actor=actor,
        )

        target.refresh_from_db()
        assert target.is_staff is True
        assert target.is_superuser is True
        rows = AuditLog.objects.filter(
            action=AuditLog.Action.PERMISSION_CHANGED, entity_id=target.pk
        )
        assert {row.field for row in rows} == {"is_staff", "is_superuser"}
        assert all(row.user_id == actor.pk for row in rows)
