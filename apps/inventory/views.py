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
still open with the message attached to the field on a rejection. The two
physical operations of the row arrive with ticket 03 as their own endpoints
(``inventory:entry``, ``inventory:loss``): each opens the same row pair with
the balance at the moment of opening, calls the shipped service that owns the
rule (``register_entry`` with its ``general`` origin, ``register_loss``), and
answers with the row collapsed or with the service's sentence inline. UIX-073
retired the redundant Corrección operation from the screen; historical
``correction`` movements remain readable in the ledger. Every render goes through
``_render_stocks``, so the list, the panel and the save's answer can never
disagree about what is on screen; the filters, the search and the page ride
the query string through all of them. An HTMX interaction is answered with the
bare results fragment (``_stock_results.html``) and a plain browser request
with the same region inside the shell page - one region either way, which is
what closes any other open row and refreshes the header counters in the same
answer.

The third is the individual count page, ``inventory:count`` (ticket 04). It is
deliberately not a row expansion: recounting rewrites the balance and deserves
its own page. The page reads the balance the server holds when it opens, saves
the absolute counted quantity through ``register_count`` (never an expected
quantity: the physical truth just observed is authoritative), and reports the
result against the balance the server actually had - the previous balance, the
new one and the signed difference. The operation key of its per-user,
per-product draft travels with the form, so a retry is an ``already_applied``
rather than a second movement, and a conflict is only ever the documented
BR-032 meaning. Every accepted submission ends in a redirect-after-post whose
result facts travel in a signed, user-bound and product-bound token.

The fourth is Conteo masivo, ``inventory:batch_count`` (ticket 05): the whole
catalog as one shelf walk, one count field per Product, one operation key per
submission and one transaction per submitted Product through
``register_batch_counts``. Every row is classified as applied,
already-applied, conflict or error, so a refusal never discards the rows that
applied. Uncontrolled Products are listed but disabled and are never
activated by counting; a crafted POST still reaches the service, which
classifies the refusal as that row's error. Its draft keeps the typed
quantities and the operation key across a reload.

The fifth is the control lifecycle (ticket 06): ``inventory:activate`` is its
own page, opening a control generation from a physical count and explaining
what a reactivation bridges, while ``inventory:deactivate`` is the endpoint
the shared confirmation dialog posts to from inside the Configurar expansion.
Both surfaces require ``inventory.configure`` on top of ``inventory.view``,
the service decides whether anything was frozen or opened, and an
already-active Product renders the explanatory state instead of an error.

The sixth is integrity (ticket 07). ``inventory:integrity`` runs the shipped
consistency check for one Product and answers the Configurar expansion with
exactly one named verdict - coherent, balance divergence, chain corruption or
orphaned movements - next to the stored balance and the ledger sum. It is a
diagnosis, so it requires only ``inventory.view``: it writes neither the
balance nor the ledger, only the verdict's own audit row. ``inventory:repair``
is the one endpoint that recomputes a divergent balance from the ledger; it
requires ``inventory.adjust``, is offered only for a divergence, and is
reached through the shared confirmation dialog because rewriting a balance is
deliberate. Neither incident verdict offers an action: the repair endpoint
refuses both with ``StockLedgerCorruptError``, and the screen says the Product
needs technical review rather than pretending the system can self-heal.

The seventh is the read-only ledger (ticket 08): ``inventory:movements`` is
the whole ``StockMovement`` list with its eight real kinds, the shared
product/kind/date filters and the deterministic newest-first order, and
``inventory:history`` is the same page restricted to one Product and ordered
by that Product's own ``seq``. Neither writes anything; a Sale reference is a
link only when the shared sale-access predicate says the viewer could open
that Sale, so no link ever lands on a 404.
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Callable
from dataclasses import asdict, dataclass
from typing import Any, cast
from urllib.parse import urlencode
from uuid import UUID, uuid4

from django.contrib.auth.decorators import login_required
from django.core import signing
from django.core.paginator import Page, Paginator
from django.db.models import Count, OuterRef, Q, QuerySet, Subquery
from django.db.models.functions import Lower
from django.forms import Form
from django.http import HttpRequest, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_http_methods

from apps.accounts.models import User
from apps.accounts.navigation import sidebar_groups_for
from apps.accounts.permissions import (
    get_effective_permissions,
    has_permission,
    require_catalog_permission,
)
from apps.inventory.exceptions import (
    InvalidMinimumLevelError,
    InvalidStockCountError,
    InvalidStockQuantityError,
    StockBalanceWouldGoNegativeError,
    StockControlAlreadyActiveError,
    StockControlInactiveError,
    StockLedgerCorruptError,
)
from apps.inventory.forms import (
    FILTERABLE_MOVEMENT_KINDS,
    MinimumLevelForm,
    MovementFilterForm,
    StockActivationForm,
    StockBatchCountForm,
    StockCountForm,
    StockEntryForm,
    StockLossForm,
    batch_count_field_name,
)
from apps.inventory.models import (
    CountOutcome,
    EntryOrigin,
    StockLevel,
    StockMovement,
)
from apps.inventory.presentation import (
    INVENTORY_NAV_URL_NAME,
    BatchRowResult,
    build_alert_badge,
    build_batch_count_rows,
    build_batch_row_result,
    build_movement_rows,
    build_stock_rows,
    format_units,
)
from apps.inventory.services import (
    INVENTORY_ADJUST_CODENAME,
    INVENTORY_CONFIGURE_CODENAME,
    BatchCountResult,
    ConsistencyCheckResult,
    CountResult,
    StockState,
    activate_stock_control,
    alert_count,
    check_stock_consistency,
    deactivate_stock_control,
    is_control_active,
    register_batch_counts,
    register_count,
    register_entry,
    register_loss,
    repair_stock_balance,
    set_minimum_level,
    stock_state,
    with_stock_state,
)
from apps.products.models import Product
from core.local_day import local_day_end, local_day_start

INVENTORY_STOCKS_PERMISSION = "inventory.view"
STOCK_LIST_PAGE_SIZE = 25

#: Rows per page of the movement ledger and the per-product history. The
#: same fixed size as the other administrator lists, with no page-size
#: selector: one size keeps the query-string state small and the screen
#: predictable.
MOVEMENT_LIST_PAGE_SIZE = 25

#: The panel kinds a row can open. ``configure`` is ticket 02's minimum; the
#: other two are ticket 03's physical operations. The registry below is the
#: one place that knows what each panel is made of, so adding a later
#: in-row operation (Activar control) means one entry instead of a new dict in
#: every helper and a new template branch. Conteo (ticket 04) is a page, not a
#: panel, and deliberately does not live here. Corrección was retired from the
#: screen by UIX-073: Entrada, Merma and Conteo already cover its physical
#: cases, and historical ``correction`` movements stay in the ledger.
PANEL_CONFIGURE = "configure"
PANEL_ENTRY = "entry"
PANEL_LOSS = "loss"


@dataclass(frozen=True, slots=True)
class StockPanel:
    """Everything the screen needs to render and save one row expansion.

    Attributes:
        kind: The panel identifier carried by the results context.
        url_name: The namespaced endpoint the panel's form posts to.
        permission: The catalog codename required to open and save it.
        form_class: The form that gives the fields their shape.
        field_name: The field a domain rejection is attached to.
        apply: The shipped service call this panel makes, adapted to the
            form's cleaned data. It is the only place the panel kind selects
            a service, so the registry - not a view if-cascade - owns it.
        row_label: The visible label of the row trigger.
        tooltip: The concise operational explanation shown on hover.
        notice_code: The code of the success sentence this panel announces.
        initial_field: A form field initialized from the row's stored value;
            Configurar alone starts from the current minimum.
        submit_label: The visible label of the panel's submit button.
        empty_note: What an uncontrolled row says instead of a field.
        has_control_actions: Whether the panel carries the control lifecycle
            actions. Configurar alone does: Desactivar control lives there
            behind the shared confirmation dialog (ticket 06), while the
            physical-operation panels never offer a lifecycle change.
        has_integrity_actions: Whether the panel carries the per-product
            integrity diagnosis (ticket 07). Configurar alone does: the
            verdict renders next to its minimum, and a divergence may offer
            its repair trigger to an ``inventory.adjust`` holder there.
    """

    kind: str
    url_name: str
    permission: str
    form_class: type[Form]
    field_name: str
    apply: Callable[[Product, Form, User], StockMovement] | None
    row_label: str
    tooltip: str
    notice_code: str
    initial_field: str
    submit_label: str
    empty_note: str
    has_control_actions: bool = False
    has_integrity_actions: bool = False


def _record_entry(product: Product, form: Form, actor: User) -> StockMovement:
    """Record a plain arrival through ``register_entry`` with its general origin."""
    return register_entry(
        product,
        quantity=form.cleaned_data["quantity"],
        origin=EntryOrigin.GENERAL,
        actor=actor,
        note=form.cleaned_data["note"],
    )


def _record_loss(product: Product, form: Form, actor: User) -> StockMovement:
    """Record a loss through ``register_loss`` with the negative sign it dictates."""
    return register_loss(
        product,
        quantity=form.cleaned_data["quantity"],
        actor=actor,
        note=form.cleaned_data["note"],
    )


