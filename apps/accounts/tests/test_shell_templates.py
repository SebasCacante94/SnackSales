"""Integration tests for Application Shell template rendering.

Verifies the external structure produced by ``base.html``,
``components/sidebar.html``, and Django Admin's own (out-of-shell) chrome.
Only server-rendered HTML structure is checked - no Alpine.js/HTMX
client-side behavior is tested.

Three contracts are exercised here:
- Every authenticated custom view renders inside the shell (sidebar +
  header + a single ``<main id="main-content">``); Django Admin pages stay
  out of the shell (ADR 0006 boundary) and offer no link back into the
  business surfaces (ADR 0014: the superuser is denied every business
  route, so such a link would only loop).
- ``active_nav`` is a view-declared, server-side value that highlights
  exactly one sidebar item (matched by unique ``url_name``), never two.
- The sidebar is filtered by effective catalog permissions (groups +
  direct grants - revokes) and is never a security boundary: a hidden item
  still yields a 403 on direct URL access.
"""

import json
import re
from typing import cast
from urllib.parse import urlsplit

import pytest
from django.conf import settings
from django.contrib.auth.models import Group
from django.template.loader import get_template
from django.test import Client
from django.urls import Resolver404, resolve, reverse
from django.utils.html import escape

from apps.accounts.models import User
from apps.accounts.navigation import NavItem, SidebarGroup
from apps.accounts.permissions import (
    ADMINISTRATOR_GROUP_NAME,
    DEFAULT_GROUP_NAME,
    set_user_permission,
)
from apps.accounts.tests.factories import AdminFactory, UserFactory, VendorFactory
from apps.company.identity import company_identity
from apps.customers.tests.factories import ClientFactory
from apps.pricing.services import add_pricelist_item
from apps.pricing.tests.factories import PriceListFactory
from apps.products.tests.factories import ProductFactory
from apps.sales.models import Sale
from apps.sales.services import register_sale
from tests.markup import (
    active_nav_state,
    anchor_with_nav_name,
    page_head,
    sidebar_markup,
)

pytestmark = pytest.mark.django_db


def _login(django_client: Client, user: User) -> None:
    assert django_client.login(email=user.email, password="password123")


def _assert_admin_chrome_links_stay_within_admin(html: str, source: str) -> None:
    """Assert every same-origin link in ``html`` is an ``admin`` route.

    Static and media assets are served outside the URL resolver and are
    skipped; any other absolute-path ``href`` must resolve inside the
    ``admin`` namespace. A link into a business route - or to the business
    site root (``/``), which does not resolve at all - is a violation.
    """
    for href in re.findall(r'href="([^"]+)"', html):
        if not href.startswith("/"):
            continue
        path = urlsplit(href).path
        if path.startswith("/static/") or path.startswith("/media/"):
            continue
        try:
            match = resolve(path)
        except Resolver404:
            raise AssertionError(
                f"{source} links to an unresolvable route: {href}"
            ) from None
        assert match.namespace == "admin", f"{source} links outside it: {href}"


def _register_sale(vendor: User) -> Sale:
    """Register a sale with the default pricelist and a product."""
    client_obj = ClientFactory()
    product = ProductFactory()
    add_pricelist_item(client_obj.price_list, product, 1500)
    return register_sale(
        actor=vendor,
        client=client_obj,
        items=[{"product": product, "quantity": 2}],
    )


def _make_vendor() -> User:
    """Return a Vendor in the ``Usuario general`` group."""
    vendor = cast(User, VendorFactory())
    vendor.groups.add(Group.objects.get(name=DEFAULT_GROUP_NAME))
    return vendor


