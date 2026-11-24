"""UIX-125: the profile keeps its scroll position across form submissions.

The password and identity cards share one long page. The contract is split
between the two forms and one page script:

* both forms opt out of htmx's boosted ``show:top`` scroll and identify
  themselves as profile forms;
* the script stores ``profile_scroll_y`` when a profile request is really
  sent, restores it instantly on ``DOMContentLoaded`` / ``htmx:afterSwap``
  and removes the key in the same act;
* a response or transport error clears the key so a failed request cannot
  move a later visit.

There is no JavaScript harness in this suite. These are markup and explicit
script-contract assertions, the same seam used by the other browser-behavior
tests in the project.
"""

from __future__ import annotations

import re
from typing import cast

import pytest
from django.urls import reverse

from apps.accounts.models import User
from apps.accounts.tests.factories import VendorFactory
from tests.sessions import screen_markup, signed_in_as

pytestmark = pytest.mark.django_db

PROFILE_URL = reverse("accounts:my_profile")


def _profile_markup(user: User) -> str:
    return screen_markup(signed_in_as(user).get(PROFILE_URL))


def _attribute_count(markup: str, tag: str, attribute: str) -> int:
    """Count opening ``tag`` elements that carry ``attribute``.

    The page script also mentions the selector strings, so a bare substring
    count would count the script itself. Only real elements are pinned.
    """
    return len(
        re.findall(
            rf"<{tag}\b[^>]*\b{attribute}\b",
            markup,
            re.DOTALL,
        )
    )


class TestProfileScrollMarkup:
    """Both cards opt out of htmx's top scroll and carry the profile marker."""

    def test_get_should_mark_the_profile_page_once(self) -> None:
        user = cast(User, VendorFactory())

        markup = _profile_markup(user)

        assert _attribute_count(markup, "div", "data-profile-page") == 1

    def test_both_forms_should_disable_the_boosted_top_scroll(self) -> None:
        user = cast(User, VendorFactory())

        markup = _profile_markup(user)

        assert _attribute_count(markup, "form", "data-profile-form") == 2
        assert _attribute_count(markup, "form", "hx-swap") == 2
        assert markup.count('hx-swap="outerHTML show:none"') == 2

    def test_both_forms_should_keep_their_post_and_autocomplete_contract(self) -> None:
        user = cast(User, VendorFactory())

        markup = _profile_markup(user)

        assert markup.count('method="post"') >= 2
        assert 'autocomplete="current-password"' in markup
        assert markup.count('autocomplete="new-password"') == 2


class TestProfileScrollScript:
    """The page script owns save, restore, cleanup and the error paths."""

    def test_script_should_store_the_current_scroll_before_the_request(self) -> None:
        user = cast(User, VendorFactory())

        markup = _profile_markup(user)

        assert "var STORAGE_KEY = 'profile_scroll_y';" in markup
        assert "window.sessionStorage.setItem(STORAGE_KEY, String(value));" in markup
        assert "document.addEventListener('htmx:beforeRequest'" in markup
        assert "savePosition();" in markup
        assert "!window.htmx && isProfileForm(event.target)" in markup

    def test_script_should_restore_instantly_and_consume_the_key(self) -> None:
        user = cast(User, VendorFactory())

        markup = _profile_markup(user)

        assert "window.scrollTo({ top: top, left: 0, behavior: 'instant' });" in markup
        settle_start = markup.index("function settlePosition()")
        settle_end = markup.index("function isProfileForm", settle_start)
        settle_body = markup[settle_start:settle_end]
        assert settle_body.index("clearStoredPosition();") < settle_body.index(
            "if (hasValidationError())"
        )
        assert "window.sessionStorage.removeItem(STORAGE_KEY);" in markup

    def test_script_should_restore_on_error_and_go_to_the_banner_on_success(
        self,
    ) -> None:
        """UIX-127: error keeps the section; success shows the confirmation."""
        user = cast(User, VendorFactory())

        script = _profile_markup(user)

        assert "function hasValidationError()" in script
        assert 'input[aria-invalid="true"]' in script
        assert "[data-field-error]:not([hidden])" in script
        assert "function hasFeedbackBanner()" in script
        assert "document.querySelector('[data-messages]')" in script
        assert "if (hasValidationError())" in script
        assert "scrollToPosition(top);" in script
        assert "if (hasFeedbackBanner())" in script
        assert "scrollToPosition(0);" in script
        # The error branch is checked before the banner branch.
        assert script.index("if (hasValidationError())") < script.index(
            "if (hasFeedbackBanner())"
        )

    def test_script_should_restore_on_full_load_and_after_an_htmx_swap(self) -> None:
        user = cast(User, VendorFactory())

        markup = _profile_markup(user)

        assert "document.addEventListener('DOMContentLoaded', settlePage" in markup
        assert "document.addEventListener('htmx:afterSwap'" in markup
        assert "function settlePage()" in markup
        assert "document.querySelector(PROFILE_SELECTOR)" in markup

    def test_script_should_clear_a_stale_key_on_errors_or_other_pages(self) -> None:
        user = cast(User, VendorFactory())

        markup = _profile_markup(user)

        assert "document.addEventListener('htmx:responseError'" in markup
        assert "document.addEventListener('htmx:sendError'" in markup
        # settlePage clears the key when the profile marker is absent, so a
        # later unrelated visit cannot inherit the position.
        settle_start = markup.index("function settlePage()")
        settle_end = markup.index("function install()", settle_start)
        assert "clearStoredPosition();" in markup[settle_start:settle_end]

    def test_script_should_be_a_singleton(self) -> None:
        user = cast(User, VendorFactory())

        markup = _profile_markup(user)

        assert "if (!window.SnacksalesProfileScroll)" in markup
        assert "window.SnacksalesProfileScroll = {" in markup
        assert "install();" in markup

    def test_other_screens_should_not_ship_the_profile_scroll_contract(self) -> None:
        user = cast(User, VendorFactory())

        markup = screen_markup(signed_in_as(user).get(reverse("accounts:dashboard")))

        assert "profile_scroll_y" not in markup
        assert "data-profile-page" not in markup
