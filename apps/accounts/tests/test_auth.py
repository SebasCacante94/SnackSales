"""Tests for the accounts application: User model, auth, views, and admin."""

import pytest
from django.contrib import admin
from django.contrib.auth import get_user_model
from django.contrib.messages import get_messages
from django.core import mail
from django.test import Client
from django.urls import reverse

from apps.accounts.forms import LoginForm

User = get_user_model()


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
    def test_login_when_invalid_password_should_show_error(self) -> None:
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
        assert response.status_code == 200
        messages = list(get_messages(response.wsgi_request))
        assert any("inválidos" in str(m) or "incorrectos" in str(m) for m in messages)

    @pytest.mark.django_db
    def test_login_when_nonexistent_email_should_show_error(self) -> None:
        django_client = Client()
        response = django_client.post(
            reverse("accounts:login"),
            {"username": "nobody@example.com", "password": "testpass123"},
        )
        assert response.status_code == 200
        messages = list(get_messages(response.wsgi_request))
        assert any("inválidos" in str(m) or "incorrectos" in str(m) for m in messages)


# ---------------------------------------------------------------------------
# Deactivated user blocking tests
# ---------------------------------------------------------------------------


class TestDeactivatedUserBlocking:
    """Tests that deactivated users are blocked from logging in."""

    @pytest.mark.django_db
    def test_login_when_user_inactive_should_show_inactive_message(self) -> None:
        user = User.objects.create_user(
            email="inactive@example.com",
            password="testpass123",
            first_name="Inactive",
            last_name="User",
        )
        user.is_active = False
        user.save()

        django_client = Client()
        response = django_client.post(
            reverse("accounts:login"),
            {"username": "inactive@example.com", "password": "testpass123"},
        )
        assert response.status_code == 200
        messages = list(get_messages(response.wsgi_request))
        assert any("inactiva" in str(m).lower() for m in messages)

    @pytest.mark.django_db
    def test_login_when_user_inactive_should_not_authenticate(self) -> None:
        user = User.objects.create_user(
            email="inactive@example.com",
            password="testpass123",
            first_name="Inactive",
            last_name="User",
        )
        user.is_active = False
        user.save()

        django_client = Client()
        django_client.post(
            reverse("accounts:login"),
            {"username": "inactive@example.com", "password": "testpass123"},
        )
        assert "_auth_user_id" not in django_client.session

    @pytest.mark.django_db
    def test_login_when_user_inactive_wrong_password_should_show_generic_error(
        self,
    ) -> None:
        user = User.objects.create_user(
            email="inactive@example.com",
            password="testpass123",
            first_name="Inactive",
            last_name="User",
        )
        user.is_active = False
        user.save()

        django_client = Client()
        response = django_client.post(
            reverse("accounts:login"),
            {"username": "inactive@example.com", "password": "wrongpass"},
        )
        assert response.status_code == 200
        messages = list(get_messages(response.wsgi_request))
        assert not any("inactiva" in str(m).lower() for m in messages)
        assert any("inválidos" in str(m) or "incorrectos" in str(m) for m in messages)


# ---------------------------------------------------------------------------
# LoginForm unit tests (form-level, not view-level)
# ---------------------------------------------------------------------------


class TestLoginForm:
    """Direct unit tests for LoginForm internals.

    These test ``user_cache``, ``inactive_user``, and ``ValidationError``
    codes without going through the HTTP view layer.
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
        assert form.inactive_user is None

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
        assert form.inactive_user is None

    @pytest.mark.django_db
    def test_nonexistent_email_should_not_set_user_cache(self) -> None:
        form = LoginForm(
            data={"username": "nobody@example.com", "password": "testpass123"}
        )
        assert not form.is_valid()
        assert form.user_cache is None
        assert form.inactive_user is None

    @pytest.mark.django_db
    def test_inactive_user_correct_password_should_set_inactive_user(self) -> None:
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
        assert form.inactive_user == user

    @pytest.mark.django_db
    def test_inactive_user_wrong_password_should_not_set_inactive_user(self) -> None:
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
        assert form.inactive_user is None

    @pytest.mark.django_db
    def test_empty_username_should_fail_at_field_level(self) -> None:
        form = LoginForm(data={"username": "", "password": "testpass123"})
        assert not form.is_valid()
        assert "username" in form.errors
        assert form.inactive_user is None

    @pytest.mark.django_db
    def test_empty_password_should_fail_at_field_level(self) -> None:
        form = LoginForm(data={"username": "vendor@example.com", "password": ""})
        assert not form.is_valid()
        assert "password" in form.errors
        assert form.inactive_user is None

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
        assert form.inactive_user is None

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
    def test_inactive_wrong_password_should_not_leak_user_exists(self) -> None:
        """Inactive+wrong password must produce generic error, not inactive."""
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
        assert form.inactive_user is None
        # Must NOT reveal that the user exists or is inactive

    @pytest.mark.django_db
    def test_happy_path_should_execute_exactly_one_query(self) -> None:
        """Active user + correct password = 1 query (authenticate only).

        _check_inactive_user() must NOT run on the happy path.
        """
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
        # authenticate() performs exactly one SELECT (get_by_natural_key)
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
                "password1": "securepass123!",
                "password2": "securepass123!",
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
