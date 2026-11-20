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

The ``America/Bogota`` answer is the **active** Django time zone, never a
hard-coded string in this module: ``TIME_ZONE`` declares the business zone
once in ``config/settings/base.py`` and nothing activates another zone per
request (no ``LocaleMiddleware``, no ``timezone.activate``), so the windows
built here, the trend's ``TruncDate`` grouping and the rest of the
application (audit date filters, sales export) all read the same wall
clock and cannot disagree. The suite pins that behaviour - window bounds
are asserted as aware ``America/Bogota`` midnights - so a settings drift
fails the tests instead of passing silently. Per-request zone activation
is a product decision that must revisit this contract first (AGENTS.md
section 21); do not "fix" the zone string into this module, which would
create a second source of truth.

This module also owns the screen's section authorization: a single
composition point reads the viewer's effective permissions exactly once and
only then invokes the aggregations that viewer may see. "Section without
permission" (never computed, nothing to render) vs "section authorized but
without data" (computed, zeroed) is therefore a service-level distinction,
not a template trick.

The sales surface is the one section that answers with more than one number:
beside the window's count and amount it returns each figure's change against
the equivalent previous window - the average per valid sale included, since
its card carries a variation line too (UIX-107) - and the window's average.
They are computed inside that same aggregation, never beside it, so a change
of window or status set can never move one figure and leave the others
behind. The status set is the one shared ``VALID_SALE_STATUSES`` definition
(``active`` + ``modified``): a cancelled Sale is excluded by its current
status, retroactively for the period in which it was registered, and the
Administrator sales list and export keep every status as a historical record
(ADR 0021).
The trend of daily amounts and valid-Sale counts is the exception that proves
the rule: it is its own aggregation (``trend_section``) because it draws a
different shape - one bucket per local day - yet it shares the sales window,
the sales status set and the sales permission, so it joins the sales surface
instead of opening a gate of its own. Both figures come from that one grouped
statement, so the amount and the count can never describe different record
sets.

The two rankings are the same story once more: each is its own aggregation
(``vendor_ranking_section``, ``product_ranking_section``) because each draws
a different shape - a short ordered list - yet both ride on the sales window,
the sales status set and the sales permission. What they add is the one
thing the cards cannot offer: an order, and a way out of the screen. The
vendor rows point at the Administrator's sales list, filtered by the vendor
and by the very window on screen; the product rows point at the catalog,
because no product filter exists and none may be invented.

The inventory section leaves the sales family entirely: ``inventory_section``
is an instantaneous read with no period, gated on ``inventory.view`` and
resolved over the shipped ``with_stock_state`` classification so its two alert
counters and its controlled total speak the same vocabulary as Existencias.
The Dashboard view hands those two counters to the shell's badge, so the page
pays one inventory grouped statement rather than one for the section and
another for the badge.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal
from typing import Any, cast

from django.db.models import Count, Q, QuerySet, Sum
from django.db.models.functions import TruncDate
from django.utils import timezone

from apps.accounts.models import User
from apps.accounts.permissions import get_effective_permissions
from apps.customers.models import Client
from apps.inventory.services import ALERT_STOCK_STATES, StockState, with_stock_state
from apps.products.models import Product
from apps.sales.models import VALID_SALE_STATUSES, Sale
from core.local_day import local_day_start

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


#: The permission opening each dashboard section - the screen's whole
#: authorization matrix (dashboard extension, US 2-5). One row per section, so
#: a future indicator is one aggregation + one template fragment + one row here
#: + its tests. Group names never appear here: sections read effective
#: permissions only, and no codename is invented for them (US 14). The trend
#: is deliberately not a row of its own: it is a sales figure (US 38-44) and
#: shares the sales gate with the cards rather than opening a new one.
SALES_SECTION_PERMISSION = "sales.view_all"
CLIENTS_SECTION_PERMISSION = "customers.view"
PRODUCTS_SECTION_PERMISSION = "products.view"
INVENTORY_SECTION_PERMISSION = "inventory.view"


#: What the percentage renders when the previous window holds no figure to
#: divide by: there is no percentage to show, and neither dividing by zero nor
#: inventing one is an option. Presentation only, never a stored value.
NO_PERCENT = "—"

