"""Whole-unit formatting for the inventory screens.

Presentation only: the Existencias list renders integer balances and
minimums in the Colombian grouping convention (``1.250``) and an em dash
where the domain has no number to show. Deciding *which* products have no
number belongs to the ``stock_state`` classification, never here; the
formatting itself lives in ``apps.inventory.presentation`` so the server-built
operation messages and this filter cannot disagree.
"""

from __future__ import annotations

from django import template

from apps.inventory.presentation import format_units

register = template.Library()


@register.filter(name="units")
def units(value: int | None) -> str:
    """Render a whole-unit quantity as ``1.250``, or ``—`` when absent.

    Args:
        value: An integer unit count, or ``None`` when the domain has no
            value to display (an uncontrolled product's balance and
            minimum).

    Returns:
        The quantity grouped with a dot thousands separator and no decimals
        (``"1.250"``), or ``"—"`` when ``value`` is ``None`` - an absent
        balance must never be rendered as a zero.
    """
    return format_units(value)
