"""The interactive trend's server-built payload (presentation seam).

Chart.js draws the bars but formats nothing: the day, the amount and the
registered-Sale count arrive as server-composed strings, and the Y-axis marks
arrive with their ``money`` labels. This module pins that data contract
directly on :func:`apps.reports.chart.trend_chart_payload`, without HTTP and
without a database, so a change to a label or a serialized key fails here
first.

The HTTP suite in ``apps.accounts`` asserts the same payload against the
rendered table and the canvas.
"""

from datetime import date, timedelta
from itertools import pairwise

from apps.reports.chart import trend_chart_payload
from apps.reports.services import DailyBucket, TrendSection

#: A business-local day with no special meaning: only the formatting is under
#: test here, and the window itself is covered by the aggregation suite.
DAY = date(2026, 11, 18)


def _trend(*buckets: DailyBucket) -> TrendSection:
    """Build a section from explicit buckets, in the order given."""
    return TrendSection(buckets=buckets)


class TestTrendChartDays:
    """One entry per bucket, with every string the screen reads."""

    def test_should_emit_one_entry_per_bucket_in_chronological_order(self) -> None:
        trend = _trend(
            DailyBucket(day=DAY - timedelta(days=1), total=0, count=0),
            DailyBucket(day=DAY, total=1250, count=2),
        )

        payload = trend_chart_payload(trend)

        assert [day["day"] for day in payload["days"]] == [
            "2026-11-17",
            "2026-11-18",
        ]

    def test_should_format_dates_in_both_server_labels(self) -> None:
        payload = trend_chart_payload(_trend(DailyBucket(day=DAY, total=0, count=0)))

        assert payload["days"] == [
            {
                "day": "2026-11-18",
                "long_label": "18/11/2026",
                "short_label": "18/11",
                "amount": 0,
                "amount_label": "$ 0",
                "count": 0,
                "count_label": "Ventas registradas: 0 (incluye anuladas)",
            }
        ]

    def test_should_carry_the_amount_as_a_whole_and_as_the_money_label(self) -> None:
        payload = trend_chart_payload(
            _trend(DailyBucket(day=DAY, total=1234567, count=1))
        )

        day = payload["days"][0]
        assert day["amount"] == 1234567
        assert isinstance(day["amount"], int)
        assert day["amount_label"] == "$ 1.234.567"

    def test_should_state_the_count_with_the_cancelled_sales_caveat(self) -> None:
        payload = trend_chart_payload(_trend(DailyBucket(day=DAY, total=1000, count=3)))

        assert payload["days"][0]["count"] == 3
        assert (
            payload["days"][0]["count_label"]
            == "Ventas registradas: 3 (incluye anuladas)"
        )

    def test_a_day_without_sales_should_state_zero_and_zero(self) -> None:
        payload = trend_chart_payload(
            _trend(
                DailyBucket(day=DAY, total=0, count=0),
                DailyBucket(day=DAY + timedelta(days=1), total=999, count=1),
            )
        )

        empty = payload["days"][0]
        assert empty["amount_label"] == "$ 0"
        assert empty["count_label"] == "Ventas registradas: 0 (incluye anuladas)"


class TestTrendChartAxis:
    """The Y axis is positioned by numbers and printed by the server."""

    def test_should_start_at_zero_and_end_at_or_above_the_largest_day(self) -> None:
        payload = trend_chart_payload(
            _trend(
                DailyBucket(day=DAY, total=0, count=0),
                DailyBucket(day=DAY + timedelta(days=1), total=1250, count=1),
            )
        )

        ticks = payload["y_ticks"]
        assert ticks[0] == {"value": 0, "label": "$ 0"}
        assert ticks[-1]["value"] >= 1250

    def test_marks_should_be_ascending_integers_with_money_labels(self) -> None:
        payload = trend_chart_payload(_trend(DailyBucket(day=DAY, total=1000, count=1)))

        values = [tick["value"] for tick in payload["y_ticks"]]
        assert values == sorted(values)
        assert len(set(values)) == len(values)
        assert all(isinstance(value, int) for value in values)
        assert all(tick["label"].startswith("$ ") for tick in payload["y_ticks"])

    def test_step_should_be_the_same_between_consecutive_marks(self) -> None:
        payload = trend_chart_payload(_trend(DailyBucket(day=DAY, total=4500, count=2)))

        values = [tick["value"] for tick in payload["y_ticks"]]
        assert len(values) > 2
        steps = {right - left for left, right in pairwise(values)}
        assert len(steps) == 1

    def test_when_every_amount_is_zero_should_answer_one_zero_mark(self) -> None:
        """The screen renders its empty state instead, but the contract holds."""
        payload = trend_chart_payload(_trend(DailyBucket(day=DAY, total=0, count=0)))

        assert payload["y_ticks"] == [{"value": 0, "label": "$ 0"}]


class TestTrendChartPeakAnchor:
    """The maximum label reads the service's anchor, not a second rule."""

    def test_should_point_at_the_day_with_the_largest_amount(self) -> None:
        payload = trend_chart_payload(
            _trend(
                DailyBucket(day=DAY, total=1250, count=1),
                DailyBucket(day=DAY + timedelta(days=1), total=4200, count=2),
            )
        )

        assert payload["peak_index"] == 1

    def test_should_keep_the_earliest_day_when_the_largest_ties(self) -> None:
        payload = trend_chart_payload(
            _trend(
                DailyBucket(day=DAY, total=4200, count=2),
                DailyBucket(day=DAY + timedelta(days=1), total=4200, count=1),
            )
        )

        assert payload["peak_index"] == 0

    def test_when_every_amount_is_zero_should_carry_no_peak_index(self) -> None:
        """The screen renders its empty state instead, but the contract holds."""
        payload = trend_chart_payload(_trend(DailyBucket(day=DAY, total=0, count=0)))

        assert payload["peak_index"] is None


class TestTrendChartPayloadBoundaries:
    """What the payload must never contain."""

    def test_should_carry_no_url(self) -> None:
        """The table's Django-rendered links are the only navigation."""
        payload = trend_chart_payload(_trend(DailyBucket(day=DAY, total=1250, count=2)))

        flat = repr(payload).lower()
        assert "http" not in flat
        assert "url" not in flat
        assert "/ventas" not in flat

    def test_should_agree_with_the_buckets_it_was_built_from(self) -> None:
        trend = _trend(
            DailyBucket(day=DAY, total=1000, count=1),
            DailyBucket(day=DAY + timedelta(days=1), total=0, count=0),
            DailyBucket(day=DAY + timedelta(days=2), total=2500, count=3),
        )

        payload = trend_chart_payload(trend)

        assert [day["amount"] for day in payload["days"]] == [
            bucket.total for bucket in trend.buckets
        ]
        assert [day["count"] for day in payload["days"]] == [
            bucket.count for bucket in trend.buckets
        ]
        assert payload["peak_index"] == 2
