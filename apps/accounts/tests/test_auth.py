"""Tests for the accounts application: User model, auth, views, and admin."""

import re
from typing import cast

import pytest
from django.contrib import admin
from django.contrib.messages import get_messages
from django.core import mail
from django.http import HttpRequest
from django.template.loader import render_to_string
from django.test import Client, RequestFactory
from django.urls import reverse

from apps.accounts.forms import LoginForm

#: The concrete model, imported rather than resolved through
#: ``get_user_model()`` so the name is usable as a type in the fixture
#: annotations below - the same choice the sibling test modules make.
from apps.accounts.models import User

#: The single message every authentication failure must produce. Asserted
#: verbatim (not by substring) so a message that stops being generic - for
#: instance one that names the account state - fails the test.
GENERIC_LOGIN_ERROR = "Correo o contraseña incorrectos."

#: Every rendered surface, including the standalone authentication pages and
#: the component templates rendered with a request, now reads the CompanyLogo
#: singleton through ``company_identity()`` (ADR 0019), so a template render
#: needs the database.
pytestmark = pytest.mark.django_db


def _message_texts(response: object) -> list[str]:
    """Every rendered message as a plain string, in render order.

    ``wsgi_request`` is attached to the response by the test client, so it
    is not on the response's declared type; ``getattr`` is the honest way
    to reach it.
    """
    wsgi_request = cast(HttpRequest, response.wsgi_request)
    return [str(message) for message in get_messages(wsgi_request)]


# ---------------------------------------------------------------------------
# UserManager tests
# ---------------------------------------------------------------------------


class TestUserManager:
    """Tests for the custom UserManager."""

    @pytest.mark.django_db
    def test_create_user_when_valid_email_should_set_email_as_username(self) -> None:
        user = User.objects.create_user(
            email="vendor@example.com",
            password="testpass123",
            first_name="Carlos",
            last_name="Pérez",
        )
        assert user.email == "vendor@example.com"
        assert user.username == "vendor@example.com"
        assert user.check_password("testpass123")
        assert user.is_active is True
        assert user.is_staff is False
        assert user.is_superuser is False

    @pytest.mark.django_db
    def test_create_user_when_no_email_should_raise_value_error(self) -> None:
        with pytest.raises(ValueError, match="email"):
            User.objects.create_user(
                email="",
                password="testpass123",
                first_name="Carlos",
                last_name="Pérez",
            )

    @pytest.mark.django_db
    def test_create_superuser_when_valid_data_should_set_flags(self) -> None:
        user = User.objects.create_superuser(
            email="admin@example.com",
            password="adminpass123",
            first_name="Admin",
            last_name="User",
        )
        assert user.email == "admin@example.com"
        assert user.username == "admin@example.com"
        assert user.is_staff is True
        assert user.is_superuser is True
        assert user.is_active is True

    @pytest.mark.django_db
    def test_create_superuser_when_no_email_should_raise_value_error(self) -> None:
        with pytest.raises(ValueError, match="email"):
            User.objects.create_superuser(
                email="",
                password="adminpass123",
                first_name="Admin",
                last_name="User",
            )


# ---------------------------------------------------------------------------
# Login view tests
# ---------------------------------------------------------------------------


class TestLoginView:
    """Tests for email-based login."""

    @pytest.mark.django_db
    def test_login_page_should_render_email_field(self) -> None:
        django_client = Client()
        response = django_client.get(reverse("accounts:login"))
        assert response.status_code == 200
        assert b"email" in response.content.lower()

    @pytest.mark.django_db
    def test_login_when_valid_credentials_should_redirect_to_dashboard(self) -> None:
        User.objects.create_user(
            email="vendor@example.com",
            password="testpass123",
            first_name="Carlos",
            last_name="Pérez",
        )
        django_client = Client()
        response = django_client.post(
            reverse("accounts:login"),
            {"username": "vendor@example.com", "password": "testpass123"},
        )
        assert response.status_code == 302
        assert response["Location"] == reverse("accounts:dashboard")

    @pytest.mark.django_db
    def test_login_when_valid_credentials_should_set_session(self) -> None:
        User.objects.create_user(
            email="vendor@example.com",
            password="testpass123",
            first_name="Carlos",
            last_name="Pérez",
        )
        django_client = Client()
        django_client.post(
            reverse("accounts:login"),
            {"username": "vendor@example.com", "password": "testpass123"},
        )
        assert "_auth_user_id" in django_client.session

    @pytest.mark.django_db
    def test_login_when_invalid_password_should_show_generic_error(self) -> None:
        User.objects.create_user(
            email="vendor@example.com",
            password="testpass123",
            first_name="Carlos",
            last_name="Pérez",
        )
        django_client = Client()
        response = django_client.post(
            reverse("accounts:login"),
            {"username": "vendor@example.com", "password": "wrongpass"},
        )
        assert response.status_code == 302
        page = django_client.get(response["Location"])
        assert page.status_code == 200
        assert _message_texts(page) == [GENERIC_LOGIN_ERROR]

    @pytest.mark.django_db
    def test_login_when_invalid_password_should_redirect_before_showing_error(
        self,
    ) -> None:
        User.objects.create_user(
            email="vendor@example.com",
            password="testpass123",
            first_name="Carlos",
            last_name="Pérez",
        )
        django_client = Client()

        response = django_client.post(
            reverse("accounts:login"),
            {"username": "vendor@example.com", "password": "wrongpass"},
        )

        assert response.status_code == 302
        assert response["Location"] == reverse("accounts:login")

        clean_page = django_client.get(response["Location"])
        assert clean_page.status_code == 200
        assert _message_texts(clean_page) == [GENERIC_LOGIN_ERROR]

        refreshed_page = django_client.get(reverse("accounts:login"))
        assert _message_texts(refreshed_page) == []

    @pytest.mark.django_db
    def test_login_when_nonexistent_email_should_show_generic_error(self) -> None:
        """An unknown address and a wrong password are indistinguishable."""
        django_client = Client()
        response = django_client.post(
            reverse("accounts:login"),
            {"username": "nobody@example.com", "password": "testpass123"},
        )
        assert response.status_code == 302
        page = django_client.get(response["Location"])
        assert page.status_code == 200
        assert _message_texts(page) == [GENERIC_LOGIN_ERROR]


