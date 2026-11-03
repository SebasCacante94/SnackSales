"""Shared world and markup helpers for the read-only ledger tests (ticket 08).

The Movimientos list and the per-product Historial de existencias read the
same immutable ledger, so their suite shares one way to place a movement at a
decided instant, one way to build the Sale a movement may reference, and one
way to slice the rendered table.

``StockMovement.created_at`` is ``auto_now_add`` and the model refuses every
update, so a display test that needs a decided order pins
``django.utils.timezone.now`` for the single insert - the same seam the audit
list tests already use. The ledger rows are inserted directly on purpose:
these tests assert what the screen renders for a given ledger, not a service
workflow (the services have their own suite), and the sale-linked kinds have
no screen in v1 to create them through. This is the same test-only seeding
seam as ``ledger_support.py``, not a ``factories.py``: the inventory app
ships no factory for its models - a controlled Product is built through the
sanctioned services - and a read-only ledger row has no production workflow
to emulate. The module stays per-app, like every other test helper here.
"""

from __future__ import annotations

import re
from datetime import datetime
from html import unescape
from typing import cast
from unittest.mock import patch

from django.utils import timezone
from django.utils.html import strip_tags

from apps.accounts.models import User
from apps.inventory.models import StockMovement
from apps.inventory.tests.stock_list_support import _cells, _tbody
from apps.products.models import Product
from apps.sales.models import Sale
from apps.sales.tests.factories import ReceiptFactory, SaleFactory

#: The two ledger surfaces, both rooted in the inventory namespace.
MOVEMENTS_URL = "/inventario/movimientos/"
HISTORY_PREFIX = "/inventario/"


def history_url(product: Product) -> str:
    """Return the per-product history URL of ``product``."""
    return f"{HISTORY_PREFIX}{product.pk}/historial/"


def movement_at(
    moment: datetime,
    *,
    product: Product,
    kind: str = StockMovement.Kind.CORRECTION,
    delta: int = 0,
    balance_after: int = 0,
    seq: int = 1,
    control_generation: int = 1,
    sale: Sale | None = None,
    actor: User | None = None,
    note: str = "",
) -> StockMovement:
    """Insert one ledger movement at exactly ``moment``.

    Args:
        moment: The instant the row should carry. A naive datetime is
            interpreted in the business time zone (America/Bogota).
        product: The Product whose ledger receives the row.
        kind: One of the eight real movement kinds.
        delta: The signed physical change; it must satisfy the model's
            dictated-sign constraint for ``kind``.
        balance_after: The stored resulting balance (non-negative).
        seq: The per-product ledger sequence.
        control_generation: The control generation the row belongs to.
        sale: An optional Sale reference, only on the four compatible kinds.
        actor: An optional User recorded as the movement's author.
        note: The optional free-text note.

    Returns:
        The created, persistent movement.
    """
    aware = moment if moment.tzinfo else timezone.make_aware(moment)
    with patch("django.utils.timezone.now", return_value=aware):
        return StockMovement.objects.create(
            product=product,
            kind=kind,
            delta=delta,
            balance_after=balance_after,
            seq=seq,
            control_generation=control_generation,
            sale=sale,
            actor=actor,
            note=note,
        )


def sale_with_receipt(*, vendor: User, number: str = "2026-00001") -> Sale:
    """Return a Sale carrying a Receipt number, as a real registration does.

    Args:
        vendor: The User who registered the Sale.
        number: The receipt number the movement's reference will display.

    Returns:
        The persisted Sale, with its ``receipt`` relation available.
    """
    sale = cast(Sale, SaleFactory(vendor=vendor))
    ReceiptFactory(sale=sale, number=number)
    return sale


def table_rows(markup: str) -> list[str]:
    """Return the ``<tr>`` slices of the rendered ledger table.

    Args:
        markup: A full rendered page (both ledger surfaces are pages).

    Returns:
        One entry per rendered row, in screen order.
    """
    inner = _tbody(markup).partition(">")[2]
    return [row for row in inner.split("<tr") if row.strip()]


def row_cells(row: str) -> list[str]:
    """Return the inner HTML of each cell of one ledger row, in column order."""
    return _cells(row, 8)


def cell_text(cell: str) -> str:
    """Return the visible text of one cell, whitespace-normalized."""
    text = unescape(strip_tags(cell))
    return " ".join(text.split())


def row_texts(markup: str) -> list[list[str]]:
    """Return every rendered row as its eight visible cell texts."""
    return [[cell_text(cell) for cell in row_cells(row)] for row in table_rows(markup)]


def movement_notes(markup: str) -> list[str]:
    """Return the Nota column of every rendered row, in screen order."""
    return [row[7] for row in row_texts(markup)]


def row_for_note(markup: str, note: str) -> list[str]:
    """Return the one rendered row whose Nota cell carries ``note``."""
    matches = [
        row for row in table_rows(markup) if note == cell_text(row_cells(row)[7])
    ]
    assert len(matches) == 1, f"expected exactly one row with note {note!r}"
    return row_cells(matches[0])


def cell_href(cell: str) -> str | None:
    """Return the first ``href`` of a cell, or None when it carries no link."""
    match = re.search(r'href="([^"]+)"', cell)
    return match.group(1) if match else None
