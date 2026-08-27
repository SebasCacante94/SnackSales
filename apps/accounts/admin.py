"""Django Admin configuration for the User model.

Provides email-based user management with active/inactive status
and group membership visibility.
"""

from django.contrib import admin
from django.contrib.auth.admin import UserAdmin as DjangoUserAdmin

from apps.accounts.models import User


@admin.register(User)
class UserAdmin(DjangoUserAdmin):
    """Admin for the custom User model with email as the primary field."""

    model = User
    list_display = (
        "email",
        "first_name",
        "last_name",
        "is_active",
        "is_staff",
        "get_groups",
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

    def get_groups(self, obj: User) -> str:  # noqa: D102
        return ", ".join(g.name for g in obj.groups.all()) or "-"

    get_groups.short_description = "Grupos"  # type: ignore[attr-defined]
