"""Views for the audit domain.

The "Auditoría" screen is a read-only query surface inside the
Application Shell (ADR 0012): an immutable table of ``AuditLog`` rows.
The view never writes - ``AuditLog`` keeps its single write gate
(``apps.audit.services.log_action``) and its immutability (ADR 0002).

The filters (Ticket 02 dates, Ticket 03 actor/module/action/values/search)
live in the query string: ``AuditListState`` remembers what the user asked
for and renders the URLs that preserve it, so the same query string always
restores the same list. A bare URL means "the current calendar month in
America/Bogota"; the ``dates_in_url`` flag distinguishes that default from an
explicit no-bound range produced by "Limpiar rango", which must show the
whole history. "Limpiar filtros" is the bare URL - the default month again,
with every filter gone. ``page`` is part of the state contract (any filter
change resets to page 1) and ``query()`` drops it when it is the default; the
list paginates numbered at :data:`AUDIT_LIST_PAGE_SIZE` rows, ordered
``-created_at, -id`` so a page boundary is deterministic even for events in
the same instant.

The extra dimension every other screen lacks: the text search. It is scoped
to the record identifier (``entity_id``), the actor's name/email, and the
action/field vocabulary - never to ``old_value``/``new_value``, which are not
indexed and must not be promised as searchable.
"""

from __future__ import annotations

import datetime as dt
import uuid
from dataclasses import asdict, dataclass
from functools import reduce
from operator import or_
from typing import Any, cast
from urllib.parse import urlencode

from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.db.models import Q, QuerySet
from django.http import HttpRequest, HttpResponse, QueryDict
from django.shortcuts import render
from django.urls import reverse
from django.utils import timezone
from django.utils.decorators import method_decorator
from django.views import View

from apps.accounts.models import User
from apps.accounts.navigation import sidebar_groups_for
from apps.accounts.permissions import ViewDecorator, require_catalog_permission
from apps.audit.forms import MODULE_ENTITY_TYPES, AuditFilterForm
from apps.audit.models import AuditLog
from apps.audit.presentation import build_rows
from core.local_day import local_day_end, local_day_start

AUDIT_LIST_PERMISSION: list[ViewDecorator] = [
    login_required(login_url="accounts:login"),
    require_catalog_permission("audit.view"),
]

#: Rows per page. Twenty-five events is enough to scan a read-only table and
#: few enough that the endpoint stops shipping the whole history on each GET.
#: There is deliberately no page-size selector: one fixed size keeps the
#: query-string state small and the screen predictable.
AUDIT_LIST_PAGE_SIZE = 25

#: The sliding window of the numbered pagination (UIX-030). Two neighbours on
#: each side of the current page and one page pinned to each end keep the
#: footer bounded as the audit history grows: a 100-page list renders at most
#: ``1 … 48 49 50 51 52 … 100`` (nine slots, seven of them numbers) and never
#: one button per page. The window follows the actor's current page.
PAGE_LINKS_ON_EACH_SIDE = 2
PAGE_LINKS_ON_ENDS = 1

#: The accepted ``action`` values in the query string: the real enum catalog,
#: nothing invented. An unknown value is treated as "no action filter".
_AUDIT_ACTION_VALUES: frozenset[str] = frozenset(
    value for value, _ in AuditLog.Action.choices
)

#: The element HTMX swaps when a boosted navigation lands, and the one a
#: failed fragment swap is retargeted at so the form's own errors can show.
_MAIN_CONTENT = "#main-content"


def _is_htmx(request: HttpRequest) -> bool:
    """Return whether the request carries the HTMX header.

    Reads the header directly rather than ``request.htmx`` because
    django-htmx's attribute is not typed under mypy strict - the same helper
    the sales and accounts views use.
    """
    return request.headers.get("HX-Request") == "true"


