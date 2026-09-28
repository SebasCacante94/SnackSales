"""Forms for the pricing domain.

Presentation-layer forms for the Administrator "Gestión de listas de precios"
create/update screens (ticket 04) and for the price grid of a list (ticket 05).
They validate input *shape* only: the "the name must not be blank" rule, the
active-quota ceiling and every price rule (integer pesos, ``MIN_PRICE``) are
business rules owned by ``apps/pricing/services.py``, so the views can attach
the services' exact messages inline instead of restating the rules here (ADR
0009, which keeps ``services.py`` the authority on the POST).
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


class PriceListItemForm(forms.Form):
    """Parser for one submitted grid row of the price grid (ticket 05).

    A row is identified by the ``Product`` it edits, never by a posted price
    list id: the list comes from the URL the row was rendered on, so a tampered
    ``price_list_id`` cannot move a price between lists. This form therefore
    only checks that the row names a product and hands the view the submitted
    price as a stripped string.

    The price itself is *not* validated here. Integer pesos and ``MIN_PRICE``
    are domain rules (``normalize_price`` in ``services.py``, mirrored by a
    database ``CheckConstraint``), so they are answered by
    ``add_pricelist_item``/``update_pricelist_item`` and rendered inline in the
    same row. Validating them a second time here would mean two sources of truth
    for one rule, and this form could not present the service's own message.

    ``price`` is ``required=False`` because an empty submission is a legitimate
    no-op, not a validation error: the row says "this product has no price in
    this list" and an empty input must leave that untouched. Only the explicit
    removal action ever removes a price.

    The form is never rendered, only parsed: the row template renders the row's
    own input and the service's message, so a widget here would never be read.
    """

    product_id = forms.UUIDField()
    price = forms.CharField(label="Precio", required=False, strip=True)
