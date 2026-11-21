"""Regression tests for BUG-032: one password visibility control on mobile.

Browsers can paint their own reveal and autofill adornments inside a password
input. On mobile WebKit/Blink and Edge that native eye appeared next to the
shared component's toggle, leaving two controls in the same right-hand cell.
The fix has two halves, both pinned here: a stylesheet shared by every screen
that renders the component, and a toggle that meets the 44x44 px touch target
with enough input padding to keep long passwords clear of it.

There is no browser in this suite, so the assertions are on server-rendered
markup and CSS. The behavior itself belongs to the browser.
"""

from typing import cast

import pytest
from django.template.loader import render_to_string
from django.test import Client, RequestFactory
from django.urls import reverse

from apps.accounts.models import User
from apps.accounts.tests.factories import VendorFactory
from tests.markup import page_head
from tests.sessions import signed_in_as

#: Every standalone authentication page rendered here reads the CompanyLogo
#: singleton through ``company_identity()`` (ADR 0019), so the render needs the
#: database.
pytestmark = pytest.mark.django_db

#: Every native adornment a browser is known to paint in the right-hand cell
#: of a password input: Edge/IE's reveal eye and clear button, plus the
#: Chromium/WebKit autofill, contacts, Caps Lock and decoration container.
NATIVE_PASSWORD_ADORNMENTS = (
    'input[type="password"]::-ms-reveal',
    'input[type="password"]::-ms-clear',
    'input[type="password"]::-webkit-credentials-auto-fill-button',
    'input[type="password"]::-webkit-contacts-auto-fill-button',
    'input[type="password"]::-webkit-caps-lock-indicator',
    'input[type="password"]::-webkit-textfield-decoration-container',
)


def _assert_native_suppression(head: str) -> None:
    """Assert the head hides every known native adornment."""
    for selector in NATIVE_PASSWORD_ADORNMENTS:
        assert selector in head
    assert "display: none !important;" in head


def _opening_tag(html: str, marker: str) -> str:
    """Return the complete opening tag that starts at ``marker``."""
    start = html.index(marker)
    end = html.index(">", start) + 1
    return html[start:end]


class TestNativePasswordControlSuppression:
    """The custom toggle must be the only visibility control on the field."""

    def test_stylesheet_should_hide_every_known_native_adornment(self) -> None:
        html = render_to_string("components/password_field_styles.html")

        _assert_native_suppression(html)

    def test_stylesheet_should_hide_x_cloak_until_alpine_boots(self) -> None:
        """UIX-121: the standalone pages do not include the shell's rule.

        Without it the hidden eye and the Caps Lock hint paint for one frame
        before Alpine initializes, which is the visible flash the reset screen
        is meant to avoid.
        """
        html = render_to_string("components/password_field_styles.html")

        assert "[x-cloak]" in html
        assert "display: none !important;" in html

    def test_stylesheet_should_make_the_focus_ring_red_while_invalid(self) -> None:
        """UIX-122: the error state owns one halo, never red plus blue."""
        html = render_to_string("components/password_field_styles.html")

        assert '[data-password-field]:has(input[aria-invalid="true"])' in html
        assert "--tw-ring-color: rgb(239 68 68 / 0.25);" in html

    def test_login_page_should_ship_the_suppression_in_head(self) -> None:
        html = Client().get(reverse("accounts:login")).content.decode()

        _assert_native_suppression(page_head(html))

    def test_password_reset_confirm_should_ship_the_suppression_in_head(
        self,
    ) -> None:
        html = render_to_string(
            "accounts/password_reset_confirm.html",
            {"validlink": False},
            request=RequestFactory().get("/"),
        )

        _assert_native_suppression(page_head(html))

    @pytest.mark.django_db
    def test_my_profile_should_ship_the_suppression_in_head(self) -> None:
        user = cast(User, VendorFactory())

        response = signed_in_as(user).get(reverse("accounts:my_profile"))

        _assert_native_suppression(page_head(response.content.decode()))


class TestPasswordToggleTouchTarget:
    """The field is operated on phones; its toggle must be usable with a thumb."""

    def _render(self) -> str:
        return render_to_string(
            "components/password_field.html",
            request=RequestFactory().get("/"),
        )

    def test_toggle_should_be_a_44_by_44_touch_target(self) -> None:
        html = self._render()

        assert "h-11 w-11" in html
        assert "top-1/2" in html
        assert "-translate-y-1/2" in html

    def test_input_should_reserve_room_for_the_toggle(self) -> None:
        """Long passwords must never run under the fixed-width toggle."""
        html = self._render()

        assert "min-h-[44px]" in html
        assert "pr-12" in html


class TestPasswordFieldFocusRing:
    """UIX-056: the eye must never paint a detached focus box of its own."""

    def _render(self) -> str:
        return render_to_string(
            "components/password_field.html",
            request=RequestFactory().get("/"),
        )

    def test_wrapper_should_own_the_focus_ring(self) -> None:
        """Focusing the input or the toggle lights the entire field."""
        html = self._render()

        wrapper = _opening_tag(html, '<div class="relative')
        assert "rounded-md" in wrapper
        assert "focus-within:ring-2" in wrapper
        assert "focus-within:ring-blue-500" in wrapper
        assert "data-password-field" in wrapper

    def test_input_should_not_draw_a_second_ring(self) -> None:
        """The input keeps the wrapper's ring as its only focus outline."""
        html = self._render()

        input_tag = _opening_tag(html, '<input type="password"')
        assert "block w-full" in input_tag
        assert "focus:outline-none" in input_tag
        assert "focus:ring-2" not in input_tag

    def test_toggle_should_not_draw_its_own_focus_ring(self) -> None:
        html = self._render()

        toggle = _opening_tag(html, '<button type="button"')
        assert "focus:outline-none" in toggle
        assert "focus:ring-0" in toggle
        assert "focus:border-transparent" in toggle
        assert "focus:ring-2" not in toggle
