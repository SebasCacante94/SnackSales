"""Committed static fallbacks for the stable Site icon route (ADR 0022).

The stable route must keep answering when the database, the logo storage or
the monogram renderer fails. Its last resort is one committed asset per
variant, read here through Django's static asset resolution:

- first the configured staticfiles storage (the production path built by
  ``collectstatic`` inside the image);
- then Django's static finders (the development and test path, where
  ``STATIC_ROOT`` may not be populated);
- otherwise ``None``, which the view turns into the documented ``404
  no-store``.

The logo storage is deliberately never consulted: a static fallback must not
depend on the service whose failure caused it.
"""

from __future__ import annotations

from pathlib import Path
from typing import cast

from django.contrib.staticfiles import finders
from django.contrib.staticfiles.storage import staticfiles_storage

from apps.company.site_icons import (
    SITE_ICON_FALLBACK_STATIC_NAMES,
    SiteIconVariant,
)


def read_static_site_icon(variant: SiteIconVariant) -> bytes | None:
    """Read the committed static fallback of ``variant``.

    Args:
        variant: The Site icon variant whose fallback is requested.

    Returns:
        The asset bytes, or ``None`` when neither the staticfiles storage nor
        the static finders can resolve it. The caller answers ``404 no-store``.
    """
    name = SITE_ICON_FALLBACK_STATIC_NAMES[variant]
    content = _read_from_staticfiles_storage(name)
    if content is not None:
        return content
    return _read_from_finders(name)


def _read_from_staticfiles_storage(name: str) -> bytes | None:
    """Read ``name`` through the configured staticfiles storage, if present."""
    try:
        with staticfiles_storage.open(name, "rb") as stored:
            return cast(bytes, stored.read())
    except (OSError, ValueError):
        # A missing file is OSError; a manifest-backed storage can raise
        # ValueError for a name the manifest does not contain. Both mean the
        # fallback is not in the staticfiles storage and the finder path is
        # the next (and last) chance.
        return None


def _read_from_finders(name: str) -> bytes | None:
    """Read ``name`` through the static finders, if a source directory has it."""
    found = finders.find(name)
    if found is None:
        return None
    try:
        return Path(found).read_bytes()
    except OSError:
        return None
