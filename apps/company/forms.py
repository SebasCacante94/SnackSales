"""Forms for the Empresa page (ADR 0019).

The form is presentation only: it describes the file the screen accepts and
hands it to :func:`apps.company.services.set_company_logo`, which owns every
image rule. Nothing here validates size, format, dimensions, animation or
transparency - the server's Pillow pass is the authority and its Spanish
messages are the ones the screen shows. The single shape rule the form does
state is the one the service cannot know: the file is required.
"""

from __future__ import annotations

from django import forms

#: The formats the browser may pick. SVG is deliberately absent: it is
#: rasterized in the browser by a later ticket and never reaches this server
#: (ADR 0019).
COMPANY_LOGO_ACCEPT = "image/png,image/jpeg,image/webp"

COMPANY_LOGO_REQUIRED_MESSAGE = "Selecciona una imagen para el logo."

_FILE_INPUT_CLASS = (
    "block w-full cursor-pointer rounded border border-gray-300 bg-white "
    "px-3 py-2 text-sm text-gray-700 file:mr-3 file:rounded file:border-0 "
    "file:bg-blue-50 file:px-3 file:py-1.5 file:text-sm file:font-medium "
    "file:text-blue-700 hover:file:bg-blue-100"
)


class CompanyLogoForm(forms.Form):
    """The one field of the logo editor.

    The uploaded bytes are the already-cropped square produced by the
    browser's editor. A plain :class:`forms.FileField` is used instead of an
    ``ImageField`` on purpose: ``ImageField`` would run its own, different
    image validation before the service, splitting one domain contract across
    two layers. The service's message is the one the Administrator reads.
    """

    image = forms.FileField(
        label="Imagen del logo",
        required=True,
        error_messages={"required": COMPANY_LOGO_REQUIRED_MESSAGE},
        widget=forms.FileInput(
            attrs={
                "accept": COMPANY_LOGO_ACCEPT,
                "class": _FILE_INPUT_CLASS,
            }
        ),
    )
