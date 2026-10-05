"""Forms for the sales domain.

Presentation-layer forms that validate input shape only. Business rules
are enforced in services.py.
"""

from __future__ import annotations

import uuid
from typing import Any, ClassVar

from django import forms

from apps.accounts.models import User
from apps.customers.models import Client
from apps.sales.exporting import (
    DEFAULT_EXPORT_FORMAT,
    EXPORT_CONTENT_TYPES,
)
from apps.sales.models import MAX_ITEM_QUANTITY, Sale, SaleItem


class ClientSearchForm(forms.Form):
    """Form for the Vendor flow's client search box.

    Validates the search term shape only (optional, free text); the
    business rule "only active Clients are shown" is applied as a queryset
    filter in the view, not here.
    """

    search = forms.CharField(
        required=False,
        label="Buscar cliente",
        strip=True,
        max_length=200,
        widget=forms.TextInput(
            attrs={
                "type": "search",
                "placeholder": "Nombre comercial del cliente...",
                "autocomplete": "off",
            }
        ),
    )


class ProductSearchForm(forms.Form):
    """Form for the Vendor flow's product filter box.

    Filters the available Products by name substring (US 29); availability
    and price resolution are a pricing-service concern.
    """

    search = forms.CharField(
        required=False,
        label="Buscar producto",
        strip=True,
        max_length=200,
        widget=forms.TextInput(
            attrs={
                "type": "search",
                "placeholder": "Buscar producto...",
                "autocomplete": "off",
            }
        ),
    )


class SaleLineForm(forms.Form):
    """Form validating a single cart line submission shape.

    Validates that ``product`` is a valid UUID and ``quantity`` is a
    positive integer within the per-line cap. It does not enforce business
    rules: whether the Product is active or has a resolvable price for the
    selected Client is decided in the view via the pricing service, and the
    final write is delegated to ``register_sale``.
    """

    product = forms.UUIDField()
    quantity = forms.IntegerField(
        min_value=1,
        max_value=MAX_ITEM_QUANTITY,
        initial=1,
        widget=forms.NumberInput(
            attrs={"min": "1", "max": str(MAX_ITEM_QUANTITY), "inputmode": "numeric"},
        ),
    )


