"""Forms for the sales domain.

Presentation-layer forms that validate input shape: dates, UUIDs, choice
values. The two bounds a sales *query* may never cross - a date after today,
and a range that runs backwards - are validated here too, once in
``SalesFilterForm.clean`` and inherited by ``SalesExportForm``, because they
are properties of the query the form represents rather than of any entity.
Domain behaviour (price resolution, sale lifecycle) stays in ``services.py``.
"""

from __future__ import annotations

import uuid
from typing import Any, ClassVar, TypedDict

from django import forms
from django.utils import timezone

from apps.accounts.models import User
from apps.customers.models import Client
from apps.sales.exporting import (
    DEFAULT_EXPORT_FORMAT,
    EXPORT_CONTENT_TYPES,
)
from apps.sales.models import MAX_ITEM_QUANTITY, Sale, SaleItem

#: The two sentences are re-exported from :mod:`core.date_range` so the
#: existing callers and tests keep importing them from this module; the rule
#: itself is shared with the audit and inventory screens.
from core.date_range import (  # noqa: F401  (re-exported for existing callers)
    FUTURE_DATE_ERROR,
    INVERTED_RANGE_ERROR,
    add_date_range_errors,
)

#: Form field prefixes of the modification screen. They are shared with the
#: Modification Conflict Attempt (ticket 10), which rebuilds the same POST
#: shape when the Vendor explicitly reopens a rejected edit, so the two
#: representations cannot drift apart.
ITEM_QUANTITY_FIELD_PREFIX = "item_qty_"
REMOVE_ITEM_FIELD_PREFIX = "remove_item_"
NEW_LINE_QUANTITY_FIELD_PREFIX = "new_qty_"

#: Price-reconfirmation prefixes (BR-026). ``new_price_<product_pk>`` carries
#: the price the Vendor was shown when the line was added - the accepted
#: reference the service call compares against what the domain resolves.
#: ``presented_price_<product_pk>`` is written only by the server when it
#: renders a difference block, so an explicit acceptance can tell "still the
#: prices on screen" from "the price moved again". Neither value is ever used
#: as the price to charge: ``modify_sale`` resolves every new line itself.
NEW_LINE_PRICE_FIELD_PREFIX = "new_price_"
PRESENTED_PRICE_FIELD_PREFIX = "presented_price_"


class AddedSaleLine(TypedDict):
    """One new line harvested from a modification submission.

    ``price`` is the amount the Vendor was shown when the line was added, or
    ``None`` when the submission carried no usable reference. It is compared
    against the domain's current price - never charged - so a missing value
    means "the price shown is unknown", which asks for the explicit
    acceptance instead of assuming the current price was seen.
    """

    product_pk: uuid.UUID
    quantity: int
    price: int | None


def _positive_int(raw: object) -> int | None:
    """Return ``raw`` as a positive integer, or None when it is not one.

    Submitted reference prices are session-free form state, so they are read
    defensively: anything that is not a whole positive ASCII number is
    treated as "no usable reference" instead of reaching a comparison with a
    nonsense amount. ``isdigit`` alone is not enough because it accepts
    Unicode digits such as ``"²"`` that ``int`` then refuses; the ASCII guard
    keeps the contract of this function from raising.
    """
    if not isinstance(raw, str):
        return None
    text = raw.strip()
    if not text.isascii() or not text.isdigit():
        return None
    try:
        value = int(text)
    except ValueError:
        # Python refuses a string beyond its int-conversion digit limit; a
        # crafted reference must read as unusable, never as a 500.
        return None
    return value if value > 0 else None


