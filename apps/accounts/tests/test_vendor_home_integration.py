"""Cross-ticket acceptance and regression tests for the whole Vendor Home.

The Vendor Home is the non-Administrator branch of `/panel/`. Tickets 02 and 03
pinned its layout, navigation and day summary in isolation; this module renders
the complete screen and crosses the boundaries that only exist once the pieces
meet: the three base cards together, the blocking confirmation attempt that must
win over both the render and the summary read, the server cart that becomes the
contextual "Venta en curso" card, the Administrator branch that must not inherit
any of it, and the accessibility contract of the base cards.

The focused modules keep owning their seams: the figures and the date/status
matrix stay in ``test_vendor_home_summary.py`` and ``test_vendor_day_summary.py``,
the layout in ``test_vendor_home.py``, and the attempt lifecycle in the sales
suite. This module only asserts what the complete screen does.
"""

from __future__ import annotations

import re
from typing import cast
from unittest.mock import patch

import pytest
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import User
from apps.accounts.tests.factories import VendorFactory
from apps.sales.models import Sale, SaleConfirmationAttempt
from apps.sales.services import (
    begin_confirmation_attempt,
    fail_confirmation_attempt,
)
from apps.sales.tests.armed_cart import arm_sale_cart
from apps.sales.tests.factories import SaleFactory
from apps.sales.views import SESSION_CART_KEY
from tests.dates import local_instant
from tests.markup import anchor_with_attribute, anchor_with_nav_name, page_body
from tests.sessions import dashboard_response, hub_body, screen_markup, signed_in_as

pytestmark = [pytest.mark.django_db, pytest.mark.integration]

#: The three markers that identify the Home's cards. ``data-home-action``
#: carries each operational catalogue entry and ``data-home-summary`` the
#: data-bearing summary card.
HOME_CARD_MARKERS = (
    'data-home-action="sales:create"',
    'data-home-action="sales:my_sales"',
    "data-home-summary",
)

#: Server-rendered evidence that the Administrator's own dashboard rendered
#: instead of the Vendor Home: the period selector only exists on that screen.
ADMIN_DASHBOARD_MARKER = 'aria-label="Período de las métricas"'

_MIN_HEIGHT_RE = re.compile(r"min-h-\[(\d+)px\]")


def _minimum_height(anchor: str) -> int:
    """Return the px minimum height a card declares, failing when it has none."""
    match = _MIN_HEIGHT_RE.search(anchor)
    assert match is not None, f"card has no min-h-[Npx] class: {anchor[:80]}"
    return int(match.group(1))


def _home_card_anchors(body: str) -> list[str]:
    """Return every Home card's whole anchor, naming any missing one."""
    anchors: list[str] = []
    for marker in HOME_CARD_MARKERS:
        assert marker in body, f"missing Home card: {marker}"
        anchors.append(anchor_with_attribute(body, marker))
    return anchors


class TestWholeVendorHome:
    """The complete screen and its boundary against the Admin dashboard."""

    def test_vendor_home_when_vendor_holds_both_permissions_should_show_three_cards(
        self,
    ) -> None:
        vendor = cast(User, VendorFactory())
        today = timezone.localdate()
        SaleFactory(
            vendor=vendor,
            status=Sale.Status.ACTIVE,
            total=125000,
            created_at=local_instant(today, 9),
        )
        SaleFactory(
            vendor=vendor,
            status=Sale.Status.CANCELLED,
            total=9000,
            created_at=local_instant(today, 10),
        )

        body = hub_body(vendor)

        assert _home_card_anchors(body)
        assert "Hola, " in body
        assert "1 venta" in body
        assert "$ 125.000" in body
        assert "1 cancelada, no incluida" in body
        assert ADMIN_DASHBOARD_MARKER not in body