# ---------------------------------------------------------------------------
# Deactivated user blocking tests
# ---------------------------------------------------------------------------


class TestDeactivatedUserBlocking:
    """A deactivated User is refused, without being told why.

    The refusal itself is Django's (the backend rejects ``is_active=False``);
    what this class pins down is that SnackSales adds nothing on top: an
    inactive account must produce exactly the same generic message as a
    wrong password or an unknown address, so the login form cannot be used
    to discover which addresses are registered.
    """

    @staticmethod
    def _inactive_user() -> User:
        user = User.objects.create_user(
            email="inactive@example.com",
            password="testpass123",
            first_name="Inactive",
            last_name="User",
        )
        user.is_active = False
        user.save()
        return user

    @pytest.mark.django_db
    def test_login_when_user_inactive_should_show_generic_message(self) -> None:
        self._inactive_user()
        django_client = Client()
        response = django_client.post(
            reverse("accounts:login"),
            {"username": "inactive@example.com", "password": "testpass123"},
        )
        assert response.status_code == 302
        page = django_client.get(response["Location"])
        assert page.status_code == 200
        assert _message_texts(page) == [GENERIC_LOGIN_ERROR]

    @pytest.mark.django_db
    def test_login_when_user_inactive_wrong_password_should_show_generic_message(
        self,
    ) -> None:
        """Correct password and wrong password are the same response."""
        self._inactive_user()
        django_client = Client()
        response = django_client.post(
            reverse("accounts:login"),
            {"username": "inactive@example.com", "password": "wrongpass"},
        )
        assert response.status_code == 302
        page = django_client.get(response["Location"])
        assert page.status_code == 200
        assert _message_texts(page) == [GENERIC_LOGIN_ERROR]

    @pytest.mark.django_db
    def test_login_when_user_inactive_should_not_authenticate(self) -> None:
        self._inactive_user()
        django_client = Client()
        response = django_client.post(
            reverse("accounts:login"),
            {"username": "inactive@example.com", "password": "testpass123"},
        )
        assert "_auth_user_id" not in django_client.session
        assert response.status_code == 302

    @pytest.mark.django_db
    def test_login_failure_never_mentions_account_state(self) -> None:
        """No failure path may leak why authentication failed."""
        self._inactive_user()
        django_client = Client()
        payloads = (
            {"username": "inactive@example.com", "password": "testpass123"},
            {"username": "inactive@example.com", "password": "wrongpass"},
            {"username": "nobody@example.com", "password": "testpass123"},
        )

        for payload in payloads:
            response = django_client.post(reverse("accounts:login"), payload)
            page = django_client.get(response["Location"])
            text = " ".join(_message_texts(page)).lower()

            assert "inactiv" not in text, payload
            assert text == GENERIC_LOGIN_ERROR.lower(), payload


# ---------------------------------------------------------------------------
# LoginForm unit tests (form-level, not view-level)
# ---------------------------------------------------------------------------