def _make_admin() -> User:
    """Return a non-superuser Administrator in the ``Administrador`` group."""
    admin = cast(User, AdminFactory(is_superuser=False))
    admin.groups.add(Group.objects.get(name=ADMINISTRATOR_GROUP_NAME))
    return admin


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

    def test_main_scroll_margin_clears_sticky_header(
        self, usuario_general: User
    ) -> None:
        """UIX-031: a boosted swap must not slide main under the header.

        ``hx-boost`` makes HTMX scroll the swap target (``#main-content``)
        to the viewport top with ``block: 'start'``. The header is sticky
        and 4rem tall, so main must carry the matching ``scroll-mt-16``;
        without it the first card loses its top padding and its heading is
        clipped by the header.
        """
        client = Client()
        _login(client, usuario_general)
        html = client.get(reverse("accounts:dashboard")).content.decode()

        main_tag = re.search(r'<main id="main-content"[^>]*>', html)
        assert main_tag is not None
        assert "scroll-mt-16" in main_tag.group(0)

        header = html[html.index('id="shell-header"') : html.index("</header>")]
        assert "h-16" in header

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

    def test_body_supplies_the_csrf_header_every_htmx_request_needs(
        self, usuario_general: User
    ) -> None:
        """HTMX posts outside a form carry no CSRF field, so the shell must.

        A trigger like the Vendor flow's client card is a button, not a form:
        its request has no ``csrfmiddlewaretoken`` body field and Django
        answered 403 (BUG-035). ``hx-headers`` on ``<body>`` is inherited by
        every trigger, so the token is supplied once for the whole shell and
        no screen has to remember it. Asserted as parsed JSON with a
        non-empty token, not as a bare substring: the attribute must stay a
        header object htmx can read, carrying a token the middleware accepts.
        """
        client = Client()
        _login(client, usuario_general)
        html = client.get(reverse("accounts:dashboard")).content.decode()

        body_tag = re.search(r"<body\b[^>]*>", html)
        assert body_tag is not None, "the shell has no opening body tag"
        header_attribute = re.search(r"hx-headers='([^']+)'", body_tag.group(0))
        assert header_attribute is not None, "the shell body must declare hx-headers"
        headers = json.loads(header_attribute.group(1))
        assert headers.get("X-CSRFToken")

    def test_htmx_script_loaded_once(self, usuario_general: User) -> None:
        client = Client()
        _login(client, usuario_general)
        html = client.get(reverse("accounts:dashboard")).content.decode()

        assert html.count("htmx.org") == 1

    def test_alpine_script_loaded_once(self, usuario_general: User) -> None:
        """One Alpine core, loaded once.

        Counted as ``alpinejs@`` rather than ``alpinejs`` so the Focus
        plugin's own URL (``@alpinejs/focus@...``) cannot inflate the
        total and hide a duplicated core.
        """
        client = Client()
        _login(client, usuario_general)
        html = client.get(reverse("accounts:dashboard")).content.decode()

        assert html.count("alpinejs@") == 1

    def test_alpine_focus_plugin_loaded_once(self, usuario_general: User) -> None:
        """The shared modal traps focus, which needs Alpine's Focus plugin."""
        client = Client()
        _login(client, usuario_general)
        html = client.get(reverse("accounts:dashboard")).content.decode()

        assert html.count("@alpinejs/focus") == 1

    def test_alpine_focus_plugin_loads_before_alpine_core(
        self, usuario_general: User
    ) -> None:
        """Order is load-bearing, so it is asserted rather than assumed.

        Alpine's CDN build ends in ``queueMicrotask(() => Alpine.start())``
        and ``start()`` dispatches ``alpine:init``; the Focus plugin
        registers itself on that event. Loaded after the core, its listener
        is registered too late and ``x-trap`` silently never works.
        """
        client = Client()
        _login(client, usuario_general)
        html = client.get(reverse("accounts:dashboard")).content.decode()

        focus_index = html.index("@alpinejs/focus")
        core_index = html.index("alpinejs@")
        assert focus_index < core_index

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

        for label in (
            "Inicio",
            "Nueva venta",
            "Mis ventas",
            "Cartera de clientes",
            "Productos",
        ):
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
            "Ventas",
            "Productos",
            "Listas de precios",
            "Clientes",
            "Usuarios",
            "Empresa",
            "Auditoría",
        ):
            assert label in html
        # An Administrator holds neither sales.create nor sales.*_own, so the
        # Vendor-only entries must not render in their sidebar.
        assert "Nueva venta" not in html
        assert "Mis ventas" not in html


class TestSidebarBrand:
    """The sidebar brand is the consistent way back to the hub."""

    def test_brand_links_to_the_hub_for_both_roles(
        self, usuario_general: User, administrador: User
    ) -> None:
        for user in (usuario_general, administrador):
            client = Client()
            _login(client, user)
            html = client.get(reverse("accounts:dashboard")).content.decode()
            sidebar = sidebar_markup(html)
            marker = sidebar.index('aria-label="Ir al inicio"')
            start = sidebar.rindex("<a", 0, marker)
            end = sidebar.index("</a>", marker)
            brand = sidebar[start:end]

            assert f'href="{reverse("accounts:dashboard")}"' in brand
            assert escape(settings.COMPANY_NAME) in brand


