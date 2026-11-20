"""Tests for the Vendor Home's personal day summary (vendor-home ticket 03).

``vendor_day_summary`` is the read behind the "Resumen de hoy" card: the
Vendor's own Sales created in the current local day of ``America/Bogota``,
with the cancelled ones reported separately instead of counted. This module
owns the date/status matrix at the service seam; the card itself is pinned at
the HTTP seam by ``apps/accounts/tests/test_vendor_home_summary.py``.

The window is placed through ``tests.dates.local_instant`` so every boundary
case is expressed in business-local time, and Sales are built with
``SaleFactory`` - no hand-rolled sale setup (AGENTS.md section 11).
"""

from __future__ import annotations

from datetime import date, timedelta
from unittest.mock import patch

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from apps.accounts.tests.factories import VendorFactory
from apps.sales.models import VALID_SALE_STATUSES, Sale
from apps.sales.services import (
    VENDOR_DAY_STATUSES,
    VendorDaySummary,
    vendor_day_summary,
)
from apps.sales.tests.factories import SaleFactory
from tests.dates import local_instant

pytestmark = pytest.mark.django_db


def test_valid_sale_statuses_should_share_one_definition() -> None:
    """The dashboard and the Vendor summary cannot drift onto two status sets.

    ``VALID_SALE_STATUSES`` lives in the model module because it is domain
    vocabulary, not a reporting detail; ``VENDOR_DAY_STATUSES`` is the
    compatibility alias the Vendor Home already used.
    """
    assert VENDOR_DAY_STATUSES is VALID_SALE_STATUSES
    # Identity, not merely equality: a second equal tuple would still be two
    # definitions, which is exactly what the shared constant removes.
    assert VALID_SALE_STATUSES == (Sale.Status.ACTIVE, Sale.Status.MODIFIED)


class TestVendorDaySummary:
    """The service counts valid Sales and reports cancelled ones separately."""

    def test_when_sales_are_active_and_modified_should_count_their_current_totals(
        self,
    ) -> None:
        vendor = VendorFactory()
        today = timezone.localdate()
        SaleFactory(
            vendor=vendor,
            status=Sale.Status.ACTIVE,
            total=1000,
            created_at=local_instant(today, 9),
        )
        SaleFactory(
            vendor=vendor,
            status=Sale.Status.MODIFIED,
            total=2500,
            created_at=local_instant(today, 10),
        )

        summary = vendor_day_summary(vendor, today=today)

        assert summary == VendorDaySummary(count=2, total=3500, cancelled_count=0)

    def test_when_a_sale_belongs_to_another_vendor_should_not_be_counted(
        self,
    ) -> None:
        vendor = VendorFactory()
        other_vendor = VendorFactory()
        today = timezone.localdate()
        SaleFactory(
            vendor=other_vendor,
            status=Sale.Status.ACTIVE,
            total=7000,
            created_at=local_instant(today, 12),
        )

        summary = vendor_day_summary(vendor, today=today)

        assert summary == VendorDaySummary(count=0, total=0, cancelled_count=0)

    def test_when_a_sale_is_at_2359_should_count_it_in_the_local_day(self) -> None:
        vendor = VendorFactory()
        today = timezone.localdate()
        SaleFactory(
            vendor=vendor,
            status=Sale.Status.ACTIVE,
            total=1500,
            created_at=local_instant(today, 23, 59),
        )

        summary = vendor_day_summary(vendor, today=today)

        assert summary.count == 1
        assert summary.total == 1500

    def test_when_a_sale_is_at_0001_next_day_should_not_count_it(self) -> None:
        vendor = VendorFactory()
        today = timezone.localdate()
        SaleFactory(
            vendor=vendor,
            status=Sale.Status.ACTIVE,
            total=1500,
            created_at=local_instant(today + timedelta(days=1), 0, 1),
        )

        summary = vendor_day_summary(vendor, today=today)

        assert summary == VendorDaySummary(count=0, total=0, cancelled_count=0)

    def test_when_a_sale_created_yesterday_was_modified_today_should_not_count_it(
        self,
    ) -> None:
        vendor = VendorFactory()
        today = timezone.localdate()
        SaleFactory(
            vendor=vendor,
            status=Sale.Status.MODIFIED,
            total=2500,
            created_at=local_instant(today - timedelta(days=1), 12),
        )

        summary = vendor_day_summary(vendor, today=today)

        assert summary == VendorDaySummary(count=0, total=0, cancelled_count=0)

    def test_when_a_sale_created_today_is_cancelled_should_only_report_the_note(
        self,
    ) -> None:
        vendor = VendorFactory()
        today = timezone.localdate()
        SaleFactory(
            vendor=vendor,
            status=Sale.Status.CANCELLED,
            total=9000,
            created_at=local_instant(today, 11),
        )

        summary = vendor_day_summary(vendor, today=today)

        assert summary == VendorDaySummary(count=0, total=0, cancelled_count=1)

    def test_when_today_has_valid_and_cancelled_sales_should_exclude_the_cancelled(
        self,
    ) -> None:
        vendor = VendorFactory()
        today = timezone.localdate()
        SaleFactory(
            vendor=vendor,
            status=Sale.Status.ACTIVE,
            total=1250,
            created_at=local_instant(today, 9),
        )
        SaleFactory(
            vendor=vendor,
            status=Sale.Status.CANCELLED,
            total=8000,
            created_at=local_instant(today, 10),
        )

        summary = vendor_day_summary(vendor, today=today)

        assert summary == VendorDaySummary(count=1, total=1250, cancelled_count=1)

    def test_when_a_sale_created_yesterday_was_cancelled_today_should_not_appear(
        self,
    ) -> None:
        vendor = VendorFactory()
        today = timezone.localdate()
        SaleFactory(
            vendor=vendor,
            status=Sale.Status.CANCELLED,
            total=8000,
            created_at=local_instant(today - timedelta(days=1), 12),
        )

        summary = vendor_day_summary(vendor, today=today)

        assert summary == VendorDaySummary(count=0, total=0, cancelled_count=0)

    def test_when_there_are_no_sales_should_return_zeroes(self) -> None:
        vendor = VendorFactory()
        today = timezone.localdate()

        summary = vendor_day_summary(vendor, today=today)

        assert summary == VendorDaySummary(count=0, total=0, cancelled_count=0)

    def test_when_today_is_omitted_should_use_the_local_day(self) -> None:
        vendor = VendorFactory()
        today = date(2026, 11, 6)
        SaleFactory(
            vendor=vendor,
            status=Sale.Status.ACTIVE,
            total=1250,
            created_at=local_instant(today, 12),
        )

        with patch("apps.sales.services.timezone.localdate", return_value=today):
            summary = vendor_day_summary(vendor)

        assert summary.count == 1
        assert summary.total == 1250

    def test_should_resolve_the_summary_in_one_aggregate_query(self) -> None:
        vendor = VendorFactory()
        today = timezone.localdate()
        SaleFactory(
            vendor=vendor,
            status=Sale.Status.ACTIVE,
            total=1250,
            created_at=local_instant(today, 9),
        )

        with CaptureQueriesContext(connection) as queries:
            vendor_day_summary(vendor, today=today)

        assert len(queries) == 1