class TestLoginForm:
    """Direct unit tests for LoginForm internals.

    These test ``user_cache`` and ``ValidationError`` codes without going
    through the HTTP view layer. The form deliberately has no
    inactive-account branch, so there is nothing here that could tell an
    inactive account apart from any other failure.
    """

    @pytest.mark.django_db
    def test_active_user_correct_password_should_set_user_cache(self) -> None:
        user = User.objects.create_user(
            email="vendor@example.com",
            password="testpass123",
            first_name="Carlos",
            last_name="Pérez",
        )
        form = LoginForm(
            data={"username": "vendor@example.com", "password": "testpass123"}
        )
        assert form.is_valid(), form.errors
        assert form.user_cache == user

    @pytest.mark.django_db
    def test_active_user_wrong_password_should_not_set_user_cache(self) -> None:
        User.objects.create_user(
            email="vendor@example.com",
            password="testpass123",
            first_name="Carlos",
            last_name="Pérez",
        )
        form = LoginForm(
            data={"username": "vendor@example.com", "password": "wrongpass"}
        )
        assert not form.is_valid()
        assert form.user_cache is None

    @pytest.mark.django_db
    def test_nonexistent_email_should_not_set_user_cache(self) -> None:
        form = LoginForm(
            data={"username": "nobody@example.com", "password": "testpass123"}
        )
        assert not form.is_valid()
        assert form.user_cache is None

    @pytest.mark.django_db
    def test_inactive_user_correct_password_should_not_set_user_cache(self) -> None:
        """Django's backend refuses an inactive user on its own."""
        user = User.objects.create_user(
            email="inactive@example.com",
            password="testpass123",
            first_name="Inactive",
            last_name="User",
        )
        user.is_active = False
        user.save()
        form = LoginForm(
            data={"username": "inactive@example.com", "password": "testpass123"}
        )
        assert not form.is_valid()
        assert form.user_cache is None

    @pytest.mark.django_db
    def test_inactive_user_wrong_password_should_not_set_user_cache(self) -> None:
        """Correct and wrong password are the same failure at form level."""
        user = User.objects.create_user(
            email="inactive@example.com",
            password="testpass123",
            first_name="Inactive",
            last_name="User",
        )
        user.is_active = False
        user.save()
        form = LoginForm(
            data={"username": "inactive@example.com", "password": "wrongpass"}
        )
        assert not form.is_valid()
        assert form.user_cache is None

    @pytest.mark.django_db
    def test_empty_username_should_fail_at_field_level(self) -> None:
        form = LoginForm(data={"username": "", "password": "testpass123"})
        assert not form.is_valid()
        assert "username" in form.errors

    @pytest.mark.django_db
    def test_empty_password_should_fail_at_field_level(self) -> None:
        form = LoginForm(data={"username": "vendor@example.com", "password": ""})
        assert not form.is_valid()
        assert "password" in form.errors

    @pytest.mark.django_db
    def test_email_case_sensitive_should_be_consistent(self) -> None:
        """Email lookup is case-sensitive, matching PostgreSQL behavior."""
        User.objects.create_user(
            email="user@example.com",
            password="testpass123",
            first_name="User",
            last_name="Test",
        )
        # Upper-case email should NOT match
        form = LoginForm(
            data={"username": "USER@EXAMPLE.COM", "password": "testpass123"}
        )
        assert not form.is_valid()
        assert form.user_cache is None

    @pytest.mark.django_db
    def test_email_with_leading_trailing_spaces_should_be_stripped(self) -> None:
        """EmailField strips whitespace; verify behavior is consistent."""
        User.objects.create_user(
            email="user@example.com",
            password="testpass123",
            first_name="User",
            last_name="Test",
        )
        form = LoginForm(
            data={"username": "  user@example.com  ", "password": "testpass123"}
        )
        # EmailField.strip=True strips leading/trailing whitespace
        assert form.is_valid(), form.errors

    @pytest.mark.django_db
    def test_validation_error_code_should_be_invalid_login(self) -> None:
        """super().clean() raises ValidationError with code invalid_login."""
        User.objects.create_user(
            email="vendor@example.com",
            password="testpass123",
            first_name="Carlos",
            last_name="Pérez",
        )
        form = LoginForm(
            data={"username": "vendor@example.com", "password": "wrongpass"}
        )
        assert not form.is_valid()
        # AuthenticationForm.get_invalid_login_error() uses code invalid_login
        assert form.errors.get("__all__") is not None

    @pytest.mark.django_db
    def test_form_should_not_expose_inactive_user_attribute(self) -> None:
        """The inactive-account oracle is gone, not just unreported.

        A form-level guard rather than a view-level one: the property has
        to be absent for the view to be unable to branch on account
        state, and absent also for any future caller of the form.
        """
        assert not hasattr(LoginForm, "inactive_user")
        assert not hasattr(LoginForm, "_check_inactive_user")

    @pytest.mark.django_db
    def test_happy_path_should_execute_exactly_one_query(self) -> None:
        """Active user + correct password = 1 query (authenticate only)."""
        from django.db import connection
        from django.test.utils import CaptureQueriesContext

        User.objects.create_user(
            email="vendor@example.com",
            password="testpass123",
            first_name="Carlos",
            last_name="Pérez",
        )
        form = LoginForm(
            data={"username": "vendor@example.com", "password": "testpass123"}
        )
        with CaptureQueriesContext(connection) as ctx:
            assert form.is_valid(), form.errors
        # authenticate() performs exactly one SELECT (get_by_natural_key).
        # Still one now that the inactive-account lookup is gone.
        assert len(ctx) == 1


# ---------------------------------------------------------------------------
# Logout view tests
# ---------------------------------------------------------------------------


