"""Account middleware: the superuser boundary and the HTMX login redirect.

Two transport seams live here, and neither is an authorization gate:

* :class:`SuperuserBusinessRouteMiddleware` (ADR 0014) separates the Django
  Admin surface, reserved for the technical superuser (``is_active`` and
  ``is_superuser``), from the business surfaces of the Application Shell. An
  authenticated technical superuser is denied every business route, by HTTP
  method, unless the route is explicitly exempt.

* :class:`HtmxLoginRedirectMiddleware` (ADR 0022) answers an anonymous htmx
  request with ``200`` plus ``HX-Redirect`` to the login. Without it the
  shell's boosted navigation would swap ``login_required``'s ``302`` into
  ``#main-content`` (the login page has no such element, so the content
  blanks) or a fragment trigger would insert the whole login page inside a
  fragment. Native requests keep their ``302``; the protected view never runs.

Superuser boundary
------------------

- ``GET`` and ``HEAD`` answer ``302`` to ``/admin/`` (the view is never
  executed), so navigation lands where the principal belongs.
- ``POST``, ``PUT``, ``PATCH``, ``DELETE`` and ``OPTIONS`` answer ``403``
  (never a redirect): mutating methods and ``OPTIONS`` never receive an
  ambiguous ``302``.

Denial is the default for any route not explicitly exempt, so a route added
in the future is denied to the superuser until it is deliberately evaluated.

Both boundaries exempt the same public surfaces, declared once in
:data:`PUBLIC_EXEMPT_URL_NAMES`: the six authentication endpoints (login,
logout and the four password-reset stages) and the public company brand
assets - the versioned logo, the versioned Site icon, the stable Site icon
route and ``/favicon.ico`` (ADR 0022), all of which the anonymous login page,
the browser tab and the error pages need. The protected company master logo
is deliberately **not** exempt. The superuser boundary additionally exempts
the ``admin`` namespace. The ``MEDIA_URL`` prefix in ``DEBUG`` is exempt from
both (Django Admin loads uploaded product photos through it). Static assets
are served by ``WhiteNoiseMiddleware`` before URL resolution, so neither hook
ever sees them. The media exemption is strictly the media prefix and never
grants access to a business view.

The HTMX middleware cannot run before ``AuthenticationMiddleware`` (it reads
``request.user``) and ``MessageMiddleware`` (it queues the expired-session
notice), and it is registered after both.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from django.conf import settings
from django.contrib import messages
from django.contrib.auth import SESSION_KEY
from django.http import (
    HttpRequest,
    HttpResponse,
    HttpResponseBase,
    HttpResponseForbidden,
)
from django.shortcuts import redirect
from django.urls import reverse

from apps.accounts.models import User

#: The namespace of the technical console; the superuser keeps it.
ADMIN_NAMESPACE = "admin"

#: The public authentication and brand surfaces both boundaries let through.
#: They are one set on purpose: a new reset stage or Site icon route must not
#: be exempt from one middleware and forgotten in the other. The protected
#: ``company:logo_master`` and every business route are deliberately absent.
PUBLIC_EXEMPT_URL_NAMES: frozenset[str] = frozenset(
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

#: Protected asset routes the technical superuser may read because Django Admin
#: renders them (the product thumbnail in ``ProductAdmin``). The view itself
#: enforces authentication and a business permission, so this is not a public
#: exemption: it only avoids redirecting the superuser's ``<img>`` request. It
#: is kept separate from ``PUBLIC_EXEMPT_URL_NAMES`` so the public boundary
#: contract cannot grow a business route by accident.
SUPERUSER_READ_EXEMPT_URL_NAMES: frozenset[str] = frozenset({"product_photo"})

#: Public infrastructure surfaces that are not business features and carry no
#: data: the liveness check and the database readiness probe. They must answer
#: for an anonymous monitor, so both boundaries let them through. They are kept
#: separate from ``PUBLIC_EXEMPT_URL_NAMES`` because they are not part of the
#: authentication/brand contract those tests pin.
INFRASTRUCTURE_EXEMPT_URL_NAMES: frozenset[str] = frozenset({"health", "health_db"})

#: Navigation methods, which are redirected to the Admin instead of forbidden.
SAFE_NAVIGATION_METHODS: frozenset[str] = frozenset({"GET", "HEAD"})

#: The message returned with the ``403`` on a denied business operation.
SUPERUSER_BUSINESS_DENIAL_MESSAGE = (
    "El Superusuario técnico no opera en la interfaz de negocio."
)

#: The message the login page shows when an htmx request proves the stored
#: session no longer authenticates its account (for example, a deactivated
#: User whose session row still carries ``_auth_user_id``).
HTMX_SESSION_EXPIRED_MESSAGE = "Tu sesión expiró. Inicia sesión de nuevo."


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
    view; in production the authenticated ``product_photo`` view serves only
    product-owned files and this predicate never matches.
    """
    return settings.DEBUG and path.startswith(media_url_path())


