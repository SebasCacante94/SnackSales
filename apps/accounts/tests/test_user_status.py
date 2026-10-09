"""Derived User state and queryset predicates (user-management ticket 01).

``user_status`` is the single helper that turns the two stored facts
(``is_active`` plus password usability) into the three states the Usuarios
module speaks. ``general_user_queryset`` and ``apply_user_status_filter``
reproduce, in SQL, the ``is_general_user`` predicate and the
Invitación-pendiente predicate so screens and tests agree by construction.

Every SQL-side assertion is compared against the Python predicate on the
same population, so the internal hash format of an unusable password never
becomes a contract.
"""

import pytest
from django.contrib.auth.models import Group

from apps.accounts.models import User
from apps.accounts.permissions import (
    ADMINISTRATOR_GROUP_NAME,
    DEFAULT_GROUP_NAME,
    is_general_user,
)
from apps.accounts.services import (
    UserStatus,
    apply_user_status_filter,
    general_user_queryset,
    user_status,
)
from apps.accounts.tests.factories import AdminFactory, UserFactory, VendorFactory

pytestmark = pytest.mark.django_db


@pytest.mark.parametrize(
    ("is_active", "password_state", "expected"),
    [
        (True, "usable", UserStatus.ACTIVE),
        (True, "empty", UserStatus.ACTIVE),
        (True, "unusable", UserStatus.PENDING_INVITATION),
        (False, "usable", UserStatus.INACTIVE),
        (False, "empty", UserStatus.INACTIVE),
        (False, "unusable", UserStatus.INACTIVE),
    ],
)
def test_user_status_when_given_active_and_password_state_should_return_derived_state(
    is_active: bool, password_state: str, expected: UserStatus
) -> None:
    """INACTIVE wins over the password dimension; otherwise password decides."""
    user = UserFactory(is_active=is_active)
    if password_state == "unusable":
        user.set_unusable_password()
        user.save(update_fields=["password"])
    elif password_state == "empty":
        User.objects.filter(pk=user.pk).update(password="")
        user.refresh_from_db()

    assert user_status(user) is expected


def test_pending_invitation_filter_when_passwords_vary_should_match_predicate() -> None:
    """The SQL predicate is equivalent to ``not has_usable_password()``.

    Covers the three password edge cases (usable hash, empty string,
    unusable hash) against both active and inactive accounts, so the queryset
    never diverges from the Python predicate it mirrors.
    """
    pending = UserFactory(is_active=True)
    pending.set_unusable_password()
    pending.save(update_fields=["password"])
    UserFactory(is_active=True)
    empty = UserFactory(is_active=True)
    User.objects.filter(pk=empty.pk).update(password="")
    inactive = UserFactory(is_active=False)
    inactive.set_unusable_password()
    inactive.save(update_fields=["password"])

    from_predicate = {
        user.pk
        for user in User.objects.all()
        if user.is_active and not user.has_usable_password()
    }
    from_derived_state = {
        user.pk
        for user in User.objects.all()
        if user_status(user) is UserStatus.PENDING_INVITATION
    }
    from_queryset = set(
        apply_user_status_filter(
            User.objects.all(), UserStatus.PENDING_INVITATION
        ).values_list("pk", flat=True)
    )

    assert from_queryset == from_predicate == from_derived_state
    assert len(from_queryset) == 1


def test_active_filter_when_pending_invitation_present_should_include_it() -> None:
    """``ACTIVE`` is ``is_active=True``, so it also lists pending invitations."""
    active = VendorFactory(is_active=True)
    pending = VendorFactory(is_active=True)
    pending.set_unusable_password()
    pending.save(update_fields=["password"])
    VendorFactory(is_active=False)

    result = set(
        apply_user_status_filter(User.objects.all(), UserStatus.ACTIVE).values_list(
            "pk", flat=True
        )
    )

    assert result == {active.pk, pending.pk}


def test_inactive_filter_when_mixed_states_should_return_only_inactive_users() -> None:
    """``INACTIVE`` is ``is_active=False``, regardless of password state."""
    VendorFactory(is_active=True)
    inactive = VendorFactory(is_active=False)
    inactive.set_unusable_password()
    inactive.save(update_fields=["password"])
    other_inactive = VendorFactory(is_active=False)

    result = set(
        apply_user_status_filter(User.objects.all(), UserStatus.INACTIVE).values_list(
            "pk", flat=True
        )
    )

    assert result == {inactive.pk, other_inactive.pk}


def test_no_status_filter_when_none_passed_should_leave_the_queryset_untouched() -> (
    None
):
    """``None`` is the "Todos" option: no narrowing at all."""
    VendorFactory(is_active=True)
    VendorFactory(is_active=False)

    assert apply_user_status_filter(User.objects.all(), None).count() == 2


def test_general_user_queryset_when_mixed_population_should_match_is_general_user() -> (
    None
):
    """The queryset twins ``is_general_user`` over a mixed population."""
    vendor = VendorFactory()

    dual_group = VendorFactory()
    dual_group.groups.add(Group.objects.get(name=ADMINISTRATOR_GROUP_NAME))

    AdminFactory(is_superuser=False)
    AdminFactory(is_superuser=False).groups.add(
        Group.objects.get(name=ADMINISTRATOR_GROUP_NAME)
    )

    superuser = AdminFactory()
    superuser.groups.add(Group.objects.get(name=DEFAULT_GROUP_NAME))

    UserFactory()

    from_predicate = {user.pk for user in User.objects.all() if is_general_user(user)}

    assert from_predicate == {vendor.pk}
    assert set(general_user_queryset().values_list("pk", flat=True)) == from_predicate
    assert general_user_queryset().count() == len(from_predicate)


def test_general_user_queryset_when_actor_given_should_exclude_the_actor() -> None:
    """The acting Administrator never appears in the list they are managing."""
    actor = VendorFactory()
    other = VendorFactory()

    assert set(general_user_queryset(actor=actor).values_list("pk", flat=True)) == {
        other.pk
    }
    assert actor.pk in set(general_user_queryset().values_list("pk", flat=True))
