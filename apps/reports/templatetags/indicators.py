"""Presentation seam for the dashboard's indicator variations.

The service owns *whether* a movement exists and how large it is
(:class:`~apps.reports.services.SalesChange`); this module owns only how that
state reads on screen. Keeping the class names here, in one place, means the
three KPI cards can never drift into three different colour rules - and lets
the template stay a template.

The mapping is deliberately restrained: positive is emerald, negative is red,
and both neutral cases (a real zero movement and a window with no previous
data) share the muted gray. Colour never carries the meaning alone: the card
always prints the signed delta or the "no data" sentence beside it (US 61).
"""

from __future__ import annotations

from django import template

from apps.reports.services import SalesChange

register = template.Library()

#: One definition per state, so a future card reads the same vocabulary.
POSITIVE_TONE = "text-emerald-600 font-medium"
NEGATIVE_TONE = "text-red-600 font-medium"
NEUTRAL_TONE = "text-gray-400"


@register.filter(name="change_tone")
def change_tone(change: SalesChange) -> str:
    """Return the Tailwind classes for one indicator's variation line.

    Args:
        change: The movement the card is about to print.

    Returns:
        The semantic text classes: positive in emerald, negative in red, and
        the muted gray used both for a zero movement and for the window with
        no previous data (whose line carries no delta at all).
    """
    if not change.has_comparison:
        return NEUTRAL_TONE
    if change.delta > 0:
        return POSITIVE_TONE
    if change.delta < 0:
        return NEGATIVE_TONE
    return NEUTRAL_TONE
