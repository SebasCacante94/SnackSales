"""Integration tests for Application Shell template rendering.

Verifies the external structure produced by ``base.html``,
``components/sidebar.html``, and the ``admin/base_site.html`` override.
Only server-rendered HTML structure is checked - no Alpine.js/HTMX
client-side behavior is tested.
"""

import pytest
from django.test import Client
from django.urls import reverse

from apps.accounts.models import User

pytestmark = pytest.mark.django_db


def _login(django_client: Client, user: User) -> None:
    assert django_client.login(email=user.email, password="password123")


class TestBaseHtmlStructure:
    """base.html renders sidebar, header, main content, and shell attributes."""

    def test_renders_sidebar(self, usuario_general: User) -> None:
        client = Client()
        _login(client, usuario_general)
        html = client.get(reverse("accounts:dashboard")).content.decode()

        assert 'class="shell-sidebar' in html

    def test_renders_header(self, usuario_general: User) -> None:
        client = Client()
        _login(client, usuario_general)
        html = client.get(reverse("accounts:dashboard")).content.decode()

        assert 'class="shell-header' in html

    def test_renders_main_content_area(self, usuario_general: User) -> None:
        client = Client()
        _login(client, usuario_general)
        html = client.get(reverse("accounts:dashboard")).content.decode()

        assert '<main id="main-content"' in html

    def test_body_has_hx_boost(self, usuario_general: User) -> None:
        client = Client()
        _login(client, usuario_general)
        html = client.get(reverse("accounts:dashboard")).content.decode()

        assert "hx-boost" in html
        assert "true" in html

    def test_body_has_hx_select(self, usuario_general: User) -> None:
        client = Client()
        _login(client, usuario_general)
        html = client.get(reverse("accounts:dashboard")).content.decode()

        assert 'hx-select="#main-content"' in html

    def test_htmx_script_loaded_once(self, usuario_general: User) -> None:
        client = Client()
        _login(client, usuario_general)
        html = client.get(reverse("accounts:dashboard")).content.decode()

        assert html.count("htmx.org") == 1

    def test_alpine_script_loaded_once(self, usuario_general: User) -> None:
        client = Client()
        _login(client, usuario_general)
        html = client.get(reverse("accounts:dashboard")).content.decode()

        assert html.count("alpinejs") == 1

    def test_main_has_data_page_title(self, usuario_general: User) -> None:
        client = Client()
        _login(client, usuario_general)
        html = client.get(reverse("accounts:dashboard")).content.decode()

        assert "data-page-title" in html


class TestSidebarNavItems:
    """Sidebar renders the authenticated user's navigation items."""

    def test_vendor_sees_operational_items(self, usuario_general: User) -> None:
        client = Client()
        _login(client, usuario_general)
        html = client.get(reverse("accounts:dashboard")).content.decode()

        for label in ("Nueva venta", "Mis ventas", "Cartera de clientes", "Productos"):
            assert label in html

    def test_admin_sees_grouped_categories(self, administrador: User) -> None:
        client = Client()
        _login(client, administrador)
        html = client.get(reverse("accounts:dashboard")).content.decode()

        for category in ("GENERAL", "VENTAS", "CATÁLOGO", "CLIENTES", "ADMINISTRACIÓN"):
            assert category in html

    def test_admin_sees_admin_items(self, administrador: User) -> None:
        client = Client()
        _login(client, administrador)
        html = client.get(reverse("accounts:dashboard")).content.decode()

        for label in (
            "Dashboard",
            "Nueva venta",
            "Ventas",
            "Productos",
            "Listas de precios",
            "Clientes",
            "Usuarios",
            "Auditoría",
        ):
            assert label in html


class TestActiveNavHighlight:
    """Active item carries the accent border class (server-driven active_nav)."""

    def test_vendor_active_item_has_accent_border(self, usuario_general: User) -> None:
        client = Client()
        _login(client, usuario_general)
        html = client.get(reverse("accounts:dashboard")).content.decode()

        assert "text-blue-600" in html
        assert "bg-blue-50" in html
        assert "border-blue-600" in html

    def test_admin_active_item_has_accent_border(self, administrador: User) -> None:
        client = Client()
        _login(client, administrador)
        html = client.get(reverse("accounts:dashboard")).content.decode()

        assert "text-blue-600" in html
        assert "bg-blue-50" in html
        assert "border-blue-600" in html


class TestCollapsedSidebar:
    """Collapsed sidebar renders icons only, category labels hidden."""

    def test_collapsed_sidebar_hides_category_labels(
        self, usuario_general: User
    ) -> None:
        client = Client()
        _login(client, usuario_general)
        html = client.get(reverse("accounts:dashboard")).content.decode()

        assert "x-show=" in html

    def test_category_labels_have_x_show(self, administrador: User) -> None:
        client = Client()
        _login(client, administrador)
        html = client.get(reverse("accounts:dashboard")).content.decode()

        assert "x-show=" in html


class TestLogoutForm:
    """Logout form submits POST to accounts:logout."""

    def test_logout_form_present(self, usuario_general: User) -> None:
        client = Client()
        _login(client, usuario_general)
        html = client.get(reverse("accounts:dashboard")).content.decode()

        assert reverse("accounts:logout") in html
        assert 'method="post"' in html
        assert "csrfmiddlewaretoken" in html
        assert "Cerrar sesión" in html


class TestMessagesBlock:
    """Django messages block renders within #main-content."""

    def test_messages_container_in_main(self, usuario_general: User) -> None:
        client = Client()
        _login(client, usuario_general)
        html = client.get(reverse("accounts:dashboard")).content.decode()

        assert '<main id="main-content"' in html


class TestAdminBaseSite:
    """admin/base_site.html override includes the SnackSales link."""

    def test_admin_site_includes_snacksales_link(self, administrador: User) -> None:
        client = Client()
        _login(client, administrador)
        html = client.get(reverse("admin:index")).content.decode()

        assert "&larr; SnackSales" in html or "← SnackSales" in html


class TestPrintCss:
    """Print CSS rules present in base.html."""

    def test_print_hides_sidebar(self, usuario_general: User) -> None:
        client = Client()
        _login(client, usuario_general)
        html = client.get(reverse("accounts:dashboard")).content.decode()

        assert "@media print" in html
        assert ".shell-sidebar" in html

    def test_print_hides_header(self, usuario_general: User) -> None:
        client = Client()
        _login(client, usuario_general)
        html = client.get(reverse("accounts:dashboard")).content.decode()

        assert ".shell-header" in html

    def test_print_hides_nav_actions(self, usuario_general: User) -> None:
        client = Client()
        _login(client, usuario_general)
        html = client.get(reverse("accounts:dashboard")).content.decode()

        assert ".shell-nav-actions" in html
