"""Display rows for the Administrator inventory screens.

The Existencias list renders a Product together with its classified stock
state, the balance it may show and its latest ledger timestamp. Those are
display concerns - a Spanish label, an absent value where the domain has
no number - but they must be *derived* from the domain's classification
rather than recomputed by the template, which is exactly the move the
audit list makes in ``apps/audit/presentation.py``.

Nothing here decides anything: the state comes from the ``stock_state``
annotation (``apps/inventory/services.py`` is the authority), and a row
only translates it into what a screen can render.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime
from typing import Any, cast

from apps.inventory.services import StockState
from apps.products.models import Product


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
    """

    product: Product
    state: StockState
    state_label: str
    balance: int | None
    min_level: int | None
    last_movement: datetime | None


def build_stock_rows(products: Iterable[Product]) -> list[StockRow]:
    """Return one display row per annotated Product.

    The queryset must carry the ``stock_state`` and ``last_movement``
    annotations - the contract of
    :func:`apps.inventory.services.with_stock_state` completed by the
    list's own last-movement subquery - and must select the balance row
    (``select_related("stock_level")``), so reading a controlled
    product's balance and minimum never costs a query per row.

    Args:
        products: The annotated Products, in the order they were read.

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
            )
        )
    return rows
