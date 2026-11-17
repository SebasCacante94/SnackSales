"""Forms for the products domain.

Presentation-layer form for the Administrator "Nuevo producto" screen. It
validates input shape only: the required-name and photo business rules are
enforced in ``services.py`` (the services are the authority, per ADR 0008).
"""

from __future__ import annotations

from typing import Any

from django import forms

from apps.products.validators import validate_product_photo
from core.form_styles import FILE_PICKER_BUTTON_CLASS, FILE_PICKER_STATUS_TEXT_CLASS

_INPUT_CLASS = "w-full rounded border border-gray-300 px-3 py-2 text-sm"

# The surrounding card owns the box border and its hover state; the input
# composes only the picker button and the neutral status text (UIX-099).
_PHOTO_INPUT_CLASS = (
    f"block w-full cursor-pointer {FILE_PICKER_STATUS_TEXT_CLASS} "
    f"{FILE_PICKER_BUTTON_CLASS}"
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


class ProductUpdateForm(ProductCreateForm):
    """Form for the Administrator "Editar producto" screen.

    Reuses the create form's editable fields (name, code, description,
    photo) plus an explicit ``clear_photo`` boolean that translates the
    three photo states understood by ``update_product`` (ADR 0008, ticket
    05):

    - no new file + unchecked ``clear_photo`` -> keep the stored photo;
    - new file -> replace - ``clean`` forces ``clear_photo`` off whenever a
      file is present, so a tampered "replace + remove" combination is never
      passed to the service (which still guards it), and the partial hides
      the "Quitar imagen" affordance while a file is selected;
    - ``clear_photo`` checked without a new file -> remove.

    ``is_active`` is deliberately not a field, exactly as on create: state
    changes belong to the status toggle, and a tampered
    ``is_active``/``status`` POST parameter is ignored by the form and can
    never change the Product's state.
    """

    clear_photo = forms.BooleanField(
        label="Quitar imagen",
        required=False,
        widget=forms.CheckboxInput(
            attrs={"class": "h-4 w-4 rounded border-gray-300 text-red-600"}
        ),
    )

    def clean(self) -> dict[str, Any] | None:
        """Force ``clear_photo`` off when a new file is uploaded.

        A new photo means "replace"; there is no scenario in which the same
        save both replaces and removes. The service keeps its own guard, so
        this is presentation-side normalization, never the only barrier.

        Returns:
            The cleaned data with a consistent photo/clear_photo pair.
        """
        cleaned = super().clean()
        if cleaned is not None and cleaned.get("photo") is not None:
            cleaned["clear_photo"] = False
        return cleaned
