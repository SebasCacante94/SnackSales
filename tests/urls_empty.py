"""An empty URLconf used to prove the 500 fallback needs no resolver.

The custom 500 page links the root and the stable Site icon through ``{% url %}``
and the static identity's ``reverse`` calls. A broken deployment URLconf is one
of the failures the literal fallback exists for, so a test renders the handler
under this module instead of the real routes.
"""

from __future__ import annotations

from django.urls import URLPattern

urlpatterns: list[URLPattern] = []
