"""Standalone, database-free 400/403/404 handlers (ADR 0022, ticket 06).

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

Django still decides which handler runs. The 404 page is neutral for any
``Http404`` the flow raised, a 403 only appears through ``PermissionDenied``
(existing direct ``HttpResponseForbidden`` responses are untouched), and
``DEBUG=True`` keeps the framework's technical pages where Django provides
them.
"""

from __future__ import annotations

from dataclasses import dataclass

from django.http import HttpRequest, HttpResponse
from django.template.loader import render_to_string

from apps.company.static_identity import static_company_identity

__all__ = [
    "ERROR_PAGES",
    "ErrorPage",
    "bad_request",
    "page_not_found",
    "permission_denied",
    "render_error_page",
]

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


#: The approved Spanish copy for the three handlers this ticket owns. The 500
#: page and the CSRF failure view are separate tickets and deliberately absent.
#: The HTTP code is the mapping key, so the copy cannot disagree with the
#: response status.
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
}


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
