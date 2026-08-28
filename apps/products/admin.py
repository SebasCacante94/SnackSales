"""Django Admin configuration for the Product model.

Provides product CRUD with photo upload, search by name/code, and soft
deactivation. Products are deactivated, never physically deleted
(BR-009), so both single and bulk delete routes through
``deactivate_product``.
"""

from django.contrib import admin
from django.db.models import QuerySet
from django.http import HttpRequest

from apps.products.models import Product
from apps.products.services import deactivate_product


@admin.register(Product)
class ProductAdmin(admin.ModelAdmin):  # type: ignore[type-arg]
    """Admin for managing the snack product catalog."""

    model = Product
    list_display = ("name", "code", "is_active", "created_at")
    list_filter = ("is_active",)
    search_fields = ("name", "code")
    readonly_fields = ("created_at",)
    fieldsets = (
        (
            None,
            {"fields": ("name", "code", "description", "photo", "is_active")},
        ),
        (
            "Fechas",
            {"fields": ("created_at",)},
        ),
    )

    def delete_model(self, _request: HttpRequest, obj: Product) -> None:
        """Deactivate a single Product instead of deleting it (BR-009).

        Django enforces this signature; the request is unused because
        deactivation needs no actor context yet (audit wiring is a later
        ticket). It is underscore-prefixed to reflect the intentional
        disuse.
        """
        deactivate_product(obj)

    def delete_queryset(
        self,
        _request: HttpRequest,
        queryset: QuerySet[Product],
    ) -> None:
        """Deactivate multiple Products instead of deleting them (BR-009).

        Django enforces this signature; the request is unused because
        deactivation needs no actor context yet (audit wiring is a later
        ticket). It is underscore-prefixed to reflect the intentional
        disuse.
        """
        for product in queryset:
            deactivate_product(product)