#: What a sales card prints, alone, when the equivalent previous window holds
#: no figure at all (UIX-107). There is no movement to state and no percentage
#: to derive, so the card says why instead of showing an invented
#: ``+$ 0 · —``: the previous window has no data to compare against.
NO_COMPARISON_LABEL = "Sin datos del período anterior"

#: One decimal place, the Spanish decimal comma, and an explicit sign on every
#: result (dashboard extension, US 35).
_PERCENT_QUANTUM = Decimal("0.1")

#: How many rows each ranking shows. A ranking that listed every vendor of
#: the period would be a list, not a ranking: the point of a top 5 is that it
#: is short enough to be read at a glance - and that the rows below it are
#: the ones the business asks about.
RANKING_LIMIT = 5


@dataclass(frozen=True)
class SalesChange:
    """How one sales figure moved against the equivalent previous window.

    Attributes:
        delta: Current minus previous as a whole number of Sales for the count
            and of pesos for the amount (``Sale.total`` is integer COP, so the
            difference is an ``int`` too). Always present, ``0`` included: the
            screen shows the magnitude even when no percentage can be derived
            from it.
        percent: The movement exactly as the screen reads it - explicit sign,
            one decimal, comma as the decimal separator (``"+33,3 %"``,
            ``"-50,0 %"``) - or :data:`NO_PERCENT` when the previous window is
            zero, so no division by zero is ever attempted. It is display-only
            text and is never persisted or re-derived from the stored figure.
    """

    delta: int
    percent: str

    @property
    def percent_label(self) -> str:
        """Return the text the screen prints where the percentage belongs.

        The cards read one label, never a dash: a percentage that cannot be
        derived is a comparison that does not exist yet, and saying so is
        more informative than punctuation. ``percent`` keeps its literal
        contract for callers that need to know whether a percentage exists.
        """
        return NO_COMPARISON_LABEL if self.percent == NO_PERCENT else self.percent

    @property
    def has_comparison(self) -> bool:
        """Whether the previous window holds a figure to compare against.

        ``False`` is the card's single "no base" state: the screen prints
        only :data:`NO_COMPARISON_LABEL`, with no signed delta in front of it
        (UIX-107). A real movement - including a zero one - answers ``True``.
        """
        return self.percent != NO_PERCENT


@dataclass(frozen=True)
class SalesSection:
    """The sales figures of one period window.

    Attributes:
        count: Valid Sales registered inside the window (local time): the ones
            whose current status is in ``VALID_SALE_STATUSES`` (``active`` +
            ``modified``). A cancelled Sale is excluded by its current status,
            so the exclusion is retroactive for the period in which it was
            registered. The Administrator sales list still shows every status;
            this figure is the KPI, not that list's filter subtotal.
        total: Their combined amount as a whole number of pesos. ``Sale.total``
            is an integer COP amount (BR-021), so the sum is an ``int`` too -
            exactly what the ``money`` filter accepts; it is never a ``float``,
            and an empty window normalizes to ``0`` rather than ``None`` so the
            screen always renders a figure.
        count_change: The count's movement against the equivalent previous
            window - the same window rules, status set and permission as
            ``count``, because a comparison on different rules is not a
            comparison.
        total_change: The amount's movement against that same previous window.
        average: The window's amount divided by the window's sale count as
            whole pesos, rounded for display only, or ``None`` when the window
            holds no valid Sales - the screen renders that as a dash rather
            than a fabricated ``0``.
        average_change: The average's movement against the same previous
            window, computed from that window's total and count (UIX-107).
            It keeps the third card's secondary line aligned with the other
            two and disappears into the shared "no data" state exactly when
            the previous window holds no valid Sales. ``None`` on both sides
            compares as zero with no comparison available, never as a delta
            of an invented figure.
    """

    count: int
    total: int
    count_change: SalesChange
    total_change: SalesChange
    average: int | None
    average_change: SalesChange


@dataclass(frozen=True)
class DailyBucket:
    """One local day's amount and valid-Sale count behind the trend.

    Attributes:
        day: The business-time-zone day the figures belong to - never the
            server's day, so a Sale registered at 00:30 local lands on the
            local date.
        total: The amount associated with the valid Sales registered that
            day, as a whole number of pesos. A cancelled Sale contributes
            nothing, whatever its original status was. A day without valid
            Sales is an explicit ``0`` - never a missing bucket, which the
            chart would draw as a gap in the series.
        count: How many valid Sales the day's amount covers. It comes from the
            same grouped statement as ``total`` and therefore always counts
            the same records: a modified Sale counts once at its current
            total, and a cancelled Sale counts zero.
    """

    day: date
    total: int
    count: int


