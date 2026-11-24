"""Tests for the fail-closed business-route boundary (ADR 0014, ticket 03).

The technical superuser owns Django Admin and never the business surfaces,
which are for the ``Administrador`` and ``Usuario general`` roles. This module
pins the seam that enforces that split, at three levels:

* an HTTP seam over real business routes, checking the per-method behavior
  (``GET``/``HEAD`` redirect to the Admin, mutating methods and ``OPTIONS``
  answer ``403``) and that a denied request has no database effect;
* a unit seam over the middleware's ``process_view``, driven by a real
  ``ResolverMatch`` and a sentinel view, proving the short-circuit;
* a coverage seam that walks the real URL resolver and asserts the exempt set
  equals the legitimately reachable set in both directions, so a new route is
  denied by default and no stale exemption lingers.

It also proves the media exemption is real - media is served under ``DEBUG``
while a business route stays denied - and that the same media-shaped path is
denied once ``DEBUG`` is off.
"""

from __future__ import annotations

from collections.abc import Iterator, Sequence
from pathlib import Path
from typing import cast

import pytest
from django.contrib.auth.models import AnonymousUser
from django.db import DatabaseError
from django.http import HttpRequest, HttpResponse, HttpResponseBase
from django.test import Client as HttpClient
from django.test import RequestFactory, override_settings
from django.urls import get_resolver, resolve, reverse
from django.urls.resolvers import URLPattern, URLResolver
from django.utils.functional import SimpleLazyObject

from apps.accounts.middleware import (
    ADMIN_NAMESPACE,
    SUPERUSER_EXEMPT_URL_NAMES,
    SuperuserBusinessRouteMiddleware,
    denies_superuser,
    superuser_route_is_exempt,
)
from apps.accounts.models import User
from apps.accounts.tests.factories import AdminFactory, AdministratorFactory

pytestmark = pytest.mark.django_db

#: One GETable business route per app. Each is denied to the superuser before
#: its view - and therefore its permission gate - is ever consulted.
BUSINESS_ROUTES = (
    "accounts:dashboard",
    "accounts:users_list",
    "customers:admin_list",
    "products:admin_list",
    "pricing:admin_list",
    "sales:my_sales",
    "sales:admin_sales_list",
    "audit:list",
)

#: Methods the boundary answers with ``403``, never a redirect.
FORBIDDEN_METHODS = ("POST", "PUT", "PATCH", "DELETE", "OPTIONS")

#: A signed-in superuser's password, matching the factories.
PASSWORD = "password123"

#: Path segments for a token-shaped ``password_reset_confirm`` URL. Shared by
#: the two exemption tests so the reversed URL cannot drift between them.
PASSWORD_RESET_CONFIRM_KWARGS = {"uidb64": "AA", "token": "set-password"}

#: The exact authentication endpoints the boundary must exempt, written out
#: here as an independent expectation rather than read back from
#: ``SUPERUSER_EXEMPT_URL_NAMES``. Read back, the both-direction check would be
#: a tautology: the predicted set and the expected set would be built from the
#: same source. Pinned independently, a name smuggled into the production set
#: (or a new exemption branch in the predicate) surfaces as an extra, and a
#: removed one as a missing.
AUTH_EXEMPT_URL_NAMES: frozenset[str] = frozenset(
    {
        "accounts:login",
        "accounts:logout",
        "accounts:password_reset",
        "accounts:password_reset_done",
        "accounts:password_reset_confirm",
        "accounts:password_reset_complete",
    }
)

#: The public brand assets the boundary must also let through: the versioned
#: display/small logo, the versioned Site icon and the stable favicon routes
#: (ADR 0022) the anonymous login page, the browser tab and the error pages
#: render. Pinned separately from the authentication endpoints so adding a
#: business route to either group still fails the equality test.
PUBLIC_BRAND_EXEMPT_URL_NAMES: frozenset[str] = frozenset(
    {
        "company:logo",
        "company:site_icon",
        "company:site_icon_current",
        "company:favicon_ico",
    }
)


def _superuser_client() -> HttpClient:
    """Return an HTTP client signed in as the technical superuser."""
    superuser = AdminFactory()
    http = HttpClient()
    assert http.login(email=superuser.email, password=PASSWORD)
    return http


