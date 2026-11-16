"""The Dashboard's query budget, measured at the HTTP seam (S1).

Opening the Dashboard is a single synchronous GET: the session, the account,
the role gate, the Application Shell sidebar, the module grid, the section
authorization and the six aggregations all run inside it (dashboard-extension
ticket 07). This module pins what that GET costs with the repository's
query-capture pattern (``CaptureQueriesContext`` around the test client), so a
regression - a per-row read in a template, an aggregation that stops being a
grouped query - turns into a red test instead of a screen that competes with
the Vendors' sale registration on the shared workers.

Three figures are pinned, each for a different reason:

- The **metrics sections** (the six sales/catalog aggregations plus the
  inventory section) stay inside their service ceiling of 8 even when counted
  over HTTP, not only at the service seam: a template can add a query the
  service never made.
- The **whole render does not grow with the rows**: the same GET over a small
  and over an inflated scenario costs exactly the same number of queries, on
  the sections and on the whole page. That is what detects a per-record read
  (N+1), which a single-row measurement can never see.
- The **whole GET** stays at most 14 queries, the figure this screen was
  measured at on the reference scenario recorded in :data:`FULL_GET_BUDGET`.

The reference scenario every measurement in this module uses - built by
:func:`_reference_scenario` - is an active non-superuser ``Administrador``
holding the full group baseline with no revokes, ``?periodo=7dias`` (the
period that draws the trend, i.e. the most expensive one), and a database
that already holds Sales, Clients and Products.
"""

from datetime import timedelta

import pytest
from django.db import connection
from django.test import Client as HttpClient
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import User
from apps.accounts.tests.factories import AdministratorFactory, VendorFactory
from apps.customers.tests.factories import ClientFactory
from apps.products.tests.factories import ProductFactory
from apps.sales.tests.factories import SaleFactory, SaleItemFactory
from tests.dates import local_instant
from tests.permissions import revoke_permission
from tests.sessions import signed_in_as

pytestmark = pytest.mark.django_db

#: The period every measurement in this module renders: the one that draws a
#: trend, so the captured figure is the screen's most expensive window and the
#: budget covers the cheaper ones by construction.
REFERENCE_PERIOD_QUERY = "?periodo=7dias"

#: The service ceiling of the dashboard sections (dashboard extension,
#: inventory-admin tickets 09-10): the six sales/catalog aggregations plus the
#: inventory section may not exceed it. The dated 2026-11 amendment reserved
#: the eighth slot for the inventory section, while ticket 09's badge already
#: occupied the seventh as its own count. Ticket 10 makes the Dashboard section
#: produce the same two alert counters in its one grouped statement and hands
#: them to the shell, so the reference page spends seven statements (six
#: aggregations plus the grouped inventory query) and stays inside this
#: ceiling. Counted again over HTTP because the service seam cannot see a
#: query issued while rendering those sections.
METRICS_SECTION_BUDGET = 8

#: The whole-GET objective proposed by the spec, measured - never the other way
#: around - on the reference scenario of this module. The screen measured
#: **12** in 2026-10 (2 authentication reads, 1 role gate, 3 effective-permission
#: reads and 6 sales/catalog aggregations); inventory-admin ticket 09 added the
#: sidebar badge's own count and took it to **13**. Ticket 10 keeps that figure
#: by replacing that badge count with the inventory section's one grouped
#: statement, which supplies the section's three figures and hands its two alert
#: counters to the shell, so the page pays one inventory read rather than two:
#: 2 authentication + 1 role gate + 3 effective-permission + 6 aggregations +
#: 1 inventory section = 13. Company identity ticket 02 adds the single
#: `CompanyLogo` read behind ``company_identity()``, taking the reference page to
#: **14**; the identity read is not a section aggregation, so the section
#: ceiling below is unchanged. Before the dashboard's own single-read
#: optimization the same GET measured **19** (the permission read repeated three
#: times and the role gate twice), which is why the figure is recorded next to
#: its scenario instead of standing alone as a bare number.
FULL_GET_BUDGET = 14

#: The tables the section aggregations read. A captured statement counts as a
#: section query when it names one of them: the session, the account read, the
#: role gate and the permission reads never touch a business table, so the
#: filter separates the screen's data cost from the shell's fixed overhead
#: without parsing SQL. It is a filter, not a parser: an aggregation that one
#: day reads a table outside this tuple would stop being counted here, which is
#: why the whole-GET ceiling of :data:`FULL_GET_BUDGET` also exists - and why
#: adding an aggregation means extending this tuple. The inventory section
#: joins ``inventory_stocklevel``; its statement also names ``products_product``
#: like the catalog count and is still counted once.
SECTION_TABLES = (
    "sales_sale",
    "customers_client",
    "products_product",
    "inventory_stocklevel",
)

#: The table only the inventory aggregation joins. Separated from
#: :data:`SECTION_TABLES` so the module can assert the Dashboard spends one
#: inventory read, not two (the section and the badge share it).
INVENTORY_TABLE = "inventory_stocklevel"


def _dashboard_statements(user: User) -> list[str]:
    """Return every SQL statement one Dashboard GET runs as ``user``.

    The capture wraps only the GET - signing in happens before it - so the
    figure is what one page load costs an already-authenticated session, which
    is what production pays. That boundary is why this does not go through
    ``tests.sessions.dashboard_response``: that helper signs in *and* gets in
    one call, so nothing could wrap the page load alone. The sign-in itself
    is still the shared seam (``signed_in_as``), not a local re-roll.

    Args:
        user: The account to sign in as.

    Returns:
        The SQL of each captured statement, in order.
    """
    http: HttpClient = signed_in_as(user)
    with CaptureQueriesContext(connection) as queries:
        response = http.get(f"{reverse('accounts:dashboard')}{REFERENCE_PERIOD_QUERY}")
    assert response.status_code == 200
    return [query["sql"] for query in queries.captured_queries]


