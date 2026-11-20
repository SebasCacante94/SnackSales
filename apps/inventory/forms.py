"""Forms for the Administrator inventory screens.

Presentation only: a form describes the shape of what a screen accepts and
hands the value to the service that owns the rule. No business decision is
made here - the minimum is a threshold the domain validates, the quantity of
an entry or a loss is a physical move the domain judges, a count is the
physical truth the counting service registers, and a form's job ends at "this
is not a whole number" or "this note is longer than the operational ceiling".
That is why no field declares a Django ``min_value``/``max_value`` business
validation: ``> 0``, ``>= 0`` and the available balance are rules owned by
``register_entry``, ``register_loss``, ``register_count``,
``set_minimum_level`` and ``activate_stock_control``, and the screen must
show their sentence rather than a generic shape complaint. The native
``min``/``max``/``step`` attributes of the movement quantity inputs are a
presentation layer only (UIX-075): they let the browser paint the red invalid
state and mirror the same boundary the Alpine guard checks, while the
submitted value still reaches the service and is judged there.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import TYPE_CHECKING, Any
from uuid import UUID

from django import forms
from django.utils import timezone

from apps.inventory.models import StockMovement

#: The two sentences are re-exported from :mod:`core.date_range` so the
#: inventory tests can keep importing them from here; the rule itself is
#: shared with the sales and audit screens.
from core.date_range import (  # noqa: F401  (re-exported for existing callers)
    FUTURE_DATE_ERROR,
    INVERTED_RANGE_ERROR,
    add_date_range_errors,
)

if TYPE_CHECKING:
    from apps.products.models import Product

_FIELD_CLASS = "w-32 rounded border border-gray-300 px-3 py-2 text-sm"
_NOTE_CLASS = "w-full rounded border border-gray-300 px-3 py-2 text-sm"
_FILTER_INPUT_CLASS = (
    "mt-1 block w-full rounded border border-gray-300 px-3 py-2 text-sm"
)

#: Hide the browser's native number spinners. The module reads whole units
#: and the operator types them; the stepper arrows add visual noise and invite
#: accidental increments, so every numeric field uses the same clean box.
_NO_SPINNER_CLASS = (
    "[appearance:textfield] "
    "[&::-webkit-inner-spin-button]:appearance-none "
    "[&::-webkit-outer-spin-button]:appearance-none"
)

#: The focus treatment every numeric input in the module shares. The browser's
#: native black outline would paint over the error border while the operator
#: is still typing, so it is removed and replaced with a semantic ring: blue
#: while the value is valid, red while it is invalid (UIX-082). The stacked
#: ``invalid:focus:`` variants out-specify the blue focus classes, so the red
#: halo wins only when the field is actually invalid.
_FOCUS_RING_CLASS = (
    "focus:outline-none focus:ring-2 "
    "focus:border-blue-500 focus:ring-blue-500/20 "
    "invalid:focus:border-red-500 invalid:focus:ring-red-500/25"
)

#: The quantity input every movement form shares. The native ``min``/``max``/
#: ``step`` attributes (set per operation below) drive the ``:invalid``
#: pseudo-class, so the red border and tint appear exactly when the browser
#: considers the value out of range - the same rule the Alpine guard applies
#: (UIX-075). The neutral empty field stays valid, hence gray.
_QUANTITY_CLASS = (
    "w-32 rounded border border-gray-300 px-3 py-2 text-sm "
    "invalid:border-red-500 invalid:bg-red-50/40 "
    + _NO_SPINNER_CLASS
    + " "
    + _FOCUS_RING_CLASS
)

#: The Configurar minimum input. Unlike a movement quantity, an empty minimum
#: is invalid (the field is required), so the native ``:invalid`` state also
#: drives the red border before the operator types (BUG-081).
_MINIMUM_CLASS = (
    "w-32 rounded border border-gray-300 px-3 py-2 text-sm "
    "invalid:border-red-500 invalid:bg-red-50/40 "
    + _NO_SPINNER_CLASS
    + " "
    + _FOCUS_RING_CLASS
)

#: The keystrokes a whole-unit movement never needs. A number input would
#: otherwise accept an exponent (``e``), a decimal separator (``.`` or ``,``)
#: and the signs, which are exactly the shapes every inventory quantity rule
#: rejects. Blocking them at the keyboard keeps the value whole before the
#: submit guard (BUG-074) even looks at it; a paste still meets the field and
#: the service, so nothing is enforced only here.
_INTEGER_KEYDOWN = (
    "if ($event.ctrlKey || $event.metaKey || $event.altKey) return; "
    "if (['.', ',', '-', '+', 'e', 'E'].includes($event.key)) "
    "$event.preventDefault()"
)

#: Pasting a decimal, a sign or an exponent is refused whole. Sanitizing a
#: pasted value would silently change what the operator tried to enter; a
#: refusal leaves the field untouched and the client message explains the
#: rule.
_INTEGER_PASTE = (
    "let text = ($event.clipboardData || window.clipboardData).getData('text'); "
    "if (!/^\\d+$/.test(text.trim())) $event.preventDefault()"
)


class QuantityInput(forms.NumberInput):
    """A quantity input whose empty state stays visually neutral.

    The form still requires the value server-side, but Django's default would
    render the native ``required`` attribute and the browser would paint an
    empty field as ``:invalid`` before the operator types anything. UIX-075
    reserves the red border for a typed value that violates the range, so the
    empty field stays gray and only the disabled submit says "pick a number".
    """

    def use_required_attribute(self, _initial: Any) -> bool:
        """Do not let the browser mark the untouched empty field invalid."""
        return False


#: The note is a short operational justification, not a document. The ceiling
#: matches the sale-cancellation note (``apps/sales/forms.py``) so the business
#: reads one limit wherever it is asked for a written reason. It is a shape
#: rule of the screen, not a storage limit: ``StockMovement.note`` stays a
#: ``TextField`` because the ledger also carries service-generated notes.
NOTE_MAX_LENGTH = 500


def _note_field(*, placeholder: str) -> forms.CharField:
    """Build the optional note shared by the two physical-operation panels.

    ``max_length`` does double duty: Django renders the HTML ``maxlength``
    attribute from it (the browser stops the excess before it is typed) and
    the server rejects a crafted over-limit submission with the contextual
    sentence below, so the ledger never receives an unbounded note. The
    message repeats the actual length because that is what tells the
    Administrator how much has to be cut.
    """
    return forms.CharField(
        label="Nota (opcional)",
        required=False,
        max_length=NOTE_MAX_LENGTH,
        error_messages={
            "max_length": (
                "La nota no puede superar los %(limit_value)s caracteres "
                "(actualmente tiene %(show_value)s caracteres)."
            )
        },
        widget=forms.Textarea(
            attrs={"rows": 2, "class": _NOTE_CLASS, "placeholder": placeholder}
        ),
    )


#: Prefix of the per-Product form field of the batch count. One field per
#: Product is both what the screen renders and what makes a repeated product
#: impossible to produce from the interface; the service still classifies a
#: crafted duplicate as a conflict for that Product.
BATCH_COUNT_FIELD_PREFIX = "count_"


def batch_count_field_name(product_id: UUID) -> str:
    """Return the POST field name that carries one Product's submitted count."""
    return f"{BATCH_COUNT_FIELD_PREFIX}{product_id}"


