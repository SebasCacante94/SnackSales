"""The dashboard's section-authorization composition point (seam S2).

``dashboard_sections`` is the single place that receives the User and the
period, reads their effective permissions exactly once, and only then decides
which sections exist. A section whose permission is missing is never computed
- its aggregation is not even invoked - while a section the User is allowed to
see that simply has no data comes back present and zeroed: absent and empty
are different states, never two spellings of "no numbers".

Permission gating is the half the screen cannot show on its own, so it is
asserted here on the typed result (and on a mock for the aggregation that must
not run); the rendered half lives in the Dashboard's HTTP suite.
"""

from datetime import date, timedelta
from unittest import mock

import pytest
from django.utils import timezone

from apps.accounts.permissions import CATALOG_CODENAMES, get_effective_permissions
from apps.accounts.tests.factories import AdministratorFactory
from apps.customers.tests.factories import ClientFactory
from apps.products.tests.factories import ProductFactory
from apps.reports import services
from apps.reports.services import (
    CLIENTS_SECTION_PERMISSION,
    PERIOD_CHOICES,
    PRODUCTS_SECTION_PERMISSION,
    SALES_SECTION_PERMISSION,
    dashboard_sections,
)
from apps.sales.tests.factories import SaleFactory
from tests.dates import local_instant
from tests.permissions import revoke_permission

pytestmark = pytest.mark.django_db

ALL_PERIODS = [choice.slug for choice in PERIOD_CHOICES]


def test_sections_with_every_permission_should_return_every_section() -> None:
    # The Sale rides on this very Client, so each catalog count is exactly 1.
    client = ClientFactory(is_active=True)
    SaleFactory(total=1250, client=client)
    ProductFactory(is_active=True)

    sections = dashboard_sections(AdministratorFactory())

    assert sections.sales is not None
    assert sections.sales.count == 1
    assert sections.sales.total == 1250
    assert sections.clients is not None
    assert sections.clients.count == 1
    assert sections.products is not None
    assert sections.products.count == 1


def test_sections_when_view_all_is_revoked_should_omit_sales_not_aggregate() -> None:
    """A missing permission removes the section *before* any query runs.

    The catalog sections are computed on their own permissions, so losing the
    global sales view must not take them down with it.
    """
    administrator = AdministratorFactory()
    revoke_permission(administrator, "sales.view_all")
    ClientFactory(is_active=True)

    with mock.patch("apps.reports.services.sales_section") as sales_aggregation:
        sections = dashboard_sections(administrator)

    sales_aggregation.assert_not_called()
    assert sections.sales is None
    assert sections.clients is not None
    assert sections.clients.count == 1
    assert sections.products is not None


def test_sections_when_view_all_is_revoked_should_not_aggregate_the_trend() -> None:
    """The trend is a sales figure: it shares the gate, it opens no new one."""
    administrator = AdministratorFactory()
    revoke_permission(administrator, "sales.view_all")
    SaleFactory(total=1250)

    with mock.patch("apps.reports.services.trend_section") as trend_aggregation:
        sections = dashboard_sections(administrator)

    trend_aggregation.assert_not_called()
    assert sections.trend is None


def test_sections_when_the_period_holds_one_day_should_omit_the_trend() -> None:
    """``hoy`` is a single point, so the period itself leaves the trend out.

    The cards of that same period are unaffected: the window exists for
    them whether or not a chart can be drawn over it.
    """
    SaleFactory(total=1250)

    sections = dashboard_sections(AdministratorFactory(), "hoy")

    assert sections.trend is None
    assert sections.sales is not None
    assert sections.sales.count == 1


@pytest.mark.parametrize("period", ["7dias", "mes"])
def test_sections_when_the_period_holds_a_trend_should_return_it(period: str) -> None:
    # Pinned: on the 1st of a month "mes" holds a single day, which is no
    # trend at all - the rule the omission test above covers - and the Sale
    # lands inside the pinned window rather than "whenever this ran".
    pinned = date(2026, 10, 20)
    SaleFactory(created_at=local_instant(pinned - timedelta(days=2)), total=1250)

    with mock.patch("apps.reports.services.timezone.localdate", return_value=pinned):
        sections = dashboard_sections(AdministratorFactory(), period)

    assert sections.trend is not None
    assert sections.trend.has_sales is True


def test_sections_when_customers_view_is_revoked_should_omit_only_clients() -> None:
    administrator = AdministratorFactory()
    revoke_permission(administrator, "customers.view")
    SaleFactory(total=2000)
    ProductFactory(is_active=True)

    with mock.patch("apps.reports.services.clients_section") as clients_aggregation:
        sections = dashboard_sections(administrator)

    clients_aggregation.assert_not_called()
    assert sections.clients is None
    assert sections.sales is not None
    assert sections.sales.count == 1
    assert sections.products is not None
    assert sections.products.count == 1