@dataclass(frozen=True)
class TrendSection:
    """The daily amounts and counts the trend draws for one period window.

    Attributes:
        buckets: One :class:`DailyBucket` per day the window has lived so
            far, in chronological order. ``mes`` stops at today rather than
            running to the month's end, and ``hoy`` never reaches this
            point at all - a single day is not a trend.
    """

    buckets: tuple[DailyBucket, ...]

    @property
    def peak(self) -> int:
        """The window's largest daily amount - the scale bars are drawn at.

        It is ``0`` only when every bucket is zero, which is the state the
        screen renders as the section's empty state instead of a flat chart.
        The count never decides the scale: bars are drawn by amount.
        """
        return max((bucket.total for bucket in self.buckets), default=0)

    @property
    def has_sales(self) -> bool:
        """Whether the window holds any amount at all (``peak > 0``).

        Amount is the measure the chart draws, so it also decides whether
        there is a trend to draw; the count never drives the empty state.
        """
        return self.peak > 0

    @property
    def peak_bucket(self) -> DailyBucket | None:
        """The first day that reached the window's largest amount.

        Ties keep the earliest day, so the chart's permanent maximum label
        and the server-rendered summary line always name the same day instead
        of depending on iteration order. A window without any amount has no
        maximum to mark and answers ``None`` - the screen renders its empty
        state rather than labelling a zero day.
        """
        if not self.has_sales:
            return None
        peak = self.peak
        return next(bucket for bucket in self.buckets if bucket.total == peak)

    @property
    def last_bucket(self) -> DailyBucket | None:
        """The window's last day, even when it holds no Sales.

        ``mes`` and ``7dias`` both end today, and a zero today is an explicit
        bucket like any other: the summary line can always state the last
        value without guessing or hiding the day.
        """
        return self.buckets[-1] if self.buckets else None


@dataclass(frozen=True)
class ClientsSection:
    """Active Clients right now: an instantaneous count, with no period.

    Attributes:
        count: Clients currently not deactivated, `0` when the catalog is
            empty - present and zeroed, never absent.
    """

    count: int


@dataclass(frozen=True)
class ProductsSection:
    """Active Products right now: an instantaneous count, with no period.

    Attributes:
        count: Products currently not deactivated, `0` when the catalog is
            empty - present and zeroed, never absent.
    """

    count: int


@dataclass(frozen=True)
class InventorySection:
    """Stock health right now: the two alert counters and their denominator.

    All three figures share one population - Products whose stock control is
    active **and** that are commercially active - so the note's total is
    exactly the denominator of the two alert counters and never a larger
    catalog. A commercially inactive Product with an active control keeps its
    state in Existencias but enters none of these figures; an uncontrolled
    Product is ``uncontrolled`` and therefore never "agotado" (FR-044).

    Attributes:
        out_of_stock: Products in the scope whose balance is zero.
        low: Products in the scope at or below a positive minimum.
        total: Every controlled state in the scope (``out_of_stock``, ``low``
            and ``normal``), so it is the population the two counters are
            drawn from.
    """

    out_of_stock: int
    low: int
    total: int

    @property
    def alert_count(self) -> int:
        """The two alert counters combined, as the sidebar badge renders them.

        Defined here rather than recomputed by a caller so the Dashboard's
        section and the shell's badge cannot drift onto different sums.
        """
        return self.out_of_stock + self.low


@dataclass(frozen=True)
class VendorRankingRow:
    """One vendor of the window, with the amount they registered.

    Attributes:
        vendor: The User who registered the Sales. Any account can be a
            vendor - the Administrator may register Sales too - so the
            ranking ranks whoever sold, never whoever holds a role.
        total: The amount of their valid Sales inside the window, as whole
            pesos: ``active`` + ``modified`` only, the same status set as
            every other sales figure of this screen.
        is_filterable: Whether the row may carry the link to the sales
            list. It is ``False`` for a deactivated vendor: the list's
            vendor filter only accepts active users, so such a link would
            open the list *unfiltered* - a link that looks like a filter
            and is not one.
    """

    vendor: User
    total: int
    is_filterable: bool


