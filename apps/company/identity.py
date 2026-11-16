"""Company identity composition.

The visible company identity is deployment configuration, not Sale data
(ADR 0019). This module is the single composition point every template and
view consumes: it exposes the normalized commercial name, the display initial
and, in later tickets, the global logo. The startup-facing normalization lives
in :mod:`apps.company.naming`, a leaf module ``config.settings.base`` can
import before the app registry is ready.

The progressive contract is intentional: ticket 01 returns name, initial, no
logo, the circular shape, version zero and null URLs. The logo tickets extend
:class:`CompanyIdentity` and :func:`company_identity` without introducing a
second function, context variable or context processor.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Literal

from django.conf import settings

from apps.company.naming import company_initial, normalize_company_name

#: The shape applied to the company logo. Without a logo it is always circular.
LogoShape = Literal["square", "rounded", "circle"]

#: The shape the identity reports while no logo exists (ADR 0019).
DEFAULT_LOGO_SHAPE: LogoShape = "circle"


@dataclass(frozen=True, slots=True)
class CompanyIdentity:
    """Immutable snapshot of the identity the current request renders.

    Attributes:
        name: The normalized commercial company name.
        initial: The display initial used by the logo fallback.
        has_logo: Whether a logo image is currently configured.
        shape: The logo shape; circular while no logo exists.
        version: The logo version, starting at zero and never reset.
        logo_url: The public display logo URL, or ``None`` without a logo.
        logo_small_url: The public small logo URL, or ``None`` without a logo.
        updated_at: When the logo last changed, or ``None`` without a logo.
    """

    name: str
    initial: str
    has_logo: bool
    shape: LogoShape
    version: int
    logo_url: str | None
    logo_small_url: str | None
    updated_at: datetime | None


def company_identity() -> CompanyIdentity:
    """Return the company identity the current request renders.

    The name comes from deployment configuration and is re-normalized here so
    an overridden or dynamically changed setting can never bypass the
    startup contract. This ticket has no logo storage yet, so the identity
    always reports the progressive zero state; the logo tickets extend this
    same function.
    """
    name = normalize_company_name(settings.COMPANY_NAME)
    return CompanyIdentity(
        name=name,
        initial=company_initial(name),
        has_logo=False,
        shape=DEFAULT_LOGO_SHAPE,
        version=0,
        logo_url=None,
        logo_small_url=None,
        updated_at=None,
    )
