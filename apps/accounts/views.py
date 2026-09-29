"""Presentation layer views for the accounts domain.

Login, logout, password reset, the vendor dashboard, and the
permission-management screen.
"""

from collections.abc import Sequence
from typing import Any, cast
from uuid import UUID

from django.contrib import messages
from django.contrib.auth import views as auth_views
from django.contrib.auth.forms import AuthenticationForm
from django.contrib.auth.mixins import LoginRequiredMixin
from django.http import (
    HttpRequest,
    HttpResponse,
    HttpResponseBase,
    HttpResponseForbidden,
)
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse_lazy
from django.views import View

from apps.accounts.exceptions import (
    CannotRevokeOwnAdminPermissionError,
    PermissionManagementNotAllowedError,
    PermissionNotInCatalogError,
)
from apps.accounts.forms import LoginForm, PermissionActionForm
from apps.accounts.models import User
from apps.accounts.navigation import (
    ADMIN_MODULE_NAV,
    OPERATIONAL_NAV,
    can_access_admin_dashboard,
    nav_items_for,
    sidebar_groups_for,
)
from apps.accounts.permissions import (
    PERMISSIONS_MANAGEMENT_CODENAME,
    PermissionState,
    clear_user_permission,
    has_permission,
    permission_states,
    restore_user_permission,
    set_user_permission,
)
from apps.reports.services import dashboard_metrics

SECTION_TITLES = {
    "sales": "Ventas",
    "customers": "Clientes",
    "products": "Productos",
    "price_lists": "Listas de precios",
    "users": "Usuarios",
    "audit": "Auditoría",
}


def _group_states_by_section(
    states: Sequence[PermissionState],
) -> list[tuple[str, str, list[PermissionState]]]:
    """Group catalog states into display sections (label, Spanish title, rows).

    The catalog is declared in domain order (all sales entries first, then
    customers, ...), so a linear scan yields stable, consecutive sections.
    """
    sections: list[tuple[str, str, list[PermissionState]]] = []
    for state in states:
        prefix = state.codename.split(".", 1)[0]
        title = SECTION_TITLES.get(prefix, prefix)
        if sections and sections[-1][0] == prefix:
            sections[-1][2].append(state)
        else:
            sections.append((prefix, title, [state]))
    return sections


class LoginView(auth_views.LoginView):
    """Email-based login view.

    Authenticates users with email + password. Every authentication
    failure - unknown email, wrong password, deactivated account -
    reports the same generic message, so the response never reveals
    whether an address corresponds to an account.
    """

    form_class = LoginForm
    template_name = "accounts/login.html"
    redirect_authenticated_user = True

    def get_success_url(self) -> str:
        """Return the URL to redirect to after successful login."""
        return reverse_lazy("accounts:dashboard")  # type: ignore[return-value]

    def form_invalid(self, form: AuthenticationForm) -> HttpResponse:
        """Report every authentication failure identically.

        One message for all failure modes on purpose. Django's
        authentication backend already refuses an inactive user, so
        branching here to say "your account is deactivated" would only
        add a way to enumerate which addresses are registered.
        """
        messages.error(self.request, "Correo o contraseña incorrectos.")
        return super().form_invalid(form)


class LogoutView(auth_views.LogoutView):
    """Logout view that redirects to the login page."""

    next_page = reverse_lazy("accounts:login")  # type: ignore[assignment]

    def post(self, request: HttpRequest, *args: Any, **kwargs: Any) -> HttpResponse:
        """Sign out, then confirm it on the page the redirect lands on.

        Overrides ``post`` rather than ``form_valid`` because Django's
        ``LogoutView`` is a plain ``TemplateView``: it authenticates out
        and redirects, with no form involved. The message is added
        *after* ``super().post()`` on purpose - ``auth_logout`` flushes
        the session, so a message added first would be discarded with it.
        """
        response = super().post(request, *args, **kwargs)
        messages.success(request, "Sesión cerrada correctamente.")
        return response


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


