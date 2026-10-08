"""Django Admin configuration for the Product model.

Administration of the product catalog: search by name/code, listing and
filtering by activation state, and photo upload. Products are only ever
soft-deactivated, never physically deleted (BR-009). Both the individual
delete route (``delete_model``) and the bulk delete route
(``delete_queryset``) delegate to ``deactivate_product``, and the exposed
"Delete selected" action is replaced by explicit "Desactivar" (deactivate)
and "Reactivar" (reactivate) actions so the UI does not communicate a
physical deletion that does not occur.

Per AGENTS.md section 3, admin writes for ``Product`` route through the
``products`` services so business rules and audit records stay in the
service layer: ``ProductAdmin.save_model`` delegates creation to
``create_product`` and edits to ``update_product``, and the activation
actions delegate to ``deactivate_product`` / ``activate_product``.

The active/inactive state is not edited directly from the form
(``is_active`` is read-only); it changes only through the explicit
actions, which delegate to the ``products`` services so business rules
and audit records stay in the service layer.
"""

from __future__ import annotations

from typing import cast

from django import forms
from django.contrib import admin, messages
from django.contrib.admin.options import Action, ActionLocation
from django.db.models import QuerySet
from django.http import HttpRequest, HttpResponseRedirect
from django.urls import reverse

from apps.accounts.models import User
from apps.accounts.permissions import CatalogPermissionAdminMixin
from apps.products.models import Product
from apps.products.services import (
    activate_product,
    create_product,
    deactivate_product,
    update_product,
)


@admin.action(description="Desactivar productos seleccionados")
def deactivate_selected(
    _modeladmin: ProductAdmin,
    request: HttpRequest,
    queryset: QuerySet[Product],
) -> None:
    """Soft-deactivate the selected Products (BR-009).

    Iterates the selection and delegates to the ``deactivate_product``
    service so business rules and audit records (PRODUCT_DEACTIVATED)
    live in the service layer, not in the admin. Deactivation is
    reversible, so no confirmation page is needed.
    """
    actor = cast(User, request.user)
    for product in queryset:
        deactivate_product(product, actor=actor)


@admin.action(description="Reactivar productos seleccionados")
def activate_selected(
    _modeladmin: ProductAdmin,
    request: HttpRequest,
    queryset: QuerySet[Product],
) -> None:
    """Re-activate the selected Products.

    Iterates the selection and delegates to the ``activate_product``
    service so business rules and audit records (PRODUCT_ACTIVATED)
    live in the service layer, not in the admin. Reactivation is explicit
    and reversible, so no confirmation page is needed.
    """
    actor = cast(User, request.user)
    for product in queryset:
        activate_product(product, actor=actor)


@admin.register(Product)
class ProductAdmin(CatalogPermissionAdminMixin, admin.ModelAdmin):  # type: ignore[type-arg]
    """Admin for managing the snack product catalog.

    Admin access is gated on the ``products.*`` catalog codenames via
    ``CatalogPermissionAdminMixin`` so the Administrador group's permissions
    (not Django's auto model perms) decide who reaches the module. Delete
    routes through the services as a soft deactivation.

    ``ModelAdmin`` is generic in django-stubs but not subscriptable at
    runtime in Django 6.1, so the ``type-arg`` diagnostic cannot be
    satisfied with real syntax without a TypeError; the ignore is required.
    """

    model = Product
    catalog_view_codename = "products.view"
    catalog_add_codename = "products.create"
    catalog_change_codename = "products.update"
    catalog_delete_codename = "products.deactivate"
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

    def save_model(
        self,
        request: HttpRequest,
        obj: Product,
        _form: forms.ModelForm,  # type: ignore[type-arg]
        change: bool,
    ) -> None:
        """Route Product creation and edits through the services.

        New products go through ``create_product``; edits go through
        ``update_product``, which records one PRODUCT_UPDATED row per
        changed field. On add, the form's own ``obj`` is reused as the
        instance so the persisted row and the form instance share the same
        UUIDv7 ``pk``. ``obj.photo`` may be an empty ``FieldFile``; only a
        real uploaded file is passed on to the service.
        """
        photo = obj.photo.file if obj.photo else None
        if change:
            # ``obj`` holds the NEW form-bound values, so the persisted row
            # must be re-fetched - otherwise update_product diffs each field
            # against the same NEW value and emits zero PRODUCT_UPDATED rows.
            persisted = Product.objects.get(pk=obj.pk)
            update_product(
                persisted,
                name=obj.name,
                code=obj.code,
                description=obj.description,
                photo=photo,
                actor=cast(User, request.user),
            )
            return
        created = create_product(
            name=obj.name,
            code=obj.code,
            description=obj.description,
            photo=photo,
            actor=cast(User, request.user),
        )
        obj.pk = created.pk
        obj.created_at = created.created_at
        obj.is_active = created.is_active

    def delete_model(self, request: HttpRequest, obj: Product) -> None:
        """Deactivate a single Product instead of deleting it (BR-009).

        Routed through ``deactivate_product`` so the semantic
        PRODUCT_DEACTIVATED audit record is emitted with the acting
        Administrator.
        """
        deactivate_product(obj, actor=cast(User, request.user))

    def delete_queryset(
        self,
        request: HttpRequest,
        queryset: QuerySet[Product],
    ) -> None:
        """Deactivate multiple Products instead of deleting them (BR-009).

        Kept as a safety net even though ``delete_selected`` is hidden, so
        no code path physically deletes. Each deactivation emits its own
        PRODUCT_DEACTIVATED record with the acting Administrator.
        """
        actor = cast(User, request.user)
        for product in queryset:
            deactivate_product(product, actor=actor)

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
