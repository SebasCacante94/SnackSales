"""Django Admin configuration for the pricing domain.

Administration of price lists and their per-product prices. Product
prices are edited inline within each PriceList, and clients assigned to
each list are shown for impact assessment (spec-mvp.md user stories
20-26).

Per AGENTS.md section 3, admin writes for entities with business rules
must be routed through the ``pricing`` services. Here:

- ``save_model`` delegates list creation to ``create_pricelist`` and list
  editing to ``update_pricelist``, each enforcing the non-blank name rule
  and, on creation, the active-quota rule (a list is created only if fewer
  than ``MAX_ACTIVE_PRICELISTS`` active lists exist; the ``PriceListForm``
  pre-checks the quota so the add page shows an inline error, and the
  service is the authoritative backstop).
- The default (fallback) status is never edited from a form. ``is_default``
  is shown read-only (informational) on the change form. The *only* way to
  change which list is default is the explicit "Marcar como lista
  predeterminada" admin action, which delegates to ``set_default_pricelist``
  so promoting atomically un-sets the previous one (FR-014), accepts
  exactly one selected list, and rejects inactive lists with a clear
  message.
- Activation state (``is_active``) is also never edited from a form. It
  changes only through the explicit "Desactivar" and "Reactivar" actions,
  which delegate to ``deactivate_pricelist`` and ``activate_pricelist``.
  Those enforce the two absolute blockers (the default list cannot be
  deactivated; a list assigned to Clients cannot be deactivated) and the
  active quota, and the actions surface each rejection as an error message
  naming the reason.
- Physical deletion is not a supported operation here. The individual
  delete flows remain gated by the catalog codename ``price_lists.deactivate``.
  (``CatalogPermissionAdminMixin``) and every delete path delegates to
  ``deactivate_pricelist``: holders who use it only ever soft-deactivate,
  and the domain rejections (default list / lists with Clients) are
  surfaced by ``delete_view`` as error messages instead of 500s. The bulk
  ``delete_selected`` action is never offered; state changes must flow
  through the explicit desactivate/reactivate actions.
- Clients are never reassigned automatically: rejecting a deactivation of a
  list that has Clients does not touch their ``price_list`` assignment.
- PriceListItem inline writes are routed through the service layer via
  ``save_formset``: new items use ``add_pricelist_item``, edits use
  ``update_pricelist_item``, deletions use ``remove_pricelist_item``. This
  ensures all business rules (unique product per list, integer COP prices,
  minimum price) are enforced in the service, not the admin. The inline
  form rejects duplicate ``(price_list, product)`` entries with a friendly
  message (Django's built-in ``validate_unique`` driven by the unique
  ``(price_list, product)`` constraint), and rejects prices that are not
  whole COP pesos or that fall below ``MIN_PRICE`` with the same domain
  messages the services use, instead of surfacing a raw ``IntegrityError``,
  ``CheckConstraint`` failure, or a silent rounding. The unique constraint
  and the integer column are the real guarantees; the inline validation
  only reports them up front.
"""

from typing import Any, cast
from urllib.parse import unquote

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
from django.core.exceptions import BadRequest, PermissionDenied
from django.db.models import QuerySet
from django.forms import BaseInlineFormSet, IntegerField, ModelForm, ValidationError
from django.forms.formsets import all_valid
from django.http import HttpRequest, HttpResponseRedirect
from django.urls import reverse
from django.utils.translation import gettext as _

from apps.accounts.models import User
from apps.accounts.permissions import CatalogPermissionAdminMixin
from apps.pricing.exceptions import (
    PriceListMaxActiveError,
    PriceListNameRequiredError,
)
from apps.pricing.models import (
    MAX_ACTIVE_PRICELISTS,
    MIN_PRICE,
    PriceList,
    PriceListItem,
)
from apps.pricing.services import (
    activate_pricelist,
    add_pricelist_item,
    create_pricelist,
    deactivate_pricelist,
    remove_pricelist_item,
    set_default_pricelist,
    update_pricelist,
    update_pricelist_item,
)
from core.exceptions import SnackSalesError

NON_INTEGER_PRICE_MESSAGE = (
    "El precio debe ser un número entero de pesos (COP). No se permiten "
    "decimales ni centavos."
)
MINIMUM_PRICE_MESSAGE = (
    "El precio debe ser de al menos %(limit_value)s pesos (COP) enteros."
)


