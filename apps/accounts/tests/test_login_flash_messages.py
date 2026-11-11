"""UIX-059: the login flash banner must not outlive the attempt that made it.

The login page is standalone (outside the Application Shell), so its message
rendering is its own contract. There is no browser in this suite: what is
pinned here is the server-rendered lifecycle handed to Alpine - which banners
expire on their own, which wait for the user, and the input/manual dismissal
paths - plus the transition that keeps the form from jumping.
"""

import pytest
from django.test import Client
from django.urls import reverse

from apps.accounts.tests.factories import VendorFactory

LOGIN_URL = reverse("accounts:login")
SUCCESS_MESSAGE = "Sesión cerrada correctamente."
ERROR_MESSAGE = "Correo o contraseña incorrectos."


def _login_page_after_logout() -> str:
    """Return the login page carrying the sign-out success banner."""
    user = VendorFactory()
    http = Client()
    assert http.login(email=user.email, password="password123")
    response = http.post(reverse("accounts:logout"))
    assert response.status_code == 302
    return http.get(LOGIN_URL).content.decode()


def _login_page_after_failed_attempt() -> str:
    """Return the login page carrying the generic authentication error."""
    user = VendorFactory()
    http = Client()
    response = http.post(
        LOGIN_URL, {"username": user.email, "password": "wrong-password"}
    )
    assert response.status_code == 302
    return http.get(LOGIN_URL).content.decode()


@pytest.mark.django_db
class TestLoginFlashMessageLifecycle:
    """The banner is dismissible and its lifetime depends on its severity."""

    def test_success_banner_should_expire_on_its_own(self) -> None:
        html = _login_page_after_logout()

        assert SUCCESS_MESSAGE in html
        assert 'data-flash-tone="success"' in html
        assert "loginFlashMessage({ autoDismissMs: 5500 })" in html

    def test_error_banner_should_wait_for_the_user(self) -> None:
        html = _login_page_after_failed_attempt()

        assert ERROR_MESSAGE in html
        assert 'data-flash-tone="error"' in html
        assert "loginFlashMessage({ autoDismissMs: 0 })" in html

    def test_first_input_in_either_field_should_dismiss_the_banner(self) -> None:
        """``input`` is the trigger on purpose: ``focus`` would race autofocus."""
        for html in (_login_page_after_logout(), _login_page_after_failed_attempt()):
            assert '@input.document="dismiss()"' in html
            assert '@focus.document="dismiss()"' not in html

    def test_banner_should_offer_a_manual_close_control(self) -> None:
        for html in (_login_page_after_logout(), _login_page_after_failed_attempt()):
            assert 'aria-label="Descartar mensaje"' in html
            assert '@click="dismiss()"' in html
            assert "&times;" in html

    def test_dismissal_should_animate_before_the_node_is_removed(self) -> None:
        html = _login_page_after_logout()

        assert "transition-all duration-200 ease-out" in html
        assert "dismissing ? 'max-h-0 opacity-0' : 'max-h-40 opacity-100'" in html
        assert "window.setTimeout(() => { this.visible = false; }, 200)" in html

    def test_auto_dismiss_should_pause_while_the_banner_is_read(self) -> None:
        html = _login_page_after_logout()

        assert '@mouseenter="pause()"' in html
        assert '@mouseleave="resume()"' in html
        assert '@focusin="pause()"' in html
        assert '@focusout="resume()"' in html

    def test_errors_should_be_announced_as_alerts_and_success_as_status(self) -> None:
        error_html = _login_page_after_failed_attempt()
        success_html = _login_page_after_logout()

        assert 'role="alert"' in error_html
        assert 'role="status"' not in error_html
        assert 'role="status"' in success_html
        assert 'role="alert"' not in success_html

    def test_login_page_without_a_message_should_not_render_a_banner(self) -> None:
        html = Client().get(LOGIN_URL).content.decode()

        assert 'id="login-messages"' not in html
        assert "loginFlashMessage" not in html