class MinimumLevelForm(forms.Form):
    """The minimum of one Product, as the Configurar expansion renders it.

    Shape, not the rule. The field insists on a whole number (that much is
    shape) and deliberately declares no ``min_value``: ``>= 0`` is a business
    rule (FR-034) that belongs to ``set_minimum_level``, so a negative
    submission reaches the service and comes back with the service's own
    sentence attached to this field - the screen never speaks of a count it
    was never asked for.
    """

    min_level = forms.IntegerField(
        label="Mínimo",
        help_text=(
            "Si la existencia es igual o menor que este valor, el producto "
            "se marca como existencia baja. Un mínimo de 0 desactiva el aviso."
        ),
        widget=forms.NumberInput(
            attrs={
                "class": _MINIMUM_CLASS,
                "inputmode": "numeric",
                "min": "0",
                "step": "1",
                "aria-describedby": "minimo-feedback",
                ":aria-invalid": "invalid",
                "x-on:keydown": _INTEGER_KEYDOWN,
                "x-on:paste": _INTEGER_PASTE,
            }
        ),
    )


class StockActivationForm(forms.Form):
    """The physical count that opens a control generation (ticket 06).

    Shape only. The field insists on a whole number (that much is shape);
    ``>= 0`` is a business rule (FR-036) that belongs to
    ``activate_stock_control``, so a negative submission reaches the service
    and comes back with its own sentence attached to this field. The count is
    the physical truth the new generation starts from - on a reactivation the
    service bridges the frozen balance through the ``initial`` movement - and
    the form deliberately carries no expected balance: the page reads the
    frozen balance to explain the bridge, never to guard a submission.
    """

    count = forms.IntegerField(
        label="Conteo inicial",
        help_text=(
            "Unidades contadas físicamente. Debe ser un número entero mayor "
            "o igual a cero."
        ),
        widget=forms.NumberInput(attrs={"class": _FIELD_CLASS, "inputmode": "numeric"}),
    )
    min_level = forms.IntegerField(
        label="Stock mínimo",
        required=False,
        help_text=(
            "Umbral de alerta opcional. Debe ser un número entero mayor o igual a cero."
        ),
        widget=forms.NumberInput(attrs={"class": _FIELD_CLASS, "inputmode": "numeric"}),
    )

    def add_error(self, field: str | None, error: Any) -> None:
        """Mark invalid activation inputs for the shared field partial."""
        super().add_error(field, error)
        if field in self.fields:
            widget = self.fields[field].widget
            classes = widget.attrs.get("class", "")
            if "border-red-500" not in classes:
                widget.attrs["class"] = (
                    f"{classes} border-red-500 focus:border-red-500 focus:ring-red-500"
                )
            widget.attrs["aria-invalid"] = "true"


