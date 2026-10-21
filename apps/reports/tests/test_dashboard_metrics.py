"""Tests for the dashboard's aggregation functions.

Each section of the dashboard is computed by its own function -
``sales_section`` (Sales of the selected period's window, all statuses,
matching the Administrator list default), ``clients_section`` and
``products_section`` (the active catalog counts) - and only the authorized
ones are invoked by the composition point (``dashboard_sections``, covered in
``test_dashboard_sections.py``). Windows are resolved in the configured local
time zone (America/Bogota), so a Sale from outside the window - or from the
wrong side of a local midnight - must never leak in.

What each figure *means* on screen is asserted in the Dashboard's HTTP suite;
what each one *computes* is asserted here.
"""

from datetime import UTC, datetime, timedelta
from typing import cast

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from apps.customers.tests.factories import ClientFactory
from apps.products.tests.factories import ProductFactory
from apps.reports.services import (
    PERIOD_CHOICES,
    clients_section,
    products_section,
    sales_section,
)
from apps.sales.models import Sale
from apps.sales.tests.factories import SaleFactory
from tests.dates import local_instant

pytestmark = pytest.mark.django_db

ALL_PERIODS = [choice.slug for choice in PERIOD_CHOICES]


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


def test_sections_when_no_data_should_all_be_zero() -> None:
    sales = sales_section()
    clients = clients_section()
    products = products_section()

    assert sales.count == 0
    assert sales.total == 0
    assert clients.count == 0
    assert products.count == 0


def test_sales_section_should_count_only_current_month_sales() -> None:
    _sale_in_current_month(total=2000)
    _sale_in_current_month(total=3000)
    _sale_in_previous_month()

    sales = sales_section()

    assert sales.count == 2
    assert sales.total == 5000


def test_sales_section_should_include_sales_in_all_statuses() -> None:
    _sale_in_current_month(status=Sale.Status.ACTIVE, total=1000)
    _sale_in_current_month(status=Sale.Status.MODIFIED, total=2000)
    _sale_in_current_month(status=Sale.Status.CANCELLED, total=3000)

    sales = sales_section()

    assert sales.count == 3
    assert sales.total == 6000


def test_catalog_sections_should_count_only_active_clients_and_products() -> None:
    ClientFactory(is_active=True)
    ClientFactory(is_active=False)
    ProductFactory(is_active=True)
    ProductFactory(is_active=False)

    assert clients_section().count == 1
    assert products_section().count == 1


def test_sales_section_when_current_month_boundary_should_not_leak() -> None:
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

    assert sales_section().count == 1


def test_sections_should_be_typed_and_money_as_whole_pesos() -> None:
    """Money stays a whole-peso ``int``: the type the ``money`` filter renders.

    ``Sale.total`` is an integer number of pesos (BR-021), so its sum is one
    too - the same contract ``apps.sales.templatetags.money`` accepts
    (``Price`` is ``int | str``) and the one the Administrator sale list
    already feeds that filter with. A ``Decimal`` here would not render as
    money at all: the filter rejects it rather than rounding it.
    """
    _sale_in_current_month(total=1234)
    _sale_in_current_month(total=766)

    sales = sales_section()
    clients = clients_section()
    products = products_section()

    assert isinstance(sales.total, int)
    assert sales.total == 2000
    assert isinstance(sales.count, int)
    assert isinstance(clients.count, int)
    assert isinstance(products.count, int)


def test_sales_section_when_period_is_hoy_should_count_only_the_local_day() -> None:
    """Only today's local day: yesterday's Sale never leaks into "Hoy"."""
    today = timezone.localdate()
    SaleFactory(created_at=local_instant(today), total=1250)
    SaleFactory(created_at=local_instant(today - timedelta(days=1)), total=999_000)

    sales = sales_section("hoy")

    assert sales.count == 1
    assert sales.total == 1250


def test_sales_section_when_0030_local_should_count_the_local_day() -> None:
    """00:30 ``America/Bogota`` is 05:30 UTC of the same business day."""
    today = timezone.localdate()
    just_after_midnight = local_instant(today, hour=0, minute=30)
    SaleFactory(created_at=just_after_midnight, total=700)
    SaleFactory(
        created_at=local_instant(today - timedelta(days=1), hour=23, minute=59),
        total=999_000,
    )

    # The offset the window is built on: the business day starts five hours
    # before UTC's, so an instant in the same UTC day is not the same day.
    as_utc = just_after_midnight.astimezone(UTC)
    assert (as_utc.hour, as_utc.minute) == (5, 30)

    sales = sales_section("hoy")

    assert sales.count == 1
    assert sales.total == 700


def test_sales_section_when_7dias_should_span_the_last_seven_days() -> None:
    """Day minus six is in, day minus seven is out: exactly seven days."""
    today = timezone.localdate()
    SaleFactory(created_at=local_instant(today - timedelta(days=6)), total=600)
    SaleFactory(created_at=local_instant(today - timedelta(days=7)), total=700_000)

    sales = sales_section("7dias")

    assert sales.count == 1
    assert sales.total == 600


def test_sales_section_when_mes_should_keep_the_calendar_month_rule() -> None:
    """The explicit slug is the very window the default argument had."""
    _sale_in_current_month(total=2000)
    _sale_in_previous_month()

    assert sales_section("mes").count == 1
    assert sales_section().count == sales_section("mes").count


def test_sales_section_when_period_has_no_sales_should_be_zero_not_blank() -> None:
    """An empty window answers a count and an amount of 0, never ``None``."""
    for period in ALL_PERIODS:
        sales = sales_section(period)

        assert sales.count == 0
        assert sales.total == 0


def test_aggregations_when_measured_should_stay_within_the_query_budget() -> None:
    """The dashboard sections' own budget (<= 7), counted at the service seam.

    The full GET is hardened separately (dashboard ticket 07), and so is the
    composition point's permission read: what is measured here is the
    aggregation the sections are responsible for, and it must not grow with
    the number of Sale rows either.
    """
    SaleFactory(created_at=local_instant(timezone.localdate()))
    SaleFactory(created_at=local_instant(timezone.localdate(), hour=23))
    ClientFactory(is_active=True)
    ProductFactory(is_active=True)

    with CaptureQueriesContext(connection) as queries:
        sales_section("7dias")
        clients_section()
        products_section()

    assert len(queries) <= 7
