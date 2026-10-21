"""Dashboard section authorization over HTTP (seam S1).

Every data section of the Administrator dashboard answers to the viewer's
effective permissions, and the two ways a section can be missing are not the
same thing: without the permission the section is absent from the DOM (its
aggregation never ran - asserted on a mock in the ``reports`` module, the same
``assert_not_called`` pattern the dashboard suite already uses), while with the
permission and no data the section is present and empty. Nothing else on the
screen moves: the catalog sections and the module grid keep following their
own codenames, and the sidebar's "Dashboard" entry stays with the role.
"""

from typing import cast
from unittest import mock

import pytest
from django.contrib.auth.models import Permission
from django.http import HttpResponse
from django.urls import reverse

from apps.accounts.models import User, UserPermissionOverride
from apps.accounts.tests.factories import AdministratorFactory
from apps.customers.tests.factories import ClientFactory
from apps.products.tests.factories import ProductFactory
from tests.sessions import screen_markup, signed_in_as

pytestmark = pytest.mark.django_db

#: The copy each section owns, written out rather than imported: a renamed or
#: reworded label must fail here, not pass because both sides moved together.
SALES_COUNT_LABEL = "Ventas registradas (incluye anuladas)"
SALES_AMOUNT_LABEL = "Importe de ventas registradas (incluye anuladas)"
AVERAGE_LABEL = "Valor promedio por venta registrada (incluye anuladas)"
COMPARISON_NOTE = "Variación vs. período anterior equivalente"
CLIENTS_LABEL = "Clientes activos"
PRODUCTS_LABEL = "Productos activos"


def _dashboard(user: User, query: str = "") -> HttpResponse:
    """GET ``/panel/`` as ``user``, with ``query`` appended to the URL."""
    http = signed_in_as(user)
    return cast("HttpResponse", http.get(f"{reverse('accounts:dashboard')}{query}"))


def _revoke(user: User, codename: str) -> None:
    """Record a revoke directly against the catalog permission.

    The permission services only manage General Users, so an Administrator's
    revoke has always been expressed as a ``UserPermissionOverride`` row in
    this suite (dashboard and navigation tests alike).
    """
    UserPermissionOverride.objects.create(
        user=user,
        permission=Permission.objects.get(codename=codename),
    )


def _module_grid(markup: str) -> str:
    """Return just the dashboard's module-grid markup.

    Every destination is also a sidebar entry, so a whole-page check could not
    tell a hidden grid card from a hidden nav item; the grid is everything
    after its own ``Administración`` heading, which no sidebar label spells
    (the sidebar's is uppercase ``ADMINISTRACIÓN``).
    """
    return markup.split("Administración", 1)[1]


class TestSalesSection:
    """``sales.view_all`` decides the sales surface, computation included."""

    @mock.patch("apps.reports.services.sales_section")
    def test_should_not_aggregate_sales_when_sales_view_all_is_revoked(
        self, sales_aggregation: mock.Mock, administrador: User
    ) -> None:
        """Absence happens before the query, not after it (US 3)."""
        _revoke(administrador, "sales.view_all")

        response = _dashboard(administrador)

        assert response.status_code == 200
        sales_aggregation.assert_not_called()
        sections = response.context["sections"]
        assert sections.sales is None
        body = screen_markup(response)
        assert SALES_COUNT_LABEL not in body
        assert SALES_AMOUNT_LABEL not in body
        # The comparison and the average are part of that same section, so
        # neither of them outlives it.
        assert AVERAGE_LABEL not in body
        assert COMPARISON_NOTE not in body

    def test_should_hide_sales_sections_and_their_module_card_when_revoked(
        self, administrador: User
    ) -> None:
        """The grid follows the same codename the section follows (US 54).

        The assertion is scoped to the module grid: ``sales:admin_sales_list``
        is also the sidebar's "Ventas" entry, and a whole-page check could not
        tell a missing card from a missing nav item.
        """
        _revoke(administrador, "sales.view_all")

        body = screen_markup(_dashboard(administrador))

        assert SALES_COUNT_LABEL not in body
        assert SALES_AMOUNT_LABEL not in body
        assert reverse("sales:admin_sales_list") not in _module_grid(body)

    def test_should_keep_catalog_sections_and_grid_when_sales_view_all_is_revoked(
        self, administrador: User
    ) -> None:
        """A sales revoke must not take the rest of the screen down with it."""
        _revoke(administrador, "sales.view_all")
        ClientFactory(is_active=True)
        ProductFactory(is_active=True)

        response = _dashboard(administrador)

        sections = response.context["sections"]
        assert sections.clients is not None
        assert sections.clients.count == 1
        assert sections.products is not None
        assert sections.products.count == 1
        body = screen_markup(response)
        assert CLIENTS_LABEL in body
        assert PRODUCTS_LABEL in body
        grid = _module_grid(body)
        assert reverse("customers:admin_list") in grid
        assert reverse("products:admin_list") in grid


