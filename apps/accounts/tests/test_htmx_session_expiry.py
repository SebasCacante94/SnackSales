"""HTMX session-expiry middleware (ADR 0022, ticket 09).

An anonymous htmx request to a protected view must become a full navigation to
the login. Without this seam the shell's ``hx-select="#main-content"`` finds no
such element in the login page and blanks the content, while a fragment
trigger would insert the whole login document inside a fragment. The middleware
answers ``200`` with ``HX-Redirect`` and ``Cache-Control: no-store``; the view
never runs, so a failed POST leaves no side effect. Native requests keep
``login_required``'s ``302``.

The exemptions are the same public surfaces the superuser boundary declares
(the six authentication endpoints and the four brand assets), plus the
``admin`` namespace and the media prefix in ``DEBUG``. Static assets are served
by WhiteNoise before URL resolution. ``company:logo_master``,
``company:identity``, ``accounts:my_profile``, ``accounts:dashboard`` and
``sales:create`` are deliberately **not** exempt.

The tests pin three levels: the HTTP redirect and its absence of side effects,
the exemption matrix over real URLs, and the seam in isolation. The resolver
coverage and the pinned exemption set live in the superuser suite, which drives
the shared predicate. The expired-session notice only belongs to a session
still carrying an auth id; the warning tone is asserted here because this is
the flow that produces it.
"""

from __future__ import annotations

from typing import cast
from urllib.parse import urlsplit

import pytest
from django.conf import settings
from django.contrib.auth.models import AnonymousUser
from django.contrib.sessions.backends.signed_cookies import SessionStore
from django.db import DatabaseError
from django.http import HttpRequest, HttpResponse, HttpResponseBase
from django.test import Client as HttpClient
from django.test import RequestFactory, override_settings
from django.urls import resolve, reverse
from django.utils.functional import SimpleLazyObject

from apps.accounts.middleware import (
    ADMIN_NAMESPACE,
    HTMX_SESSION_EXPIRED_MESSAGE,
    PUBLIC_EXEMPT_URL_NAMES,
    HtmxLoginRedirectMiddleware,
    public_route_is_exempt,
)
from apps.accounts.models import User
from apps.accounts.tests.factories import VendorFactory
from apps.accounts.tests.public_routes import (
    AUTH_EXEMPT_URL_NAMES,
    PASSWORD_RESET_CONFIRM_KWARGS,
)
from tests.sessions import signed_in_as

pytestmark = pytest.mark.django_db

#: Every protected surface the redirect must cover, by route name and kwargs.
#: It includes the five surfaces the ticket names as explicitly non-exempt.
PROTECTED_ROUTES: tuple[tuple[str, dict[str, str]], ...] = (
    ("accounts:dashboard", {}),
    ("accounts:my_profile", {}),
    ("accounts:users_list", {}),
    ("company:identity", {}),
    ("company:logo_master", {}),
    ("customers:admin_list", {}),
    ("products:admin_list", {}),
    ("pricing:admin_list", {}),
    ("sales:create", {}),
    ("sales:my_sales", {}),
    ("inventory:stocks", {}),
    ("audit:list", {}),
)

#: The exact surfaces the ticket says must stay protected, written out here
#: independently of the route list above so an accidental exemption fails even
#: if the HTTP matrix is edited.
PROTECTED_URL_NAMES: frozenset[str] = frozenset(
    {
        "company:logo_master",
        "company:identity",
        "accounts:my_profile",
        "accounts:dashboard",
        "sales:create",
    }
)

#: The htmx header every anonymous request in this suite carries.
HTMX = {"HTTP_HX_REQUEST": "true"}

#: The approved session-expired copy, written out independently of the
#: production constant so a wording or accent regression fails here.
SESSION_EXPIRED_COPY = "Tu sesión expiró. Inicia sesión de nuevo."