class StockEntryForm(forms.Form):
    """An Entrada: units physically entering the warehouse.

    The origin is not a field. This screen records the ``general`` origin
    (a plain arrival); the sale-linked origin is a separate door with no
    screen in v1. The quantity's ``> 0`` rule belongs to ``register_entry``
    (FR-039), so a zero or negative submission comes back as the domain's
    own sentence attached to the field.
    """

    quantity = forms.IntegerField(
        label="Cantidad a ingresar",
        help_text="Se suman a la existencia actual.",
        widget=QuantityInput(
            attrs={
                "class": _QUANTITY_CLASS,
                "inputmode": "numeric",
                "min": "1",
                "step": "1",
                "aria-describedby": "cantidad-feedback",
                ":aria-invalid": "invalid",
                "x-on:keydown": _INTEGER_KEYDOWN,
                "x-on:paste": _INTEGER_PASTE,
            }
        ),
    )
    note = _note_field(placeholder="Motivo o detalle")


class StockLossForm(forms.Form):
    """A Merma: damaged, expired or otherwise disappeared units (FR-039).

    The service dictates the negative sign of the stored movement; the screen
    only asks how many units left. ``> 0`` and "not more than the balance"
    are the service's rules, so both come back inline from
    ``register_loss`` with the numbers the refusal was judged against.
    """

    quantity = forms.IntegerField(
        label="Cantidad a descontar",
        help_text="Se descuentan de la existencia actual.",
        widget=QuantityInput(
            attrs={
                "class": _QUANTITY_CLASS,
                "inputmode": "numeric",
                "min": "1",
                "step": "1",
                "aria-describedby": "cantidad-feedback",
                ":aria-invalid": "invalid",
                "x-on:keydown": _INTEGER_KEYDOWN,
                "x-on:paste": _INTEGER_PASTE,
            }
        ),
    )
    note = _note_field(placeholder="Motivo de la merma")


