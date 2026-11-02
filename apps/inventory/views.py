"""Administrator inventory read-only screens.

The first surface is the Existencias list (``inventory:stocks``): one row per
Product - never a row per StockLevel - annotated in a single query with the
stock state derived by :func:`apps.inventory.services.stock_state` and the
latest movement timestamp. The view only composes list state (search, chip
filter, pagination); it never computes a state nor compares a quantity against
a minimum, which belongs to the ``inventory`` services (ADR 0016).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, cast
from urllib.parse import urlencode

from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.db.models import Count, OuterRef, Q, QuerySet, Subquery
from django.db.models.functions import Lower
from django.http import HttpRequest, HttpResponse
from django.shortcuts import render
from django.urls import reverse

from apps.accounts.models import User
from apps.accounts.navigation import sidebar_groups_for
from apps.accounts.permissions import require_catalog_permission
from apps.inventory.models import StockMovement
from apps.inventory.presentation import build_stock_rows
from apps.inventory.services import StockState, with_stock_state
from apps.products.models import Product

INVENTORY_STOCKS_PERMISSION = "inventory.view"
STOCK_LIST_PAGE_SIZE = 25

#: The four chip filters, in render order. ``Todos`` is the absence of a filter
#: and shares the degradation path with any other unrecognized ``?state=``
#: value, so the list can never 400 on a crafted link. The other three carry
#: the vocabulary's own values and labels, so a renamed state cannot leave a
#: chip pointing at a filter the annotation never produces.
_STOCK_CHIPS: tuple[tuple[str, str], ...] = (
    ("unknown", "Todos"),
    (StockState.OUT_OF_STOCK.value, StockState.OUT_OF_STOCK.label),
    (StockState.LOW.value, StockState.LOW.label),
    (StockState.UNCONTROLLED.value, StockState.UNCONTROLLED.label),
)

#: Every key the chip counters may return: the four real states plus the
#: ``unknown`` total that the "Todos" chip reads.
_STOCK_STATES: frozenset[str] = frozenset(("unknown", *StockState.values))


def _query_string(*, state: str, q: str, page: int | None = None) -> str:
    """Build a query string for the list URL, dropping empty/default values.

    Encoded with ``urlencode`` like every sibling list: a search text carrying
    a space, an ampersand or a non-ASCII character must survive into the chip
    and page links instead of silently truncating them.
    """
    params: list[tuple[str, str]] = []
    if state and state != "unknown":
        params.append(("state", state))
    if q:
        params.append(("q", q))
    if page is not None and page > 1:
        params.append(("page", str(page)))
    return f"?{urlencode(params)}" if params else ""


@dataclass(frozen=True, slots=True)
class StockListState:
    """The parsed, normalized state of an Existencias list request.

    Every list interaction preserves this state: ``q`` (search), ``state``
    (chip filter) and ``page``. A fresh GET with the same query string restores
    the same list.
    """

    q: str = ""
    state: str = "unknown"
    page: int = 1

    @classmethod
    def from_request(cls, request: HttpRequest) -> StockListState:
        """Parse the query string into a normalized list state."""
        raw_state = request.GET.get("state", "")
        try:
            page = max(int(request.GET.get("page", "1")), 1)
        except ValueError:
            page = 1
        return cls(
            q=request.GET.get("q", "").strip(),
            state=raw_state if raw_state in _STOCK_STATES else "unknown",
            page=page,
        )

    def url(self, *, state: str | None = None, page: int | None = None) -> str:
        """The list URL for a variation of this state; unset keys are kept."""
        return reverse("inventory:stocks") + _query_string(
            state=self.state if state is None else state,
            q=self.q,
            page=self.page if page is None else page,
        )


@dataclass(frozen=True, slots=True)
class StockChip:
    """One state filter chip with its live count under the active search."""

    value: str
    label: str
    is_active: bool
    count: int
    url: str


def _chips(state: StockListState, counts: dict[str, int]) -> list[StockChip]:
    """The four chips with live counts, the active one marked.

    Each chip URL carries the active search, so switching chips never drops
    what the user typed; the count of a chip is the number of rows its filter
    returns under that same search.
    """
    return [
        StockChip(
            value=value,
            label=label,
            is_active=state.state == value,
            count=counts.get(value, 0),
            url=state.url(state=value, page=1),
        )
        for value, label in _STOCK_CHIPS
    ]


def _searched(search: str) -> QuerySet[Product]:
    """Products whose name or code contains ``search`` as a substring.

    The ticket's rule is a **substring** match, not the token-AND the sibling
    lists use: ``"papas rojas"`` names one phrase, and only a Product
    carrying that phrase matches. Case-insensitive on both fields. The search
    narrows every read of this screen - the ordered page, the chip counters
    and the empty-state decision - so a chip's count always equals the number
    of rows its filter returns under the active search.
    """
    if not search:
        return Product.objects.all()
    return Product.objects.filter(Q(name__icontains=search) | Q(code__icontains=search))


def _state_counts(search: str) -> dict[str, int]:
    """Per-state row counts of the searched catalog, plus their total.

    ``unknown`` is the "Todos" counter: it is every state at once, because
    the grouped aggregate only ever returns the four real states. Computed on
    the same queryset the page rows come from, so a chip count is never a
    different population from the rows it filters.
    """
    # django-stubs validates lookup strings against Product's own fields and
    # cannot see the annotations ``with_stock_state`` adds, so the chain is
    # typed as the annotated queryset it becomes instead of silenced line by
    # line. ``Product.Meta.ordering`` must be stripped below, or the GROUP BY
    # would carry the ordering columns and split one state into several groups.
    classified: QuerySet[Any] = with_stock_state(_searched(search))
    grouped = classified.values("stock_state").order_by().annotate(total=Count("pk"))
    counts = dict.fromkeys(_STOCK_STATES, 0)
    for row in grouped:
        counts[str(row["stock_state"])] = int(row["total"])
    counts["unknown"] = sum(
        total for state, total in counts.items() if state != "unknown"
    )
    return counts


def _stock_queryset(search: str, state: str) -> QuerySet[Product]:
    """The annotated, ordered product queryset for this exact state.

    One query fetches a page: the annotation joins each Product's StockLevel
    once and correlates its latest StockMovement, so the number of queries is
    fixed as rows grow.
    """
    # The annotation must exist before it can be filtered on: the chip filter
    # reads the same classification the row renders, never a second one. The
    # loosely-typed local is the same django-stubs blind spot as above.
    queryset: QuerySet[Any] = with_stock_state(_searched(search))
    if state != "unknown":
        queryset = queryset.filter(stock_state=state)
    latest_movement = (
        StockMovement.objects.filter(product=OuterRef("pk"))
        .order_by("-created_at")
        .values("created_at")[:1]
    )
    return cast(
        "QuerySet[Product]",
        queryset.select_related("stock_level")
        .annotate(last_movement=Subquery(latest_movement))
        .order_by("stock_state_rank", Lower("name"), "pk"),
    )


def _page_links(
    paginator: Paginator[Product], current_page: int, state: StockListState
) -> list[dict[str, Any]]:
    """The template-ready page links, each preserving search and chip filter.

    Mirrors the audit list: every link comes from ``state.url(page=...)``, so
    paging never drops the active state, and the ellipsis is flagged rather
    than rendered because a disabled ellipsis is a dead control.
    """
    links: list[dict[str, Any]] = []
    for item in paginator.get_elided_page_range(
        current_page, on_each_side=1, on_ends=1
    ):
        if str(item) == str(paginator.ELLIPSIS):
            links.append(
                {"number": None, "href": "", "is_current": False, "is_ellipsis": True}
            )
        else:
            number = int(item)
            links.append(
                {
                    "number": number,
                    "href": state.url(page=number),
                    "is_current": number == current_page,
                    "is_ellipsis": False,
                }
            )
    return links


def _shell_context(request: HttpRequest) -> dict[str, Any]:
    """The shared Application Shell context (ADR 0006)."""
    user = cast(User, request.user)
    return {
        "sidebar_nav": sidebar_groups_for(user),
        "active_nav": "inventory:stocks",
        "page_title": "Existencias",
    }


@login_required
@require_catalog_permission(INVENTORY_STOCKS_PERMISSION)
def stocks(request: HttpRequest) -> HttpResponse:
    """The Existencias list: one annotated row per Product.

    Two empties, two replies, and neither costs an extra query: with no
    active search or chip filter an empty page can only mean the catalog is
    empty ("Todavía no hay productos registrados."), while the same emptiness
    under a filter is a filter that matched nothing and points back to the
    full list. The ``Acciones`` column exists with no control in it: no row
    action ships before its operation does (tickets 02+).
    """
    state = StockListState.from_request(request)
    counts = _state_counts(state.q)
    queryset = _stock_queryset(state.q, state.state)
    paginator: Paginator[Product] = Paginator(queryset, STOCK_LIST_PAGE_SIZE)
    page_obj = paginator.get_page(state.page)
    context: dict[str, Any] = {
        **_shell_context(request),
        "rows": build_stock_rows(page_obj.object_list),
        "chips": _chips(state, counts),
        "q": state.q,
        "state": state.state,
        "has_active_filter": bool(state.q) or state.state != "unknown",
        "search_url": reverse("inventory:stocks"),
        "page_obj": page_obj,
        "page_links": _page_links(paginator, page_obj.number, state),
        "previous_url": (
            state.url(page=page_obj.previous_page_number())
            if page_obj.has_previous()
            else ""
        ),
        "next_url": (
            state.url(page=page_obj.next_page_number()) if page_obj.has_next() else ""
        ),
    }
    return render(request, "inventory/stock_list.html", context)