def _assert_login_redirect(response: HttpResponse, label: str = "") -> None:
    """Assert the middleware's full-navigation answer for one request."""
    assert response.status_code == 200, label
    assert response["HX-Redirect"] == reverse("accounts:login"), label
    assert response["Cache-Control"] == "no-store", label
    assert response.content == b"", label
    assert resolve(response["HX-Redirect"]).view_name == "accounts:login", label


class TestAnonymousHtmxRedirect:
    """An anonymous htmx request navigates to the login; the view never runs."""

    def test_htmx_get_when_anonymous_should_redirect_to_the_login(self) -> None:
        http = HttpClient()

        for name, kwargs in PROTECTED_ROUTES:
            _assert_login_redirect(http.get(reverse(name, kwargs=kwargs), **HTMX), name)

    def test_htmx_post_when_anonymous_should_have_no_side_effect(self) -> None:
        """The view is short-circuited, so a create payload mints no User."""
        http = HttpClient()
        before = User.objects.count()

        response = http.post(
            reverse("accounts:users_create"),
            {
                "first_name": "Expired",
                "last_name": "Session",
                "email": "expired-session@example.com",
            },
            **HTMX,
        )

        _assert_login_redirect(response)
        assert User.objects.count() == before
        assert not User.objects.filter(email="expired-session@example.com").exists()

    def test_native_get_when_anonymous_should_keep_the_login_required_redirect(
        self,
    ) -> None:
        response = HttpClient().get(reverse("accounts:dashboard"))

        assert response.status_code == 302
        assert urlsplit(response["Location"]).path == reverse("accounts:login")
        assert "HX-Redirect" not in response.headers

    def test_native_post_when_anonymous_should_keep_the_login_required_redirect(
        self,
    ) -> None:
        response = HttpClient().post(
            reverse("accounts:users_create"),
            {"email": "native-expired@example.com"},
        )

        assert response.status_code == 302
        assert urlsplit(response["Location"]).path == reverse("accounts:login")
        assert "HX-Redirect" not in response.headers
        assert not User.objects.filter(email="native-expired@example.com").exists()

    def test_htmx_when_authenticated_should_reach_the_view(self) -> None:
        http = signed_in_as(VendorFactory())

        response = http.get(reverse("accounts:dashboard"), **HTMX)

        assert response.status_code == 200
        assert "HX-Redirect" not in response.headers
        assert 'id="main-content"' in response.content.decode()

    def test_missing_route_when_anonymous_htmx_should_stay_404(self) -> None:
        """The hook only sees resolved views; a missing route keeps its 404."""
        response = HttpClient().get("/ruta-que-no-existe/", **HTMX)

        assert response.status_code == 404
        assert "HX-Redirect" not in response.headers