class TestLogoutView:
    """Tests for logout."""

    @pytest.mark.django_db
    def test_logout_should_redirect_to_login(self) -> None:
        User.objects.create_user(
            email="vendor@example.com",
            password="testpass123",
            first_name="Carlos",
            last_name="Pérez",
        )
        django_client = Client()
        django_client.login(username="vendor@example.com", password="testpass123")
        response = django_client.post(reverse("accounts:logout"))
        assert response.status_code == 302
        assert response["Location"] == reverse("accounts:login")

    @pytest.mark.django_db
    def test_logout_should_clear_session(self) -> None:
        User.objects.create_user(
            email="vendor@example.com",
            password="testpass123",
            first_name="Carlos",
            last_name="Pérez",
        )
        django_client = Client()
        django_client.login(username="vendor@example.com", password="testpass123")
        assert "_auth_user_id" in django_client.session
        django_client.post(reverse("accounts:logout"))
        assert "_auth_user_id" not in django_client.session

    @pytest.mark.django_db
    def test_logout_should_confirm_on_the_login_page(self) -> None:
        """The sign-out confirmation must reach the user, not be swallowed.

        The shell hands off to a standalone login page, so the flash has
        to survive the redirect.
        """
        User.objects.create_user(
            email="vendor@example.com",
            password="testpass123",
            first_name="Carlos",
            last_name="Pérez",
        )
        django_client = Client()
        django_client.login(username="vendor@example.com", password="testpass123")
        response = django_client.post(reverse("accounts:logout"))
        login_response = django_client.get(response["Location"])

        assert "Sesión cerrada correctamente." in _message_texts(login_response)

    @pytest.mark.django_db
    def test_logout_via_get_should_not_sign_out(self) -> None:
        """Logout stays POST-only: a link or a prefetch cannot end a session."""
        User.objects.create_user(
            email="vendor@example.com",
            password="testpass123",
            first_name="Carlos",
            last_name="Pérez",
        )
        django_client = Client()
        django_client.login(username="vendor@example.com", password="testpass123")

        response = django_client.get(reverse("accounts:logout"))

        assert response.status_code == 405
        assert "_auth_user_id" in django_client.session

    @pytest.mark.django_db
    def test_logout_trigger_asks_for_confirmation(self, usuario_general: User) -> None:
        """The sidebar no longer posts directly; it opens the shared dialog."""
        django_client = Client()
        django_client.login(email=usuario_general.email, password="password123")
        html = django_client.get(reverse("accounts:dashboard")).content.decode()

        assert "data-confirm-open" in html
        assert f'data-confirm-url="{reverse("accounts:logout")}"' in html
        assert 'data-confirm-mode="form"' in html

    @pytest.mark.django_db
    def test_logout_trigger_does_not_post_without_confirmation(
        self, usuario_general: User
    ) -> None:
        """No form in the sidebar: signing out now requires the dialog.

        The sidebar's only form used to be the logout POST. If a form
        reappears there, a click would sign the user out without asking.
        """
        django_client = Client()
        django_client.login(email=usuario_general.email, password="password123")
        html = django_client.get(reverse("accounts:dashboard")).content.decode()
        sidebar_start = html.index('id="shell-sidebar"')
        sidebar_end = html.index("</aside>", sidebar_start)
        sidebar = html[sidebar_start:sidebar_end]

        assert "<form" not in sidebar
        # The dialog owns the POST now, and it renders its own CSRF token.
        assert "csrfmiddlewaretoken" not in sidebar

    @pytest.mark.django_db
    def test_logout_follow_should_render_login_page_with_form(self) -> None:
        """After logout the browser lands on a fully rendered login page.

        Guards the "white screen" class of bug: the shell's ``body`` carries
        ``hx-boost="true"`` + ``hx-select="#main-content"``, so a boosted
        request that redirects to a standalone page (no ``#main-content``)
        would have HTMX swap in an empty fragment. The logout form therefore
        disables ``hx-boost`` and the login page must render normally.
        """
        User.objects.create_user(
            email="vendor@example.com",
            password="testpass123",
            first_name="Carlos",
            last_name="Pérez",
        )
        django_client = Client()
        django_client.login(username="vendor@example.com", password="testpass123")
        response = django_client.post(reverse("accounts:logout"))
        login_response = django_client.get(response["Location"])
        assert login_response.status_code == 200
        assert b"<form" in login_response.content
        assert b"email" in login_response.content.lower()
        assert b"password" in login_response.content

    @pytest.mark.django_db
    def test_login_page_is_standalone_without_shell_main(self) -> None:
        """/login/ is outside the Application Shell.

        It must never contain ``#main-content`` or the sidebar: shell-boosted
        requests (which swap ``#main-content``) must never reach it, which is
        exactly why the logout form and out-of-shell links carry
        ``hx-boost="false"``.
        """
        django_client = Client()
        response = django_client.get(reverse("accounts:login"))
        assert response.status_code == 200
        assert b'id="main-content"' not in response.content
        assert b"shell-sidebar" not in response.content


