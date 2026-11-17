"""Presentation classes shared by more than one screen's form controls.

Two screens render the same native image picker: the Empresa logo editor
(``apps.company.forms``) and the Product photo field (``apps.products.forms``).
They do not share a box: on Empresa the input owns its visible border, while on
Productos the surrounding card owns it and the input sits inside. What must not
differ is the picker button, the status text next to it and the hover feedback,
so those live here as the one definition both forms compose.

This is deliberately not a general-purpose style registry (AGENTS.md Section
5): a class belongs here only when two real screens must stay identical.
"""

from __future__ import annotations

#: The soft-blue picker button and its hover state. Applied through the
#: ``file:`` variant, so it styles the browser's native button only.
#: ``file:cursor-pointer`` keeps the hand cursor over the pill, and
#: ``group-hover:file:bg-blue-100`` lets a ``group`` card light it from
#: anywhere in its clickable area (UIX-100); ``hover:file`` remains for the
#: edit screen, whose input has no clickable card around it.
FILE_PICKER_BUTTON_CLASS = (
    "file:cursor-pointer "
    "file:mr-4 file:py-1.5 file:px-3.5 file:rounded-md file:border-0 "
    "file:text-sm file:font-semibold file:bg-blue-50 file:text-blue-700 "
    "hover:file:bg-blue-100 group-hover:file:bg-blue-100"
)

#: The neutral status text ("Ningún archivo seleccionado") that follows the
#: button. It must not inherit the blue accent used by the button itself.
FILE_PICKER_STATUS_TEXT_CLASS = "text-sm text-gray-600"