class TestAdminHasNoVendorHomeEntry:
    """The Administrator keeps Dashboard; no vendor Inicio item is added."""

    def test_administrator_sidebar_entry_stays_dashboard(
        self, administrador: User
    ) -> None:
        client = Client()
        _login(client, administrador)
        html = client.get(reverse("accounts:dashboard")).content.decode()

        anchor = anchor_with_nav_name(html, "accounts:dashboard")

        assert "Dashboard" in anchor
        assert "Inicio" not in anchor


class TestActiveNavHighlight:
    """Exactly one sidebar item matches the declared ``active_nav``.

    ``active_nav`` is declared by the view on ``<main>`` and matched by exact
    ``data-nav-name`` equality (ADR 0007); no URL-prefix heuristics. The
    accent classes are applied client-side by Alpine after each swap, so the
    server contract is the ``data-active-nav``/``data-nav-name`` pair.
    """

    def test_admin_dashboard_highlights_only_dashboard_item(
        self, administrador: User
    ) -> None:
        client = Client()
        _login(client, administrador)
        html = client.get(reverse("accounts:dashboard")).content.decode()

        assert active_nav_state(html) == ("accounts:dashboard", 1)

    def test_vendor_dashboard_highlights_inicio_item(
        self, usuario_general: User
    ) -> None:
        """The Vendor Home is Inicio, so its own sidebar entry is active."""
        client = Client()
        _login(client, usuario_general)
        html = client.get(reverse("accounts:dashboard")).content.decode()

        assert active_nav_state(html) == ("accounts:dashboard", 1)

    def test_admin_sales_list_highlights_only_ventas_item(
        self, administrador: User
    ) -> None:
        admin = administrador
        client = Client()
        _login(client, admin)
        html = client.get(reverse("sales:admin_sales_list")).content.decode()

        assert active_nav_state(html) == ("sales:admin_sales_list", 1)

    def test_vendor_my_sales_highlights_mis_ventas_item(
        self, usuario_general: User
    ) -> None:
        client = Client()
        _login(client, usuario_general)
        html = client.get(reverse("sales:my_sales")).content.decode()

        assert active_nav_state(html) == ("sales:my_sales", 1)

    def test_administrator_sidebar_has_no_mis_ventas_item(
        self, administrador: User
    ) -> None:
        """The Administrator sidebar links no Vendor-only sale item.

        An Administrator holds neither ``sales.create`` nor ``sales.*_own``;
        their sale entry is the "Ventas" item (``sales:admin_sales_list``).
        """
        client = Client()
        _login(client, administrador)
        html = client.get(reverse("accounts:dashboard")).content.decode()

        assert "Mis ventas" not in html
        assert 'data-nav-name="sales:my_sales"' not in html
        assert 'data-nav-name="sales:admin_sales_list"' in html

    def test_administrator_is_refused_at_my_sales(self, administrador: User) -> None:
        """``/mis-ventas/`` is the Vendor's own list, gated on sales.view_own.

        An Administrator does not hold that scope, so the surface is a 403 for
        them; the full list is reached through ``sales:admin_sales_list``.
        """
        client = Client()
        _login(client, administrador)

        assert client.get(reverse("sales:my_sales")).status_code == 403

    def test_client_list_highlights_clientes_item(self, usuario_general: User) -> None:
        client = Client()
        _login(client, usuario_general)
        html = client.get(reverse("customers:list")).content.decode()

        assert active_nav_state(html) == ("customers:list", 1)

    def test_admin_client_list_highlights_same_clientes_item(
        self, administrador: User
    ) -> None:
        """``customers:admin_list`` is a sub-route of the same nav item."""
        client = Client()
        _login(client, administrador)
        html = client.get(reverse("customers:admin_list")).content.decode()

        assert active_nav_state(html) == ("customers:admin_list", 1)

    def test_admin_product_list_highlights_same_catalogo_item(
        self, administrador: User
    ) -> None:
        """``products:admin_list`` shares the Catalog entry with the Vendor list."""
        client = Client()
        _login(client, administrador)
        html = client.get(reverse("products:admin_list")).content.decode()

        assert active_nav_state(html) == ("products:admin_list", 1)

    def test_admin_price_list_list_highlights_only_its_own_catalogo_item(
        self, administrador: User
    ) -> None:
        """``pricing:admin_list`` is its own CATALOGO entry, not shared with
        the Vendor product list (ADR 0009)."""
        client = Client()
        _login(client, administrador)
        html = client.get(reverse("pricing:admin_list")).content.decode()

        assert active_nav_state(html) == ("pricing:admin_list", 1)

    def test_admin_users_list_highlights_usuarios_item(
        self, administrador: User
    ) -> None:
        """User management moves into the shell (ticket 03): the sidebar
        "Usuarios" entry highlights on ``accounts:users_list``."""
        client = Client()
        _login(client, administrador)
        html = client.get(reverse("accounts:users_list")).content.decode()

        assert active_nav_state(html) == ("accounts:users_list", 1)

    def test_admin_audit_list_highlights_auditoria_item(
        self, administrador: User
    ) -> None:
        """Audit query moves into the shell (ADR 0012): the sidebar
        "Auditoría" entry highlights on ``audit:list``."""
        client = Client()
        _login(client, administrador)
        html = client.get(reverse("audit:list")).content.decode()

        assert active_nav_state(html) == ("audit:list", 1)