def public_route_is_exempt(*, namespace: str, view_name: str, path: str) -> bool:
    """Return whether a boundary must let ``view_name`` through.

    Both boundaries exempt the same surface: the ``admin`` namespace (its own
    login handles authentication), the declared public authentication and
    brand endpoints, and the media prefix in ``DEBUG``. Everything else is a
    protected business route, denied or redirected by default. Static assets
    never reach this hook: ``WhiteNoiseMiddleware`` serves them before URL
    resolution. ``namespace`` and ``view_name`` come from the real
    :class:`~django.urls.resolvers.ResolverMatch`, so the route-coverage tests
    can drive this predicate from the URL resolver itself.
    """
    if namespace == ADMIN_NAMESPACE:
        return True
    if view_name in PUBLIC_EXEMPT_URL_NAMES:
        return True
    if view_name in INFRASTRUCTURE_EXEMPT_URL_NAMES:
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
    if match is not None and public_route_is_exempt(
        namespace=match.namespace or "",
        view_name=match.view_name or "",
        path=request.path,
    ):
        return False
    if match is not None and match.view_name in SUPERUSER_READ_EXEMPT_URL_NAMES:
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


def is_htmx_request(request: HttpRequest) -> bool:
    """Return whether the request was issued by htmx.

    Reads the header directly rather than ``request.htmx`` because
    django-stubs does not type that attribute on ``HttpRequest``, matching the
    existing helpers in the accounts, audit, company, inventory and sales
    modules.
    """
    return request.headers.get("HX-Request") == "true"


def htmx_login_redirect_required(request: HttpRequest) -> bool:
    """Return whether an anonymous htmx request must be sent to the login.

    Only three conditions matter: the ``HX-Request`` header, an unauthenticated
    principal and a non-exempt resolved route.

    Exempt routes and native requests are decided before ``request.user`` is
    touched, for the same reason as the superuser boundary: the public brand
    assets must keep answering while the session or the database cannot load
    the user. Native requests are also answered before the principal is read,
    so this middleware adds no session lookup to the redirect ``login_required``
    will issue anyway.
    """
    match = request.resolver_match
    if match is not None and public_route_is_exempt(
        namespace=match.namespace or "",
        view_name=match.view_name or "",
        path=request.path,
    ):
        return False
    if not is_htmx_request(request):
        return False
    return not request.user.is_authenticated


class HtmxLoginRedirectMiddleware:
    """Send an anonymous htmx request to the login as a full navigation.

    The response is ``200`` with ``HX-Redirect`` because htmx does not follow a
    ``302`` with an AJAX request and a swapped fragment would either blank
    ``#main-content`` (the login page has no such element) or insert the whole
    login document inside a fragment. ``Cache-Control: no-store`` keeps the
    transport adaptation out of any cache. The protected view never runs.

    A session that still carries an auth id for an account the backend refuses
    (for example, a User deactivated after signing in) is distinguishable from a
    first anonymous visit: the former queues the approved expired-session
    notice for the login page, the latter does not invent one.
    """

    def __init__(self, get_response: Callable[[HttpRequest], HttpResponseBase]) -> None:
        """Store the next handler in the middleware chain."""
        self.get_response = get_response

    def __call__(self, request: HttpRequest) -> HttpResponseBase:
        """Delegate to the next handler; the redirect happens in ``process_view``."""
        return self.get_response(request)

    def process_view(
        self,
        request: HttpRequest,
        view_func: Callable[..., HttpResponseBase],
        view_args: list[Any],
        view_kwargs: dict[str, Any],
    ) -> HttpResponseBase | None:
        """Redirect before the view runs, or return ``None`` to allow.

        Returning a response short-circuits the view entirely, so an expired
        session never leaves a half-executed POST behind. The session is read
        only after the redirect is decided, so an exempt route never pays for
        the expired-session check.
        """
        del view_func, view_args, view_kwargs
        if not htmx_login_redirect_required(request):
            return None
        response = HttpResponse(status=200)
        response["HX-Redirect"] = reverse("accounts:login")
        response["Cache-Control"] = "no-store"
        if SESSION_KEY in request.session:
            messages.warning(request, HTMX_SESSION_EXPIRED_MESSAGE)
        return response