def _boundary_denied(response: HttpResponse) -> bool:
    """Return whether ``response`` is the boundary's denial, not a view's."""
    if response.status_code == 403:
        return True
    return response.status_code == 302 and response.headers.get("Location") == reverse(
        "admin:index"
    )


def _iter_routes(
    namespace: str,
    prefix: str,
    patterns: Sequence[URLResolver | URLPattern],
) -> Iterator[tuple[str, str, str]]:
    """Yield ``(namespace, view_name, pattern)`` for every named route.

    The namespace is accumulated from ancestor resolvers: the Admin nests
    child resolvers whose own ``namespace`` is ``None`` but which still resolve
    under ``admin``. A named pattern is yielded with its namespace-qualified
    view name, exactly as ``ResolverMatch.view_name`` reports it.
    """
    for pattern in patterns:
        if isinstance(pattern, URLResolver):
            child_namespace = pattern.namespace or namespace
            child_prefix = f"{child_namespace}:" if child_namespace else ""
            yield from _iter_routes(child_namespace, child_prefix, pattern.url_patterns)
        elif isinstance(pattern, URLPattern) and pattern.name:
            yield namespace, f"{prefix}{pattern.name}", str(pattern.pattern)


class TestBoundaryHttpSeam:
    """A superuser is denied every business route before the view runs."""

    def test_get_and_head_when_superuser_should_redirect_to_admin(self) -> None:
        http = _superuser_client()
        for name in BUSINESS_ROUTES:
            url = reverse(name)
            for method in ("GET", "HEAD"):
                response = http.generic(method, url)
                assert response.status_code == 302, f"{method} {name}"
                assert response["Location"] == reverse("admin:index"), (
                    f"{method} {name}"
                )

    def test_mutating_methods_when_superuser_should_be_forbidden(self) -> None:
        http = _superuser_client()
        for name in BUSINESS_ROUTES:
            url = reverse(name)
            for method in FORBIDDEN_METHODS:
                response = http.generic(method, url)
                assert response.status_code == 403, f"{method} {name}"

    def test_options_when_superuser_should_never_redirect(self) -> None:
        http = _superuser_client()
        response = http.options(reverse("customers:admin_list"))
        assert response.status_code == 403

    def test_denied_post_should_have_no_database_effect(self) -> None:
        """The view never runs, so a create payload mints no User."""
        http = _superuser_client()
        before = User.objects.count()

        response = http.post(
            reverse("accounts:users_create"),
            {
                "first_name": "Boundary",
                "last_name": "Probe",
                "email": "boundary-probe@example.com",
            },
        )

        assert response.status_code == 403
        assert User.objects.count() == before
        assert not User.objects.filter(email="boundary-probe@example.com").exists()

    def test_auth_endpoints_when_superuser_should_not_be_boundary_denied(self) -> None:
        """The six declared authentication endpoints stay reachable.

        The login page is the one exception that cannot be read from the
        response alone: an already-authenticated superuser is answered by the
        login view's own dispatch, which redirects to the Admin (ADR 0014) -
        the same URL the boundary uses, so ``_boundary_denied`` would report a
        false positive. The login exemption is pinned unambiguously at the
        ``process_view`` seam below; here every other endpoint is checked for
        the boundary denial directly, and the login response is asserted to be
        that intended dispatch (never a forbidden method).
        """
        http = _superuser_client()
        urls = (
            reverse("accounts:logout"),
            reverse("accounts:password_reset"),
            reverse("accounts:password_reset_done"),
            reverse(
                "accounts:password_reset_confirm",
                kwargs=PASSWORD_RESET_CONFIRM_KWARGS,
            ),
            reverse("accounts:password_reset_complete"),
        )

        for url in urls:
            response = http.get(url)
            assert not _boundary_denied(response), url
            # A real view answered, not a boundary denial or a broken route:
            # ``200`` is a page, ``302`` a view redirect (e.g. the reset
            # confirm's token bootstrap) and ``405`` the POST-only logout.
            assert response.status_code in (200, 302, 405), url

        login_response = http.get(reverse("accounts:login"))
        assert login_response.status_code == 302
        assert login_response["Location"] == reverse("admin:index")