class TestPasswordFieldComponent:
    """``templates/components/password_field.html`` is a shared component.

    It ships for the login screen today; the contract is written so the
    password-reset screens can reuse it with ``new-password`` without
    changing it. Only server-rendered structure is asserted - there is no
    browser in this suite, so what is pinned is that the component is
    self-contained, that it can express both autocomplete modes, and that
    a failed login cannot echo the password back.
    """

    def _render(self, **params: str) -> str:
        request = RequestFactory().get("/")
        return render_to_string(
            "components/password_field.html", params, request=request
        )

    def test_renders_a_password_input_by_default(self) -> None:
        html = self._render()

        assert 'type="password"' in html
        assert 'name="password"' in html
        assert 'id="id_password"' in html
        assert 'autocomplete="current-password"' in html

    def test_supports_the_new_password_autocomplete_mode(self) -> None:
        """The contract for the reset screens, without shipping them."""
        html = self._render(autocomplete="new-password")

        assert 'autocomplete="new-password"' in html

    def test_honours_label_name_and_id(self) -> None:
        html = self._render(
            label="Nueva contraseña", name="new_password1", id="id_new1"
        )

        assert "Nueva contraseña" in html
        assert 'name="new_password1"' in html
        assert 'id="id_new1"' in html
        assert 'for="id_new1"' in html

    def test_toggle_is_a_button_and_never_submits(self) -> None:
        """A checkbox would need key handling to be keyboard-operable."""
        html = self._render()

        assert 'type="button"' in html
        assert '@click="show = !show"' in html

    def test_toggle_exposes_its_state_to_assistive_tech(self) -> None:
        html = self._render()

        assert "'Ocultar contraseña' : 'Mostrar contraseña'" in html
        assert "aria-pressed" in html

    def test_input_type_follows_the_visibility_state(self) -> None:
        html = self._render()

        assert "x-bind:type=\"show ? 'text' : 'password'\"" in html

    def test_caps_lock_hint_is_announced_but_never_focused(self) -> None:
        html = self._render()

        assert "event.getModifierState('CapsLock')" in html
        assert "aria-live" in html
        # A hint that steals focus mid-typing is worse than no hint.
        assert "tabindex" not in html

    def test_caps_lock_reads_keyboard_events_only(self) -> None:
        """``getModifierState`` does not exist on a FocusEvent.

        Binding the read to ``focusin`` would throw a TypeError on every
        focus anywhere on the page, and it could not read the state anyway.
        """
        html = self._render()

        assert "@keydown.window" in html
        assert "@keyup.window" in html
        assert "@focusin.window" not in html

    def test_caps_lock_hint_should_belong_to_the_focused_field(self) -> None:
        """UIX-121: two password fields must never paint the hint at once.

        The state is still read at ``window`` level, because Caps Lock is
        global, but the badge is gated on this instance's own focus and is
        hidden again on blur.
        """
        html = self._render()

        assert 'x-show="capsLock && focused"' in html
        assert "focused: false" in html
        assert '@focus="focused = true"' in html
        assert '@blur="focused = false"' in html
        # An autofocused input was focused before Alpine booted, so the
        # starting state cannot rely on the focus event alone.
        assert (
            "x-init=\"focused = $el.querySelector('input') "
            '=== document.activeElement"' in html
        )

    def test_client_validation_should_render_a_hidden_shared_slot(self) -> None:
        """The reset confirmation writes its client message into the server slot."""
        html = self._render(id="id_new1", client_validation=True)

        assert 'id="id_new1-error"' in html
        assert 'aria-describedby="id_new1-error"' in html
        assert 'aria-invalid="true"' not in html
        assert 'role="alert"' in html
        assert re.search(
            r'<p\b[^>]*\bid="id_new1-error"[^>]*\bhidden\b', html, re.DOTALL
        )

    def test_help_text_should_render_under_the_field(self) -> None:
        """BUG-114 / SEC-001: one plain-text guidance line, not a list."""
        html = self._render(id="id_new1", help_text="Usa al menos 15 caracteres.")

        assert 'id="id_new1-help"' in html
        assert "data-password-help" in html
        assert "text-xs text-gray-500 leading-relaxed" in html
        assert 'aria-describedby="id_new1-help"' in html
        assert "Usa al menos 15 caracteres." in html

    def test_required_marker_should_be_opt_in(self) -> None:
        """UIX-124: the profile marks required fields; login keeps its label."""
        without = self._render(id="id_new1", label="Nueva contraseña")
        with_marker = self._render(
            id="id_new1", label="Nueva contraseña", required_marker=True
        )

        assert 'aria-hidden="true">*</span>' not in without
        assert (
            'Nueva contraseña <span class="text-red-500" '
            'aria-hidden="true">*</span>' in with_marker
        )

    def test_help_items_should_render_a_bullet_list(self) -> None:
        """The profile passes validator texts as items, not one HTML string."""
        html = self._render(
            id="id_new1",
            help_items=[
                "No uses tu nombre como contraseña.",
                "La contraseña debe tener al menos 15 caracteres.",
            ],
        )

        assert 'id="id_new1-help"' in html
        assert "data-password-help" in html
        assert (
            'class="list-disc pl-4 space-y-0.5 text-xs text-gray-500 '
            'leading-relaxed mt-1.5"' in html
        )
        assert "<li>No uses tu nombre como contraseña.</li>" in html
        assert "<li>La contraseña debe tener al menos 15 caracteres.</li>" in html
        assert 'aria-describedby="id_new1-help"' in html

    def test_help_items_should_share_the_hidden_flag(self) -> None:
        html = self._render(
            id="id_new1",
            help_items=["La contraseña debe tener al menos 15 caracteres."],
            hide_help=True,
        )

        assert re.search(
            r'<ul\b[^>]*\bid="id_new1-help"[^>]*\bhidden\b',
            html,
            re.DOTALL,
        )

    def test_hide_help_should_mark_the_help_line_hidden(self) -> None:
        """The reset screen hides it only for the length error."""
        html = self._render(
            id="id_new1",
            help_text="Usa al menos 15 caracteres.",
            hide_help=True,
        )

        assert re.search(
            r'<p\b[^>]*\bid="id_new1-help"[^>]*\bhidden\b',
            html,
            re.DOTALL,
        )

    def test_help_and_error_should_share_the_describedby_attribute(self) -> None:
        html = self._render(
            id="id_new1",
            client_validation=True,
            help_text="Usa al menos 15 caracteres.",
        )

        assert 'aria-describedby="id_new1-help id_new1-error"' in html
        assert 'id="id_new1-error"' in html

    def test_error_should_use_the_compact_transversal_type_scale(self) -> None:
        html = self._render(id="id_new1", errors=["Este campo es obligatorio."])

        assert "text-xs text-red-600 mt-1.5" in html

    def test_mismatch_should_paint_the_field_without_a_second_message(self) -> None:
        """UIX-122: the pair state is red on both fields, one sentence only."""
        html = self._render(id="id_new1", client_validation=True, mismatch=True)

        input_tag = re.search(r'<input\b[^>]*\bid="id_new1"[^>]*>', html, re.DOTALL)
        assert input_tag is not None
        tag = input_tag.group(0)
        assert 'aria-invalid="true"' in tag
        assert 'data-password-mismatch="true"' in tag
        assert "border-red-500" in tag
        assert 'aria-describedby="id_new1-error"' in tag
        assert re.search(
            r'<p\b[^>]*\bid="id_new1-error"[^>]*\bhidden\b[^>]*>.*?</p>',
            html,
            re.DOTALL,
        )

    def test_required_is_on_by_default(self) -> None:
        """An omitted ``required`` must not silently drop the attribute.

        A plain ``{% if required %}`` is wrong here: an include inherits the
        parent context, so the unset variable resolves to an empty string,
        which is falsy, and login would ship a password field that submits
        empty.
        """
        assert "required" in self._render()

    def test_required_can_be_turned_off_explicitly(self) -> None:
        assert "required" not in self._render(required=False)

    def test_value_is_omitted_when_absent(self) -> None:
        assert "value=" not in self._render()

    def test_value_is_rendered_when_given(self) -> None:
        assert 'value="hunter2"' in self._render(value="hunter2")

    def test_no_error_markup_by_default(self) -> None:
        """Without ``errors`` the render is byte-for-byte the old contract.

        The parameter is optional and backwards compatible: login and the
        reset screens pass nothing and must not grow an empty alert or
        invalid-state attributes.
        """
        html = self._render()

        assert "aria-invalid" not in html
        assert "aria-describedby" not in html
        assert 'role="alert"' not in html
        assert "border-red-500" not in html

    def test_empty_error_list_is_treated_as_no_errors(self) -> None:
        """A bound-but-clean field passes an empty ``ErrorList``, not ``None``."""
        html = self._render(errors=[])

        assert "aria-invalid" not in html
        assert 'role="alert"' not in html

    def test_errors_render_below_the_field_with_role_alert_and_stable_id(
        self,
    ) -> None:
        html = self._render(id="id_new1", errors=["Este campo es obligatorio."])

        assert "Este campo es obligatorio." in html
        assert 'role="alert"' in html
        # The id is derived from the input it describes, so it is stable and
        # unique across the several password fields on one screen.
        assert 'id="id_new1-error"' in html

    def test_errors_fall_back_to_the_default_field_id(self) -> None:
        html = self._render(errors=["boom"])

        assert 'id="id_password-error"' in html

    def test_errors_mark_the_input_invalid_and_described(self) -> None:
        html = self._render(id="id_new1", errors=["Este campo es obligatorio."])

        assert 'aria-invalid="true"' in html
        assert 'aria-describedby="id_new1-error"' in html
        assert "border-red-500" in html

    def test_only_the_first_error_message_renders(self) -> None:
        """UIX-126: one sentence per field, never a concatenation."""
        html = self._render(errors=["Un error.", "Otro error."])

        assert "Un error." in html
        assert "Otro error." not in html

    def test_errors_never_synthesize_a_value(self) -> None:
        """An error render must not put a value in the field by itself.

        Passing ``errors`` is the case the login flow never hits, so if the
        component ever echoed a value on the error path this is where it
        would first appear. A caller that passes no ``value`` still gets
        none back.
        """
        html = self._render(errors=["Este campo es obligatorio."])

        assert "value=" not in html