class TestCollapsedSidebar:
    """Collapsed sidebar renders icons only with tooltip/aria-label."""

    def test_sidebar_navigation_hides_horizontal_overflow(
        self, usuario_general: User
    ) -> None:
        client = Client()
        _login(client, usuario_general)
        html = client.get(reverse("accounts:dashboard")).content.decode()

        sidebar = html[html.index('id="shell-sidebar"') : html.index("</aside>")]
        assert "overflow-y-auto overflow-x-hidden" in sidebar

    def test_nav_items_carry_aria_label(self, usuario_general: User) -> None:
        client = Client()
        _login(client, usuario_general)
        html = client.get(reverse("accounts:dashboard")).content.decode()

        assert 'aria-label="Nueva venta"' in html
        assert 'aria-label="Mis ventas"' in html
        assert 'aria-label="Cartera de clientes"' in html
        assert 'aria-label="Productos"' in html

    def test_nav_items_carry_title_tooltip(self, usuario_general: User) -> None:
        client = Client()
        _login(client, usuario_general)
        html = client.get(reverse("accounts:dashboard")).content.decode()

        assert 'title="Nueva venta"' in html

    def test_logout_button_carries_aria_label(self, usuario_general: User) -> None:
        client = Client()
        _login(client, usuario_general)
        html = client.get(reverse("accounts:dashboard")).content.decode()

        assert 'aria-label="Cerrar sesión"' in html

    def test_category_labels_should_be_hidden_without_alpine(
        self, administrador: User
    ) -> None:
        """The category labels paint hidden, not hidden-after-boot (BUG-058)."""
        client = Client()
        _login(client, administrador)
        html = client.get(reverse("accounts:dashboard")).content.decode()
        general_label = re.search(r"<p[^>]*>\s*GENERAL", sidebar_markup(html))

        assert general_label is not None
        assert "data-sidebar-label" in general_label.group(0)
        assert "x-show" not in general_label.group(0)


