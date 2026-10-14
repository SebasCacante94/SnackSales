"""Tests for the post-login dispatch by account state (ADR 0014, ticket 04).

Login is not a blank redirect: where a principal lands depends on the real
state of the account. The technical superuser belongs to Django Admin and is
sent there; every business principal - ``Administrador``, ``Usuario general``,
a member of both groups, or an account with no group at all - is sent to the
business hub ``/panel/``, which resolves by role. Opening the hub is not the
same as being authorized to operate: a no-role account reaches the empty
workspace holding no effective permission and is denied any business
operation by URL. No "no access" screen is introduced.

Two seams are pinned: the ``login_destination`` dispatcher as a pure unit,
and the real login POST landing each account where the dispatcher says.
"""

from __future__ import annotations

import pytest
from django.contrib.auth.models import Group
from django.test import Client
from django.urls import reverse

from apps.accounts.navigation import login_destination
from apps.accounts.permissions import (
    DEFAULT_GROUP_NAME,
    get_effective_permissions,
)
from apps.accounts.tests.factories import (
    AdminFactory,
    AdministratorFactory,
    UserFactory,
    VendorFactory,
)

pytestmark = pytest.mark.django_db

PASSWORD = "password123"


def _login_via_http(email: str) -> str:
    """Post the login form and return the ``Location`` the account lands on."""
    response = Client().post(
        reverse("accounts:login"),
        {"username": email, "password": PASSWORD},
    )
    assert response.status_code == 302
    return response["Location"]


class TestLoginDestination:
    """The dispatcher maps each account state to exactly one destination."""

    def test_superuser_should_go_to_admin(self) -> None:
        assert login_destination(AdminFactory()) == "admin:index"

    def test_administrador_should_go_to_business_hub(self) -> None:
        assert login_destination(AdministratorFactory()) == "accounts:dashboard"

    def test_usuario_general_should_go_to_business_hub(self) -> None:
        assert login_destination(VendorFactory()) == "accounts:dashboard"

    def test_no_role_account_should_go_to_business_hub(self) -> None:
        assert login_destination(UserFactory()) == "accounts:dashboard"

    def test_member_of_both_groups_should_go_to_business_hub(self) -> None:
        user = AdministratorFactory()
        user.groups.add(Group.objects.get(name=DEFAULT_GROUP_NAME))
        assert login_destination(user) == "accounts:dashboard"


class TestLoginDispatchHttp:
    """The real login POST lands each account where the dispatcher says."""

    def test_superuser_login_should_land_on_admin(self) -> None:
        assert _login_via_http(AdminFactory().email) == reverse("admin:index")

    def test_administrador_login_should_land_on_panel(self) -> None:
        assert _login_via_http(AdministratorFactory().email) == reverse(
            "accounts:dashboard"
        )

    def test_usuario_general_login_should_land_on_panel(self) -> None:
        assert _login_via_http(VendorFactory().email) == reverse("accounts:dashboard")

    def test_no_role_login_should_land_on_panel(self) -> None:
        assert _login_via_http(UserFactory().email) == reverse("accounts:dashboard")


class TestBothGroupsPrecedence:
    """A member of both groups resolves to ``Administrador``."""

    def test_member_of_both_groups_reaches_the_administrator_dashboard(self) -> None:
        user = AdministratorFactory()
        user.groups.add(Group.objects.get(name=DEFAULT_GROUP_NAME))
        http = Client()
        assert http.login(email=user.email, password=PASSWORD)

        response = http.get(reverse("accounts:dashboard"))

        assert response.status_code == 200
        content = response.content.decode()
        assert "Total vendido del mes" in content
        assert "Nueva venta" not in content


class TestNoRoleAccountAuthority:
    """Seeing the hub is not the same as being authorized to operate."""

    def test_no_role_account_sees_the_empty_hub(self) -> None:
        user = UserFactory()
        http = Client()
        assert http.login(email=user.email, password=PASSWORD)

        response = http.get(reverse("accounts:dashboard"))

        assert response.status_code == 200
        content = response.content.decode()
        assert "Nueva venta" not in content
        assert "Auditor" not in content

    def test_no_role_account_holds_no_effective_permission(self) -> None:
        assert get_effective_permissions(UserFactory()) == set()

    def test_no_role_account_is_denied_a_business_operation_by_url(self) -> None:
        user = UserFactory()
        http = Client()
        assert http.login(email=user.email, password=PASSWORD)

        response = http.get(reverse("accounts:users_list"))

        assert response.status_code == 403