class TestCatalogSections:
    """Each catalog card follows its own codename, never a neighbour's."""

    def test_should_hide_exactly_the_clients_card_when_customers_view_is_revoked(
        self, administrador: User
    ) -> None:
        _revoke(administrador, "customers.view")
        ClientFactory(is_active=True)
        ProductFactory(is_active=True)

        response = _dashboard(administrador)

        assert response.context["sections"].clients is None
        body = screen_markup(response)
        assert CLIENTS_LABEL not in body
        assert reverse("customers:admin_list") not in _module_grid(body)
        assert PRODUCTS_LABEL in body
        assert SALES_COUNT_LABEL in body

    def test_should_hide_exactly_the_products_card_when_products_view_is_revoked(
        self, administrador: User
    ) -> None:
        _revoke(administrador, "products.view")
        ClientFactory(is_active=True)
        ProductFactory(is_active=True)

        response = _dashboard(administrador)

        assert response.context["sections"].products is None
        body = screen_markup(response)
        assert PRODUCTS_LABEL not in body
        assert reverse("products:admin_list") not in _module_grid(body)
        assert CLIENTS_LABEL in body
        assert SALES_COUNT_LABEL in body


class TestAbsentVersusEmpty:
    """Missing permission and missing data are two different states on screen.

    The two tests below are the pair: same screen, same section, opposite
    answers to "why are there no numbers here?".
    """

    def test_authorized_section_without_data_should_render_its_empty_state(
        self, administrador: User
    ) -> None:
        response = _dashboard(administrador)

        sections = response.context["sections"]
        assert sections.sales is not None
        assert sections.sales.count == 0
        assert sections.sales.total == 0
        body = screen_markup(response)
        assert SALES_COUNT_LABEL in body
        assert SALES_AMOUNT_LABEL in body
        assert AVERAGE_LABEL in body
        assert COMPARISON_NOTE in body
        assert "$ 0" in body

    def test_unauthorized_section_should_be_absent_from_the_dom(
        self, administrador: User
    ) -> None:
        _revoke(administrador, "sales.view_all")

        response = _dashboard(administrador)

        assert response.context["sections"].sales is None
        body = screen_markup(response)
        assert SALES_COUNT_LABEL not in body
        assert SALES_AMOUNT_LABEL not in body
        assert AVERAGE_LABEL not in body
        assert COMPARISON_NOTE not in body
        assert "$ 0" not in body


class TestPeriodSelector:
    """The selector exists to move the sales figures, so it goes with them."""

    def test_should_disappear_when_the_sales_section_does(
        self, administrador: User
    ) -> None:
        """No sales section means every chip would be a no-op (dead markup)."""
        _revoke(administrador, "sales.view_all")

        body = screen_markup(_dashboard(administrador))

        assert "Período de las métricas" not in body

    def test_should_stay_for_an_administrator_with_every_permission(
        self,
    ) -> None:
        """The other half of the pair: authorized sales keeps its selector."""
        body = screen_markup(_dashboard(cast(User, AdministratorFactory())))

        assert "Período de las métricas" in body


class TestSidebarDashboardEntryIsRoleGated:
    """The hub link belongs to the role; every other entry to its permission."""

    def test_should_survive_a_sales_view_all_revoke(self, administrador: User) -> None:
        _revoke(administrador, "sales.view_all")

        content = _dashboard(administrador).content.decode()

        assert 'data-nav-name="accounts:dashboard"' in content
        # The rest of the sidebar keeps answering to effective permissions.
        assert 'data-nav-name="sales:admin_sales_list"' not in content
        assert 'data-nav-name="customers:admin_list"' in content
