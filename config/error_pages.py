"""Standalone, database-free 400/403/404/500 handlers (ADR 0022, tickets 06-07).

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

Django still decides which handler runs. The 404 page is neutral for any
``Http404`` the flow raised, a 403 only appears through ``PermissionDenied``
(existing direct ``HttpResponseForbidden`` responses are untouched), a 500 only
appears for an uncaught exception, and ``DEBUG=True`` keeps the framework's
technical pages where Django provides them.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass

from django.http import HttpRequest, HttpResponse
from django.template.loader import render_to_string
from django.utils.html import escape

from apps.company.static_identity import static_company_identity

__all__ = [
    "ERROR_PAGES",
    "ErrorPage",
    "bad_request",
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

#: The approved Spanish copy for the four handlers. The CSRF failure view is a
#: separate ticket and deliberately absent. The HTTP code is the mapping key, so
#: the copy cannot disagree with the response status.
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


def render_error_page(status_code: int) -> HttpResponse:
    """Render the standalone document for ``status_code``.

    The context is plain: the static identity, the code and the approved copy.
    No request, no context processor and no model are involved, which is what
    lets the page render while the database is unavailable.
    """
    page = ERROR_PAGES[status_code]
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
