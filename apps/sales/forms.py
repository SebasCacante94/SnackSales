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