class PriceListForm(ModelForm):  # type: ignore[type-arg]
    """Admin form for PriceList.

    Validates the name invariant (FR-011-style) in ``clean_name`` so a blank
    or whitespace-only name produces a friendly inline error rather than
    a raised domain exception during ``save_model``.

    ``is_default`` and ``is_active`` are intentionally not editable fields
    here: the default flag changes only through the explicit admin action
    (which calls ``set_default_pricelist``) and activation state only
    through the explicit desactivate/reactivate actions, so both are
    removed from ``fields`` and displayed only as read-only informational
    data via ``PriceListAdmin.readonly_fields``.

    On the add page, ``clean`` also pre-checks the active quota so creating
    a list when ``MAX_ACTIVE_PRICELISTS`` are already active renders an
    inline error instead of failing at the service during ``save_model``.
    This is a friendly fast path only; the authoritative, concurrency-safe
    check lives in ``create_pricelist``.

    ``ModelForm`` is generic in django-stubs but not subscriptable at
    runtime in Django 6.1, so the ``type-arg`` diagnostic cannot be
    satisfied with real syntax without a TypeError; the ignore is required.
    """

    class Meta:
        """Metadata for the admin PriceList form."""

        model = PriceList
        fields = ("name", "code")

    def clean_name(self) -> str:
        """Reject names that are blank after stripping whitespace."""
        name = str(self.cleaned_data["name"]).strip()
        if not name:
            raise ValidationError(str(PriceListNameRequiredError()))
        return name

    def clean(self) -> None:
        """Reject the add form when the active quota is exhausted.

        The quota pre-check only makes sense when the form is otherwise
        valid and is about to create a new list (not edit an existing
        ``PriceList``), so it is skipped whenever ``name`` is missing or the
        instance is not a new/unsaved row. Whether the form is creating is
        detected via ``instance._state.adding`` rather than ``pk is None``:
        ``PriceList`` uses a UUIDv7 primary key with a default, so even a
        brand-new instance already carries a generated ``pk``.
        """
        cleaned = super().clean()
        if cleaned and cleaned.get("name") and self.instance._state.adding:
            active_count = PriceList.objects.filter(is_active=True).count()
            if active_count >= MAX_ACTIVE_PRICELISTS:
                raise ValidationError(
                    str(PriceListMaxActiveError(active_count, MAX_ACTIVE_PRICELISTS))
                )


class PriceListItemInlineForm(ModelForm):  # type: ignore[type-arg]
    """Admin form for each inline PriceListItem row.

    Validates the per-row rules for a price entry: it must be a whole
    number of Colombian pesos (COP) and at least ``MIN_PRICE``. The parent
    ``PriceList`` is implicit (the inline is edited from a PriceList page),
    so it is not an editable field here; Django assigns the parent to new
    rows at save time.

    The ``price`` field is an ``IntegerField`` constrained to ``MIN_PRICE``
    so that every invalid price is rejected at the field level with a single
    friendly message: fractional text such as ``"50.50"`` (``invalid``) is
    never rounded or truncated, and any value below ``MIN_PRICE`` such as
    49, 0, or -5 (``min_value``) produces the same domain message the
    service raises. Relying on the field means the model's own
    ``CheckConstraint``/field validators do not also fire, avoiding
    duplicate or conflicting errors.

    Duplicate ``(price_list, product)`` detection is handled by Django's
    built-in ``validate_unique``, which is driven by the unique
    ``(price_list, product)`` constraint on the model - the constraint is
    the real guarantee, and the inline just reports it up front with a
    friendly message (both a new row duplicating an existing one and two
    new rows targeting the same product).

    ``ModelForm`` is generic in django-stubs but not subscriptable at
    runtime in Django 6.1, so the ``type-arg`` diagnostic cannot be
    satisfied with real syntax without a TypeError; the ignore is required.
    """

    price = IntegerField(
        label="Precio (COP pesos enteros)",
        min_value=MIN_PRICE,
        error_messages={
            "invalid": NON_INTEGER_PRICE_MESSAGE,
            "min_value": MINIMUM_PRICE_MESSAGE,
        },
    )

    class Meta:
        """Metadata for the admin inline item form."""

        model = PriceListItem
        fields = ("product", "price")


