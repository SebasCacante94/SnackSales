"""Presentation layer views for the accounts domain.

Login, logout, password reset, the vendor dashboard, and the
permission-management screen.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import asdict, dataclass, replace
from datetime import datetime
from functools import reduce
from operator import or_
from typing import Any, cast
from urllib.parse import urlencode
from uuid import UUID

from django import forms
from django.conf import settings
from django.contrib import messages
from django.contrib.auth import update_session_auth_hash
from django.contrib.auth import views as auth_views
from django.contrib.auth.decorators import login_required
from django.contrib.auth.forms import (
    AuthenticationForm,
    PasswordChangeForm,
    PasswordResetForm,
    SetPasswordForm,
)
from django.contrib.auth.mixins import LoginRequiredMixin
from django.contrib.auth.password_validation import password_validators_help_texts
from django.contrib.auth.tokens import default_token_generator
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Count, Q, QuerySet
from django.http import (
    HttpRequest,
    HttpResponse,
    HttpResponseBadRequest,
    HttpResponseForbidden,
    HttpResponseNotAllowed,
)
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse, reverse_lazy
from django.utils.decorators import method_decorator
from django.utils.encoding import force_bytes
from django.utils.http import urlsafe_base64_encode
from django.views import View

from apps.accounts.exceptions import (
    PermissionManagementNotAllowedError,
    PermissionNotEligibleForGroupError,
    PermissionNotInCatalogError,
)
from apps.accounts.forms import (
    INPUT_CLASS,
    AccountSetPasswordForm,
    LoginForm,
    PasswordResetRequestForm,
    PermissionActionForm,
    ProfileIdentityForm,
    ProfilePasswordChangeForm,
)
from apps.accounts.models import User, UserPermissionOverride
from apps.accounts.navigation import (
    ADMIN_MODULE_NAV,
    OPERATIONAL_NAV,
    account_role,
    can_access_admin_dashboard,
    login_destination,
    nav_items_for,
    sidebar_groups_for,
)
from apps.accounts.password_policy import (
    MIN_PASSWORD_LENGTH,
    PASSWORD_HELP_TEXT,
    minimum_length_message,
)
from apps.accounts.permissions import (
    CATALOG_PERMISSION_NAMES,
    GENERAL_USER_ELIGIBLE_PERMISSIONS,
    PERMISSIONS_MANAGEMENT_CODENAME,
    PermissionState,
    ViewDecorator,
    clear_user_permission,
    get_effective_permissions,
    has_permission,
    permission_states,
    require_catalog_permission,
    restore_user_permission,
)
from apps.accounts.services import (
    USER_ENTITY_TYPE,
    UserStatus,
    activate_user,
    apply_user_status_filter,
    create_general_user,
    deactivate_user,
    general_user_queryset,
    update_general_user,
    update_own_profile,
    user_status,
)
from apps.audit.models import AuditLog
from apps.audit.services import log_action
from apps.company.identity import company_identity
from apps.reports.services import (
    PERIOD_CHOICES,
    dashboard_sections,
    resolve_period,
)
from apps.sales.cart import (
    FOREIGN_CART_MESSAGE,
    cart_preview,
    read_owned_cart,
    take_recovery_copy_clear,
)
from apps.sales.services import blocking_confirmation_attempt, vendor_day_summary

SECTION_TITLES = {
    "sales": "Ventas",
    "customers": "Clientes",
    "products": "Productos",
    "price_lists": "Listas de precios",
    "users": "Usuarios",
    "audit": "Auditoría",
}


def _revocation_details(target: User) -> dict[str, dict[str, Any]]:
    """Return revoke metadata per codename in a constant number of queries.

    Maps each of the target's explicit revokes (``UserPermissionOverride``
    rows) to its creation time and the latest ``PERMISSION_CHANGED`` audit
    author when one exists. Overrides and their Permissions are fetched with
    one ``select_related`` query and the authors with one more, so a screen
    rendering any number of revoked permissions never fires a query per row.
    The author is ``None`` for an override with no matching audit event, and
    the screens render that as "no author" rather than a fabricated name.
    """
    overrides = list(
        UserPermissionOverride.objects.filter(user=target)
        .select_related("permission")
        .order_by("permission__codename")
    )
    if not overrides:
        return {}
    fields = [f"permission.{override.permission.codename}" for override in overrides]
    audit_logs = AuditLog.objects.filter(
        action=AuditLog.Action.PERMISSION_CHANGED,
        entity_type=USER_ENTITY_TYPE,
        entity_id=target.pk,
        field__in=fields,
    ).order_by("field", "-created_at")
    authors: dict[str, User | None] = {}
    for log in audit_logs:
        if log.field is not None and log.field not in authors:
            authors[log.field] = log.user
    return {
        override.permission.codename: {
            "name": CATALOG_PERMISSION_NAMES.get(
                override.permission.codename, override.permission.codename
            ),
            "created_at": override.created_at,
            "author": authors.get(f"permission.{override.permission.codename}"),
        }
        for override in overrides
    }


@dataclass(frozen=True, slots=True)
class PermissionToggleRow:
    """One eligible permission rendered as a revoke/restore toggle.

    ``state`` carries the live effective/revoked booleans; ``revoked_at`` and
    ``author`` come from ``_revocation_details`` and ``feedback`` is the
    one-shot HTMX confirmation (``None`` on a plain GET, so a freshly loaded
    page never renders a stale message).
    """

    state: PermissionState
    revoked_at: datetime | None = None
    author: User | None = None
    feedback: str | None = None

    @property
    def dom_id(self) -> str:
        """Return the row's element id (codenames contain a dot)."""
        return "user-permission-row-" + self.state.codename.replace(".", "-")


def _permission_toggle_rows(target: User) -> list[PermissionToggleRow]:
    """Build the six eligible toggle rows in catalog order, without N+1."""
    details = _revocation_details(target)
    return [
        PermissionToggleRow(
            state=state,
            revoked_at=details.get(state.codename, {}).get("created_at"),
            author=details.get(state.codename, {}).get("author"),
        )
        for state in permission_states(target)
        if state.codename in GENERAL_USER_ELIGIBLE_PERMISSIONS
    ]