class StockCountForm(forms.Form):
    """The absolute physical count of one Product, with its operation key.

    The count is authoritative at registration: the field declares no
    ``min_value`` and the form carries no expected-quantity companion, because
    "the shelf has N units" is a physical truth the domain judges (FR-036) and
    a balance that moved while the Administrator was typing must not block it.
    Wholeness is the field's shape; ``>= 0`` belongs to ``register_count`` and
    comes back as its own sentence attached to this field.

    ``operation_id`` is the draft's operation key, a transport for the
    counting service's ``(operation_id, product)`` idempotency. It is
    required and minted by the page render, so the form is idempotent even
    without JavaScript: a double submission of the same rendered page replays
    the key. The client-side draft adopts that key rather than minting a
    second one; only a discarded draft starts a new operation.

    ``note`` is the optional justification of the physical adjustment
    (UIX-083), the same shape the Entrada and Merma panels ask for: a
    free-text reason with the module's shared 500-character ceiling. The
    service carries it into the ledger row and includes it in the BR-032
    replay comparison, so two submissions that differ only by their note are
    a conflict rather than a silent rewrite.
    """

    count = forms.IntegerField(
        label="Cantidad física contada",
        help_text="Reemplaza la existencia registrada.",
        widget=QuantityInput(
            attrs={
                "class": _QUANTITY_CLASS,
                "inputmode": "numeric",
                "min": "0",
                "step": "1",
                "aria-describedby": "cantidad-feedback",
                ":aria-invalid": "invalid",
                "x-ref": "count",
                "x-model": "value",
                "x-on:input": "fieldErrorVisible = false",
                "x-on:input.debounce.300ms": "persist()",
                "x-on:keydown": _INTEGER_KEYDOWN,
                "x-on:paste": _INTEGER_PASTE,
            }
        ),
    )
    note = _note_field(placeholder="Motivo o detalle del conteo")
    operation_id = forms.UUIDField(
        widget=forms.HiddenInput(attrs={"x-ref": "operationId"}),
    )


#: The movement kinds the selector offers, minus the retired Corrección
#: operation (UIX-073). Historical ``correction`` rows stay readable in the
#: ledger and keep their model label; only the filter option is gone.
FILTERABLE_MOVEMENT_KINDS: tuple[str, ...] = tuple(
    value
    for value, _label in StockMovement.Kind.choices
    if value != StockMovement.Kind.CORRECTION
)

#: The selector's options: the filterable kinds plus the neutral "all" value.
#: The labels come from the model's closed vocabulary, so the screen can never
#: invent a kind of its own - a new real kind appears here by declaring itself
#: in ``StockMovement.Kind``.
MOVEMENT_KIND_CHOICES: list[tuple[str, str]] = [
    ("", "Todos"),
    *[
        (value, label)
        for value, label in StockMovement.Kind.choices
        if value != StockMovement.Kind.CORRECTION
    ],
]