class PriceListItemFormSet(BaseInlineFormSet):  # type: ignore[type-arg]
    """Formset for PriceListItem inlines, routing writes through services.

    This formset does **not** override ``clean()`` to call the service
    during validation.  ``update_pricelist_item`` performs real DB writes
    (delete + re-create when the product changes), so calling it during
    validation would cause double-processing: the item is already persisted
    by the time ``save_formset`` runs.

    Instead, all service-level writes happen exclusively in
    ``PriceListAdmin.save_formset``.  Price validation errors (non-integer,
    below minimum) are caught at the form-field level by
    ``PriceListItemInlineForm`` (``IntegerField`` with ``min_value``).
    Duplicate ``(price_list, product)`` for new rows is caught by Django's
    built-in ``validate_unique`` driven by the model's unique constraint.
    Service-level errors from ``save_formset`` surface as 500s (known
    limitation of Django Admin, which does not catch exceptions from
    ``save_formset``); the atomic transaction ensures data consistency.

    ``BaseInlineFormSet`` is generic in django-stubs but not subscriptable
    at runtime in Django 6.1, so the ``type-arg`` diagnostic cannot be
    satisfied with real syntax without a TypeError; the ignore is required.
    """


class PriceListItemInline(admin.TabularInline):  # type: ignore[type-arg]
    """Inline editor for the prices of a PriceList.

    Allows adding/editing product prices directly on the PriceList change
    form (spec-mvp.md user stories 21, 24). The parent PriceList is implied
    by the page, so it is not an editable field and cannot be reassigned by
    accident. The same product cannot be added twice to one list; the
    formset rejects duplicates with a friendly message, backed by the
    unique ``(price_list, product)`` constraint (BR-006).

    All PriceListItem writes are routed through the service layer
    (``add_pricelist_item``, ``update_pricelist_item``,
    ``remove_pricelist_item``) via ``save_formset`` on the parent admin.

    ``TabularInline`` is generic in django-stubs but not subscriptable at
    runtime in Django 6.1, so the ``type-arg`` diagnostic cannot be
    satisfied with real syntax without a TypeError; the ignore is required.
    """

    model = PriceListItem
    form = PriceListItemInlineForm
    formset = PriceListItemFormSet
    extra = 1
    autocomplete_fields = ("product",)
    verbose_name = "producto con precio"
    verbose_name_plural = "productos con precio"
    ordering = ("product__name",)


@admin.action(description="Marcar como lista predeterminada")
def mark_as_default(
    modeladmin: "PriceListAdmin",
    request: HttpRequest,
    queryset: QuerySet[PriceList],
) -> None:
    """Promote a single selected PriceList to the default (fallback) list.

    The default changes exclusively through ``set_default_pricelist``,
    which atomically un-sets the previous default so exactly one remains.
    Selecting anything other than exactly one list is rejected with a clear
    message - a multi-selection must never be interpreted (e.g. "the last
    one wins") as a valid operation.

    Promoting an inactive list is rejected by the service (the default must
    always be active); the error is surfaced as a message instead of a
    server error.
    """
    if queryset.count() != 1:
        modeladmin.message_user(
            request,
            "Selecciona exactamente una lista de precios para marcarla "
            "como predeterminada.",
            level=messages.ERROR,
        )
        return
    price_list = queryset.get()
    try:
        set_default_pricelist(price_list, actor=cast(User, request.user))
    except SnackSalesError as exc:
        modeladmin.message_user(request, str(exc), level=messages.ERROR)


@admin.action(description="Desactivar listas seleccionadas")
def deactivate_selected(
    modeladmin: "PriceListAdmin",
    request: HttpRequest,
    queryset: QuerySet[PriceList],
) -> None:
    """Soft-deactivate the selected PriceLists through the service.

    Delegates to ``deactivate_pricelist`` so the two absolute blockers
    (the default list, and any list that still has Clients assigned) reject
    the operation with a clear per-list message naming the reason. Clients
    are never reassigned automatically when a deactivation is rejected.
    Deactivation is reversible, so no confirmation page is needed.
    """
    actor = cast(User, request.user)
    processed = 0
    rejected: list[str] = []
    for price_list in queryset:
        try:
            deactivate_pricelist(price_list, actor=actor)
            processed += 1
        except SnackSalesError as exc:
            rejected.append(str(exc))
    if processed:
        noun = "lista" if processed == 1 else "listas"
        modeladmin.message_user(
            request,
            f"{processed} {noun} de precios desactivada(s).",
            level=messages.SUCCESS,
        )
    for error in rejected:
        modeladmin.message_user(request, error, level=messages.ERROR)


