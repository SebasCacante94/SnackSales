"""Rendering seam for the dashboard's interactive daily trend.

What this module owns is the one presentation step the template cannot do on
its own: composing the server-formatted payload from the same
:class:`~apps.reports.services.TrendSection` the table renders, so the canvas,
the tooltip and the table can never describe different values. Which days
exist, how much each holds and which Sales count stay in
``apps.reports.services``; every word and every element of the section stays
in ``templates/reports/_trend_section.html`` and its chart partial.
"""

from __future__ import annotations

from django import template

from apps.reports.chart import trend_chart_payload
from apps.reports.services import TrendSection

register = template.Library()


@register.inclusion_tag("reports/_trend_section.html")
def trend_section(trend: TrendSection) -> dict[str, object]:
    """Render the dashboard's trend section: heading, chart and data table.

    Args:
        trend: The section computed by ``reports.services.trend_section``.
            The dashboard only calls this for a section that exists, so the
            single-day answer (``None``) never reaches here.

    Returns:
        The fragment's context: the section itself, for the table and the
        state check, plus the server-formatted chart payload.
    """
    return {"trend": trend, "chart_payload": trend_chart_payload(trend)}


@register.inclusion_tag("reports/_trend_data.html")
def trend_data(trend: TrendSection) -> dict[str, object]:
    """Render only the period-dependent half of the trend card.

    The period fragment (BUG-112/UIX-118) replaces ``#trend-data`` inside the
    static chart card, so it needs the summary, payload, table and bootstrap
    without a second copy of the card or its canvas. The data always comes
    from the same :class:`TrendSection` and the same payload builder as the
    full section, so the two rendering doors cannot disagree.
    """
    return {"trend": trend, "chart_payload": trend_chart_payload(trend)}
