"""Presentation-only money formatting for the sales flow.

The business stores and computes every amount as an integer number of
Colombian pesos (BR-011, BR-021). This module owns the *single* rendering of
that amount that the Vendor and the Administrator read in the sale flow:
``$ 1.250`` - peso sign, a space, and a dot as the thousands separator, with no
decimals ever added.

It is deliberately separate from the domain: formatting a value back into a
human string must never touch the stored value, the totals or the pricing
rules. The amount is coerced through ``apps.pricing.services.normalize_price``
- the single authority for the whole-peso boundary (``int | str``, per
``AGENTS.md`` section 13) - so this filter never disagrees with the pricing
layer and never silently truncates a fractional value.
"""

from __future__ import annotations

from django import template

from apps.pricing.services import Price, normalize_price

register = template.Library()


@register.filter(name="money")
def format_cop(value: Price) -> str:
    """Render a whole-peso amount as ``$ 1.250``.

    Args:
        value: An integer COP amount, or a whole-peso string such as
            ``"1250"`` or ``"1250.00"`` (the same boundary ``normalize_price``
            accepts; a ``float`` or a fractional value is rejected).

    Returns:
        The amount with the peso sign, a space and dot thousands separators,
        e.g. ``"$ 1.250"``. No decimal part is ever produced. A negative amount
        keeps its minus in front of the peso sign (``"-$ 750"``), the way a fall
        is read - a ``"$ -750"`` would glue the sign to the number instead.
    """
    amount = normalize_price(value)
    sign = "-" if amount < 0 else ""
    return f"{sign}$ {abs(amount):,}".replace(",", ".")