@admin.action(description="Reactivar listas seleccionadas")
def activate_selected(
    modeladmin: "PriceListAdmin",
    request: HttpRequest,
    queryset: QuerySet[PriceList],
) -> None:
    """Re-activate the selected inactive PriceLists through the service.

    Delegates to ``activate_pricelist``, which never turns a list into the
    default implicitly and rejects the operation (with the quota message)
    if ``MAX_ACTIVE_PRICELISTS`` active lists already exist. Each rejection
    is surfaced as an error message. Successful reactivations emit
    ``PRICE_LIST_ACTIVATED`` audit rows carrying the acting Administrator.
    """
    actor = cast(User, request.user)
    processed = 0
    rejected: list[str] = []
    for price_list in queryset:
        try:
            activate_pricelist(price_list, actor=actor)
            processed += 1
        except SnackSalesError as exc:
            rejected.append(str(exc))
    if processed:
        noun = "lista" if processed == 1 else "listas"
        modeladmin.message_user(
            request,
            f"{processed} {noun} de precios reactivada(s).",
            level=messages.SUCCESS,
        )
    for error in rejected:
        modeladmin.message_user(request, error, level=messages.ERROR)


@admin.register(PriceList)
class PriceListAdmin(CatalogPermissionAdminMixin, admin.ModelAdmin):  # type: ignore[type-arg]
    """Admin for managing price lists and their per-product prices.

    Admin access is gated on the ``price_lists.*`` catalog codenames via
    ``CatalogPermissionAdminMixin`` so the Administrador group's permissions
    (not Django's auto model perms) decide who reaches the module. Delete is
    never physical: ``has_delete_permission`` is gated on
    ``price_lists.deactivate`` and every delete path delegates to
    ``deactivate_pricelist``, which either soft-deactivates or rejects the
    default/list-with-clients cases with a domain error that ``delete_view``
    surfaces as a message instead of a 500.

    ``ModelAdmin`` is generic in django-stubs but not subscriptable at
    runtime in Django 6.1, so the ``type-arg`` diagnostic cannot be
    satisfied with real syntax without a TypeError; the ignore is required.
    """

    model = PriceList
    catalog_view_codename = "price_lists.view"
    catalog_add_codename = "price_lists.create"
    catalog_change_codename = "price_lists.update"
    catalog_delete_codename = "price_lists.deactivate"
    form = PriceListForm
    list_display = (
        "name",
        "code",
        "is_default",
        "is_active",
        "assigned_clients",
        "created_at",
    )
    list_filter = ("is_default", "is_active")
    search_fields = ("name", "code")
    readonly_fields = ("is_default", "is_active", "created_at")
    actions = (mark_as_default, deactivate_selected, activate_selected)
    inlines = (PriceListItemInline,)
    fieldsets = (
        (
            None,
            {"fields": ("name", "code", "is_default", "is_active")},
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
        """Expose the lifecycle actions and never offer bulk physical delete.

        :class:`delete_selected` is removed as a belt-and-suspenders guard:
        the individual delete route goes through ``delete_view`` (guarded
        below), but bulk state changes must flow exclusively through the
        explicit desactivate/reactivate actions so each list gets an
        individual confirmation-free message about why it was rejected.
        """
        actions = super().get_actions(request, action_location)
        actions.pop("delete_selected", None)
        return actions

    def delete_view(
        self,
        request: HttpRequest,
        object_id: str,
        extra_context: dict[str, Any] | None = None,
    ) -> Any:
        """Catch guarded-deactivation rejections so delete never 500s.

        ``has_delete_permission`` (the mixin, gated on ``price_lists.deactivate``)
        makes the individual delete flow reachable. ``delete_model`` then
        delegates to ``deactivate_pricelist``, which raises
        ``CannotDeactivateDefaultPriceListError`` or
        ``PriceListAssignedToClientsError`` for the default list and for any
        list still assigned to Clients. Django Admin only catches
        ``ProtectedError`` there, so without this override those domain
        rejections would surface as HTTP 500; here they are surfaced as an
        error message and the Administrator is returned to the changelist.
        """
        try:
            return super().delete_view(request, object_id, extra_context)
        except SnackSalesError as exc:
            self.message_user(request, str(exc), level=messages.ERROR)
            return HttpResponseRedirect(
                reverse(
                    f"admin:{self.opts.app_label}_{self.opts.model_name}_changelist"
                )
            )

    def response_delete(
        self,
        request: HttpRequest,
        obj_display: str,
        _obj_id: str,  # type: ignore[override]  # Django stubs assume int PKs; PriceList uses UUID7 (FR-026).
    ) -> HttpResponseRedirect:
        """Return an accurate success message after individual deactivation.

        The default response says the object "was deleted successfully",
        which is misleading because the row survives a soft deactivation.
        """
        self.message_user(
            request,
            f"La lista de precios '{obj_display}' fue desactivada (no eliminada).",
            messages.SUCCESS,
        )
        return HttpResponseRedirect(
            reverse(f"admin:{self.opts.app_label}_{self.opts.model_name}_changelist")
        )

    def delete_model(self, request: HttpRequest, obj: PriceList) -> None:
        """Route the individual delete flow to guarded soft deactivation.

        ``delete_view`` calls this after the confirmation POST; visitors who
        hold ``price_lists.deactivate`` soft-deactivate a list through
        ``deactivate_pricelist``, which either deactivates (if allowed) or
        raises the domain error for the default list / client-assigned lists
        (surfaced by the ``delete_view`` guard). Physical deletion never
        occurs.
        """
        deactivate_pricelist(obj, actor=cast(User, request.user))

    def delete_queryset(
        self,
        request: HttpRequest,
        queryset: QuerySet[PriceList],
    ) -> None:
        """Route any stray bulk delete call to guarded soft deactivation.

        Same safety-net role as ``delete_model`` but for a queryset
        (``delete_selected`` is hidden, so this is unreachable from the UI):
        each row is soft-deactivated or raises the domain error that blocks
        it. Kept so no code path physically deletes PriceList rows.
        """
        actor = cast(User, request.user)
        for price_list in queryset:
            deactivate_pricelist(price_list, actor=actor)

    def _changeform_view(
        self,
        request: HttpRequest,
        object_id: str | None,
        form_url: str,
        extra_context: dict[str, Any] | None,
    ) -> Any:
        """Handle the PriceList change form, re-rendering on a rejected save.

        This mirrors Django 6.1's ``ModelAdmin._changeform_view`` (the
        docstring and flow are transcribed from ``django.contrib.admin.
        options``), with one deliberate change: when ``save_model`` rejects a
        new PriceList (the concurrent active-quota race, ticket 05), the
        domain error has been attached to the form and raised as a
        ``ValidationError``. Django Admin does not catch that from
        ``save_model``, so without this override it would surface as an
        HTTP 500. Here the ``ValidationError`` is caught, the entered form
        data is preserved (the bound form carries the posted values plus the
        quota error inline), and the add page is re-rendered with HTTP 200.

        This is the documented Fix direction "(B)" in ticket 05. It couples
        to Django's private ``_changeform_view`` internals, which is
        deliberate and contained here, and should be re-verified on a Django
        upgrade.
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
                    self.save_model(request, new_object, form, not add)  # type: ignore[arg-type]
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

    def save_model(
        self,
        request: HttpRequest,
        obj: PriceList,
        form: PriceListForm,
        change: bool,
    ) -> None:
        """Route PriceList creation and editing through the services.

        Per AGENTS.md section 3, admin writes for PriceList must call the
        corresponding service so business rules and audit wiring live in
        the service layer, not the admin. New lists go through
        ``create_pricelist``; edits go through ``update_pricelist`` (which
        never touches ``is_default``). On add, the form's own ``obj`` is
        passed as ``instance`` so the persisted row and the form instance
        share the same UUIDv7 ``pk`` - Django then attaches inline
        PriceListItems to ``obj.pk`` without any manual ``obj.pk`` copy.

        When the active-quota check trips *here* (a concurrent creation won
        the last slot between the form's up-front ``clean()`` check and the
        save; the ``save_formset`` refactor, ticket 05), a raw domain
        exception would surface as an HTTP 500 because Django Admin does not
        catch exceptions from ``save_model``. Instead the error is attached
        to the form (so the add page re-renders with the quota message
        inline via ``_changeform_view``) and raised as a ``ValidationError``.
        The outer ``transaction.atomic`` from ``changeform_view`` rolls back
        whatever ``create_pricelist`` may have touched, so no partial parent
        or orphans persist - the form data is preserved for re-submission.
        """
        actor = cast(User, request.user)
        if change:
            # ``obj`` holds the NEW form-bound values, so the persisted row
            # must be re-fetched - otherwise update_pricelist diffs each
            # field against the same NEW value and emits zero
            # PRICE_LIST_UPDATED rows.
            persisted = PriceList.objects.get(pk=obj.pk)
            update_pricelist(persisted, name=obj.name, code=obj.code, actor=actor)
            return
        try:
            create_pricelist(instance=obj, name=obj.name, code=obj.code, actor=actor)
        except SnackSalesError as exc:
            form.add_error(None, str(exc))
            raise ValidationError(str(exc)) from exc

    def save_formset(
        self,
        request: HttpRequest,
        form: ModelForm,  # type: ignore[type-arg]
        formset: BaseInlineFormSet,  # type: ignore[type-arg]
        change: bool,
    ) -> None:
        """Route all PriceListItem inline writes through the service layer.

        For PriceListItem inlines, each row is routed through the
        corresponding service:

        - **New rows** (no ``pk``): ``add_pricelist_item`` creates the
          item, enforcing product uniqueness and price rules.
        - **Changed rows** (has ``pk`` and form ``has_changed``):
          ``update_pricelist_item`` updates product and/or price. Because
          Django mutates ``form.instance`` with the submitted values during
          form cleaning (so the instance no longer reflects the persisted
          product), the persisted row is re-fetched before routing - this lets
          the service detect a genuine product switch (BR-006) and perform
          its delete-and-recreate swap instead of silently dropping it as a
          price-only change. Errors raised here (e.g. duplicate product, price
          below minimum) result in a 500 because Django Admin does not catch
          exceptions from ``save_formset``; the atomic transaction ensures
          data consistency.
        - **Deleted rows** (in ``deleted_forms``): ``remove_pricelist_item``
          removes the item.

        For all other formsets (e.g. future non-PriceListItem inlines),
        Django's default ``save_existing_objects`` / ``save_new_objects``
        path is used unchanged.

        After processing, ``new_objects``, ``changed_objects``, and
        ``deleted_objects`` are populated on the formset so that Django's
        ``construct_change_message`` can build the audit change message
        without raising ``AttributeError``. Every service call receives the
        acting ``request.user`` so the resulting audit rows (``PRICE_CHANGED``)
        record the Administrator who made the edit.
        """
        actor = cast(User, request.user)
        formset.new_objects = []
        formset.changed_objects = []
        formset.deleted_objects = []
        if formset.model is not PriceListItem:
            super().save_formset(request, form, formset, change)
            return
        new_objects: list[PriceListItem] = []
        changed_objects: list[tuple[PriceListItem, list[str]]] = []
        for deleted_form in formset.deleted_forms:
            remove_pricelist_item(deleted_form.instance, actor=actor)
        formset.deleted_objects = [f.instance for f in formset.deleted_forms]
        for form in formset.forms:
            if form in formset.deleted_forms:
                continue
            if not form.has_changed():
                continue
            cleaned_data = form.cleaned_data
            if not cleaned_data:
                continue
            product = cleaned_data.get("product")
            price = cleaned_data.get("price")
            if product is None or price is None:
                continue
            if not form.instance._state.adding:
                # Django mutates ``form.instance`` with the submitted values
                # during form cleaning, so by the time this runs the instance
                # already carries the NEW product - ``update_pricelist_item``
                # would then take its price-only branch and silently drop a
                # product switch (BR-006). Fetch the persisted row (which still
                # holds the original product) so the service sees the real
                # product change and performs the delete-and-recreate swap.
                persisted_item = PriceListItem.objects.get(pk=form.instance.pk)
                updated_item = update_pricelist_item(
                    persisted_item,
                    product=product,
                    price=price,
                    actor=actor,
                )
                changed_objects.append((updated_item, list(form.changed_data)))
            else:
                add_pricelist_item(
                    form.instance.price_list,
                    product=product,
                    price=price,
                    actor=actor,
                )
                new_objects.append(form.instance)
        formset.new_objects = new_objects
        formset.changed_objects = changed_objects

    @admin.display(description="Clientes asignados")
    def assigned_clients(self, obj: PriceList) -> int:
        """Return the number of Clients currently assigned to this list."""
        return obj.clients.count()