class TestProcessViewSeam:
    """``process_view`` short-circuits a denied request and allows the rest."""

    def _middleware(self) -> SuperuserBusinessRouteMiddleware:
        return SuperuserBusinessRouteMiddleware(lambda _request: HttpResponse("next"))

    def _request(
        self, method: str, path: str, user: User | AnonymousUser
    ) -> HttpRequest:
        request = RequestFactory().generic(method, path)
        request.user = user
        request.resolver_match = resolve(path)
        return request

    def _sentinel_view(
        self, request: HttpRequest, *args: object, **kwargs: object
    ) -> HttpResponseBase:
        return HttpResponse("ran")

    def test_process_view_when_superuser_should_not_call_the_view(self) -> None:
        middleware = self._middleware()
        request = self._request("GET", reverse("customers:admin_list"), AdminFactory())

        response = middleware.process_view(request, self._sentinel_view, [], {})

        assert response is not None
        assert response.status_code == 302

    def test_process_view_when_superuser_posts_should_forbid(self) -> None:
        middleware = self._middleware()
        request = self._request("POST", reverse("customers:admin_list"), AdminFactory())

        response = middleware.process_view(request, self._sentinel_view, [], {})

        assert response is not None
        assert response.status_code == 403

    def test_process_view_when_auth_endpoint_should_delegate(self) -> None:
        """Every declared auth exemption reaches its view, never the boundary.

        The login exemption in particular cannot be observed from the HTTP
        response (its own dispatch also redirects to the Admin), so it is
        pinned here: ``process_view`` delegates for each declared name.
        """
        middleware = self._middleware()
        superuser = AdminFactory()
        for name in AUTH_EXEMPT_URL_NAMES:
            kwargs = (
                PASSWORD_RESET_CONFIRM_KWARGS
                if name == "accounts:password_reset_confirm"
                else {}
            )
            request = self._request("GET", reverse(name, kwargs=kwargs), superuser)

            assert middleware.process_view(request, self._sentinel_view, [], {}) is None

    def test_process_view_when_public_brand_should_delegate(self) -> None:
        """The public logo and Site icon are exempt; the master is not."""
        middleware = self._middleware()
        superuser = AdminFactory()
        public_urls = (
            reverse("company:logo", args=[1, "display"]),
            reverse("company:site_icon", args=[1, "32"]),
            reverse("company:site_icon", args=[1, "ico"]),
            reverse("company:site_icon", args=[1, "apple"]),
            reverse("company:site_icon_current", args=["32"]),
            reverse("company:site_icon_current", args=["ico"]),
            reverse("company:site_icon_current", args=["apple"]),
            reverse("company:favicon_ico"),
        )
        master_url = reverse("company:logo_master")

        for public_url in public_urls:
            public_request = self._request("GET", public_url, superuser)
            assert (
                middleware.process_view(public_request, self._sentinel_view, [], {})
                is None
            )

        master_request = self._request("GET", master_url, superuser)
        master_response = middleware.process_view(
            master_request, self._sentinel_view, [], {}
        )
        assert master_response is not None
        assert master_response.status_code == 302

    def test_exempt_route_when_principal_cannot_load_should_delegate(self) -> None:
        """A public asset must survive a database outage before the user loads.

        The stable Site icon is the favicon of the error pages; evaluating the
        session-backed principal first would turn that request into a second
        failure instead of serving its static fallback.
        """
        middleware = self._middleware()
        url = reverse("company:favicon_ico")
        request = RequestFactory().get(url)
        request.resolver_match = resolve(url)

        def _unloadable_user() -> User:
            raise DatabaseError("session database is unavailable")

        request.user = cast(User, SimpleLazyObject(_unloadable_user))

        assert middleware.process_view(request, self._sentinel_view, [], {}) is None

    def test_process_view_when_business_actor_should_delegate(self) -> None:
        middleware = self._middleware()
        request = self._request(
            "GET", reverse("customers:admin_list"), AdministratorFactory()
        )

        assert middleware.process_view(request, self._sentinel_view, [], {}) is None

    def test_process_view_when_anonymous_should_delegate(self) -> None:
        middleware = self._middleware()
        request = self._request("GET", reverse("customers:admin_list"), AnonymousUser())

        assert middleware.process_view(request, self._sentinel_view, [], {}) is None

    def test_denies_superuser_when_route_is_unresolved_should_deny(self) -> None:
        """Fail-closed: an unevaluated route is denied, never silently allowed."""
        request = RequestFactory().get("/unresolved/")
        request.user = cast(User, AdminFactory())
        assert request.resolver_match is None

        assert denies_superuser(request) is True


