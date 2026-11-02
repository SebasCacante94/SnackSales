"""Administrator inventory screens.

The first surface is the Existencias list (``inventory:stocks``): one row per
Product - never a row per StockLevel - annotated in a single query with the
stock state derived by :func:`apps.inventory.services.stock_state` and the
latest movement timestamp. The view only composes list state (search, chip
filter, pagination); it never computes a state nor compares a quantity against
a minimum, which belongs to the ``inventory`` services (ADR 0016).

The second is the first row expansion, ``inventory:configure`` (ticket 02): a
GET opens one row as a pair, and a POST saves the minimum through
``set_minimum_level`` - collapsed with the counters refreshed on success,
still open with the message attached to the field on a rejection. Every
render goes through ``_render_stocks``, so the list, the panel and the save's
answer can never disagree about what is on screen; the filters, the search
and the page ride the query string through all three. An HTMX interaction is
answered with the bare results fragment (``_stock_results.html``) and a plain
browser request with the same region inside the shell page - one region
either way, which is what closes any other open row and refreshes the header
counters in the same answer.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, cast
from urllib.parse import urlencode
from uuid import UUID

from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.db.models import Count, OuterRef, Q, QuerySet, Subquery
from django.db.models.functions import Lower
from django.http import HttpRequest, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_http_methods

from apps.accounts.models import User
from apps.accounts.navigation import sidebar_groups_for
from apps.accounts.permissions import has_permission, require_catalog_permission
from apps.inventory.exceptions import (
    InvalidMinimumLevelError,
    StockControlInactiveError,
)
from apps.inventory.forms import MinimumLevelForm
from apps.inventory.models import StockMovement
from apps.inventory.presentation import build_stock_rows
from apps.inventory.services import (
    INVENTORY_CONFIGURE_CODENAME,
    StockState,
    set_minimum_level,
    with_stock_state,
)
from apps.products.models import Product

INVENTORY_STOCKS_PERMISSION = "inventory.view"
STOCK_LIST_PAGE_SIZE = 25

#: One-shot operation messages a save carries over its redirect-after-post.
#: A *code* travels in the URL and the view renders the sentence, so a
#: hand-edited query string can only ever select one of these two - it can
#: never inject text into the announced status region.
_STOCK_NOTICES: dict[str, str] = {
    "minimum_saved": "Mínimo guardado.",
    "minimum_unchanged": "El mínimo no cambió.",
}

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


def _query_string(
    *, state: str, q: str, page: int | None = None, notice: str | None = None
) -> str:
    """Build a query string for the list URL, dropping empty/default values.

    Encoded with ``urlencode`` like every sibling list: a search text carrying
    a space, an ampersand or a non-ASCII character must survive into the chip
    and page links instead of silently truncating them. ``notice`` is the
    one-shot message of a redirect-after-post: it is read once by the list and
    never re-emitted into a link, so it cannot outlive the operation that
    produced it.
    """
    params: list[tuple[str, str]] = []
    if state and state != "unknown":
        params.append(("state", state))
    if q:
        params.append(("q", q))
    if page is not None and page > 1:
        params.append(("page", str(page)))
    if notice:
        params.append(("notice", notice))
    return f"?{urlencode(params)}" if params else ""


def _is_htmx(request: HttpRequest) -> bool:
    """Return whether the request carries the HTMX header.

    Reads the header directly rather than ``request.htmx`` because
    django-htmx's attribute is not typed under mypy strict - the same helper
    the sales, accounts and audit views use.
    """
    return request.headers.get("HX-Request") == "true"


def _notice_text(request: HttpRequest) -> str:
    """The operation message this request carries, or ``""`` for none.

    The list reads it after the redirect-after-post of a save. An unknown
    code renders nothing, so a hand-edited query string is inert.
    """
    return _STOCK_NOTICES.get(request.GET.get("notice", ""), "")


def _redirect_url(state: StockListState, *, notice: str) -> str:
    """The list URL a save redirects to, carrying its one-shot message code."""
    return reverse("inventory:stocks") + _query_string(
        state=state.state, q=state.q, page=state.page, notice=notice
    )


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


def _render_stocks(
    request: HttpRequest,
    state: StockListState,
    *,
    notice: str = "",
    open_product_id: UUID | None = None,
    open_form: MinimumLevelForm | None = None,
    status: int = 200,
    fragment: bool = False,
) -> HttpResponse:
    """Render the Existencias results - the one place their context is built.

    The list itself, the expansion's GET and every answer to the expansion's
    POST come through here, so the row pair, the chip counters, the announced
    status region and the search/page state are never composed twice. What
    changes between them is only which row is open, what is announced, and
    which of the two shapes the reply takes: the whole page for a browser,
    or the bare ``_stock_results.html`` fragment for an HTMX interaction,
    which is exactly what the client swaps into ``#stock-results``.

    Args:
        request: The request whose user and list state are being rendered.
        state: The parsed search, chip filter and page to render.
        notice: The operation message to announce, already resolved to text.
            A rejected save whose row is no longer on this page promotes its
            own complaint here instead, so no rejection is ever swallowed.
        open_product_id: The Product whose row is rendered as a pair. None
            collapses every row - the state a successful save answers with.
        open_form: A bound form handed over by a rejected save. When None and
            the open row is controlled, an unbound form is built from the
            stored minimum; an uncontrolled open row renders no form at all.
        status: The HTTP status of the reply: a rejected plain post is 400,
            everything else 200.
        fragment: Answer with the bare results region (an HTMX interaction)
            instead of the full shell page.

    Returns:
        The rendered page or fragment.
    """
    user = cast(User, request.user)
    # Hiding the trigger is never the control: the same effective permission
    # decides whether a panel may render, and the endpoint re-checks it.
    can_configure = has_permission(user, INVENTORY_CONFIGURE_CODENAME)
    counts = _state_counts(state.q)
    queryset = _stock_queryset(state.q, state.state)
    paginator: Paginator[Product] = Paginator(queryset, STOCK_LIST_PAGE_SIZE)
    page_obj = paginator.get_page(state.page)
    rows = build_stock_rows(
        page_obj.object_list,
        open_product_id=open_product_id if can_configure else None,
    )
    open_row = next((row for row in rows if row.is_open), None)
    # The view and the template branch on the same fact - the classified state
    # - so an open controlled row always gets its form and an uncontrolled one
    # never does.
    if (
        open_form is None
        and open_row is not None
        and open_row.state is not StockState.UNCONTROLLED
    ):
        open_form = MinimumLevelForm(initial={"min_level": open_row.min_level})
    notice_tone = "success"
    if open_row is None and open_form is not None and open_form.errors:
        # The row left this page while its form was open - a filter, a
        # pagination shift, a concurrent change - so the complaint would
        # render nowhere. Announce it instead: a rejection is never swallowed
        # just because the row that produced it moved (AGENTS.md section 9).
        notice = str(next(iter(open_form.errors.values()))[0])
        notice_tone = "error"
    context: dict[str, Any] = {
        "rows": rows,
        "chips": _chips(state, counts),
        "q": state.q,
        "state": state.state,
        "has_active_filter": bool(state.q) or state.state != "unknown",
        "search_url": reverse("inventory:stocks"),
        # Every row's panel URL carries this state, so opening, saving and
        # cancelling all come back to the very same filtered page.
        "list_query": _query_string(state=state.state, q=state.q, page=page_obj.number),
        "can_configure": can_configure,
        "open_form": open_form,
        "notice": notice,
        "notice_tone": notice_tone,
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
    if fragment:
        # The bare region an HTMX interaction swaps into #stock-results: no
        # shell around it, because the shell is already on the page.
        return render(request, "inventory/_stock_results.html", context, status=status)
    return render(
        request,
        "inventory/stock_list.html",
        {**_shell_context(request), **context},
        status=status,
    )


@login_required
@require_catalog_permission(INVENTORY_STOCKS_PERMISSION)
def stocks(request: HttpRequest) -> HttpResponse:
    """The Existencias list: one annotated row per Product.

    Two empties, two replies, and neither costs an extra query: with no
    active search or chip filter an empty page can only mean the catalog is
    empty ("Todavía no hay productos registrados."), while the same emptiness
    under a filter is a filter that matched nothing and points back to the
    full list. The ``Acciones`` column holds the one row action whose
    operation exists (Configurar, ticket 02) and nothing else: a control is
    rendered only for the viewers whose permission can complete it.
    """
    state = StockListState.from_request(request)
    return _render_stocks(request, state, notice=_notice_text(request))


def _save_minimum(request: HttpRequest, product: Product) -> HttpResponse:
    """Apply one minimum through the service and answer the results region.

    The service is the authority: it validates the value, locks the balance
    row, refuses a Product without active control and - reported in its
    result, decided under that lock - whether anything was actually written.
    This function only translates that outcome into the two shapes a reply
    can take: the region collapsed with the announced message (or a redirect
    to it when the browser posted normally), or the region still open with
    the complaint attached to the field it belongs to.
    """
    state = StockListState.from_request(request)
    htmx = _is_htmx(request)
    form = MinimumLevelForm(request.POST)
    if form.is_valid():
        submitted = form.cleaned_data["min_level"]
        try:
            result = set_minimum_level(
                product, min_level=submitted, actor=cast(User, request.user)
            )
        except InvalidMinimumLevelError as exc:
            form.add_error("min_level", str(exc))
        except StockControlInactiveError as exc:
            form.add_error(None, str(exc))
        else:
            code = "minimum_saved" if result.changed else "minimum_unchanged"
            if htmx:
                return _render_stocks(
                    request, state, notice=_STOCK_NOTICES[code], fragment=True
                )
            return redirect(_redirect_url(state, notice=code))
    # A rejection keeps the row open with the complaint on its field. A plain
    # browser post answers 400 (AGENTS.md section 9); the fragment path
    # answers 200 so HTMX swaps the region that carries the message.
    return _render_stocks(
        request,
        state,
        open_product_id=product.pk,
        open_form=form,
        status=200 if htmx else 400,
        fragment=htmx,
    )


@login_required
@require_catalog_permission(INVENTORY_STOCKS_PERMISSION)
@require_catalog_permission(INVENTORY_CONFIGURE_CODENAME)
@require_http_methods(["GET", "HEAD", "POST"])
def configure(request: HttpRequest, product_id: UUID) -> HttpResponse:
    """Open (GET) or save (POST) one Product's Configurar expansion.

    The expansion is an endpoint rather than a query parameter of the list
    because it *is* an operation and because its own URL carries the list
    state. An HTMX request gets the results region itself - the fragment
    response of AGENTS.md section 9 - with this row as a pair, which is what
    closes any other open row; a plain browser request gets the whole page
    with the same region in it, so the screen never depends on JavaScript.
    A POST answers that same region, collapsed on success and still open on a
    rejection, and both re-check the effective permission here: hiding the
    trigger from a viewer without ``inventory.configure`` is never the
    control.
    """
    product = get_object_or_404(Product, pk=product_id)
    if request.method == "POST":
        return _save_minimum(request, product)
    state = StockListState.from_request(request)
    return _render_stocks(
        request, state, open_product_id=product.pk, fragment=_is_htmx(request)
    )
