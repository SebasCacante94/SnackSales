"""The ``is_staff`` boundary invariant (superuser-only Admin ticket 07).

ADR 0014 separates the system into two planes and normalizes ``is_staff`` to
reflect the boundary: it is ``True`` for the technical superuser and ``False``
for every business account (``Administrador``, ``Usuario general``) and for a
no-role account. This module pins that invariant at the two seams that decide
``is_staff`` for accounts the application itself builds - the account
factories the rest of the suite relies on and the ``create_general_user``
service - so the operational normalization of the existing rows stays true
for every account these seams produce.

The ``UserManager`` half of the coherence (``create_user`` -> ``False``,
``create_superuser`` -> ``True``) is already pinned in ``test_auth.py``
(``TestUserManager``) and is not duplicated here. Every case builds its own
account and never reads a row it did not create, so none depends on the prior
value of the data.
"""

import pytest

from apps.accounts.services import create_general_user
from apps.accounts.tests.factories import (
    AdminFactory,
    AdministratorFactory,
    UserFactory,
    VendorFactory,
)

pytestmark = pytest.mark.django_db


class TestFactoryBoundaryInvariant:
    """Each factory the suite builds accounts from lands on the boundary."""

    @pytest.mark.parametrize(
        ("factory", "expected_is_staff"),
        [
            pytest.param(AdminFactory, True, id="technical-superuser"),
            pytest.param(AdministratorFactory, False, id="business-administrator"),
            pytest.param(VendorFactory, False, id="usuario-general"),
            pytest.param(UserFactory, False, id="no-role"),
        ],
    )
    def test_account_when_factory_built_should_carry_boundary_is_staff(
        self, factory: type, expected_is_staff: bool
    ) -> None:
        user = factory()

        assert user.is_staff is expected_is_staff
        assert user.is_superuser is expected_is_staff


class TestGeneralUserCreationBoundary:
    """The service that creates a Vendor account lands on the boundary."""

    def test_create_general_user_when_called_should_not_be_staff(self) -> None:
        user = create_general_user(
            email="nueva@example.com",
            first_name="Nueva",
            last_name="Vendedora",
        )

        assert user.is_staff is False
        assert user.is_superuser is False

    def test_create_general_user_twice_should_keep_usernames_unique(self) -> None:
        first = create_general_user(
            email="primera@example.com",
            first_name="Primera",
            last_name="Vendedora",
        )
        second = create_general_user(
            email="segunda@example.com",
            first_name="Segunda",
            last_name="Vendedora",
        )

        assert first.username == first.email
        assert second.username == second.email