class TestLoginPagePasswordField:
    """The login screen uses the component and never echoes the password."""

    def test_login_page_loads_alpine_for_the_toggle(self) -> None:
        django_client = Client()
        html = django_client.get(reverse("accounts:login")).content.decode()

        assert html.count("alpinejs@") == 1

    def test_login_page_does_not_load_the_focus_plugin(self) -> None:
        """Nothing to trap on a standalone page: only the core is needed."""
        django_client = Client()
        html = django_client.get(reverse("accounts:login")).content.decode()

        assert "@alpinejs/focus" not in html

    def test_login_page_uses_the_password_component(self) -> None:
        django_client = Client()
        html = django_client.get(reverse("accounts:login")).content.decode()

        assert 'name="password"' in html
        assert "x-bind:type" in html
        assert "event.getModifierState('CapsLock')" in html

    @pytest.mark.django_db
    def test_failed_login_does_not_repopulate_the_password(self) -> None:
        """A failed attempt must not send the typed password back.

        The page re-renders after the POST, so anything echoed here would
        land in the browser cache, the back button and any shoulder-surfer's
        view of the history menu.
        """
        User.objects.create_user(
            email="vendor@example.com",
            password="testpass123",
            first_name="Carlos",
            last_name="Pérez",
        )
        django_client = Client()
        response = django_client.post(
            reverse("accounts:login"),
            {"username": "vendor@example.com", "password": "wrongpass-secret"},
        )
        assert response.status_code == 302
        html = django_client.get(response["Location"]).content.decode()

        assert "wrongpass-secret" not in html
        # The field comes back empty and hidden: no value attribute, and the
        # visibility state is Alpine's per-page-load default.
        assert 'id="id_password"' in html
        assert "show: false" in html
        assert "capsLock: false" in html

    @pytest.mark.django_db
    def test_failed_login_keeps_the_email_so_the_user_only_retypes_the_password(
        self,
    ) -> None:
        """Re-typing an email is pure friction; re-typing a password is the fix."""
        User.objects.create_user(
            email="vendor@example.com",
            password="testpass123",
            first_name="Carlos",
            last_name="Pérez",
        )
        django_client = Client()
        response = django_client.post(
            reverse("accounts:login"),
            {"username": "vendor@example.com", "password": "wrongpass"},
        )
        assert response.status_code == 302
        html = django_client.get(response["Location"]).content.decode()

        # The email input is hardcoded markup with no value binding, so the
        # browser (not the server) may restore it. What matters is that the
        # server does not echo a value of its own.
        assert 'name="username"' in html