@dataclass(frozen=True)
class VendorRankingSection:
    """The vendors of one period window, in ranking order.

    Attributes:
        rows: The ranked vendors, at most :data:`RANKING_LIMIT` of them.
        date_from: The first day the window shows - the ``date_from`` the
            deep link to the sales list carries.
        date_to: The last day the window shows, never after today: the
            sales list's filter form refuses a date in the future, so a
            link carrying one would be refused by the very screen it
            points at.
    """

    rows: tuple[VendorRankingRow, ...]
    date_from: date
    date_to: date


@dataclass(frozen=True)
class ProductRankingRow:
    """One product of the window, with its units and its amount.

    Attributes:
        product: The Product. A deactivated Product stays in the ranking
            when it sold inside the window: the ranking reports what
            moved, not what the catalog offers today.
        units: The units registered in the window over the valid Sales' lines
            (``active`` + ``modified`` only).
        total: The amount of those lines, as whole pesos.
    """

    product: Product
    units: int
    total: int


@dataclass(frozen=True)
class ProductRankingSection:
    """The products of one period window, in ranking order.

    Attributes:
        rows: The ranked products, at most :data:`RANKING_LIMIT` of them.
        can_view_catalog: Whether the rows may offer the link to the
            product catalog. It answers to ``products.view`` - a different
            permission from the one that opens the section - so it travels
            with the section it belongs to instead of gating it.
    """

    rows: tuple[ProductRankingRow, ...]
    can_view_catalog: bool


@dataclass(frozen=True)
class DashboardSections:
    """Only the sections the viewer is entitled to, decided before any query.

    Attributes:
        sales: The sales surface (count and amount), or ``None`` when the
            viewer lacks ``sales.view_all`` - absent from the DOM, never
            computed.
        clients: The active Client count, or ``None`` without
            ``customers.view``.
        products: The active Product count, or ``None`` without
            ``products.view``.
        trend: The daily amounts behind the trend chart, or ``None`` - and
            therefore nothing to render - when the viewer lacks
            ``sales.view_all`` or the period holds a single day (``hoy``),
            where there is no trend to draw. Same gate, same window, same
            statuses as ``sales``.
        vendor_ranking: The window's top vendors, or ``None`` without
            ``sales.view_all``. Same gate, same window and same statuses as
            ``sales``: it is a sales figure wearing an order.
        product_ranking: The window's top products, or ``None`` without
            ``sales.view_all``. Same gate, same window and same statuses as
            ``sales``.
        inventory: The instantaneous stock health, or ``None`` without
            ``inventory.view``. It has no period at all: a balance is a fact
            of the catalog, not of the selected window.

    ``None`` means *not permitted* - or, for ``trend`` only, *nothing to
    draw*: a single-day period has no trend by definition, and computing one
    would cost a query to say so. A present section holding zeroes means
    *permitted but empty*, so those two states must stay distinguishable on
    screen, which is why an empty section is an object rather than a falsy
    value.
    """

    sales: SalesSection | None
    clients: ClientsSection | None
    products: ProductsSection | None
    trend: TrendSection | None
    vendor_ranking: VendorRankingSection | None
    product_ranking: ProductRankingSection | None
    inventory: InventorySection | None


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


def _window(day_from: date, day_to: date) -> TimeWindow:
    """Return the half-open ``[day_from 00:00, day_to 00:00)`` range."""
    return TimeWindow(start=local_day_start(day_from), end=local_day_start(day_to))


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


def _percentage_change(current: int, previous: int) -> str:
    """Return ``current`` over ``previous`` as the signed screen percentage.

    Args:
        current: The figure of the window being displayed.
        previous: The figure of the equivalent window before it.

    Returns:
        One decimal, comma as the decimal separator and an explicit sign
        (``"+33,3 %"``); :data:`NO_PERCENT` when ``previous`` is ``0``, so an
        empty previous window can never produce an infinity or a division by
        zero.
    """
    if previous == 0:
        return NO_PERCENT
    percent = (Decimal(current - previous) * 100 / Decimal(previous)).quantize(
        _PERCENT_QUANTUM, rounding=ROUND_HALF_UP
    )
    return f"{percent:+f}".replace(".", ",") + " %"


def _sales_change(current: int, previous: int) -> SalesChange:
    """Return one figure's movement against its equivalent previous window."""
    return SalesChange(
        delta=current - previous,
        percent=_percentage_change(current, previous),
    )


