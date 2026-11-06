"""The one half-open local-day window every date filter and summary shares.

A date filter is a pair of comparisons against an instant column, so "today"
must resolve to the same aware boundaries on the sales list, the sales export,
the audit list, the inventory ledger and the Vendor's personal day summary.
``local_day_window`` is that rule; ``local_day_start`` is its building block
for multi-day ranges, so the end of a window is always the next day's start
rather than a fixed number of hours later.

The zone is the *active* Django zone (``America/Bogota`` in settings), never a
hard-coded string or the host clock. The module deliberately imports no form
machinery: application services may use it without dragging presentation code
into their dependency graph.
"""

from __future__ import annotations

from datetime import date, datetime, time, timedelta

from django.utils import timezone


def local_day_start(day: date) -> datetime:
    """Return the aware first instant of ``day`` in the business time zone.

    The zone is the *active* Django zone, never a hard-coded string or the host
    clock. This is the inclusive lower edge every date filter compares against;
    a multi-day range is built from two of these starts rather than by adding
    hours, so a calendar edge cannot drift.

    Args:
        day: A calendar date in the business time zone.

    Returns:
        An aware datetime at local midnight.
    """
    return timezone.make_aware(datetime.combine(day, time.min))


def local_day_end(day: date) -> datetime:
    """Return the exclusive upper edge just past ``day`` in the business zone.

    The end belongs to the next day, so a ``created_at__lt`` comparison with it
    includes every instant of ``day`` - 23:59:59 included - and excludes the
    next local midnight. A one-sided range filter uses this edge directly
    instead of discarding the lower half of a window.

    Args:
        day: A calendar date in the business time zone.

    Returns:
        An aware datetime at the next local midnight.
    """
    return local_day_start(day + timedelta(days=1))


def local_day_window(day: date) -> tuple[datetime, datetime]:
    """Return the half-open ``[start, next start)`` window of one local day.

    The upper bound is exclusive so a ``created_at__gte`` / ``created_at__lt``
    pair covers the whole calendar day - 23:59:59 inclusive, the next 00:00
    excluded - and PostgreSQL can use a plain B-tree index on ``created_at``
    instead of a date transform. Both edges resolve in the active business
    time zone.

    Args:
        day: A calendar date in the business time zone.

    Returns:
        The inclusive start and the exclusive end of that local day.
    """
    return local_day_start(day), local_day_end(day)