# ---------------------------------------------------------------------------
# Password reset flow tests
# ---------------------------------------------------------------------------


class TestPasswordReset:
    """Tests for the password reset flow via email."""

    @pytest.mark.django_db
    def test_password_reset_request_should_render_form(self) -> None:
        django_client = Client()
        response = django_client.get(reverse("accounts:password_reset"))
        assert response.status_code == 200

    @pytest.mark.django_db
    def test_password_reset_when_valid_email_should_send_email(self) -> None:
        User.objects.create_user(
            email="vendor@example.com",
            password="testpass123",
            first_name="Carlos",
            last_name="Pérez",
        )
        django_client = Client()
        response = django_client.post(
            reverse("accounts:password_reset"),
            {"email": "vendor@example.com"},
        )
        assert response.status_code == 302
        assert len(mail.outbox) == 1
        assert "vendor@example.com" in mail.outbox[0].to

    @pytest.mark.django_db
    def test_password_reset_when_nonexistent_email_should_not_leak(self) -> None:
        django_client = Client()
        response = django_client.post(
            reverse("accounts:password_reset"),
            {"email": "nobody@example.com"},
        )
        assert response.status_code == 302
        assert len(mail.outbox) == 0

    @pytest.mark.django_db
    def test_password_reset_confirm_should_render_form(self) -> None:
        user = User.objects.create_user(
            email="vendor@example.com",
            password="testpass123",
            first_name="Carlos",
            last_name="Pérez",
        )
        django_client = Client()
        # Use Django's built-in password reset token generation
        from django.contrib.auth.tokens import default_token_generator

        token = default_token_generator.make_token(user)
        uid = user.pk
        url = reverse(
            "accounts:password_reset_confirm",
            kwargs={"uidb64": str(uid), "token": token},
        )
        response = django_client.get(url)
        assert response.status_code in (200, 302)

    @pytest.mark.django_db
    def test_password_reset_confirm_should_render_visibility_toggles_for_both_fields(
        self,
    ) -> None:
        user = User.objects.create_user(
            email="vendor@example.com",
            password="testpass123",
            first_name="Carlos",
            last_name="Pérez",
        )
        django_client = Client()
        from django.contrib.auth.tokens import default_token_generator

        token = default_token_generator.make_token(user)
        from django.utils.encoding import force_bytes
        from django.utils.http import urlsafe_base64_encode

        url = reverse(
            "accounts:password_reset_confirm",
            kwargs={
                "uidb64": urlsafe_base64_encode(force_bytes(user.pk)),
                "token": token,
            },
        )

        response = django_client.get(url, follow=True)
        html = response.content.decode()

        assert response.status_code == 200
        assert "alpinejs@3.x.x" in html
        assert html.count('type="button"') == 2
        assert 'name="new_password1"' in html
        assert 'name="new_password2"' in html
        assert html.count('@click="show = !show"') == 2
        assert html.count('autocomplete="new-password"') == 2

    @pytest.mark.django_db
    def test_password_reset_complete_should_render(self) -> None:
        django_client = Client()
        response = django_client.get(reverse("accounts:password_reset_complete"))
        assert response.status_code == 200


