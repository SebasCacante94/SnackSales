"""Forms for the Administrator inventory screens.

Presentation only: a form describes the shape of what a screen accepts and
hands the value to the service that owns the rule. No business decision is
made here - the minimum is a threshold the domain validates, the quantity of
an entry or a loss is a physical move the domain judges, and a form's job ends
at "this is not a whole number". That is why no field declares a ``min_value``
or a finite range: ``> 0``, ``>= 0`` and the available balance are business
rules owned by ``register_entry``, ``register_loss``, ``register_correction``
and ``set_minimum_level``, and the screen must show their sentence rather than
a generic shape complaint.
"""

from __future__ import annotations

from django import forms

_FIELD_CLASS = "w-32 rounded border border-gray-300 px-3 py-2 text-sm"
_NOTE_CLASS = "w-full rounded border border-gray-300 px-3 py-2 text-sm"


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
        widget=forms.NumberInput(attrs={"class": _FIELD_CLASS}),
    )


class StockEntryForm(forms.Form):
    """An Entrada: units physically entering the warehouse.

    The origin is not a field. This screen records the ``general`` origin
    (a plain arrival); the sale-linked origin is a separate door with no
    screen in v1. The quantity's ``> 0`` rule belongs to ``register_entry``
    (FR-039), so a zero or negative submission comes back as the domain's
    own sentence attached to the field.
    """

    quantity = forms.IntegerField(
        label="Cantidad",
        help_text="Unidades que ingresan al inventario. Debe ser mayor que cero.",
        widget=forms.NumberInput(attrs={"class": _FIELD_CLASS}),
    )
    note = forms.CharField(
        label="Nota (opcional)",
        required=False,
        widget=forms.Textarea(
            attrs={"rows": 2, "class": _NOTE_CLASS, "placeholder": "Motivo o detalle"}
        ),
    )


class StockLossForm(forms.Form):
    """A Merma: damaged, expired or otherwise disappeared units (FR-039).

    The service dictates the negative sign of the stored movement; the screen
    only asks how many units left. ``> 0`` and "not more than the balance"
    are the service's rules, so both come back inline from
    ``register_loss`` with the numbers the refusal was judged against.
    """

    quantity = forms.IntegerField(
        label="Cantidad",
        help_text=(
            "Unidades que salen por daño, vencimiento o pérdida. "
            "Debe ser mayor que cero."
        ),
        widget=forms.NumberInput(attrs={"class": _FIELD_CLASS}),
    )
    note = forms.CharField(
        label="Nota (opcional)",
        required=False,
        widget=forms.Textarea(
            attrs={"rows": 2, "class": _NOTE_CLASS, "placeholder": "Motivo de la merma"}
        ),
    )


class StockCorrectionForm(forms.Form):
    """A Corrección: a signed physical difference, including zero.

    ``delta`` carries the physical direction - positive means merchandise
    entered, negative means it left - and zero is legal because confirming
    that the balance already matched is evidence (FR-039). Wholeness is the
    field's shape; the sign convention and the zero-kept-as-evidence rule
    belong to ``register_correction``.
    """

    delta = forms.IntegerField(
        label="Diferencia",
        help_text=(
            "Positivo para entrada, negativo para salida. Un valor de 0 "
            "registra que el saldo se verificó."
        ),
        widget=forms.NumberInput(attrs={"class": _FIELD_CLASS}),
    )
    note = forms.CharField(
        label="Nota (opcional)",
        required=False,
        widget=forms.Textarea(
            attrs={"rows": 2, "class": _NOTE_CLASS, "placeholder": "Qué se encontró"}
        ),
    )