@dataclass(frozen=True)
class AuditListState:
    """The query-string state of the "Auditoría" screen.

    Attributes:
        date_from: Inclusive lower bound, or None for "no bound".
        date_to: Upper bound, or None for "no bound"; filtered as the
            exclusive edge just past that day, rendered inclusive.
        page: The requested page as a string; "1" when omitted.
        dates_in_url: Whether the user supplied ``date_from``/``date_to``
            explicitly. False means "bare URL, use the default month";
            True with both dates empty means "clear the range, whole
            history".
        user: The actor UUID as a string, or "" for "Todos".
        module: One of the five module keys, or "" for "Todos".
        action: A real ``AuditLog.Action`` value, or "" for "Todas".
        values: Whether the "solo eventos con cambio de valores" toggle
            (``field IS NOT NULL``) is active.
        q: The text search, or "" when empty.
    """

    date_from: dt.date | None
    date_to: dt.date | None
    page: str = "1"
    dates_in_url: bool = False
    user: str = ""
    module: str = ""
    action: str = ""
    values: bool = False
    q: str = ""

    def query(self, **overrides: Any) -> str:
        """Render this state as a query string, substituting ``overrides``.

        ``page`` is dropped when it is the default, so a fresh filter request
        and a "Limpiar rango" link never pin a page. When the date keys were
        explicitly supplied they are echoed even empty - that presence is the
        very signal that separates "clear the range" from "no dates given".
        Every other dimension is echoed only when it is non-default, so an
        empty state renders the bare URL, which the view reads as the
        current-month default.
        """
        data = asdict(self)
        data.update(overrides)
        pairs: list[tuple[str, str]] = []
        if data.get("dates_in_url"):
            date_from = data["date_from"]
            date_to = data["date_to"]
            pairs.append(("date_from", date_from.isoformat() if date_from else ""))
            pairs.append(("date_to", date_to.isoformat() if date_to else ""))
        for key in ("user", "module", "action", "q"):
            value = cast(str, data.get(key) or "")
            if value:
                pairs.append((key, value))
        if data.get("values"):
            pairs.append(("values", "1"))
        if data.get("page") != "1":
            pairs.append(("page", cast(str, data["page"])))
        return urlencode(pairs)

    def url(self, **overrides: Any) -> str:
        """Render this state as the absolute ``audit:list`` URL.

        The pagination links all go through here, so every page carries the
        full active state: an Administrator on page 3 of a filtered, searched
        range must reach page 4 without re-applying any of it. ``query()``
        already drops ``page`` when it is the default, so a filter change -
        which never passes ``page`` - lands back on page 1 for free.
        """
        query = self.query(**overrides)
        base = reverse("audit:list")
        return f"{base}?{query}" if query else base


def _parse_date(raw: str) -> dt.date | None:
    """Parse an ISO date, or return None for an empty/invalid value."""
    if not raw:
        return None
    try:
        return dt.date.fromisoformat(raw)
    except ValueError:
        return None


def _default_range() -> tuple[dt.date, dt.date]:
    """Return the current calendar month as ``(first day, today)``.

    Both bounds come from ``timezone.localdate()``, so "today" is the
    business day in America/Bogota, never the host's. ``today`` is the upper
    bound because a future date is rejected anyway; the range starts at the
    first day of the month, not at the first stored event.
    """
    today = timezone.localdate()
    return today.replace(day=1), today


def _parse_state(get: QueryDict) -> AuditListState:
    """Build the screen state from a GET query dict.

    The *presence* of the date keys - not their value - decides the meaning
    of the URL: ``?date_from=&date_to=`` means "clear the range" (whole
    history), while a bare URL keeps the current-month default. ``page`` is
    carried only when it is a plain integer, so a crafted ``?page=abc``
    degrades to page 1. ``user`` is kept only when it is a valid UUID,
    ``module`` only when it names one of the five surfaces and ``action``
    only when it is a real enum value - a junk parameter is never echoed
    back into the list's links.
    """
    dates_in_url = "date_from" in get or "date_to" in get
    if dates_in_url:
        date_from = _parse_date(get.get("date_from", ""))
        date_to = _parse_date(get.get("date_to", ""))
    else:
        date_from, date_to = _default_range()
    page = get.get("page", "1")
    user = get.get("user", "")
    module = get.get("module", "")
    action = get.get("action", "")
    values = get.get("values") == "1"
    q = get.get("q", "").strip()
    return AuditListState(
        date_from=date_from,
        date_to=date_to,
        page=page if page.isdigit() else "1",
        dates_in_url=dates_in_url,
        user=user if _is_uuid(user) else "",
        module=module if module in MODULE_ENTITY_TYPES else "",
        action=action if action in _AUDIT_ACTION_VALUES else "",
        values=values,
        q=q,
    )