class MovementFilterForm(forms.Form):
    """Filters for Movimientos and the per-product history.

    Product search, movement kind and the date range the two read-only ledger
    surfaces share. The product search is a case-insensitive substring over
    the Product's name and code, exactly like Existencias; the history page
    reuses this form with the product field removed, because the page itself
    names the one Product it reads.

    The date rules are the ones the sales and audit screens already state:
    nothing after today, and a range that does not run backwards. The pickers
    carry the same ceiling and live floor; ``clean`` is the server-side half
    of those rules, and a crafted request still meets it. Empty bounds mean
    "no bound", so an open-ended range is a legitimate query - the default
    current-month window is applied by the view, not here.
    """

    q = forms.CharField(
        required=False,
        label="Producto",
        max_length=100,
        widget=forms.TextInput(
            attrs={
                "class": _FILTER_INPUT_CLASS,
                "placeholder": "Por nombre o código",
                "autocomplete": "off",
            }
        ),
    )
    kind = forms.ChoiceField(
        required=False,
        label="Tipo",
        choices=MOVEMENT_KIND_CHOICES,
        widget=forms.Select(attrs={"class": _FILTER_INPUT_CLASS}),
    )
    date_from = forms.DateField(
        required=False,
        label="Desde",
        widget=forms.DateInput(attrs={"type": "date", "class": _FILTER_INPUT_CLASS}),
    )
    date_to = forms.DateField(
        required=False,
        label="Hasta",
        widget=forms.DateInput(attrs={"type": "date", "class": _FILTER_INPUT_CLASS}),
    )

    def __init__(
        self, *args: Any, include_product_search: bool = True, **kwargs: Any
    ) -> None:
        """Cap both pickers at today and bind the end's floor to the start.

        Args:
            *args: The positional arguments Django forms accept (data, files).
            include_product_search: Whether the product search field is part
                of this form. The history page passes False because its
                Product is fixed by the URL and a second name filter would
                only repeat the header.
            **kwargs: The keyword arguments Django forms accept.

        The ``max`` bound is a day ceiling computed per instance, never a
        frozen string, so it follows the business date. The ``:min`` binding
        names the template's Alpine scope, which is where the widgets are
        rendered - the same picker contract the sales and audit lists use.
        """
        super().__init__(*args, **kwargs)
        if not include_product_search:
            self.fields.pop("q", None)
        today = timezone.localdate().isoformat()
        for name in ("date_from", "date_to"):
            self.fields[name].widget.attrs["max"] = today
        self.fields["date_to"].widget.attrs[":min"] = "dateFrom"

    def clean(self) -> dict[str, Any]:
        """Apply the shared date-range rules to the two bounds.

        Each complaint is attached to the field the user has to fix, which is
        what keeps "the error shows next to the field" true for the inline
        rendering. The checks are keyed on presence, not on ``required``: an
        open-ended range is a legitimate query here.
        """
        cleaned = super().clean() or {}
        add_date_range_errors(
            self,
            date_from=cleaned.get("date_from"),
            date_to=cleaned.get("date_to"),
        )
        return cleaned


