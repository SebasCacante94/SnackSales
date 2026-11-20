"""The server-built data contract behind the dashboard's interactive trend.

ADR 0020 replaces the server-drawn SVG with a Chart.js bar chart. Chart.js
draws bars, axes and a tooltip, but it must never format a peso or rebuild a
business-local day: every string the Administrator reads - the long and short
day labels, the amount, the valid-Sale count and the Y-axis marks - is
composed here, in the presentation layer, from the same
:class:`~apps.reports.services.TrendSection` the accessible table renders.
The template ships that structure as JSON beside the canvas and the chart
bootstrap only indexes it.

The payload is deliberately not a service result: it depends on the ``money``
filter (a Django template concern) and exists for one screen. Keeping it out
of ``services`` also keeps the aggregation's single-query contract and the
section's exact-one-query budget untouched.

Two boundaries are part of the contract:

* No URL is carried. The day links are rendered by the Django URL system on
  the table rows, and the chart's readout copies the matching row's ``href``,
  so no path literal can drift into JavaScript or into JSON.
* The table and the payload read the same buckets, so they can never describe
  different days, amounts or counts.
"""

from __future__ import annotations

from typing import TypedDict

from apps.reports.services import TrendSection
from apps.sales.templatetags.money import format_cop

#: How many intervals the Y axis aims for. The value is a target, not a
#: promise: :func:`_axis_step` rounds the step up to a readable magnitude, so
#: a window can render four or five marks. Four keeps the axis quiet on a
#: 224 px phone chart while still giving the bars a readable reference.
Y_AXIS_INTERVALS = 4

#: The reading order the table and the tooltip share: business-local day,
#: month and year on the full label, day and month on the compact one.
_LONG_DATE_FORMAT = "%d/%m/%Y"
_SHORT_DATE_FORMAT = "%d/%m"

#: The one phrase both the tooltip and the fixed readout show for the daily
#: count. It names the valid Sales (``active`` + ``modified``, cancelled Sales
#: excluded) without repeating the page's single status legend (UIX-105), so
#: the chart never becomes a second place to say the same rule.
_COUNT_LABEL_TEMPLATE = "Ventas vigentes: {count}"


class TrendChartDay(TypedDict):
    """One day of the interactive trend, already formatted for the screen.

    Attributes:
        day: The business-local day as an ISO date (``YYYY-MM-DD``), for
            identification only; nothing formats it back in JavaScript.
        long_label: ``dd/mm/YYYY`` - the tooltip title.
        short_label: ``dd/mm`` - the X-axis tick.
        amount: The day's amount as a whole number of pesos, the value the
            bar is drawn from.
        amount_label: The same amount through the application's single money
            format (``$ 1.250``).
        count: How many valid Sales the amount covers.
        count_label: The count read out loud. The page's legend states once
            that cancelled Sales are excluded; repeating it per day would
            turn one rule into 31.
    """

    day: str
    long_label: str
    short_label: str
    amount: int
    amount_label: str
    count: int
    count_label: str


class TrendAxisTick(TypedDict):
    """One Y-axis mark: the numeric value plus its formatted label.

    Chart.js positions the mark from ``value`` and prints ``label`` verbatim;
    the chart's tick callback maps a generated tick back to this label, so no
    peso is ever formatted in JavaScript.
    """

    value: int
    label: str


class TrendChartPayload(TypedDict):
    """The chart's whole data contract, rendered into the page as JSON.

    Attributes:
        days: One entry per bucket, in chronological order - the same days,
            amounts and counts the table lists.
        peak_index: The position in ``days`` of the day the permanent maximum
            label marks, or ``None`` when the window holds no amount at all.
            It comes from :attr:`TrendSection.peak_bucket` (the earliest day
            on a tie), so the chart label and the server-rendered summary
            line read one anchor instead of re-deriving the rule in
            JavaScript.
        y_ticks: The Y-axis marks, ascending from zero and ending at or above
            the window's largest day.
    """

    days: list[TrendChartDay]
    peak_index: int | None
    y_ticks: list[TrendAxisTick]


def _axis_step(peak: int) -> int:
    """Return a readable Y-axis step for a window whose largest day is ``peak``.

    The step is rounded up to one of the magnitudes a person reads without
    effort (1, 2 or 5 times a power of ten), so the axis marks land on
    round numbers instead of on the raw division. The calculation is integer
    arithmetic: an amount is a whole number of pesos (BR-021) and a float
    never enters the path.
    """
    if peak <= 0:
        return 1
    # Integer ceiling: an amount is a whole number of pesos (BR-021), so the
    # calculation must never route a total through a float.
    rough = max(1, -(-peak // Y_AXIS_INTERVALS))
    magnitude = int(10 ** (len(str(rough)) - 1))
    for multiplier in (1, 2, 5):
        step = multiplier * magnitude
        if step >= rough:
            return step
    return 10 * magnitude


def _axis_ticks(peak: int) -> list[TrendAxisTick]:
    """Return the zero-based Y-axis marks up to the first step at or above ``peak``.

    A zero peak - which the chart never receives, because an all-zero window
    renders the empty state instead - still answers one mark at ``$ 0``
    rather than an empty axis.
    """
    step = _axis_step(peak)
    top = step * (-(-peak // step)) if peak > 0 else 0
    return [
        {"value": value, "label": format_cop(value)}
        for value in range(0, top + step, step)
    ]


def trend_chart_payload(trend: TrendSection) -> TrendChartPayload:
    """Return the JSON-ready structure the interactive trend draws from.

    Args:
        trend: The section computed by ``reports.services.trend_section``.
            The dashboard only renders the chart for a section that exists and
            holds at least one non-zero day, so the empty state never asks for
            a payload.

    Returns:
        One formatted entry per daily bucket plus the Y-axis marks. The
        structure holds no URL of any kind.
    """
    days: list[TrendChartDay] = [
        {
            "day": bucket.day.isoformat(),
            "long_label": bucket.day.strftime(_LONG_DATE_FORMAT),
            "short_label": bucket.day.strftime(_SHORT_DATE_FORMAT),
            "amount": bucket.total,
            "amount_label": format_cop(bucket.total),
            "count": bucket.count,
            "count_label": _COUNT_LABEL_TEMPLATE.format(count=bucket.count),
        }
        for bucket in trend.buckets
    ]
    peak = trend.peak_bucket
    peak_index = trend.buckets.index(peak) if peak is not None else None
    return {
        "days": days,
        "peak_index": peak_index,
        "y_ticks": _axis_ticks(trend.peak),
    }
