"""Geometry for the dashboard's server-drawn trend chart.

The trend is drawn by the server as inline SVG (dashboard extension, US
38-44): no charting library, no client-side script, nothing to install.
What this module owns is exactly the drawing - turning the service's daily
buckets into rectangle coordinates in the chart's own user-unit space - and
nothing else. Which days exist, how much each holds and which Sales count
stay in ``apps.reports.services``; every word and every element of the
section stays in ``templates/reports/_trend_section.html``.

The arithmetic lives here rather than in the template because a template
cannot multiply: a bar's height is a proportion of the window's largest day
and a bar's position is a multiple of the column width. Every number below
is a viewBox unit, so CSS scales the whole drawing with the page and the
geometry never depends on a rendered pixel size.
"""

from __future__ import annotations

from dataclasses import dataclass

from django import template

from apps.reports.services import TrendSection

register = template.Library()

#: The chart's viewBox width in user units: every ``x`` and ``width`` is
#: expressed against it, and the drawing scales to its container without
#: touching the proportions.
CHART_WIDTH = 700

#: The viewBox height, which is also the height of the bar for the window's
#: largest day. A 5:1 area stays legible on a phone and on a desktop panel,
#: which is the range this screen has to serve.
CHART_HEIGHT = 140

#: The share of each day's column taken by its bar; the remaining 30 % is
#: the gap that keeps neighbouring bars from reading as one block.
BAR_SHARE = 0.7

#: A day with Sales never draws as a zero-height bar: rounding a tiny amount
#: down to nothing would make it look exactly like a day without Sales. One
#: unit is the smallest mark the chart can make.
MIN_BAR_HEIGHT = 1


@dataclass(frozen=True)
class TrendBar:
    """One rectangle of the trend chart, in viewBox units.

    Attributes:
        x: Left edge of the day's column - ``0`` on the first day, growing
            by one column per day.
        y: Top edge of the bar. Bars grow from the baseline at the bottom,
            so this is the chart height minus the bar height.
        width: The column share the bar occupies.
        height: The bar height - proportional to the day's amount over the
            window's largest one, ``0`` for a day without Sales, and at
            least :data:`MIN_BAR_HEIGHT` for a day with any.
    """

    x: int
    y: int
    width: int
    height: int


def trend_bars(trend: TrendSection) -> tuple[TrendBar, ...]:
    """Return one rectangle per bucket, evenly spaced across the chart.

    Args:
        trend: The daily buckets of the selected window, already guaranteed
            by the service to span at least two days.

    Returns:
        One :class:`TrendBar` per bucket, in day order.
    """
    column = CHART_WIDTH / len(trend.buckets)
    bar_width = round(column * BAR_SHARE)
    peak = trend.peak
    bars = []
    for index, bucket in enumerate(trend.buckets):
        if bucket.total > 0:
            height = max(round(CHART_HEIGHT * bucket.total / peak), MIN_BAR_HEIGHT)
        else:
            height = 0
        bars.append(
            TrendBar(
                x=round(index * column),
                y=CHART_HEIGHT - height,
                width=bar_width,
                height=height,
            )
        )
    return tuple(bars)


@register.inclusion_tag("reports/_trend_section.html")
def trend_section(trend: TrendSection) -> dict[str, object]:
    """Render the dashboard's trend section: heading, chart and data table.

    An inclusion tag rather than markup inlined in the dashboard because the
    chart is the one section whose drawing is computed: the tag hands the
    fragment its geometry, while the fragment owns every element and every
    word of it - the "one template fragment per section" rule of the
    dashboard extension, with the arithmetic kept out of the template.

    Args:
        trend: The section computed by ``reports.services.trend_section``.
            The dashboard only calls this for a section that exists, so the
            single-day answer (``None``) never reaches here.

    Returns:
        The fragment's context: the section itself plus the bar geometry.
    """
    return {"trend": trend, "bars": trend_bars(trend)}
