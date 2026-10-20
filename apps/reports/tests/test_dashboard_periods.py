"""Period vocabulary and window arithmetic behind the Administrator dashboard.

``resolve_period`` is the closed list ``?periodo=`` is validated against, and
``period_windows`` is where every sales figure gets its range: a half-open
interval resolved in the business time zone plus the equivalent immediately
preceding one. Pure date arithmetic pinned to a reference day, so the month
cuts can be exercised on the 31st without a time-freezing dependency
(dashboard extension spec, seam S2).
"""

from datetime import date, datetime, timedelta

import pytest

from apps.reports.services import (
    DEFAULT_PERIOD,
    PERIOD_CHOICES,
    TimeWindow,
    period_windows,
    resolve_period,
)
from tests.dates import local_instant

pytestmark = pytest.mark.unit

ALL_PERIODS = [choice.slug for choice in PERIOD_CHOICES]


def _midnight(day: date) -> datetime:
    """Return aware local midnight for ``day`` - what every window bound is."""
    return local_instant(day)


class TestResolvePeriod:
    """The query parameter is a closed list, never a source of errors."""

    @pytest.mark.parametrize("slug", ALL_PERIODS)
    def test_when_slug_is_known_should_return_that_slug(self, slug: str) -> None:
        assert resolve_period(slug) == slug

    @pytest.mark.parametrize(
        "raw",
        [None, "", " ", "semana", "MES", "hoyy", "mes,", "7dias="],
    )
    def test_when_absent_empty_or_unknown_should_fall_back_to_default(
        self, raw: str | None
    ) -> None:
        """A stale or hand-edited link keeps answering 200 with the default."""
        assert resolve_period(raw) == DEFAULT_PERIOD

    def test_default_should_be_the_current_month(self) -> None:
        """The dashboard opens on "Este mes" (US 16)."""
        assert DEFAULT_PERIOD == "mes"


class TestPeriodWindows:
    """Every window is half-open, local, and the previous one never overruns."""

    def test_when_hoy_should_cover_the_whole_day_and_the_one_before(self) -> None:
        today = date(2026, 10, 20)

        windows = period_windows("hoy", today=today)

        assert windows.current == TimeWindow(
            _midnight(today), _midnight(today + timedelta(days=1))
        )
        assert windows.previous == TimeWindow(
            _midnight(today - timedelta(days=1)), _midnight(today)
        )

    def test_when_7dias_should_cover_seven_days_and_the_seven_before(self) -> None:
        today = date(2026, 10, 20)

        windows = period_windows("7dias", today=today)

        assert windows.current == TimeWindow(
            _midnight(today - timedelta(days=6)), _midnight(today + timedelta(days=1))
        )
        assert windows.previous == TimeWindow(
            _midnight(today - timedelta(days=13)), _midnight(today - timedelta(days=6))
        )
        assert windows.current.end - windows.current.start == timedelta(days=7)
        assert windows.previous.end - windows.previous.start == timedelta(days=7)

    def test_when_mes_should_keep_the_original_calendar_month_rule(self) -> None:
        """The pre-selector rule, unchanged: [1st, next month's 1st)."""
        windows = period_windows("mes", today=date(2026, 10, 20))

        assert windows.current == TimeWindow(
            _midnight(date(2026, 10, 1)), _midnight(date(2026, 11, 1))
        )

    def test_when_day_31_and_previous_month_has_30_days_should_cut_to_30(
        self,
    ) -> None:
        """A month in progress is never compared against a whole previous month."""
        windows = period_windows("mes", today=date(2026, 5, 31))

        assert windows.previous == TimeWindow(
            _midnight(date(2026, 4, 1)), _midnight(date(2026, 5, 1))
        )
        assert windows.previous.end - windows.previous.start == timedelta(days=30)

    def test_when_first_day_of_month_should_compare_a_single_day(self) -> None:
        windows = period_windows("mes", today=date(2026, 5, 1))

        assert windows.previous == TimeWindow(
            _midnight(date(2026, 4, 1)), _midnight(date(2026, 4, 2))
        )

    def test_when_mid_month_should_compare_the_same_number_of_days(self) -> None:
        windows = period_windows("mes", today=date(2026, 5, 15))

        assert windows.previous.end - windows.previous.start == timedelta(days=15)

    @pytest.mark.parametrize("slug", ALL_PERIODS)
    def test_windows_should_be_half_open_in_the_business_time_zone(
        self, slug: str
    ) -> None:
        """America/Bogota bounds with an exclusive end, never the server's day."""
        windows = period_windows(slug, today=date(2026, 10, 20))

        for window in (windows.current, windows.previous):
            assert window.start.tzinfo is not None
            assert str(window.start.tzinfo) == "America/Bogota"
            assert window.start.utcoffset() == timedelta(hours=-5)
            assert window.start < window.end
            assert (window.start.hour, window.start.minute) == (0, 0)
            assert (window.end.hour, window.end.minute) == (0, 0)

    def test_when_slug_is_unknown_should_fall_back_to_the_default_window(
        self,
    ) -> None:
        """The service never trusts a caller to have validated the period."""
        today = date(2026, 10, 20)

        assert period_windows("ayer", today=today) == period_windows(
            DEFAULT_PERIOD, today=today
        )