class TestExemptionCoverage:
    """The exempt set equals the legitimately reachable set, both ways.

    Two independent checks pin the same invariant. The set test drives the
    boundary predicate over the real resolver and compares its verdict against
    the pinned auth and public-brand names (plus the Admin namespace), so an
    exemption that the predicate grants but the contract does not declare -
    or the reverse - fails. The equality test pins the production constant
    itself to the same literal, so a business route smuggled into it cannot
    hide behind the predicate it feeds.
    """

    def _routes(self) -> list[tuple[str, str, str]]:
        return list(_iter_routes("", "", get_resolver().url_patterns))

    def test_exempt_set_should_equal_admin_plus_pinned_public_names(self) -> None:
        routes = self._routes()
        exempt = {
            view_name
            for namespace, view_name, path in routes
            if superuser_route_is_exempt(
                namespace=namespace, view_name=view_name, path=path
            )
        }
        admin_names = {
            view_name
            for namespace, view_name, _ in routes
            if namespace == ADMIN_NAMESPACE
        }
        expected = (
            admin_names
            | set(AUTH_EXEMPT_URL_NAMES)
            | set(PUBLIC_BRAND_EXEMPT_URL_NAMES)
        )

        extra = exempt - expected
        missing = expected - exempt
        assert not extra, f"routes exempt but not declared: {sorted(extra)}"
        assert not missing, f"declared exemptions not in resolver: {sorted(missing)}"

    def test_declared_exemptions_should_be_exactly_the_public_names(self) -> None:
        """The production set equals the pinned auth and brand names.

        This is the exemption's explicit signature: any addition (a business
        route such as ``accounts:my_profile`` smuggled into the constant)
        surfaces as an extra, any removal as a missing. It is what makes the
        resolver test above more than a restatement of the predicate.
        """
        expected = AUTH_EXEMPT_URL_NAMES | PUBLIC_BRAND_EXEMPT_URL_NAMES
        assert expected == SUPERUSER_EXEMPT_URL_NAMES

    def test_declared_exemptions_should_all_exist(self) -> None:
        """A stale exemption for a removed route is a silent dead grant."""
        names = {view_name for _, view_name, _ in self._routes()}
        assert set(SUPERUSER_EXEMPT_URL_NAMES) <= names

    def test_declared_exemptions_should_be_auth_or_public_brand_routes(
        self,
    ) -> None:
        """The only non-admin exemptions are the auth endpoints and the brand.

        Guards ``VERIFY: none exempt that should not be``: a business route
        smuggled into ``SUPERUSER_EXEMPT_URL_NAMES`` would resolve (so the
        equality check cannot flag it) but would be neither an ``accounts``
        authentication route nor the declared public logo asset.
        """
        for name in SUPERUSER_EXEMPT_URL_NAMES:
            assert (
                name.startswith("accounts:") or name in PUBLIC_BRAND_EXEMPT_URL_NAMES
            ), name

    def test_namespace_resolution_should_cover_admin(self) -> None:
        routes = self._routes()
        assert any(namespace == ADMIN_NAMESPACE for namespace, _, _ in routes)


class TestMediaExemption:
    """Media is served under ``DEBUG``; the exemption is never a business door."""

    def test_media_when_debug_on_should_serve_and_business_stay_denied(
        self, tmp_path: Path
    ) -> None:
        (tmp_path / "photo.png").write_bytes(b"PNGDATA")
        http = _superuser_client()

        with override_settings(
            DEBUG=True,
            MEDIA_ROOT=str(tmp_path),
            ROOT_URLCONF="tests.urls_with_media",
        ):
            media_response = http.get("/media/photo.png")
            business_response = http.get(reverse("customers:admin_list"))

        assert media_response.status_code == 200
        assert b"PNGDATA" in b"".join(media_response.streaming_content)
        assert business_response.status_code == 302
        assert business_response["Location"] == reverse("admin:index")

    def test_media_shaped_path_when_debug_off_should_be_denied(
        self, tmp_path: Path
    ) -> None:
        (tmp_path / "photo.png").write_bytes(b"PNGDATA")
        http = _superuser_client()

        with override_settings(
            DEBUG=False,
            MEDIA_ROOT=str(tmp_path),
            ROOT_URLCONF="tests.urls_with_media",
        ):
            response = http.get("/media/photo.png")

        assert response.status_code == 302
        assert response["Location"] == reverse("admin:index")
