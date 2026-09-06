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
from apps.sales.models import Sale, SaleItem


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
    positive integer. It does not enforce business rules: whether the
    Product is active or has a resolvable price for the selected Client is
    decided in the view via the pricing service, and the final write is
    delegated to ``register_sale``.
    """

    product = forms.UUIDField()
    quantity = forms.IntegerField(
        min_value=1,
        initial=1,
        widget=forms.NumberInput(attrs={"min": "1"}),
    )


class ModifySaleForm(forms.Form):
    """Form validating the target state of a Sale being modified.

    Lays out one quantity field per existing (original) SaleItem so the
    Vendor can edit how many units each keeps, with the unit_price frozen
    at registration value (BR-005). New lines are submitted as
    ``new_qty_<product_pk>`` inputs built client-side and associated with
    the form via the HTML ``form`` attribute; their prices are resolved at
    modification time by the service. Only input shape is validated here
    (positive ints, well-formed product UUIDs); whether a Product may be
    added and the resulting Sale state are decisions left to
    ``modify_sale``.
    """

    def __init__(self, sale: Sale, *args: Any, **kwargs: Any) -> None:
        """Declare one quantity field per existing SaleItem."""
        super().__init__(*args, **kwargs)
        self.sale = sale
        self.existing_items = list(sale.items.select_related("product").all())
        for item in self.existing_items:
            self.fields[self._item_field_name(item)] = forms.IntegerField(
                min_value=1,
                label=f"{item.product.name} (cantidad)",
                initial=item.quantity,
                widget=forms.NumberInput(
                    attrs={
                        "min": "1",
                        "inputmode": "numeric",
                        "data-line-qty": "",
                    }
                ),
            )

    @staticmethod
    def _item_field_name(item: SaleItem) -> str:
        """Return the field name for an existing SaleItem's quantity."""
        return f"item_qty_{item.pk}"

    def clean(self) -> dict[str, Any]:
        """Validate submitted quantities and harvest the added product lines."""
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
            added.append({"product_pk": product_pk, "quantity": quantity})

        cleaned["added_products"] = added
        return cleaned


class SalesFilterForm(forms.Form):
    """Filter form for the Administrator's sales list.

    Validates input shape (date format, valid UUIDs) but does not enforce
    business rules. Empty fields are treated as "no filter" and skipped
    in the view queryset.
    """

    STATUS_CHOICES: ClassVar[list[tuple[str, str]]] = [
        ("", "Todos"),
        (Sale.Status.ACTIVE, "Activo"),
        (Sale.Status.MODIFIED, "Modificado"),
        (Sale.Status.CANCELLED, "Cancelado"),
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
