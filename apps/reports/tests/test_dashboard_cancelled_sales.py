"""The dashboard's sales KPIs exclude cancelled Sales (AC-20, ADR 0021).

A Sale is excluded by its **current** status, not by the status it had when it
was registered, so the exclusion is retroactive: cancelling yesterday's Sale
today removes it from yesterday's period. The four sales aggregations use the
one ``VALID_SALE_STATUSES`` definition shared with the Vendor Home's day
summary (its identity is pinned in ``apps/sales/tests/test_vendor_day_summary``);
the Administrator sales list and the export keep every status as a historical
record, which is asserted in their own suites.
"""

from datetime import date, timedelta

import pytest

from apps.accounts.tests.factories import VendorFactory
from apps.products.tests.factories import ProductFactory
from apps.reports.services import (
    product_ranking_section,
    sales_section,
    trend_section,
    vendor_ranking_section,
)
from apps.sales.models import Sale
from apps.sales.services import cancel_sale
from apps.sales.tests.factories import SaleFactory, SaleItemFactory
from tests.dates import local_instant

pytestmark = pytest.mark.django_db

#: A pinned reference day, like the rest of the dashboard suite: the previous
#: local day is the Sale's original period, and today is the moment it is
#: cancelled - the retroactive case this module exists to prove.
TODAY = date(2026, 10, 20)


def test_when_cancelled_later_should_leave_the_original_period() -> None:
    """Retroactive exclusion: the original day stops contributing when voided."""
    registered_on = TODAY - timedelta(days=1)
    vendor = VendorFactory()
    product = ProductFactory(name="Gaseosa")
    sale = SaleFactory(
        vendor=vendor,
        created_at=local_instant(registered_on),
        total=1250,
    )
    SaleItemFactory(sale=sale, product=product, quantity=1, unit_price=1250)

    # Before the cancellation the Sale contributes to its original period.
    assert sales_section("7dias", today=TODAY).count == 1
    before = trend_section("7dias", today=TODAY)
    assert before is not None
    before_bucket = next(b for b in before.buckets if b.day == registered_on)
    assert before_bucket.count == 1
    assert before_bucket.total == 1250
    assert len(vendor_ranking_section("7dias", today=TODAY).rows) == 1
    assert len(product_ranking_section("7dias", today=TODAY).rows) == 1

    cancel_sale(
        sale=sale,
        actor=vendor,
        reason=Sale.CancellationReason.ERROR_AL_REGISTRAR,
    )

    cards = sales_section("7dias", today=TODAY)
    assert cards.count == 0
    assert cards.total == 0
    assert cards.average is None
    after = trend_section("7dias", today=TODAY)
    assert after is not None
    after_bucket = next(b for b in after.buckets if b.day == registered_on)
    assert after_bucket.count == 0
    assert after_bucket.total == 0
    assert vendor_ranking_section("7dias", today=TODAY).rows == ()
    assert product_ranking_section("7dias", today=TODAY).rows == ()
