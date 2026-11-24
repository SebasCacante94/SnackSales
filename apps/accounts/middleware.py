"""Business-route boundary for the technical superuser (ADR 0014).

The system has two disjoint surfaces: Django Admin, reserved for the
technical superuser (``is_active`` and ``is_superuser``), and the business
surfaces of the Application Shell. This middleware is the fail-closed seam
between them: an authenticated technical superuser is denied every business
route, by HTTP method, unless the route is explicitly exempt.

- ``GET`` and ``HEAD`` answer ``302`` to ``/admin/`` (the view is never
  executed), so navigation lands where the principal belongs.
- ``POST``, ``PUT``, ``PATCH``, ``DELETE`` and ``OPTIONS`` answer ``403``
  (never a redirect): mutating methods and ``OPTIONS`` never receive an
  ambiguous ``302``.

Denial is the default for any route not explicitly exempt, so a route added
in the future is denied to the superuser until it is deliberately evaluated.

The exemptions are deliberately minimal and live in
:data:`SUPERUSER_EXEMPT_URL_NAMES`: the ``admin`` namespace, the six
authentication endpoints (login, logout and the four password-reset stages)
and the public company brand assets - the versioned logo, the versioned Site
icon, the stable Site icon route and ``/favicon.ico`` (ADR 0022), all of which
the anonymous login page, the browser tab and the error pages need. The
protected company master logo is deliberately **not** exempt.
The ``MEDIA_URL`` prefix in ``DEBUG`` is exempt too (Django Admin loads uploaded
product photos through it). Static assets are served by
``WhiteNoiseMiddleware`` before URL resolution, so this hook never sees them.
The media exemption is strictly the media prefix and never grants access to a
business view.

The middleware cannot run before ``AuthenticationMiddleware`` (it reads
``request.user``) and is registered right after it.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from django.conf import settings
from django.http import HttpRequest, HttpResponseBase, HttpResponseForbidden
from django.shortcuts import redirect

from apps.accounts.models import User

#: The namespace of the technical console; the superuser keeps it.
ADMIN_NAMESPACE = "admin"

#: The routes the superuser may still reach, besides the Admin namespace.
#: ``company:logo``, ``company:site_icon``, ``company:site_icon_current`` and
#: ``company:favicon_ico`` are the public brand assets the anonymous login
#: page, the browser tab and the error pages render; the protected
#: ``company:logo_master`` is not here.
SUPERUSER_EXEMPT_URL_NAMES: frozenset[str] = frozenset(
    {
        "accounts:login",
        "accounts:logout",
        "accounts:password_reset",
        "accounts:password_reset_done",
        "accounts:password_reset_confirm",
        "accounts:password_reset_complete",
        "company:logo",
        "company:site_icon",
        "company:site_icon_current",
        "company:favicon_ico",
    }
)

#: Navigation methods, which are redirected to the Admin instead of forbidden.
SAFE_NAVIGATION_METHODS: frozenset[str] = frozenset({"GET", "HEAD"})

#: The message returned with the ``403`` on a denied business operation.
SUPERUSER_BUSINESS_DENIAL_MESSAGE = (
    "El Superusuario técnico no opera en la interfaz de negocio."
)


def is_technical_superuser(user: Any) -> bool:
    """Return whether ``user`` is an active technical superuser.

    Mirrors :meth:`apps.accounts.admin_site.SnackSalesAdminSite.has_permission`
    exactly: the boundary keys on ``is_active`` and ``is_superuser``, never on
    ``is_staff``. An anonymous request or any other principal answers ``False``
    and is left to the normal authentication flow.
    """
    return isinstance(user, User) and bool(user.is_active and user.is_superuser)


def media_url_path() -> str:
    """Return ``MEDIA_URL`` normalized to a leading-slash path prefix."""
    return "/" + settings.MEDIA_URL.lstrip("/")


def is_media_path(path: str) -> bool:
    """Return whether ``path`` is under ``MEDIA_URL`` while ``DEBUG`` is on.

    The exemption exists only because the Admin renders ``Product.photo``
    through the media prefix, which Django registers with ``static()`` under
    ``DEBUG``. It is strictly the prefix, so it can never open a business
    view; in production the front proxy serves media and this never matches.
    """
    return settings.DEBUG and path.startswith(media_url_path())


def superuser_route_is_exempt(*, namespace: str, view_name: str, path: str) -> bool:
    """Return whether the superuser boundary must let ``view_name`` through.

    A route is exempt when it belongs to the ``admin`` namespace, is one of
    the declared authentication endpoints, or is a media path in ``DEBUG``.
    Everything else is denied by default. ``namespace`` and ``view_name`` come
    from the real :class:`~django.urls.resolvers.ResolverMatch`, so the
    route-coverage test can drive this predicate from the URL resolver itself.
    """
    if namespace == ADMIN_NAMESPACE:
        return True
    if view_name in SUPERUSER_EXEMPT_URL_NAMES:
        return True
    return is_media_path(path)


def denies_superuser(request: HttpRequest, resolver_match: Any | None = None) -> bool:
    """Return whether the boundary must deny ``request`` to the superuser.

    The check is deliberately independent of the view: only the principal, the
    resolved route and the path decide. ``resolver_match`` defaults to the one
    Django stored on the request, so the middleware needs no extra wiring and
    a test can pass a synthetic match to exercise the seam in isolation. When
    the route cannot be resolved the boundary denies too: fail-closed means an
    unknown route is never granted merely because it cannot be evaluated.

    Exempt routes are decided before ``request.user`` is touched. The public
    brand assets must keep answering while the session or the database cannot
    load the user (the stable Site icon serves its static fallback in that
    outage), and an anonymous `/favicon.ico` request must not pay a session
    query merely to be told it is allowed. A non-exempt route still evaluates
    the principal exactly as before.
    """
    match = resolver_match if resolver_match is not None else request.resolver_match
    if match is not None and superuser_route_is_exempt(
        namespace=match.namespace or "",
        view_name=match.view_name or "",
        path=request.path,
    ):
        return False
    return is_technical_superuser(request.user)


class SuperuserBusinessRouteMiddleware:
    """Fail-closed boundary denying the technical superuser business routes."""

    def __init__(self, get_response: Callable[[HttpRequest], HttpResponseBase]) -> None:
        """Store the next handler in the middleware chain."""
        self.get_response = get_response

    def __call__(self, request: HttpRequest) -> HttpResponseBase:
        """Delegate to the next handler; all denying happens in ``process_view``."""
        return self.get_response(request)

    def process_view(
        self,
        request: HttpRequest,
        view_func: Callable[..., HttpResponseBase],
        view_args: list[Any],
        view_kwargs: dict[str, Any],
    ) -> HttpResponseBase | None:
        """Deny the superuser before the view runs, or return ``None`` to allow.

        Returning a response short-circuits the view entirely, so a denied
        request produces no side effect. Navigation is redirected to the Admin;
        every other method, ``OPTIONS`` included, is forbidden.
        """
        del view_func, view_args, view_kwargs
        if not denies_superuser(request):
            return None
        if request.method in SAFE_NAVIGATION_METHODS:
            return redirect("admin:index")
        return HttpResponseForbidden(SUPERUSER_BUSINESS_DENIAL_MESSAGE)
