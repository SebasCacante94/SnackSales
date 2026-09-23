"""Forms for the products domain.

Presentation-layer form for the Administrator "Nuevo producto" screen. It
validates input shape only: the required-name and photo business rules are
enforced in ``services.py`` (the services are the authority, per ADR 0008).
"""

from __future__ import annotations

from django import forms

from apps.products.validators import validate_product_photo

_INPUT_CLASS = "w-full rounded border border-gray-300 px-3 py-2 text-sm"

_PHOTO_INPUT_CLASS = (
    "block w-full text-sm text-gray-700 "
    "file:mr-3 file:rounded file:border-0 file:bg-gray-100 "
    "file:px-3 file:py-1.5 file:text-sm file:text-gray-700"
)


class ProductCreateForm(forms.Form):
    """Form for the Administrator "Nuevo producto" screen.

    Exposes every Product display field an Administrator may type. The name is
    left optional in shape on purpose: the "name must not be blank" rule lives
    only in ``create_product`` (raised as ``ProductNameRequiredError``), so the
    view can attach the service's exact message inline instead of duplicating
    the business rule here. The photo field reuses ``validate_product_photo``
    for early inline feedback - never the only barrier, per ADR 0008, which
    keeps ``create_product`` authoritative.

    ``required_name_fields`` is the single presentation-side record of which
    fields the domain requires; the view and template read it from the form,
    never restating the field names themselves.

    ``is_active`` is deliberately not a field: Products are always created
    active, and a tampered ``is_active``/``status`` POST parameter is ignored
    by the form and can never change the created Product's state.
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
                "placeholder": "Nombre del producto",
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
    description = forms.CharField(
        label="Descripción",
        strip=True,
        required=False,
        widget=forms.Textarea(
            attrs={
                "class": _INPUT_CLASS,
                "rows": "3",
                "placeholder": "Descripción del producto (opcional)",
            }
        ),
    )
    photo = forms.FileField(
        label="Foto",
        required=False,
        validators=[validate_product_photo],
        widget=forms.FileInput(
            attrs={
                "class": _PHOTO_INPUT_CLASS,
                "accept": "image/png,image/jpeg,image/webp",
                "x-ref": "photoFile",
                "@change": "onFileSelected($event)",
            }
        ),
    )
