"""Django Admin configuration for the Client model.

Administration of the client catalog: search by name/code, listing and
filtering by activation state, and assignment of PriceLists. Clients are
only ever soft-deactivated, never physically deleted. Both the individual
delete route (``delete_model``) and the bulk delete route
(``delete_queryset``) delegate to ``deactivate_client``, and the exposed
"Delete selected" action is replaced by explicit "Desactivar" (deactivate)
and "Reactivar" (reactivate) actions so the UI does not communicate a
physical deletion that does not occur.

The active/inactive state is not edited directly from the form
(``is_active`` is read-only); it changes only through the explicit
actions, which delegate to the ``customers`` services so future audit
wiring stays in the service layer.

Price list assignment is done via the FK field in the form - the default
list is pre-selected for new clients via the form's initial data.
"""

from typing import Any

from django import forms
from django.contrib import admin, messages
from django.contrib.admin.options import Action, ActionLocation
from django.db.models import QuerySet
from django.http import HttpRequest, HttpResponseRedirect
from django.urls import reverse

from apps.customers.models import Client
from apps.customers.services import (
    activate_client,
    assign_client_pricelist,
    create_client,
    deactivate_client,
    update_client,
)
from apps.pricing.models import PriceList


@admin.action(description="Desactivar clientes seleccionados")
def deactivate_selected(
    _modeladmin: "ClientAdmin",
    _request: HttpRequest,
    queryset: QuerySet[Client],
) -> None:
    """Soft-deactivate the selected Clients.

    Iterates the selection and delegates to the ``deactivate_client``
    service so business rules and future audit wiring live in the service
    layer, not in the admin. Deactivation is reversible, so no confirmation
    page is needed.
    """
    for client in queryset:
        deactivate_client(client)


@admin.action(description="Reactivar clientes seleccionados")
def activate_selected(
    _modeladmin: "ClientAdmin",
    _request: HttpRequest,
    queryset: QuerySet[Client],
) -> None:
    """Re-activate the selected Clients.

    Iterates the selection and delegates to the ``activate_client``
    service so business rules and future audit wiring live in the service
    layer, not in the admin. Reactivation is explicit and reversible, so no
    confirmation page is needed.
    """
    for client in queryset:
        activate_client(client)


@admin.register(Client)
class ClientAdmin(admin.ModelAdmin):  # type: ignore[type-arg]
    """Admin for managing the client catalog.

    ``ModelAdmin`` is generic in django-stubs but not subscriptable at
    runtime in Django 6.1, so the ``type-arg`` diagnostic cannot be
    satisfied with real syntax without a TypeError; the ignore is required.
    """

    model = Client
    list_display = (
        "display_name",
        "code",
        "municipality",
        "department",
        "price_list",
        "is_active",
        "created_at",
    )
    list_filter = ("is_active", "price_list", "department", "municipality")
    search_fields = (
        "business_name",
        "first_name",
        "second_name",
        "first_last_name",
        "second_last_name",
        "code",
        "nit",
        "phone",
    )
    readonly_fields = ("created_at", "is_active")
    actions = (deactivate_selected, activate_selected)
    fieldsets = (
        (
            "Datos del establecimiento",
            {
                "fields": (
                    "business_name",
                    "code",
                    "phone",
                    "address",
                    "municipality",
                    "department",
                    "contact_info",
                    "nit",
                )
            },
        ),
        (
            "Datos del propietario / contacto",
            {
                "fields": (
                    "first_name",
                    "second_name",
                    "first_last_name",
                    "second_last_name",
                )
            },
        ),
        (
            "Configuración",
            {
                "fields": (
                    "price_list",
                    "is_active",
                )
            },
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

    def get_form(
        self,
        request: HttpRequest,
        obj: Client | None = None,
        change: bool = False,
        **kwargs: Any,
    ) -> type["forms.ModelForm[Client]"]:
        """Pre-select the default PriceList for new clients."""
        form = super().get_form(request, obj, change, **kwargs)
        if obj is None:
            default_list = PriceList.objects.filter(is_default=True).first()
            if default_list:
                form.base_fields["price_list"].initial = default_list
        return form

    def save_model(
        self,
        _request: HttpRequest,
        obj: Client,
        _form: forms.ModelForm,  # type: ignore[type-arg]
        change: bool,
    ) -> None:
        """Create or update a Client through the service layer.

        Routes writes through ``create_client`` / ``update_client`` so
        business rules (non-blank name, default PriceList assignment) and
        future audit wiring live in the service layer.

        Price list reassignment is an explicit commercial operation handled
        by ``assign_client_pricelist``.
        """
        if change:
            # Handle price list reassignment explicitly if it changed
            if "price_list" in _form.changed_data:
                assign_client_pricelist(obj, obj.price_list)
            update_client(
                obj,
                business_name=obj.business_name,
                first_name=obj.first_name,
                second_name=obj.second_name,
                first_last_name=obj.first_last_name,
                second_last_name=obj.second_last_name,
                code=obj.code,
                phone=obj.phone,
                address=obj.address,
                municipality=obj.municipality,
                department=obj.department,
                contact_info=obj.contact_info,
                nit=obj.nit,
            )
        else:
            # For new clients, use the service with all fields
            created = create_client(
                business_name=obj.business_name,
                first_name=obj.first_name,
                second_name=obj.second_name,
                first_last_name=obj.first_last_name,
                second_last_name=obj.second_last_name,
                code=obj.code,
                phone=obj.phone,
                address=obj.address,
                municipality=obj.municipality,
                department=obj.department,
                contact_info=obj.contact_info,
                nit=obj.nit,
                price_list=obj.price_list,
            )
            # Copy the persisted instance's PK and other fields back to obj
            # so the admin continues with the correct object
            obj.pk = created.pk
            obj.created_at = created.created_at
            obj.is_active = created.is_active

    def delete_model(self, _request: HttpRequest, obj: Client) -> None:
        """Deactivate a single Client instead of deleting it.

        Django enforces this signature; the request is unused because
        deactivation needs no actor context yet (audit wiring is a later
        ticket). It is underscore-prefixed to reflect the intentional
        disuse.
        """
        deactivate_client(obj)

    def delete_queryset(
        self,
        _request: HttpRequest,
        queryset: QuerySet[Client],
    ) -> None:
        """Deactivate multiple Clients instead of deleting them.

        Django enforces this signature; the request is unused because
        deactivation needs no actor context yet (audit wiring is a later
        ticket). It is underscore-prefixed to reflect the intentional
        disuse. Kept as a safety net even though ``delete_selected`` is
        hidden, so no code path physically deletes.
        """
        for client in queryset:
            deactivate_client(client)

    def response_delete(
        self,
        request: HttpRequest,
        obj_display: str,
        _obj_id: str,  # type: ignore[override]  # Django stubs assume int PKs; Client uses UUID7 (FR-026).
    ) -> HttpResponseRedirect:
        """Return an accurate success message after individual deactivation.

        The default response says the object "was deleted successfully",
        which is misleading because the row survives a soft deactivation.
        """
        self.message_user(
            request,
            f"El cliente '{obj_display}' fue desactivado (no eliminado).",
            messages.SUCCESS,
        )
        return HttpResponseRedirect(
            reverse(f"admin:{self.opts.app_label}_{self.opts.model_name}_changelist")
        )
