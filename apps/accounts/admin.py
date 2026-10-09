"""Django Admin configuration for the User model.

Provides email-based user management with active/inactive status and group
membership visibility. Per AGENTS.md section 3, every admin write routes
through the ``accounts`` services so business rules and audit wiring stay
in the service layer:

- Creation goes through ``create_user`` (emits ``USER_CREATED``).
- Scalar edits (email, first/last name) are diffed against the persisted
  row by ``update_user`` and emit ``USER_UPDATED`` per changed field.
- ``is_staff`` / ``is_superuser`` toggles are diffed by ``update_user``
  and emit ``PERMISSION_CHANGED`` per changed field.
- Group / user_permission membership changes in ``save_related`` go
  through ``apply_user_permissions`` (emits one ``PERMISSION_CHANGED`` row
  per group or permission).
- ``is_active`` toggles never go through the raw form field: they route
  through ``activate_user`` / ``deactivate_user`` (emitting the semantic
  ``USER_ACTIVATED`` / ``USER_DEACTIVATED`` events).
- Physical deletion redirects to soft deactivation - Users are never
  deleted (BR-009; also, physical deletion would violate the immutable
  AuditLog rows that reference the user).
"""

from typing import Any, cast

from django import forms
from django.contrib import admin, messages
from django.contrib.admin.options import Action, ActionLocation
from django.contrib.auth.admin import UserAdmin as DjangoUserAdmin
from django.db.models import QuerySet
from django.http import HttpRequest, HttpResponseRedirect
from django.urls import reverse

from apps.accounts.models import User
from apps.accounts.permissions import CatalogPermissionAdminMixin
from apps.accounts.services import (
    PRIVILEGE_FIELDS,
    activate_user,
    apply_user_permissions,
    create_user,
    deactivate_user,
    update_user,
)


@admin.action(description="Desactivar usuarios seleccionados")
def deactivate_selected(
    _modeladmin: "UserAdmin",
    request: HttpRequest,
    queryset: QuerySet[User],
) -> None:
    """Soft-deactivate the selected Users through the service.

    Iterates the selection and delegates to ``deactivate_user`` so business
    rules and audit wiring live in the service layer, not in the admin.
    Deactivation is reversible, so no confirmation page is needed.
    """
    for user in queryset:
        deactivate_user(user, actor=cast(User, request.user))


@admin.action(description="Reactivar usuarios seleccionados")
def activate_selected(
    _modeladmin: "UserAdmin",
    request: HttpRequest,
    queryset: QuerySet[User],
) -> None:
    """Re-activate the selected Users through the service.

    Iterates the selection and delegates to ``activate_user`` so business
    rules and audit wiring live in the service layer, not in the admin.
    """
    for user in queryset:
        activate_user(user, actor=cast(User, request.user))


@admin.action(description="Ver y gestionar permisos del usuario")
def manage_user_permissions(
    _modeladmin: "UserAdmin",
    request: HttpRequest,
    queryset: QuerySet[User],
) -> HttpResponseRedirect | None:
    """Redirect to the permission-management screen for exactly one User.

    An admin action may return an HttpResponse, which Django uses directly
    as the response. A single selected User is sent to the custom
    ``accounts:user_permissions`` screen; any other selection size is
    rejected with an error message rather than guessing at intent.
    """
    if queryset.count() != 1:
        messages.error(
            request,
            "Seleccione exactamente un usuario para gestionar sus permisos.",
        )
        return None
    return HttpResponseRedirect(
        reverse("accounts:user_permissions", args=[str(queryset.get().pk)])
    )