def _average_per_sale(total: int, count: int) -> int | None:
    """Return the amount per valid sale as whole pesos, or ``None``.

    Rounding half up to a whole peso is presentation only: nothing is stored
    back, and ``None`` (rather than ``0``) is the answer for a window with no
    valid Sales, because "no average" and "a zero average" are different facts.
    """
    if count == 0:
        return None
    average = (Decimal(total) / Decimal(count)).quantize(
        Decimal("1"), rounding=ROUND_HALF_UP
    )
    return int(average)


def sales_section(
    period: str = DEFAULT_PERIOD, *, today: date | None = None
) -> SalesSection:
    """Compute the sales figures the dashboard renders for ``period``.

    The window's Sales are counted under the shared ``VALID_SALE_STATUSES``
    set - ``active`` + ``modified`` - and so are the Sales of the equivalent
    previous window this figure is compared against: a cancelled Sale is
    excluded by its current status, which makes the exclusion retroactive for
    the period in which it was registered. The comparison and the average are
    computed here rather than beside it, so they can never drift onto another
    window, another status set or another permission. Both windows ride on a
    single aggregate over an indexed range, so the comparison costs no extra
    round trip and nothing grows with the row count (dashboard query budget,
    <= 8 for the section aggregations together). The status filter is part of
    that same statement, so it adds no query either.

    Every sales-derived figure of the screen answers to the same window and the
    same ``SALES_SECTION_PERMISSION``. The trend of daily amounts joins that
    same gate as its own aggregation (:func:`trend_section`) rather than
    opening a gate of its own; the rankings of the later dashboard ticket do
    the same.

    Args:
        period: A ``PERIOD_CHOICES`` slug; unusable values fall back to
            ``DEFAULT_PERIOD``.
        today: Reference day in the business time zone, forwarded to
            :func:`period_windows`. Defaults to the current local date; tests
            pin it to exercise the comparison cuts (a month in progress
            against its equivalent days) without freezing time.

    Returns:
        The count and amount of valid Sales for that window with money as
        whole pesos, plus each figure's change against the previous window -
        the average included - and the window's average per valid sale.
    """
    windows = period_windows(period, today=today)
    in_current = Q(
        created_at__gte=windows.current.start,
        created_at__lt=windows.current.end,
    )
    in_previous = Q(
        created_at__gte=windows.previous.start,
        created_at__lt=windows.previous.end,
    )
    # One read over the union of the two windows, each aggregate filtered to
    # its own side; the shared status set keeps cancelled Sales out of both.
    # The previous window never overlaps the current one (they are built
    # disjoint in period_windows), so no Sale can be counted twice.
    # The aliases deliberately avoid the ``total`` field name - Django resolves
    # a later ``Sum("total")`` against an earlier annotation of the same name.
    aggregation = Sale.objects.filter(
        in_current | in_previous, status__in=VALID_SALE_STATUSES
    ).aggregate(
        current_count=Count("id", filter=in_current),
        current_total=Sum("total", filter=in_current, default=0),
        previous_count=Count("id", filter=in_previous),
        previous_total=Sum("total", filter=in_previous, default=0),
    )
    count: int = aggregation["current_count"]
    total: int = aggregation["current_total"]
    previous_count: int = aggregation["previous_count"]
    previous_total: int = aggregation["previous_total"]
    average = _average_per_sale(total, count)
    previous_average = _average_per_sale(previous_total, previous_count)
    return SalesSection(
        count=count,
        total=total,
        count_change=_sales_change(count, previous_count),
        total_change=_sales_change(total, previous_total),
        average=average,
        # A missing average on either side is a zero for the movement, and a
        # previous window with no valid Sales produces NO_PERCENT, so the card
        # lands in the single "no data" state instead of inventing a percentage.
        average_change=_sales_change(average or 0, previous_average or 0),
    )


