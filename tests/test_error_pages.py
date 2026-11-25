"""Standalone 400/403/404/500 pages and the CSRF failure view (ADR 0022).

The pages are the one surface that must render while the database is down.
Their contract is therefore deliberately narrow: a static company identity
composed from configuration (never the logo singleton), a plain context
rendered without ``request``, no Application Shell or frontend asset, and the
approved Spanish copy with one way back to ``/``.

The tests pin both halves of the seam: the handler output itself, including
its zero-query and database-outage guarantees, and Django's real dispatch
through the root URLconf, including the rule that direct ``HttpResponseForbidden``
responses stay untouched and ``DEBUG=True`` keeps Django's technical pages.
The 500 handler adds one more guarantee: when its template or the URL resolver
fails, a literal fallback answers without either dependency. The CSRF view
shares the same document and adds its own 403 copy, the discarded ``reason``
and the ``X-CSRF-Failed`` marker; it has no framework technical page and
therefore serves the branded page in every mode. The leaf static identity's
own suite lives in ``apps/company/tests/test_static_identity.py``.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Callable
from typing import Any, NoReturn, cast
from unittest.mock import patch

import pytest
from django.conf import settings
from django.core.exceptions import BadRequest, PermissionDenied
from django.core.handlers.exception import response_for_exception
from django.db import DatabaseError
from django.http import Http404, HttpRequest, HttpResponse
from django.http.multipartparser import MultiPartParserError
from django.template import TemplateDoesNotExist
from django.test import Client as DjangoTestClient
from django.test import RequestFactory, override_settings
from django.urls import reverse
from django.utils.html import escape

import config.urls as root_urls
from apps.accounts.models import User
from apps.accounts.tests.factories import AdminFactory, VendorFactory
from config.error_pages import (
    bad_request,
    csrf_failure,
    page_not_found,
    permission_denied,
    server_error,
)
from tests.sessions import signed_in_as

pytestmark = pytest.mark.django_db

COMPANY_NAME = "Snacho's"

#: A path and detail no error page may reveal.
INTERNAL_PATH = "/clientes/00000000-0000-0000-0000-000000000001/secreto/"
INTERNAL_DETAIL = "Venta 00000000-0000-0000-0000-000000000001 no encontrada"

#: The CSRF rejection reason Django would pass to the failure view.
CSRF_REASON = "CSRF token missing."

#: The approved CSRF copy, written out independently of the production table.
CSRF_TITLE = "Tu sesión o el formulario venció"
CSRF_BODY = "Recarga la página e intenta de nuevo."

ErrorHandler = Callable[[HttpRequest, Exception], HttpResponse]

#: The approved copy table, written out independently of the production one.
CASES: tuple[tuple[int, ErrorHandler, Exception, str, str], ...] = (
    (
        400,
        bad_request,
        BadRequest("malformed multipart body"),
        "No pudimos procesar la solicitud",
        "Revisa el enlace o vuelve a intentarlo desde el inicio.",
    ),
    (
        403,
        permission_denied,
        PermissionDenied("users.view"),
        "No tienes acceso a esta página",
        "Tu cuenta no tiene permiso para ver este contenido. "
        "Si crees que es un error, contacta a un administrador.",
    ),
    (
        404,
        page_not_found,
        Http404(INTERNAL_DETAIL),
        "No encontramos esta página",
        "El enlace puede estar roto o el contenido ya no está disponible.",
    ),
    (
        500,
        server_error,
        RuntimeError(INTERNAL_DETAIL),
        "No pudimos completar la solicitud",
        "Ocurrió un error inesperado. Inténtalo de nuevo en unos minutos.",
    ),
)


def _render(
    handler: ErrorHandler,
    exception: Exception,
    *,
    path: str = INTERNAL_PATH,
) -> tuple[HttpResponse, str]:
    """Render one error page exactly as Django's handler does."""
    request = RequestFactory().get(path)
    with override_settings(COMPANY_NAME=COMPANY_NAME):
        response = handler(request, exception)
    return response, response.content.decode()


def _dispatch_uncaught(request: HttpRequest) -> HttpResponse:
    """Raise and let Django's real exception dispatcher answer.

    ``response_for_exception`` reads ``sys.exc_info()`` for an uncaught
    exception, so the raise has to happen inside the ``except`` block.
    """
    try:
        raise RuntimeError(INTERNAL_DETAIL)
    except RuntimeError as exception:
        return response_for_exception(request, exception)


