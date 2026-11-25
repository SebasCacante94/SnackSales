"""Company identity composition.

The visible company identity is deployment configuration plus one global logo,
not Sale data (ADR 0019). This module is the single composition point every
template and view consumes: it exposes the normalized commercial name, the
display initial and the current logo's shape, version, public URLs and update
timestamp. The startup-facing normalization lives in
:mod:`apps.company.naming`, a leaf module ``config.settings.base`` can import
before the app registry is ready. The database-free name and initial live in
:mod:`apps.company.static_identity`, the leaf the error pages use; this module
composes that same part with the logo, so there is still one template-facing
identity.

The contract is progressive but single: ticket 01 returned name, initial, no
logo, the circular shape, version zero and null URLs without touching the
database; the logo ticket extends this same :class:`CompanyIdentity` and
:func:`company_identity` - there is no second function, context variable or
context processor. The Site icon extension (ADR 0022) adds the three versioned
icon URLs to the same object and the same singleton read. A full page pays
exactly one database read for the identity.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import cast

from django.urls import reverse

from apps.company.models import COMPANY_LOGO_ID, CompanyLogo
from apps.company.shapes import (
    COMPANY_LOGO_SHAPE_LABELS,
    DEFAULT_LOGO_SHAPE,
    ROUNDED_LOGO_RADIUS_RATIO,
    LogoShape,
)
from apps.company.site_icons import (
    APPLE_TOUCH_ICON_VARIANT,
    SITE_ICON_32_VARIANT,
    SITE_ICON_ICO_VARIANT,
    SiteIconVariant,
)
from apps.company.static_identity import static_company_identity

__all__ = [
    "DEFAULT_LOGO_SHAPE",
    "CompanyIdentity",
    "LogoShape",
    "company_identity",
    "shape_preview_class",
]

#: The CSS classes that give the initial fallback the current shape's
#: footprint. The served logo already carries the shape in its alpha channel;
#: this is only for the fallback initial and a failed image's replacement.
_FALLBACK_SHAPE_CLASSES: dict[LogoShape, str] = {
    "square": "rounded-none",
    "rounded": f"rounded-[{round(ROUNDED_LOGO_RADIUS_RATIO * 100)}%]",
    "circle": "rounded-full",
}


def shape_preview_class(shape: LogoShape) -> str:
    """Return the CSS rounding of a logo shape for previews and fallbacks.

    The Empresa previews use the same ``ROUNDED_LOGO_RADIUS_RATIO`` constant
    that generates the server mask, so a selected shape cannot look different
    from the stored one. The served display/small variants already carry the
    shape in their alpha channel; this class is only for an unshaped master
    preview and the initial fallback.
    """
    return _FALLBACK_SHAPE_CLASSES[shape]


@dataclass(frozen=True, slots=True)
class CompanyIdentity:
    """Immutable snapshot of the identity the current request renders.

    Attributes:
        name: The normalized commercial company name.
        initial: The display initial used by the logo fallback.
        has_logo: Whether a complete logo (the three core variants) is configured.
        shape: The logo shape; circular while no logo exists.
        version: The logo version, starting at zero and never reset.
        logo_url: The public display logo URL, or ``None`` without a logo.
        logo_small_url: The public small logo URL, or ``None`` without a logo.
        site_icon_32_url: The public versioned 32 PNG URL, or ``None`` when the
            current logo has no Site icons yet (a legacy row).
        site_icon_ico_url: The public versioned ICO URL, or ``None``.
        apple_touch_icon_url: The public versioned Apple Touch URL, or ``None``.
        updated_at: When the logo last changed, or ``None`` without a logo.
    """

    name: str
    initial: str
    has_logo: bool
    shape: LogoShape
    version: int
    logo_url: str | None
    logo_small_url: str | None
    site_icon_32_url: str | None
    site_icon_ico_url: str | None
    apple_touch_icon_url: str | None
    updated_at: datetime | None

    @property
    def has_site_icons(self) -> bool:
        """Return whether the three versioned Site icon URLs are available.

        A legacy logo keeps ``has_logo`` true while this is false: the tab
        icon waits for the backfill and, until then, the stable route (ticket
        03) will serve the monogram (ADR 0022).
        """
        return (
            self.site_icon_32_url is not None
            and self.site_icon_ico_url is not None
            and self.apple_touch_icon_url is not None
        )

    @property
    def fallback_shape_class(self) -> str:
        """Return the CSS rounding of the initial fallback for this shape.

        The fallback is screen-only and never printed; keeping the class here
        means the sidebar and the public authentication block cannot disagree
        about what "the shape" looks like when no image is available.
        """
        return shape_preview_class(self.shape)

    @property
    def shape_label(self) -> str:
        """Return the user-facing Spanish label of the current shape.

        The label belongs to the identity's closed vocabulary, not to a view
        reading a default or a template branching on the three literals, so
        the Empresa page and the future shape selector read the same source.
        """
        return COMPANY_LOGO_SHAPE_LABELS[self.shape]

    def _site_icon_href(
        self, versioned_url: str | None, variant: SiteIconVariant
    ) -> str:
        """Return the immutable URL, or the stable monogram route as fallback."""
        return (
            versioned_url
            if versioned_url is not None
            else reverse("company:site_icon_current", args=[variant])
        )

    @property
    def site_icon_32_href(self) -> str:
        """Return the 32 px versioned URL or the stable monogram route."""
        return self._site_icon_href(self.site_icon_32_url, SITE_ICON_32_VARIANT)

    @property
    def site_icon_ico_href(self) -> str:
        """Return the ICO versioned URL or the stable monogram route."""
        return self._site_icon_href(self.site_icon_ico_url, SITE_ICON_ICO_VARIANT)

    @property
    def apple_touch_icon_href(self) -> str:
        """Return the Apple Touch versioned URL or the stable monogram route."""
        return self._site_icon_href(
            self.apple_touch_icon_url,
            APPLE_TOUCH_ICON_VARIANT,
        )


def company_identity() -> CompanyIdentity:
    """Return the company identity the current request renders.

    The name comes from deployment configuration and is re-normalized here so
    an overridden or dynamically changed setting can never bypass the startup
    contract. The logo is read from its singleton - the one query a full page
    pays for the identity - and a missing row or an incomplete one degrades to
    the documented no-logo state instead of rendering a broken brand. The URL
    is versioned and resolved from the row, never reconstructed from a file
    name.

    The name and initial are composed by
    :func:`apps.company.static_identity.static_company_identity`, the same
    leaf the database-free error pages use, so both surfaces cannot drift.
    """
    static_identity = static_company_identity()
    logo = (
        CompanyLogo.objects.filter(pk=COMPANY_LOGO_ID)
        .only(
            "shape",
            "version",
            "master",
            "display",
            "small",
            "site_icon_32",
            "site_icon_ico",
            "apple_touch_icon",
            "updated_at",
        )
        .first()
    )
    version = logo.version if logo is not None else 0
    has_logo = logo is not None and logo.has_logo
    if logo is None or not has_logo:
        return CompanyIdentity(
            name=static_identity.name,
            initial=static_identity.initial,
            has_logo=False,
            shape=DEFAULT_LOGO_SHAPE,
            version=version,
            logo_url=None,
            logo_small_url=None,
            site_icon_32_url=None,
            site_icon_ico_url=None,
            apple_touch_icon_url=None,
            updated_at=None,
        )
    has_site_icons = logo.has_site_icons
    return CompanyIdentity(
        name=static_identity.name,
        initial=static_identity.initial,
        has_logo=True,
        shape=cast(LogoShape, logo.shape),
        version=version,
        logo_url=reverse("company:logo", args=[version, "display"]),
        logo_small_url=reverse("company:logo", args=[version, "small"]),
        site_icon_32_url=(
            reverse("company:site_icon", args=[version, "32"])
            if has_site_icons
            else None
        ),
        site_icon_ico_url=(
            reverse("company:site_icon", args=[version, "ico"])
            if has_site_icons
            else None
        ),
        apple_touch_icon_url=(
            reverse("company:site_icon", args=[version, "apple"])
            if has_site_icons
            else None
        ),
        updated_at=logo.updated_at,
    )
