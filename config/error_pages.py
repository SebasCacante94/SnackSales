"""Standalone, database-free 400/403/404/500 and CSRF pages (ADR 0022).

Django's default handlers render with ``request``, which runs the global
company context processor and reads the ``CompanyLogo`` singleton. An error
page must survive the very outage it may be reporting, so these handlers:

* render through ``render_to_string`` with a plain context and never pass the
  request, keeping every context processor out of the path;
* compose the commercial identity with the leaf
  :func:`apps.company.static_identity.static_company_identity`, never
  ``company_identity()``;
* copy only the approved Spanish strings into a standalone document with one
  ``h1`` and one way back to ``/``.

The 500 handler adds one last-resort branch: if the shared template or the URL
resolver fails, it returns an inline HTML document with the generic message.
That fallback uses no template loader, no URL resolver and no ORM, so it cannot
fail for the same reason the page it replaces did.

The CSRF failure view (ticket 08) shares the same document and the same
database-free context, but carries its own copy: its 403 means that the session
or the form expired and must be reloaded, not that the account lacks a
permission. Django hands the view a technical ``reason``; it is discarded so
the page never turns a token or origin check into user-facing detail. An htmx
request additionally carries the ``X-CSRF-Failed`` marker the global layer uses
to reload the document and renew the token.

Django still decides which handler runs. The 404 page is neutral for any
``Http404`` the flow raised; the 403 handler only appears through
``PermissionDenied`` (existing direct ``HttpResponseForbidden`` responses are
untouched); the CSRF failure view answers its own 403 with the expired-session
copy; a 500 only appears for an uncaught exception; and ``DEBUG=True`` keeps
the framework's technical pages where Django provides them. The CSRF view has
no separate framework technical page and no ``DEBUG`` branch: the approved
reason-free page is served in every mode, because rendering the technical page
would show the ``reason`` the ticket excludes.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass

from django.http import HttpRequest, HttpResponse
from django.template.loader import render_to_string
from django.utils.html import escape

from apps.company.static_identity import static_company_identity

__all__ = [
    "CSRF_FAILURE_PAGE",
    "ERROR_PAGES",
    "ErrorPage",
    "bad_request",
    "csrf_failure",
    "page_not_found",
    "permission_denied",
    "render_error_page",
    "server_error",
]

logger = logging.getLogger(__name__)

#: The one template every custom error page shares.
ERROR_TEMPLATE_NAME = "errors/error_page.html"


@dataclass(frozen=True, slots=True)
class ErrorPage:
    """One row of the approved error-page copy table.

    Attributes:
        title: The page's only ``h1``.
        body: The single explanatory sentence.
    """

    title: str
    body: str


#: The 500 copy is shared by the shared document and the inline fallback, so the
#: two cannot drift.
_SERVER_ERROR_TITLE = "No pudimos completar la solicitud"
_SERVER_ERROR_BODY = "Ocurrió un error inesperado. Inténtalo de nuevo en unos minutos."

#: The approved Spanish copy for the four handlers. The HTTP code is the
#: mapping key, so the copy cannot disagree with the response status.
ERROR_PAGES: dict[int, ErrorPage] = {
    400: ErrorPage(
        title="No pudimos procesar la solicitud",
        body="Revisa el enlace o vuelve a intentarlo desde el inicio.",
    ),
    403: ErrorPage(
        title="No tienes acceso a esta página",
        body=(
            "Tu cuenta no tiene permiso para ver este contenido. "
            "Si crees que es un error, contacta a un administrador."
        ),
    ),
    404: ErrorPage(
        title="No encontramos esta página",
        body="El enlace puede estar roto o el contenido ya no está disponible.",
    ),
    500: ErrorPage(
        title=_SERVER_ERROR_TITLE,
        body=_SERVER_ERROR_BODY,
    ),
}

#: The CSRF failure copy. It is a separate constant rather than a sixth
#: ``ERROR_PAGES`` row because the code is 403 again: keying by status would
#: make the permission copy and the expired-session copy collide. The page
#: still labels the response "Error 403", the real status it returns.
CSRF_FAILURE_PAGE = ErrorPage(
    title="Tu sesión o el formulario venció",
    body="Recarga la página e intenta de nuevo.",
)

#: Last-resort 500 document. It is a module-level string because the branch that
#: serves it exists for a broken template loader or a broken URLconf: it uses no
#: template tag, no ``reverse``, no template loader and no ORM. It keeps the
#: approved generic copy and a literal "Ir al inicio" link to ``/``; it omits
#: the company name and the Site icon links because those compositions may be
#: the part that failed.
SERVER_ERROR_FALLBACK_HTML = f"""<!DOCTYPE html>
<html lang="es">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <meta name="robots" content="noindex">
  <title>Error 500</title>