def trend_section(
    period: str = DEFAULT_PERIOD, *, today: date | None = None
) -> TrendSection | None:
    """Compute the daily amounts and counts the dashboard's trend draws.

    The trend is a sales figure like the others: the same window, the same
    ``VALID_SALE_STATUSES`` set (``active`` + ``modified``, cancelled Sales
    excluded) and the same ``SALES_SECTION_PERMISSION`` at the composition
    point. It differs in one rule, its own: it only exists where a trend can
    exist. ``hoy`` covers a single day and a single point is not a trend, so
    the answer is ``None`` - and costs no query; the same happens on the first
    day of a month, when "mes" still holds exactly one day.

    Buckets cover the days the window has actually lived (``mes`` stops at
    today, never at the month's end), each resolved in the business time
    zone, and a day without valid Sales is a bucket of zero rather than a hole
    in the series. The amount and the count of valid Sales come from the same
    grouped statement, so they always cover the same records: a modified Sale
    counts once at its current total, a cancelled Sale counts zero. The whole
    read is one grouped aggregate over an indexed range: it costs a single
    query, and the rows it returns grow with the days of the window, never
    with the number of Sales (dashboard query budget, <= 8 for the section
    aggregations together). The status filter rides that same statement, so
    it adds no query either.

    Args:
        period: A ``PERIOD_CHOICES`` slug; unusable values fall back to
            ``DEFAULT_PERIOD``.
        today: Reference day in the business time zone, forwarded to
            :func:`period_windows`. Defaults to the current local date; tests
            pin it to exercise month-start cuts without freezing time.

    Returns:
        One :class:`DailyBucket` per day of the window with its amount as
        whole pesos and its valid-Sale count, or ``None`` when the window
        spans a single day.
    """
    windows = period_windows(period, today=today)
    reference_day = today if today is not None else timezone.localdate()
    first_day = windows.current.start.date()
    if first_day == reference_day:
        return None
    rows = (
        Sale.objects.filter(
            created_at__gte=windows.current.start,
            # The window ends after today: a bucket for a day that has not
            # happened would be a zero the business has not lived yet.
            created_at__lt=local_day_start(reference_day + timedelta(days=1)),
            status__in=VALID_SALE_STATUSES,
        )
        .values(day=TruncDate("created_at", tzinfo=timezone.get_current_timezone()))
        .annotate(day_total=Sum("total", default=0), day_count=Count("id"))
        .order_by("day")
    )
    rows_by_day = {row["day"]: row for row in rows}
    buckets: list[DailyBucket] = []
    for day in (
        first_day + timedelta(days=offset)
        for offset in range((reference_day - first_day).days + 1)
    ):
        row = rows_by_day.get(day)
        buckets.append(
            DailyBucket(
                day=day,
                total=int(row["day_total"]) if row is not None else 0,
                count=int(row["day_count"]) if row is not None else 0,
            )
        )
    return TrendSection(buckets=tuple(buckets))


def clients_section() -> ClientsSection:
    """Count the active Clients right now, independent of any period.

    Returns:
        The instantaneous count as an ``int``, ``0`` for an empty catalog.
    """
    return ClientsSection(count=Client.objects.filter(is_active=True).count())


def products_section() -> ProductsSection:
    """Count the active Products right now, independent of any period.

    Returns:
        The instantaneous count as an ``int``, ``0`` for an empty catalog.
    """
    return ProductsSection(count=Product.objects.filter(is_active=True).count())


def inventory_section() -> InventorySection:
    """Count stock health right now, independent of any period.

    One grouped statement over the shipped :func:`with_stock_state`
    classification - never a second comparison between a quantity and a
    minimum - so the Dashboard counters speak the same state vocabulary as
    Existencias, its chips and the sidebar badge. The queryset narrows to
    ``Product.is_active=True``, which keeps a commercially inactive Product
    out of all three figures while it stays visible in Existencias.

    The result is present and zeroed for an empty catalog, never absent: the
    absence of the section is the permission's decision, made by the
    composition point before this function is invoked.

    Returns:
        The two alert counters plus the total they are drawn from, all as
        whole Product counts.
    """
    # django-stubs validates lookup strings against Product's own fields and
    # cannot see the annotation ``with_stock_state`` adds, so the chain is
    # typed as the annotated queryset it becomes. ``Product.Meta.ordering``
    # must be stripped below, or the GROUP BY would carry the ordering columns
    # and split one state into several groups.
    classified = cast(
        QuerySet[Any], with_stock_state(Product.objects.filter(is_active=True))
    )
    grouped = classified.values("stock_state").order_by().annotate(total=Count("pk"))
    counts = {str(row["stock_state"]): int(row["total"]) for row in grouped}
    # The two alert counters come from the same tuple the sidebar badge uses,
    # so a future change to the alert vocabulary cannot move one surface and
    # leave the other behind. ``normal`` completes the controlled denominator.
    alerts = {state: counts.get(state.value, 0) for state in ALERT_STOCK_STATES}
    out_of_stock = alerts[StockState.OUT_OF_STOCK]
    low = alerts[StockState.LOW]
    normal = counts.get(StockState.NORMAL.value, 0)
    return InventorySection(
        out_of_stock=out_of_stock,
        low=low,
        # Summing the controlled states is what makes the total exactly the
        # denominator of the two counters, never a catalog-wide count that
        # also includes uncontrolled Products.
        total=out_of_stock + low + normal,
    )


