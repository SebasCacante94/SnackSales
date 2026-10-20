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


def _logged_in(email: str) -> Client:
    """Return a client carrying ``email``'s authenticated session.

    The session is established through ``Client.login`` rather than the login
    form: these tests read the destination reached *after* authentication, so
    the POST seam is pinned separately by ``_login_via_http``.
    """
    http = Client()
    assert http.login(email=email, password=PASSWORD)
    return http


class TestLoginDestination:
    """The dispatcher maps each account state to exactly one destination."""

    def test_login_destination_when_superuser_should_return_admin(self) -> None:
        assert login_destination(AdminFactory()) == "admin:index"

    def test_login_destination_when_administrator_should_return_business_hub(
        self,
    ) -> None:
        assert login_destination(AdministratorFactory()) == "accounts:dashboard"

    def test_login_destination_when_usuario_general_should_return_business_hub(
        self,
    ) -> None:
        assert login_destination(VendorFactory()) == "accounts:dashboard"

    def test_login_destination_when_no_role_should_return_business_hub(self) -> None:
        assert login_destination(UserFactory()) == "accounts:dashboard"

    def test_login_destination_when_member_of_both_groups_should_return_hub(
        self,
    ) -> None:
        user = AdministratorFactory()
        user.groups.add(Group.objects.get(name=DEFAULT_GROUP_NAME))
        assert login_destination(user) == "accounts:dashboard"


class TestLoginDispatchHttp:
    """The real login POST lands each account where the dispatcher says."""

    def test_login_when_superuser_should_land_on_admin(self) -> None:
        assert _login_via_http(AdminFactory().email) == reverse("admin:index")

    def test_login_when_administrator_should_land_on_panel(self) -> None:
        assert _login_via_http(AdministratorFactory().email) == reverse(
            "accounts:dashboard"
        )

    def test_login_when_usuario_general_should_land_on_panel(self) -> None:
        assert _login_via_http(VendorFactory().email) == reverse("accounts:dashboard")

    def test_login_when_no_role_should_land_on_panel(self) -> None:
        assert _login_via_http(UserFactory().email) == reverse("accounts:dashboard")


class TestBothGroupsPrecedence:
    """A member of both groups resolves to ``Administrador``."""

    def test_dashboard_when_member_of_both_groups_should_render_admin_metrics(
        self,
    ) -> None:
        user = AdministratorFactory()
        user.groups.add(Group.objects.get(name=DEFAULT_GROUP_NAME))

        response = _logged_in(user.email).get(reverse("accounts:dashboard"))

        assert response.status_code == 200
        content = response.content.decode()
        assert "Importe de ventas registradas (incluye anuladas)" in content
        assert "Nueva venta" not in content


class TestNoRoleAccountAuthority:
    """Seeing the hub is not the same as being authorized to operate."""

    def test_dashboard_when_no_role_should_render_empty_workspace(self) -> None:
        user = UserFactory()

        response = _logged_in(user.email).get(reverse("accounts:dashboard"))

        assert response.status_code == 200
        content = response.content.decode()
        assert "Nueva venta" not in content
        assert "Auditor" not in content

    def test_effective_permissions_when_no_role_should_be_empty(self) -> None:
        assert get_effective_permissions(UserFactory()) == set()

    def test_business_url_when_no_role_should_be_forbidden(self) -> None:
        user = UserFactory()

        response = _logged_in(user.email).get(reverse("accounts:users_list"))

        assert response.status_code == 403