#: The three panels a row can open. Each is a thin presentation over a shipped
#: service; the registry never carries a rule, only the pieces a panel is made
#: of.
STOCK_PANELS: dict[str, StockPanel] = {
    PANEL_CONFIGURE: StockPanel(
        kind=PANEL_CONFIGURE,
        url_name="inventory:configure",
        permission=INVENTORY_CONFIGURE_CODENAME,
        form_class=MinimumLevelForm,
        field_name="min_level",
        apply=None,
        row_label="Configurar",
        tooltip="Configurar el mínimo y el control de existencias",
        notice_code="",
        initial_field="min_level",
        submit_label="Guardar",
        empty_note="Active el control para definir un mínimo.",
        has_control_actions=True,
        has_integrity_actions=True,
    ),
    PANEL_ENTRY: StockPanel(
        kind=PANEL_ENTRY,
        url_name="inventory:entry",
        permission=INVENTORY_ADJUST_CODENAME,
        form_class=StockEntryForm,
        field_name="quantity",
        apply=_record_entry,
        row_label="Entrada",
        tooltip="Entrada: registrar unidades que ingresan al inventario",
        notice_code="entry_registered",
        initial_field="",
        submit_label="Registrar entrada",
        empty_note="Sin control activo: actívelo primero.",
    ),
    PANEL_LOSS: StockPanel(
        kind=PANEL_LOSS,
        url_name="inventory:loss",
        permission=INVENTORY_ADJUST_CODENAME,
        form_class=StockLossForm,
        field_name="quantity",
        apply=_record_loss,
        row_label="Merma",
        tooltip="Merma: registrar salida por daño, vencimiento o pérdida",
        notice_code="loss_registered",
        initial_field="",
        submit_label="Registrar merma",
        empty_note="Sin control activo: actívelo primero.",
    ),
}

#: The two panels that write a physical movement, in the row's action order.
ROW_ADJUSTMENT_PANELS: tuple[StockPanel, ...] = (
    STOCK_PANELS[PANEL_ENTRY],
    STOCK_PANELS[PANEL_LOSS],
)

#: One-shot operation messages a save carries over its redirect-after-post.
#: The sentence never travels in the URL: a signed token carries the code and
#: the two facts an adjustment message names (the resulting balance and the
#: classified state), so a hand-edited query string cannot claim an operation
#: that never happened. ``_STOCK_NOTICES`` is therefore the only source of
#: text, and the only values interpolated are a validated integer and a
#: vocabulary label.
_STOCK_NOTICES: dict[str, str] = {
    "minimum_saved": "Mínimo guardado.",
    "minimum_unchanged": "El mínimo no cambió.",
    "control_activated": "Control activado. Existencia: {balance}. Estado: {state}.",
    "control_deactivated": (
        "Control desactivado. La existencia quedó congelada y las ventas ya no "
        "la descuentan."
    ),
    "entry_registered": ("Entrada registrada. Existencia: {balance}. Estado: {state}."),
    "loss_registered": "Merma registrada. Existencia: {balance}. Estado: {state}.",
    "balance_repaired": (
        "Saldo conciliado con el libro. Existencia: {balance}. Estado: {state}."
    ),
}

#: Domain separation and lifetime of a notice token. The token is only a
#: transport for the redirect-after-post; it expires so an old URL cannot
#: announce an operation minutes later, and it is signed so only this view
#: can mint one.
_NOTICE_SALT = "inventory.stock-notice"
_NOTICE_MAX_AGE_SECONDS = 300

