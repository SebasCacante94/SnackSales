"""Tests for the post-login dashboard hub (accounts:dashboard).

The hub is a single URL (``/panel/``) that renders either the
Administrator dashboard (role: active superuser or Administrador group)
with cross-domain metrics and the module grid, or the Vendor operational
workspace with permission-driven quick actions. Global aggregate metrics
must never be exposed to a Vendor who merely holds an extra permission.
"""

from unittest import mock

import pytest
from django.contrib.auth.models import Permission
from django.test import Client
from django.urls import reverse

from apps.accounts.models import User, UserPermissionOverride
from apps.accounts.navigation import ADMIN_MODULE_NAV, can_access_admin_dashboard
from apps.accounts.tests.factories import AdministratorFactory, UserFactory
from apps.sales.tests.factories import SaleFactory

PASSWORD = "password123"

pytestmark = pytest.mark.django_db


def _login(django_client: Client, email: str) -> None:
    assert django_client.login(email=email, password=PASSWORD)


class TestAdminDashboard:
    def test_administrator_sees_metrics(self) -> None:
        SaleFactory()
        SaleFactory()

        admin = AdministratorFactory()
        client = Client()
        _login(client, admin.email)

        response = client.get(reverse("accounts:dashboard"))

        assert response.status_code == 200
        content = response.content.decode()
        assert "Panel de administraci" in content
        assert "Importe de ventas registradas (incluye anuladas)" in content
        assert "Ventas registradas (incluye anuladas)" in content
        assert "Clientes activos" in content
        assert "Productos activos" in content

    def test_administrator_sees_no_vendor_quick_actions(self) -> None:
        admin = AdministratorFactory()
        client = Client()
        _login(client, admin.email)

        response = client.get(reverse("accounts:dashboard"))

        content = response.content.decode()
        # The card grid is the Administrator's module catalog, never the
        # Vendor workspace's. Asserting on the rendered page for a label the
        # sidebar also uses no longer says anything - the admin sidebar
        # legitimately links "Mis ventas", which the Administrator reaches
        # after registering a sale - so the grid is read from the context it
        # was rendered from, and the one Vendor-only label that cannot come
        # from the sidebar is checked on the page.
        grid_labels = [item.label for item in response.context["admin_nav"]]
        assert grid_labels == [item.label for item in ADMIN_MODULE_NAV]
        assert "Cartera de clientes" not in content
        assert "Hola," not in content

    def test_usuario_general_sees_vendor_workspace(self, usuario_general: User) -> None:
        client = Client()
        _login(client, usuario_general.email)

        response = client.get(reverse("accounts:dashboard"))

        content = response.content.decode()
        assert "Nueva venta" in content
        assert "Mis ventas" in content

    def test_administrador_group_sees_module_grid(self, administrador: User) -> None:
        client = Client()
        _login(client, administrador.email)

        response = client.get(reverse("accounts:dashboard"))

        content = response.content.decode()
        assert "Usuarios" in content
        assert "Listas de precios" in content
        assert "Auditor" in content
        assert reverse("sales:admin_sales_list") in content

    def test_admin_dashboard_render_fails_silently_when_no_sales(self) -> None:
        """An empty month renders zeroes instead of erroring."""
        admin = AdministratorFactory()
        client = Client()
        _login(client, admin.email)

        response = client.get(reverse("accounts:dashboard"))

        assert response.status_code == 200
        content = response.content.decode()
        assert "Importe de ventas registradas (incluye anuladas)" in content
        assert "$ 0" in content