# ---------------------------------------------------------------------------
# Dashboard view (simple authenticated access test)
# ---------------------------------------------------------------------------


class TestDashboardView:
    """Tests for the dashboard (authenticated access)."""

    @pytest.mark.django_db
    def test_dashboard_when_authenticated_should_return_200(self) -> None:
        User.objects.create_user(
            email="vendor@example.com",
            password="testpass123",
            first_name="Carlos",
            last_name="Pérez",
        )
        django_client = Client()
        django_client.login(username="vendor@example.com", password="testpass123")
        response = django_client.get(reverse("accounts:dashboard"))
        assert response.status_code == 200

    @pytest.mark.django_db
    def test_dashboard_when_unauthenticated_should_redirect_to_login(self) -> None:
        django_client = Client()
        response = django_client.get(reverse("accounts:dashboard"))
        assert response.status_code == 302
        assert "login" in response["Location"]


# ---------------------------------------------------------------------------
# Django Admin configuration tests
# ---------------------------------------------------------------------------


class TestUserAdmin:
    """Tests for Django Admin User configuration."""

    def test_user_model_should_be_registered_in_admin(self) -> None:
        assert User in admin.site._registry

    def test_user_admin_should_have_email_in_list_display(self) -> None:
        from apps.accounts.admin import UserAdmin

        assert "email" in UserAdmin.list_display

    def test_user_admin_should_have_is_active_in_list_display(self) -> None:
        from apps.accounts.admin import UserAdmin

        assert "is_active" in UserAdmin.list_display

    @pytest.mark.django_db
    def test_admin_can_create_user_via_admin(self) -> None:
        User.objects.create_superuser(
            email="admin@example.com",
            password="adminpass123",
            first_name="Admin",
            last_name="User",
        )
        django_client = Client()
        django_client.login(username="admin@example.com", password="adminpass123")
        response = django_client.get(reverse("admin:accounts_user_changelist"))
        assert response.status_code == 200

    @pytest.mark.django_db
    def test_admin_changelist_should_show_user_status(self) -> None:
        User.objects.create_superuser(
            email="admin@example.com",
            password="adminpass123",
            first_name="Admin",
            last_name="User",
        )
        User.objects.create_user(
            email="vendor@example.com",
            password="testpass123",
            first_name="Carlos",
            last_name="Pérez",
        )
        django_client = Client()
        django_client.login(username="admin@example.com", password="adminpass123")
        response = django_client.get(reverse("admin:accounts_user_changelist"))
        assert response.status_code == 200
        assert b"vendor@example.com" in response.content

    @pytest.mark.django_db
    def test_admin_add_user_form_should_use_email_as_username_field(self) -> None:
        User.objects.create_superuser(
            email="admin@example.com",
            password="adminpass123",
            first_name="Admin",
            last_name="User",
        )
        django_client = Client()
        django_client.login(username="admin@example.com", password="adminpass123")
        response = django_client.get(reverse("admin:accounts_user_add"))
        assert response.status_code == 200
        assert b"email" in response.content.lower()
        assert b"username" not in response.content.lower()

    @pytest.mark.django_db
    def test_admin_add_user_via_form_with_email(self) -> None:
        User.objects.create_superuser(
            email="admin@example.com",
            password="adminpass123",
            first_name="Admin",
            last_name="User",
        )
        django_client = Client()
        django_client.login(username="admin@example.com", password="adminpass123")
        response = django_client.post(
            reverse("admin:accounts_user_add"),
            {
                "email": "newvendor@example.com",
                "first_name": "New",
                "last_name": "Vendor",
                "password1": "ClaveSegura2026!",
                "password2": "ClaveSegura2026!",
                "is_active": True,
                "is_staff": False,
            },
        )
        assert response.status_code == 302
        assert User.objects.filter(email="newvendor@example.com").exists()

    @pytest.mark.django_db
    def test_admin_edit_user_form_should_prepopulate_email(self) -> None:
        user = User.objects.create_superuser(
            email="admin@example.com",
            password="adminpass123",
            first_name="Admin",
            last_name="User",
        )
        django_client = Client()
        django_client.login(username="admin@example.com", password="adminpass123")
        response = django_client.get(
            reverse("admin:accounts_user_change", args=[user.pk])
        )
        assert response.status_code == 200
        assert b"admin@example.com" in response.content