#: The notice codes whose sentence carries the resulting balance and state.
#: Declared explicitly rather than inferred from the template's braces, so the
#: payload contract is readable and a renamed format cannot silently change it.
_STOCK_FACT_NOTICES: frozenset[str] = frozenset(
    (
        "control_activated",
        "entry_registered",
        "loss_registered",
        "balance_repaired",
    )
)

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
    *,
    state: str,
    q: str,
    page: int | None = None,
    notice: str | None = None,
    result: str | None = None,
) -> str:
    """Build a query string for the list URL, dropping empty/default values.

    Encoded with ``urlencode`` like every sibling list: a search text carrying
    a space, an ampersand or a non-ASCII character must survive into the chip
    and page links instead of silently truncating them. ``notice`` is the
    signed one-shot token of a redirect-after-post: it is read once by the
    list and never re-emitted into a link, so it cannot outlive the operation
    that produced it. ``result`` is the batch count's session-bound handoff
    token; it is consumed by the first GET and never propagated either.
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
    if result:
        params.append(("result", result))
    return f"?{urlencode(params)}" if params else ""


def _is_htmx(request: HttpRequest) -> bool:
    """Return whether the request carries the HTMX header.

    Reads the header directly rather than ``request.htmx`` because
    django-htmx's attribute is not typed under mypy strict - the same helper
    the sales, accounts and audit views use.
    """
    return request.headers.get("HX-Request") == "true"


def _notice_for(
    code: str,
    *,
    balance: int,
    state: StockState,
    product: Product | None = None,
) -> str:
    """Compose the announced sentence of a successful stock operation.

    The balance and the state label are the facts the service just produced;
    this helper only formats them with the same unit convention the table
    uses. It is shared by the fragment answer (which has the values in hand)
    and the redirect-after-post path (which reads them back from the
    validated query string), so the two shapes cannot word the same success
    differently.
    """
    message = _STOCK_NOTICES[code].format(
        balance=format_units(balance), state=state.label
    )
    if product is not None and code in _STOCK_FACT_NOTICES:
        identity = product.name
        if product.code:
            identity = f"{identity} ({product.code})"
        message = f"{message} Producto: {identity}."
    return message


def _integrity_notice(result: ConsistencyCheckResult) -> str:
    """Compose the one-line verdict announced when its row left the page.

    Verification answers the row it diagnoses, exactly like a rejected save
    answers its expansion. When a filter or a page move means that row is no
    longer rendered, the verdict is announced instead of dropped - the
    diagnosis is never silently lost, even though the inline numbers and any
    repair trigger cannot travel in a notice.
    """
    return (
        f"Integridad: {result.verdict.label}. "
        f"Saldo guardado: {format_units(result.stored_balance)}. "
        f"Suma del libro: {format_units(result.ledger_sum)}."
    )


def _notice_token(
    code: str,
    *,
    user_id: UUID,
    balance: int | None = None,
    state: StockState | None = None,
    product: Product | None = None,
) -> str:
    """Sign the facts of a successful operation for the redirect-after-post.

    The list is a different request, so the message has to survive one
    round-trip. It travels as a signed payload bound to the acting user rather
    than as free query parameters: only this module can mint a valid token,
    and forwarding the URL to someone else cannot show them a message for an
    operation they did not perform.
    """
    payload: dict[str, Any] = {"code": code, "user": str(user_id)}
    if balance is not None and state is not None:
        payload["balance"] = balance
        payload["state"] = state.value
    if product is not None:
        payload["product_name"] = product.name
        if product.code:
            payload["product_code"] = product.code
    return signing.dumps(payload, salt=_NOTICE_SALT, compress=True)


def _notice_text(request: HttpRequest) -> str:
    """The operation message this request carries, or ``""`` for none.

    The list reads it after the redirect-after-post of a save. A missing,
    expired, tampered or unknown token renders nothing, so a hand-edited
    query string is inert. A message with placeholders is composed only from
    a non-negative integer balance and a known ``StockState`` value carried
    inside the signed payload, and only for the user who performed it.
    """
    token = request.GET.get("notice", "")
    if not token:
        return ""
    try:
        payload = signing.loads(
            token, salt=_NOTICE_SALT, max_age=_NOTICE_MAX_AGE_SECONDS
        )
    except signing.BadSignature:
        return ""
    if not isinstance(payload, dict):
        return ""
    if payload.get("user") != str(getattr(request.user, "pk", "")):
        return ""
    code = payload.get("code")
    if not isinstance(code, str):
        return ""
    template = _STOCK_NOTICES.get(code)
    if template is None:
        return ""
    if code not in _STOCK_FACT_NOTICES:
        return template
    balance = payload.get("balance")
    state_value = payload.get("state")
    if type(balance) is not int or balance < 0:
        return ""
    if not isinstance(state_value, str):
        return ""
    try:
        state = StockState(state_value)
    except ValueError:
        return ""
    product_name = payload.get("product_name")
    product_code = payload.get("product_code")
    if not isinstance(product_name, str):
        return ""
    product = Product(name=product_name, code=product_code or "")
    return _notice_for(code, balance=balance, state=state, product=product)


def _redirect_url(
    state: StockListState,
    *,
    notice: str,
    user_id: UUID,
    notice_balance: int | None = None,
    notice_state: StockState | None = None,
    notice_product: Product | None = None,
) -> str:
    """The list URL a save redirects to, carrying its signed one-shot message."""
    token = _notice_token(
        notice,
        user_id=user_id,
        balance=notice_balance,
        state=notice_state,
        product=notice_product,
    )
    return reverse("inventory:stocks") + _query_string(
        state=state.state,
        q=state.q,
        page=state.page,
        notice=token,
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


def _shell_context(
    request: HttpRequest,
    *,
    page_title: str = "Existencias",
) -> dict[str, Any]:
    """The shared Application Shell context (ADR 0006).

    The sidebar always highlights the module's one entry (``Inventario``),
    even on its secondary pages: the shell matches ``data-nav-name`` exactly,
    so a page that named its own URL would leave no item highlighted.
    """
    user = cast(User, request.user)
    return {
        "sidebar_nav": sidebar_groups_for(user),
        "active_nav": "inventory:stocks",
        "page_title": page_title,
    }


def _render_stocks(
    request: HttpRequest,
    state: StockListState,
    *,
    notice: str = "",
    open_product_id: UUID | None = None,
    open_panel: str | None = None,
    open_form: Form | None = None,
    integrity_result: ConsistencyCheckResult | None = None,
    integrity_error: str = "",
    status: int = 200,
    fragment: bool = False,
    refresh_alert_badge: bool = False,
) -> HttpResponse:
    """Render the Existencias results - the one place their context is built.

    The list itself, every expansion's GET and every answer to an expansion's
    POST come through here, so the row pair, the chip counters, the announced
    status region and the search/page state are never composed twice. What
    changes between them is only which row and panel are open, what is
    announced, and which of the two shapes the reply takes: the whole page for
    a browser, or the bare ``_stock_results.html`` fragment for an HTMX
    interaction, which is exactly what the client swaps into
    ``#stock-results``.

    Args:
        request: The request whose user and list state are being rendered.
        state: The parsed search, chip filter and page to render.
        notice: The operation message to announce, already resolved to text.
            A rejected save whose row is no longer on this page promotes its
            own complaint here instead, so no rejection is ever swallowed.
        open_product_id: The Product whose row is rendered as a pair. None
            collapses every row - the state a successful save answers with.
        open_panel: The panel kind to render for the open row (one of
            ``PANEL_CONFIGURE`` and the adjustment panels). None means no
            panel, which is the collapsed list.
        open_form: A bound form handed over by a rejected save. When None and
            the open row is controlled and its panel is operable by this
            viewer, an unbound form is built for the panel kind; an
            uncontrolled open row renders no form at all.
        integrity_result: The verdict of a verification just performed. It
            renders inside the Configurar expansion of its Product, which is
            opened even for a viewer who holds only ``inventory.view`` - the
            diagnosis is theirs to read, while the minimum form and the
            control actions remain gated on the panel's own codename.
        integrity_error: The service's refusal of a verification or a
            repair (a never-controlled Product, an incident repair), rendered
            inline in the same expansion.
        status: The HTTP status of the reply: a rejected plain post is 400,
            everything else 200.
        fragment: Answer with the bare results region (an HTMX interaction)
            instead of the full shell page.
        refresh_alert_badge: Whether this reply follows a successful write
            and must carry the shell's inventory alert badge as an
            Out-of-Band swap. The badge lives in the sidebar, which an HTMX
            in-shell interaction never re-renders, so a save would otherwise
            leave it stale until the next full page load (BUG-074). A plain
            page render already builds the sidebar with a fresh count, so the
            flag only has an effect on a fragment.

    Returns:
        The rendered page or fragment.
    """
    user = cast(User, request.user)
    # Hiding the trigger is never the control: the same effective permission
    # decides whether a panel may render, and the endpoint re-checks it.
    can_configure = has_permission(user, INVENTORY_CONFIGURE_CODENAME)
    can_adjust = has_permission(user, INVENTORY_ADJUST_CODENAME)
    panel = STOCK_PANELS.get(open_panel or "")
    can_operate_panel = panel is not None and has_permission(user, panel.permission)
    integrity_shown = integrity_result is not None or bool(integrity_error)
    can_open = can_operate_panel or (
        integrity_shown and panel is not None and panel.kind == PANEL_CONFIGURE
    )
    counts = _state_counts(state.q)
    queryset = _stock_queryset(state.q, state.state)
    paginator: Paginator[Product] = Paginator(queryset, STOCK_LIST_PAGE_SIZE)
    page_obj = paginator.get_page(state.page)
    rows = build_stock_rows(
        page_obj.object_list,
        open_product_id=open_product_id if can_open else None,
    )
    open_row = next((row for row in rows if row.is_open), None)
    # The view and the template branch on the same fact - the classified state
    # - so an open controlled row always gets its form and an uncontrolled one
    # never does. The panel registry supplies the form class and, when it
    # declares one, the stored field the form starts from.
    if (
        open_form is None
        and open_row is not None
        and open_row.state is not StockState.UNCONTROLLED
        and panel is not None
        and can_operate_panel
    ):
        initial = (
            {panel.initial_field: open_row.min_level} if panel.initial_field else None
        )
        open_form = panel.form_class(initial=initial)
    if (
        open_form is not None
        and panel is not None
        and panel.field_name in open_form.fields
    ):
        input_field = open_form.fields[panel.field_name]
        input_field.widget.attrs["x-model"] = "value"
        if (
            panel.kind == PANEL_LOSS
            and open_row is not None
            and open_row.balance is not None
        ):
            # The native ``max`` mirrors the current balance, so the input's
            # ``:invalid`` styling and the client guard agree on where the
            # valid range ends. The label stays the clean operation name
            # (UIX-080): the same balance is already visible above and the
            # red client message states the ceiling only when it is exceeded.
            input_field.widget.attrs["max"] = str(open_row.balance)
    if open_form is not None:
        for field in open_form.fields.values():
            field.widget.attrs["x-on:input"] = "fieldErrorVisible = false"
    notice_tone = "success"
    if open_row is None and open_form is not None and open_form.errors:
        # The row left this page while its form was open - a filter, a
        # pagination shift, a concurrent change - so the complaint would
        # render nowhere. Announce it instead: a rejection is never swallowed
        # just because the row that produced it moved (AGENTS.md section 9).
        notice = str(next(iter(open_form.errors.values()))[0])
        notice_tone = "error"
    if open_row is None and integrity_shown:
        # The same discipline for the diagnosis (ticket 07): a verdict or a
        # repair refusal whose row is no longer on this page is announced,
        # never silently dropped.
        if integrity_error:
            notice = integrity_error
            notice_tone = "error"
        elif integrity_result is not None:
            notice = _integrity_notice(integrity_result)
    # Only a save pays the extra aggregate, and only for the fragment shape:
    # a full page render builds the shell (and its badge) from a fresh count
    # anyway. The badge travels as an Out-of-Band swap so an in-shell save can
    # correct the sidebar it never re-renders (BUG-074).
    sidebar_alert_oob = fragment and refresh_alert_badge
    sidebar_alert = (
        build_alert_badge(alert_count(), url_name=INVENTORY_NAV_URL_NAME)
        if sidebar_alert_oob
        else None
    )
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
        "can_adjust": can_adjust,
        "count_draft_prefix": _count_draft_prefix(user),
        "can_operate_panel": can_operate_panel,
        "adjustment_panels": ROW_ADJUSTMENT_PANELS,
        "panel_config": panel if open_row is not None else None,
        "open_panel": open_panel,
        "open_form": open_form,
        "integrity_result": integrity_result,
        "integrity_error": integrity_error,
        "notice": notice,
        "notice_tone": notice_tone,
        "sidebar_alert": sidebar_alert,
        "sidebar_alert_oob": sidebar_alert_oob,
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
    full list. The ``Acciones`` column holds the row actions whose operation
    exists (Entrada and Merma plus the Conteo page link under
    ``inventory.adjust``; Configurar under ``inventory.configure``) and nothing
    else: a control is rendered only for the viewers whose permission can
    complete it, and the physical operations only on a row whose control is
    active. Corrección was retired by UIX-073; the movement kind remains
    display-only for historical rows.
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
    user = cast(User, request.user)
    form = MinimumLevelForm(request.POST)
    if form.is_valid():
        submitted = form.cleaned_data["min_level"]
        try:
            result = set_minimum_level(product, min_level=submitted, actor=user)
        except InvalidMinimumLevelError as exc:
            form.add_error("min_level", str(exc))
        except StockControlInactiveError as exc:
            form.add_error(None, str(exc))
        else:
            code = "minimum_saved" if result.changed else "minimum_unchanged"
            if htmx:
                return _render_stocks(
                    request,
                    state,
                    notice=_STOCK_NOTICES[code],
                    fragment=True,
                    refresh_alert_badge=True,
                )
            return redirect(_redirect_url(state, notice=code, user_id=user.pk))
    # A rejection keeps the row open with the complaint on its field. A plain
    # browser post answers 400 (AGENTS.md section 9); the fragment path
    # answers 200 so HTMX swaps the region that carries the message.
    return _render_stocks(
        request,
        state,
        open_product_id=product.pk,
        open_panel=PANEL_CONFIGURE,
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
        request,
        state,
        open_product_id=product.pk,
        open_panel=PANEL_CONFIGURE,
        fragment=_is_htmx(request),
    )


# ---------------------------------------------------------------------------
# Control lifecycle: Activar control and Desactivar control (ticket 06)
# ---------------------------------------------------------------------------


def _render_activation(
    request: HttpRequest,
    product: Product,
    state: StockListState,
    *,
    form: StockActivationForm | None = None,
    status: int = 200,
) -> HttpResponse:
    """Render the Activar control page - the one place its context is built.

    The page explains the new generation *before* the field: the count typed
    there is the physical truth the balance starts from, and a reactivation
    bridges the frozen balance through the ``initial`` movement while the
    previous history stays untouched. The frozen balance and the preserved
    minimum are read here, once, and only for a Product whose control is
    currently inactive - an already-active Product renders the explanatory
    state and no form rather than a page whose field could only be refused.

    The control decision is the shipped read seam (``is_control_active``), so
    the page never re-derives it from the balance row's flag.
    """
    is_controlled = is_control_active(product)
    level = StockLevel.objects.filter(product=product).first()
    frozen_balance: int | None = None
    kept_minimum: int | None = None
    if not is_controlled and level is not None:
        # A frozen row is a previous generation: its balance is bridged and
        # its configuration is kept, which is exactly what the page states.
        # The minimum is shown even when it is 0: it is configuration the
        # business may have chosen, not an absent value to hide.
        frozen_balance = level.quantity
        kept_minimum = level.min_level
    if form is None and not is_controlled:
        form = StockActivationForm()
    list_query = _query_string(state=state.state, q=state.q, page=state.page)
    context: dict[str, Any] = {
        **_shell_context(request),
        "page_title": "Activar control",
        "product": product,
        "is_controlled": is_controlled,
        "frozen_balance": frozen_balance,
        "kept_minimum": kept_minimum,
        "form": form,
        "list_query": list_query,
        "return_url": reverse("inventory:stocks") + list_query,
    }
    return render(request, "inventory/activate.html", context, status=status)


def _save_activation(
    request: HttpRequest, product: Product, state: StockListState
) -> HttpResponse:
    """Open a control generation and answer redirect or page.

    The service is the authority: it validates the count, locks the balance
    row, bridges the frozen balance through the ``initial`` movement and
    emits its audit row in the same transaction. This function only
    translates the outcome into the two shapes the page can take: a redirect
    to Existencias carrying the resulting balance and state, or the page still
    open with the refusal attached to the field it belongs to. A Product that
    became active while the page was open (a lost race or a stale tab) answers
    with the already-active explanation, never with a form complaint or an
    error page: the control state is consulted before the submitted values.
    """
    user = cast(User, request.user)
    # The control state is judged before the form: a stale page whose Product
    # was activated meanwhile (a lost race) has no generation left to open, so
    # even a malformed duplicate submission answers with the explanatory state
    # - never with a 400 for a field the page no longer offers.
    if is_control_active(product):
        return _render_activation(request, product, state)
    form = StockActivationForm(request.POST)
    if form.is_valid():
        try:
            level = activate_stock_control(
                product,
                count=form.cleaned_data["count"],
                min_level=form.cleaned_data["min_level"],
                actor=user,
            )
        except InvalidStockCountError as exc:
            form.add_error("count", str(exc))
        except InvalidMinimumLevelError as exc:
            form.add_error("min_level", str(exc))
        except StockControlAlreadyActiveError:
            # The page was stale: another activation (or a second submit)
            # landed first. The state is explained, never surfaced as a 500.
            return _render_activation(request, product, state)
        else:
            resulting_state = stock_state(
                level.quantity, level.min_level, is_control_active=level.is_active
            )
            return redirect(
                _redirect_url(
                    state,
                    notice="control_activated",
                    user_id=user.pk,
                    notice_balance=level.quantity,
                    notice_state=resulting_state,
                    notice_product=product,
                )
            )
    # A refusal renders the page in place; 400 tells the truth about the
    # submission (AGENTS.md section 9) without losing the form the user fixes.
    return _render_activation(request, product, state, form=form, status=400)


@login_required
@require_catalog_permission(INVENTORY_STOCKS_PERMISSION)
@require_catalog_permission(INVENTORY_CONFIGURE_CODENAME)
@require_http_methods(["GET", "HEAD", "POST"])
def activate(request: HttpRequest, product_id: UUID) -> HttpResponse:
    """Open (GET) or submit (POST) the Activar control page of one Product.

    The page is reached from an uncontrolled row and requires
    ``inventory.configure`` - and, like the sibling inventory screens,
    ``inventory.view`` as well, because it reads the Product's frozen balance
    and its exit returns to Existencias. Opening it for a Product whose
    control is already active renders the explanation with no form; a POST
    that races another activation resolves to that same explanation.
    """
    product = get_object_or_404(Product, pk=product_id)
    state = StockListState.from_request(request)
    if request.method == "POST":
        return _save_activation(request, product, state)
    return _render_activation(request, product, state)


@login_required
@require_catalog_permission(INVENTORY_STOCKS_PERMISSION)
@require_catalog_permission(INVENTORY_CONFIGURE_CODENAME)
@require_http_methods(["POST"])
def deactivate(request: HttpRequest, product_id: UUID) -> HttpResponse:
    """Freeze one Product's stock control (POST only).

    The operation lives inside the Configurar expansion, behind the shared
    confirmation dialog, and this endpoint is what that dialog posts to. The
    shipped service is the authority: it locks the balance row, freezes the
    balance without deleting the row, its history or its minimum, and emits
    ``STOCK_CONTROL_DEACTIVATED`` in the same transaction - and a repeated
    submit is an idempotent no-op that writes no second audit row. The answer
    is the results region collapsed (an HTMX interaction swaps it in place),
    or the redirect-after-post path a plain browser post takes.
    """
    product = get_object_or_404(Product, pk=product_id)
    state = StockListState.from_request(request)
    user = cast(User, request.user)
    deactivate_stock_control(product, actor=user)
    notice = "control_deactivated"
    if _is_htmx(request):
        return _render_stocks(
            request,
            state,
            notice=_STOCK_NOTICES[notice],
            fragment=True,
            refresh_alert_badge=True,
        )
    return redirect(_redirect_url(state, notice=notice, user_id=user.pk))


def _adjustment_outcome(
    panel: StockPanel, product: Product, movement: StockMovement
) -> tuple[str, int, StockState]:
    """Return the notice code, resulting balance and state of a saved movement.

    The balance is the movement's own ``balance_after`` (what this operation
    produced, not a later concurrent read), while the state is classified by
    the one ``stock_state`` predicate from the balance row's current minimum
    and control flag.
    """
    level = StockLevel.objects.get(product=product)
    state = stock_state(
        movement.balance_after,
        level.min_level,
        is_control_active=level.is_active,
    )
    return panel.notice_code, movement.balance_after, state


def _save_adjustment(
    request: HttpRequest, product: Product, panel: StockPanel
) -> HttpResponse:
    """Apply one Entrada or Merma and answer the results region.

    The same two-shape contract as the minimum's save: a valid submission
    collapses the row with the service's new balance, state and last movement
    announced, while a rejection keeps the row open with the service's own
    sentence attached to the field it belongs to. The state and balance in the
    message are the operation's result, never a value the template derives.
    """
    state = StockListState.from_request(request)
    htmx = _is_htmx(request)
    user = cast(User, request.user)
    form = panel.form_class(request.POST)
    if form.is_valid():
        # Only the two remaining physical operations reach this function;
        # Configurar keeps its own save (``_save_minimum``), whose result is
        # not a movement.
        assert panel.apply is not None
        try:
            movement = panel.apply(product, form, user)
        except (
            InvalidStockQuantityError,
            StockBalanceWouldGoNegativeError,
        ) as exc:
            form.add_error(panel.field_name, str(exc))
        except StockControlInactiveError as exc:
            form.add_error(None, str(exc))
        else:
            code, balance, resulting_state = _adjustment_outcome(
                panel, product, movement
            )
            if htmx:
                return _render_stocks(
                    request,
                    state,
                    notice=_notice_for(
                        code,
                        balance=balance,
                        state=resulting_state,
                        product=product,
                    ),
                    fragment=True,
                    refresh_alert_badge=True,
                )
            return redirect(
                _redirect_url(
                    state,
                    notice=code,
                    user_id=user.pk,
                    notice_balance=balance,
                    notice_state=resulting_state,
                    notice_product=product,
                )
            )
    # A rejection keeps the row open with the complaint on its field. A plain
    # browser post answers 400 (AGENTS.md section 9); the fragment path
    # answers 200 so HTMX swaps the region that carries the message.
    return _render_stocks(
        request,
        state,
        open_product_id=product.pk,
        open_panel=panel.kind,
        open_form=form,
        status=200 if htmx else 400,
        fragment=htmx,
    )


def _open_adjustment(
    request: HttpRequest, product: Product, panel: StockPanel
) -> HttpResponse:
    """Open (GET) or save (POST) one adjustment panel on one Product."""
    if request.method == "POST":
        return _save_adjustment(request, product, panel)
    state = StockListState.from_request(request)
    return _render_stocks(
        request,
        state,
        open_product_id=product.pk,
        open_panel=panel.kind,
        fragment=_is_htmx(request),
    )


@login_required
@require_catalog_permission(INVENTORY_STOCKS_PERMISSION)
@require_catalog_permission(INVENTORY_ADJUST_CODENAME)
@require_http_methods(["GET", "HEAD", "POST"])
def entry(request: HttpRequest, product_id: UUID) -> HttpResponse:
    """Open or save the Entrada panel of one Product (FR-039).

    An entry is a plain arrival (``origin="general"``) and accepts an
    optional note; the sale-linked origin has no screen in v1. Both the
    trigger and this endpoint require ``inventory.adjust`` - hiding a control
    is never the authorization.
    """
    return _open_adjustment(
        request, get_object_or_404(Product, pk=product_id), STOCK_PANELS[PANEL_ENTRY]
    )


@login_required
@require_catalog_permission(INVENTORY_STOCKS_PERMISSION)
@require_catalog_permission(INVENTORY_ADJUST_CODENAME)
@require_http_methods(["GET", "HEAD", "POST"])
def loss(request: HttpRequest, product_id: UUID) -> HttpResponse:
    """Open or save the Merma panel of one Product (FR-039).

    The service dictates the negative sign of the movement; the form only
    asks how many units physically left.
    """
    return _open_adjustment(
        request, get_object_or_404(Product, pk=product_id), STOCK_PANELS[PANEL_LOSS]
    )


# ---------------------------------------------------------------------------
# Conteo individual (ticket 04)
# ---------------------------------------------------------------------------

#: Prefix of the per-user, per-count draft key in ``sessionStorage``. The
#: screen composes the whole key so the user and scope isolation is decided
#: here, in one place, rather than by every script that touches the draft.
COUNT_DRAFT_PREFIX = "inventory.count.draft"

#: Salt and lifetime of the signed count-result transport. A distinct salt
#: from the list's stock notices, so neither token can ever stand in for the
#: other even if one is pasted into the other surface's URL.
_COUNT_RESULT_SALT = "inventory.count-result"
_COUNT_RESULT_MAX_AGE_SECONDS = 300

#: The outcomes a redirect may carry as a definitive answer. ``error`` is not
#: among them: the individual service raises for a refusal and the page
#: renders it in place, so only these three ever travel.
_COUNT_RESULT_OUTCOMES: frozenset[str] = frozenset(
    (
        CountOutcome.APPLIED.value,
        CountOutcome.ALREADY_APPLIED.value,
        CountOutcome.CONFLICT.value,
    )
)


@dataclass(frozen=True, slots=True)
class CountPageResult:
    """A classified count outcome, as the page renders it.

    Attributes:
        outcome: The BR-032 category this count came back as (``applied``,
            ``already_applied`` or ``conflict``).
        count: The submitted physical count, in whole units.
        previous: The balance the server held before the count was applied,
            or None for a conflict, which wrote nothing.
        difference: The signed change the count applied, or None for a
            conflict.
        message: The service's own conflict explanation; empty on the two
            applied outcomes.
        operation_id: The operation key this submission carried. A conflict
            page keeps it in its hidden field so a retry is still the same
            operation, and a definitive page uses it to clear only the draft
            that operation actually resolved.
    """

    outcome: CountOutcome
    count: int
    previous: int | None = None
    difference: int | None = None
    message: str = ""
    operation_id: str = ""

    @property
    def is_definitive(self) -> bool:
        """Whether this outcome resolves the submitted count row.

        ``applied`` and ``already_applied`` are the definitive answers; a
        ``conflict`` is unresolved and keeps the draft and its key.
        """
        return self.outcome in (
            CountOutcome.APPLIED,
            CountOutcome.ALREADY_APPLIED,
        )


def _count_draft_prefix(user: User) -> str:
    """The sessionStorage key prefix of one user's individual count drafts.

    The Existencias screen needs the same prefix to mark the rows whose
    browser carries an unsent count, so the scope is composed here once - a
    second literal in the list or its script could silently drift from the
    key the count page writes.
    """
    return f"{COUNT_DRAFT_PREFIX}.{user.pk}.individual:"


def _count_draft_key(user: User, product: Product) -> str:
    """The sessionStorage key of one user's draft for one Product's count."""
    return f"{_count_draft_prefix(user)}{product.pk}"


def _count_page_result(
    result: CountResult, *, operation_id: UUID | None
) -> CountPageResult:
    """Translate the service's classified result into the page's facts.

    The previous balance is the ledger row's own arithmetic
    (``balance_after - delta``): the count sets the balance to the counted
    quantity, so this recovers what the server really held before the row was
    written, even when the page that was open displayed an older number. It is
    derivation from the stored movement, never a second read that could race
    the write.
    """
    key = str(operation_id) if operation_id is not None else ""
    if result.outcome == CountOutcome.CONFLICT:
        return CountPageResult(
            outcome=result.outcome,
            count=result.count,
            message=result.message,
            operation_id=key,
        )
    movement = result.movement
    assert movement is not None, "an applied count always carries its movement"
    return CountPageResult(
        outcome=result.outcome,
        count=result.count,
        previous=movement.balance_after - movement.delta,
        difference=movement.delta,
        operation_id=key,
    )


def _count_result_token(
    result: CountPageResult, *, user_id: UUID, product: Product
) -> str:
    """Sign a definitive count result for the redirect-after-post.

    The result page is a different request, so the facts have to survive one
    round-trip. They travel in a signed payload bound to the acting user and
    to the Product: only this module can mint one, and a forwarded URL cannot
    show one user a result for another user's count or for another Product.
    """
    payload: dict[str, Any] = {
        "outcome": result.outcome.value,
        "count": result.count,
        "user": str(user_id),
        "product": str(product.pk),
        "operation_id": result.operation_id,
    }
    if result.outcome == CountOutcome.CONFLICT:
        payload["message"] = result.message
    else:
        payload["previous"] = result.previous
        payload["difference"] = result.difference
    return signing.dumps(payload, salt=_COUNT_RESULT_SALT, compress=True)


def _count_result_from_request(
    request: HttpRequest, product: Product
) -> CountPageResult | None:
    """The definitive count result this request carries, or None.

    A missing, expired, tampered or unknown token renders no result; so does
    one minted for another user or another Product. The payload's arithmetic
    is checked too (``previous + difference == count``), so even a token this
    module once minted cannot describe an impossible balance.
    """
    token = request.GET.get("notice", "")
    if not token:
        return None
    try:
        payload = signing.loads(
            token, salt=_COUNT_RESULT_SALT, max_age=_COUNT_RESULT_MAX_AGE_SECONDS
        )
    except signing.BadSignature:
        return None
    if not isinstance(payload, dict):
        return None
    if payload.get("user") != str(getattr(request.user, "pk", "")):
        return None
    if payload.get("product") != str(product.pk):
        return None
    raw_outcome = payload.get("outcome")
    if not isinstance(raw_outcome, str) or raw_outcome not in _COUNT_RESULT_OUTCOMES:
        return None
    outcome = CountOutcome(raw_outcome)
    count = payload.get("count")
    if type(count) is not int or count < 0:
        return None
    operation_id = payload.get("operation_id")
    if not isinstance(operation_id, str):
        return None
    if outcome == CountOutcome.CONFLICT:
        message = payload.get("message")
        if not isinstance(message, str):
            return None
        return CountPageResult(
            outcome=outcome,
            count=count,
            message=message,
            operation_id=operation_id,
        )
    previous = payload.get("previous")
    difference = payload.get("difference")
    if type(previous) is not int or previous < 0:
        return None
    if type(difference) is not int or previous + difference != count:
        return None
    return CountPageResult(
        outcome=outcome,
        count=count,
        previous=previous,
        difference=difference,
        operation_id=operation_id,
    )


def _count_redirect_url(
    product: Product,
    state: StockListState,
    result: CountPageResult,
    *,
    user_id: UUID,
) -> str:
    """The count page a save redirects to, carrying its signed one-shot result."""
    token = _count_result_token(result, user_id=user_id, product=product)
    return reverse("inventory:count", args=[product.pk]) + _query_string(
        state=state.state, q=state.q, page=state.page, notice=token
    )


def _render_count(
    request: HttpRequest,
    product: Product,
    state: StockListState,
    *,
    form: StockCountForm | None = None,
    result: CountPageResult | None = None,
    status: int = 200,
) -> HttpResponse:
    """Render the count page - the one place its context is built.

    ``form`` is None for a fresh opening and a bound form after a refusal;
    ``result`` is the definitive outcome a redirect carried. A conflict page
    re-opens the form with the submitted count and the operation key so the
    Administrator can inspect what was sent, and a definitive result page
    offers no form at all - the row is resolved. An uncontrolled Product
    never gets a field: no movement may be written without active control, and
    the page says so instead.
    """
    user = cast(User, request.user)
    # The control decision is the service's read seam (one definition for
    # every surface), not a second comparison of the flag here.
    is_controlled = is_control_active(product)
    level = (
        StockLevel.objects.filter(product=product).first() if is_controlled else None
    )
    system_balance: int | None = level.quantity if level is not None else None
    min_level: int | None = level.min_level if level is not None else None
    current_state = stock_state(
        system_balance, min_level, is_control_active=is_controlled
    )
    conflict = result is not None and result.outcome == CountOutcome.CONFLICT
    if result is not None and conflict:
        form = StockCountForm(
            initial={"count": result.count, "operation_id": result.operation_id}
        )
    elif result is None and form is None and is_controlled:
        # Every rendered form carries a key, so even a JavaScript-free
        # double submission replays the same operation instead of appending a
        # second movement. The draft, when JavaScript runs, adopts this key.
        form = StockCountForm(initial={"operation_id": uuid4()})
    show_form = is_controlled and (result is None or not result.is_definitive)
    context: dict[str, Any] = {
        **_shell_context(request),
        "page_title": "Conteo",
        "product": product,
        "system_balance": system_balance,
        "min_level": min_level,
        "current_state": current_state,
        "current_state_label": current_state.label,
        "is_controlled": is_controlled,
        "form": form,
        "show_form": show_form,
        "count_result": result,
        # A POST answer or a carried result is not a restored draft: the
        # "sin enviar" notice belongs to a page opened fresh from storage.
        "count_submitted": request.method == "POST" or result is not None,
        "draft_key": _count_draft_key(user, product),
        "list_query": _query_string(state=state.state, q=state.q, page=state.page),
        "return_url": reverse("inventory:stocks")
        + _query_string(state=state.state, q=state.q, page=state.page),
    }
    return render(request, "inventory/count.html", context, status=status)


def _save_count(
    request: HttpRequest, product: Product, state: StockListState
) -> HttpResponse:
    """Apply one count through the service and answer page or redirect.

    The service is the authority: it validates the count, refuses a frozen
    balance, classifies a replay as ``already_applied`` and a changed-content
    reuse of the same key as a ``conflict``. This function only translates
    that outcome into the two shapes a page can take: a redirect to the
    result, or the page still open with the refusal inline. Every accepted
    outcome redirects, so the result survives a refresh at a stable URL.
    """
    user = cast(User, request.user)
    form = StockCountForm(request.POST)
    if form.is_valid():
        count_value = form.cleaned_data["count"]
        note = form.cleaned_data["note"]
        operation_id = form.cleaned_data["operation_id"]
        try:
            result = register_count(
                product,
                count=count_value,
                actor=user,
                note=note,
                operation_id=operation_id,
            )
        except InvalidStockCountError as exc:
            form.add_error("count", str(exc))
        except StockControlInactiveError as exc:
            form.add_error(None, str(exc))
        else:
            page_result = _count_page_result(result, operation_id=operation_id)
            return redirect(
                _count_redirect_url(product, state, page_result, user_id=user.pk)
            )
    # A refusal renders the page in place; 400 tells the truth about the
    # submission (AGENTS.md section 9) without losing the form the user fixes.
    return _render_count(request, product, state, form=form, status=400)


@login_required
@require_catalog_permission(INVENTORY_STOCKS_PERMISSION)
@require_catalog_permission(INVENTORY_ADJUST_CODENAME)
@require_http_methods(["GET", "HEAD", "POST"])
def count(request: HttpRequest, product_id: UUID) -> HttpResponse:
    """Open (GET) or save (POST) the individual count of one Product (FR-036).

    The page reads the system balance when it opens and never carries an
    expected quantity: the count is authoritative at registration, so a
    balance that moved while the Administrator was typing cannot block a
    physical truth just observed. The operation key of the per-user draft
    rides the POST, which is what makes a retry idempotent. Payload and save
    require ``inventory.adjust``, and - like the row-expansion endpoints - the
    page also requires ``inventory.view`` because it reads the Product's
    balance and sends the viewer back to the Existencias list; hiding the row
    action is never the authorization.
    """
    product = get_object_or_404(Product, pk=product_id)
    state = StockListState.from_request(request)
    if request.method == "POST":
        return _save_count(request, product, state)
    return _render_count(
        request,
        product,
        state,
        result=_count_result_from_request(request, product),
    )


# ---------------------------------------------------------------------------
# Conteo masivo (ticket 05)
# ---------------------------------------------------------------------------

#: Session bucket for the one-shot result handoff of a batch count. The
#: redirect URL carries only a token; the per-row payload never rides the URL
#: because a shelf walk can report hundreds of Products.
_BATCH_RESULT_SESSION_KEY = "inventory.batch_count.results"


def _batch_count_queryset() -> QuerySet[Product]:
    """The whole catalog, classified and ordered for the shelf walk.

    One query: the state annotation joins each Product's balance row and the
    ``select_related`` carries that row, so the page reads every existence
    without a query per row. Ordering is alphabetical by name with the
    primary key as tiebreak, which is the stable order a physical walk needs;
    the screen offers no filters because it must list every Product.
    """
    return (
        with_stock_state(Product.objects.all())
        .select_related("stock_level")
        .order_by(Lower("name"), "pk")
    )


def _batch_result_payload(batch: BatchCountResult) -> list[dict[str, Any]]:
    """Serialize the classified rows the redirect's GET will render once.

    Only the facts the Resultado column and the conflict/error prefill need
    travel: the Product, the submitted count, the outcome and its sentence.
    The service's movement objects stay in the request that wrote them.
    """
    rows: list[dict[str, Any]] = []
    for result in batch.rows:
        rendered = build_batch_row_result(result)
        rows.append(
            {
                "product": str(result.product.pk),
                "count": rendered.count,
                "outcome": rendered.outcome.value,
                "message": rendered.message,
                "full_message": rendered.full_message,
            }
        )
    return rows


def _store_batch_result(request: HttpRequest, batch: BatchCountResult) -> str:
    """Stash the batch's per-row answer in the session and return its token.

    The token is the only fact in the redirect URL. Keeping pending answers in
    a token-keyed bucket lets concurrent tabs finish their own shelf walk; the
    first GET for a token consumes it, so a browser refresh renders a clean
    shelf walk instead of replaying the operation.
    """
    token = uuid4().hex
    bucket = request.session.get(_BATCH_RESULT_SESSION_KEY)
    if not isinstance(bucket, dict):
        bucket = {}
    bucket[token] = _batch_result_payload(batch)
    request.session[_BATCH_RESULT_SESSION_KEY] = bucket
    return token


def _load_batch_result(
    request: HttpRequest,
) -> dict[UUID, BatchRowResult] | None:
    """Consume the one-shot result the redirect token names, or return None.

    A missing, stale or foreign token renders the clean shelf walk: the
    payload lives in this user's session, never in the URL, and it is removed
    on the first GET. The stored values are re-validated so a hand-edited
    outcome can never reach the template.
    """
    token = request.GET.get("result", "")
    if not token:
        return None
    bucket = request.session.get(_BATCH_RESULT_SESSION_KEY)
    if not isinstance(bucket, dict):
        return None
    raw_rows = bucket.pop(token, None)
    if bucket:
        request.session[_BATCH_RESULT_SESSION_KEY] = bucket
    else:
        request.session.pop(_BATCH_RESULT_SESSION_KEY, None)
    if not isinstance(raw_rows, list):
        return None
    results: dict[UUID, BatchRowResult] = {}
    for item in raw_rows:
        if not isinstance(item, dict):
            continue
        raw_count = item.get("count")
        message = item.get("message")
        full_message = item.get("full_message", message)
        if (
            type(raw_count) is not int
            or not isinstance(message, str)
            or not isinstance(full_message, str)
        ):
            continue
        try:
            product_id = UUID(str(item["product"]))
            outcome = CountOutcome(str(item["outcome"]))
        except (KeyError, ValueError):
            continue
        results[product_id] = BatchRowResult(
            outcome=outcome,
            label=outcome.label,
            count=raw_count,
            message=message,
            full_message=full_message,
        )
    return results or None


def _render_batch_count(
    request: HttpRequest,
    state: StockListState,
    *,
    form: StockBatchCountForm | None = None,
    results: dict[UUID, BatchRowResult] | None = None,
    status: int = 200,
) -> HttpResponse:
    """Render the Conteo masivo page - the one place its context is built.

    A plain GET mints the operation key its form carries. A successful POST
    never renders from the POST: it redirects to this same page with a
    session-bound result token, which this function consumes once so the
    result table and the summary appear over a clean GET. The rows always come
    from one classified read of the catalog; the template never compares a
    quantity against a minimum nor decides whether a row is countable.

    Args:
        request: The request being answered.
        state: The Existencias list state both exits preserve.
        form: A bound form for a shape refusal; None for a GET.
        results: The classified rows carried by the redirect, or None for a
            clean shelf walk. Applied rows leave their field empty and
            editable again; conflicts and errors keep the submitted value for
            correction.
        status: The response status, 400 only for a shape refusal.
    """
    products = list(_batch_count_queryset())
    if form is None:
        initial: dict[str, Any] = {"operation_id": uuid4()}
        if results:
            for product_id, row in results.items():
                if row.outcome in (CountOutcome.CONFLICT, CountOutcome.ERROR):
                    initial[batch_count_field_name(product_id)] = row.count
        form = StockBatchCountForm(products=products, initial=initial)
    rows = build_batch_count_rows(products, form=form, results=results)
    # The summary counts the rows this screen actually renders: a crafted
    # duplicate collapses into its Product's one field, while the service
    # still classified every submitted row as a conflict. Counting the raw
    # rows here would make the summary disagree with the table below it.
    batch_counts = (
        {
            "applied": sum(
                1
                for result in results.values()
                if result.outcome == CountOutcome.APPLIED
            ),
            "already_applied": sum(
                1
                for result in results.values()
                if result.outcome == CountOutcome.ALREADY_APPLIED
            ),
            "conflicts": sum(
                1
                for result in results.values()
                if result.outcome == CountOutcome.CONFLICT
            ),
            "errors": sum(
                1 for result in results.values() if result.outcome == CountOutcome.ERROR
            ),
        }
        if results is not None
        else None
    )
    list_query = _query_string(state=state.state, q=state.q, page=state.page)
    context: dict[str, Any] = {
        **_shell_context(request),
        "page_title": "Conteo masivo",
        "rows": rows,
        "form": form,
        "batch_counts": batch_counts,
        "return_url": reverse("inventory:stocks") + list_query,
        "form_action": reverse("inventory:batch_count") + list_query,
    }
    return render(request, "inventory/batch_count.html", context, status=status)


@login_required
@require_catalog_permission(INVENTORY_STOCKS_PERMISSION)
@require_catalog_permission(INVENTORY_ADJUST_CODENAME)
@require_http_methods(["GET", "HEAD", "POST"])
def batch_count(request: HttpRequest) -> HttpResponse:
    """The Conteo masivo page: one shelf walk over every Product (FR-039).

    Every Product is listed, but only a Product with active control accepts
    a count: an uncontrolled row renders disabled with the activate-first
    explanation, and a crafted POST still reaches ``register_batch_counts``,
    which refuses it as that row's ``error`` instead of creating a balance or
    opening a generation. One submission carries one operation key; each
    submitted Product runs in its own transaction and comes back classified
    as ``applied``, ``already_applied``, ``conflict`` or ``error``, so one
    refusal never discards the rows that applied. Only the fields with a
    typed quantity are submitted, so an untouched Product keeps its balance
    unchanged. A successful POST redirects after the write (PRG): refreshing
    the result page is a clean GET with no browser resubmission warning. The
    page also requires ``inventory.view`` because it reads every balance and
    both of its exits return to Existencias.
    """
    state = StockListState.from_request(request)
    if request.method == "POST":
        products = list(_batch_count_queryset())
        form = StockBatchCountForm(request.POST, products=products)
        if form.is_valid():
            batch = register_batch_counts(
                form.counts,
                actor=cast(User, request.user),
                operation_id=form.cleaned_data["operation_id"],
            )
            token = _store_batch_result(request, batch)
            return redirect(
                reverse("inventory:batch_count")
                + _query_string(
                    state=state.state,
                    q=state.q,
                    page=state.page,
                    result=token,
                )
            )
        # A shape error or an empty submission applied nothing: 400 tells the
        # truth, and the page keeps the typed values for the Administrator to
        # fix. Per-product refusals arrive on the redirected GET, classified in
        # the Resultado column, never as a batch-wide failure.
        return _render_batch_count(request, state, form=form, status=400)
    results = _load_batch_result(request) if request.method == "GET" else None
    return _render_batch_count(request, state, results=results)


# ---------------------------------------------------------------------------
# Integridad: verificación y reparación (ticket 07)
# ---------------------------------------------------------------------------


def _render_integrity(
    request: HttpRequest,
    product: Product,
    state: StockListState,
    *,
    result: ConsistencyCheckResult | None = None,
    error: str = "",
) -> HttpResponse:
    """Render one integrity verdict (or refusal) inside the Configurar expansion.

    The verdict is not a page of its own: it belongs to the row it diagnoses,
    so it re-renders the results region with that row open and every other
    row collapsed. The expansion is opened even for a viewer holding only
    ``inventory.view`` - verification is a diagnosis - while the template
    keeps the minimum form and the control actions behind their own codename.
    An HTMX request gets the bare region, a plain browser request the whole
    page with the same region in it; a refusal answers 400 only on the plain
    path, where the status describes the submission without hiding the
    sentence the service produced.
    """
    htmx = _is_htmx(request)
    return _render_stocks(
        request,
        state,
        open_product_id=product.pk,
        open_panel=PANEL_CONFIGURE,
        integrity_result=result,
        integrity_error=error,
        status=200 if htmx or not error else 400,
        fragment=htmx,
    )


@login_required
@require_catalog_permission(INVENTORY_STOCKS_PERMISSION)
@require_http_methods(["POST"])
def integrity(request: HttpRequest, product_id: UUID) -> HttpResponse:
    """Classify one Product's balance against its ledger, inline (ticket 07).

    The shipped ``check_stock_consistency`` is the authority on the four
    verdicts: coherent, balance divergence, chain corruption and orphaned
    movements. It writes its ``STOCK_INTEGRITY_CHECKED`` row in the same
    transaction as the diagnosis and changes neither the balance nor the
    ledger - writing a verdict is not an adjustment. The endpoint requires
    only ``inventory.view`` because reading the verdict is a catalogued
    capability, not a write; the row that opens it is gated by the panel's own
    codename (``inventory.configure``), so a view-only holder reaches the
    diagnosis by URL and reads exactly the same answer. No bulk or global
    check exists: one Product per request, one verdict per Product.
    """
    product = get_object_or_404(Product, pk=product_id)
    state = StockListState.from_request(request)
    user = cast(User, request.user)
    try:
        result = check_stock_consistency(product, actor=user)
    except StockControlInactiveError as exc:
        return _render_integrity(request, product, state, error=str(exc))
    return _render_integrity(request, product, state, result=result)


@login_required
@require_catalog_permission(INVENTORY_STOCKS_PERMISSION)
@require_catalog_permission(INVENTORY_ADJUST_CODENAME)
@require_http_methods(["POST"])
def repair(request: HttpRequest, product_id: UUID) -> HttpResponse:
    """Recompute one divergent balance from its ledger, explicitly (ticket 07).

    The shipped ``repair_stock_balance`` is the only path that may rewrite a
    balance without appending a movement, and it re-judges the ledger itself:
    a chain corruption or orphaned movements refuses with
    ``StockLedgerCorruptError`` and leaves balance, ledger and audit trail
    untouched. The screen therefore offers this trigger only for a divergence
    and only to an ``inventory.adjust`` holder, behind the shared confirmation
    dialog; the endpoint enforces the same permission rather than trusting the
    trigger's absence. A successful repair answers the collapsed row - which
    re-reads the stored balance and classifies its state - with the resulting
    balance announced; a plain browser post takes the redirect-after-post path
    with the same signed notice.
    """
    product = get_object_or_404(Product, pk=product_id)
    state = StockListState.from_request(request)
    user = cast(User, request.user)
    htmx = _is_htmx(request)
    try:
        level = repair_stock_balance(product, actor=user)
    except (StockLedgerCorruptError, StockControlInactiveError) as exc:
        return _render_integrity(request, product, state, error=str(exc))
    resulting_state = stock_state(
        level.quantity,
        level.min_level,
        is_control_active=level.is_active,
    )
    if htmx:
        return _render_stocks(
            request,
            state,
            notice=_notice_for(
                "balance_repaired",
                balance=level.quantity,
                state=resulting_state,
                product=product,
            ),
            fragment=True,
            refresh_alert_badge=True,
        )
    return redirect(
        _redirect_url(
            state,
            notice="balance_repaired",
            user_id=user.pk,
            notice_balance=level.quantity,
            notice_state=resulting_state,
            notice_product=product,
        )
    )


# ---------------------------------------------------------------------------
# Movimientos and per-product history (ticket 08)
# ---------------------------------------------------------------------------

#: The accepted ``kind`` values in the query string: the kinds the selector
#: still offers. Corrección was retired by UIX-073, so a legacy
#: ``?kind=correction`` degrades to the unfiltered list instead of failing;
#: historical correction rows stay visible under "Todos".
_MOVEMENT_KIND_VALUES: frozenset[str] = frozenset(FILTERABLE_MOVEMENT_KINDS)


def _movement_default_range() -> tuple[dt.date, dt.date]:
    """Return the current calendar month as ``(first day, today)``.

    Both bounds come from ``timezone.localdate()``, so "today" is the business
    day in America/Bogota, never the host's - the same default the audit list
    applies. The upper bound is today because a movement cannot exist in the
    future anyway.
    """
    today = timezone.localdate()
    return today.replace(day=1), today


def _parse_movement_date(raw: str) -> dt.date | None:
    """Parse an ISO date, or return None for an empty/invalid value."""
    if not raw:
        return None
    try:
        return dt.date.fromisoformat(raw)
    except ValueError:
        return None


@dataclass(frozen=True, slots=True)
class MovementListState:
    """The query-string state of a movement ledger request.

    Attributes:
        q: The Product search, or "" for all Products. Always empty on the
            per-product history, whose Product is fixed by the URL.
        kind: A real movement kind, or "" for "Todos". An unrecognized value
            is dropped rather than echoed back into the list's links.
        date_from: Inclusive lower bound, or None for "no bound".
        date_to: Upper bound, or None for "no bound"; filtered as the
            exclusive edge just past that day, rendered inclusive.
        dates_in_url: Whether the user supplied ``date_from``/``date_to``
            explicitly. False means "bare URL, use the default month"; True
            with both dates empty means "whole history".
        page: The requested page as a string; "1" when omitted.
    """

    q: str = ""
    kind: str = ""
    date_from: dt.date | None = None
    date_to: dt.date | None = None
    dates_in_url: bool = False
    page: str = "1"

    @classmethod
    def from_request(
        cls, request: HttpRequest, *, include_product_search: bool = True
    ) -> MovementListState:
        """Build the state from a GET query dict.

        The *presence* of the date keys - not their value - decides the
        meaning of the URL: ``?date_from=&date_to=`` means "clear the range"
        (whole history), while a bare URL keeps the current-month default.
        ``page`` is carried only when it is a plain integer, so a crafted
        ``?page=abc`` degrades to page 1.
        """
        get = request.GET
        dates_in_url = "date_from" in get or "date_to" in get
        if dates_in_url:
            date_from = _parse_movement_date(get.get("date_from", ""))
            date_to = _parse_movement_date(get.get("date_to", ""))
        else:
            date_from, date_to = _movement_default_range()
        raw_kind = get.get("kind", "")
        page = get.get("page", "1")
        return cls(
            q=get.get("q", "").strip() if include_product_search else "",
            kind=raw_kind if raw_kind in _MOVEMENT_KIND_VALUES else "",
            date_from=date_from,
            date_to=date_to,
            dates_in_url=dates_in_url,
            page=page if page.isdigit() else "1",
        )

    def query(self, **overrides: Any) -> str:
        """Render this state as a query string, substituting ``overrides``.

        ``page`` is dropped when it is the default, so a fresh filter request
        never pins a page. When the date keys were explicitly supplied they
        are echoed even empty - that presence is the signal separating "clear
        the range" from "no dates given". Every other dimension is echoed only
        when it is non-default, so an empty state renders the bare URL, which
        the view reads as the current-month default.
        """
        data = asdict(self)
        data.update(overrides)
        pairs: list[tuple[str, str]] = []
        q = cast(str, data.get("q") or "")
        if q:
            pairs.append(("q", q))
        kind = cast(str, data.get("kind") or "")
        if kind:
            pairs.append(("kind", kind))
        if data.get("dates_in_url"):
            date_from = data.get("date_from")
            date_to = data.get("date_to")
            pairs.append(("date_from", date_from.isoformat() if date_from else ""))
            pairs.append(("date_to", date_to.isoformat() if date_to else ""))
        if data.get("page") != "1":
            pairs.append(("page", cast(str, data["page"])))
        return urlencode(pairs)

    def url(self, base: str, **overrides: Any) -> str:
        """Render this state as an absolute URL rooted at ``base``."""
        query = self.query(**overrides)
        return f"{base}?{query}" if query else base


def _movement_page_links(
    paginator: Paginator[StockMovement],
    current_page: int,
    state: MovementListState,
    base: str,
) -> list[dict[str, Any]]:
    """The template-ready page links, each preserving every active filter."""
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
                    "href": state.url(base, page=str(number)),
                    "is_current": number == current_page,
                    "is_ellipsis": False,
                }
            )
    return links


def _filtered_movements(
    cleaned: dict[str, Any],
    *,
    product: Product | None = None,
    order: tuple[str, ...] = ("-created_at", "-seq", "-id"),
) -> QuerySet[StockMovement]:
    """Apply the validated filters and the deterministic ledger order.

    One query fetches a page with its Product, Sale (and that Sale's Receipt)
    and author selected, so rendering never costs a query per row. The
    cross-product order is timestamp descending, the per-product ledger
    sequence descending as the within-product tiebreak, and the unique
    identifier descending as the total-order guarantee: no two rows can tie,
    so pagination can never repeat or skip a movement. The per-product history
    passes ``order=("-seq",)`` because there the sequence is exact by
    construction.
    """
    query = StockMovement.objects.select_related(
        "product", "sale", "sale__receipt", "actor"
    )
    if product is not None:
        query = query.filter(product=product)
    search = (cleaned.get("q") or "").strip()
    if search:
        query = query.filter(
            Q(product__name__icontains=search) | Q(product__code__icontains=search)
        )
    if cleaned.get("kind"):
        query = query.filter(kind=cleaned["kind"])
    if cleaned.get("date_from"):
        query = query.filter(created_at__gte=local_day_start(cleaned["date_from"]))
    if cleaned.get("date_to"):
        query = query.filter(created_at__lt=local_day_end(cleaned["date_to"]))
    return query.order_by(*order)


def _movement_context(
    request: HttpRequest,
    *,
    state: MovementListState,
    form: MovementFilterForm,
    page_obj: Page[StockMovement],
    paginator: Paginator[StockMovement],
    base_url: str,
    page_title: str,
    empty_message: str,
) -> dict[str, Any]:
    """The shared context of the two read-only ledger surfaces.

    Both pages render the same columns, filters and pagination, so their
    context is composed once. The Sale-link permission set is read once here,
    never per row; the rows themselves only translate the ledger and the
    already-made decision.
    """
    user = cast(User, request.user)
    effective = get_effective_permissions(user)
    rows = build_movement_rows(page_obj.object_list, viewer=user, effective=effective)
    return {
        **_shell_context(request, page_title=page_title),
        "form": form,
        "has_product_filter": "q" in form.fields,
        "filter_action_url": base_url,
        "clear_filters_url": base_url,
        "clear_range_url": state.url(
            base_url, date_from=None, date_to=None, dates_in_url=True, page="1"
        ),
        "rows": rows,
        "empty_message": empty_message,
        "clear_url": base_url,
        "page_obj": page_obj,
        "page_links": _movement_page_links(paginator, page_obj.number, state, base_url),
        "previous_url": (
            state.url(base_url, page=str(page_obj.previous_page_number()))
            if page_obj.has_previous()
            else ""
        ),
        "next_url": (
            state.url(base_url, page=str(page_obj.next_page_number()))
            if page_obj.has_next()
            else ""
        ),
    }


def _render_movement_page(
    request: HttpRequest, template: str, context: dict[str, Any], *, form: Form
) -> HttpResponse:
    """Render a ledger page, retargeting an HTMX filter rejection.

    The filter form swaps only ``#movement-results``, but a rejected date
    renders its complaint next to the picker, outside that region. Retargeting
    the swap at the whole ``#main-content`` keeps the errors visible instead
    of swapping in stale results - the same contract the audit list uses.
    """
    response = render(request, template, context)
    if _is_htmx(request) and form.errors:
        response["HX-Retarget"] = "#main-content"
        response["HX-Reselect"] = "#main-content"
    return response


def _movement_state_and_form(
    request: HttpRequest, *, include_product_search: bool = True
) -> tuple[MovementListState, MovementFilterForm]:
    """Parse the ledger state and bind its form with the default month.

    Both ledger surfaces share this opening step: a bare URL has no date keys,
    so the view applies the current-month default and binds the form with
    those dates (the pickers show the window the query used). Explicit date
    keys - including the two empty ones that mean "whole history" - are left
    exactly as submitted, and the form's own ``clean`` is what the invalid
    ones meet.
    """
    state = MovementListState.from_request(
        request, include_product_search=include_product_search
    )
    data = request.GET.copy()
    # A bookmarked filter for the retired Corrección operation is not an
    # invalid choice the user has to fix: it is a filter the screen no longer
    # offers. Drop it before binding so the list answers with its neutral
    # state, while the ledger still renders every historical correction row.
    if data.get("kind") == StockMovement.Kind.CORRECTION:
        data.pop("kind")
    if not state.dates_in_url:
        assert state.date_from is not None, "default range always has a lower bound"
        assert state.date_to is not None, "default range always has an upper bound"
        data["date_from"] = state.date_from.isoformat()
        data["date_to"] = state.date_to.isoformat()
    form = MovementFilterForm(data, include_product_search=include_product_search)
    form.is_valid()
    return state, form


@login_required
@require_catalog_permission(INVENTORY_STOCKS_PERMISSION)
@require_http_methods(["GET", "HEAD"])
def movements(request: HttpRequest) -> HttpResponse:
    """The read-only movement ledger: every stored kind, filterable and paged.

    The stored kinds render their model labels, including both return kinds
    even though no screen creates them in v1, and historical ``correction``
    rows even though UIX-073 retired that operation from the screen. The kind
    selector offers every other kind. There are no totals and no counters: the
    ledger is a list of facts, not a second balance. The default window is the
    current month; the bare URL and the two empty date keys mean what they
    mean on the audit screen. An unrecognized ``kind`` is dropped from the
    query and the invalid option renders the form's own complaint beside the
    select, so a crafted link is told what is wrong instead of silently
    pretending it named a kind.
    """
    state, form = _movement_state_and_form(request)
    paginator: Paginator[StockMovement] = Paginator(
        _filtered_movements(form.cleaned_data), MOVEMENT_LIST_PAGE_SIZE
    )
    page_obj = paginator.get_page(state.page)
    base = reverse("inventory:movements")
    context = _movement_context(
        request,
        state=state,
        form=form,
        page_obj=page_obj,
        paginator=paginator,
        base_url=base,
        page_title="Movimientos",
        empty_message="No hay movimientos que coincidan con los filtros.",
    )
    return _render_movement_page(
        request, "inventory/movements.html", context, form=form
    )


@login_required
@require_catalog_permission(INVENTORY_STOCKS_PERMISSION)
@require_http_methods(["GET", "HEAD"])
def history(request: HttpRequest, product_id: UUID) -> HttpResponse:
    """The per-product ledger, ordered by the ledger's own ``seq`` descending.

    This is the Movimientos page restricted to one Product: same columns, same
    filters minus the product selector, plus a header naming the Product and,
    when its control is active, its balance and state. The sequence is exact
    within one Product, so it alone orders the chain exactly as the domain
    recorded it - no timestamp tiebreak is needed there.
    """
    product = get_object_or_404(Product, pk=product_id)
    state, form = _movement_state_and_form(request, include_product_search=False)
    paginator: Paginator[StockMovement] = Paginator(
        _filtered_movements(form.cleaned_data, product=product, order=("-seq",)),
        MOVEMENT_LIST_PAGE_SIZE,
    )
    page_obj = paginator.get_page(state.page)
    base = reverse("inventory:history", args=[product.pk])
    context = _movement_context(
        request,
        state=state,
        form=form,
        page_obj=page_obj,
        paginator=paginator,
        base_url=base,
        page_title="Historial de existencias",
        empty_message="Este producto no tiene movimientos.",
    )
    is_controlled = is_control_active(product)
    level = (
        StockLevel.objects.filter(product=product).first() if is_controlled else None
    )
    if level is not None:
        balance: int | None = level.quantity
        state_label = stock_state(
            level.quantity, level.min_level, is_control_active=True
        ).label
    else:
        balance = None
        state_label = StockState.UNCONTROLLED.label
    context.update(
        {
            "product": product,
            "is_controlled": is_controlled,
            "balance": balance,
            "state_label": state_label,
            "return_url": reverse("inventory:stocks"),
        }
    )
    return _render_movement_page(request, "inventory/history.html", context, form=form)
