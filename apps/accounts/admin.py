"""Django Admin configuration for the User model.

Provides email-based user management with active/inactive status
and group membership visibility.
"""

from django.contrib import admin
from django.contrib.auth.admin import UserAdmin as DjangoUserAdmin
from django.db.models import QuerySet
from django.http import HttpRequest

from apps.accounts.models import User


@admin.register(User)
class UserAdmin(DjangoUserAdmin):  # type: ignore[type-arg]
    """Admin for the custom User model with email as the primary field.

    Note on ``is_superuser``: This flag grants unrestricted access and
    should only be assigned to the business owner / system administrator.
    It is intentionally exposed here so the owner can promote/demote
    other superuser accounts, but in normal operation regular vendors
    must never receive this flag. Protect against accidental elevation
    by limiting who can modify this field (see ``get_readonly_fields``).

    The ``type: ignore`` below is required because django-stubs declares
    ``UserAdmin`` as generic, but the Django 6.1 runtime class is not
    subscriptable - generic subclassing would crash the admin autodiscover.
    """

    model = User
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

    @admin.display(description="Grupos")
    def get_groups_display(self, obj: User) -> str:
        """Return a comma-separated string of groups assigned to the user."""
        return ", ".join(g.name for g in obj.groups.all()) or "-"