def _fail_render_to_string(*_args: object, **_kwargs: object) -> str:
    """Simulate a broken error-page template loader."""
    raise TemplateDoesNotExist("errors/error_page.html")


def _fail_static_identity() -> NoReturn:
    """Simulate a failing database-free identity composition."""
    raise RuntimeError(INTERNAL_DETAIL)


def _error_records(
    caplog: pytest.LogCaptureFixture,
) -> list[logging.LogRecord]:
    """Return the request logger's error records captured by ``caplog``."""
    return [
        record
        for record in caplog.records
        if record.name == "django.request" and record.levelno == logging.ERROR
    ]


def _assert_fallback(response: HttpResponse) -> None:
    """Assert the inline 500 fallback, which depends on no renderer."""
    html = response.content.decode()

    assert response.status_code == 500
    assert response["Content-Type"] == "text/html; charset=utf-8"
    assert html.count("<h1") == 1
    assert "<h1>No pudimos completar la solicitud</h1>" in html
    assert "Ocurrió un error inesperado. Inténtalo de nuevo en unos minutos." in html
    assert "Error 500" in html
    assert "Ir al inicio" in html
    assert html.count('href="/"') == 1
    assert html.count("href=") == 1
    assert INTERNAL_PATH not in html
    assert INTERNAL_DETAIL not in html
    assert "<link" not in html
    assert "<script" not in html
    assert reverse("company:site_icon_current", args=["32"]) not in html
    assert reverse("company:favicon_ico") not in html


def _contrast_ratio(foreground: str, background: str) -> float:
    """Return the WCAG 2 contrast ratio of two ``#rrggbb`` colours."""

    def _luminance(colour: str) -> float:
        channels = []
        for offset in (1, 3, 5):
            channel = int(colour[offset : offset + 2], 16) / 255
            channels.append(
                channel / 12.92
                if channel <= 0.03928
                else ((channel + 0.055) / 1.055) ** 2.4
            )
        red, green, blue = channels
        return 0.2126 * red + 0.7152 * green + 0.0722 * blue

    lighter = max(_luminance(foreground), _luminance(background))
    darker = min(_luminance(foreground), _luminance(background))
    return (lighter + 0.05) / (darker + 0.05)


def _css_colour(html: str, variable: str) -> str:
    """Return the hex value of one CSS custom property in ``html``."""
    match = re.search(rf"--{variable}:\s*(#[0-9a-fA-F]{{6}})", html)
    assert match is not None, variable
    return match.group(1)


