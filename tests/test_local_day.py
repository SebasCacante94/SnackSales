"""The one half-open local-day window every date filter and summary shares.

The sales list, the sales export, the audit list, the inventory ledger and the
Vendor's day summary must all answer "which day did this happen in?" against
the active business time zone. Keeping the boundary arithmetic here - and only
here - means a Sale at 23:59 and one at 00:01 are classified the same way on
every surface, and a future change cannot move one screen's day edge without
moving all of them.

The window is aware, local and half-open: the start belongs to the day, the
end belongs to the next one. ``America/Bogota`` is the active Django zone
declared in ``config/settings/base.py``, never the host clock.

The module lives at the repo root beside the other shared test helpers because
``core.local_day`` is consumed by several apps and no single app owns its suite.
"""

from datetime import date, timedelta

import pytest
from django.utils import timezone

from core.local_day import local_day_end, local_day_window
from tests.dates import local_instant

pytestmark = pytest.mark.unit


class TestLocalDayWindow:
    """The shared boundary rule, pinned at its edges."""

    def test_local_day_window_when_a_day_starts_should_be_half_open_in_zone(
        self,
    ) -> None:
        """Start is inclusive local midnight; end is the next local midnight."""
        day = date(2026, 10, 20)

        start, end = local_day_window(day)

        assert str(start.tzinfo) == "America/Bogota"
        assert start.utcoffset() == timedelta(hours=-5)
        assert (start.hour, start.minute, start.second) == (0, 0, 0)
        assert (end.hour, end.minute, end.second) == (0, 0, 0)
        assert end - start == timedelta(days=1)

    def test_local_day_window_when_a_sale_is_at_2359_should_include_it(self) -> None:
        day = date(2026, 10, 20)
        start, end = local_day_window(day)

        assert start <= local_instant(day, 23, 59) < end

    def test_local_day_window_when_clock_reaches_next_midnight_should_exclude_it(
        self,
    ) -> None:
        day = date(2026, 10, 20)
        start, end = local_day_window(day)

        assert not start <= local_instant(day + timedelta(days=1)) < end

    @pytest.mark.parametrize(
        "day",
        [
            date(2026, 1, 31),
            date(2024, 2, 29),
            date(2026, 12, 31),
        ],
    )
    def test_local_day_window_when_day_is_a_calendar_edge_should_end_next_midnight(
        self, day: date
    ) -> None:
        """A month, leap-day or year edge never drifts the next day's start."""
        _, end = local_day_window(day)

        assert end == local_instant(day + timedelta(days=1))
        assert end.date() == day + timedelta(days=1)
        assert (end.hour, end.minute, end.second) == (0, 0, 0)

    def test_local_day_end_when_a_sale_is_at_2359_should_be_strictly_after_it(
        self,
    ) -> None:
        """The one-sided upper edge excludes the next local midnight."""
        day = date(2026, 10, 20)

        assert local_instant(day, 23, 59) < local_day_end(day)
        assert local_day_end(day) == local_instant(day + timedelta(days=1))

    def test_local_day_window_when_days_are_adjacent_should_touch_without_overlap(
        self,
    ) -> None:
        """Adjacent windows touch but never share an instant."""
        first = date(2026, 10, 20)
        second = first + timedelta(days=1)

        first_start, first_end = local_day_window(first)
        second_start, second_end = local_day_window(second)

        assert first_end == second_start
        assert first_start < second_start < second_end

    def test_local_day_window_when_zone_is_overridden_should_follow_active_zone(
        self,
    ) -> None:
        """The helper resolves the active zone instead of hard-coding Bogota."""
        with timezone.override("UTC"):
            start, end = local_day_window(date(2026, 10, 20))

        assert str(start.tzinfo) == "UTC"
        assert start.utcoffset() == timedelta(0)
        assert end.utcoffset() == timedelta(0)
