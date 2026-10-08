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
actions, which delegate to the ``customers`` services so business rules
and audit records stay in the service layer.

Price list assignment is done via the FK field in the form - the default
list is pre-selected for new clients via the form's initial data.
"""

from __future__ import annotations

from typing import Any, cast
from urllib.parse import unquote

from django import forms
from django.contrib import admin, messages
from django.contrib.admin import helpers
from django.contrib.admin.exceptions import DisallowedModelAdminToField
from django.contrib.admin.options import (
    EMPTY_VALUE_STRING,
    IS_POPUP_VAR,
    SOURCE_MODEL_VAR,
    TO_FIELD_VAR,
    Action,
    ActionLocation,
)
from django.contrib.admin.utils import display_for_value, flatten_fieldsets
from django.core.exceptions import BadRequest, PermissionDenied, ValidationError
from django.db.models import QuerySet
from django.forms.formsets import all_valid
from django.http import HttpRequest, HttpResponseRedirect
from django.urls import reverse
from django.utils.translation import gettext as _

from apps.accounts.models import User
from apps.accounts.permissions import CatalogPermissionAdminMixin
from apps.customers.models import Client
from apps.customers.services import (
    activate_client,
    assign_client_pricelist,
    create_client,
    deactivate_client,
    update_client,
)
from apps.pricing.models import PriceList
from core.exceptions import SnackSalesError


@admin.action(description="Desactivar clientes seleccionados")
def deactivate_selected(
    _modeladmin: ClientAdmin,
    request: HttpRequest,
    queryset: QuerySet[Client],
) -> None:
    """Soft-deactivate the selected Clients.

    Iterates the selection and delegates to the ``deactivate_client``
    service so business rules and audit records (CLIENT_DEACTIVATED)
    live in the service layer, not in the admin. Deactivation is
    reversible, so no confirmation page is needed.
    """
    actor = cast(User, request.user)
    for client in queryset:
        deactivate_client(client, actor=actor)


@admin.action(description="Reactivar clientes seleccionados")
def activate_selected(
    _modeladmin: ClientAdmin,
    request: HttpRequest,
    queryset: QuerySet[Client],
) -> None:
    """Re-activate the selected Clients.

    Iterates the selection and delegates to the ``activate_client``
    service so business rules and audit records (CLIENT_ACTIVATED)
    live in the service layer, not in the admin. Reactivation is explicit
    and reversible, so no confirmation page is needed.
    """
    actor = cast(User, request.user)
    for client in queryset:
        activate_client(client, actor=actor)


@admin.register(Client)
class ClientAdmin(CatalogPermissionAdminMixin, admin.ModelAdmin):  # type: ignore[type-arg]
    """Admin for managing the client catalog.

    Admin access is gated on the ``customers.*`` catalog codenames via
    ``CatalogPermissionAdminMixin`` so the Administrador group's permissions
    (not Django's auto model perms) decide who reaches the module. Delete
    routes through the services as a soft deactivation.

    ``ModelAdmin`` is generic in django-stubs but not subscriptable at
    runtime in Django 6.1, so the ``type-arg`` diagnostic cannot be
    satisfied with real syntax without a TypeError; the ignore is required.
    """

    model = Client
    catalog_view_codename = "customers.view"
    catalog_add_codename = "customers.create"
    catalog_change_codename = "customers.update"
    catalog_delete_codename = "customers.deactivate"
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
    ) -> type[forms.ModelForm[Client]]:
        """Pre-select the default PriceList for new clients."""
        form = super().get_form(request, obj, change, **kwargs)
        if obj is None:
            default_list = PriceList.objects.filter(is_default=True).first()
            if default_list:
                form.base_fields["price_list"].initial = default_list
        return form

    def save_model(
        self,
        request: HttpRequest,
        obj: Client,
        form: forms.ModelForm,  # type: ignore[type-arg]
        change: bool,
    ) -> None:
        """Create or update a Client through the service layer.

        Routes writes through ``create_client`` / ``update_client`` /
        ``assign_client_pricelist`` so business rules (non-blank name,
        default PriceList assignment, active-target PriceList) and audit
        records (CLIENT_CREATED / CLIENT_UPDATED / CLIENT_PRICELIST_CHANGED)
        live in the service layer, never in the admin.

        On an edit, ``obj`` is the form-bound instance whose attributes
        already hold the NEW values (``ModelForm.save(commit=False)``
        mutates the loaded row before ``save_model`` runs), so the persisted
        row is re-fetched and passed to the services. Without that, the
        scalar differ in ``update_client`` would compare each field against
        the same NEW value and emit zero ``CLIENT_UPDATED`` rows. The
        re-fetched row also lets ``assign_client_pricelist`` compare the
        price_list against the real database state, making both the
        idempotency short-circuit and a genuine reassignment correct, and
        actually persists a real switch.

        Domain errors (``SnackSalesError`` subclasses) are mapped to a form
        error and raised as a ``ValidationError`` so the change form is
        re-rendered with a friendly message instead of an HTTP 500, while
        unexpected exceptions keep propagating (see ``_changeform_view``).
        """
        actor = cast(User, request.user)
        try:
            if change:
                persisted = Client.objects.get(pk=obj.pk)
                # Price list reassignment is an explicit commercial operation
                # handled by assign_client_pricelist, and update_client must
                # never touch price_list (its update_fields exclude it).
                if "price_list" in form.changed_data:
                    assign_client_pricelist(persisted, obj.price_list, actor=actor)
                update_client(
                    persisted,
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
                    actor=actor,
                )
            else:
                # For new clients, use the service with all fields.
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
                    actor=actor,
                )
                # Sync obj to the persisted, service-normalised instance so
                # the admin continues with the correct authoritative state
                # (pk, creation timestamp, active flag, and the resolved
                # price_list the service actually assigned).
                obj.pk = created.pk
                obj.created_at = created.created_at
                obj.is_active = created.is_active
                obj.price_list = created.price_list
        except SnackSalesError as exc:
            form.add_error(None, str(exc))
            raise ValidationError(str(exc)) from exc

    def _changeform_view(
        self,
        request: HttpRequest,
        object_id: str | None,
        form_url: str,
        extra_context: dict[str, Any] | None,
    ) -> Any:
        """Handle the Client change form, re-rendering on a rejected save.

        This mirrors Django 6.1's ``ModelAdmin._changeform_view`` (the
        docstring and flow are transcribed from ``django.contrib.admin.
        options``), with one deliberate change: when ``save_model`` rejects
        a write with a domain error, it converts it to a form error and
        raises a ``ValidationError``. Django Admin does not catch that from
        ``save_model``, so without this override it would surface as an HTTP
        500. Here the ``ValidationError`` is caught, the entered form data is
        preserved (the bound form carries the posted values plus the domain
        error inline), and the change form is re-rendered with HTTP 200.

        The binding ``transaction.atomic`` from ``changeform_view`` rolls
        back whatever the service may have written before raising, so no
        partial Client persists - the form data is preserved for
        re-submission. The service remains the single source of truth for
        the business rule; this only changes how its rejection is presented.

        This couples to Django's private ``_changeform_view`` internals,
        which is deliberate and contained here, and should be re-verified on
        a Django upgrade (same approach the ``pricing`` admin uses).
        """
        to_field = request.POST.get(TO_FIELD_VAR, request.GET.get(TO_FIELD_VAR))
        if to_field and not self.to_field_allowed(request, to_field):
            raise DisallowedModelAdminToField(
                f"The field {to_field} cannot be referenced."
            )

        if request.method == "POST" and "_saveasnew" in request.POST:
            object_id = None

        add = object_id is None

        if add:
            if not self.has_add_permission(request):
                raise PermissionDenied
            obj = None
        else:
            obj = self.get_object(request, unquote(str(object_id)), to_field)
            if not self.has_view_or_change_permission(request, obj):
                raise PermissionDenied
            if obj is None:
                # Deliberate transcription of a private django-stubs-untracked
                # ModelAdmin helper (Django 6.1); re-verify on upgrade.
                return self._get_obj_does_not_exist_redirect(  # type: ignore[attr-defined]
                    request, self.opts, str(object_id)
                )

        action_form = None
        # Private ModelAdmin helper (Django 6.1), not typed in django-stubs;
        # re-verify on upgrade.
        actions = self._get_actions_with_action_location(  # type: ignore[attr-defined]
            request, action_location=ActionLocation.CHANGE_FORM
        )
        if actions and not add:
            action_location = ActionLocation.CHANGE_FORM
            action_form = self.action_form(auto_id=None, prefix=action_location.value)
            action_form.fields[
                "action"
            ].choices = self._get_actions_with_action_location(  # type: ignore[attr-defined]
                request, action_location=action_location
            )

        fieldsets = self.get_fieldsets(request, obj)
        model_form_cls = self.get_form(
            request, obj, change=not add, fields=flatten_fieldsets(fieldsets)
        )

        if request.method == "POST":
            if (
                action_form
                and action_form["action"].html_name in request.POST
                and "_save" not in request.POST
                and "_continue" not in request.POST
                and "_addanother" not in request.POST
            ):
                selected = request.POST.getlist(helpers.ACTION_CHECKBOX_NAME)
                # obj is non-None here because this branch only runs when
                # ``not add``; transcribed from Django 6.1.
                if len(selected) != 1 or selected[0] != str(obj.pk):  # type: ignore[union-attr]
                    raise BadRequest
                queryset = self.get_queryset(request)
                if response := self.response_action(
                    request, queryset, action_location=ActionLocation.CHANGE_FORM
                ):
                    return response
                return HttpResponseRedirect(request.get_full_path())

            if not add and not self.has_change_permission(request, obj):
                raise PermissionDenied

            form = model_form_cls(request.POST, request.FILES, instance=obj)
            formsets, inline_instances = self._create_formsets(  # type: ignore[attr-defined]
                request,
                form.instance,
                change=not add,
            )
            form_validated = form.is_valid()
            if form_validated:
                new_object = self.save_form(request, form, change=not add)
            else:
                new_object = form.instance
            try:
                if all_valid(formsets) and form_validated:
                    # ``form`` is the generic ModelForm returned by
                    # ``get_form``; cast rather than diverge from Django 6.1.
                    self.save_model(request, new_object, form, not add)
                    self.save_related(request, form, formsets, not add)
                    change_message = self.construct_change_message(
                        request,
                        form,  # type: ignore[arg-type]
                        formsets,
                        add,
                    )
                    if add:
                        self.log_addition(request, new_object, change_message)
                        return self.response_add(request, new_object)
                    self.log_change(request, new_object, change_message)
                    return self.response_change(request, new_object)
                form_validated = False
            except ValidationError:
                # save_model mapped a domain error to form errors and raised;
                # fall through to re-render with the errors inline (the outer
                # transaction.atomic rolls back any partial service write).
                form_validated = False
        else:
            if add:
                initial = self.get_changeform_initial_data(request)
                form = model_form_cls(initial=initial)
                formsets, inline_instances = self._create_formsets(  # type: ignore[attr-defined]
                    request, form.instance, change=False
                )
            else:
                form = model_form_cls(instance=obj)
                formsets, inline_instances = self._create_formsets(  # type: ignore[attr-defined]
                    request, obj, change=True
                )

        if not add and not self.has_change_permission(request, obj):
            readonly_fields = flatten_fieldsets(fieldsets)
        else:
            # The two branches yield a heterogeneous sequence type; the union
            # is accepted by AdminForm at runtime (Django 6.1 transcription).
            readonly_fields = self.get_readonly_fields(request, obj)  # type: ignore[assignment]
        admin_form = helpers.AdminForm(
            form,
            list(fieldsets),  # type: ignore[arg-type]
            (
                self.get_prepopulated_fields(request, obj)
                if add or self.has_change_permission(request, obj)
                else {}
            ),
            readonly_fields,
            model_admin=self,
        )
        media = self.media + admin_form.media

        inline_formsets = self.get_inline_formsets(
            request, formsets, inline_instances, obj
        )
        for inline_formset in inline_formsets:
            media += inline_formset.media
        if action_form:
            media += action_form.media

        if add:
            title = _("Add %s")
        elif self.has_change_permission(request, obj):
            title = _("Change %s")
        else:
            title = _("View %s")
        context = {
            **self.admin_site.each_context(request),
            "title": title % self.opts.verbose_name,
            "subtitle": (
                display_for_value(str(obj), EMPTY_VALUE_STRING) if obj else None
            ),
            "adminform": admin_form,
            "object_id": object_id,
            "original": obj,
            "is_popup": (IS_POPUP_VAR in request.POST or IS_POPUP_VAR in request.GET),
            "source_model": request.GET.get(SOURCE_MODEL_VAR),
            "to_field": to_field,
            "media": media,
            "action_form": action_form,
            "action_checkbox_name": helpers.ACTION_CHECKBOX_NAME,
            "inline_admin_formsets": inline_formsets,
            "errors": helpers.AdminErrorList(form, formsets),
            "preserved_filters": self.get_preserved_filters(request),
        }

        if (
            request.method == "POST"
            and not form_validated
            and "_saveasnew" in request.POST
        ):
            context["show_save"] = False
            context["show_save_and_continue"] = False
            add = False

        context.update(extra_context or {})

        return self.render_change_form(
            request, context, add=add, change=not add, obj=obj, form_url=form_url
        )

    def delete_model(self, request: HttpRequest, obj: Client) -> None:
        """Deactivate a single Client instead of deleting it.

        Routed through ``deactivate_client`` so the semantic
        CLIENT_DEACTIVATED audit record is emitted with the acting
        Administrator.
        """
        deactivate_client(obj, actor=cast(User, request.user))

    def delete_queryset(
        self,
        request: HttpRequest,
        queryset: QuerySet[Client],
    ) -> None:
        """Deactivate multiple Clients instead of deleting them.

        Kept as a safety net even though ``delete_selected`` is hidden, so
        no code path physically deletes. Each deactivation emits its own
        CLIENT_DEACTIVATED record with the acting Administrator.
        """
        actor = cast(User, request.user)
        for client in queryset:
            deactivate_client(client, actor=actor)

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
