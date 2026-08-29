"""Django Admin configuration for the pricing domain.

Administration of price lists and their per-product prices. Product
prices are edited inline within each PriceList, and clients assigned to
each list are shown for impact assessment (spec-mvp.md user stories
20-26).

Per AGENTS.md section 3, admin writes for entities with business rules
must be routed through the ``pricing`` services. Here:

- ``save_model`` delegates list creation to ``create_pricelist`` and list
  editing to ``update_pricelist``, each enforcing the non-blank name rule.
- The default (fallback) status is never edited from a form. ``is_default``
  is shown read-only (informational) on the change form. The *only* way to
  change which list is default is the explicit "Marcar como lista
  predeterminada" admin action, which delegates to ``set_default_pricelist``
  so promoting atomically un-sets the previous one (FR-014) and accepts
  exactly one selected list.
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
from django.db.models import QuerySet
from django.forms import IntegerField, ModelForm, ValidationError
from django.http import HttpRequest

from apps.pricing.exceptions import (
    PriceListNameRequiredError,
)
from apps.pricing.models import MIN_PRICE, PriceList, PriceListItem
from apps.pricing.services import (
    create_pricelist,
    set_default_pricelist,
    update_pricelist,
)

NON_INTEGER_PRICE_MESSAGE = (
    "El precio debe ser un número entero de pesos (COP). No se permiten "
    "decimales ni centavos."
)
MINIMUM_PRICE_MESSAGE = (
    "El precio debe ser de al menos %(limit_value)s pesos (COP) enteros."
)


class PriceListForm(ModelForm):  # type: ignore[type-arg]
    """Admin form for PriceList.

    Validates the name invariant (FR-011-style) in ``clean`` so a blank
    or whitespace-only name produces a friendly inline error rather than
    a raised domain exception during ``save_model``.

    ``is_default`` is intentionally not an editable field here: the default
    flag is changed exclusively through the explicit admin action (which
    calls ``set_default_pricelist``), so it is removed from ``fields`` and
    displayed only as read-only informational data via
    ``PriceListAdmin.readonly_fields``.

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
    set_default_pricelist(price_list)


@admin.register(PriceList)
class PriceListAdmin(admin.ModelAdmin):  # type: ignore[type-arg]
    """Admin for managing price lists and their per-product prices.

    ``ModelAdmin`` is generic in django-stubs but not subscriptable at
    runtime in Django 6.1, so the ``type-arg`` diagnostic cannot be
    satisfied with real syntax without a TypeError; the ignore is required.
    """

    model = PriceList
    form = PriceListForm
    list_display = ("name", "code", "is_default", "assigned_clients", "created_at")
    list_filter = ("is_default",)
    search_fields = ("name", "code")
    readonly_fields = ("is_default", "created_at")
    actions = (mark_as_default,)
    inlines = (PriceListItemInline,)
    fieldsets = (
        (
            None,
            {"fields": ("name", "code", "is_default")},
        ),
        (
            "Fechas",
            {"fields": ("created_at",)},
        ),
    )

    def save_model(
        self,
        _request: HttpRequest,
        obj: PriceList,
        _form: PriceListForm,
        change: bool,
    ) -> None:
        """Route PriceList creation and editing through the services.

        Per AGENTS.md section 3, admin writes for PriceList must call the
        corresponding service so business rules and future audit wiring live
        in the service layer, not the admin. New lists go through
        ``create_pricelist``; edits go through ``update_pricelist`` (which
        never touches ``is_default``). The request and form are unused
        (validation already ran in the form); they are underscore-prefixed
        to reflect the intentional disuse.
        """
        if change:
            update_pricelist(obj, name=obj.name, code=obj.code)
            return
        created = create_pricelist(name=obj.name, code=obj.code)
        obj.id = created.id
        obj.pk = created.pk

    @admin.display(description="Clientes asignados")
    def assigned_clients(self, obj: PriceList) -> int:
        """Return the number of Clients currently assigned to this list."""
        return obj.clients.count()
