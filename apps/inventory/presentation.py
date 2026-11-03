"""Display rows for the Administrator inventory screens.

The Existencias list renders a Product together with its classified stock
state, the balance it may show and its latest ledger timestamp. Those are
display concerns - a Spanish label, an absent value where the domain has
no number - but they must be *derived* from the domain's classification
rather than recomputed by the template, which is exactly the move the
audit list makes in ``apps/audit/presentation.py``.

The whole-unit formatter lives here too, shared by the template filters and
the server-composed operation messages, and its signed companion renders the
individual count's difference; the list and the count page therefore agree on
``1.250`` and on the sign of a physical change.

A row also knows whether it is the one rendered as a pair (the open
expansion), because that is a fact about *which* row the screen is showing
rather than about the Product - the panel's own markup lives in the
template, next to the row it belongs to.

Nothing here decides anything: the state comes from the ``stock_state``
annotation (``apps/inventory/services.py`` is the authority), and a row
only translates it into what a screen can render.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime
from typing import Any, cast
from uuid import UUID

from apps.inventory.services import StockState
from apps.products.models import Product


def format_units(value: int | None) -> str:
    """Render a whole-unit quantity as ``1.250``, or ``—`` when absent.

    Shared by the ``units`` template filter and by the server-composed
    operation messages (the status region names the resulting balance in the
    same convention the table renders), so the screen has one definition of
    how a number looks.

    Args:
        value: An integer unit count, or ``None`` when the domain has no
            value to display (an uncontrolled product's balance and
            minimum).

    Returns:
        The quantity grouped with a dot thousands separator and no decimals
        (``"1.250"``), or ``"—"`` when ``value`` is ``None`` - an absent
        balance must never be rendered as a zero.
    """
    if value is None:
        return "\u2014"
    return f"{value:,}".replace(",", ".")


def format_signed_units(value: int) -> str:
    """Render a signed whole-unit difference as ``+1.250``, ``-2`` or ``0``.

    A count result names the physical difference it applied, and its sign is
    the direction of the change (ADR 0016), so the sign must survive the
    rendering. The digits keep the same grouping and unit convention as every
    other stock figure; only a positive value gains an explicit ``+``, because
    ``-`` and ``0`` already read correctly.

    Args:
        value: The signed difference in whole units.

    Returns:
        The difference with its sign and dot grouping (``"+1.250"``,
        ``"-2"``, ``"0"``).
    """
    if value > 0:
        return f"+{format_units(value)}"
    return format_units(value)


@dataclass(frozen=True, slots=True)
class StockRow:
    """One product line of the Existencias list.

    Attributes:
        product: The Product this row describes.
        state: Its classified stock state.
        state_label: The Spanish label of that state, taken from the
            vocabulary itself so a screen never re-translates it.
        balance: The balance to display, or None when the product is
            uncontrolled - a frozen balance is not a known stock, and an
            unknown stock must never render as a zero.
        min_level: The minimum to display, absent under the same rule as
            ``balance``.
        last_movement: The ledger's latest movement timestamp, or None
            when the product has no movements at all.
        is_open: Whether the screen renders this row as the pair (summary
            plus expansion) instead of collapsed. At most one row of a page
            carries it: the expansion endpoint names the row it opens.
    """

    product: Product
    state: StockState
    state_label: str
    balance: int | None
    min_level: int | None
    last_movement: datetime | None
    is_open: bool = False


def build_stock_rows(
    products: Iterable[Product], *, open_product_id: UUID | None = None
) -> list[StockRow]:
    """Return one display row per annotated Product.

    The queryset must carry the ``stock_state`` and ``last_movement``
    annotations - the contract of
    :func:`apps.inventory.services.with_stock_state` completed by the
    list's own last-movement subquery - and must select the balance row
    (``select_related("stock_level")``), so reading a controlled
    product's balance and minimum never costs a query per row.

    Args:
        products: The annotated Products, in the order they were read.
        open_product_id: The Product whose row is rendered as a pair. A
            value that matches no row simply opens nothing, so a stale or
            crafted identifier can never invent an expansion.

    Returns:
        The display rows, in that same order.
    """
    rows: list[StockRow] = []
    for product in products:
        # ``annotate()`` attributes are invisible to django-stubs: the
        # queryset contract above is what makes them present here, so the
        # annotated Product is read through ``Any`` instead of a suppression.
        annotated = cast(Any, product)
        state = StockState(annotated.stock_state)
        if state is StockState.UNCONTROLLED:
            balance = None
            min_level = None
        else:
            # Classified as controlled, so the left-joined balance row is
            # there (selected above, never queried per row).
            level = product.stock_level
            balance = level.quantity
            min_level = level.min_level
        rows.append(
            StockRow(
                product=product,
                state=state,
                state_label=state.label,
                balance=balance,
                min_level=min_level,
                last_movement=annotated.last_movement,
                is_open=product.pk == open_product_id,
            )
        )
    return rows