def _section_statements(statements: list[str]) -> list[str]:
    """Return the statements of the metrics sections, per :data:`SECTION_TABLES`."""
    return [sql for sql in statements if any(table in sql for table in SECTION_TABLES)]


def _inventory_statements(statements: list[str]) -> list[str]:
    """Return the statements that only the inventory aggregation can issue."""
    return [sql for sql in statements if INVENTORY_TABLE in sql]


def _scenario(*, sales: int, clients: int, products: int, vendors: int) -> None:
    """Add ``sales`` Sales to the database, spread over the visible week.

    Every Sale carries a line per Product it moved (two, on the scenarios
    that have more than one), and the Sales walk the seven days of the
    reference window, so a per-record read in an aggregation or in a template
    row has rows to multiply by. Called twice by the growth tests - first
    small, then large - which is how the same screen gets measured against two
    volumes.
    """
    today = timezone.localdate()
    product_rows = [ProductFactory(is_active=True) for _ in range(products)]
    client_rows = [ClientFactory(is_active=True) for _ in range(clients)]
    vendor_rows = [VendorFactory() for _ in range(vendors)]
    for index in range(sales):
        sale = SaleFactory(
            client=client_rows[index % clients],
            vendor=vendor_rows[index % vendors],
            # 2 x 1500 + 1 x 1500, the two lines below: the cards' amount and
            # the ranking's amount are the same money, as on the real screen.
            total=4500,
            created_at=local_instant(today - timedelta(days=index % 7), hour=12),
        )
        first_product = product_rows[index % products]
        second_product = product_rows[(index + 1) % products]
        SaleItemFactory(sale=sale, product=first_product, quantity=2)
        # A Sale may hold one line per Product, so a one-product scenario
        # simply has the shorter line.
        if second_product is not first_product:
            SaleItemFactory(sale=sale, product=second_product)


def _reference_scenario() -> None:
    """Populate the database with the data every budget figure is measured on.

    Sales spread over the seven days of the reference window, and more
    Clients, Products and vendors than the top-5 rankings can show, so the
    page being measured is the full one - cards, trend, both rankings and
    the catalog counts - rather than its cheapest possible render.
    """
    _scenario(sales=12, clients=4, products=4, vendors=3)


class TestMetricsSectionBudgetOverHttp:
    """The six aggregations keep their service budget when counted over HTTP."""

    def test_when_measured_over_http_should_stay_within_the_budget(self) -> None:
        _reference_scenario()

        section_sql = _section_statements(_dashboard_statements(AdministratorFactory()))

        assert len(section_sql) <= METRICS_SECTION_BUDGET

    def test_when_the_rows_grow_should_not_cost_more_queries(self) -> None:
        """A per-record read would multiply by the rows, not stay flat.

        The inflated scenario takes the window from 2 Sales to 36 and the
        lines, Clients, Products and vendors along with them: any query
        issued per Sale, per line, per Client or per Product would show up
        as a larger count on the very same screen.
        """
        administrator = AdministratorFactory()
        _scenario(sales=2, clients=1, products=1, vendors=1)
        small = _section_statements(_dashboard_statements(administrator))

        _scenario(sales=34, clients=7, products=7, vendors=5)
        large = _section_statements(_dashboard_statements(administrator))

        assert len(large) == len(small)


class TestWholeRenderBudget:
    """The full GET - authentication, navigation, permissions and shell too."""

    def test_when_the_rows_grow_should_not_cost_more_queries(self) -> None:
        """No N+1 anywhere in the render: the template included."""
        administrator = AdministratorFactory()
        _scenario(sales=2, clients=1, products=1, vendors=1)
        small = _dashboard_statements(administrator)

        _scenario(sales=34, clients=7, products=7, vendors=5)
        large = _dashboard_statements(administrator)

        assert len(large) == len(small)

    def test_when_measured_should_stay_within_its_recorded_budget(self) -> None:
        """The measured figure, pinned as the ceiling it was measured at.

        Measured on the module's reference scenario, so the figure and the
        scenario it claims to protect are the same thing (see
        :data:`FULL_GET_BUDGET` for the breakdown and the pre-optimization
        measurement of 19).
        """
        _reference_scenario()

        statements = _dashboard_statements(AdministratorFactory())

        assert len(statements) <= FULL_GET_BUDGET


class TestInventorySectionBudget:
    """One inventory grouped statement, and none for a viewer who cannot see it."""

    def test_inventory_query_when_holder_should_spend_one_statement(self) -> None:
        """The section and the badge share one read on this page.

        Ticket 09's badge was the shell's first template-tag read. Ticket 10's
        section computes the same two alert counters in its grouped query and
        hands them to the badge, so the page must not pay for both.
        """
        _reference_scenario()

        statements = _dashboard_statements(AdministratorFactory())

        assert len(_inventory_statements(statements)) == 1

    def test_inventory_query_when_view_is_revoked_should_spend_none(self) -> None:
        administrator = AdministratorFactory()
        revoke_permission(administrator, "inventory.view")
        _reference_scenario()

        statements = _dashboard_statements(administrator)

        assert _inventory_statements(statements) == []

    def test_revoked_viewer_when_rows_grow_should_not_cost_more_queries(self) -> None:
        """The non-growth proof holds without the permission too."""
        administrator = AdministratorFactory()
        revoke_permission(administrator, "inventory.view")
        _scenario(sales=2, clients=1, products=1, vendors=1)
        small = _dashboard_statements(administrator)

        _scenario(sales=34, clients=7, products=7, vendors=5)
        large = _dashboard_statements(administrator)

        assert len(large) == len(small)