def _aggregate(row: object, alias: str) -> int:
    """Read the aggregate Django attached to a row, as a whole number.

    ``annotate()`` sets the aggregate as an instance attribute on every row
    it materializes: the row *is* the projection of its group. The type
    stubs do not describe those attributes, so the read is deliberately
    untyped here - and the result is narrowed to an integer, the only shape
    an aggregate of whole pesos and whole units can have.
    """
    return int(getattr(row, alias))


def _visible_days(window: TimeWindow, today: date) -> tuple[date, date]:
    """Return the first and the last day a window shows.

    The window is half-open, so its last day is the day before its end; and
    a window that reaches into the future - the month in progress - is cut
    at today, because the sales list's filter form refuses a date after
    today and a link carrying one would be refused by the very screen it
    points at.
    """
    first_day = window.start.date()
    last_day = window.end.date() - timedelta(days=1)
    return first_day, min(last_day, today)


def vendor_ranking_section(
    period: str = DEFAULT_PERIOD, *, today: date | None = None
) -> VendorRankingSection:
    """Compute the window's top vendors by amount.

    The vendors of the window, ordered by the amount they registered, with
    the name as the tie-breaker - so two vendors with the same amount never
    swap places between two renders of the same window.

    The amount is the sum of the valid Sales of the window - ``active`` +
    ``modified``, cancelled Sales excluded - the same window and the same
    status set as the cards above, so the ranking can never add up to a
    different total than the figures it sits under. The read is one grouped
    aggregate over an indexed range - a single query whose cost does not grow
    with the number of Sales, and the status filter is part of that same
    statement.

    A deactivated vendor is ranked like any other: the sale happened, and
    the ranking reports history. What such a row does not get is the link
    to the sales list, because that list's vendor filter only accepts
    active users.

    Args:
        period: A ``PERIOD_CHOICES`` slug; unusable values fall back to
            ``DEFAULT_PERIOD``.
        today: Reference day in the business time zone, forwarded to
            :func:`period_windows`. Defaults to the current local date.

    Returns:
        The ranked vendors with their amounts, and the bounds the deep link
        to the sales list carries.
    """
    windows = period_windows(period, today=today)
    reference_day = today if today is not None else timezone.localdate()
    rows = (
        User.objects.filter(
            sales__created_at__gte=windows.current.start,
            sales__created_at__lt=windows.current.end,
            sales__status__in=VALID_SALE_STATUSES,
        )
        .annotate(ranking_total=Sum("sales__total", default=0))
        .order_by("-ranking_total", "first_name", "last_name", "pk")[:RANKING_LIMIT]
    )
    date_from, date_to = _visible_days(windows.current, reference_day)
    return VendorRankingSection(
        rows=tuple(
            VendorRankingRow(
                vendor=row,
                total=_aggregate(row, "ranking_total"),
                is_filterable=row.is_active,
            )
            for row in rows
        ),
        date_from=date_from,
        date_to=date_to,
    )