class TestErrorPageDocuments:
    """The four pages are the approved standalone Spanish documents."""

    @pytest.mark.parametrize(
        ("code", "handler", "exception", "title", "body"),
        CASES,
    )
    def test_when_page_renders_should_show_the_approved_copy(
        self,
        code: int,
        handler: ErrorHandler,
        exception: Exception,
        title: str,
        body: str,
    ) -> None:
        response, html = _render(handler, exception)

        assert response.status_code == code
        assert response["Content-Type"] == "text/html; charset=utf-8"
        assert f"<title>{title} - {escape(COMPANY_NAME)}</title>" in (html)
        assert html.count("<h1") == 1
        assert f"<h1>{title}</h1>" in html
        assert body in html
        assert f"Error {code}" in html
        assert "Ir al inicio" in html
        assert html.count("<a ") == 1
        assert 'href="/"' in html

    @pytest.mark.parametrize(
        ("code", "handler", "exception", "title", "body"),
        CASES,
    )
    def test_when_page_renders_should_be_a_complete_accessible_document(
        self,
        code: int,
        handler: ErrorHandler,
        exception: Exception,
        title: str,
        body: str,
    ) -> None:
        del code, body
        _, html = _render(handler, exception)

        assert '<html lang="es">' in html
        assert '<meta charset="utf-8">' in html
        assert '<meta name="viewport"' in html
        assert '<meta name="robots" content="noindex">' in html
        assert title in html
        assert "min-height: 44px" in html
        assert ":focus-visible" in html
        assert "text-decoration: underline" not in html
        assert "animation" not in html.lower()
        assert "transition" not in html.lower()

    @pytest.mark.parametrize(
        ("code", "handler", "exception", "title", "body"),
        CASES,
    )
    def test_when_page_renders_should_meet_aa_contrast(
        self,
        code: int,
        handler: ErrorHandler,
        exception: Exception,
        title: str,
        body: str,
    ) -> None:
        del code, title, body
        _, html = _render(handler, exception)

        surface = _css_colour(html, "surface")
        background = _css_colour(html, "background")
        assert _contrast_ratio(_css_colour(html, "text"), surface) >= 4.5
        assert _contrast_ratio(_css_colour(html, "text"), background) >= 4.5
        assert _contrast_ratio(_css_colour(html, "muted"), surface) >= 4.5
        assert (
            _contrast_ratio(
                _css_colour(html, "primary-text"), _css_colour(html, "primary")
            )
            >= 4.5
        )
        assert _contrast_ratio(_css_colour(html, "focus"), surface) >= 3.0
        assert "color: var(--text);" in html
        assert "color: var(--muted);" in html
        assert "background: var(--primary);" in html
        assert "color: var(--primary-text);" in html
        assert "background: #1e40af;" in html
        assert _contrast_ratio(_css_colour(html, "primary-text"), "#1e40af") >= 4.5

    @pytest.mark.parametrize(
        ("code", "handler", "exception", "title", "body"),
        CASES,
    )
    def test_when_page_renders_should_link_the_stable_site_icons(
        self,
        code: int,
        handler: ErrorHandler,
        exception: Exception,
        title: str,
        body: str,
    ) -> None:
        del code, title, body
        _, html = _render(handler, exception)

        assert reverse("company:site_icon_current", args=["32"]) in html
        assert reverse("company:site_icon_current", args=["apple"]) in html
        assert reverse("company:favicon_ico") in html
        assert 'rel="icon"' in html
        assert 'rel="apple-touch-icon"' in html
        assert "<img" not in html.lower()

    @pytest.mark.parametrize(
        ("code", "handler", "exception", "title", "body"),
        CASES,
    )
    def test_when_page_renders_should_not_depend_on_the_shell_or_a_cdn(
        self,
        code: int,
        handler: ErrorHandler,
        exception: Exception,
        title: str,
        body: str,
    ) -> None:
        del code, title, body
        _, html = _render(handler, exception)
        lowered = html.lower()

        for forbidden in (
            "cdn.tailwindcss.com",
            "unpkg.com",
            "cdn.",
            "htmx",
            "alpine",
            "flowbite",
            "tailwind",
            "sidebar",
            "main-content",
            "<script",
            '<link rel="stylesheet"',
            "@import",
            "http://",
            "https://",
        ):
            assert forbidden not in lowered

    @pytest.mark.parametrize(("code", "handler", "exception", "title", "body"), CASES)
    def test_when_page_renders_should_not_query_the_database(
        self,
        code: int,
        handler: ErrorHandler,
        exception: Exception,
        title: str,
        body: str,
        django_assert_num_queries: Any,
    ) -> None:
        del title, body
        request = RequestFactory().get(INTERNAL_PATH)
        with override_settings(COMPANY_NAME=COMPANY_NAME), django_assert_num_queries(0):
            response = handler(request, exception)

        assert response.status_code == code

    @pytest.mark.parametrize(("code", "handler", "exception", "title", "body"), CASES)
    def test_when_database_is_unavailable_should_still_render(
        self,
        code: int,
        handler: ErrorHandler,
        exception: Exception,
        title: str,
        body: str,
    ) -> None:
        request = RequestFactory().get(INTERNAL_PATH)
        with (
            override_settings(COMPANY_NAME=COMPANY_NAME),
            patch(
                "django.db.backends.base.base.BaseDatabaseWrapper.cursor",
                side_effect=DatabaseError("database is unavailable"),
            ),
        ):
            response = handler(request, exception)

        html = response.content.decode()
        assert response.status_code == code
        assert title in html
        assert body in html
        # The shared template, not the literal 500 fallback, answered.
        assert escape(COMPANY_NAME) in html
        assert reverse("company:site_icon_current", args=["32"]) in html


