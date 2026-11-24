"""Resolve the Site icon representation current at request time (ADR 0022).

The stable route has one precedence rule, and it lives here rather than in the
view: a complete stored Site icon set wins, a missing logo or a legacy logo
without the derived names uses the generated monogram, and a database, logo
storage or renderer failure degrades to the committed static asset. The view
only maps the returned representation to HTTP.

The fallback deliberately does not read the logo storage: the failure that
produced it may be the storage itself. The static asset is the only path that
can answer while the database is unavailable, so it is read through Django's
static asset resolution in :mod:`apps.company.site_icon_assets`.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import cast

from django.core.files.storage import default_storage
from django.db import DatabaseError

from apps.company.models import COMPANY_LOGO_ID, CompanyLogo
from apps.company.monogram import MonogramUnavailableError, render_monogram
from apps.company.site_icon_assets import read_static_site_icon
from apps.company.site_icons import (
    SITE_ICON_CURRENT_NAME_FIELD_BY_VARIANT,
    SITE_ICON_STATE_FALLBACK,
    SITE_ICON_STATE_LOGO,
    SITE_ICON_STATE_MONOGRAM,
    SiteIconState,
    SiteIconVariant,
)


@dataclass(frozen=True, slots=True)
class SiteIconRepresentation:
    """One resolved Site icon payload and its ETag state.

    Attributes:
        state: ``logo``, ``monogram`` or ``fallback``. The view uses it to
            choose the cache policy and whether a conditional request may
            receive a ``304``.
        content: The exact bytes to serve.
    """

    state: SiteIconState
    content: bytes


class SiteIconUnavailableError(Exception):
    """Raised when even the committed static fallback cannot be read.

    The view translates this into the documented ``404 no-store``. The error
    page that links the asset still renders because it is an independent
    request.
    """


def resolve_current_site_icon(variant: SiteIconVariant) -> SiteIconRepresentation:
    """Resolve the representation the stable route must serve now.

    Args:
        variant: ``32``, ``ico`` or ``apple``.

    Returns:
        The current representation and the ETag state it belongs to.

    Raises:
        SiteIconUnavailableError: If the database, the logo storage or the
            monogram renderer failed and the static fallback is missing too.
    """
    try:
        logo = _current_logo_row()
    except DatabaseError:
        return _static_fallback(variant)

    if logo is None or not logo.has_site_icons:
        return _monogram_or_fallback(variant)

    field = getattr(logo, SITE_ICON_CURRENT_NAME_FIELD_BY_VARIANT[variant])
    try:
        content = read_stored_site_icon(cast(str, field.name))
    except Exception:
        # A backend-specific read failure is a storage failure for this
        # public asset, not a 500. ``_read_stored_file`` already maps the
        # common OSError; the wider catch protects the degradation contract
        # for provider exceptions outside it.
        return _static_fallback(variant)
    if content is None:
        return _static_fallback(variant)
    return SiteIconRepresentation(SITE_ICON_STATE_LOGO, content)


def _current_logo_row() -> CompanyLogo | None:
    """Read the current singleton fields the stable route needs.

    The stable route reads the singleton once. The ``only`` list deliberately
    excludes the master, the version and the updated timestamp: this route can
    never expose or depend on the master, and the error pages ask only for a
    compact representation.
    """
    return (
        CompanyLogo.objects.filter(pk=COMPANY_LOGO_ID)
        .only("site_icon_32", "site_icon_ico", "apple_touch_icon")
        .first()
    )


def _monogram_or_fallback(variant: SiteIconVariant) -> SiteIconRepresentation:
    """Render the monogram, degrading to the static asset on any failure."""
    try:
        return SiteIconRepresentation(
            SITE_ICON_STATE_MONOGRAM,
            render_monogram(variant),
        )
    except MonogramUnavailableError:
        # FreeType or Pillow can fail on a deployment without the font
        # support; the documented degradation is the committed asset.
        return _static_fallback(variant)


def _static_fallback(variant: SiteIconVariant) -> SiteIconRepresentation:
    """Read the committed fallback or raise the documented unavailable error."""
    content = read_static_site_icon(variant)
    if content is None:
        raise SiteIconUnavailableError()
    return SiteIconRepresentation(SITE_ICON_STATE_FALLBACK, content)


def read_stored_site_icon(name: str) -> bytes | None:
    """Read one stored Site icon, translating a missing file/read error to ``None``.

    The responses are tiny, so they are read once to compute the content ETag;
    an absent name, a missing file and a backend ``OSError`` are all ``None``.
    The stable resolver widens that to provider-specific failures because its
    contract is the static fallback, not a 500.
    """
    if not name:
        return None
    try:
        with default_storage.open(name, "rb") as stored:
            return cast(bytes, stored.read())
    except OSError:
        return None