class TestBlockingAttemptPrecedesTheHome:
    """A blocking attempt wins over the render and the summary read."""

    def test_pending_attempt_when_hub_is_requested_should_redirect_before_summary(
        self,
    ) -> None:
        vendor = cast(User, VendorFactory())
        attempt = begin_confirmation_attempt(
            actor=vendor, idempotency_key="home-pending"
        )
        http = signed_in_as(vendor)

        with patch("apps.accounts.views.vendor_day_summary") as summary:
            response = http.get(reverse("accounts:dashboard"))

        assert response.status_code == 302
        assert response["Location"] == reverse(
            "sales:resolve_confirmation", args=[attempt.pk]
        )
        summary.assert_not_called()

    def test_confirmed_attempt_when_hub_is_requested_should_redirect_before_summary(
        self,
    ) -> None:
        setup = arm_sale_cart()
        setup.confirm()
        attempt = SaleConfirmationAttempt.objects.get(actor=setup.user)

        with patch("apps.accounts.views.vendor_day_summary") as summary:
            response = setup.http.get(reverse("accounts:dashboard"))

        assert response.status_code == 302
        assert response["Location"] == reverse(
            "sales:resolve_confirmation", args=[attempt.pk]
        )
        summary.assert_not_called()

    def test_failed_attempt_when_hub_is_requested_should_render_the_home(self) -> None:
        vendor = cast(User, VendorFactory())
        attempt = begin_confirmation_attempt(
            actor=vendor, idempotency_key="home-failed"
        )
        fail_confirmation_attempt(actor=vendor, idempotency_key=attempt.idempotency_key)
        http = signed_in_as(vendor)

        body = screen_markup(http.get(reverse("accounts:dashboard")))

        assert _home_card_anchors(body)


class TestActiveCartCardOnHome:
    """The server cart becomes the contextual card, never a second cart."""

    def test_vendor_home_when_server_cart_is_in_progress_should_render_the_card(
        self,
    ) -> None:
        setup = arm_sale_cart()
        cart_before = dict(setup.cart)

        response = setup.http.get(reverse("accounts:dashboard"))

        assert response.status_code == 200
        body = screen_markup(response)
        assert 'data-home-action="sales:create"' in body
        assert "data-home-active-cart" in body
        assert "Venta en curso" in body
        assert setup.business_name in body
        assert setup.product.name not in body
        for forbidden in (
            "Restaurar venta",
            "Copia local",
            "localStorage",
        ):
            assert forbidden not in body
        # Reading Inicio is not a cart touch: the draft survives unchanged.
        assert setup.session[SESSION_CART_KEY] == cart_before


class TestAdministratorKeepsItsDashboard:
    """The Administrator branch gets no Vendor Home and no summary query."""

    def test_administrator_dashboard_when_rendered_should_keep_its_own_surface(
        self, administrador: User
    ) -> None:
        with patch("apps.accounts.views.vendor_day_summary") as summary:
            response = dashboard_response(administrador)

        summary.assert_not_called()
        html = response.content.decode()
        body = page_body(html)
        assert response.status_code == 200
        assert ADMIN_DASHBOARD_MARKER in body
        assert "Hola, " not in body
        for marker in (*HOME_CARD_MARKERS, "data-home-active-cart"):
            assert marker not in body
        assert 'data-nav-name="sales:my_sales"' not in html
        assert "Inicio" not in anchor_with_nav_name(html, "accounts:dashboard")


class TestVendorHomeAccessibility:
    """Every card is a real focusable link with a 44 px touch target."""

    def test_vendor_home_cards_when_rendered_should_be_focusable_with_44px_targets(
        self,
    ) -> None:
        vendor = cast(User, VendorFactory())

        body = hub_body(vendor)

        for anchor in _home_card_anchors(body):
            assert anchor.startswith("<a ")
            assert 'href="' in anchor
            assert "focus-visible:outline" in anchor
            assert _minimum_height(anchor) >= 44

    def test_vendor_home_cards_when_rendered_should_hide_their_decorative_icons(
        self,
    ) -> None:
        vendor = cast(User, VendorFactory())

        body = hub_body(vendor)

        for anchor in _home_card_anchors(body):
            assert 'aria-hidden="true"' in anchor
