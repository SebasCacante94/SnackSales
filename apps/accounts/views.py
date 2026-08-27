"""Presentation layer views for the accounts domain.

Login, logout, password reset, and the vendor dashboard.
"""

from django.contrib.auth import views as auth_views
from django.contrib.auth.forms import AuthenticationForm
from django.http import HttpRequest, HttpResponse
from django.shortcuts import redirect, render
from django.urls import reverse_lazy
from django.views import View

from apps.accounts.forms import LoginForm


class LoginView(auth_views.LoginView):
    """Email-based login view.

    Authenticates users with email + password. Deactivated users see
    a clear error message (``"Su cuenta está inactiva"``).
    """

    form_class = LoginForm
    template_name = "accounts/login.html"
    redirect_authenticated_user = True

    def get_success_url(self) -> str:
        """Return the URL to redirect to after successful login."""
        return reverse_lazy("accounts:dashboard")  # type: ignore[return-value]

    def form_invalid(self, form: AuthenticationForm) -> HttpResponse:
        """Handle invalid login form with appropriate error messages."""
        from django.contrib import messages

        assert isinstance(form, LoginForm)
        if form.inactive_user is not None:
            messages.error(
                self.request,
                "Su cuenta está inactiva. Contacte al administrador.",
            )
        else:
            messages.error(
                self.request,
                "Correo electrónico o contraseña inválidos.",
            )
        return super().form_invalid(form)


class LogoutView(auth_views.LogoutView):
    """Logout view that redirects to the login page."""

    next_page = reverse_lazy("accounts:login")  # type: ignore[assignment]


class PasswordResetView(auth_views.PasswordResetView):
    """Password reset request view using email."""

    template_name = "accounts/password_reset.html"
    email_template_name = "accounts/password_reset_email.html"
    subject_template_name = "accounts/password_reset_subject.txt"
    success_url = reverse_lazy("accounts:password_reset_done")


class PasswordResetConfirmView(auth_views.PasswordResetConfirmView):
    """Password reset confirmation view."""

    template_name = "accounts/password_reset_confirm.html"
    success_url = reverse_lazy("accounts:password_reset_complete")


class DashboardView(View):
    """Dashboard view requiring authentication."""

    def dispatch(
        self, request: HttpRequest, *args: object, **kwargs: object
    ) -> HttpResponse:
        """Redirect unauthenticated users to login."""
        if not request.user.is_authenticated:
            return redirect("accounts:login")
        return super().dispatch(request, *args, **kwargs)  # type: ignore[return-value]

    def get(self, request: HttpRequest) -> HttpResponse:
        """Render the dashboard page."""
        return render(request, "accounts/dashboard.html")
