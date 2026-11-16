"""HTTP tests for the Vendor Home "Resumen de hoy" card (vendor-home ticket 03).

The card is rendered by the Vendor branch of ``/panel/`` from the
``vendor_day_summary`` service. This module owns the user-visible contract:
the figures, the empty and cancelled-only states, the note, the whole-card
link, the permission gate (no render and no query) and the query count that
must not grow with the number of Sales. The service's date/status matrix is
pinned by ``apps/sales/tests/test_vendor_day_summary.py``.
"""

from __future__ import annotations

from datetime import timedelta
from typing import cast
from unittest.mock import patch

import pytest
from django.db import connection
from django.test import RequestFactory
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import User
from apps.accounts.permissions import set_user_permission
from apps.accounts.tests.factories import AdminFactory, VendorFactory
from apps.accounts.views import DashboardView
from apps.sales.models import Sale
from apps.sales.tests.factories import SaleFactory
from tests.dates import local_instant
from tests.markup import anchor_with_attribute, page_body
from tests.sessions import hub_body, screen_markup, signed_in_as

pytestmark = pytest.mark.django_db

#: The attribute the summary card carries. Scoped to the card so assertions
#: never pass on the sidebar's or another card's text.
SUMMARY_MARKER = "data-home-summary"
TODAY_URL = f"{reverse('sales:my_sales')}?period=today"

#: The whole Vendor Home GET measured on the reference scenario (an active
#: Vendor holding ``sales.view_own``, with today's Sales): 9 queries -
#: 2 authentication reads, 1 role gate, 3 effective-permission reads, 1
#: blocking-attempt lookup, 1 aggregate summary and the single CompanyLogo
#: read behind ``company_identity()`` (company-identity ticket 02). Recorded by
#: vendor-home ticket 03 (2026-11-06); the non-growth assertion next to it is
#: what detects a per-Sale read.
VENDOR_HOME_QUERY_BASELINE = 9


class TestTodaySummaryCard:
    """The card's figures, states, note and destination."""

    def test_card_when_sales_are_valid_should_show_count_and_money_total(self) -> None:
        vendor = cast(User, VendorFactory())
        SaleFactory(vendor=vendor, status=Sale.Status.ACTIVE, total=1250)
        SaleFactory(vendor=vendor, status=Sale.Status.MODIFIED, total=410750)

        anchor = anchor_with_attribute(hub_body(vendor), SUMMARY_MARKER)

        assert "Resumen de hoy" in anchor
        assert "2 ventas" in anchor
        assert "$ 412.000" in anchor

    def test_card_when_one_sale_is_valid_should_use_the_singular_count(self) -> None:
        vendor = cast(User, VendorFactory())
        SaleFactory(vendor=vendor, status=Sale.Status.ACTIVE, total=1250)

        anchor = anchor_with_attribute(hub_body(vendor), SUMMARY_MARKER)

        assert "1 venta" in anchor
        assert "1 ventas" not in anchor

    def test_card_when_there_are_no_sales_should_show_the_empty_message(self) -> None:
        vendor = cast(User, VendorFactory())

        anchor = anchor_with_attribute(hub_body(vendor), SUMMARY_MARKER)

        assert "Aún no has vendido hoy." in anchor
        assert "$ 0" not in anchor

    def test_card_when_only_cancelled_sales_exist_should_show_empty_message_and_note(
        self,
    ) -> None:
        vendor = cast(User, VendorFactory())
        SaleFactory(vendor=vendor, status=Sale.Status.CANCELLED, total=9000)

        anchor = anchor_with_attribute(hub_body(vendor), SUMMARY_MARKER)

        assert "Aún no has vendido hoy." in anchor
        assert "1 cancelada, no incluida" in anchor
        assert "$ 0" not in anchor
        assert "$ 9.000" not in anchor

    def test_card_when_valid_and_cancelled_sales_exist_should_note_without_adding(
        self,
    ) -> None:
        vendor = cast(User, VendorFactory())
        SaleFactory(vendor=vendor, status=Sale.Status.ACTIVE, total=1250)
        SaleFactory(vendor=vendor, status=Sale.Status.CANCELLED, total=9000)

        anchor = anchor_with_attribute(hub_body(vendor), SUMMARY_MARKER)

        assert "1 venta" in anchor
        assert "$ 1.250" in anchor
        assert "$ 10.250" not in anchor
        assert "1 cancelada, no incluida" in anchor

    def test_card_when_two_sales_are_cancelled_should_pluralize_the_note(self) -> None:
        vendor = cast(User, VendorFactory())
        SaleFactory(vendor=vendor, status=Sale.Status.CANCELLED, total=9000)
        SaleFactory(vendor=vendor, status=Sale.Status.CANCELLED, total=5000)

        anchor = anchor_with_attribute(hub_body(vendor), SUMMARY_MARKER)

        assert "2 canceladas, no incluidas" in anchor

    def test_card_when_a_sale_created_yesterday_is_cancelled_should_not_note_it(
        self,
    ) -> None:
        vendor = cast(User, VendorFactory())
        SaleFactory(
            vendor=vendor,
            status=Sale.Status.CANCELLED,
            total=9000,
            created_at=local_instant(timezone.localdate() - timedelta(days=1), 12),
        )

        anchor = anchor_with_attribute(hub_body(vendor), SUMMARY_MARKER)

        assert "cancelada" not in anchor

    def test_card_when_rendered_should_link_its_whole_area_to_my_sales_today(
        self,
    ) -> None:
        vendor = cast(User, VendorFactory())
        SaleFactory(vendor=vendor, status=Sale.Status.ACTIVE, total=1250)

        anchor = anchor_with_attribute(hub_body(vendor), SUMMARY_MARKER)

        assert anchor.startswith("<a ")
        assert f'href="{TODAY_URL}"' in anchor
        assert "Ver mis ventas de hoy" in anchor
        assert "sr-only" in anchor
        assert "aria-label" not in anchor.split(">", 1)[0]


