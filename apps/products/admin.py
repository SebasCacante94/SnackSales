"""Django Admin configuration for the Product model.

Administration of the product catalog: search by name/code, listing and
filtering by activation state, and photo upload. Products are only ever
soft-deactivated, never physically deleted (BR-009). Both the individual
delete route (``delete_model``) and the bulk delete route
(``delete_queryset``) delegate to ``deactivate_product``, and the exposed
"Delete selected" action is replaced by explicit "Desactivar" (deactivate)
and "Reactivar" (reactivate) actions so the UI does not communicate a
physical deletion that does not occur.

The active/inactive state is not edited directly from the form
(``is_active`` is read-only); it changes only through the explicit
actions, which delegate to the ``products`` services so future audit
wiring stays in the service layer.
"""

from django.contrib import admin, messages
from django.contrib.admin.options import Action, ActionLocation
from django.db.models import QuerySet
from django.http import HttpRequest, HttpResponseRedirect
from django.urls import reverse

from apps.products.models import Product
from apps.products.services import activate_product, deactivate_product


@admin.action(description="Desactivar productos seleccionados")
def deactivate_selected(
    _modeladmin: "ProductAdmin",
    _request: HttpRequest,
    queryset: QuerySet[Product],
) -> None:
    """Soft-deactivate the selected Products (BR-009).

    Iterates the selection and delegates to the ``deactivate_product``
    service so business rules and future audit wiring live in the service
    layer, not in the admin. Deactivation is reversible, so no confirmation
    page is needed.
    """
    for product in queryset:
        deactivate_product(product)


@admin.action(description="Reactivar productos seleccionados")
def activate_selected(
    _modeladmin: "ProductAdmin",
    _request: HttpRequest,
    queryset: QuerySet[Product],
) -> None:
    """Re-activate the selected Products.

    Iterates the selection and delegates to the ``activate_product``
    service so business rules and future audit wiring live in the service
    layer, not in the admin. Reactivation is explicit and reversible, so no
    confirmation page is needed.
    """
    for product in queryset:
        activate_product(product)


@admin.register(Product)
class ProductAdmin(admin.ModelAdmin):  # type: ignore[type-arg]
    """Admin for managing the snack product catalog.

    ``ModelAdmin`` is generic in django-stubs but not subscriptable at
    runtime in Django 6.1, so the ``type-arg`` diagnostic cannot be
    satisfied with real syntax without a TypeError; the ignore is required.
    """

    model = Product
    list_display = ("name", "code", "is_active", "created_at")
    list_filter = ("is_active",)
    search_fields = ("name", "code")
    readonly_fields = ("created_at", "is_active")
    actions = (deactivate_selected, activate_selected)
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

    def get_actions(
        self,
        request: HttpRequest,
        action_location: ActionLocation = ActionLocation.CHANGE_LIST,
    ) -> dict[str, Action | None]:
        """Expose the activation actions instead of physically deleting.

        :class:`delete_selected` is removed because it labels the bulk
        operation as "Delete" and its success message as "deleted", which
        is factually wrong for a soft deactivation. Remove the guard so a
        physically-deleting action is never offered to the Administrator;
        state changes flow through the explicit deactivate/reactivate
        actions instead.
        """
        actions = super().get_actions(request, action_location)
        actions.pop("delete_selected", None)
        return actions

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
        disuse. Kept as a safety net even though ``delete_selected`` is
        hidden, so no code path physically deletes.
        """
        for product in queryset:
            deactivate_product(product)

    def response_delete(
        self,
        request: HttpRequest,
        obj_display: str,
        _obj_id: str,  # type: ignore[override]  # Django stubs assume int PKs; Product uses UUID7 (FR-026).
    ) -> HttpResponseRedirect:
        """Return an accurate success message after individual deactivation.

        The default response says the object "was deleted successfully",
        which is misleading because the row survives a soft deactivation.
        """
        self.message_user(
            request,
            f"El producto '{obj_display}' fue desactivado (no eliminado).",
            messages.SUCCESS,
        )
        return HttpResponseRedirect(
            reverse(f"admin:{self.opts.app_label}_{self.opts.model_name}_changelist")
        )