class TestErrorPageSafety:
    """No page leaks the request, the exception or an internal identifier."""

    @pytest.mark.parametrize(("code", "handler", "exception", "title", "body"), CASES)
    def test_when_page_renders_should_hide_the_request_and_exception(
        self,
        code: int,
        handler: ErrorHandler,
        exception: Exception,
        title: str,
        body: str,
    ) -> None:
        del code, title, body
        _, html = _render(handler, exception)

        for forbidden in (
            INTERNAL_PATH,
            INTERNAL_DETAIL,
            "malformed multipart body",
            "users.view",
            "Http404",
            "PermissionDenied",
            "BadRequest",
            "RuntimeError",
            "Traceback",
            "Exception",
        ):
            assert forbidden not in html

    def test_when_404_does_not_exist_should_be_neutral_about_the_cause(self) -> None:
        first, first_html = _render(
            page_not_found,
            Http404("primera causa"),
            path="/primera/ruta/",
        )
        second, second_html = _render(
            page_not_found,
            Http404("segunda causa completamente distinta"),
            path="/segunda/ruta/",
        )

        assert first.status_code == second.status_code == 404
        assert first_html == second_html
        assert "primera causa" not in first_html
        assert "segunda causa" not in second_html

    def test_when_403_renders_should_not_turn_into_404(self) -> None:
        response, html = _render(
            permission_denied,
            PermissionDenied("recurso oculto"),
        )

        assert response.status_code == 403
        assert "No tienes acceso a esta página" in html
        assert "No encontramos esta página" not in html

    def test_when_404_renders_should_not_turn_into_403(self) -> None:
        response, html = _render(page_not_found, Http404("recurso oculto"))

        assert response.status_code == 404
        assert "No encontramos esta página" in html
        assert "No tienes acceso a esta página" not in html


class TestServerErrorFallback:
    """The 500 handler answers even when its own page cannot be composed."""

    def test_server_error_when_template_fails_should_render_the_minimal_fallback(
        self,
        monkeypatch: pytest.MonkeyPatch,
        django_assert_num_queries: Any,
    ) -> None:
        monkeypatch.setattr(
            "config.error_pages.render_to_string",
            _fail_render_to_string,
        )
        request = RequestFactory().get(INTERNAL_PATH)

        with (
            override_settings(COMPANY_NAME=COMPANY_NAME),
            django_assert_num_queries(0),
        ):
            response = server_error(request, RuntimeError(INTERNAL_DETAIL))

        _assert_fallback(response)

    def test_server_error_when_url_resolution_fails_should_render_the_minimal_fallback(
        self,
        django_assert_num_queries: Any,
    ) -> None:
        request = RequestFactory().get(INTERNAL_PATH)

        with (
            override_settings(
                COMPANY_NAME=COMPANY_NAME,
                ROOT_URLCONF="tests.urls_empty",
            ),
            django_assert_num_queries(0),
        ):
            response = server_error(request, RuntimeError(INTERNAL_DETAIL))

        _assert_fallback(response)

    def test_server_error_when_static_identity_fails_should_render_the_minimal_fallback(
        self,
        monkeypatch: pytest.MonkeyPatch,
        caplog: pytest.LogCaptureFixture,
        django_assert_num_queries: Any,
    ) -> None:
        monkeypatch.setattr(
            "config.error_pages.static_company_identity",
            _fail_static_identity,
        )
        request = RequestFactory().get(INTERNAL_PATH)

        with (
            override_settings(COMPANY_NAME=COMPANY_NAME),
            caplog.at_level(logging.ERROR, logger="config.error_pages"),
            django_assert_num_queries(0),
        ):
            response = server_error(request, RuntimeError(INTERNAL_DETAIL))

        _assert_fallback(response)
        internal_records = [
            record for record in caplog.records if record.name == "config.error_pages"
        ]
        assert internal_records
        assert internal_records[-1].levelno == logging.ERROR
        assert internal_records[-1].exc_info is not None

    def test_server_error_when_called_without_an_exception_should_render_the_page(
        self,
    ) -> None:
        request = RequestFactory().get(INTERNAL_PATH)

        with override_settings(COMPANY_NAME=COMPANY_NAME):
            response = server_error(request)

        html = response.content.decode()
        assert response.status_code == 500
        assert "No pudimos completar la solicitud" in html
        assert INTERNAL_DETAIL not in html