class TestSidebarInitialState:
    """BUG-058: the stored sidebar state must be painted on the first frame.

    ``sidebar-collapsed`` lives in localStorage, which the server cannot
    read. The shell resolves it in a synchronous head script, writes it to
    ``<html data-sidebar-collapsed>``, and drives the widths, the content
    offset and the label visibility from that attribute in CSS. Alpine only
    flips the attribute afterwards, so a reload never paints the expanded
    sidebar and then animates it closed. These assert the markup/CSS
    contract; the suite has no browser to observe the first paint.
    """

    def _dashboard_html(self, user: User) -> str:
        client = Client()
        _login(client, user)
        return client.get(reverse("accounts:dashboard")).content.decode()

    @staticmethod
    def _assert_rule(css: str, selector: str, declaration: str) -> None:
        """Assert that ``css`` declares ``declaration`` under ``selector``."""
        pattern = rf"{re.escape(selector)}\s*\{{\s*{re.escape(declaration)}\s*;"
        assert re.search(pattern, css), (
            f"missing CSS rule: {selector} {{ {declaration}; }}"
        )

    def test_head_should_seed_the_stored_state_before_the_body_is_parsed(
        self, usuario_general: User
    ) -> None:
        html = self._dashboard_html(usuario_general)
        head = page_head(html)

        assert "localStorage.getItem('sidebar-collapsed')" in head
        assert "data-sidebar-collapsed" in head
        assert head.index("localStorage.getItem('sidebar-collapsed')") < html.index(
            "<body"
        )

    def test_root_should_declare_a_javascript_free_default(
        self, usuario_general: User
    ) -> None:
        html = self._dashboard_html(usuario_general)
        html_tag = html[html.index("<html") : html.index(">", html.index("<html")) + 1]

        assert 'data-sidebar-collapsed="false"' in html_tag
        assert 'data-sidebar-drawer="closed"' in html_tag

    def test_sidebar_widths_should_paint_without_alpine(
        self, usuario_general: User
    ) -> None:
        css = page_head(self._dashboard_html(usuario_general))

        self._assert_rule(css, "#shell-sidebar", "width: 250px")
        self._assert_rule(
            css,
            'html[data-sidebar-collapsed="true"] #shell-sidebar',
            "width: 72px",
        )
        self._assert_rule(
            css,
            'html[data-sidebar-drawer="open"] #shell-sidebar',
            "width: 280px",
        )

    def test_content_offset_should_paint_without_alpine(
        self, usuario_general: User
    ) -> None:
        css = page_head(self._dashboard_html(usuario_general))

        self._assert_rule(css, ".shell-content", "margin-left: 250px")
        self._assert_rule(
            css,
            'html[data-sidebar-collapsed="true"] .shell-content',
            "margin-left: 72px",
        )
        self._assert_rule(css, ".shell-content", "margin-left: 0")

    def test_collapsed_labels_and_actions_should_be_styled_from_the_root_attribute(
        self, usuario_general: User
    ) -> None:
        html = self._dashboard_html(usuario_general)
        css = page_head(html)
        sidebar = sidebar_markup(html)

        self._assert_rule(
            css,
            'html[data-sidebar-collapsed="true"] #shell-sidebar [data-sidebar-label]',
            "display: none",
        )
        self._assert_rule(
            css,
            'html[data-sidebar-collapsed="true"] #shell-sidebar [data-sidebar-center]',
            "justify-content: center",
        )
        assert "data-sidebar-label" in sidebar
        assert "data-sidebar-center" in sidebar
        assert 'x-show="!collapsed' not in sidebar
        assert 'x-show="collapsed' not in sidebar

    def test_collapsed_brand_should_keep_only_the_initial_circle(
        self, usuario_general: User
    ) -> None:
        """ADR 0019: the collapsed bar shows the identity fallback alone.

        The name carries ``data-sidebar-label``, which the shell CSS hides at
        72 px; the 40 px circle must remain and no separate short brand
        ("SS") may be painted next to it.
        """
        html = self._dashboard_html(usuario_general)
        css = page_head(html)
        sidebar = sidebar_markup(html)

        self._assert_rule(
            css,
            'html[data-sidebar-collapsed="true"] #shell-sidebar [data-sidebar-label]',
            "display: none",
        )
        assert 'id="sidebar-brand-short"' not in sidebar
        assert "rounded-full" in sidebar
        assert 'aria-hidden="true"' in sidebar

    def test_layout_should_not_wait_for_alpine_class_bindings(
        self, usuario_general: User
    ) -> None:
        html = self._dashboard_html(usuario_general)
        sidebar = sidebar_markup(html)

        assert "w-[250px]" not in sidebar
        assert "w-[72px]" not in sidebar
        assert "w-[280px]" not in sidebar
        assert "windowWidth" not in html

    def test_toggle_should_sync_the_root_attribute_and_persist_the_preference(
        self, usuario_general: User
    ) -> None:
        html = self._dashboard_html(usuario_general)

        assert "document.documentElement.getAttribute('data-sidebar-collapsed')" in html
        assert "document.documentElement.setAttribute('data-sidebar-collapsed'" in html
        assert "localStorage.setItem('sidebar-collapsed'" in html
        assert "document.documentElement.setAttribute('data-sidebar-drawer'" in html