def _permission_toggle_row(
    target: User, codename: str, *, feedback: str | None = None
) -> PermissionToggleRow:
    """Build one eligible toggle row for ``codename`` with fresh metadata."""
    for row in _permission_toggle_rows(target):
        if row.state.codename == codename:
            return replace(row, feedback=feedback)
    raise ValueError(f"not an eligible permission: {codename}")


def _permission_rows_by_section(
    rows: Sequence[PermissionToggleRow],
) -> list[tuple[str, str, list[PermissionToggleRow]]]:
    """Group toggle rows into (label, Spanish title, rows) sections.

    The catalog is declared in domain order (all sales entries first, then
    customers, products), so a linear scan yields stable, consecutive
    sections.
    """
    sections: list[tuple[str, str, list[PermissionToggleRow]]] = []
    for row in rows:
        prefix = row.state.codename.split(".", 1)[0]
        title = SECTION_TITLES.get(prefix, prefix)
        if sections and sections[-1][0] == prefix:
            sections[-1][2].append(row)
        else:
            sections.append((prefix, title, [row]))
    return sections


def _is_htmx(request: HttpRequest) -> bool:
    """Return whether the request carries the HTMX header.

    Reads the header directly rather than ``request.htmx`` because
    django-htmx's attribute is not typed under mypy strict - the same helper
    the sales views use.
    """
    return request.headers.get("HX-Request") == "true"


# ── Gestión de usuarios (custom Administrator surface) ──────────────────────
#
# The module leaves Django Admin the same way Clients (ADR 0007), Products
# (ADR 0008) and Price Lists (ADR 0009) did, and it manages exclusively
# General Users: Administrators and superusers are never a target. The
# derived-state and queryset predicates that make that shared by every
# screen live in ``services.py`` (ticket 01); these views only read, render,
# and let each entry carry its own catalog codename.

ACTIVE_NAV = "accounts:users_list"

USERS_LIST_PAGE_SIZE = 25
DEFAULT_USER_STATUS = "activos"
DAY_IN_SECONDS = 86400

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

USER_DEACTIVATE_PERMISSION: list[ViewDecorator] = [
    login_required(login_url="accounts:login"),
    require_catalog_permission("users.deactivate"),
]

USER_PERMISSIONS_PERMISSION: list[ViewDecorator] = [
    login_required(login_url="accounts:login"),
    require_catalog_permission(PERMISSIONS_MANAGEMENT_CODENAME),
]


