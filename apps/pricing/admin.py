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
- Physical deletion is not a supported operation here. ``has_delete_permission``
  returns False so no delete button or bulk delete is ever offered, and
  ``delete_model``/``delete_queryset`` remain as safety nets that delegate
  to ``deactivate_pricelist``: any stray delete call only ever soft-deactivates
  or raises a domain error - it never hard-deletes a row.
- Clients are never reassigned automatically: rejecting a deactivation of a
  list that has Clients does not touch their ``price_list`` assignment.
- The inline form rejects duplicate ``(price_list, product)`` entries with
  a friendly message (Django's built-in ``validate_unique`` driven by the
  unique ``(price_list, product)`` constraint), and rejects prices that are
  not whole COP pesos or that fall below ``MIN_PRICE`` with the same domain
  messages the services use, instead of surfacing a raw ``IntegrityError``,
  ``CheckConstraint`` failure, or a silent rounding. The unique constraint
  and the integer column are the real guarantees; the inline validation
  only reports them up front.
"""

from django.contrib import admin, messages
from django.contrib.admin.options import Action, ActionLocation
from django.db.models import QuerySet
from django.forms import IntegerField, ModelForm, ValidationError
from django.http import HttpRequest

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
    create_pricelist,
    deactivate_pricelist,
    set_default_pricelist,
    update_pricelist,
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


class PriceListItemInline(admin.TabularInline):  # type: ignore[type-arg]
    """Inline editor for the prices of a PriceList.

    Allows adding/editing product prices directly on the PriceList change
    form (spec-mvp.md user stories 21, 24). The parent PriceList is implied
    by the page, so it is not an editable field and cannot be reassigned by
    accident. The same product cannot be added twice to one list; the
    formset rejects duplicates with a friendly message, backed by the
    unique ``(price_list, product)`` constraint (BR-006).

    ``TabularInline`` is generic in django-stubs but not subscriptable at
    runtime in Django 6.1, so the ``type-arg`` diagnostic cannot be
    satisfied with real syntax without a TypeError; the ignore is required.
    """

    model = PriceListItem
    form = PriceListItemInlineForm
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
        set_default_pricelist(price_list)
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
    processed = 0
    rejected: list[str] = []
    for price_list in queryset:
        try:
            deactivate_pricelist(price_list)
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
    is surfaced as an error message.
    """
    processed = 0
    rejected: list[str] = []
    for price_list in queryset:
        try:
            activate_pricelist(price_list)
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
class PriceListAdmin(admin.ModelAdmin):  # type: ignore[type-arg]
    """Admin for managing price lists and their per-product prices.

    ``ModelAdmin`` is generic in django-stubs but not subscriptable at
    runtime in Django 6.1, so the ``type-arg`` diagnostic cannot be
    satisfied with real syntax without a TypeError; the ignore is required.
    """

    model = PriceList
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

    def has_delete_permission(
        self,
        request: HttpRequest,
        obj: PriceList | None = None,
    ) -> bool:
        """Disable physical deletion from the admin entirely.

        Rules 1 and 3 make deletions a guarded, conditional, reversible
        operation (only via ``deactivate_pricelist``). Offering a delete
        button/action would invite a path that the domain forbids for the
        default list and for lists with Clients. Activation state changes
        through the explicit actions instead, so no delete UI exists.
        """
        del request, obj
        return False

    def get_actions(
        self,
        request: HttpRequest,
        action_location: ActionLocation = ActionLocation.CHANGE_LIST,
    ) -> dict[str, Action | None]:
        """Expose the lifecycle actions and never offer bulk physical delete.

        :class:`delete_selected` is removed as a belt-and-suspenders guard
        even though ``has_delete_permission`` already returns False: state
        changes must flow exclusively through the explicit
        desactivate/reactivate actions.
        """
        actions = super().get_actions(request, action_location)
        actions.pop("delete_selected", None)
        return actions

    def delete_model(self, _request: HttpRequest, obj: PriceList) -> None:
        """Route any stray delete call to guarded soft deactivation.

        ``has_delete_permission`` returns False so this is unreachable from
        the admin UI; it exists as a safety net for other code paths. It
        never hard-deletes: it delegates to ``deactivate_pricelist``, which
        either soft-deactivates (if allowed) or raises the domain error for
        the default list / client-assigned lists. The request is unused and
        underscore-prefixed to reflect the intentional disuse.
        """
        deactivate_pricelist(obj)

    def delete_queryset(
        self,
        _request: HttpRequest,
        queryset: QuerySet[PriceList],
    ) -> None:
        """Route any stray bulk delete call to guarded soft deactivation.

        Same safety-net role as ``delete_model`` but for a queryset: each
        row is soft-deactivated or raises the domain error that blocks it.
        Kept so no code path physically deletes PriceList rows.
        """
        for price_list in queryset:
            deactivate_pricelist(price_list)

    def save_model(
        self,
        request: HttpRequest,
        obj: PriceList,
        _form: PriceListForm,
        change: bool,
    ) -> None:
        """Route PriceList creation and editing through the services.

        Per AGENTS.md section 3, admin writes for PriceList must call the
        corresponding service so business rules and future audit wiring live
        in the service layer, not the admin. New lists go through
        ``create_pricelist``; edits go through ``update_pricelist`` (which
        never touches ``is_default``). On add, the form's own ``obj`` is
        passed as ``instance`` so the persisted row and the form instance
        share the same UUIDv7 ``pk`` - Django then attaches inline
        PriceListItems to ``obj.pk`` without any manual ``obj.pk`` copy. The
        form is unused (validation already ran in the form); it is
        underscore-prefixed to reflect the intentional disuse.

        The active-quota rejection is normally caught by ``PriceListForm``
        up front; if it still fires here (e.g. a concurrent creation won the
        last slot between the form check and the save), it is surfaced as an
        error message instead of a server error.
        """
        try:
            if change:
                update_pricelist(obj, name=obj.name, code=obj.code)
                return
            create_pricelist(instance=obj, name=obj.name, code=obj.code)
        except SnackSalesError as exc:
            self.message_user(request, str(exc), level=messages.ERROR)

    @admin.display(description="Clientes asignados")
    def assigned_clients(self, obj: PriceList) -> int:
        """Return the number of Clients currently assigned to this list."""
        return obj.clients.count()