class TestServerErrorDispatch:
    """Django logs the original exception and keeps its DEBUG technical page."""

    def test_uncaught_exception_when_dispatched_should_render_the_page_and_log(
        self,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        request = RequestFactory().get(INTERNAL_PATH)

        with (
            override_settings(DEBUG=False, COMPANY_NAME=COMPANY_NAME),
            caplog.at_level(logging.ERROR, logger="django.request"),
        ):
            response = _dispatch_uncaught(request)

        html = response.content.decode()
        assert response.status_code == 500
        assert "No pudimos completar la solicitud" in html
        assert INTERNAL_DETAIL not in html

        records = _error_records(caplog)
        assert records
        record = records[-1]
        assert "Internal Server Error" in record.getMessage()
        assert INTERNAL_PATH in record.getMessage()
        assert record.exc_info is not None
        assert isinstance(record.exc_info[1], RuntimeError)

    def test_fallback_when_it_answers_should_still_log_the_original_exception(
        self,
        monkeypatch: pytest.MonkeyPatch,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        monkeypatch.setattr(
            "config.error_pages.render_to_string",
            _fail_render_to_string,
        )
        request = RequestFactory().get(INTERNAL_PATH)

        with (
            override_settings(DEBUG=False, COMPANY_NAME=COMPANY_NAME),
            caplog.at_level(logging.ERROR, logger="django.request"),
        ):
            response = _dispatch_uncaught(request)

        _assert_fallback(response)
        records = _error_records(caplog)
        assert records
        assert records[-1].exc_info is not None
        assert isinstance(records[-1].exc_info[1], RuntimeError)

    def test_server_error_when_debug_is_enabled_should_keep_djangos_technical_500(
        self,
    ) -> None:
        request = RequestFactory().get(INTERNAL_PATH)

        with override_settings(DEBUG=True, COMPANY_NAME=COMPANY_NAME):
            response = _dispatch_uncaught(request)

        html = response.content.decode()
        assert response.status_code == 500
        assert "No pudimos completar la solicitud" not in html
        assert "RuntimeError" in html
        assert INTERNAL_DETAIL in html


class TestErrorPageDispatch:
    """The root URLconf wires the handlers and Django keeps the codes."""

    def test_root_urlconf_when_loaded_should_wire_the_four_handlers(self) -> None:
        assert root_urls.handler400 == "config.error_pages.bad_request"
        assert root_urls.handler403 == "config.error_pages.permission_denied"
        assert root_urls.handler404 == "config.error_pages.page_not_found"
        assert root_urls.handler500 == "config.error_pages.server_error"

    def test_when_route_is_missing_should_render_the_custom_404(self) -> None:
        with override_settings(DEBUG=False, COMPANY_NAME=COMPANY_NAME):
            response = DjangoTestClient().get("/ruta-que-no-existe/")

        html = response.content.decode()
        assert response.status_code == 404
        assert "No encontramos esta página" in html
        assert "/ruta-que-no-existe/" not in html

    def test_when_permission_is_denied_should_render_the_custom_403(self) -> None:
        http = signed_in_as(cast(User, VendorFactory()))

        with override_settings(DEBUG=False, COMPANY_NAME=COMPANY_NAME):
            response = http.get(reverse("accounts:users_list"))

        html = response.content.decode()
        assert response.status_code == 403
        assert "No tienes acceso a esta página" in html
        assert "No encontramos esta página" not in html

    def test_when_bad_request_is_raised_should_render_the_custom_400(self) -> None:
        request = RequestFactory().get(INTERNAL_PATH)
        with override_settings(DEBUG=False, COMPANY_NAME=COMPANY_NAME):
            response = response_for_exception(
                request,
                BadRequest("malformed multipart body"),
            )

        html = response.content.decode()
        assert response.status_code == 400
        assert "No pudimos procesar la solicitud" in html
        assert "malformed multipart body" not in html

    def test_when_request_body_exceeds_the_limit_should_render_the_custom_400(
        self,
    ) -> None:
        with override_settings(
            DEBUG=False,
            COMPANY_NAME=COMPANY_NAME,
            DATA_UPLOAD_MAX_MEMORY_SIZE=1,
        ):
            response = DjangoTestClient().post(
                reverse("accounts:login"),
                data={"username": "x" * 32},
            )

        html = response.content.decode()
        assert response.status_code == 400
        assert "No pudimos procesar la solicitud" in html
        assert "RequestDataTooBig" not in html

    def test_when_direct_forbidden_is_returned_should_not_be_normalized(self) -> None:
        """The technical-superuser boundary's own 403 body is unchanged."""
        http = signed_in_as(cast(User, AdminFactory()))

        response = http.post(reverse("sales:create"))

        assert response.status_code == 403
        body = response.content.decode()
        assert body == "El Superusuario técnico no opera en la interfaz de negocio."
        assert "No tienes acceso a esta página" not in body

    def test_when_debug_is_enabled_should_keep_djangos_technical_404(self) -> None:
        with override_settings(DEBUG=True, COMPANY_NAME=COMPANY_NAME):
            response = DjangoTestClient().get("/ruta-que-no-existe/")

        html = response.content.decode()
        assert response.status_code == 404
        assert "No encontramos esta página" not in html
        assert "Page not found" in html

    def test_when_debug_is_enabled_should_keep_djangos_technical_400(self) -> None:
        with override_settings(
            DEBUG=True,
            COMPANY_NAME=COMPANY_NAME,
            DATA_UPLOAD_MAX_MEMORY_SIZE=1,
        ):
            response = DjangoTestClient().post(
                reverse("accounts:login"),
                data={"username": "x" * 32},
            )

        html = response.content.decode()
        assert response.status_code == 400
        assert "No pudimos procesar la solicitud" not in html
        assert "RequestDataTooBig" in html

    def test_when_multipart_parser_error_in_debug_should_use_the_custom_400(
        self,
    ) -> None:
        """Django 6.1 routes MultiPartParserError to handler400 even in DEBUG.

        Unlike BadRequest and SuspiciousOperation, this specific path has no
        technical-page branch in the framework. The branded 400 is therefore
        the documented exception, not a missing DEBUG guard of our own.
        """
        request = RequestFactory().post(
            "/login/",
            data=b"not a multipart body",
            content_type="multipart/form-data; boundary=missing",
        )
        with override_settings(DEBUG=True, COMPANY_NAME=COMPANY_NAME):
            response = response_for_exception(
                request,
                MultiPartParserError("malformed multipart body"),
            )

        html = response.content.decode()
        assert response.status_code == 400
        assert "No pudimos procesar la solicitud" in html
        assert "malformed multipart body" not in html


def _render_csrf(*, htmx: bool = False) -> tuple[HttpResponse, str]:
    """Render the CSRF failure view exactly as Django's middleware calls it."""
    headers = {"HX-Request": "true"} if htmx else None
    request = RequestFactory().post(INTERNAL_PATH, headers=headers)
    with override_settings(COMPANY_NAME=COMPANY_NAME):
        response = csrf_failure(request, reason=CSRF_REASON)
    return response, response.content.decode()


class TestCsrfFailurePage:
    """A CSRF rejection answers the approved 403 page, never Django's reason.

    The view shares the standalone document of tickets 06-07 but takes its own
    copy from the approved table: the session or the form expired, not that the
    account lacks permission. Django passes the technical ``reason`` to the
    failure view; it must never reach the page.
    """

    def test_when_rendered_should_show_the_approved_copy(self) -> None:
        response, html = _render_csrf()

        assert response.status_code == 403
        assert response["Content-Type"] == "text/html; charset=utf-8"
        assert f"<title>{CSRF_TITLE} - {escape(COMPANY_NAME)}</title>" in html
        assert html.count("<h1") == 1
        assert f"<h1>{CSRF_TITLE}</h1>" in html
        assert CSRF_BODY in html
        assert "Error 403" in html
        assert "Ir al inicio" in html
        assert html.count("<a ") == 1
        assert 'href="/"' in html

    def test_when_rendered_should_be_the_standalone_accessible_document(
        self,
    ) -> None:
        _, html = _render_csrf()
        lowered = html.lower()

        assert '<html lang="es">' in html
        assert '<meta charset="utf-8">' in html
        assert '<meta name="viewport"' in html
        assert '<meta name="robots" content="noindex">' in html
        assert "min-height: 44px" in html
        assert ":focus-visible" in html
        assert "text-decoration: underline" not in html
        assert "animation" not in lowered
        assert "transition" not in lowered
        for forbidden in (
            "cdn.tailwindcss.com",
            "unpkg.com",
            "cdn.",
            "htmx",
            "alpine",
            "flowbite",
            "tailwind",
            "sidebar",
            "main-content",
            "<script",
            '<link rel="stylesheet"',
            "@import",
            "http://",
            "https://",
        ):
            assert forbidden not in lowered

    def test_when_rendered_should_link_the_stable_site_icons(self) -> None:
        _, html = _render_csrf()

        assert reverse("company:site_icon_current", args=["32"]) in html
        assert reverse("company:site_icon_current", args=["apple"]) in html
        assert reverse("company:favicon_ico") in html
        assert 'rel="icon"' in html
        assert 'rel="apple-touch-icon"' in html
        assert "<img" not in html.lower()

    def test_when_rendered_should_not_reveal_the_reason_or_the_request(
        self,
    ) -> None:
        _, html = _render_csrf()

        for forbidden in (
            CSRF_REASON,
            INTERNAL_PATH,
            INTERNAL_DETAIL,
            "CSRF",
            "csrf",
            "Forbidden",
            "Request aborted",
            "CSRF verification failed",
            "Traceback",
            "Exception",
        ):
            assert forbidden not in html

    def test_when_native_should_not_set_the_htmx_marker(self) -> None:
        response, _ = _render_csrf()

        assert response.status_code == 403
        assert response.headers.get("X-CSRF-Failed") is None

    def test_when_htmx_should_mark_the_failure_for_the_global_layer(self) -> None:
        response, html = _render_csrf(htmx=True)

        assert response.status_code == 403
        assert response["X-CSRF-Failed"] == "1"
        assert CSRF_TITLE in html

    def test_when_rendered_should_not_query_the_database(
        self,
        django_assert_num_queries: Any,
    ) -> None:
        request = RequestFactory().post(INTERNAL_PATH)

        with (
            override_settings(COMPANY_NAME=COMPANY_NAME),
            django_assert_num_queries(0),
        ):
            response = csrf_failure(request, reason=CSRF_REASON)

        assert response.status_code == 403

    def test_when_database_is_unavailable_should_still_render(
        self,
    ) -> None:
        request = RequestFactory().post(INTERNAL_PATH)

        with (
            override_settings(COMPANY_NAME=COMPANY_NAME),
            patch(
                "django.db.backends.base.base.BaseDatabaseWrapper.cursor",
                side_effect=DatabaseError("database is unavailable"),
            ),
        ):
            response = csrf_failure(request, reason=CSRF_REASON)

        html = response.content.decode()
        assert response.status_code == 403
        assert CSRF_TITLE in html
        assert CSRF_BODY in html
        assert escape(COMPANY_NAME) in html
        assert reverse("company:site_icon_current", args=["32"]) in html

    def test_when_debug_is_enabled_should_keep_the_branded_page(self) -> None:
        request = RequestFactory().post(INTERNAL_PATH)

        with override_settings(DEBUG=True, COMPANY_NAME=COMPANY_NAME):
            response = csrf_failure(request, reason=CSRF_REASON)

        html = response.content.decode()
        assert response.status_code == 403
        assert CSRF_TITLE in html
        assert CSRF_REASON not in html


class TestCsrfFailureDispatch:
    """The configured failure view answers a real rejected POST with 403."""

    def test_settings_when_loaded_should_wire_the_custom_failure_view(self) -> None:
        assert settings.CSRF_FAILURE_VIEW == "config.error_pages.csrf_failure"

    def test_when_native_post_has_no_token_should_render_the_custom_403(
        self,
    ) -> None:
        http = DjangoTestClient(enforce_csrf_checks=True)

        with override_settings(DEBUG=False, COMPANY_NAME=COMPANY_NAME):
            response = http.post(
                reverse("accounts:login"),
                data={"username": "vendedor@example.com", "password": "secreto"},
            )

        html = response.content.decode()
        assert response.status_code == 403
        assert CSRF_TITLE in html
        assert CSRF_BODY in html
        assert "No tienes acceso a esta página" not in html
        assert "No pudimos procesar la solicitud" not in html
        assert CSRF_REASON not in html
        assert "Forbidden" not in html
        assert response.headers.get("X-CSRF-Failed") is None

    def test_when_htmx_post_has_no_token_should_answer_403_with_the_marker(
        self,
    ) -> None:
        http = DjangoTestClient(enforce_csrf_checks=True)

        with override_settings(DEBUG=False, COMPANY_NAME=COMPANY_NAME):
            response = http.post(
                reverse("accounts:login"),
                data={"username": "vendedor@example.com", "password": "secreto"},
                headers={"HX-Request": "true"},
            )

        html = response.content.decode()
        assert response.status_code == 403
        assert response["X-CSRF-Failed"] == "1"
        assert CSRF_TITLE in html
        assert CSRF_REASON not in html
