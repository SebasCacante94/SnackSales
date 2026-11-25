"""Database-free company identity for error surfaces (ADR 0022).

Normal pages read the global logo singleton through
:func:`apps.company.identity.company_identity`. The 400/403/404 handlers
cannot: their whole purpose is to answer while the database, the logo storage
or the session is unavailable, and an identity read would turn the error page
into a second failure.

This module is therefore a leaf. It imports the normalization helpers and
Django settings, and nothing from the persistence layer: no model, no storage
and no ORM. The logo-bearing :class:`apps.company.identity.CompanyIdentity`
composes this same static part, so the commercial name and its initial have one
definition for every surface. The object also exposes the stable Site icon
hrefs the error pages share with ``components/site_icons.html``; those are
route names, never a logo read.
"""

from __future__ import annotations

from dataclasses import dataclass

from django.conf import settings
from django.urls import reverse

from apps.company.naming import company_initial, normalize_company_name

__all__ = ["StaticCompanyIdentity", "static_company_identity"]


@dataclass(frozen=True, slots=True)
class StaticCompanyIdentity:
    """The part of the company identity that needs no database read.

    Attributes:
        name: The normalized commercial company name.
        initial: The display initial derived from that name.
    """

    name: str
    initial: str

    @property
    def site_icon_32_href(self) -> str:
        """Return the stable 32 px Site icon href.

        Error pages cannot use a versioned URL: they do not read the logo
        singleton. The stable route resolves the current representation (or the
        monogram) at request time and is the same href the shared
        ``components/site_icons.html`` component consumes.
        """
        return reverse("company:site_icon_current", args=["32"])

    @property
    def site_icon_ico_href(self) -> str:
        """Return the stable ``/favicon.ico`` href for the ICO representation."""
        return reverse("company:favicon_ico")

    @property
    def apple_touch_icon_href(self) -> str:
        """Return the stable Apple Touch icon href."""
        return reverse("company:site_icon_current", args=["apple"])


def static_company_identity() -> StaticCompanyIdentity:
    """Compose the commercial name and initial from deployment configuration.

    The name is normalized again here instead of trusting the startup value:
    an overridden setting, a test or a future dynamic source must not bypass
    the same contract the normal identity applies. The function touches no
    model and performs no query, so an error handler can call it during a
    database outage.
    """
    name = normalize_company_name(settings.COMPANY_NAME)
    return StaticCompanyIdentity(name=name, initial=company_initial(name))