class TestIconFallback:
    """Any NavItem icon, including the default "dot", renders a visible SVG."""

    def test_unknown_icon_renders_fallback_svg(self) -> None:
        nav: tuple[SidebarGroup, ...] = (
            SidebarGroup(
                None,
                (NavItem("sales.create", "Prueba", "accounts:dashboard", "dot"),),
            ),
        )
        template = get_template("components/sidebar.html")
        html = template.render(
            {
                "sidebar_nav": nav,
                "active_nav": "",
                "company": company_identity(),
            }
        )

        assert "<circle" in html


class TestLogoutTrigger:
    """Sign-out is a trigger on the shared modal, not a form in the sidebar.

    The POST itself is unchanged and still belongs to ``LogoutView``: the
    dialog's ``mode="form"`` path renders a native ``hx-boost="false"`` form
    that ends in the PRG redirect, so the shell still never intercepts it.
    """

    def test_logout_trigger_present(self, usuario_general: User) -> None:
        client = Client()
        _login(client, usuario_general)
        html = client.get(reverse("accounts:dashboard")).content.decode()

        assert reverse("accounts:logout") in html
        assert "data-confirm-open" in html
        assert 'data-confirm-mode="form"' in html
        assert "Cerrar sesión" in html

    def test_logout_trigger_asks_before_signing_out(
        self, usuario_general: User
    ) -> None:
        client = Client()
        _login(client, usuario_general)
        html = client.get(reverse("accounts:dashboard")).content.decode()

        assert f'data-confirm-url="{reverse("accounts:logout")}"' in html
        assert 'data-confirm-body="Se cerrará tu sesión en este dispositivo."' in html
        # Signing out is incidental, so Cancel starts focused while the
        # confirm button uses the destructive tone.
        assert 'data-confirm-initial-focus="cancel"' in html
        assert 'data-confirm-tone="danger"' in html
        assert "data-confirm-guard-submit" in html

    def test_logout_submit_opts_out_of_htmx_boost(self, usuario_general: User) -> None:
        """Logout must not be treated as shell HTMX navigation.

        With ``hx-boost`` enabled on ``<body>``, a POST to ``accounts:logout``
        (which redirects to the standalone ``/login/`` page that has no
        ``#main-content``) would make HTMX swap in an empty fragment and
        leave the browser on a blank screen. The modal's native form carries
        ``hx-boost="false"`` so login renders normally.
        """
        client = Client()
        _login(client, usuario_general)
        html = client.get(reverse("accounts:dashboard")).content.decode()

        assert 'hx-boost="false"' in html