class DashboardView(LoginRequiredMixin, View):
    """Role-aware post-login hub (``/panel/``).

    Every authenticated User lands here after login. Administrators (an
    active superuser or a member of the Administrador group) get the
    dashboard with cross-domain metrics and the module grid; everyone else
    gets the Vendor operational workspace. Both pages are driven entirely
    by the Ticket 12 permission state via ``nav_items_for`` - the global
    aggregates are computed only for the administrator branch, so a Vendor
    never receives metrics they are not allowed to see.
    """

    login_url = "accounts:login"

    def get(self, request: HttpRequest) -> HttpResponse:
        """Render the appropriate hub page for the authenticated user."""
        user = cast(User, request.user)
        context: dict[str, Any] = {
            "user": user,
            "sidebar_nav": sidebar_groups_for(user),
        }
        if can_access_admin_dashboard(user):
            context["active_nav"] = "accounts:dashboard"
            context["admin_nav"] = nav_items_for(user, ADMIN_MODULE_NAV)
            context["metrics"] = dashboard_metrics()
            context["page_title"] = "Panel de administración"
            return render(request, "reports/dashboard.html", context)
        # The Vendor workspace is the home; no sidebar item represents it.
        context["active_nav"] = ""
        context["operational_nav"] = nav_items_for(user, OPERATIONAL_NAV)
        context["page_title"] = "Inicio"
        return render(request, "accounts/workspace.html", context)


class UserPermissionsView(LoginRequiredMixin, View):
    """Management screen for one User's effective permissions.

    Only Administrators who effectively hold the ``users.permissions``
    catalog permission may open it; the check runs in ``dispatch`` so it
    gates both GET and POST (AGENTS.md section 15: services and views both
    enforce, not just UI hiding). GET renders the catalog table with each
    permission's source and effective state; POST applies one per-row
    action (grant/revoke/restore) through the permission services - which
    own the transition, audit, and self-protection rules - then redirects
    back to the same screen (PRG).
    """

    login_url = "accounts:login"

    def dispatch(
        self, request: HttpRequest, *args: Any, **kwargs: Any
    ) -> HttpResponseBase:
        """Deny the screen to anyone without the management permission."""
        if not request.user.is_authenticated:
            return super().dispatch(request, *args, **kwargs)
        if not has_permission(request.user, PERMISSIONS_MANAGEMENT_CODENAME):
            return HttpResponseForbidden(
                "No tiene permiso para gestionar permisos de usuarios."
            )
        return super().dispatch(request, *args, **kwargs)

    def get(self, request: HttpRequest, pk: UUID) -> HttpResponse:
        """Render the catalog table for the target User."""
        target = get_object_or_404(User, pk=pk)
        states = permission_states(target)
        effective_count = sum(1 for state in states if state.effective)
        actor = cast(User, request.user)
        return render(
            request,
            "accounts/user_permissions.html",
            {
                "target_user": target,
                "sections": _group_states_by_section(states),
                "effective_count": effective_count,
                "total_count": len(states),
                "sidebar_nav": sidebar_groups_for(actor),
                "active_nav": "admin:accounts_user_changelist",
                "page_title": f"Permisos de {target.get_full_name()}",
            },
        )

    def post(self, request: HttpRequest, pk: UUID) -> HttpResponse:
        """Apply one permission action and PRG back to the management screen."""
        target = get_object_or_404(User, pk=pk)
        form = PermissionActionForm(request.POST)
        actor = cast(User, request.user)
        if form.is_valid():
            codename = form.cleaned_data["permission"]
            action = form.cleaned_data["action"]
            try:
                if action == "grant":
                    set_user_permission(target, codename, grant=True, actor=actor)
                elif action == "revoke":
                    clear_user_permission(target, codename, actor=actor)
                elif action == "restore":
                    restore_user_permission(target, codename, actor=actor)
                messages.success(request, f"Permiso actualizado: {codename}")
            except (
                PermissionNotInCatalogError,
                PermissionManagementNotAllowedError,
                CannotRevokeOwnAdminPermissionError,
            ) as exc:
                messages.error(request, str(exc))
        else:
            messages.error(request, "Solicitud de acción de permiso inválida.")
        return redirect("accounts:user_permissions", pk=pk)
