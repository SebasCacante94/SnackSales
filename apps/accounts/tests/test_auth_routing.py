"""Tests for the authentication routing baseline (ADR 0022, ticket 01).

Three seams are pinned here:

* the central ``LOGIN_URL`` setting resolves to the real login view, so every
  native ``login_required``/``LoginRequiredMixin`` redirect - including the
  thirteen protected views that relied on Django's default - lands on
  ``accounts:login`` instead of the unrouted ``/accounts/login/``;
* ``/`` is a single non-permanent redirect to ``accounts:dashboard``: the
  anonymous principal walks on to the login, every business principal reaches
  the role-aware hub, and the technical-superuser boundary still sees a
  resolved route and answers ``/admin/`` instead of the resolver's 404;
* the post-login ``next`` behavior is unchanged, so the role dispatch cannot be
  turned into an open redirect.
"""

from __future__ import annotations

from collections.abc import Callable
from urllib.parse import urlsplit

import pytest
from django.conf import settings
from django.shortcuts import resolve_url
from django.test import Client
from django.urls import Resolver404, resolve, reverse

from apps.accounts.models import User
from apps.accounts.tests.factories import (
    AdminFactory,
    AdministratorFactory,
    UserFactory,
    VendorFactory,
)
from apps.accounts.tests.http_auth import PASSWORD, _login

pytestmark = pytest.mark.django_db

#: Any Product id is enough: ``login_required`` answers before the view reads it.
PRODUCT_ID = "00000000-0000-0000-0000-000000000001"

#: The protected views whose decorators omit ``login_url`` and therefore inherit
#: the central setting: the twelve inventory routes and the protected company
#: master logo. Pinned by URL name (with the keyword arguments each route needs)
#: so the one setting is proven over every view that relied on Django's default.
BARE_LOGIN_REQUIRED_ROUTES: tuple[tuple[str, dict[str, str]], ...] = (
    ("inventory:stocks", {}),
    ("inventory:movements", {}),
    ("inventory:configure", {"product_id": PRODUCT_ID}),
    ("inventory:activate", {"product_id": PRODUCT_ID}),
    ("inventory:deactivate", {"product_id": PRODUCT_ID}),
    ("inventory:entry", {"product_id": PRODUCT_ID}),
    ("inventory:loss", {"product_id": PRODUCT_ID}),
    ("inventory:count", {"product_id": PRODUCT_ID}),
    ("inventory:batch_count", {}),
    ("inventory:integrity", {"product_id": PRODUCT_ID}),
    ("inventory:repair", {"product_id": PRODUCT_ID}),
    ("inventory:history", {"product_id": PRODUCT_ID}),
    ("company:logo_master", {}),
)


def _login_path_from(location: str) -> str:
    """Return ``location``'s path, dropping the ``next`` query string."""
    return urlsplit(location).path


class TestLoginUrl:
    """``LOGIN_URL`` is the single correction every bare decorator inherits."""

    def test_login_url_when_configured_should_resolve_to_the_login_view(self) -> None:
        assert settings.LOGIN_URL == "accounts:login"
        assert resolve_url(settings.LOGIN_URL) == reverse("accounts:login")
        assert resolve(reverse("accounts:login")).view_name == "accounts:login"

    def test_default_django_login_path_when_resolved_should_be_absent(self) -> None:
        """The correction is real only while the default path stays unrouted."""
        with pytest.raises(Resolver404):
            resolve("/accounts/login/")

    def test_protected_route_when_anonymous_should_redirect_to_the_real_login(
        self,
    ) -> None:
        http = Client()

        for name, kwargs in BARE_LOGIN_REQUIRED_ROUTES:
            response = http.get(reverse(name, kwargs=kwargs))

            assert response.status_code == 302, name
            login_path = _login_path_from(response["Location"])
            assert login_path == reverse("accounts:login"), name
            assert resolve(login_path).view_name == "accounts:login", name
            assert http.get(login_path).status_code == 200, name


class TestRootRedirect:
    """``/`` is one non-permanent redirect, never a second role dispatcher."""

    def test_root_route_when_resolved_should_be_the_root_url_name(self) -> None:
        match = resolve("/")
        assert match.url_name == "root"
        assert reverse("root") == "/"

    def test_root_when_anonymous_should_lead_to_the_login(self) -> None:
        anonymous = Client()

        root = anonymous.get("/")
        assert root.status_code == 302
        assert root["Location"] == reverse("accounts:dashboard")

        hub = anonymous.get(root["Location"])
        assert hub.status_code == 302
        assert _login_path_from(hub["Location"]) == reverse("accounts:login")

        login = anonymous.get(hub["Location"])
        assert login.status_code == 200

    @pytest.mark.parametrize(
        "factory",
        [
            pytest.param(VendorFactory, id="usuario-general"),
            pytest.param(AdministratorFactory, id="administrator"),
            pytest.param(UserFactory, id="no-role"),
        ],
    )
    def test_root_when_business_principal_should_redirect_to_the_hub(
        self, factory: Callable[[], User]
    ) -> None:
        http = _login(factory())

        response = http.get("/")

        assert response.status_code == 302
        assert response["Location"] == reverse("accounts:dashboard")
        assert http.get(response["Location"]).status_code == 200

    def test_root_when_superuser_should_redirect_to_admin(self) -> None:
        http = _login(AdminFactory())

        response = http.get("/")

        assert response.status_code == 302
        assert response["Location"] == reverse("admin:index")
        assert http.get(response["Location"]).status_code == 200


class TestPostLoginNext:
    """The login keeps ignoring ``next`` and dispatching by account state."""

    def test_login_when_external_next_should_ignore_it(self) -> None:
        user = VendorFactory()

        response = Client().post(
            f"{reverse('accounts:login')}?next=https://evil.example.com/",
            {"username": user.email, "password": PASSWORD},
        )

        assert response.status_code == 302
        assert response["Location"] == reverse("accounts:dashboard")

    def test_login_when_relative_next_should_still_dispatch_by_role(self) -> None:
        user = VendorFactory()
        login_url = f"{reverse('accounts:login')}?next={reverse('inventory:stocks')}"

        response = Client().post(
            login_url,
            {"username": user.email, "password": PASSWORD},
        )

        assert response.status_code == 302
        assert response["Location"] == reverse("accounts:dashboard")

    def test_protected_route_when_anonymous_should_carry_the_native_next_parameter(
        self,
    ) -> None:
        response = Client().get(reverse("inventory:stocks"))

        query = urlsplit(response["Location"]).query
        assert query == f"next={reverse('inventory:stocks')}"