@admin.register(User)
class UserAdmin(CatalogPermissionAdminMixin, DjangoUserAdmin):  # type: ignore[type-arg]
    """Admin for the custom User model with email as the primary field.

    Admin access is gated on the ``users.*`` catalog codenames via
    ``CatalogPermissionAdminMixin`` so the Administrador group's permissions
    (not Django's auto model perms) decide who reaches the module. Physical
    delete maps to ``users.deactivate``: the delete hooks only ever
    soft-deactivate (``delete_model``/``delete_queryset``), so the catalog's
    "deactivate" verb is the correct gate.

    ``UserAdmin`` is generic in django-stubs but not subscriptable at
    runtime in Django 6.1, so the ``type-arg`` diagnostic cannot be
    satisfied with real syntax without a TypeError; the ignore is required.
    """

    model = User
    catalog_view_codename = "users.view"
    catalog_add_codename = "users.create"
    catalog_change_codename = "users.update"
    catalog_delete_codename = "users.deactivate"
    list_display = (
        "email",
        "first_name",
        "last_name",
        "is_active",
        "is_staff",
        "get_groups_display",
    )
    list_filter = ("is_active", "is_staff", "groups")
    search_fields = ("email", "first_name", "last_name")
    ordering = ("email",)
    actions = (deactivate_selected, activate_selected, manage_user_permissions)
    readonly_fields = ("last_login", "date_joined")

    fieldsets = (
        (None, {"fields": ("email", "password")}),
        (
            "Información personal",
            {"fields": ("first_name", "last_name")},
        ),
        (
            "Permisos",
            {
                "fields": (
                    "is_active",
                    "is_staff",
                    "is_superuser",
                    "groups",
                    "user_permissions",
                ),
            },
        ),
        (
            "Fechas importantes",
            {"fields": ("last_login", "date_joined")},
        ),
    )
    add_fieldsets = (
        (
            None,
            {
                "classes": ("wide",),
                "fields": (
                    "email",
                    "first_name",
                    "last_name",
                    "password1",
                    "password2",
                    "is_active",
                    "is_staff",
                ),
            },
        ),
    )

    def get_queryset(self, request: HttpRequest) -> QuerySet[User]:
        """Optimize query to fetch groups in a single query (prevents N+1)."""
        return super().get_queryset(request).prefetch_related("groups")

    def get_fieldsets(self, request: HttpRequest, obj: User | None = None) -> Any:
        """Hide the privilege flags from non-superuser Administrators.

        ``is_staff`` / ``is_superuser`` are only changeable by a superuser
        (enforced in ``update_user``); a non-superuser Administrator should
        not even be offered fields they can never save. Filtering them out
        here removes them from both the change form and the add form (Django
        builds the add form from ``add_fieldsets`` through this same hook),
        and from the bound form too, so a crafted POST carrying those keys
        is ignored rather than tripping the service guard. This is
        complementary to - never a replacement for - the service boundary.
        """
        fieldsets = super().get_fieldsets(request, obj)
        if request.user.is_superuser:
            return fieldsets
        return tuple(
            (
                name,
                {
                    **options,
                    "fields": tuple(
                        field
                        for field in options["fields"]
                        if field not in PRIVILEGE_FIELDS
                    ),
                },
            )
            for name, options in fieldsets
        )

    @admin.display(description="Grupos")
    def get_groups_display(self, obj: User) -> str:
        """Return a comma-separated string of groups assigned to the user."""
        return ", ".join(g.name for g in obj.groups.all()) or "-"

    def get_actions(
        self,
        request: HttpRequest,
        action_location: ActionLocation = ActionLocation.CHANGE_LIST,
    ) -> dict[str, Action | None]:
        """Expose the activation actions instead of physically deleting.

        Users are soft-deactivated, never deleted (BR-009), so the
        physically-deleting ``delete_selected`` is never offered: state
        changes flow through the explicit deactivate/reactivate actions.
        """
        actions = super().get_actions(request, action_location)
        actions.pop("delete_selected", None)
        return actions

    def save_model(
        self,
        request: HttpRequest,
        obj: User,
        _form: forms.ModelForm,  # type: ignore[type-arg]
        change: bool,
    ) -> None:
        """Route User creation and edits through the services with audit.

        On add, ``form`` is the ``AdminUserCreationForm`` whose
        ``save(commit=False)`` already encrypted ``obj.password``; the
        service persists that exact instance (so the route never halves the
        write into a raw ``obj.save()``).

        On change, the submitted values are diffed against the persisted
        row by ``update_user``, which records each field change
        individually (``USER_UPDATED`` for identity fields,
        ``PERMISSION_CHANGED`` for ``is_staff`` / ``is_superuser``). An
        ``is_active`` toggle is never saved here - it is routed through
        ``activate_user``/``deactivate_user`` so the semantic audit event
        is emitted exactly once. Submitting an unchanged record performs
        neither a write nor an audit row.

        The persisted row is re-fetched because the form-bound ``obj``
        already carries the new values; passing it straight to the service
        would make every field look unchanged and emit no rows.
        """
        actor = cast(User, request.user)
        if not change:
            create_user(
                instance=obj,
                email=obj.email,
                first_name=obj.first_name,
                last_name=obj.last_name,
                is_active=obj.is_active,
                is_staff=obj.is_staff,
                is_superuser=obj.is_superuser,
                actor=actor,
            )
            return

        persisted = User.objects.get(pk=obj.pk)
        update_user(
            persisted,
            email=obj.email,
            first_name=obj.first_name,
            last_name=obj.last_name,
            is_staff=obj.is_staff,
            is_superuser=obj.is_superuser,
            actor=actor,
        )
        if persisted.is_active != obj.is_active:
            if obj.is_active:
                activate_user(persisted, actor=actor)
            else:
                deactivate_user(persisted, actor=actor)
            obj.is_active = persisted.is_active

    def save_related(
        self,
        request: HttpRequest,
        form: forms.ModelForm,  # type: ignore[type-arg]
        _formsets: list[Any],
        _change: bool,
    ) -> None:
        """Apply M2M membership changes through the service, which audits them.

        Group and user-permission memberships are the effective-permission
        vector (Django groups + user_permissions, BR-010), so each add/remove
        is recorded by ``apply_user_permissions`` as a ``PERMISSION_CHANGED``
        row with field ``group.<name>`` or ``permission.<codename>``. On
        creation the memberships fold into the single ``USER_CREATED`` record
        (the add form exposes no membership fields).
        """
        target_group_names = {
            group.name for group in form.cleaned_data.get("groups", ())
        }
        target_permission_codenames = {
            permission.codename
            for permission in form.cleaned_data.get("user_permissions", ())
        }
        apply_user_permissions(
            user=form.instance,
            target_group_names=target_group_names,
            target_permission_codenames=target_permission_codenames,
            actor=cast(User, request.user),
        )

    def delete_model(self, request: HttpRequest, obj: User) -> None:
        """Deactivate a single User instead of deleting it (BR-009).

        Django enforces this signature; the user is soft-deactivated through
        the service so the semantic ``USER_DEACTIVATED`` event is recorded
        and nothing is physically removed.
        """
        deactivate_user(obj, actor=cast(User, request.user))

    def delete_queryset(
        self,
        request: HttpRequest,
        queryset: QuerySet[User],
    ) -> None:
        """Deactivate multiple Users instead of deleting them (BR-009).

        Kept as a safety net even though ``delete_selected`` is hidden, so
        no code path physically deletes a User (which would also trip the
        immutable AuditLog rows referencing them).
        """
        actor = cast(User, request.user)
        for user in queryset:
            deactivate_user(user, actor=actor)

    def response_delete(
        self,
        request: HttpRequest,
        obj_display: str,
        _obj_id: str,  # type: ignore[override]  # Django stubs assume int PKs; User uses UUID7 (FR-026).
    ) -> HttpResponseRedirect:
        """Return an accurate success message after individual deactivation.

        The default response says the object "was deleted successfully",
        which is misleading because the row survives a soft deactivation.
        """
        self.message_user(
            request,
            f"El usuario '{obj_display}' fue desactivado (no eliminado).",
            messages.SUCCESS,
        )
        return HttpResponseRedirect(
            reverse(f"admin:{self.opts.app_label}_{self.opts.model_name}_changelist")
        )