class TestTodaySummaryPermissions:
    """The summary is hidden and never queried without its permission."""

    def test_summary_when_sales_view_own_is_missing_should_not_render_or_query(
        self,
    ) -> None:
        vendor = cast(User, VendorFactory())
        set_user_permission(vendor, "sales.view_own", grant=False, actor=AdminFactory())

        with patch("apps.accounts.views.vendor_day_summary") as summary:
            body = hub_body(vendor)

        summary.assert_not_called()
        assert SUMMARY_MARKER not in body
        assert "Resumen de hoy" not in body

    def test_summary_when_viewer_is_administrator_should_not_render_or_query(
        self, administrador: User
    ) -> None:
        with patch("apps.accounts.views.vendor_day_summary") as summary:
            body = hub_body(administrador)

        summary.assert_not_called()
        assert SUMMARY_MARKER not in body
        assert "Resumen de hoy" not in body

    def test_summary_when_account_is_inactive_should_not_render_or_query(
        self,
    ) -> None:
        """The view's presentation guard refuses the summary even if reached.

        Django's authentication backend normally redirects an inactive account
        before the view runs (pinned in ``test_vendor_home.py``); invoking the
        view directly isolates the screen's own gate.
        """
        vendor = cast(User, VendorFactory())
        vendor.is_active = False
        vendor.save(update_fields=["is_active"])
        request = RequestFactory().get(reverse("accounts:dashboard"))
        request.user = vendor

        with patch("apps.accounts.views.vendor_day_summary") as summary:
            response = DashboardView.as_view()(request)

        summary.assert_not_called()
        body = page_body(response.content.decode())
        assert response.status_code == 200
        assert "Tu cuenta está inactiva. Contacta a un administrador." in body
        assert SUMMARY_MARKER not in body


class TestTodaySummaryErrorState:
    """A failed aggregate leaves no partial figures on the page."""

    def test_summary_when_the_aggregate_fails_should_render_the_standard_error(
        self,
    ) -> None:
        vendor = cast(User, VendorFactory())
        http = signed_in_as(vendor)
        http.raise_request_exception = False

        with patch(
            "apps.accounts.views.vendor_day_summary",
            side_effect=RuntimeError("summary unavailable"),
        ):
            response = http.get(reverse("accounts:dashboard"))

        body = response.content.decode()
        assert response.status_code == 500
        assert SUMMARY_MARKER not in body
        assert "Resumen de hoy" not in body


class TestTodaySummaryPerformance:
    """One aggregate read whose query count does not grow with the Sales."""

    def test_summary_query_count_when_sales_grow_from_one_to_fifty_should_not_grow(
        self,
    ) -> None:
        vendor = cast(User, VendorFactory())
        SaleFactory(vendor=vendor, status=Sale.Status.ACTIVE, total=1250)
        http = signed_in_as(vendor)
        assert http.get(reverse("accounts:dashboard")).status_code == 200

        with CaptureQueriesContext(connection) as small:
            response = http.get(reverse("accounts:dashboard"))

        assert response.status_code == 200
        for _ in range(49):
            SaleFactory(vendor=vendor, status=Sale.Status.ACTIVE, total=1250)

        with CaptureQueriesContext(connection) as large:
            response = http.get(reverse("accounts:dashboard"))

        assert response.status_code == 200
        assert "Resumen de hoy" in screen_markup(response)
        assert len(small) == VENDOR_HOME_QUERY_BASELINE
        assert len(large) == VENDOR_HOME_QUERY_BASELINE
