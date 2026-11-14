"""Shared world and markup helpers for the Existencias screen tests.

Ticket 01's list suite, tickets 02-03's expansion suites, ticket 04's count
suite, ticket 05's shelf walk and ticket 06's control lifecycle read the same
rendered table and the same ledger, so they share the world builder, the row
slicers and the movement readers instead of copying them - the duplicated
``_make_x()`` setup that AGENTS.md section 11 rejects.
The world builder composes the sanctioned services: activation opens the
ledger the "Último movimiento" column reads, and the minimum rides its own
service. The module stays per-app, the same rule that keeps ``factories.py``
per-app and keeps ``apps/audit``'s own ``list_helpers.py`` private to it.
"""

from __future__ import annotations

import re
from typing import cast

from django.db.models import QuerySet
from django.urls import reverse

from apps.accounts.models import User
from apps.accounts.tests.factories import AdministratorFactory
from apps.inventory.models import StockLevel, StockMovement
from apps.inventory.services import activate_stock_control, set_minimum_level
from apps.inventory.tests.http_auth import _login
from apps.products.models import Product
from apps.products.tests.factories import ProductFactory
from tests.markup import page_body

#: The Existencias list URL, shared by every screen test of this app.
URL = reverse("inventory:stocks")

#: Marker prefix of the expansion row: the second ``<tr>`` of an open
#: row pair carries the Product's id under this id, which is what tells a
#: summary row apart from its own panel.
DETAIL_ID_PREFIX = "stock-detail-"

_CHIP_NAV_RE = re.compile(r'<nav aria-label="Filtrar por estado".*?</nav>', re.DOTALL)
_CHIP_RE = re.compile(
    r">\s*(Todos|Agotado|Existencia baja|Sin control)\s*\((\d+)\)\s*<"
)
_CELL_RE = re.compile(r"<td[^>]*>(.*?)</td>", re.DOTALL)


def _controlled(
    product: Product, quantity: int, *, min_level: int = 0, actor: User
) -> StockLevel:
    """Open control on ``product`` through the service, then set its minimum.

    The activation rides the sanctioned service (it also opens the ledger
    the "Último movimiento" column reads) and the minimum rides
    ``set_minimum_level``, the one write path for it - so this composes a
    workflow rather than duplicating a factory, which is the line AGENTS.md
    section 11 draws.

    Args:
        product: The Product to put under control.
        quantity: The physical count that opens the generation.
        min_level: The threshold to configure; ``0`` (the stored default)
            writes nothing at all.
        actor: The Administrator operating the control.

    Returns:
        The persisted, active ``StockLevel`` carrying both values.
    """
    level = activate_stock_control(product, count=quantity, actor=actor)
    if min_level:
        return set_minimum_level(product, min_level=min_level, actor=actor).level
    return level


def _controlled_product(
    name: str = "Papas Clásicas", *, quantity: int = 10, min_level: int = 0
) -> tuple[User, Product]:
    """Return an Administrator and one Product under active control.

    The Administrator is what opens the control through the sanctioned
    service; the Product is what every assertion about the expansion is
    about. Kept here rather than in each test module because it composes
    two factories and a service - not a domain object a ``factories.py``
    could own (the inventory app ships no factory for its models on
    purpose, per ticket 02's comment).
    """
    administrator = cast(User, AdministratorFactory())
    product = cast(Product, ProductFactory(name=name))
    _controlled(product, quantity, min_level=min_level, actor=administrator)
    return administrator, product


def _html(user: User, params: dict[str, str] | None = None) -> str:
    """Return the full rendered Existencias page for ``user`` with ``params``."""
    return _login(user).get(URL, params).content.decode()


def _screen(markup: str) -> str:
    """Return the results region of ``markup``, whichever shape it arrived in.

    The list answers a browser with the whole shell page while the expansion
    endpoint answers HTMX with the bare region itself, and every assertion
    below is about that region either way - so this picks the ``<main>``
    slice out of a page and takes a fragment as it is.
    """
    if 'id="main-content"' in markup:
        return page_body(markup)
    return markup


def _tbody(html: str) -> str:
    """Return the ``<tbody>`` slice of the rendered results table."""
    body = _screen(html)
    start = body.index("<tbody>")
    end = body.index("</tbody>")
    return body[start:end]


def _row_for(html: str, name: str) -> str:
    """Return the single *summary* table row whose Producto cell holds ``name``.

    An open expansion is a second row carrying the same Product's id, so it
    is excluded here and located with :func:`_detail_for` instead - one
    product then never resolves to two rows.
    """
    rows = [
        row
        for row in _tbody(html).split("<tr")
        if name in row and not row.lstrip().startswith(f'id="{DETAIL_ID_PREFIX}')
    ]
    assert len(rows) == 1, f"expected exactly one row for {name!r}, got {len(rows)}"
    return rows[0]


def _cells(row: str, expected: int = 6) -> list[str]:
    """Return the inner HTML of each cell of one summary row, in column order.

    Args:
        row: One ``<tr>`` slice.
        expected: The column count the caller's table must render. The
            Existencias list has six; the movement ledger reuses this helper
            with eight, so the assertion stays table-specific without a
            second parser.
    """
    cells = [cell.strip() for cell in _CELL_RE.findall(row)]
    assert len(cells) == expected, f"expected {expected} columns, got {len(cells)}"
    return cells


def _detail_for(html: str, product: Product) -> str:
    """Return the expansion row of ``product``, or ``""`` when it is closed.

    Args:
        html: A full rendered Existencias page.
        product: The Product whose panel is being looked for.

    Returns:
        The complete ``<tr>...</tr>`` of the panel, empty when the row is
        collapsed.
    """
    body = _screen(html)
    marker = f'id="{DETAIL_ID_PREFIX}{product.pk}"'
    found = body.find(marker)
    if found == -1:
        return ""
    start = body.rfind("<tr", 0, found)
    end = body.index("</tr>", found) + len("</tr>")
    return body[start:end]


def _chip_counts(html: str) -> dict[str, int]:
    """Return the four chip counters of the results region, in render order."""
    nav = _CHIP_NAV_RE.search(_screen(html))
    assert nav is not None, "the results region must render the state chips"
    return {label: int(count) for label, count in _CHIP_RE.findall(nav.group(0))}


def _oob_badge(markup: str) -> str:
    """Return the Out-of-Band sidebar badge of a save's fragment, or "".

    An inventory save answers the bare results region with the refreshed
    badge appended as its last element, so the slice from the badge's stable
    id to the end of the answer is the badge and nothing else. Only fragment
    answers carry it: a full page renders the badge inside the sidebar
    instead, and a GET that merely opens a panel carries none.
    """
    marker = '<span id="sidebar-inventory-badge"'
    start = markup.find(marker)
    return markup[start:] if start != -1 else ""


def _movements(product: Product) -> QuerySet[StockMovement]:
    """The Product's ledger, in the order the domain assigned it."""
    return StockMovement.objects.filter(product=product).order_by("seq")


def _last_movement(product: Product) -> StockMovement:
    """The most recent movement of ``product``."""
    return cast(StockMovement, _movements(product).last())


def _sum_of_deltas(product: Product) -> int:
    """The ledger's total, which the stored balance must always equal."""
    return sum(movement.delta for movement in _movements(product))