class TestExemptions:
    """The six auth endpoints and the four brand assets never get redirected."""

    def test_authentication_routes_when_anonymous_htmx_should_reach_their_view(
        self,
    ) -> None:
        http = HttpClient()

        for name in AUTH_EXEMPT_URL_NAMES:
            kwargs = (
                PASSWORD_RESET_CONFIRM_KWARGS
                if name == "accounts:password_reset_confirm"
                else {}
            )
            url = reverse(name, kwargs=kwargs)
            response = http.get(url, **HTMX)

            assert "HX-Redirect" not in response.headers, name
            # A real view answered: 200 for a page, 302 for the reset token
            # bootstrap, 405 for the POST-only logout.
            assert response.status_code in (200, 302, 405), name

    def test_public_brand_routes_when_anonymous_htmx_should_reach_their_view(
        self,
    ) -> None:
        http = HttpClient()
        urls = (
            reverse("company:logo", args=[1, "display"]),
            reverse("company:logo", args=[1, "small"]),
            reverse("company:site_icon", args=[1, "32"]),
            reverse("company:site_icon", args=[1, "ico"]),
            reverse("company:site_icon", args=[1, "apple"]),
            reverse("company:site_icon_current", args=["32"]),
            reverse("company:site_icon_current", args=["ico"]),
            reverse("company:site_icon_current", args=["apple"]),
            reverse("company:favicon_ico"),
        )

        for url in urls:
            response = http.get(url, **HTMX)

            assert "HX-Redirect" not in response.headers, url
            # A stored version answers 200; a missing version answers 404; the
            # stable route always resolves to a representation.
            assert response.status_code in (200, 404), url

    def test_admin_namespace_when_anonymous_htmx_should_keep_its_own_login(
        self,
    ) -> None:
        url = reverse("admin:index")

        assert resolve(url).namespace == ADMIN_NAMESPACE

        response = HttpClient().get(url, **HTMX)

        assert response.status_code == 302
        assert "HX-Redirect" not in response.headers
        assert response["Location"].startswith(reverse("admin:login"))

    def test_protected_surfaces_should_not_be_in_the_exempt_set(self) -> None:
        for name in PROTECTED_URL_NAMES:
            url = reverse(name)
            match = resolve(url)

            assert name not in PUBLIC_EXEMPT_URL_NAMES, name
            assert not public_route_is_exempt(
                namespace=match.namespace or "",
                view_name=match.view_name or "",
                path=url,
            ), name

    def test_static_asset_when_anonymous_htmx_should_not_be_redirected(self) -> None:
        """WhiteNoise serves static files before this hook.

        Under the test client no static route exists, so the resolver answers
        404. What matters is that the request never becomes a login redirect:
        the middleware is not the static server and must not intercept one.
        """
        response = HttpClient().get(
            f"/{settings.STATIC_URL.lstrip('/')}company/test.css", **HTMX
        )

        assert "HX-Redirect" not in response.headers


class TestMediaExemption:
    """Media is exempt only under ``DEBUG``, like the superuser boundary."""

    def test_media_when_debug_on_should_serve_and_not_redirect(self, tmp_path) -> None:
        (tmp_path / "photo.png").write_bytes(b"PNGDATA")

        with override_settings(
            DEBUG=True,
            MEDIA_ROOT=str(tmp_path),
            ROOT_URLCONF="tests.urls_with_media",
        ):
            response = HttpClient().get("/media/photo.png", **HTMX)

        assert response.status_code == 200
        assert "HX-Redirect" not in response.headers
        assert b"PNGDATA" in b"".join(response.streaming_content)

    def test_media_shaped_path_when_debug_off_should_redirect(self, tmp_path) -> None:
        (tmp_path / "photo.png").write_bytes(b"PNGDATA")

        with override_settings(
            DEBUG=False,
            MEDIA_ROOT=str(tmp_path),
            ROOT_URLCONF="tests.urls_with_media",
        ):
            response = HttpClient().get("/media/photo.png", **HTMX)

        _assert_login_redirect(response)