def _shell_context(
    request: HttpRequest, page_title: str, *, active_nav: str = ACTIVE_NAV
) -> dict[str, Any]:
    """Build the Application Shell context shared by the custom shell views.

    ``active_nav`` defaults to the ``Usuarios`` item - every screen of that
    module declares it - and a view outside the module (``MyProfileView``)
    passes its own value. Either way the highlight is an exact-match
    reflection of one value, never a URL heuristic (ADR 0006).
    """
    user = cast(User, request.user)
    return {
        "sidebar_nav": sidebar_groups_for(user),
        "active_nav": active_nav,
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


@method_decorator(USER_LIST_PERMISSION, name="dispatch")
class UserDetailView(View):
    """Read-only detail of a manageable General User (ticket 04).

    Requires ``users.view``. The target guard (``_load_general_user``) 404s
    for non-General Users, superusers, Administrators and the actor.
    Displays identity fields, derived state badge, permission-aware actions
    and a revocation summary with optional audit author links.
    """

    def get(self, request: HttpRequest, pk: UUID) -> HttpResponse:
        """Render the detail screen for a manageable General User."""
        actor = cast(User, request.user)
        target = _load_general_user(pk, actor)
        status = user_status(target)

        # Permission checks for action buttons
        can_view = has_permission(actor, "users.view")
        can_update = has_permission(actor, "users.update")
        can_manage_permissions = has_permission(actor, "users.permissions")
        can_deactivate = has_permission(actor, "users.deactivate")
        can_view_audit = has_permission(actor, "audit.view")

        # Revocation summary with the optional audit author, in a constant
        # number of queries (shared with the permission-toggle screen).
        revocations = [
            {"codename": codename, **detail}
            for codename, detail in _revocation_details(target).items()
        ]

        context = {
            **_shell_context(request, f"Detalle de {target.get_full_name()}"),
            "target_user": target,
            "status": status,
            "can_view": can_view,
            "can_update": can_update,
            "can_manage_permissions": can_manage_permissions,
            "can_deactivate": can_deactivate,
            "can_view_audit": can_view_audit,
            "revocations": revocations,
            "has_revocations": bool(revocations),
        }
        return render(request, "accounts/user_detail.html", context)


VALID_TOGGLE_ACTIONS: frozenset[str] = frozenset({"activate", "deactivate"})
VALID_TOGGLE_SCOPES: frozenset[str] = frozenset({"list", "detail"})


def _user_toggle_flash(was_active: bool, is_active: bool) -> str:
    """Compose the inline detail-area message for a toggle POST.

    A no-op POST is not an error and does not write or audit anything, but
    still needs to say so - the button exists precisely because the row
    already reflected the opposite state, and a repeated click deserves a
    truthful confirmation rather than silence.
    """
    if was_active and not is_active:
        return "Usuario desactivado."
    if not was_active and is_active:
        return "Usuario reactivado."
    return (
        "El usuario ya se encontraba inactivo, no hay cambios."
        if not is_active
        else "El usuario ya se encontraba activo, no hay cambios."
    )


def _user_row_action_context(actor: User) -> dict[str, bool]:
    """The four permission flags the row template branches on."""
    return {
        "can_view": has_permission(actor, "users.view"),
        "can_update": has_permission(actor, "users.update"),
        "can_manage_permissions": has_permission(actor, "users.permissions"),
        "can_deactivate": has_permission(actor, "users.deactivate"),
    }


@method_decorator(USER_DEACTIVATE_PERMISSION, name="dispatch")
class UserStatusToggleView(View):
    """POST-only activate/deactivate endpoint for a General User (ticket 07).

    Requires ``users.deactivate``. The target guard (``_load_general_user``)
    resolves first, so a request for a missing or non-manageable user is a
    404 regardless of anything else in the payload; only then are
    ``action``/``scope`` validated (400) and the matching service called.
    Both state changes run through the idempotent service functions, so a
    same-state POST neither writes nor audits. ``scope`` selects which
    fragment is re-rendered: the shared row (``list``) or the detail status
    area with an inline confirmation message (``detail``).
    """

    def get(self, request: HttpRequest, pk: UUID) -> HttpResponse:
        """Reject GET with the allowed-method header, never 200."""
        del request, pk
        return HttpResponseNotAllowed(["POST"])

    def post(self, request: HttpRequest, pk: UUID) -> HttpResponse:
        """Process an activate/deactivate toggle for one General User."""
        actor = cast(User, request.user)
        target = _load_general_user(pk, actor)
        action = request.POST.get("action", "")
        scope = request.POST.get("scope", "")
        if action not in VALID_TOGGLE_ACTIONS:
            return HttpResponseBadRequest("Acción no válida.")
        if scope not in VALID_TOGGLE_SCOPES:
            return HttpResponseBadRequest("Alcance no válido.")

        was_active = target.is_active
        target = (
            deactivate_user(target, actor=actor)
            if action == "deactivate"
            else activate_user(target, actor=actor)
        )

        if scope == "list":
            target = (
                general_user_queryset(actor=actor)
                .filter(pk=target.pk)
                .annotate(revoked_count=Count("permission_overrides"))
                .get()
            )
            context = {
                "row": UserListRow(user=target, status=user_status(target)),
                **_user_row_action_context(actor),
            }
            return render(request, "accounts/_user_row.html", context)

        context = {
            "target_user": target,
            "status": user_status(target),
            "can_deactivate": has_permission(actor, "users.deactivate"),
            "status_flash": _user_toggle_flash(was_active, target.is_active),
        }
        return render(request, "accounts/_user_detail_status.html", context)


@method_decorator(USER_CREATE_PERMISSION, name="dispatch")
class UserCreateView(View):
    """Create a new General User (Vendor) via invitation (ticket 05).

    Requires ``users.create``. Renders a form with Nombre, Apellido and Correo
    (all required, email unique). No password, group or permission fields.
    On success, creates the user via ``create_general_user`` (active, unusable
    password, assigned to ``Usuario general`` group, ``USER_CREATED`` audit)
    and PRGs to the detail screen with a success message.
    """

    def get(self, request: HttpRequest) -> HttpResponse:
        """Render the create-user form."""
        context = {
            **_shell_context(request, "Nuevo usuario"),
            "form": UserCreateForm(),
        }
        return render(request, "accounts/user_create.html", context)

    def post(self, request: HttpRequest) -> HttpResponse:
        """Process the create-user form."""
        actor = cast(User, request.user)
        form = UserCreateForm(request.POST)
        if form.is_valid():
            user = create_general_user(
                email=form.cleaned_data["email"],
                first_name=form.cleaned_data["first_name"],
                last_name=form.cleaned_data["last_name"],
                actor=actor,
            )
            messages.success(
                request,
                f"Usuario {user.get_full_name()} creado correctamente. "
                "Está en estado 'Invitación pendiente'.",
            )
            return redirect("accounts:users_detail", pk=user.pk)
        context = {
            **_shell_context(request, "Nuevo usuario"),
            "form": form,
        }
        return render(request, "accounts/user_create.html", context)


USER_EMAIL_DUPLICATE_MESSAGE = (
    "Ya existe un usuario registrado con este correo electrónico."
)


class UserCreateForm(forms.Form):
    """Form for creating a new General User (invitation flow).

    Validates required Nombre, Apellido and unique Correo. No password field;
    the service sets an unusable password. Every validation message names the
    field it belongs to (UIX-090), so the Administrator can scan a rejected
    form without reading the same generic sentence three times.
    """

    first_name = forms.CharField(
        label="Nombre",
        max_length=150,
        required=True,
        error_messages={"required": "El nombre es obligatorio."},
        widget=forms.TextInput(
            attrs={
                "class": INPUT_CLASS,
                "autofocus": True,
                "autocomplete": "given-name",
                "placeholder": "Nombre del usuario",
            }
        ),
    )
    last_name = forms.CharField(
        label="Apellido",
        max_length=150,
        required=True,
        error_messages={"required": "El apellido es obligatorio."},
        widget=forms.TextInput(
            attrs={
                "class": INPUT_CLASS,
                "autocomplete": "family-name",
                "placeholder": "Apellido del usuario",
            }
        ),
    )
    email = forms.EmailField(
        label="Correo electrónico",
        required=True,
        error_messages={
            "required": "El correo electrónico es obligatorio.",
            "invalid": "Ingresa un correo electrónico válido.",
        },
        widget=forms.EmailInput(
            attrs={
                "class": INPUT_CLASS,
                "autocomplete": "email",
                "placeholder": "usuario@ejemplo.com",
            }
        ),
    )

    def clean_email(self) -> str:
        """Ensure the email is unique."""
        email = str(self.cleaned_data["email"]).strip().lower()
        if User.objects.filter(email__iexact=email).exists():
            raise forms.ValidationError(USER_EMAIL_DUPLICATE_MESSAGE)
        return email

    def clean_first_name(self) -> str:
        """Ensure first_name is not blank after stripping."""
        value = str(self.cleaned_data["first_name"]).strip()
        if not value:
            raise forms.ValidationError("El nombre es obligatorio.")
        return value

    def clean_last_name(self) -> str:
        """Ensure last_name is not blank after stripping."""
        value = str(self.cleaned_data["last_name"]).strip()
        if not value:
            raise forms.ValidationError("El apellido es obligatorio.")
        return value


class UserUpdateForm(UserCreateForm):
    """Form for editing a General User's identity fields (ticket 06).

    Reuses the create form's three fields and name cleaners unchanged. Only
    Nombre, Apellido and Correo are editable and they are preloaded from the
    target. Password, group, permissions and state (``is_active``) are never
    form fields, so a tampered POST carrying them is ignored by binding and
    can never change them from this screen - the service
    ``update_general_user`` forces the privilege flags and never rewrites
    ``is_active``.

    ``instance`` is the persisted target only to exclude it from the
    email-uniqueness check; the form never persists through the model.
    """

    def __init__(
        self,
        *args: Any,
        instance: User | None = None,
        **kwargs: Any,
    ) -> None:
        """Bind the form and remember the target for the uniqueness check."""
        super().__init__(*args, **kwargs)
        self.instance = instance

    def clean_email(self) -> str:
        """Ensure the email is unique among Users other than the target."""
        email = str(self.cleaned_data["email"]).strip().lower()
        duplicates = User.objects.filter(email__iexact=email)
        if self.instance is not None:
            duplicates = duplicates.exclude(pk=self.instance.pk)
        if duplicates.exists():
            raise forms.ValidationError(USER_EMAIL_DUPLICATE_MESSAGE)
        return email


@method_decorator(USER_UPDATE_PERMISSION, name="dispatch")
class UserUpdateView(View):
    """Edit a General User's identity fields (ticket 06).

    Requires ``users.update`` (the backend is the barrier; the "Editar"
    button in the detail page is only a convenience affordance). The shared
    target guard (``_load_general_user``) 404s for anything that is not a
    manageable General User - Administrators, superusers, the actor and
    unknown UUIDs alike. GET preloads Nombre/Apellido/Correo; POST persists
    them through ``update_general_user`` and then PRGs to the detail screen
    with a success message. A tampered POST carrying ``is_active``,
    ``is_staff``/``is_superuser`` or group/permission fields is ignored -
    those are not form fields, and the service forces the privilege flags
    while never touching ``is_active``. Invalid submissions re-render the
    same page with inline errors, values preserved.
    """

    def get(self, request: HttpRequest, pk: UUID) -> HttpResponse:
        """Render the edit form preloaded with the target's current values."""
        target = _load_general_user(pk, cast(User, request.user))
        return self._render(
            request,
            target,
            UserUpdateForm(
                instance=target,
                initial=_user_form_initial(target),
            ),
        )

    def post(self, request: HttpRequest, pk: UUID) -> HttpResponse:
        """Persist the edit and PRG, or re-render with inline form errors."""
        target = _load_general_user(pk, cast(User, request.user))
        form = UserUpdateForm(request.POST, instance=target)
        if not form.is_valid():
            return self._render(request, target, form)
        update_general_user(
            target,
            email=form.cleaned_data["email"],
            first_name=form.cleaned_data["first_name"],
            last_name=form.cleaned_data["last_name"],
            actor=cast(User, request.user),
        )
        messages.success(request, "Usuario actualizado correctamente.")
        return redirect("accounts:users_detail", pk=target.pk)

    @staticmethod
    def _render(
        request: HttpRequest, target: User, form: UserUpdateForm
    ) -> HttpResponse:
        """Render the update page for GET or a rejected POST."""
        return render(
            request,
            "accounts/user_update.html",
            {
                **_shell_context(request, "Editar usuario"),
                "target_user": target,
                "form": form,
            },
        )


def _user_form_initial(target: User) -> dict[str, str]:
    """Return the target's editable identity values for form preloading."""
    return {
        "first_name": target.first_name,
        "last_name": target.last_name,
        "email": target.email,
    }


@method_decorator(USER_LIST_PERMISSION, name="dispatch")
class UserActivationView(View):
    """Share a General User's activation link (ticket 08).

    Requires ``users.view`` (same gate as the detail screen that links here).
    The target guard (``_load_general_user``) 404s for non-manageable users.
    A target who already has a usable password no longer needs activation,
    and an inactive target must be reactivated first - both cases PRG back
    to the detail screen with an informative message. Only a user in the
    ``pending_invitation`` state gets the link screen.

    The link is minted exclusively from Django's own reset machinery
    (``default_token_generator`` + the ``password_reset_confirm`` URL), so
    there is exactly one token format in the system and no parallel flow.
    Expiry is derived from ``settings.PASSWORD_RESET_TIMEOUT`` at request
    time rather than hardcoded, so a change to the setting is reflected
    here without code edits.
    """

    def get(self, request: HttpRequest, pk: UUID) -> HttpResponse:
        """Render the activation-link screen for a manageable General User."""
        actor = cast(User, request.user)
        target = _load_general_user(pk, actor)
        status = user_status(target)
        if status is not UserStatus.PENDING_INVITATION:
            if status is UserStatus.INACTIVE:
                messages.info(
                    request,
                    f"{target.get_full_name()} está inactivo. "
                    "Reactívalo antes de compartir un enlace de activación.",
                )
            else:
                messages.info(
                    request,
                    f"{target.get_full_name()} ya tiene una contraseña activa.",
                )
            return redirect("accounts:users_detail", pk=target.pk)

        uidb64 = urlsafe_base64_encode(force_bytes(target.pk))
        token = default_token_generator.make_token(target)
        reset_path = reverse(
            "accounts:password_reset_confirm", kwargs={"uidb64": uidb64, "token": token}
        )
        context = {
            **_shell_context(request, "Enlace de activación"),
            "target_user": target,
            "activation_url": request.build_absolute_uri(reset_path),
            "expires_in": _humanize_seconds(settings.PASSWORD_RESET_TIMEOUT),
        }
        return render(request, "accounts/user_activation.html", context)


def _humanize_seconds(seconds: int) -> str:
    """Render a duration in seconds as a short Spanish human phrase.

    Chosen to degrade gracefully: exact days/hours/minutes read most
    naturally, but any residue falls back to seconds rather than
    inventing a rounded "about" phrasing.
    """
    if seconds % DAY_IN_SECONDS == 0:
        days = seconds // DAY_IN_SECONDS
        return f"{days} día" if days == 1 else f"{days} días"
    if seconds % 3600 == 0:
        hours = seconds // 3600
        return f"{hours} hora" if hours == 1 else f"{hours} horas"
    if seconds % 60 == 0:
        minutes = seconds // 60
        return f"{minutes} minuto" if minutes == 1 else f"{minutes} minutos"
    return f"{seconds} segundos"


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
        """Dispatch by account state after a successful login.

        The destination is decided from the authenticated principal, not from
        a ``next`` parameter: the technical superuser is sent to Django Admin
        (the only surface they may reach), every business principal to the
        role-aware hub. See ``login_destination``.
        """
        destination = login_destination(cast(User, self.request.user))
        return reverse_lazy(destination)  # type: ignore[return-value]

    def form_invalid(self, _form: AuthenticationForm) -> HttpResponse:
        """Report every authentication failure identically.

        One message for all failure modes on purpose. Django's
        authentication backend already refuses an inactive user, so
        branching here to say "your account is deactivated" would only
        add a way to enumerate which addresses are registered.
        """
        messages.error(self.request, "Correo o contraseña incorrectos.")
        return redirect("accounts:login")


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
    form_class = PasswordResetRequestForm
    success_url = reverse_lazy("accounts:password_reset_done")

    def form_valid(self, form: PasswordResetForm) -> HttpResponse:
        """Send the reset mail with the current company identity.

        Django's view only knows ``site_name``; the subject and body read the
        same ``company`` object the screens use, so a deployment that changes
        ``COMPANY_NAME`` never sends mail branded with the technical project
        name. Resolving it per request keeps ``override_settings`` and a
        runtime restart behaving the same way.
        """
        self.extra_email_context = {"company": company_identity()}
        return super().form_valid(form)


def _has_field_error(
    form: SetPasswordForm[User] | None,
    field_name: str,
    code: str,
) -> bool:
    """Return whether a bound field carries the requested error code.

    The code, never the localized sentence, is the language-independent
    signal the templates need.
    """
    if form is None or not form.is_bound:
        return False
    return any(error.code == code for error in form[field_name].errors.as_data())


def _has_password_mismatch(form: SetPasswordForm[User] | None) -> bool:
    """Return whether a bound set-password form rejected the pair as unequal."""
    return _has_field_error(form, "new_password2", "password_mismatch")


def _has_password_error(form: SetPasswordForm[User] | None) -> bool:
    """Return whether the new password field has any own error.

    The reset help line is replaced by the field's error message for every
    rule, not only the minimum length (BUG-115 / UIX-123). A mismatch is
    deliberately not included: it belongs to the confirmation field and the
    new password itself is valid.
    """
    if form is None or not form.is_bound:
        return False
    return bool(form["new_password1"].errors)


class PasswordResetConfirmView(auth_views.PasswordResetConfirmView):
    """Shared public confirmation view for reset and activation links.

    This one endpoint serves both the "forgot password" flow and the
    invitation activation link the Administrator hands out (the same token
    format is used on purpose, so there is no second flow to maintain). Two
    deliberate deviations from Django's view:

    - ``get_user`` treats an inactive account as an invalid link, so a
      deactivated Vendor can never finish activation or reset while
      blocked. Token validity, expiry, the standard password form and
      single-use behavior are all inherited untouched.
    - A successful save records exactly one ``USER_UPDATED`` audit row for
      the ``password`` field, carrying no old/new value - the plaintext and
      the hash are never stored. Wrapped in the same transaction as the
      save, so a failed audit rolls the password change back. Opening the
      page or failing validation writes nothing.
    """

    template_name = "accounts/password_reset_confirm.html"
    form_class = AccountSetPasswordForm
    success_url = reverse_lazy("accounts:password_reset_complete")

    def get_user(self, uidb64: str) -> User | None:
        """Resolve the token's user, treating inactive accounts as invalid."""
        user = super().get_user(uidb64)
        if user is not None and not user.is_active:
            return None
        return user

    def get_context_data(self, **kwargs: Any) -> dict[str, Any]:
        """Expose the pair flag, the policy help line and its suppression.

        The confirmation field owns the mismatch message; the template uses
        ``password_mismatch`` to paint the new-password field red as well,
        without duplicating the sentence. The one-line policy help is hidden
        while the new password has any own error, so the error message
        replaces the guidance instead of coexisting with it (BUG-115 /
        UIX-123). A mismatch is not one of those errors: the new password is
        valid and the sentence belongs to the confirmation field.
        """
        context = super().get_context_data(**kwargs)
        form = context.get("form")
        context["password_mismatch"] = _has_password_mismatch(form)
        context["password_help_text"] = PASSWORD_HELP_TEXT
        context["password_min_length"] = MIN_PASSWORD_LENGTH
        context["password_min_length_message"] = minimum_length_message()
        context["hide_password_help"] = _has_password_error(form)
        return context

    def form_valid(self, form: SetPasswordForm[User]) -> HttpResponse:
        """Persist the new password and audit it atomically."""
        target = cast(User, self.user)
        with transaction.atomic():
            response = super().form_valid(form)
            log_action(
                user=target,
                action=AuditLog.Action.USER_UPDATED,
                entity_type=USER_ENTITY_TYPE,
                entity_id=target.pk,
                field="password",
                old_value=None,
                new_value=None,
            )
        return response


class DashboardView(LoginRequiredMixin, View):
    """Role-aware post-login hub (``/panel/``).

    Every authenticated User lands here after login. Administrators (an
    active superuser or a member of the Administrador group) get the
    dashboard with cross-domain metrics and the module grid; everyone else
    gets the Vendor operational workspace. Both pages are driven entirely
    by the Ticket 12 permission state via ``nav_items_for`` - the global
    aggregates are computed only for the administrator branch, so a Vendor
    never receives metrics they are not allowed to see. The Vendor branch's
    data reads are its own personal day summary (``vendor_day_summary``) and,
    when it holds ``sales.create``, the preview of its in-progress Sale Cart
    (``cart_preview``): the first is a single-domain ``sales`` read of the
    Vendor's own Sales gated by ``sales.view_own``; the second is one Client
    query and an approximate sum of the cart's already-accepted prices, never
    a price resolution. Neither is a cross-company aggregate, and neither runs
    without its permission.

    The Administrator branch also honours ``?periodo=hoy|7dias|mes``. The
    parameter is resolved here (the closed list lives in ``reports``) and
    handed to the section composition point ``dashboard_sections``, which
    reads the viewer's effective permissions and computes only the sections
    they may see; it never reaches the Vendor branch, so sending one is not a
    way around the role gate.

    This view is also the screen that decides the query budget of its own GET
    (dashboard query budget): it makes the role decision and reads the
    effective permissions **once**, then hands both to the three consumers
    that would otherwise re-read them (the sidebar, the module grid and the
    section composition point). The state cannot change inside one
    synchronous render, so the hand-over can never show a different answer
    than a second read would.
    """

    login_url = "accounts:login"

    def get(self, request: HttpRequest) -> HttpResponse:
        """Render the appropriate hub page for the authenticated user."""
        user = cast(User, request.user)
        administrator = can_access_admin_dashboard(user)
        # The role decision and the effective permissions are read once and
        # handed over; emptying the set for an inactive account is each
        # consumer's own rule (they all gate on ``is_active``), so the
        # hand-over never becomes a way around it.
        effective = get_effective_permissions(user)
        context: dict[str, Any] = {
            "user": user,
            "sidebar_nav": sidebar_groups_for(
                user, effective=effective, administrator=administrator
            ),
        }
        if administrator:
            period = resolve_period(request.GET.get("periodo"))
            context["active_nav"] = "accounts:dashboard"
            context["admin_nav"] = nav_items_for(
                user, ADMIN_MODULE_NAV, effective=effective
            )
            context["period"] = period
            context["period_choices"] = PERIOD_CHOICES
            sections = dashboard_sections(user, period, effective=effective)
            context["sections"] = sections
            # The period chips tell the fragment endpoint whether this page
            # already has a chart (BUG-112/UIX-118): with one, only the trend
            # data is replaced; without one, the whole trend card is inserted.
            context["chart_state"] = bool(
                sections.trend is not None and sections.trend.has_sales
            )
            # The sidebar badge reuses the section's two alert counters when
            # this page computed them, so the shell does not pay a second
            # inventory read on the full GET. Handing the number over is safe
            # because the section exists only for an ``inventory.view``
            # holder, exactly like the navigation entry the badge lives on.
            if sections.inventory is not None:
                context["inventory_alert_count"] = sections.inventory.alert_count
            context["page_title"] = "Panel de administración"
            return render(request, "reports/dashboard.html", context)
        # The Vendor workspace is Inicio: its own role-gated sidebar entry is
        # the one highlighted here (vendor-home ticket 02). Before it renders,
        # the server looks for the actor's unresolved confirmation attempts
        # without consulting the previous session or localStorage (ADR 0017):
        # only a pending result blocks, because its original request may still
        # be running. A confirmed attempt is a finished sale and never blocks
        # navigation (UIX-070), so the hub sends the Vendor to the recovery
        # screen only while the outcome is genuinely unknown.
        blocked = blocking_confirmation_attempt(user)
        if blocked is not None:
            return redirect("sales:resolve_confirmation", pk=blocked.pk)
        # The Home's one contextual card (UIX-041): when the session holds an
        # in-progress Sale Cart, the Vendor must see it before "Nueva venta",
        # not discover it only by opening the flow. It is gated by
        # ``sales.create`` because both its actions - continue and discard -
        # belong to the Vendor who may register Sales. The read is the shared
        # session accessor, so a foreign or expired cart is dropped under the
        # same rule as every other cart touch; the preview itself is one
        # Client query and no price resolution.
        if user.is_active and "sales.create" in effective:
            cart_read = read_owned_cart(request.session, actor_id=user.pk)
            if cart_read.foreign_dropped:
                messages.error(request, FOREIGN_CART_MESSAGE)
            if cart_read.cart is not None:
                context["active_cart"] = cart_preview(cart_read.cart)
        # A discard on this same screen marks the local recovery copy as spent
        # and redirects here; consuming the flag on the page that renders next
        # is what lets the shell's script remove the mirror (ADR 0017). An
        # inactive principal has no cart and no script to feed, and the direct
        # presentation-guard invocation may not carry a session at all.
        if user.is_active:
            context["cart_recovery_clear"] = take_recovery_copy_clear(request.session)
        context["active_nav"] = "accounts:dashboard"
        context["operational_nav"] = nav_items_for(
            user, OPERATIONAL_NAV, effective=effective
        )
        # The summary's gate is explicit: ``get_effective_permissions`` does not
        # empty an inactive account's set by itself, so the ``is_active`` check
        # is required, and a missing ``sales.view_own`` must skip the query
        # entirely - the card is absent, not an empty card with invented zeroes
        # (vendor-home UI spec, section 9).
        if user.is_active and "sales.view_own" in effective:
            context["day_summary"] = vendor_day_summary(user)
        # UIX-066: the Vendor Home owns its feedback order. Base suppresses its
        # top message region for this branch and the workspace renders the
        # flash block right below the greeting, with the success banner fading
        # after four seconds.
        context["messages_below_greeting"] = True
        context["page_title"] = "Inicio"
        return render(request, "accounts/workspace.html", context)


class DashboardPeriodsView(LoginRequiredMixin, View):
    """Return the in-place fragments for a dashboard period change.

    BUG-112/UIX-118: a period chip no longer swaps ``#main-content``. It asks
    for this endpoint, which renders the period summary (selector + sales
    cards), the two rankings and the trend data (or the whole trend slot when
    the page has no chart yet) as out-of-band swaps. The chart card and its
    canvas stay in the document, so the same Chart.js instance is updated in
    place by the data block's bootstrap.

    The endpoint is an Administrator-only fragment: it answers ``403`` for a
    Vendor or any account outside the dashboard role, and every section still
    goes through ``dashboard_sections`` so the effective-permission matrix is
    the same one the full page uses. It is a GET-only, read-only render; it
    never writes and carries no shell.

    ``chart=1`` describes the **current** page (a chart is already mounted)
    and chooses between the data-only trend swap and replacing the whole
    trend slot. The destination's own chart presence is recomputed here for
    the next chip URLs; a period without a trend (Hoy) replaces the slot with
    an empty hidden element.
    """

    login_url = "accounts:login"

    def get(self, request: HttpRequest) -> HttpResponse:
        """Render the period fragment for an authenticated Administrator."""
        user = cast(User, request.user)
        if not can_access_admin_dashboard(user):
            return HttpResponseForbidden()
        effective = get_effective_permissions(user)
        period = resolve_period(request.GET.get("periodo"))
        sections = dashboard_sections(user, period, effective=effective)
        context: dict[str, Any] = {
            "period": period,
            "period_choices": PERIOD_CHOICES,
            "sections": sections,
            "chart_before": request.GET.get("chart") == "1",
            "chart_state": bool(
                sections.trend is not None and sections.trend.has_sales
            ),
        }
        return render(request, "reports/_period_fragment.html", context)


MY_PROFILE_ACTIVE_NAV = "accounts:my_profile"
MY_PROFILE_PAGE_TITLE = "Mi perfil"

#: The profile's acknowledgement block uses the shared transient banner
#: (UIX-124): it gains the close control, keeps the icon/text row centered and
#: fades a success after four seconds while an informational no-change notice
#: stays until dismissed.
PROFILE_MESSAGE_AUTO_DISMISS_MS = 4000

#: Confirmation for a real identity change and the informative acknowledgement
#: for a submission identical to the persisted values. The no-op still reaches
#: ``update_own_profile`` (which writes and audits nothing) but the screen must
#: not claim an update that did not happen.
PROFILE_IDENTITY_UPDATED_MESSAGE = "Datos personales actualizados correctamente."
PROFILE_IDENTITY_UNCHANGED_MESSAGE = "No hubo cambios en tus datos personales."

#: The email-change help text keyed by the account's derived role. Only the two
#: roles that must ask someone with authority get an instruction: a superuser
#: can change their own email through Django Admin, and a User with no role has
#: no Administrator to point at. The text is derived from ``account_role``, so
#: the screen never invents a role.
EMAIL_CHANGE_HELP_BY_ROLE: dict[str, str] = {
    "Usuario general": "Para cambiar tu correo, contacta a tu Administrador.",
    "Administrador": "Para cambiar tu correo, contacta a un superusuario.",
}

#: The hidden discriminator that tells the screen's two cards apart on the one
#: URL. A payload whose ``form`` value is neither identity nor password is a
#: 400: the screen never guesses which card a submission meant.
PROFILE_FORM_FIELD = "form"
PROFILE_IDENTITY_FORM = "identity"
PROFILE_PASSWORD_FORM = "password"


def _profile_initial(user: User) -> dict[str, str]:
    """Return the actor's own editable name values for form preloading."""
    return {"first_name": user.first_name, "last_name": user.last_name}


def _unbound_password_form(user: User) -> ProfilePasswordChangeForm:
    """Return a fresh, unbound password-change form for ``user``.

    Built directly rather than through ``FormView.get_form()``: on an
    identity POST the request carries data, so ``get_form()`` would bind the
    password form to it and the card the user never submitted would arrive
    with bogus errors. Only the discriminator decides which form is bound.
    """
    return ProfilePasswordChangeForm(user=user)


class MyProfileView(LoginRequiredMixin, auth_views.PasswordChangeView):
    """Self-service "Mi perfil" identity and password screen (ADR 0013).

    Available to any authenticated User - it is a capability of every active
    account, not a catalog permission, so it is deliberately **not** gated by
    ``require_catalog_permission`` and adds nothing to the catalog. The
    read-only block shows Nombre, Apellido, Correo and Rol (derived through
    ``account_role``); the write paths edit the caller's own Nombre and
    Apellido through ``update_own_profile`` and rotate the caller's own
    password through ``ProfilePasswordChangeForm``, a ``PasswordChangeForm``
    subclass that validates Nueva contraseña before Confirmar (UIX-124).

    Reusing ``PasswordChangeView`` buys the native mechanics without its page:
    ``get_form`` supplies the current User and ``form.save()`` plus
    ``update_session_auth_hash`` keep the current session while every other
    session is invalidated (their stored auth hash no longer matches). The
    view adds ``LoginRequiredMixin`` because the installed
    ``PasswordChangeView`` does not require authentication on its own.

    Both cards live on one URL behind a hidden ``form`` discriminator
    (``identity`` | ``password``); a missing or unknown value is a 400 that
    writes and audits nothing. On GET both forms are unbound; on a rejected
    POST the submitted one is bound with its errors and the other is left
    unbound. Neither write path touches email, state, privileges, groups or
    permissions, and the edit target is always the User in session, never a
    value submitted in the request.
    """

    template_name = "accounts/my_profile.html"
    form_class = ProfilePasswordChangeForm
    success_url = reverse_lazy("accounts:my_profile")
    login_url = "accounts:login"

    def post(self, request: HttpRequest, *args: Any, **kwargs: Any) -> HttpResponse:
        """Dispatch on the hidden discriminator, or 400 when it is invalid.

        A missing or unknown ``form`` value answers 400 without reaching
        either write path, so a stray POST can never change a password or a
        name by accident.
        """
        discriminator = request.POST.get(PROFILE_FORM_FIELD)
        if discriminator == PROFILE_IDENTITY_FORM:
            return self._post_identity(request)
        if discriminator == PROFILE_PASSWORD_FORM:
            return super().post(request, *args, **kwargs)
        return HttpResponseBadRequest("Formulario no válido.")

    def form_valid(self, form: PasswordChangeForm) -> HttpResponse:
        """Persist the password and its audit row atomically, then PRG.

        The password save and its single ``USER_UPDATED`` row
        (``field="password"``, no old/new value) run inside one
        ``transaction.atomic()``: a failed audit write rolls the password
        change back and surfaces, so a rotated password never exists without
        its event. ``update_session_auth_hash`` is Django's own mechanism for
        carrying the current session across the change.
        """
        target = cast(User, self.request.user)
        with transaction.atomic():
            form.save()
            log_action(
                user=target,
                action=AuditLog.Action.USER_UPDATED,
                entity_type=USER_ENTITY_TYPE,
                entity_id=target.pk,
                field="password",
                old_value=None,
                new_value=None,
            )
        update_session_auth_hash(self.request, target)
        messages.success(self.request, "Contraseña actualizada correctamente.")
        messages.info(
            self.request, "Por seguridad, se cerraron tus otras sesiones activas."
        )
        return redirect(self.get_success_url())

    def form_invalid(self, form: PasswordChangeForm) -> HttpResponse:
        """Re-render the page with only the submitted password form bound."""
        return self.render_to_response(self.get_context_data(form=form))

    def get_context_data(
        self,
        *,
        identity_form: ProfileIdentityForm | None = None,
        **kwargs: Any,
    ) -> dict[str, Any]:
        """Build the full-page context for a GET or a rejected POST.

        The inherited ``get`` renders through here with the password form in
        ``kwargs["form"]`` (unbound, since a GET carries no data), and
        ``form_invalid`` passes the rejected password form the same way.
        Whichever form is not supplied stays unbound, so a single submission
        never shows the other card's phantom errors.

        The password card consumes the same validation order and flags as the
        reset screen (UIX-124), with the rules in a standalone, always-visible
        block (UIX-126): the bullet list comes from the environment's effective
        validators and ``password_mismatch`` paints both fields without
        duplicating the sentence.
        """
        actor = cast(User, self.request.user)
        role = account_role(actor)
        password_form = kwargs.get("form")
        resolved_password_form = (
            password_form
            if password_form is not None
            else _unbound_password_form(actor)
        )
        return {
            **_shell_context(
                self.request, MY_PROFILE_PAGE_TITLE, active_nav=MY_PROFILE_ACTIVE_NAV
            ),
            "profile_user": actor,
            "role": role,
            "email_help": EMAIL_CHANGE_HELP_BY_ROLE.get(role, ""),
            "form": (
                identity_form
                if identity_form is not None
                else ProfileIdentityForm(initial=_profile_initial(actor))
            ),
            "password_form": resolved_password_form,
            "password_mismatch": _has_password_mismatch(resolved_password_form),
            "password_requirements": password_validators_help_texts(),
            "password_min_length": MIN_PASSWORD_LENGTH,
            "password_min_length_message": minimum_length_message(),
            "messages_auto_dismiss_ms": PROFILE_MESSAGE_AUTO_DISMISS_MS,
        }

    def _post_identity(self, request: HttpRequest) -> HttpResponse:
        """Persist the actor's own names and PRG, or re-render with errors."""
        actor = cast(User, request.user)
        form = ProfileIdentityForm(request.POST)
        if not form.is_valid():
            return self.render_to_response(self.get_context_data(identity_form=form))
        first_name = form.cleaned_data["first_name"]
        last_name = form.cleaned_data["last_name"]
        changed = first_name != actor.first_name or last_name != actor.last_name
        update_own_profile(
            actor,
            first_name=first_name,
            last_name=last_name,
            actor=actor,
        )
        if changed:
            messages.success(request, PROFILE_IDENTITY_UPDATED_MESSAGE)
        else:
            # The service is already a write-free, audit-free no-op; the
            # screen still acknowledges the submission, but as information
            # rather than claiming an update that never happened (UIX-124).
            messages.info(request, PROFILE_IDENTITY_UNCHANGED_MESSAGE)
        return redirect("accounts:my_profile")


PERMISSION_TOGGLE_FEEDBACK: dict[str, str] = {
    "revoke": "Permiso revocado",
    "restore": "Permiso restaurado",
}


@method_decorator(USER_PERMISSIONS_PERMISSION, name="dispatch")
class UserPermissionsView(View):
    """Permission toggles for one General User (ticket 09).

    Requires ``users.permissions``; the target guard (``_load_general_user``)
    404s for non-General Users, superusers, Administrators and the actor, so
    an access failure is always 403 and a non-manageable target always 404.

    GET renders exactly the six ``GENERAL_USER_ELIGIBLE_PERMISSIONS`` rows as
    revoke/restore switches. POST accepts only ``revoke``/``restore`` (there is
    no ``grant``: restoring is the exact inverse of revoking); with the HTMX
    header it answers the affected row fragment for an ``outerHTML`` swap,
    otherwise it PRG-redirects with a flash message. Both writes flow through
    the permission services, which own the transition, the audit row and the
    self-protection guards.
    """

    def get(self, request: HttpRequest, pk: UUID) -> HttpResponse:
        """Render the six eligible toggle rows for the target."""
        actor = cast(User, request.user)
        target = _load_general_user(pk, actor)
        context = {
            **_shell_context(request, f"Permisos de {target.get_full_name()}"),
            "target_user": target,
            "sections": _permission_rows_by_section(_permission_toggle_rows(target)),
        }
        return render(request, "accounts/user_permissions.html", context)

    def post(self, request: HttpRequest, pk: UUID) -> HttpResponse:
        """Apply one revoke/restore toggle, swapping the row or PRG-redirecting."""
        actor = cast(User, request.user)
        target = _load_general_user(pk, actor)
        form = PermissionActionForm(request.POST)
        if not form.is_valid():
            return HttpResponseBadRequest("Solicitud de acción de permiso inválida.")
        codename = form.cleaned_data["permission"]
        action = form.cleaned_data["action"]
        try:
            if action == "revoke":
                clear_user_permission(target, codename, actor=actor)
            else:
                restore_user_permission(target, codename, actor=actor)
        except (
            PermissionNotInCatalogError,
            PermissionNotEligibleForGroupError,
        ) as exc:
            return HttpResponseBadRequest(str(exc))
        except PermissionManagementNotAllowedError as exc:
            return HttpResponseForbidden(str(exc))

        feedback = PERMISSION_TOGGLE_FEEDBACK[action]
        if _is_htmx(request):
            context = {
                "target_user": target,
                "row": _permission_toggle_row(target, codename, feedback=feedback),
            }
            return render(request, "accounts/_user_permission_row.html", context)

        messages.success(request, feedback)
        return redirect("accounts:user_permissions", pk=pk)
