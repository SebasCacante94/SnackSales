"""Forms for the pricing domain.

Presentation-layer forms for the Administrator "Gestión de listas de precios"
create and update screens (ticket 04). They validate input *shape* only: the
"the name must not be blank" rule and the active-quota ceiling are business
rules owned by ``apps/pricing/services.py``, so the views can attach the
services' exact messages inline instead of restating the rules here (ADR 0009,
which keeps ``services.py`` the authority on the POST).
"""

from __future__ import annotations

from django import forms

_INPUT_CLASS = "w-full rounded border border-gray-300 px-3 py-2 text-sm"


class PriceListForm(forms.Form):
    """Form for creating and editing a PriceList.

    One form serves both screens because the two edit the same two fields: a
    PriceList's identity is its name and code, and both a new and an existing
    list start from an empty/bound pair with the same labels, help text and
    validation. The two views differ only in where the values come from (the
    request body vs. the stored list) and where a successful save lands
    (``pricing:detail`` in both cases).

    ``name`` is ``required=False`` on purpose: "the name must not be blank"
    lives only in ``create_pricelist``/``update_pricelist`` (raised as
    ``PriceListNameRequiredError``), so a whitespace-only name is rejected with
    the domain's own message instead of a form-specific paraphrase.
    ``required_name_fields`` is the single presentation-side record of which
    field the domain requires; the template reads it from the form, never
    restating the field name itself.

    Neither ``is_active`` nor ``is_default`` is a field. A list is always
    created active and never default (``create_pricelist`` decides), and
    changing an existing list's state or default role belongs exclusively to
    the toggle and ``set_default_pricelist`` endpoints (ticket 06), so a
    tampered ``is_active``/``is_default``/``status`` POST parameter is dropped
    by the form and can never move a list's state from a screen that only
    edits its name and code.
    """

    required_name_fields = ("name",)

    name = forms.CharField(
        label="Nombre",
        max_length=200,
        strip=True,
        required=False,
        widget=forms.TextInput(
            attrs={
                "class": _INPUT_CLASS,
                "placeholder": "Nombre de la lista de precios",
                "autocomplete": "off",
            }
        ),
    )
    code = forms.CharField(
        label="Código",
        max_length=50,
        strip=True,
        required=False,
        widget=forms.TextInput(
            attrs={
                "class": _INPUT_CLASS,
                "placeholder": "Código interno (opcional)",
                "autocomplete": "off",
            }
        ),
    )