</head>
<body>
  <main>
    <p>Error 500</p>
    <h1>{escape(_SERVER_ERROR_TITLE)}</h1>
    <p>{escape(_SERVER_ERROR_BODY)}</p>
    <a href="/">Ir al inicio</a>
  </main>
</body>
</html>
"""


def _render_page(page: ErrorPage, *, status_code: int) -> HttpResponse:
    """Render one approved page into the shared standalone document.

    The context is plain: the static identity, the code and the approved copy.
    No request, no context processor and no model are involved, which is what
    lets every error page render while the database is unavailable.
    """
    html = render_to_string(
        ERROR_TEMPLATE_NAME,
        {
            "company": static_company_identity(),
            "status_code": status_code,
            "title": page.title,
            "body": page.body,
        },
    )
    return HttpResponse(html, status=status_code)


def render_error_page(status_code: int) -> HttpResponse:
    """Return the shared standalone document for one approved status code."""
    return _render_page(ERROR_PAGES[status_code], status_code=status_code)


def _is_htmx_request(request: HttpRequest) -> bool:
    """Return whether the request was issued by htmx.

    Reads the header directly rather than ``request.htmx`` because
    django-stubs does not type that attribute on ``HttpRequest``, matching the
    existing helpers in the accounts, audit, company, inventory and sales
    modules.
    """
    return request.headers.get("HX-Request") == "true"


def bad_request(request: HttpRequest, exception: Exception) -> HttpResponse:
    """Answer a malformed or unparseable request with the 400 page."""
    del request, exception
    return render_error_page(400)


def permission_denied(request: HttpRequest, exception: Exception) -> HttpResponse:
    """Answer Django's ``PermissionDenied`` flow with the 403 page."""
    del request, exception
    return render_error_page(403)


def page_not_found(request: HttpRequest, exception: Exception) -> HttpResponse:
    """Answer any ``Http404`` the flow decided with the neutral 404 page."""
    del request, exception
    return render_error_page(404)


def csrf_failure(request: HttpRequest, reason: str = "") -> HttpResponse:
    """Answer Django's CSRF rejection with the approved expired-form 403 page.

    Django calls this through ``CSRF_FAILURE_VIEW`` with a technical ``reason``
    (a missing cookie, a malformed token, a failed origin check). The reason is
    deliberately discarded: the page tells the user the one thing they can act
    on, and no technical detail reaches the markup.

    The template context is composed without ``request``, sharing the plain
    context of the other error handlers, so no context processor, logo read or
    query runs while a CSRF failure is being answered. The request itself is
    read only for the htmx marker below.

    An htmx request carries ``X-CSRF-Failed: 1`` so the global HTMX layer knows
    to reload the document and renew the token instead of swapping the page
    into a fragment. A native submission needs no marker and receives this page
    directly. The status is a real 403 in both cases; it is never turned into a
    success or a 400.
    """
    del reason
    response = _render_page(CSRF_FAILURE_PAGE, status_code=403)
    if _is_htmx_request(request):
        response["X-CSRF-Failed"] = "1"
    return response


def server_error(
    request: HttpRequest,
    exception: Exception | None = None,
) -> HttpResponse:
    """Answer an uncaught exception with the standalone 500 page.

    Django calls a 500 handler in two shapes: ``get_exception_response`` passes
    the exception as a keyword argument, while ``handle_uncaught_exception``
    passes only the request. Both are accepted and neither is rendered.

    The shared document is attempted first. When it cannot be composed - a
    missing or broken template, a broken URLconf behind ``{% url %}`` or a
    failing static identity - the inline :data:`SERVER_ERROR_FALLBACK_HTML`
    answers instead, with the same generic message, the literal "Ir al inicio"
    action and no technical detail. The handler never lets a rendering failure
    replace the exception Django is already logging outside it.
    """
    del request, exception
    try:
        return render_error_page(500)
    except Exception:
        # The catch is intentionally total (``Exception``, never
        # ``BaseException``): any failure on the normal rendering path must
        # still leave a branded 500, never Django's default page.
        logger.exception(
            "Failed to render the custom 500 page; serving the minimal fallback."
        )
        return HttpResponse(
            SERVER_ERROR_FALLBACK_HTML,
            status=500,
            content_type="text/html; charset=utf-8",
        )