def _is_uuid(raw: str) -> bool:
    """Return whether ``raw`` is a well-formed UUID string."""
    try:
        uuid.UUID(raw)
    except ValueError:
        return False
    return True


def _actions_matching(token: str) -> list[str]:
    """Return the real action values whose value or label contains ``token``.

    The search speaks the vocabulary the services already write: the raw
    action value (``SALE_CANCELLED``) or its Spanish label ("Venta
    cancelada"). Matching in Python then filtering with ``action__in`` keeps
    the query on the indexed column instead of a ``LIKE`` scan.
    """
    lowered = token.lower()
    return [
        value
        for value, label in AuditLog.Action.choices
        if lowered in value.lower() or lowered in label.lower()
    ]


def _q_token(token: str) -> Q:
    """Return the OR-branch one search token must satisfy.

    A token matches when it identifies the record (a full ``entity_id``
    UUID), names the actor (first name, last name or email), appears in the
    vocabulary of a real action (value or Spanish label) or in the ``field``
    token. ``old_value``/``new_value`` are deliberately absent: they are not
    indexed and searching them would promise text search the data model does
    not provide.
    """
    branches: list[Q] = []
    if _is_uuid(token):
        branches.append(Q(entity_id=uuid.UUID(token)))
    branches.append(
        Q(user__first_name__icontains=token)
        | Q(user__last_name__icontains=token)
        | Q(user__email__icontains=token)
    )
    branches.append(Q(field__icontains=token))
    matched_actions = _actions_matching(token)
    if matched_actions:
        branches.append(Q(action__in=matched_actions))
    return reduce(or_, branches)


def _filter_queryset(cleaned: dict[str, Any]) -> QuerySet[AuditLog]:
    """Apply the validated filters, one narrowing per non-empty dimension.

    Bounds are computed with :func:`core.local_day.local_day_start` and
    :func:`core.local_day.local_day_end`, never
    ``__date`` lookups, so the existing B-tree index on ``created_at``
    applies and a daytime event outside the range is neither dropped nor
    brought in by a timezone-boundary mixup. The stored instant is never
    modified, only compared. The module filter maps one surface to its
    stored ``entity_type`` values and the ``values`` toggle is a plain
    ``field IS NOT NULL`` - independent dimensions that combine freely.
    """
    query = AuditLog.objects.select_related("user")
    if cleaned.get("date_from"):
        query = query.filter(created_at__gte=local_day_start(cleaned["date_from"]))
    if cleaned.get("date_to"):
        query = query.filter(created_at__lt=local_day_end(cleaned["date_to"]))
    if cleaned.get("user"):
        query = query.filter(user=cleaned["user"])
    module = cleaned.get("module")
    if module:
        query = query.filter(entity_type__in=MODULE_ENTITY_TYPES[module])
    if cleaned.get("action"):
        query = query.filter(action=cleaned["action"])
    if cleaned.get("values"):
        query = query.filter(field__isnull=False)
    for token in (cleaned.get("q") or "").split():
        query = query.filter(_q_token(token))
    return query.order_by("-created_at", "-id")


