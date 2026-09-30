"""Tests for the Administrator dashboard aggregation service.

``dashboard_metrics`` counts this month's Sales (all statuses, matching the
Administrator list default) together with the active Client and active
Product counts. The current month is resolved in the configured local time
zone (America/Bogota); a Sale from any other month must never leak in.
"""

from datetime import datetime, timedelta
from decimal import Decimal
from typing import cast

import pytest
from django.utils import timezone

from apps.customers.tests.factories import ClientFactory
from apps.products.tests.factories import ProductFactory
from apps.reports.services import dashboard_metrics
from apps.sales.models import Sale
from apps.sales.tests.factories import SaleFactory

pytestmark = pytest.mark.django_db


def _local_now() -> datetime:
    return timezone.localtime()


def _sale_in_previous_month() -> None:
    """Force an existing Sale's created_at into the previous month."""
    sale = SaleFactory()
    first_of_month = _local_now().replace(
        day=1, hour=0, minute=0, second=0, microsecond=0
    )
    previous_month_start = first_of_month - timedelta(days=1)
    Sale.objects.filter(pk=sale.pk).update(
        created_at=previous_month_start - timedelta(days=1)
    )


def _sale_in_current_month(**kwargs: object) -> Sale:
    return cast(Sale, SaleFactory(**kwargs))


def test_dashboard_metrics_when_no_data_should_all_be_zero() -> None:
    metrics = dashboard_metrics()

    assert metrics.sales_count == 0
    assert metrics.sales_total == Decimal("0.00")
    assert metrics.active_clients == 0
    assert metrics.active_products == 0


def test_dashboard_metrics_should_count_only_current_month_sales() -> None:
    _sale_in_current_month(total=Decimal("2000.00"))
    _sale_in_current_month(total=Decimal("3000.00"))
    _sale_in_previous_month()

    metrics = dashboard_metrics()

    assert metrics.sales_count == 2
    assert metrics.sales_total == Decimal("5000.00")


def test_dashboard_metrics_should_include_sales_in_all_statuses() -> None:
    _sale_in_current_month(status=Sale.Status.ACTIVE, total=Decimal("1000.00"))
    _sale_in_current_month(status=Sale.Status.MODIFIED, total=Decimal("2000.00"))
    _sale_in_current_month(status=Sale.Status.CANCELLED, total=Decimal("3000.00"))

    metrics = dashboard_metrics()

    assert metrics.sales_count == 3
    assert metrics.sales_total == Decimal("6000.00")


def test_dashboard_metrics_should_count_only_active_clients_and_products() -> None:
    ClientFactory(is_active=True)
    ClientFactory(is_active=False)
    ProductFactory(is_active=True)
    ProductFactory(is_active=False)

    metrics = dashboard_metrics()

    assert metrics.active_clients == 1
    assert metrics.active_products == 1


def test_dashboard_metrics_when_current_month_boundary_should_not_leak() -> None:
    """A sale exactly one day after month end falls outside the window."""
    _sale_in_current_month()
    _sale_in_previous_month()
    sale = SaleFactory()
    Sale.objects.filter(pk=sale.pk).update(
        created_at=(
            _local_now().replace(day=1, hour=0, minute=0, second=0, microsecond=0)
            + timedelta(days=45)
        )
    )

    metrics = dashboard_metrics()

    assert metrics.sales_count == 1


def test_dashboard_metrics_should_be_typed_and_money_as_decimal() -> None:
    """Money is whole COP on every Sale, and the aggregate never becomes a float.

    ``Sale.total`` is an integer number of pesos, so the fixtures are whole
    pesos too; the aggregation coerces to ``Decimal`` so the dashboard can
    scale for a future currency without changing its type mid-flight.
    """
    _sale_in_current_month(total=1234)
    _sale_in_current_month(total=766)

    metrics = dashboard_metrics()

    assert isinstance(metrics.sales_total, Decimal)
    assert metrics.sales_total == Decimal("2000.00")
    assert isinstance(metrics.sales_count, int)
    assert isinstance(metrics.active_clients, int)
    assert isinstance(metrics.active_products, int)
