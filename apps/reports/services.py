"""Application services for the reports domain.

Read-only queries and aggregation logic for the Administrator dashboard
and any other reporting needs. No write operations here.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, time, timedelta
from decimal import Decimal

from django.db.models import Count, DecimalField, QuerySet, Sum
from django.utils import timezone

from apps.customers.models import Client
from apps.products.models import Product
from apps.sales.models import Sale


@dataclass(frozen=True)
class DashboardMetrics:
    """Aggregated figures shown on the Administrator dashboard.

    Attributes:
        sales_count: Number of Sales registered this calendar month
            (local time), in any lifecycle status - mirrors the
            Administrator sales list, which defaults to all statuses.
        sales_total: Sum of those Sales' totals. No money value here is
            ever a float: instances of ``Sum`` may yield ``None`` when no
            rows match, so the result is normalized to ``Decimal``.
        active_clients: Clients currently not deactivated.
        active_products: Products currently not deactivated.
    """

    sales_count: int
    sales_total: Decimal
    active_clients: int
    active_products: int


def _current_month_window() -> tuple[datetime, datetime]:
    """Return the [start, end) local-month bounds for the dashboard month.

    The window is resolved in the configured local time zone and expressed
    as aware datetimes: midnight of the first day of the month (inclusive)
    through midnight of the first day of the next month (exclusive).
    """
    local_today = timezone.localtime().date()
    month_start = timezone.make_aware(
        datetime.combine(local_today.replace(day=1), time.min)
    )
    next_month_start = (month_start + timedelta(days=32)).replace(day=1)
    return month_start, next_month_start


def dashboard_metrics() -> DashboardMetrics:
    """Compute the aggregated figures for the Administrator dashboard."""
    month_start, next_month_start = _current_month_window()
    monthly_sales: QuerySet[Sale] = Sale.objects.filter(
        created_at__gte=month_start,
        created_at__lt=next_month_start,
    )
    aggregation = monthly_sales.aggregate(
        count=Count("id"),
        total=Sum("total", output_field=DecimalField(decimal_places=2)),
    )
    sales_total = aggregation["total"] or Decimal("0.00")
    active_clients = Client.objects.filter(is_active=True).count()
    active_products = Product.objects.filter(is_active=True).count()
    return DashboardMetrics(
        sales_count=aggregation["count"],
        sales_total=sales_total,
        active_clients=active_clients,
        active_products=active_products,
    )