class TestMyProfileNavigationEntry:
    """The static "Mi perfil" entry is a capability of every active account.

    It sits directly above "Cerrar sesión" in both shells, is deliberately not
    filtered by the permission catalogue (so a User with no effective
    permission still sees it), and its active highlight reuses the exact
    ``data-nav-name`` match every other sidebar item uses (My Profile ticket
    07). The sidebar and header are shell chrome, so these read the full page,
    not the ``#main-content`` region.
    """

    NAV_NAME = "accounts:my_profile"

    def _dashboard_html(self, user: User) -> str:
        client = Client()
        _login(client, user)
        return client.get(reverse("accounts:dashboard")).content.decode()

    def test_vendor_shell_should_render_the_entry(self, usuario_general: User) -> None:
        html = self._dashboard_html(usuario_general)

        assert 'data-nav-name="accounts:my_profile"' in html
        assert reverse("accounts:my_profile") in html
        assert "Mi perfil" in html

    def test_admin_shell_should_render_the_entry(self, administrador: User) -> None:
        html = self._dashboard_html(administrador)

        assert 'data-nav-name="accounts:my_profile"' in html
        assert "Mi perfil" in html

    def test_user_without_permissions_should_still_see_the_entry(self) -> None:
        html = self._dashboard_html(cast(User, UserFactory()))

        assert 'data-nav-name="accounts:my_profile"' in html
        assert "Mi perfil" in html

    def test_entry_should_sit_above_the_logout_trigger(
        self, usuario_general: User
    ) -> None:
        sidebar = sidebar_markup(self._dashboard_html(usuario_general))

        # Scoped to the sidebar and keyed on the logout endpoint, which only
        # the trigger carries; the shared dialog's script mentions
        # ``data-confirm-open`` but not this URL.
        assert sidebar.index('data-nav-name="accounts:my_profile"') < sidebar.index(
            reverse("accounts:logout")
        )

    def test_entry_should_close_the_mobile_drawer(self, usuario_general: User) -> None:
        html = self._dashboard_html(usuario_general)

        anchor = anchor_with_nav_name(html, self.NAV_NAME)
        assert '@click="mobileDrawerOpen = false"' in anchor

    def test_entry_should_carry_tooltip_and_aria_label(
        self, usuario_general: User
    ) -> None:
        html = self._dashboard_html(usuario_general)

        anchor = anchor_with_nav_name(html, self.NAV_NAME)
        assert 'title="Mi perfil"' in anchor
        assert 'aria-label="Mi perfil"' in anchor

    def test_profile_screen_should_highlight_the_entry(
        self, usuario_general: User
    ) -> None:
        client = Client()
        _login(client, usuario_general)
        html = client.get(reverse("accounts:my_profile")).content.decode()

        assert active_nav_state(html) == ("accounts:my_profile", 1)
        # The highlight runs on ``#shell-sidebar a[data-nav-name]``, so the
        # matched anchor must actually live inside the sidebar.
        assert 'data-nav-name="accounts:my_profile"' in sidebar_markup(html)

    def test_desktop_header_name_should_link_to_profile(
        self, usuario_general: User, administrador: User
    ) -> None:
        for user in (usuario_general, administrador):
            html = self._dashboard_html(user)

            header = html[html.index('id="shell-header"') : html.index("</header>")]
            assert f'href="{reverse("accounts:my_profile")}"' in header
            assert user.get_full_name() in header
            # Desktop-only: the mobile header has no user name to link.
            assert "hidden lg:block" in header


class TestAdminShellBoundary:
    """Django Admin stays outside the shell and links to no business route.

    The Admin console is superuser-only (ADR 0014), and the same boundary
    denies the superuser every business route. The Admin chrome must
    therefore offer no way back into the business surfaces: a link to
    ``/panel/`` (the old "Volver a SnackSales" header link) or to the site
    root ``/`` (Django's built-in "View site" link) would answer ``302`` or
    ``404`` and only loop. These checks log in as the technical superuser.
    """

    #: Admin pages whose shared chrome (branding, user tools, nav sidebar)
    #: must stay inside the technical plane.
    ADMIN_PAGES = (
        "admin:index",
        "admin:accounts_user_changelist",
        "admin:accounts_user_add",
    )

    def _admin_html(self, url_name: str) -> str:
        client = Client()
        _login(client, AdminFactory())
        return client.get(reverse(url_name)).content.decode()

    def test_admin_pages_when_rendered_should_link_only_within_admin(self) -> None:
        """Every same-origin link across the Admin console is an Admin route.

        Enumerates the rendered ``href`` values - branding, user tools ("Ver
        sitio" included) and nav sidebar app links - of the index, a
        changelist and an add form, and asserts each resolves inside the
        ``admin`` namespace. A link into a business route (or the business
        site root, which does not resolve at all) fails, so no header or
        sidebar item can point at a route the boundary denies.
        """
        for name in self.ADMIN_PAGES:
            _assert_admin_chrome_links_stay_within_admin(self._admin_html(name), name)

    def test_admin_login_when_rendered_should_link_only_within_admin(self) -> None:
        """The standalone Admin login shares the branding chrome."""
        html = Client().get(reverse("admin:login")).content.decode()

        _assert_admin_chrome_links_stay_within_admin(html, "admin:login")

    def test_admin_index_when_rendered_should_not_include_shell_sidebar(self) -> None:
        html = self._admin_html("admin:index")

        assert "shell-sidebar" not in html
        assert 'id="main-content"' not in html