class StockBatchCountForm(forms.Form):
    """One shelf walk: the count of every Product, under one operation key.

    The batch page renders one field per Product, which is what makes a
    repeated product impossible *from the interface*. The service still owns
    the duplicate rule: a crafted POST that repeats one product's field is
    collected here in submission order and handed to ``register_batch_counts``
    as the two independent rows it is, so the service classifies both as a
    conflict for that Product. ``operation_id`` is the one key shared by the
    whole walk, minted by the page render, so a lost response can be replayed
    idempotently. The page keeps no browser draft: a successful POST redirects
    to a clean GET and the result rows are the record.

    Wholeness is the field's shape only. A negative count is a whole number
    and reaches the service, which classifies it as an ``error`` row with its
    own sentence; ``>= 0`` is the domain's rule (FR-036), never the form's.
    An empty field is an untouched Product: it is not submitted at all.
    """

    operation_id = forms.UUIDField(widget=forms.HiddenInput())

    def __init__(self, *args: Any, products: Iterable[Product], **kwargs: Any) -> None:
        """Build one count field per Product, in the order given.

        Args:
            *args: The positional arguments Django forms accept (data, files).
            products: The Products the page lists, in render order. The same
                iterable decides the field names and the order the submitted
                rows are handed to the service.
            **kwargs: The keyword arguments Django forms accept.
        """
        self.products: tuple[Product, ...] = tuple(products)
        #: The non-empty submitted pairs, in product order and then in
        #: submission order for a repeated product. Populated by ``clean``.
        self.counts: list[tuple[Product, int]] = []
        super().__init__(*args, **kwargs)
        for product in self.products:
            self.fields[batch_count_field_name(product.pk)] = forms.IntegerField(
                required=False,
                widget=forms.NumberInput(
                    attrs={
                        "class": (
                            "w-full max-w-[10rem] rounded border border-gray-300 "
                            "px-3 py-2 text-sm invalid:border-red-500 "
                            "invalid:bg-red-50 disabled:cursor-not-allowed "
                            "disabled:bg-gray-100 disabled:text-gray-500"
                        ),
                        "inputmode": "numeric",
                        "min": "0",
                        "step": "1",
                        "aria-label": f"Conteo de {product.name}",
                        # The browser stops the minus sign before it reaches
                        # the service; min/step and the server rule still guard
                        # a paste or a JavaScript-free submission.
                        "x-on:keydown": (
                            "if ($event.key === '-' || $event.key === '+') "
                            "$event.preventDefault()"
                        ),
                    }
                ),
            )

    def disable(self, product_id: UUID) -> None:
        """Render one Product's count field disabled, without ignoring a POST.

        The HTML ``disabled`` attribute only stops the browser from sending
        the field; the server still reads a crafted value and hands it to the
        service, which classifies the frozen-control refusal as that row's
        ``error``. Disabling is presentation, never authorization.
        """
        field = self.fields.get(batch_count_field_name(product_id))
        if field is not None:
            field.widget.attrs["disabled"] = "disabled"

    def mark_invalid(self, product_id: UUID) -> None:
        """Paint one count field as the row the operator has to correct.

        A negative count is refused by the service, not by the form, so the
        widget has no Django error to style. The same red treatment is also
        applied to a shape error (a fractional value, for example): one visual
        rule for every invalid count, while the server remains the authority.
        """
        field = self.fields.get(batch_count_field_name(product_id))
        if field is None:
            return
        css = str(field.widget.attrs.get("class", ""))
        if " border-red-500" not in css:
            css = css.replace("border-gray-300", "border-red-500")
            field.widget.attrs["class"] = f"{css} bg-red-50"
        field.widget.attrs["aria-invalid"] = "true"

    def clean(self) -> dict[str, Any]:
        """Collect every submitted count, duplicates included.

        A single value is validated by its own Django field. When a crafted
        POST repeats a Product's field, the last value is what the field
        itself sees, so each repetition is parsed here to keep the full set
        and to refuse a malformed value that would otherwise hide behind a
        valid one. The collected pairs are what the view hands to
        ``register_batch_counts``.
        """
        cleaned = super().clean() or {}
        counts: list[tuple[Product, int]] = []
        parser = forms.IntegerField()
        for product in self.products:
            name = batch_count_field_name(product.pk)
            values = (
                self.data.getlist(name)
                if hasattr(self.data, "getlist")
                else [self.data.get(name)]
            )
            if len(values) <= 1:
                value = cleaned.get(name)
                if value is not None:
                    counts.append((product, value))
                continue
            for raw in values:
                if raw is None or not str(raw).strip():
                    continue
                try:
                    counts.append((product, parser.clean(raw)))
                except forms.ValidationError as error:
                    self.add_error(name, error)
        self.counts = counts
        # An empty walk has no domain operation to classify, so it is refused
        # as a form-level shape error instead of reaching the service. A walk
        # that already has a field error keeps that complaint alone: telling
        # the Administrator both "that value is not a whole number" and
        # "write at least one count" would describe one mistake twice.
        if not counts and not any(self.errors.get(name) for name in self.fields):
            raise forms.ValidationError("Escribe al menos un conteo para registrar.")
        return cleaned
