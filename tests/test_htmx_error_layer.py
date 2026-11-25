"""ADR 0022: the minimal global HTMX error layer and its one notice.

No JavaScript harness is added to the suite, so this module pins the shipped
markup and the listener/category contract at the same seam as the other
standards suites: the component is read as a source and rendered through the
Application Shell, and the assertions name the behavior each branch owns.

The browser checklist covers the live behavior: a page-level 404/500, a
fragment 4xx/5xx, a network failure, a CSRF rejection, the notice inside the
open confirmation dialog and the safe reload.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import cast

import pytest
from django.conf import settings

from apps.accounts.models import User
from apps.accounts.tests.factories import VendorFactory
from tests.markup import opening_tags_with_attribute, page_body
from tests.sessions import dashboard_response

pytestmark = pytest.mark.django_db

COMPONENT_PATH = (
    Path(settings.BASE_DIR) / "templates" / "components" / "htmx_error_layer.html"
)


def _component() -> str:
    """Return the shipped error-layer component source."""
    return COMPONENT_PATH.read_text(encoding="utf-8")


def _shell_markup() -> str:
    """Render a full Application Shell page so inclusion is proven over HTTP."""
    return dashboard_response(cast(User, VendorFactory())).content.decode()


class TestShellWiring:
    """One host and one notice, mounted outside the swapped region."""

    def test_shell_when_rendered_should_include_one_notice_outside_main_content(
        self,
    ) -> None:
        markup = _shell_markup()

        assert len(opening_tags_with_attribute(markup, "data-htmx-error-host")) == 1
        assert len(opening_tags_with_attribute(markup, "data-htmx-error-notice")) == 1
        assert "data-htmx-error-notice" not in page_body(markup)
        assert markup.index("data-htmx-error-host") > markup.index("</main>")

    def test_notice_when_rendered_should_be_an_alert_with_two_real_buttons(
        self,
    ) -> None:
        markup = _shell_markup()
        notice = opening_tags_with_attribute(markup, "data-htmx-error-notice")[0]

        assert 'role="alert"' in notice
        assert 'aria-live="assertive"' in notice
        assert re.search(r"\shidden(?:\s|>)", notice)
        assert len(opening_tags_with_attribute(markup, "data-htmx-error-reload")) == 1
        assert len(opening_tags_with_attribute(markup, "data-htmx-error-dismiss")) == 1

        for label, marker in (
            ("Recargar", "data-htmx-error-reload"),
            ("Cerrar", "data-htmx-error-dismiss"),
        ):
            control = opening_tags_with_attribute(markup, marker)[0]
            assert 'type="button"' in control
            assert "min-h-11" in control
            assert "focus-visible:outline" in control
            assert f">{label}</button>" in markup


class TestGlobalListeners:
    """The layer listens to the three HTMX outcomes without touching config."""

    def test_component_when_rendered_should_listen_to_response_send_and_after_events(
        self,
    ) -> None:
        source = _component()

        assert "document.body.addEventListener('htmx:responseError'" in source
        assert "document.body.addEventListener('htmx:sendError'" in source
        assert "document.body.addEventListener('htmx:timeout'" in source
        assert "document.body.addEventListener('htmx:afterRequest'" in source

    def test_page_navigation_when_get_should_use_the_response_url(self) -> None:
        source = _component()

        assert "var requestTarget = config.target || detail.target;" in source
        assert "requestTarget.id !== 'main-content'" in source
        assert "String(config.verb || '').toLowerCase() !== 'get'" in source
        assert "closestAttribute(source, 'hx-select') !== 'unset'" in source
        assert "closestAttribute(source, 'hx-swap') !== 'none'" in source
        assert "window.location.assign(xhr.responseURL);" in source

    def test_fragment_4xx_when_received_should_not_show_a_global_notice(self) -> None:
        source = _component()

        # The only HTTP notice branch is the server failure; a 4xx fragment
        # falls through to its flow's own feedback.
        assert "if (xhr.status >= 500)" in source
        assert "if (xhr.status >= 400)" not in source

    def test_fragment_5xx_when_received_should_show_the_http_notice(self) -> None:
        source = _component()

        assert "showNotice(MESSAGES.http, false);" in source
        assert "No se pudo completar la acción. Inténtalo de nuevo." in source

    def test_network_error_when_received_should_show_the_network_notice(self) -> None:
        source = _component()

        assert "showNotice(MESSAGES.network, true);" in source
        assert "Sin conexión. Revisa tu red e inténtalo de nuevo." in source

    def test_csrf_marker_when_received_should_reload_without_a_config_override(
        self,
    ) -> None:
        source = _component()

        assert "getResponseHeader('X-CSRF-Failed') === '1'" in source
        assert "window.location.reload();" in source
        assert "htmx.config.responseHandling =" not in source
        assert "responseHandling:" not in source


class TestOneNotice:
    """One reused notice, mounted in the dialog panel while it is open."""

    def test_notice_when_shown_should_be_one_reused_element_not_a_stack(self) -> None:
        markup = _shell_markup()
        source = _component()

        assert len(opening_tags_with_attribute(markup, "data-htmx-error-notice")) == 1
        assert "messageNode.textContent = message;" in source
        assert "notice.hidden = false;" in source
        assert "notice.hidden = true;" in source

    def test_dialog_when_open_should_host_the_notice_in_its_panel(self) -> None:
        source = _component()

        assert "document.querySelector('[data-confirm-modal]')" in source
        assert """modal.querySelector('[role="dialog"]')""" in source
        assert "target.appendChild(notice);" in source
        assert "new window.MutationObserver(mountNotice)" in source

    def test_success_when_received_should_hide_only_the_network_notice(self) -> None:
        source = _component()

        assert "if (detail.successful && noticeIsNetwork)" in source
        assert "noticeIsNetwork = isNetwork;" in source

    def test_dismiss_when_clicked_should_hide_the_notice(self) -> None:
        source = _component()

        assert "dismissButton.addEventListener('click', hideNotice);" in source
        assert "reloadButton.addEventListener('click', reloadPage);" in source


class TestLoadingBar:
    """The existing bar is reused; no second indicator is introduced."""

    def test_shell_when_rendered_should_keep_the_single_existing_loading_bar(
        self,
    ) -> None:
        markup = _shell_markup()

        assert markup.count('id="loading-bar"') == 1
        # Slice the bar's own opening tag: the two event names are the
        # contract, not the exact formatting of its x-init expression.
        bar_start = markup.index('id="loading-bar"')
        bar = markup[bar_start : markup.index(":style=", bar_start)]
        assert "htmx:beforeRequest" in bar
        assert "htmx:afterRequest" in bar