class ClientSearchForm(forms.Form):
    """Form for the Vendor flow's client search box.

    Validates the search term shape only (optional, free text); which
    fields the term is matched against and the business rule "only active
    Clients are shown" are applied as queryset filters in the view, not
    here.
    """

    search = forms.CharField(
        required=False,
        label="Buscar cliente",
        strip=True,
        max_length=200,
        widget=forms.TextInput(
            attrs={
                "type": "search",
                "placeholder": "Buscar por nombre, código o zona...",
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
    """Form validating one cart-line submission shape for ``sales:add_item``.

    The endpoint takes exactly one of two shapes:

    - ``quantity``: the absolute number of units the cart's ``-``/``+``
      controls or its numeric field ask for (1..999), optionally stamped
      with ``seq``, the per-line counter the browser bumps on every edit so
      the server can reject an out-of-order request (see
      ``VendorAddItemView``).
    - ``delta``: how many units a catalog tap adds to the line (the catalog
      sends 1). Relative on purpose: increments add up in any arrival order,
      so a tap can never overwrite a quantity the Vendor already set.

    Shape only: whether the Product is sellable for the selected Client is
    decided in the view through the pricing service, and the authoritative
    write is delegated to ``register_sale``.
    """

    product = forms.UUIDField()
    quantity = forms.IntegerField(
        required=False,
        min_value=1,
        max_value=MAX_ITEM_QUANTITY,
        widget=forms.NumberInput(
            attrs={"min": "1", "max": str(MAX_ITEM_QUANTITY), "inputmode": "numeric"},
        ),
    )
    delta = forms.IntegerField(
        required=False,
        min_value=1,
        max_value=MAX_ITEM_QUANTITY,
    )
    seq = forms.IntegerField(
        required=False,
        min_value=0,
        widget=forms.HiddenInput,
    )

    def clean(self) -> dict[str, Any]:
        """Require exactly one request shape: an exact quantity or an increment.

        Keyed on the submitted data rather than on the cleaned values: a
        quantity that failed its own bounds check must not also be told that
        no quantity was given.
        """
        cleaned = super().clean() or {}
        has_quantity = self.data.get("quantity") not in (None, "")
        has_delta = self.data.get("delta") not in (None, "")
        if has_quantity == has_delta:
            self.add_error(
                None,
                "Indica la cantidad de unidades o cuántas unidades agregar.",
            )
        return cleaned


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

    A new line also carries ``new_price_<product_pk>``: the price the Vendor
    was shown when the line was added (BR-026). It is a *reference*, never a
    price to charge - ``modify_sale`` resolves the current price itself. The
    view compares the two before saving and, on a difference, re-renders the
    page with ``presented_price_<product_pk>`` fields carrying the prices it
    just displayed; ``accept_prices`` is the one explicit action that saves
    with them. A missing or unusable reference is read as "the shown price is
    unknown" and asks for that same explicit acceptance, never as permission
    to save at whatever the current price happens to be.
    """

    version = forms.IntegerField(
        min_value=1,
        widget=forms.HiddenInput,
    )

    accept_prices = forms.BooleanField(required=False)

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
                        "aria-label": f"Cantidad de {item.product.name}",
                        "class": (
                            "h-10 w-14 rounded-lg border border-gray-300 bg-white "
                            "px-1 text-center text-base font-semibold text-gray-900 "
                            "focus:outline-none focus:ring-2 focus:ring-blue-500"
                        ),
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
        return f"{ITEM_QUANTITY_FIELD_PREFIX}{item.pk}"

    @staticmethod
    def _remove_field_name(item: SaleItem) -> str:
        """Return the field name for an existing SaleItem's remove checkbox."""
        return f"{REMOVE_ITEM_FIELD_PREFIX}{item.pk}"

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

    @property
    def presented_prices(self) -> dict[str, int]:
        """Return the prices the rendered difference block put on screen.

        Written only by the server's difference render, keyed by product id as
        text (the shape the added-line entries use). Read defensively for the
        same reason as the accepted reference: a malformed value must read as
        "this price was not presented", never be compared as an amount.
        """
        prices: dict[str, int] = {}
        for key, raw in self.data.items():
            if not key.startswith(PRESENTED_PRICE_FIELD_PREFIX):
                continue
            product_str = key.removeprefix(PRESENTED_PRICE_FIELD_PREFIX)
            try:
                uuid.UUID(product_str)
            except ValueError:
                continue
            price = _positive_int(raw)
            if price is not None:
                prices[product_str] = price
        return prices

    def clean(self) -> dict[str, Any]:
        """Validate quantities, harvest added lines, and reject an empty target."""
        cleaned = super().clean() or {}

        added: list[AddedSaleLine] = []
        for key, raw in self.data.items():
            if not key.startswith(NEW_LINE_QUANTITY_FIELD_PREFIX):
                continue
            product_str = key.removeprefix(NEW_LINE_QUANTITY_FIELD_PREFIX)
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
            added.append(
                {
                    "product_pk": product_pk,
                    "quantity": quantity,
                    "price": _positive_int(
                        self.data.get(f"{NEW_LINE_PRICE_FIELD_PREFIX}{product_str}")
                    ),
                }
            )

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


#: The cancellation note shares the inventory note's visual language
#: (UIX-111): a neutral border, comfortable inner padding and a soft focus
#: ring. The red error state is painted by the shared ``aria-invalid``
#: contract, so this class never duplicates a second validation rule.
_CANCEL_NOTE_CLASS = (
    "block w-full resize-y rounded-lg border border-gray-300 bg-white "
    "px-3.5 py-2.5 text-base text-gray-900 placeholder:text-gray-400 "
    "shadow-sm focus:border-blue-500 focus:outline-none "
    "focus:ring-2 focus:ring-blue-500/20"
)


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
                "class": _CANCEL_NOTE_CLASS,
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

    Validates input shape (date format, valid UUIDs) and the two date rules
    every sales filter shares: no date in the future, and a range that does not
    run backwards. Empty fields are still treated as "no filter" and skipped in
    the view queryset, so an open-ended range remains valid.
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

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        """Bound both date pickers, on every surface, with one pair of rules.

        ``max`` is set here rather than in the widget declaration because the
        limit is a *day*, not a fixed string, and because every form in this
        family must offer the same ceiling: ``SalesExportForm`` inherits it from
        this ``__init__``, so the export dialog's hand-written inputs and the
        list's rendered widget cannot end up with different bounds.

        ``date_to``'s lower bound follows the start live, exactly as the dialog's
        own input does: ``min=""`` is no bound at all, so an open start leaves
        the picker free while a chosen start stops it offering days before it.
        The expression names the list template's Alpine scope, which is the only
        place these widgets are rendered - the export dialog writes its inputs
        by hand and its 400 page is plain text, so inheriting the attribute
        costs nothing and buys one definition of the picker rules.

        This is a UX layer. The server-side half of the same rules is ``clean``
        below, which is what a crafted request still meets; a picker that merely
        greys a day out proves nothing on its own.
        """
        super().__init__(*args, **kwargs)
        today = timezone.localdate().isoformat()
        for name in ("date_from", "date_to"):
            self.fields[name].widget.attrs["max"] = today
        self.fields["date_to"].widget.attrs[":min"] = "dateFrom"

    def clean(self) -> dict[str, Any]:
        """Apply the shared date-range rule to the two bounds.

        No date may be later than today, and the range may not run backwards.
        Each complaint is attached to the field the user has to fix, which is
        what keeps "the error shows next to the field" true for the list's
        inline errors as well as for the export dialog and its 400 page.

        The checks are keyed on presence, not on ``required``: an open-ended
        range is a legitimate *filter* here ("everything up to today"), while
        ``SalesExportForm`` makes both bounds mandatory in its ``__init__`` and
        then inherits these exact checks - one rule, one implementation, no
        second copy to fall behind.
        """
        cleaned = super().clean() or {}
        add_date_range_errors(
            self,
            date_from=cleaned.get("date_from"),
            date_to=cleaned.get("date_to"),
        )
        return cleaned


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
        """Default the format; take the date rules from the parent.

        The two date rules - nothing after today, nothing backwards - now live
        once, in ``SalesFilterForm.clean``, and are inherited here rather than
        restated. The only thing this class adds to ``clean`` is the format
        default, which is its own concern and has nothing to do with dates.
        """
        cleaned = super().clean() or {}
        if not cleaned.get("format"):
            cleaned["format"] = DEFAULT_EXPORT_FORMAT
        return cleaned
