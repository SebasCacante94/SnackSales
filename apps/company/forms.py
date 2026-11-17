"""Forms for the Empresa page (ADR 0019).

The form is presentation only: it describes the controls the screen accepts
and hands them to :func:`apps.company.services.set_company_logo` or
:func:`apps.company.services.change_company_logo_shape`, which own every
domain rule. Nothing here validates image size, format, dimensions, animation
or transparency - the server's Pillow pass is the authority and its Spanish
messages are the ones the screen shows.

Three controls share one form because they are one save action:

- ``image`` is optional while a logo exists. Leaving it empty saves only the
  selected shape, regenerated from the stored master; without a logo the view
  answers with the same "select an image" message the screen has always shown.
- ``shape`` is the closed vocabulary the service also validates. The radios are
  rendered by the template so each option can carry its preview.
- ``expected_version`` is the version the page rendered. It is required only
  on the shape-only path, where a stale page must be rejected; replacing the
  image keeps the last-saved-wins policy and ignores it.
"""

from __future__ import annotations

from django import forms

from apps.company.exceptions import LOGO_INVALID_SHAPE_MESSAGE
from apps.company.shapes import COMPANY_LOGO_SHAPE_CHOICES
from core.form_styles import FILE_PICKER_BUTTON_CLASS, FILE_PICKER_STATUS_TEXT_CLASS

#: The formats the browser may pick. SVG is accepted by the file input but is
#: inspected and rasterized in the browser (ticket 07); it never reaches this
#: server, which validates only the PNG the editor exports.
COMPANY_LOGO_ACCEPT = "image/png,image/jpeg,image/webp,image/svg+xml"

COMPANY_LOGO_REQUIRED_MESSAGE = "Selecciona una imagen para el logo."

COMPANY_LOGO_STALE_FORM_MESSAGE = (
    "La página está desactualizada. Recarga e inténtalo de nuevo."
)

_FILE_INPUT_CLASS = (
    "block w-full cursor-pointer rounded border border-gray-300 bg-white "
    "px-3 py-2 transition-colors hover:border-blue-400 "
    f"{FILE_PICKER_STATUS_TEXT_CLASS} {FILE_PICKER_BUTTON_CLASS}"
)


class CompanyLogoForm(forms.Form):
    """The controls of the logo editor.

    The uploaded bytes are the already-cropped square produced by the
    browser's editor. A plain :class:`forms.FileField` is used instead of an
    ``ImageField`` on purpose: ``ImageField`` would run its own, different
    image validation before the service, splitting one domain contract across
    two layers. The service's message is the one the Administrator reads.

    The image is not required by the form because the same form saves a
    shape-only change. The view decides which service to call and, when no
    image is submitted and no logo exists, attaches the required-file error.
    """

    image = forms.FileField(
        label="Imagen del logo",
        required=False,
        widget=forms.FileInput(
            attrs={
                "accept": COMPANY_LOGO_ACCEPT,
                "class": _FILE_INPUT_CLASS,
            }
        ),
    )
    shape = forms.ChoiceField(
        label="Forma del logo",
        choices=COMPANY_LOGO_SHAPE_CHOICES,
        required=False,
        error_messages={"invalid_choice": LOGO_INVALID_SHAPE_MESSAGE},
    )
    expected_version = forms.IntegerField(
        label="Versión esperada",
        required=False,
        min_value=0,
        widget=forms.HiddenInput(),
    )