class TestAdminModuleGridDestinations:
    """The module grid links to real shell screens, every one reachable.

    Since ADR 0014 Django Admin is superuser-only, so a card pointing at an
    ``admin:*`` changelist would send the business Administrator - this
    screen's only audience - to a 403. Each destination is exercised over
    HTTP (dashboard-extension spec seam S1), and the grid keeps following
    effective permissions per item, never announcing a destination the
    Administrator cannot use.
    """

    @pytest.mark.parametrize("url_name", [item.url_name for item in ADMIN_MODULE_NAV])
    def test_module_card_url_responds_200_for_administrator(
        self, administrador: User, url_name: str
    ) -> None:
        client = Client()
        _login(client, administrador.email)

        response = client.get(reverse(url_name))

        assert response.status_code == 200

    def test_revoked_customers_view_hides_clientes_card(
        self, administrador: User
    ) -> None:
        """The grid drops a card whose permission the Administrator lost.

        Asserted on the destination URL, not the label: the "Clientes
        activos" metric card legitimately keeps the word "Clientes" (section
        authorization is a later ticket). The revoke is recorded directly as
        a ``UserPermissionOverride`` because the permission services only
        manage General Users.
        """
        UserPermissionOverride.objects.create(
            user=administrador,
            permission=Permission.objects.get(codename="customers.view"),
        )
        client = Client()
        _login(client, administrador.email)

        response = client.get(reverse("accounts:dashboard"))

        assert reverse("customers:admin_list") not in response.content.decode()


class TestVendorWorkspace:
    def test_usuario_general_sees_operational_nav(self, usuario_general: User) -> None:
        client = Client()
        _login(client, usuario_general.email)

        response = client.get(reverse("accounts:dashboard"))

        content = response.content.decode()
        assert "Nueva venta" in content
        assert "Mis ventas" in content
        assert "Cartera de clientes" in content
        assert "Productos" in content

    def test_usuario_general_does_not_see_aggregate_metrics(
        self, usuario_general: User
    ) -> None:
        SaleFactory()
        SaleFactory()
        client = Client()
        _login(client, usuario_general.email)

        response = client.get(reverse("accounts:dashboard"))

        assert response.status_code == 200
        content = response.content.decode()
        assert "Importe de ventas registradas" not in content
        assert "Clientes activos" not in content
        assert "Panel de administraci" not in content

    def test_user_without_permissions_sees_empty_workspace(self) -> None:
        # A plain UserFactory, not a VendorFactory: the base group grants the
        # operational codenames that drive the workspace, so the Vendor factory
        # can no longer express "a user who may see nothing".
        user = UserFactory()
        client = Client()
        _login(client, user.email)

        response = client.get(reverse("accounts:dashboard"))

        assert response.status_code == 200
        content = response.content.decode()
        assert "Nueva venta" not in content
        assert "Auditoría" not in content

    @mock.patch("apps.accounts.views.dashboard_sections")
    def test_vendor_with_extra_permission_never_computes_metrics(
        self, sections: mock.Mock, usuario_general: User
    ) -> None:
        """An extra catalog permission never turns a Vendor into a metric view.

        The role gate decides the page before any aggregation runs, so the
        composition point that computes the global metrics is never even
        reached on the Vendor branch.
        """
        usuario_general.user_permissions.add(
            *Permission.objects.filter(codename="customers.create")
        )
        client = Client()
        _login(client, usuario_general.email)

        response = client.get(reverse("accounts:dashboard"))

        sections.assert_not_called()
        assert "Importe de ventas registradas" not in response.content.decode()


class TestHubAccessControl:
    def test_anonymous_redirects_to_login(self) -> None:
        response = Client().get(reverse("accounts:dashboard"))

        assert response.status_code == 302
        assert "login" in response.url or "login" in response["Location"]

    def test_inactive_user_is_blocked(self, usuario_general: User) -> None:
        usuario_general.is_active = False
        usuario_general.save()
        client = Client()

        assert client.login(email=usuario_general.email, password=PASSWORD) is False

    def test_administrator_group_inactive_cannot_access_dashboard(
        self, administrador: User
    ) -> None:
        """An inactive Administrador is blocked by the role gate itself; the
        hub then renders the workspace, never the aggregate dashboard.
        """
        administrador.is_active = False

        assert can_access_admin_dashboard(administrador) is False
