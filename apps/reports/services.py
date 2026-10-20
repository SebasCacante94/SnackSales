"""Application services for the reports domain.

Read-only queries and aggregation logic for the Administrator dashboard
and any other reporting needs. No write operations here.

Because the dashboard's sales figures answer to a selectable period, this
module also owns the period vocabulary: the closed list the view validates
``?periodo=`` against, and the half-open windows every figure is computed
over. Both are resolved with Django's local-time helpers (the business runs
on ``America/Bogota``), so "Hoy" is the commercial day rather than the
server's, and every bound is ``>= start`` / ``< end`` so adjacent windows
touch without sharing a row.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta

from django.db.models import Count, QuerySet, Sum
from django.utils import timezone

from apps.customers.models import Client
from apps.products.models import Product
from apps.sales.models import Sale

#: The window a Dashboard URL without a usable ``?periodo`` renders: the
#: selector's default, and where a stale or hand-edited value lands (US 19).
DEFAULT_PERIOD = "mes"


@dataclass(frozen=True)
class PeriodChoice:
    """One entry of the dashboard's closed period list.

    Attributes:
        slug: The value carried by ``?periodo=``; the only accepted spellings.
        label: The Spanish text shown on the selector (user-facing copy).
    """

    slug: str
    label: str


#: The selector's entries in display order. The view validates the query
#: parameter against this list and the template renders it, so the closed
#: list has exactly one definition.
PERIOD_CHOICES: tuple[PeriodChoice, ...] = (
    PeriodChoice(slug="hoy", label="Hoy"),
    PeriodChoice(slug="7dias", label="Últimos 7 días"),
    PeriodChoice(slug="mes", label="Este mes"),
)

_PERIOD_SLUGS = frozenset(choice.slug for choice in PERIOD_CHOICES)


@dataclass(frozen=True)
class TimeWindow:
    """A half-open ``[start, end)`` instant range in the business time zone.

    Attributes:
        start: Inclusive lower bound (local midnight of the first day).
        end: Exclusive upper bound (local midnight after the last day).
    """

    start: datetime
    end: datetime


@dataclass(frozen=True)
class PeriodWindows:
    """The window a period covers plus the equivalent one before it.

    Attributes:
        current: The window the selected period renders.
        previous: The immediately-preceding comparable window - one day for
            ``hoy``, seven days for ``7dias``, and the equivalent days of the
            previous month for ``mes`` (never a whole month against a month
            in progress).
    """

    current: TimeWindow
    previous: TimeWindow


@dataclass(frozen=True)
class DashboardMetrics:
    """Aggregated figures shown on the Administrator dashboard.

    Attributes:
        sales_count: Number of Sales registered inside the selected window
            (local time), in any lifecycle status - mirrors the
            Administrator sales list, which defaults to all statuses.
        sales_total: Sum of those Sales' totals as a whole number of pesos.
            ``Sale.total`` is an integer COP amount (BR-021), so the sum is
            an ``int`` too - exactly what the ``money`` filter accepts; it is
            never a ``float``, and an empty window normalizes to ``0`` rather
            than ``None`` so the screen always renders a figure.
        active_clients: Clients currently not deactivated. Instantaneous: it
            deliberately ignores the period.
        active_products: Products currently not deactivated. Instantaneous,
            for the same reason.
    """

    sales_count: int
    sales_total: int
    active_clients: int
    active_products: int


def resolve_period(raw: str | None) -> str:
    """Return the requested period slug, or ``DEFAULT_PERIOD`` if unusable.

    A missing, empty or unknown ``?periodo`` is not an error: a stale link
    must keep answering ``200`` with the default window instead of failing
    the render (spec-mvp, Dashboard scope extension).

    Args:
        raw: The raw query-string value, or ``None`` when the parameter
            was not sent.

    Returns:
        One of the ``PERIOD_CHOICES`` slugs; ``DEFAULT_PERIOD`` otherwise.
    """
    if raw is not None and raw in _PERIOD_SLUGS:
        return raw
    return DEFAULT_PERIOD


def _local_midnight(day: date) -> datetime:
    """Return aware midnight of ``day`` in the business time zone."""
    return timezone.make_aware(datetime.combine(day, time.min))


def _window(day_from: date, day_to: date) -> TimeWindow:
    """Return the half-open ``[day_from 00:00, day_to 00:00)`` range."""
    return TimeWindow(start=_local_midnight(day_from), end=_local_midnight(day_to))


def _previous_month_window(today: date) -> TimeWindow:
    """Return the equivalent days of the month before ``today``.

    ``N = min(today.day, days in the previous month)``, so the 31st of a
    month compares against the previous month's days 1-30 and the 1st
    compares against exactly one day: a month in progress is never measured
    against a complete previous month.
    """
    month_start = today.replace(day=1)
    previous_month_start = (month_start - timedelta(days=1)).replace(day=1)
    days_in_previous_month = (month_start - timedelta(days=1)).day
    length = min(today.day, days_in_previous_month)
    return _window(previous_month_start, previous_month_start + timedelta(days=length))


def period_windows(period: str, *, today: date | None = None) -> PeriodWindows:
    """Return the current and immediately-previous window for ``period``.

    Args:
        period: A ``PERIOD_CHOICES`` slug. Anything else resolves through
            :func:`resolve_period`, so the service never trusts a caller to
            have validated the parameter.
        today: Reference day in the business time zone. Defaults to the
            current local date; tests pin it to exercise month-boundary cuts
            (the 31st against a 30-day month) without freezing time.

    Returns:
        Both windows as aware, half-open ranges resolved in local time.
    """
    resolved = resolve_period(period)
    reference_day = today if today is not None else timezone.localdate()
    if resolved == "hoy":
        current = _window(reference_day, reference_day + timedelta(days=1))
        previous = _window(reference_day - timedelta(days=1), reference_day)
    elif resolved == "7dias":
        current = _window(
            reference_day - timedelta(days=6), reference_day + timedelta(days=1)
        )
        previous = _window(
            reference_day - timedelta(days=13), reference_day - timedelta(days=6)
        )
    else:  # mes: the original calendar-month rule, unchanged.
        month_start = reference_day.replace(day=1)
        next_month_start = (month_start + timedelta(days=32)).replace(day=1)
        current = _window(month_start, next_month_start)
        previous = _previous_month_window(reference_day)
    return PeriodWindows(current=current, previous=previous)


def dashboard_metrics(period: str = DEFAULT_PERIOD) -> DashboardMetrics:
    """Compute the aggregated figures the dashboard renders for ``period``.

    The sales figures follow the period's window; the catalog counts are
    instantaneous and independent of it. Every query here is a constant
    number of aggregate reads that does not grow with the row count
    (dashboard query budget, <= 7).

    Args:
        period: A ``PERIOD_CHOICES`` slug; unusable values fall back to
            ``DEFAULT_PERIOD``.

    Returns:
        The typed figures for that window, with money as whole pesos.
    """
    window = period_windows(period).current
    period_sales: QuerySet[Sale] = Sale.objects.filter(
        created_at__gte=window.start,
        created_at__lt=window.end,
    )
    aggregation = period_sales.aggregate(
        count=Count("id"),
        total=Sum("total", default=0),
    )
    active_clients = Client.objects.filter(is_active=True).count()
    active_products = Product.objects.filter(is_active=True).count()
    return DashboardMetrics(
        sales_count=aggregation["count"],
        sales_total=aggregation["total"],
        active_clients=active_clients,
        active_products=active_products,
    )
