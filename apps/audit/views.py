"""Views for the audit domain.

The "Auditoría" screen is a read-only query surface inside the
Application Shell (ADR 0012): an immutable table of ``AuditLog`` rows.
The view never writes - ``AuditLog`` keeps its single write gate
(``apps.audit.services.log_action``) and its immutability (ADR 0002).

The date-range filter (Ticket 02) lives in the query string:
``AuditListState`` remembers what the user asked for and renders the URLs
that preserve it, so the same query string always restores the same list.
A bare URL means "the current calendar month in America/Bogota"; the
``dates_in_url`` flag distinguishes that default from an explicit no-bound
range produced by "Limpiar rango", which must show the whole history.
``page`` is already part of the state contract (any filter change resets to
page 1) even though numbered pagination arrives in a later ticket, which is
why the state carries it and ``query()`` drops it when it is the default.
"""

from __future__ import annotations

import datetime as dt
from dataclasses import asdict, dataclass
from typing import Any, cast
from urllib.parse import urlencode

from django.contrib.auth.decorators import login_required
from django.db.models import QuerySet
from django.http import HttpRequest, HttpResponse, QueryDict
from django.shortcuts import render
from django.utils import timezone
from django.utils.decorators import method_decorator
from django.views import View

from apps.accounts.models import User
from apps.accounts.navigation import sidebar_groups_for
from apps.accounts.permissions import ViewDecorator, require_catalog_permission
from apps.audit.forms import AuditFilterForm
from apps.audit.models import AuditLog

AUDIT_LIST_PERMISSION: list[ViewDecorator] = [
    login_required(login_url="accounts:login"),
    require_catalog_permission("audit.view"),
]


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
    """

    date_from: dt.date | None
    date_to: dt.date | None
    page: str = "1"
    dates_in_url: bool = False

    def query(self, **overrides: Any) -> str:
        """Render this state as a query string, substituting ``overrides``.

        ``page`` is dropped when it is the default, so a fresh filter request
        and a "Limpiar rango" link never pin a page. When the date keys were
        explicitly supplied they are echoed even empty - that presence is the
        very signal that separates "clear the range" from "no dates given".
        """
        data = asdict(self)
        data.update(overrides)
        pairs: list[tuple[str, str]] = []
        if data.get("dates_in_url"):
            date_from = data["date_from"]
            date_to = data["date_to"]
            pairs.append(("date_from", date_from.isoformat() if date_from else ""))
            pairs.append(("date_to", date_to.isoformat() if date_to else ""))
        if data.get("page") != "1":
            pairs.append(("page", cast(str, data["page"])))
        return urlencode(pairs)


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
    degrades to page 1.
    """
    dates_in_url = "date_from" in get or "date_to" in get
    if dates_in_url:
        date_from = _parse_date(get.get("date_from", ""))
        date_to = _parse_date(get.get("date_to", ""))
    else:
        date_from, date_to = _default_range()
    page = get.get("page", "1")
    return AuditListState(
        date_from=date_from,
        date_to=date_to,
        page=page if page.isdigit() else "1",
        dates_in_url=dates_in_url,
    )


def _day_start(day: dt.date) -> dt.datetime:
    """Return the timezone-aware first instant of ``day``."""
    return dt.datetime.combine(day, dt.time.min, tzinfo=timezone.get_current_timezone())


def _day_end(day: dt.date) -> dt.datetime:
    """Return the excluded instant just past ``day`` (ticket 02 edge rule)."""
    return _day_start(day + dt.timedelta(days=1))


def _filter_queryset(cleaned: dict[str, Any]) -> QuerySet[AuditLog]:
    """Apply the validated date range over ``created_at`` with day-edge bounds.

    Bounds are computed with :func:`_day_start`/:func:`_day_end`, never
    ``__date`` lookups, so the existing B-tree index on ``created_at``
    applies and a daytime event outside the range is neither dropped nor
    brought in by a timezone-boundary mixup. The stored instant is never
    modified, only compared.
    """
    query = AuditLog.objects.select_related("user")
    if cleaned.get("date_from"):
        query = query.filter(created_at__gte=_day_start(cleaned["date_from"]))
    if cleaned.get("date_to"):
        query = query.filter(created_at__lt=_day_end(cleaned["date_to"]))
    return query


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
    to "whole history" without the page ever being pinned.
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
        logs = _filter_queryset(form.cleaned_data)
        context: dict[str, Any] = {
            "sidebar_nav": sidebar_groups_for(user),
            "active_nav": "audit:list",
            "page_title": "Auditoría",
            "form": form,
            "logs": logs,
            "history_empty": not AuditLog.objects.exists(),
            "clear_range_url": state.query(
                date_from=None, date_to=None, dates_in_url=True, page="1"
            ),
        }
        return render(request, "audit/audit_list.html", context)
