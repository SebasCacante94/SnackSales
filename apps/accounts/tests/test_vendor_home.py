"""HTTP tests for the Vendor Home layout and navigation (vendor-home ticket 02).

The screen is the Vendor branch of ``/panel/``. This module owns the visible
contract of that cut: the full-name greeting, the two permission-gated action
cards and the Inicio entry. The shared sidebar brand is pinned by the shell
suite. The day summary card arrives in ticket 03; the confirmation-attempt
redirect is already pinned by the sales suite.
"""

from __future__ import annotations

import re
from typing import cast

import pytest
from django.test import RequestFactory
from django.urls import reverse

from apps.accounts.models import User
from apps.accounts.permissions import set_user_permission
from apps.accounts.tests.factories import AdminFactory, UserFactory, VendorFactory
from apps.accounts.views import DashboardView
from tests.markup import active_nav_state, anchor_with_nav_name, page_body
from tests.sessions import dashboard_response, screen_markup, signed_in_as

pytestmark = pytest.mark.django_db

GREETING_RE = re.compile(r"<p\b[^>]*>\s*Hola, ([^<]+)\.\s*</p>")


def _hub_body(user: User) -> str:
    """Return the ``/panel/`` hub's own markup for ``user``."""
    return screen_markup(dashboard_response(user))


class TestVendorHomeLayout:
    """Greeting and the two action cards that make up this cut."""

    def test_greeting_should_show_the_full_name_as_non_interactive_text(
        self,
    ) -> None:
        vendor = cast(User, VendorFactory(first_name="Ana", last_name="Pérez"))

        body = _hub_body(vendor)

        assert GREETING_RE.search(body) is not None
        assert "Hola, Ana Pérez." in body
        assert not re.search(r"<a\b[^>]*>\s*Hola,", body)

    def test_new_sale_should_be_the_primary_full_width_card(self) -> None:
        vendor = cast(User, VendorFactory())

        body = _hub_body(vendor)

        assert 'data-home-action="sales:create"' in body
        assert f'href="{reverse("sales:create")}"' in body
        assert "Nueva venta" in body
        assert "Registrar una venta" in body
        assert "min-h-[120px]" in body
        assert "border-2 border-blue-600" in body

    def test_my_sales_should_be_the_secondary_card(self) -> None:
        vendor = cast(User, VendorFactory())

        body = _hub_body(vendor)

        assert 'data-home-action="sales:my_sales"' in body
        assert f'href="{reverse("sales:my_sales")}"' in body
        assert "Mis ventas" in body
        assert "Historial y correcciones" in body
        assert "min-h-[88px]" in body

    def test_home_should_not_render_cart_attempt_or_local_copy_cards(self) -> None:
        vendor = cast(User, VendorFactory())

        body = _hub_body(vendor)

        for forbidden in (
            "Venta en curso",
            "Reintentar",
            "Ya revisé y no se registró",
            "Copia local",
            "Carrito",
            "localStorage",
        ):
            assert forbidden not in body


class TestVendorHomePermissions:
    """Cards are hidden, not dimmed, when their permission is missing."""

    def test_new_sale_should_be_hidden_without_sales_create(self) -> None:
        vendor = cast(User, VendorFactory())
        set_user_permission(vendor, "sales.create", grant=False, actor=AdminFactory())

        body = _hub_body(vendor)

        assert 'data-home-action="sales:create"' not in body
        assert 'data-home-action="sales:my_sales"' in body

    def test_my_sales_should_be_hidden_without_sales_view_own(self) -> None:
        vendor = cast(User, VendorFactory())
        set_user_permission(vendor, "sales.view_own", grant=False, actor=AdminFactory())

        body = _hub_body(vendor)

        assert 'data-home-action="sales:my_sales"' not in body
        assert 'data-home-action="sales:create"' in body

    def test_account_without_permissions_should_see_the_empty_state(self) -> None:
        user = cast(User, UserFactory())

        body = _hub_body(user)

        assert (
            "Tu cuenta no tiene funciones habilitadas. "
            "Contacta a un administrador." in body
        )
        assert "data-home-action" not in body

    def test_inactive_account_should_see_its_own_message_without_cards(self) -> None:
        """The view renders the inactive state if that principal reaches it.

        Django's session backend stops resolving an inactive account before
        the view runs, so this branch is a defensive presentation guard; the
        real HTTP path is pinned separately below. The view is invoked directly
        here because this test owns the screen's contract, not authentication.
        """
        vendor = cast(User, VendorFactory())
        vendor.is_active = False
        vendor.save(update_fields=["is_active"])
        request = RequestFactory().get(reverse("accounts:dashboard"))
        request.user = vendor

        response = DashboardView.as_view()(request)
        body = page_body(response.content.decode())

        assert response.status_code == 200
        assert "Tu cuenta está inactiva. Contacta a un administrador." in body
        assert "Tu cuenta no tiene funciones habilitadas" not in body
        assert "data-home-action" not in body

    def test_inactive_account_with_a_session_should_be_sent_to_login(self) -> None:
        """The authentication backend, not this screen, answers that state.

        Django's ``ModelBackend`` refuses an inactive account, so a session
        issued before deactivation redirects to login on the next request. This
        records the behaviour a user actually gets; no authentication change is
        introduced by the Vendor Home.
        """
        vendor = cast(User, VendorFactory())
        http = signed_in_as(vendor)
        vendor.is_active = False
        vendor.save(update_fields=["is_active"])

        response = http.get(reverse("accounts:dashboard"))

        assert response.status_code == 302
        assert response["Location"].startswith(reverse("accounts:login"))


class TestVendorHomeNavigation:
    """Inicio is the active entry and the brand is the way back home."""

    def test_inicio_should_be_the_active_sidebar_item(
        self, usuario_general: User
    ) -> None:
        response = dashboard_response(usuario_general)
        html = response.content.decode()

        assert active_nav_state(html) == ("accounts:dashboard", 1)
        assert 'aria-current="true"' in anchor_with_nav_name(html, "accounts:dashboard")

    def test_administrator_dashboard_should_not_receive_the_vendor_home(
        self, administrador: User
    ) -> None:
        body = _hub_body(administrador)

        assert "Hola, " not in body
        assert "data-home-action" not in body
