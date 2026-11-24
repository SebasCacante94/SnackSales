"""Site icon vocabulary and content-based ETags (ADR 0022).

The Site icon is derived from the Company logo, never a second identity. This
module is a leaf (it imports nothing from Django, the ORM or the image stack) so
the image processor, the public views, the write service and the tests share
one closed vocabulary: the three accepted variants, their real storage-name
fields, their content types and the representation states.

The ETag is deliberately content based. It carries the representation state
(``logo``, ``monogram`` or ``fallback``) and the full SHA-256 of the exact bytes
the server is about to serve, so a conditional request can only receive a
``304`` when that same representation is still current. The digest is never
truncated: the state prefix already says which representation it belongs to.

The static fallback names and the stable route's cache headers live here too,
so the view, the asset reader and the tests share one definition without
importing Django or Pillow.
"""

from __future__ import annotations

import hashlib
from typing import Literal, TypeGuard

#: The three Site icon variants the server generates and serves.
SiteIconVariant = Literal["32", "ico", "apple"]

#: The PNG tab icon side. The ICO carries one frame per accepted icon size.
SITE_ICON_32_SIZE = 32
ICO_FRAME_SIZES: tuple[int, ...] = (16, 32, 48)

#: The variant names, shared by the stable links and ``/favicon.ico``.
SITE_ICON_32_VARIANT: SiteIconVariant = "32"
SITE_ICON_ICO_VARIANT: SiteIconVariant = "ico"
APPLE_TOUCH_ICON_VARIANT: SiteIconVariant = "apple"

#: The Apple Touch icon side and how much of it the unshaped master fills.
APPLE_TOUCH_ICON_SIZE = 180
APPLE_TOUCH_ICON_CONTENT_RATIO = 0.8

#: Every accepted variant, in catalog order for selectors and tests.
SITE_ICON_VARIANTS: tuple[SiteIconVariant, ...] = ("32", "ico", "apple")

#: The real storage-name fields on CompanyLogoVersion, by variant.
SITE_ICON_NAME_FIELD_BY_VARIANT: dict[SiteIconVariant, str] = {
    "32": "site_icon_32_name",
    "ico": "site_icon_ico_name",
    "apple": "apple_touch_icon_name",
}

#: The current-name fields on the CompanyLogo singleton, by variant. The
#: stable route reads the current identity, not a retained version row.
SITE_ICON_CURRENT_NAME_FIELD_BY_VARIANT: dict[SiteIconVariant, str] = {
    "32": "site_icon_32",
    "ico": "site_icon_ico",
    "apple": "apple_touch_icon",
}

#: The response content type of each variant.
SITE_ICON_CONTENT_TYPES: dict[SiteIconVariant, str] = {
    "32": "image/png",
    "ico": "image/x-icon",
    "apple": "image/png",
}

#: The three representation states an ETag can describe (ADR 0022).
SiteIconState = Literal["logo", "monogram", "fallback"]

SITE_ICON_STATE_LOGO: SiteIconState = "logo"
SITE_ICON_STATE_MONOGRAM: SiteIconState = "monogram"
SITE_ICON_STATE_FALLBACK: SiteIconState = "fallback"

#: The stable route's cache policy. The logo and the monogram are revalidated
#: on every request; an error fallback is never stored (ADR 0022).
SITE_ICON_STABLE_CACHE_CONTROL = "no-cache"
SITE_ICON_FALLBACK_CACHE_CONTROL = "no-store"

#: The committed static assets that stand in when the database, the logo
#: storage or the monogram renderer fails. They live outside the logo storage
#: and are read with Django's static asset resolution, never the ORM.
SITE_ICON_FALLBACK_STATIC_NAMES: dict[SiteIconVariant, str] = {
    "32": "company/site-icon/fallback-32.png",
    "ico": "company/site-icon/fallback.ico",
    "apple": "company/site-icon/fallback-180.png",
}


def is_site_icon_variant(value: object) -> TypeGuard[SiteIconVariant]:
    """Return whether ``value`` is one of the three accepted variants.

    The public view accepts the variant from the URL, so it validates the
    closed vocabulary before touching storage. ``TypeGuard`` keeps the
    narrowed type usable without a cast at the call site.
    """
    return value in SITE_ICON_VARIANTS


def site_icon_etag(state: SiteIconState, content: bytes) -> str:
    """Return the strong ETag of one Site icon representation.

    Args:
        state: Which representation the bytes belong to.
        content: The exact bytes the server would serve now.

    Returns:
        ``"<state>-<sha256>"``, the full 64-character digest, quoted as an
        HTTP entity tag. Two identical payloads served as different states
        therefore never share an ETag.
    """
    digest = hashlib.sha256(content).hexdigest()
    return f'"{state}-{digest}"'