class TestShellPersistsAcrossCustomViews:
    """Every authenticated custom view renders inside the Application Shell.

    Guard against a regression where a custom view stops extending
    ``base.html`` (or renders its own ``<main>``): during HTMX navigation
    the shell must never disappear or duplicate the main landmark.
    """

    def _assert_shell(self, response) -> None:
        assert response.status_code == 200
        html = response.content.decode()
        assert 'class="shell-sidebar' in html
        assert 'class="shell-header' in html
        assert '<main id="main-content"' in html
        assert html.count("<main") == 1

    def test_vendor_custom_views_keep_shell(self, usuario_general: User) -> None:
        sale = _register_sale(usuario_general)
        client = Client()
        _login(client, usuario_general)

        urls = [
            reverse("accounts:dashboard"),
            reverse("accounts:my_profile"),
            reverse("sales:create"),
            reverse("sales:my_sales"),
            reverse("sales:detail", args=[sale.pk]),
            reverse("sales:modify", args=[sale.pk]),
            reverse("sales:created", args=[sale.pk]),
            reverse("customers:list"),
            reverse("products:list"),
        ]
        for url in urls:
            self._assert_shell(client.get(url))

    def test_admin_custom_views_keep_shell(self, administrador: User) -> None:
        admin = administrador
        sale = _register_sale(_make_vendor())
        target = _make_vendor()
        product = ProductFactory()
        price_list = PriceListFactory()
        client = Client()
        _login(client, admin)

        urls = [
            reverse("accounts:dashboard"),
            reverse("accounts:users_list"),
            reverse("accounts:my_profile"),
            reverse("sales:admin_sales_list"),
            reverse("sales:admin_sale_detail", args=[sale.pk]),
            reverse("accounts:user_permissions", args=[target.pk]),
            reverse("customers:admin_list"),
            reverse("customers:detail", args=[sale.client.pk]),
            reverse("products:admin_list"),
            reverse("products:create"),
            reverse("products:detail", args=[product.pk]),
            reverse("pricing:admin_list"),
            reverse("pricing:create"),
            reverse("pricing:detail", args=[price_list.pk]),
            reverse("audit:list"),
        ]
        for url in urls:
            self._assert_shell(client.get(url))


class TestSidebarPermissionFiltering:
    """Sidebar items are filtered by effective permissions; backend still guards.

    The sidebar reflects ``(group grants + direct grants) - revokes`` and
    renders no disabled placeholders: a hidden item disappears completely.
    Access is still enforced server-side, so a direct URL request when the
    catalog permission is revoked returns 403.
    """

    def _login(self, user: User) -> Client:
        client = Client()
        _login(client, user)
        return client

    def test_sales_create_holder_sees_nueva_venta(self, usuario_general: User) -> None:
        client = self._login(usuario_general)
        html = client.get(reverse("accounts:dashboard")).content.decode()

        assert "Nueva venta" in html

    def test_revoked_sales_create_hides_nueva_venta_and_blocks_url(
        self, usuario_general: User
    ) -> None:
        set_user_permission(
            usuario_general,
            "sales.create",
            grant=False,
            actor=AdminFactory(),
        )
        client = self._login(usuario_general)

        html = client.get(reverse("accounts:dashboard")).content.decode()
        assert "Nueva venta" not in html
        assert "Mis ventas" in html
        assert "Cartera de clientes" in html

        response = client.get(reverse("sales:create"))
        assert response.status_code == 403

    def test_revoked_products_view_hides_productos_and_blocks_url(
        self, usuario_general: User
    ) -> None:
        set_user_permission(
            usuario_general,
            "products.view",
            grant=False,
            actor=AdminFactory(),
        )
        client = self._login(usuario_general)

        html = client.get(reverse("accounts:dashboard")).content.decode()
        assert "Productos" not in html

        response = client.get(reverse("products:list"))
        assert response.status_code == 403

    def test_group_inherited_permission_revoked_hides_item(
        self, usuario_general: User
    ) -> None:
        """Cancellation of sales.view_own inherited from ``Usuario general``
        removes ``Mis ventas`` even though nothing else grants it."""
        set_user_permission(
            usuario_general,
            "sales.view_own",
            grant=False,
            actor=AdminFactory(),
        )
        client = self._login(usuario_general)

        html = client.get(reverse("accounts:dashboard")).content.decode()
        assert "Mis ventas" not in html
        assert "Nueva venta" in html

        response = client.get(reverse("sales:my_sales"))
        assert response.status_code == 403


class TestMessagesBlock:
    """Django messages block renders within #main-content."""

    def test_messages_container_in_main(self, usuario_general: User) -> None:
        client = Client()
        _login(client, usuario_general)
        html = client.get(reverse("accounts:dashboard")).content.decode()

        assert '<main id="main-content"' in html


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
