"""Regression tests for the receipt-year boundary (sales hardening ticket 02B).

The ``ReceiptSequence`` row a Sale consumes is chosen by the calendar year of
its creation instant in the business time zone (``America/Bogota``), never by
the server's UTC year. A sale at 23:59:59 on 31 December therefore consumes
the closing year's sequence even though its UTC instant already belongs to
1 January, and a sale at 00:00:01 on 1 January starts the new year's
independent sequence.

``Sale.created_at`` is ``auto_now_add``, so the tests freeze
``django.utils.timezone.now`` - the exact seam the field reads - with a UTC
instant, the way Django itself yields it. Building the instants from the
explicit business zone and pinning the active zone means a ``TIME_ZONE``
drift fails here instead of silently moving the annual restart, which
``AGENTS.md`` calls out as the guardrail for this contract.
"""

import datetime
from dataclasses import dataclass
from unittest.mock import patch
from zoneinfo import ZoneInfo

import pytest
from django.utils import timezone

from apps.accounts.models import User
from apps.accounts.tests.factories import VendorFactory
from apps.customers.models import Client
from apps.customers.tests.factories import ClientFactory
from apps.pricing.services import add_pricelist_item
from apps.products.models import Product
from apps.products.tests.factories import ProductFactory
from apps.sales.models import ReceiptSequence, Sale
from apps.sales.services import register_sale
from apps.sales.tests.armed_cart import arm_sale_cart

BOGOTA = ZoneInfo("America/Bogota")
UNIT_PRICE = 1500

#: 31 December 2026 at 23:59:59 in the business zone. In UTC this is already
#: 1 January 2027, which is exactly what the boundary test must catch.
LAST_SECOND_OF_2026 = datetime.datetime(2026, 12, 31, 23, 59, 59, tzinfo=BOGOTA)
#: 1 January 2027 at 00:00:01 in the business zone.
FIRST_SECOND_OF_2027 = datetime.datetime(2027, 1, 1, 0, 0, 1, tzinfo=BOGOTA)


@dataclass(frozen=True)
class PricedLine:
    """A Vendor, an active Client and one Product priced for that Client."""

    vendor: User
    client: Client
    product: Product


@pytest.fixture
def priced_line() -> PricedLine:
    """Build the minimal world ``register_sale`` needs, shared by this module."""
    client = ClientFactory()
    product = ProductFactory()
    add_pricelist_item(client.price_list, product, UNIT_PRICE)
    return PricedLine(vendor=VendorFactory(), client=client, product=product)


def _register_at(moment: datetime.datetime, *, line: PricedLine) -> Sale:
    """Register a one-line Sale whose creation instant is exactly ``moment``.

    The instant is handed to ``django.utils.timezone.now`` as UTC, the shape
    Django stores and returns; the service must convert it to the business
    zone before choosing the sequence year.

    Args:
        moment: The business-zone instant the Sale is created at.
        line: The Vendor, Client and Product of the single line.

    Returns:
        The registered Sale, with its Receipt.
    """
    utc_moment = moment.astimezone(datetime.UTC)
    with patch("django.utils.timezone.now", return_value=utc_moment):
        return register_sale(
            actor=line.vendor,
            client=line.client,
            items=[{"product": line.product, "quantity": 1}],
        )


@pytest.mark.django_db
class TestReceiptYearBoundary:
    """The annual sequence restarts at local midnight, not at UTC midnight."""

    def test_receipt_year_when_resolving_should_use_the_business_time_zone(
        self,
    ) -> None:
        """The boundary is America/Bogota, not merely whatever offset is set."""
        assert timezone.get_current_timezone().key == "America/Bogota"

    def test_register_when_sold_at_2359_on_december_31_should_use_closing_year(
        self,
        priced_line: PricedLine,
    ) -> None:
        """23:59:59 on 31 December consumes the year that is ending."""
        sale = _register_at(LAST_SECOND_OF_2026, line=priced_line)

        # The stored instant is already in 2027 in UTC; the sequence must
        # still follow the business calendar.
        assert sale.created_at.astimezone(datetime.UTC).year == 2027
        assert sale.receipt.number == "2026-00001"
        assert ReceiptSequence.objects.get(year=2026).last_number == 1
        assert not ReceiptSequence.objects.filter(year=2027).exists()

    def test_register_when_sold_at_0001_on_january_1_should_use_new_year(
        self,
        priced_line: PricedLine,
    ) -> None:
        """00:00:01 on 1 January consumes the new year's first number."""
        sale = _register_at(FIRST_SECOND_OF_2027, line=priced_line)

        assert sale.receipt.number == "2027-00001"
        assert ReceiptSequence.objects.get(year=2027).last_number == 1
        assert not ReceiptSequence.objects.filter(year=2026).exists()

    def test_register_when_crossing_boundary_should_keep_sequences_independent(
        self,
        priced_line: PricedLine,
    ) -> None:
        """Late-December sales never consume or reuse the new year's numbers."""
        closing_year_sales = [
            _register_at(LAST_SECOND_OF_2026, line=priced_line) for _ in range(2)
        ]
        new_year_sale = _register_at(FIRST_SECOND_OF_2027, line=priced_line)

        assert [sale.receipt.number for sale in closing_year_sales] == [
            "2026-00001",
            "2026-00002",
        ]
        assert new_year_sale.receipt.number == "2027-00001"
        assert ReceiptSequence.objects.get(year=2026).last_number == 2
        assert ReceiptSequence.objects.get(year=2027).last_number == 1

    def test_confirm_when_sold_on_december_31_should_use_closing_year(self) -> None:
        """The confirmation view keeps the same boundary as the service."""
        utc_moment = LAST_SECOND_OF_2026.astimezone(datetime.UTC)
        # Sign-in and cart arming share the frozen clock, so the session is not
        # judged expired against the boundary instant before the view runs.
        with patch("django.utils.timezone.now", return_value=utc_moment):
            setup = arm_sale_cart()
            response = setup.confirm()

        assert response.status_code == 302
        sale = Sale.objects.get()
        assert sale.created_at.astimezone(datetime.UTC).year == 2027
        assert sale.receipt.number == "2026-00001"