def _page_links(
    paginator: Paginator[AuditLog], current_page: int, state: AuditListState
) -> list[dict[str, Any]]:
    """Return the template-ready page links, each preserving the filters.

    Every link is built from ``state.url(page=...)``, so paging through a
    filtered or searched list keeps that state. The ellipsis marker is flagged
    instead of rendered, because a disabled ellipsis is a dead control. This
    is the list's own markup, not a shared pagination component (Ticket 06):
    the shape is per-screen and the sibling screens each own their copy.

    The window is the bounded one from UIX-030 (two neighbours per side, one
    page per end), so the number of rendered links depends on the current
    page, never on the total volume of audit events.
    """
    links: list[dict[str, Any]] = []
    for item in paginator.get_elided_page_range(
        current_page,
        on_each_side=PAGE_LINKS_ON_EACH_SIDE,
        on_ends=PAGE_LINKS_ON_ENDS,
    ):
        if str(item) == str(paginator.ELLIPSIS):
            links.append(
                {"number": None, "href": "", "is_current": False, "is_ellipsis": True}
            )
        else:
            links.append(
                {
                    "number": item,
                    "href": state.url(page=str(item)),
                    "is_current": item == current_page,
                    "is_ellipsis": False,
                }
            )
    return links


@method_decorator(AUDIT_LIST_PERMISSION, name="dispatch")
class AuditListView(View):
    """Read-only "Auditoría" list in the Application Shell.

    Gated on the ``audit.view`` catalog codename on every request - the
    backend is the barrier, hiding the sidebar item is never a security
    control. The screen declares ``active_nav = "audit:list"`` so the
    sidebar entry is highlighted by exact ``data-nav-name`` match.

    The default range (current month in America/Bogota) is not a database
    or model default: it is applied only when the URL carries no date keys,
    and the form is bound with those dates so the pickers show them.
    "Limpiar rango" submits empty date keys instead, which flips the state
    to "whole history" without the page ever being pinned, while "Limpiar
    filtros" points at the bare URL - the default month with every filter
    gone.

    The filtered rows paginate numbered at :data:`AUDIT_LIST_PAGE_SIZE`,
    ordered ``-created_at, -id``, and every page link carries the full active
    state. The two empties are distinct: no history at all is neutral, while
    an empty page under active filters points back to the unfiltered list.
    """

    def get(self, request: HttpRequest) -> HttpResponse:
        """Render the read-only audit query screen."""
        user = cast(User, request.user)
        state = _parse_state(request.GET)
        data = request.GET.copy()
        if not state.dates_in_url:
            assert state.date_from is not None, "default range always has a lower bound"
            assert state.date_to is not None, "default range always has an upper bound"
            data["date_from"] = state.date_from.isoformat()
            data["date_to"] = state.date_to.isoformat()
        form = AuditFilterForm(data)
        form.is_valid()
        paginator = Paginator(_filter_queryset(form.cleaned_data), AUDIT_LIST_PAGE_SIZE)
        page_obj = paginator.get_page(state.page)
        context: dict[str, Any] = {
            "sidebar_nav": sidebar_groups_for(user),
            "active_nav": "audit:list",
            "page_title": "Auditoría",
            "form": form,
            "page_obj": page_obj,
            "rows": build_rows(page_obj.object_list, user),
            "page_links": _page_links(paginator, page_obj.number, state),
            "previous_url": (
                state.url(page=str(page_obj.previous_page_number()))
                if page_obj.has_previous()
                else ""
            ),
            "next_url": (
                state.url(page=str(page_obj.next_page_number()))
                if page_obj.has_next()
                else ""
            ),
            "history_empty": not AuditLog.objects.exists(),
            "clear_range_url": state.url(
                date_from=None,
                date_to=None,
                dates_in_url=True,
                page="1",
            ),
            "clear_filters_url": reverse("audit:list"),
        }
        response = render(request, "audit/audit_list.html", context)
        if _is_htmx(request) and form.errors:
            # The filter form submits by fragment (``hx-select="#audit-results"``),
            # but a rejected range renders its complaint in the form, outside
            # that region (AGENTS.md section 9: errors stay inline next to the
            # field). Retargeting the swap at the whole ``#main-content`` keeps
            # the errors visible instead of swapping in stale results.
            response["HX-Retarget"] = _MAIN_CONTENT
            response["HX-Reselect"] = _MAIN_CONTENT
        return response
