"""Retention and public-cache arithmetic for stored logo versions.

The server promises a version will be served for 395 days from its
``CompanyLogoVersion.created_at``. The public URL may therefore advertise a
browser cache no longer than the remaining retention, minus a 60-second safety
margin: a fresh version gets one year, an old one only what is left, and an
expired version or a missing row is ``no-store``. The cache never promises
more than the retention guarantees (ADR 0019).

The arithmetic lives here, not in the view, so the public response, the prune
in ``pruning.py`` and their tests share one definition of the window.
"""

from __future__ import annotations

from datetime import datetime, timedelta

from django.utils import timezone

#: How long a stored version is retained and may be served.
LOGO_RETENTION_DAYS = 395

#: The longest cache lifetime ever advertised, even for a fresh version.
LOGO_CACHE_MAX_SECONDS = 365 * 24 * 60 * 60

#: Margin kept between the advertised cache lifetime and the retention edge.
LOGO_CACHE_SAFETY_SECONDS = 60


def public_logo_max_age(
    created_at: datetime,
    *,
    now: datetime | None = None,
) -> int:
    """Return the ``max-age`` a stored version may advertise, in seconds.

    Args:
        created_at: When the version was stored.
        now: The current instant; defaults to ``timezone.now()``. Tests pass
            it to pin the arithmetic without freezing the clock.

    Returns:
        ``max(0, min(365 days, remaining - 60 seconds))``, truncated to whole
        seconds. Zero means the caller must answer ``no-store``.
    """
    current = now if now is not None else timezone.now()
    expires_at = created_at + timedelta(days=LOGO_RETENTION_DAYS)
    remaining = (expires_at - current).total_seconds() - LOGO_CACHE_SAFETY_SECONDS
    return max(0, min(LOGO_CACHE_MAX_SECONDS, int(remaining)))
