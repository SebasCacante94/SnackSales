"""Presentation layer views for the accounts domain.

Login, logout, password reset, the vendor dashboard, and the
permission-management screen.
"""

from collections.abc import Callable, Sequence
from dataclasses import asdict, dataclass
from functools import reduce
from operator import or_
from typing import Any, cast
from urllib.parse import urlencode
from uuid import UUID

from django.contrib import messages
from django.contrib.auth import views as auth_views
from django.contrib.auth.decorators import login_required
from django.contrib.auth.forms import AuthenticationForm
from django.contrib.auth.mixins import LoginRequiredMixin
from django.core.paginator import Paginator
from django.db.models import Count, Q, QuerySet
from django.http import (
    HttpRequest,
    HttpResponse,
    HttpResponseBase,
    HttpResponseForbidden,
)
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse, reverse_lazy
from django.utils.decorators import method_decorator
from django.views import View

from apps.accounts.exceptions import (
    PermissionManagementNotAllowedError,
    PermissionNotEligibleForGroupError,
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
    ViewDecorator,
    clear_user_permission,
    has_permission,
    permission_states,
    require_catalog_permission,
    restore_user_permission,
    set_user_permission,
)
from apps.accounts.services import (
    UserStatus,
    apply_user_status_filter,
    general_user_queryset,
    user_status,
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


# ── Gestión de usuarios (custom Administrator surface) ──────────────────────
#
# The module leaves Django Admin the same way Clients (ADR 0007), Products
# (ADR 0008) and Price Lists (ADR 0009) did, and it manages exclusively
# General Users: Administrators and superusers are never a target. The
# derived-state and queryset predicates that make that shared by every
# screen live in ``services.py`` (ticket 01); these views only read, render,
# and let each entry carry its own catalog codename.

ACTIVE_NAV = "accounts:users_list"

USERS_LIST_PAGE_SIZE = 10
DEFAULT_USER_STATUS = "activos"

# The search field set: the fields an Administrator identifies a person by,
# combined token-AND by ``_token_query``.
USER_SEARCH_FIELDS: tuple[str, ...] = ("first_name", "last_name", "email")

# (value, Spanish label) for the status filter select; "activos" is default.
USER_STATUS_CHOICES: tuple[tuple[str, str], ...] = (
    ("activos", "Activos"),
    ("inactivos", "Inactivos"),
    ("pendientes", "Invitación pendiente"),
    ("todos", "Todos"),
)

# Each query-string status maps to the shared derived-state predicate, so the
# list, the badges and the detail screen speak one vocabulary; "todos" is no
# narrowing.
USER_STATUS_FILTERS: dict[str, UserStatus | None] = {
    "activos": UserStatus.ACTIVE,
    "inactivos": UserStatus.INACTIVE,
    "pendientes": UserStatus.PENDING_INVITATION,
    "todos": None,
}

USER_LIST_PERMISSION: list[ViewDecorator] = [
    login_required(login_url="accounts:login"),
    require_catalog_permission("users.view"),
]

USER_CREATE_PERMISSION: list[ViewDecorator] = [
    login_required(login_url="accounts:login"),
    require_catalog_permission("users.create"),
]

USER_UPDATE_PERMISSION: list[ViewDecorator] = [
    login_required(login_url="accounts:login"),
    require_catalog_permission("users.update"),
]


def _shell_context(request: HttpRequest, page_title: str) -> dict[str, Any]:
    """Build the Application Shell context shared by the Usuarios views.

    Every screen of the module declares the same ``active_nav`` - the
    ``Usuarios`` sidebar item - so the highlight is an exact-match reflection
    of one value, never a URL heuristic (ADR 0006).
    """
    user = cast(User, request.user)
    return {
        "sidebar_nav": sidebar_groups_for(user),
        "active_nav": ACTIVE_NAV,
        "page_title": page_title,
    }


def _token_query(token: str, fields: tuple[str, ...]) -> Q:
    """Return the combined ``icontains`` OR for one token across ``fields``."""
    return reduce(or_, (Q(**{f"{field}__icontains": token}) for field in fields))


@dataclass(frozen=True, slots=True)
class UserListState:
    """The canonical query-string state of the Usuarios table.

    Only three keys, because the list offers no column sorting in v1: ``q``
    (search), ``status`` and ``page``. Every interaction preserves this state,
    so a fresh GET with the same query string restores the same table and the
    screen holds no server-side state at all.
    """

    q: str = ""
    status: str = DEFAULT_USER_STATUS
    page: str = "1"

    def query(self, **overrides: str) -> str:
        """Return the URL-encoded query string for this state, with overrides.

        ``status`` is always serialized so the URL is self-describing; an
        empty ``q`` and a default ``page`` of 1 are omitted because a fresh
        GET restores them. Pagination links pass ``page`` as an override, so
        they survive; the search and filter forms submit neither, which is
        what resets pagination to page 1 on any search/filter change. The
        "Limpiar filtros" link points at the bare URL.
        """
        data = asdict(self)
        data.update(overrides)
        parts: list[tuple[str, str]] = []
        if data["q"]:
            parts.append(("q", data["q"]))
        parts.append(("status", data["status"]))
        if data["page"] != "1":
            parts.append(("page", data["page"]))
        return urlencode(parts)

    def url(self, **overrides: str) -> str:
        """Return the absolute ``accounts:users_list`` URL for this state."""
        query = self.query(**overrides)
        base = reverse("accounts:users_list")
        return f"{base}?{query}" if query else base


@dataclass(frozen=True, slots=True)
class UserListRow:
    """One table row: a General User plus the derived state shown for it.

    The single presentation-side shape behind every row render, so the badge
    and the action matrix cannot disagree: the state is derived once through
    ``user_status`` and carried alongside the User instead of being
    re-derived in the template.
    """

    user: User
    status: UserStatus


def _pagination_links(
    paginator: Paginator[Any], current_page: int, url: Callable[..., str]
) -> list[dict[str, Any]]:
    """Return the template-ready page links of ``paginator``.

    Every link preserves the list's own query-string state (each screen passes
    its own ``state.url`` as the builder), and the ellipsis marker is flagged
    instead of rendered because a disabled ellipsis is a dead control.
    """
    links: list[dict[str, Any]] = []
    for item in paginator.get_elided_page_range(
        current_page, on_each_side=1, on_ends=1
    ):
        if str(item) == str(paginator.ELLIPSIS):
            links.append(
                {"number": None, "href": "", "is_current": False, "is_ellipsis": True}
            )
        else:
            links.append(
                {
                    "number": item,
                    "href": url(page=str(item)),
                    "is_current": item == current_page,
                    "is_ellipsis": False,
                }
            )
    return links


def _parse_user_list_state(request: HttpRequest) -> UserListState:
    """Build the canonical list state from a GET query string.

    An unknown ``status`` and a non-numeric ``page`` fall back to their
    defaults, so a junk parameter is never echoed back into the list's links.
    """
    get = request.GET
    status = get.get("status", DEFAULT_USER_STATUS)
    if status not in USER_STATUS_FILTERS:
        status = DEFAULT_USER_STATUS
    page = get.get("page", "1")
    return UserListState(
        q=get.get("q", "").strip(),
        status=status,
        page=page if page.isdigit() else "1",
    )


def _admin_list_queryset(state: UserListState, actor: User) -> QuerySet[User]:
    """Return the filtered, deterministically ordered General User queryset.

    Built on the shared helpers: ``general_user_queryset`` restricts to
    manageable General Users and excludes the actor, and
    ``apply_user_status_filter`` narrows by the one derived-state predicate.
    ``revoked_count`` is annotated so the Permisos column costs no query per
    row; ordering is by email with ``pk`` as a tie-breaker so pagination is
    stable.
    """
    queryset = apply_user_status_filter(
        general_user_queryset(actor=actor), USER_STATUS_FILTERS[state.status]
    )
    for token in state.q.split():
        queryset = queryset.filter(_token_query(token, USER_SEARCH_FIELDS))
    return queryset.annotate(revoked_count=Count("permission_overrides")).order_by(
        "email", "pk"
    )


def _load_general_user(pk: UUID, actor: User) -> User:
    """Return the manageable General User ``pk``, or 404.

    ``general_user_queryset`` already excludes non-General Users, superusers,
    Administrators and the actor, so this single lookup is the module's shared
    target guard: every target route 404s for anything else, and never
    confuses "not manageable" with "not permitted" (the gate is separate).
    """
    return get_object_or_404(general_user_queryset(actor=actor), pk=pk)


@method_decorator(USER_LIST_PERMISSION, name="dispatch")
class UserListView(View):
    """Administrator "Gestión de usuarios" table in the Application Shell.

    Fully query-string driven (``q``, ``status``, ``page``): a fresh GET
    restores the same table, so the view holds no server-side state. Reading
    requires ``users.view``; every row entry carries its own codename
    (``users.update``, ``users.permissions``, ``users.deactivate``), so module
    access never enables an operation by itself.
    """

    def get(self, request: HttpRequest) -> HttpResponse:
        """Render the filtered, paginated Administrator user table."""
        actor = cast(User, request.user)
        state = _parse_user_list_state(request)
        paginator = Paginator(_admin_list_queryset(state, actor), USERS_LIST_PAGE_SIZE)
        page_obj = paginator.get_page(state.page)
        # The state is derived once per visible row through the shared helper,
        # so the badge, the action matrix and the detail screen never
        # re-derive ``is_active`` + ``has_usable_password`` independently.
        rows = [
            UserListRow(user=person, status=user_status(person))
            for person in page_obj.object_list
        ]
        context = {
            **_shell_context(request, "Gestión de usuarios"),
            "q": state.q,
            "status": state.status,
            "rows": rows,
            "page_obj": page_obj,
            "status_choices": USER_STATUS_CHOICES,
            "page_links": _pagination_links(paginator, page_obj.number, state.url),
            "previous_url": (
                state.url(page=str(page_obj.previous_page_number()))
                if page_obj.has_previous()
                else ""
            ),
            "next_url": (
                state.url(page=str(page_obj.next_page_number()))
                if page_obj.has_next()
                else ""
            ),
            "clear_url": reverse("accounts:users_list"),
            "total_count": paginator.count,
            "catalog_empty": not general_user_queryset(actor=actor).exists(),
            "can_create": has_permission(actor, "users.create"),
            "can_view": has_permission(actor, "users.view"),
            "can_update": has_permission(actor, "users.update"),
            "can_manage_permissions": has_permission(actor, "users.permissions"),
            "can_deactivate": has_permission(actor, "users.deactivate"),
        }
        return render(request, "accounts/user_list.html", context)


def _render_user_stub(
    request: HttpRequest, page_title: str, message: str
) -> HttpResponse:
    """Render the in-shell placeholder for a Usuarios screen not yet built.

    The list links to create/detail/edit/activation; those screens land in
    later tickets, so each gets a real route and gate now and a placeholder
    body, exactly as the Clients list did when it left Django Admin.
    """
    return render(
        request,
        "accounts/stub.html",
        {**_shell_context(request, page_title), "message": message},
    )


@method_decorator(USER_CREATE_PERMISSION, name="dispatch")
class UserCreatePlaceholderView(View):
    """Placeholder for ``accounts:users_create`` (ticket 05)."""

    def get(self, request: HttpRequest) -> HttpResponse:
        """Render the create-user placeholder."""
        return _render_user_stub(
            request,
            "Nuevo usuario",
            "La pantalla de alta de usuario estará disponible próximamente.",
        )


@method_decorator(USER_LIST_PERMISSION, name="dispatch")
class UserDetailPlaceholderView(View):
    """Placeholder for ``accounts:users_detail`` (ticket 04)."""

    def get(self, request: HttpRequest, pk: UUID) -> HttpResponse:
        """Render the detail placeholder for a manageable General User."""
        target = _load_general_user(pk, cast(User, request.user))
        return _render_user_stub(
            request,
            "Detalle de usuario",
            f"El detalle de {target.get_full_name()} estará disponible próximamente.",
        )


@method_decorator(USER_UPDATE_PERMISSION, name="dispatch")
class UserUpdatePlaceholderView(View):
    """Placeholder for ``accounts:users_update`` (ticket 06)."""

    def get(self, request: HttpRequest, pk: UUID) -> HttpResponse:
        """Render the edit placeholder for a manageable General User."""
        target = _load_general_user(pk, cast(User, request.user))
        return _render_user_stub(
            request,
            "Editar usuario",
            f"La edición de {target.get_full_name()} estará disponible próximamente.",
        )


@method_decorator(USER_LIST_PERMISSION, name="dispatch")
class UserActivationPlaceholderView(View):
    """Placeholder for ``accounts:users_activation`` (ticket 08)."""

    def get(self, request: HttpRequest, pk: UUID) -> HttpResponse:
        """Render the activation-link placeholder for a manageable User."""
        target = _load_general_user(pk, cast(User, request.user))
        return _render_user_stub(
            request,
            "Enlace de activación",
            f"El enlace de activación de {target.get_full_name()} "
            "estará disponible próximamente.",
        )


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
                "active_nav": ACTIVE_NAV,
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
                PermissionNotEligibleForGroupError,
            ) as exc:
                messages.error(request, str(exc))
        else:
            messages.error(request, "Solicitud de acción de permiso inválida.")
        return redirect("accounts:user_permissions", pk=pk)
