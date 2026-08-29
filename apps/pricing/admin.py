"""Django Admin configuration for the pricing domain.

Administration of price lists and their per-product prices. Product
prices are edited inline within each PriceList, and clients assigned to
each list are shown for impact assessment (spec-mvp.md user stories
20-26).

Per AGENTS.md section 3, admin writes for entities with business rules
must be routed through the ``pricing`` services. Here:

- ``save_model`` delegates list creation to ``create_pricelist``, which
  enforces the non-blank name rule.
- The inline form rejects duplicate ``(price_list, product)`` entries
  with the same domain error ``add_pricelist_item`` raises, instead of
  surfacing a raw ``IntegrityError``.
- The default (fallback) status is not edited directly from the form
  (``is_default`` is read-only); it changes only through the explicit
  "Marcar como predeterminada" action, which delegates to
  ``set_default_pricelist`` so that promoting a new default reliably
  un-sets the previous one (FR-014) and future audit wiring stays in the
  service layer.
"""

from typing import Any

from django.contrib import admin
from django.db.models import QuerySet
from django.forms import ModelForm, ValidationError
from django.http import HttpRequest

from apps.pricing.exceptions import (
    DuplicatePriceListItemError,
    PriceListNameRequiredError,
)
from apps.pricing.models import PriceList, PriceListItem
from apps.pricing.services import (
    create_pricelist,
    set_default_pricelist,
)


class PriceListForm(ModelForm):  # type: ignore[type-arg]
    """Admin form for PriceList.

    Validates the name invariant (FR-011-style) in ``clean`` so a blank
    or whitespace-only name produces a friendly inline error rather than
    a raised domain exception during ``save_model``.

    ``ModelForm`` is generic in django-stubs but not subscriptable at
    runtime in Django 6.1, so the ``type-arg`` diagnostic cannot be
    satisfied with real syntax without a TypeError; the ignore is required.
    """

    class Meta:
        """Metadata for the admin PriceList form."""

        model = PriceList
        fields = ("name", "code", "is_default")

    def clean_name(self) -> str:
        """Reject names that are blank after stripping whitespace."""
        name = str(self.cleaned_data["name"]).strip()
        if not name:
            raise ValidationError(str(PriceListNameRequiredError()))
        return name


class PriceListItemInlineForm(ModelForm):  # type: ignore[type-arg]
    """Admin form for each inline PriceListItem row.

    Prevents adding the same product twice to one list (BR-006) using the
    same domain rule as ``add_pricelist_item``, presenting the friendly
    ``DuplicatePriceListItemError`` message instead of a raw
    ``IntegrityError`` from the database constraint.

    ``ModelForm`` is generic in django-stubs but not subscriptable at
    runtime in Django 6.1, so the ``type-arg`` diagnostic cannot be
    satisfied with real syntax without a TypeError; the ignore is required.
    """

    class Meta:
        """Metadata for the admin inline item form."""

        model = PriceListItem
        fields = ("price_list", "product", "price")

    def clean(self) -> dict[str, Any] | None:
        """Validate the inline row against the duplicate-entry rule."""
        cleaned = super().clean()
        if cleaned is None:
            return None
        price_list = cleaned.get("price_list")
        product = cleaned.get("product")
        if (
            price_list
            and product
            and PriceListItem.objects.filter(
                price_list=price_list, product=product
            ).exists()
        ):
            error = DuplicatePriceListItemError(product.name, price_list.name)
            raise ValidationError(str(error))
        return cleaned


class PriceListItemInline(admin.TabularInline):  # type: ignore[type-arg]
    """Inline editor for the prices of a PriceList.

    Allows adding/editing product prices directly on the PriceList change
    form (spec-mvp.md user stories 21, 24). The same product cannot be
    added twice to one list; the inline form rejects duplicates with a
    friendly message, backed by the unique ``(price_list, product)``
    constraint (BR-006).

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
    _modeladmin: "PriceListAdmin",
    _request: HttpRequest,
    queryset: QuerySet[PriceList],
) -> None:
    """Promote the selected list(s) to the default (fallback) list.

    Delegates to the ``set_default_pricelist`` service so the previous
    default is un-set atomically and business rules stay in the service
    layer. If several lists are selected, the last one wins, leaving
    exactly one default.
    """
    for price_list in queryset:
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
        """Create a new PriceList through the service when adding.

        Per AGENTS.md section 3, admin writes for PriceList must call the
        corresponding service so business rules and future audit wiring
        live in the service layer, not the admin. ``is_default`` is
        read-only, so creation never carries a default flag; promoting a
        list happens later through the explicit action. The request and
        form are unused (validation already ran in the form); they are
        underscore-prefixed to reflect the intentional disuse.
        """
        if change:
            obj.save()
            return
        created = create_pricelist(name=obj.name, code=obj.code)
        obj.id = created.id
        obj.pk = created.pk

    @admin.display(description="Clientes asignados")
    def assigned_clients(self, obj: PriceList) -> int:
        """Return the number of Clients currently assigned to this list."""
        return obj.clients.count()