class ModifySaleForm(forms.Form):
    """Form validating the target state of a Sale being modified.

    Lays out one quantity field and one "remove" checkbox per existing
    SaleItem so the Vendor can edit how many units each keeps (the
    ``unit_price`` stays frozen at registration value, BR-005) or drop a line
    they no longer want. New lines are submitted as ``new_qty_<product_pk>``
    inputs built client-side and associated with the form via the HTML
    ``form`` attribute; their prices are resolved at modification time by the
    service. Only input shape is validated here (positive ints within the
    cap, well-formed product UUIDs, a Sale that keeps at least one line);
    whether a Product may be added and the resulting Sale state are
    decisions left to ``modify_sale``.

    The hidden ``version`` field carries the ``Sale.version`` this screen
    read. It is echoed back verbatim so ``modify_sale`` can reject a
    submission made against a state that has since changed, instead of
    silently overwriting the other edit.
    """

    version = forms.IntegerField(
        min_value=1,
        widget=forms.HiddenInput,
    )

    def __init__(self, sale: Sale, *args: Any, **kwargs: Any) -> None:
        """Declare one quantity field and one remove checkbox per SaleItem."""
        super().__init__(*args, **kwargs)
        self.sale = sale
        self.existing_items = list(sale.items.select_related("product").all())
        self.fields["version"].initial = sale.version
        for item in self.existing_items:
            self.fields[self._item_field_name(item)] = forms.IntegerField(
                min_value=1,
                max_value=MAX_ITEM_QUANTITY,
                label=f"{item.product.name} (cantidad)",
                initial=item.quantity,
                widget=forms.NumberInput(
                    attrs={
                        "min": "1",
                        "max": str(MAX_ITEM_QUANTITY),
                        "inputmode": "numeric",
                        "data-line-qty": "",
                    }
                ),
            )
            self.fields[self._remove_field_name(item)] = forms.BooleanField(
                required=False,
                label=f"Quitar {item.product.name} de la venta",
                widget=forms.CheckboxInput(
                    attrs={"class": "sr-only peer", "data-line-remove": ""},
                ),
            )

    @staticmethod
    def _item_field_name(item: SaleItem) -> str:
        """Return the field name for an existing SaleItem's quantity."""
        return f"item_qty_{item.pk}"

    @staticmethod
    def _remove_field_name(item: SaleItem) -> str:
        """Return the field name for an existing SaleItem's remove checkbox."""
        return f"remove_item_{item.pk}"

    def is_removed(self, item: SaleItem) -> bool:
        """Return whether the submission marked ``item`` for removal.

        Always ``False`` for an unbound form (a freshly rendered screen marks
        nothing yet), so the initial render can use the same predicate as a
        re-render after a failed submission.
        """
        cleaned = getattr(self, "cleaned_data", None) or {}
        return bool(cleaned.get(self._remove_field_name(item)))

    @property
    def removed_items(self) -> list[SaleItem]:
        """Return the existing SaleItems this submission drops."""
        return [item for item in self.existing_items if self.is_removed(item)]

    @property
    def kept_items(self) -> list[SaleItem]:
        """Return the existing SaleItems this submission does not remove."""
        removed_pks = {item.pk for item in self.removed_items}
        return [item for item in self.existing_items if item.pk not in removed_pks]

    def clean(self) -> dict[str, Any]:
        """Validate quantities, harvest added lines, and reject an empty target."""
        cleaned = super().clean() or {}

        added: list[dict[str, Any]] = []
        for key, raw in self.data.items():
            if not key.startswith("new_qty_"):
                continue
            product_str = key.removeprefix("new_qty_")
            try:
                product_pk = uuid.UUID(product_str)
            except ValueError:
                self.add_error(
                    None,
                    "Uno de los productos agregados no es válido.",
                )
                continue
            try:
                quantity = int(raw)
            except (TypeError, ValueError):
                self.add_error(
                    None,
                    "La cantidad de cada producto agregado debe ser un entero "
                    "positivo.",
                )
                continue
            if quantity < 1:
                self.add_error(
                    None,
                    "La cantidad de cada producto agregado debe ser al menos 1.",
                )
                continue
            if quantity > MAX_ITEM_QUANTITY:
                self.add_error(
                    None,
                    "La cantidad de cada producto agregado no puede superar "
                    f"{MAX_ITEM_QUANTITY} unidades.",
                )
                continue
            added.append({"product_pk": product_pk, "quantity": quantity})

        cleaned["added_products"] = added
        if (
            not any(
                not cleaned.get(self._remove_field_name(item))
                for item in self.existing_items
            )
            and not added
        ):
            self.add_error(
                None,
                "La venta debe conservar al menos un producto.",
            )
        return cleaned


class CancelSaleForm(forms.Form):
    """Form collecting why a Sale is being cancelled (US 48).

    A cancellation nobody can explain is not auditable, so a reason from the
    closed ``Sale.CancellationReason`` vocabulary is mandatory, and ``otro``
    additionally requires a note. The form makes the requirement visible
    before submission; ``cancel_sale`` re-checks it under the row lock
    because the service is the authority, not this shape check.
    """

    reason = forms.ChoiceField(
        label="Motivo de la anulación",
        choices=Sale.CancellationReason.choices,
        widget=forms.RadioSelect,
    )
    notes = forms.CharField(
        required=False,
        label="Nota",
        max_length=500,
        widget=forms.Textarea(
            attrs={
                "rows": 3,
                "placeholder": "Explique brevemente qué ocurrió...",
            }
        ),
        help_text="Obligatoria cuando el motivo es «otro».",
    )

    def clean(self) -> dict[str, Any]:
        """Require a note when the reason is ``otro``."""
        cleaned = super().clean() or {}
        if (
            cleaned.get("reason") == Sale.CancellationReason.OTHER
            and not (cleaned.get("notes") or "").strip()
        ):
            self.add_error(
                "notes",
                "Escribe una nota que explique el motivo de la anulación.",
            )
        return cleaned


