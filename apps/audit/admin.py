"""Django Admin configuration for the audit domain.

The AuditLog is strictly read-only from Django Admin: no add, no
change, no delete - only browsing, filtering, and searching the
immutable trail (ADR 0002, NFR-006). Filters cover action,
entity_type, user, and date range; ``entity_id`` is searchable so an
Administrator can query the history of a single entity efficiently,
matching the composite ``(entity_type, entity_id)`` index.

Permission model: the catalog ``audit.view`` permission (checked through
``apps.accounts.permissions.has_permission``, which honors effective groups,
direct grants, revoke overrides, and the superuser bypass) gates the
read-only views.
"""

from __future__ import annotations

from django.contrib import admin
from django.http import HttpRequest

from apps.accounts.permissions import has_permission
from apps.audit.models import AuditLog


@admin.register(AuditLog)
class AuditLogAdmin(admin.ModelAdmin):  # type: ignore[type-arg]
    """Read-only browsable audit log.

    ``ModelAdmin`` is generic in django-stubs but not subscriptable at
    runtime in Django 6.1, so the ``type-arg`` diagnostic cannot be
    satisfied with real syntax without a TypeError; the ignore is required.
    """

    list_display = (
        "created_at",
        "user",
        "action",
        "entity_type",
        "entity_id",
        "field",
        "old_value",
        "new_value",
    )
    list_filter = (
        "action",
        "entity_type",
        "user",
        ("created_at", admin.DateFieldListFilter),
    )
    search_fields = ("entity_id",)
    date_hierarchy = "created_at"
    list_select_related = ("user",)
    ordering = ("-created_at",)
    readonly_fields = (
        "id",
        "user",
        "action",
        "entity_type",
        "entity_id",
        "field",
        "old_value",
        "new_value",
        "created_at",
    )

    def has_add_permission(self, request: HttpRequest) -> bool:
        """AuditLog is append-only through the service; no add UI exists."""
        del request
        return False

    def has_change_permission(
        self,
        request: HttpRequest,
        obj: AuditLog | None = None,
    ) -> bool:
        """AuditLog rows are immutable; nothing may be edited."""
        del request, obj
        return False

    def has_delete_permission(
        self,
        request: HttpRequest,
        obj: AuditLog | None = None,
    ) -> bool:
        """AuditLog rows are immutable; nothing may be deleted."""
        del request, obj
        return False

    def has_view_permission(
        self,
        request: HttpRequest,
        obj: AuditLog | None = None,
    ) -> bool:
        """Allow viewing only with the catalog ``audit.view`` permission.

        The effective-value check goes through the accounts permission
        service so it honors Groups, direct grants, revoke overrides, and
        the superuser bypass; the standard model permission
        (``audit.view_auditlog``) cannot express those three-way states.
        Vendors without ``audit.view`` can never browse the audit trail.

        Args:
            request: The request being authorized.
            obj: Ignored; the permission is model-wide.

        Returns:
            True if the user may browse the audit log.
        """
        del obj
        user = request.user
        if not user.is_authenticated:
            return False
        return has_permission(user, "audit.view")