def product_ranking_section(
    period: str = DEFAULT_PERIOD,
    *,
    today: date | None = None,
    can_view_catalog: bool = False,
) -> ProductRankingSection:
    """Compute the window's top products by units.

    The products of the window, ordered by the units they moved, with the
    amount and then the name as the tie-breakers - so the order never
    depends on how the database happened to return the rows.

    The units and the amount come from the SaleItems of the valid Sales in the
    window - ``active`` + ``modified``, cancelled Sales excluded - the same
    status set as every other sales figure of the screen. The read is one
    grouped aggregate over an indexed range: a single query whose cost does
    not grow with the number of Sales, and the status filter is part of that
    same statement.

    No link to a sales list filtered by a product is offered, because the
    system has no such filter; the rows may only point at the catalog, and
    only for a viewer who holds ``products.view``.

    Args:
        period: A ``PERIOD_CHOICES`` slug; unusable values fall back to
            ``DEFAULT_PERIOD``.
        today: Reference day in the business time zone, forwarded to
            :func:`period_windows`. Defaults to the current local date.
        can_view_catalog: Whether the rows may offer the link to the
            product catalog. It defaults to ``False`` - a ranking computed
            without a decision about that link offers none.

    Returns:
        The ranked products with their units and amounts, and whether the
        catalog may be offered from the rows.
    """
    windows = period_windows(period, today=today)
    rows = (
        Product.objects.filter(
            sale_items__sale__created_at__gte=windows.current.start,
            sale_items__sale__created_at__lt=windows.current.end,
            sale_items__sale__status__in=VALID_SALE_STATUSES,
        )
        .annotate(
            ranking_units=Sum("sale_items__quantity", default=0),
            ranking_amount=Sum("sale_items__subtotal", default=0),
        )
        .order_by("-ranking_units", "-ranking_amount", "name", "pk")[:RANKING_LIMIT]
    )
    return ProductRankingSection(
        rows=tuple(
            ProductRankingRow(
                product=row,
                units=_aggregate(row, "ranking_units"),
                total=_aggregate(row, "ranking_amount"),
            )
            for row in rows
        ),
        can_view_catalog=can_view_catalog,
    )


def dashboard_sections(
    user: User,
    period: str = DEFAULT_PERIOD,
    *,
    effective: set[str] | None = None,
) -> DashboardSections:
    """Return the dashboard sections ``user`` may see for ``period``.

    The screen's single composition point: it reads the viewer's effective
    permissions **once** and decides every section before invoking any
    aggregation, so a section without its permission costs no query and never
    reaches the template, while a permitted section with no data comes back
    present and zeroed. Role is deliberately not consulted here - opening the
    hub at all is a role decision the view has already made; this only splits
    the data inside it.

    Args:
        user: The viewing User. An inactive account holds no permissions and
            therefore gets no sections, whatever groups it still belongs to.
        period: The dashboard period slug; unusable values fall back to
            ``DEFAULT_PERIOD``.
        effective: The viewer's effective permissions, when the caller has
            already read them. The Dashboard's view reads them once and hands
            that same set to the sidebar, the module grid and this
            composition point, so one page load pays for one read instead of
            three (dashboard query budget). ``None`` - the default - keeps
            this function reading them exactly once on its own, and an
            inactive account is emptied here either way: permissions handed
            over for a since-deactivated account are never honoured.

    Returns:
        Each section present only when its permission is effectively held.
        The trend additionally needs a period that has one: ``hoy`` is a
        single day, and a single point is not a trend (see
        :func:`trend_section`). Both rankings follow the sales gate, and
        the product rows' catalog link follows ``products.view`` on its own.
        The inventory section follows ``inventory.view`` and, unlike the
        sales family, ignores the selected period.
    """
    if not user.is_active:
        permissions: set[str] = set()
    elif effective is not None:
        permissions = effective
    else:
        permissions = get_effective_permissions(user)

    sales: SalesSection | None = None
    trend: TrendSection | None = None
    vendor_ranking: VendorRankingSection | None = None
    product_ranking: ProductRankingSection | None = None
    if SALES_SECTION_PERMISSION in permissions:
        sales = sales_section(period)
        trend = trend_section(period)
        vendor_ranking = vendor_ranking_section(period)
        product_ranking = product_ranking_section(
            period,
            # The catalog link is the product rows' way out, and it answers
            # to its own permission: the ranking itself is a sales figure
            # and survives a ``products.view`` revoke, while the way out of
            # it does not.
            can_view_catalog=PRODUCTS_SECTION_PERMISSION in permissions,
        )

    clients: ClientsSection | None = None
    if CLIENTS_SECTION_PERMISSION in permissions:
        clients = clients_section()

    products: ProductsSection | None = None
    if PRODUCTS_SECTION_PERMISSION in permissions:
        products = products_section()

    inventory: InventorySection | None = None
    if INVENTORY_SECTION_PERMISSION in permissions:
        inventory = inventory_section()

    return DashboardSections(
        sales=sales,
        clients=clients,
        products=products,
        trend=trend,
        vendor_ranking=vendor_ranking,
        product_ranking=product_ranking,
        inventory=inventory,
    )