class TestProcessViewSeam:
    """``process_view`` short-circuits the view and delegates everything else."""

    def _middleware(self) -> HtmxLoginRedirectMiddleware:
        return HtmxLoginRedirectMiddleware(lambda _request: HttpResponse("next"))

    def _request(
        self,
        method: str,
        path: str,
        user: User | AnonymousUser,
        *,
        htmx: bool = True,
    ) -> HttpRequest:
        headers = {"HX-Request": "true"} if htmx else {}
        request = RequestFactory().generic(method, path, headers=headers)
        request.user = user
        request.resolver_match = resolve(path)
        request.session = SessionStore()
        return request

    def _sentinel_view(
        self, request: HttpRequest, *args: object, **kwargs: object
    ) -> HttpResponseBase:
        return HttpResponse("ran")

    def test_process_view_when_anonymous_htmx_should_not_call_the_view(self) -> None:
        middleware = self._middleware()
        request = self._request("GET", reverse("accounts:dashboard"), AnonymousUser())

        response = middleware.process_view(request, self._sentinel_view, [], {})

        assert response is not None
        _assert_login_redirect(cast(HttpResponse, response))

    def test_process_view_when_anonymous_htmx_posts_should_not_call_the_view(
        self,
    ) -> None:
        middleware = self._middleware()
        request = self._request("POST", reverse("sales:create"), AnonymousUser())

        response = middleware.process_view(request, self._sentinel_view, [], {})

        assert response is not None
        _assert_login_redirect(cast(HttpResponse, response))

    def test_process_view_when_exempt_should_delegate(self) -> None:
        middleware = self._middleware()
        request = self._request("GET", reverse("accounts:login"), AnonymousUser())

        assert middleware.process_view(request, self._sentinel_view, [], {}) is None

    def test_process_view_when_native_should_delegate(self) -> None:
        middleware = self._middleware()
        request = self._request(
            "GET", reverse("accounts:dashboard"), AnonymousUser(), htmx=False
        )

        assert middleware.process_view(request, self._sentinel_view, [], {}) is None

    def test_process_view_when_authenticated_should_delegate(self) -> None:
        middleware = self._middleware()
        request = self._request(
            "GET", reverse("accounts:dashboard"), cast(User, VendorFactory())
        )

        assert middleware.process_view(request, self._sentinel_view, [], {}) is None

    def test_exempt_route_when_principal_cannot_load_should_delegate(self) -> None:
        """The public assets must survive a session/database outage.

        The exemption is decided before ``request.user``: evaluating the
        session-backed principal first would turn a public asset request into
        a second failure instead of serving it.
        """
        middleware = self._middleware()
        url = reverse("company:favicon_ico")
        request = self._request("GET", url, AnonymousUser())

        def _unloadable_user() -> User:
            raise DatabaseError("session database is unavailable")

        request.user = cast(User, SimpleLazyObject(_unloadable_user))

        assert middleware.process_view(request, self._sentinel_view, [], {}) is None


class TestSessionExpiredNotice:
    """Only a session that still carries an auth id earns the notice."""

    def test_inactive_account_when_htmx_should_redirect_and_explain_on_login(
        self,
    ) -> None:
        user = VendorFactory()
        http = signed_in_as(user)
        user.is_active = False
        user.save(update_fields=["is_active"])

        response = http.get(reverse("accounts:dashboard"), **HTMX)

        _assert_login_redirect(response)
        first = http.get(response["HX-Redirect"])
        html = first.content.decode()
        assert first.status_code == 200
        assert HTMX_SESSION_EXPIRED_MESSAGE == SESSION_EXPIRED_COPY
        assert SESSION_EXPIRED_COPY in html
        assert 'data-flash-tone="warning"' in html
        assert "loginFlashMessage({ autoDismissMs: 0 })" in html

        # The banner belongs to the attempt that produced it, not the screen.
        assert (
            SESSION_EXPIRED_COPY
            not in http.get(response["HX-Redirect"]).content.decode()
        )

    def test_first_anonymous_request_should_not_invent_the_message(self) -> None:
        http = HttpClient()

        response = http.get(reverse("accounts:dashboard"), **HTMX)

        _assert_login_redirect(response)
        html = http.get(response["HX-Redirect"]).content.decode()
        assert HTMX_SESSION_EXPIRED_MESSAGE not in html
        assert 'id="login-messages"' not in html

    def test_active_session_when_htmx_should_reach_the_view(self) -> None:
        http = signed_in_as(VendorFactory())

        response = http.get(reverse("accounts:dashboard"), **HTMX)

        assert response.status_code == 200
        assert "HX-Redirect" not in response.headers
        assert HTMX_SESSION_EXPIRED_MESSAGE not in response.content.decode()


class TestMiddlewareWiring:
    """The middleware runs after authentication and messages."""

    def test_settings_when_loaded_should_wire_the_middleware_after_auth(self) -> None:
        middleware = settings.MIDDLEWARE
        assert "apps.accounts.middleware.HtmxLoginRedirectMiddleware" in middleware
        assert middleware.index(
            "apps.accounts.middleware.HtmxLoginRedirectMiddleware"
        ) > middleware.index("django.contrib.auth.middleware.AuthenticationMiddleware")
        assert middleware.index(
            "apps.accounts.middleware.HtmxLoginRedirectMiddleware"
        ) > middleware.index("django.contrib.messages.middleware.MessageMiddleware")