def test_sections_when_products_view_is_revoked_should_omit_only_products() -> None:
    administrator = AdministratorFactory()
    revoke_permission(administrator, "products.view")
    # The Sale rides on this very Client, so the active Client count is 1.
    client = ClientFactory(is_active=True)
    SaleFactory(total=3000, client=client)

    with mock.patch("apps.reports.services.products_section") as products_aggregation:
        sections = dashboard_sections(administrator)

    products_aggregation.assert_not_called()
    assert sections.products is None
    assert sections.sales is not None
    assert sections.sales.count == 1
    assert sections.clients is not None
    assert sections.clients.count == 1


def test_sections_when_authorized_but_empty_should_return_zeroes_not_absence() -> None:
    """Authorized with no data is a present, zeroed section - not ``None``.

    The other half of the distinction (no permission = ``None`` = nothing in
    the DOM) is asserted above and on the rendered screen in the Dashboard's
    HTTP suite.
    """
    sections = dashboard_sections(AdministratorFactory())

    assert sections.sales is not None
    assert sections.sales.count == 0
    assert sections.sales.total == 0
    assert sections.clients is not None
    assert sections.clients.count == 0
    assert sections.products is not None
    assert sections.products.count == 0


def test_sections_when_user_is_inactive_should_return_no_sections() -> None:
    """Deactivated accounts read nothing, whatever groups they still hold."""
    administrator = AdministratorFactory(is_active=False)

    with mock.patch("apps.reports.services.sales_section") as sales_aggregation:
        sections = dashboard_sections(administrator)

    sales_aggregation.assert_not_called()
    assert sections.sales is None
    assert sections.clients is None
    assert sections.products is None
    assert sections.trend is None


def test_sections_should_read_the_effective_permissions_exactly_once() -> None:
    """One permission read feeds every section decision (ticket 03).

    Reading them per section would multiply the query cost of the screen for
    no extra information: the state cannot change between two reads inside one
    synchronous request.
    """
    administrator = AdministratorFactory()

    with mock.patch.object(
        services,
        "get_effective_permissions",
        wraps=services.get_effective_permissions,
    ) as evaluate:
        dashboard_sections(administrator, "hoy")

    evaluate.assert_called_once_with(administrator)


def test_sections_when_permissions_are_handed_over_should_not_read_them_again() -> None:
    """The view reads them once and feeds the composition point (ticket 07).

    Handing the set over is the same decision made from the same state: the
    sections it produces must be the sections the composition point would have
    computed itself, so a page load pays for one read instead of two.
    """
    administrator = AdministratorFactory()
    effective = get_effective_permissions(administrator)

    with mock.patch.object(services, "get_effective_permissions") as evaluate:
        handed_over = dashboard_sections(administrator, "hoy", effective=effective)

    evaluate.assert_not_called()
    assert handed_over == dashboard_sections(administrator, "hoy")


def test_sections_when_the_handed_over_user_is_inactive_should_be_empty() -> None:
    """A handed-over set is never a way around the inactive-account gate.

    The composition point empties the permissions of an inactive account
    before deciding, whether it read them itself or received them - a
    deactivated account holds no sections at all.
    """
    administrator = AdministratorFactory()
    effective = get_effective_permissions(administrator)
    administrator.is_active = False

    with mock.patch("apps.reports.services.sales_section") as sales_aggregation:
        sections = dashboard_sections(administrator, "hoy", effective=effective)

    sales_aggregation.assert_not_called()
    assert sections.sales is None
    assert sections.clients is None
    assert sections.products is None


def test_sections_permission_matrix_should_only_name_catalog_codenames() -> None:
    """The matrix may not invent permissions or lean on group names (US 2-3)."""
    for codename in (
        SALES_SECTION_PERMISSION,
        CLIENTS_SECTION_PERMISSION,
        PRODUCTS_SECTION_PERMISSION,
    ):
        assert codename in CATALOG_CODENAMES


@pytest.mark.parametrize("period", ALL_PERIODS)
def test_catalog_sections_when_period_changes_should_keep_the_snapshot(
    period: str,
) -> None:
    """Active Client/Product counts are instantaneous, never a window.

    The Sales ride on a deactivated Client, so a window full of history can
    never make the active count move: what the cards show is today's catalog.
    """
    ClientFactory(is_active=True)
    ClientFactory(is_active=False)
    ProductFactory(is_active=True)
    ProductFactory(is_active=False)
    historical_client = ClientFactory(is_active=False)
    SaleFactory(
        created_at=local_instant(timezone.localdate() - timedelta(days=45)),
        client=historical_client,
    )
    SaleFactory(
        created_at=local_instant(timezone.localdate()),
        client=historical_client,
    )

    sections = dashboard_sections(AdministratorFactory(), period)

    assert sections.clients is not None
    assert sections.clients.count == 1
    assert sections.products is not None
    assert sections.products.count == 1
