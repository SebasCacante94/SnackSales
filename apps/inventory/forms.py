"""Forms for the Administrator inventory screens.

Presentation only: a form describes the shape of what a screen accepts and
hands the value to the service that owns the rule. No business decision is
made here - the minimum is a threshold the domain validates, the count is a
physical truth the domain counts, and a form's job ends at "this is not a
whole number".
"""

from __future__ import annotations

from django import forms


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
            attrs={"class": "w-32 rounded border border-gray-300 px-3 py-2 text-sm"}
        ),
    )
