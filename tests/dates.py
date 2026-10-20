"""Local-time helpers for tests that place rows inside a period window.

The dashboard's windows are resolved in the business time zone
(``America/Bogota``), so a test needing a Sale "yesterday" or "at 00:30
local" has to build an *aware* instant from a local date - a naive datetime
would be re-interpreted by ``USE_TZ`` and an instant taken from the server
clock would be the server's day, not the business day.

This lives at the repo root's ``tests`` package next to ``markup.py`` and
``sessions.py`` for the same reason they do: it is shared by more than one
app's suites and it is not a factory of domain objects (AGENTS.md section 11 -
``SaleFactory`` still builds the Sale; this only says *when* it happened).
"""

from __future__ import annotations

from datetime import date, datetime, time

from django.utils import timezone


def local_instant(day: date, hour: int = 0, minute: int = 0) -> datetime:
    """Return the aware instant for ``hour:minute`` on ``day``, local time.

    Args:
        day: A calendar date in the business time zone.
        hour: Local hour (0-23). Defaults to midnight, the instant a window
            opens - which is what most window-boundary tests are about.
        minute: Local minute (0-59).

    Returns:
        The instant as an aware ``America/Bogota`` datetime, ready to be stored
        in a ``DateTimeField`` (Django converts it to UTC on write).
    """
    return timezone.make_aware(datetime.combine(day, time(hour, minute)))