class SalesFilterForm(forms.Form):
    """Filter form for the Administrator's sales list.

    Validates input shape (date format, valid UUIDs) but does not enforce
    business rules. Empty fields are treated as "no filter" and skipped
    in the view queryset.
    """

    # Taken from the model instead of re-spelled here: this form and the
    # shared status badge render on the same screen, and they used to disagree
    # ("Cancelado" in the filter, "Cancelada" in the table) because the labels
    # were written twice. The values stay the internal ones - ``active``,
    # ``modified``, ``cancelled`` are already in saved URLs.
    STATUS_CHOICES: ClassVar[list[tuple[str, str]]] = [
        ("", "Todos"),
        *Sale.Status.choices,  # pyright: ignore[reportAssignmentType]
    ]

    date_from = forms.DateField(
        required=False,
        label="Fecha desde",
        widget=forms.DateInput(attrs={"type": "date"}),
    )
    date_to = forms.DateField(
        required=False,
        label="Fecha hasta",
        widget=forms.DateInput(attrs={"type": "date"}),
    )
    client = forms.ModelChoiceField(
        queryset=Client.objects.filter(is_active=True).order_by("business_name"),
        required=False,
        label="Cliente",
        empty_label="Todos",
    )
    vendor = forms.ModelChoiceField(
        queryset=User.objects.filter(is_active=True).order_by(
            "first_name", "last_name"
        ),
        required=False,
        label="Vendedor",
        empty_label="Todos",
    )
    status = forms.ChoiceField(
        required=False,
        label="Estado",
        choices=STATUS_CHOICES,
    )


#: The one wording for a reversed range. The dialog repeats it verbatim in its
#: own markup - a template cannot import a constant - and
#: ``test_export_modal.py`` asserts the two are the same string, so the visible
#: message and the 400 the endpoint serves can never drift apart.
INVERTED_RANGE_ERROR = "La fecha inicial no puede ser posterior a la fecha final."


class SalesExportForm(SalesFilterForm):
    """The Administrator's export submission: the list's filters, bounded.

    Subclasses ``SalesFilterForm`` instead of copying its fields so the export
    *cannot* drift from the list: every filter name, choice and queryset is
    inherited, and ``_apply_filters`` accepts the parent type. A separate form
    class is warranted only because the export inverts two things the list
    leaves open:

    - **The date range is required.** "No date" means "every date" on the list,
      which is right for browsing and wrong for extraction - an unbounded export
      is the accident the export exists to prevent (ADR 0011).
    - **The format is a choice, not a free string**, so the submitted value is
      checked against the formats the serializer can actually produce instead
      of reaching a filename or a header unchecked.
    """

    #: Inherited from the serializer that owns the vocabulary; the label is the
    #: extension uppercased, which is what the two formats are called anyway.
    FORMAT_CHOICES: ClassVar[list[tuple[str, str]]] = [
        (key, key.upper()) for key in EXPORT_CONTENT_TYPES
    ]

    format = forms.ChoiceField(
        label="Formato",
        choices=FORMAT_CHOICES,
        initial=DEFAULT_EXPORT_FORMAT,
        widget=forms.RadioSelect,
        # Not required at the field level, because a *missing* format is the
        # documented CSV default rather than a mistake. ``clean`` turns the
        # absent/empty value into that default, and an unknown one is still
        # rejected by ``validate``. Declaring it required instead would break
        # the default on bound forms: ``ChoiceField.initial`` only applies to an
        # unbound form, and both callers bind this one - the dialog to the
        # list's filters, the endpoint to the POST - so a request that simply
        # omitted the field would come back as "Este campo es obligatorio".
        required=False,
    )

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        """Make both date bounds mandatory on this form only, and default the format.

        The date requirement is the whole reason this class exists, so it is set
        per-instance rather than by redeclaring the fields: the inherited field
        objects are copied per instance by ``Field.__deepcopy__``, so mutating
        them cannot leak into ``SalesFilterForm``.

        The format default needs no help here. ``ChoiceField.initial`` fills in
        for the *unbound* instance the dialog renders, and ``clean`` covers the
        bound instance the endpoint validates, so the two callers never disagree
        about what an omitted format means. Declaring the field required would
        have broken both: an unbound dialog's radio group would still start
        unchecked by the endpoint's own reading, and a request that simply
        omitted the field would come back as "Este campo es obligatorio".
        """
        super().__init__(*args, **kwargs)
        for name in ("date_from", "date_to"):
            self.fields[name].required = True

    def clean(self) -> dict[str, Any]:
        """Apply the format default and reject an inverted range.

        Each complaint is attached to the field the user has to fix, which is
        what keeps "the error shows next to the field" true for the export's
        plain-text 400 page as well as for the dialog.
        """
        cleaned = super().clean() or {}
        if not cleaned.get("format"):
            cleaned["format"] = DEFAULT_EXPORT_FORMAT
        date_from = cleaned.get("date_from")
        date_to = cleaned.get("date_to")
        if date_from and date_to and date_from > date_to:
            self.add_error("date_from", INVERTED_RANGE_ERROR)
        return cleaned
