"""HTTP tests for the Vendor Home "Venta en curso" card (UIX-041).

The card is the Vendor branch's contextual block: it exists only while the
server Sale Cart has a selected Client, and it turns that hidden session state
into a visible resume-or-discard decision before "Nueva venta". This module
owns the card's visible contract: its content, placement, actions, permission
gate, cart ownership/expiry handling and constant query cost. The discard
endpoint itself is pinned by the sales suite.
"""

from __future__ import annotations

from datetime import timedelta
from typing import cast
from unittest.mock import patch

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import User
from apps.accounts.permissions import set_user_permission
from apps.accounts.tests.factories import AdminFactory, VendorFactory
from apps.pricing.services import add_pricelist_item
from apps.products.tests.factories import ProductFactory
from apps.sales.cart_recovery import ACCEPTED_PRICES_KEY
from apps.sales.tests.armed_cart import (
    ArmedSaleCart,
    arm_sale_cart,
    with_foreign_cart,
)
from apps.sales.views import SESSION_CART_KEY
from tests.markup import anchor_with_attribute, confirm_trigger_count
from tests.sessions import hub_body, screen_markup, signed_in_as

pytestmark = [pytest.mark.django_db, pytest.mark.integration]

CARD_MARKER = "data-home-active-cart"

#: The whole Vendor Home GET measured with an active cart: the nine queries of
#: the no-cart baseline plus the one Client read the preview resolves. The card
#: deliberately resolves no prices, so this number is also the growth proof
#: recorded next to it. Company identity ticket 02 adds the single CompanyLogo
#: read to both baselines.
VENDOR_HOME_CART_QUERY_BASELINE = 10


def _card(body: str) -> str:
    """Return the active-cart section, failing loudly when it is absent."""
    assert CARD_MARKER in body, "the active-cart card did not render"
    index = body.index(CARD_MARKER)
    start = body.rindex("<section", 0, index)
    end = body.index("</section>", index) + len("</section>")
    return body[start:end]


def _home_body(setup: ArmedSaleCart) -> str:
    """Render Inicio on the session that already holds the armed cart."""
    return screen_markup(setup.http.get(reverse("accounts:dashboard")))


def _home_html(setup: ArmedSaleCart) -> str:
    """Render the full shell for the session that holds the armed cart."""
    return setup.http.get(reverse("accounts:dashboard")).content.decode()


class TestActiveCartCardContent:
    """The card names the draft and summarises it without exposing product names."""

    def test_card_when_cart_has_client_and_items_should_show_client_count_and_total(
        self,
    ) -> None:
        setup = arm_sale_cart(price=1500, units=2)

        card = _card(_home_body(setup))

        assert "Venta en curso" in card
        assert setup.business_name in card
        assert "1 producto" in card
        assert "~$ 3.000" in card
        assert "1 productos" not in card

    def test_card_should_keep_product_names_out_of_the_home(self) -> None:
        setup = arm_sale_cart()

        body = _home_body(setup)

        assert setup.product.name not in body

    def test_card_when_cart_has_no_items_should_say_so_and_omit_the_total(self) -> None:
        setup = arm_sale_cart()
        setup.http.post(reverse("sales:remove_item", args=[setup.product.pk]))

        card = _card(_home_body(setup))

        assert "Aún sin productos" in card
        assert "~$" not in card

    def test_card_should_count_products_not_units(self) -> None:
        setup = arm_sale_cart(price=1500, units=2)
        second = ProductFactory(name="Papas Naturales")
        add_pricelist_item(setup.client_obj.price_list, second, 1000)
        setup.http.post(
            reverse("sales:add_item"),
            {"product": str(second.pk), "quantity": "1"},
        )

        card = _card(_home_body(setup))

        assert "2 productos" in card
        assert "~$ 4.000" in card

    def test_card_when_no_price_reference_exists_should_show_the_count_only(
        self,
    ) -> None:
        setup = arm_sale_cart()
        session = setup.session
        cart = session[SESSION_CART_KEY]
        cart.pop(ACCEPTED_PRICES_KEY)
        session.save()

        card = _card(_home_body(setup))

        assert "1 producto" in card
        assert "~$" not in card


class TestActiveCartCardPlacementAndActions:
    """The card sits before Nueva venta and offers the two approved actions."""

    def test_card_should_render_between_the_greeting_and_new_sale(self) -> None:
        setup = arm_sale_cart()

        body = _home_body(setup)

        assert body.index("Hola, ") < body.index(CARD_MARKER)
        assert body.index(CARD_MARKER) < body.index('data-home-action="sales:create"')

    def test_continue_should_open_the_existing_sale_flow(self) -> None:
        setup = arm_sale_cart()

        card = _card(_home_body(setup))

        assert f'href="{reverse("sales:create")}"' in card
        assert "Continuar" in card
        assert "min-h-[44px]" in card

    def test_discard_should_use_the_shared_confirmation_dialog(self) -> None:
        setup = arm_sale_cart()

        response = setup.http.get(reverse("accounts:dashboard"))
        body = screen_markup(response)
        card = _card(body)

        assert confirm_trigger_count(response.content.decode()) == 2
        assert card.count("data-confirm-open") == 1
        assert "data-confirm-open" in card
        assert 'data-confirm-title="Descartar venta en curso"' in card
        assert f'data-confirm-url="{reverse("sales:discard_cart")}"' in card
        assert 'data-confirm-mode="form"' in card
        assert 'data-confirm-method="POST"' in card
        assert 'data-confirm-tone="danger"' in card
        assert 'data-confirm-initial-focus="cancel"' in card
        assert 'data-confirm-field-confirm="1"' in card
        assert "data-confirm-guard-submit" in card
        assert "Descartar" in card


class TestNewSaleDraftGuard:
    """Nueva venta protects assembled work and yields the primary hierarchy."""

    def test_new_sale_card_when_draft_has_items_should_open_the_guard(self) -> None:
        setup = arm_sale_cart(price=10000, units=1)

        anchor = anchor_with_attribute(
            _home_body(setup), 'data-home-action="sales:create"'
        )

        assert "border border-gray-200" in anchor
        assert "border-2 border-blue-600" not in anchor
        assert "bg-gray-100 text-gray-700" in anchor
        assert "data-confirm-open" in anchor
        assert 'data-confirm-title="Tienes una venta en curso"' in anchor
        assert setup.business_name in anchor
        assert "~$ 10.000" in anchor
        assert f'data-confirm-url="{reverse("sales:new_sale")}"' in anchor
        assert f'data-confirm-cancel-url="{reverse("sales:create")}"' in anchor
        assert 'data-confirm-cancel-tone="primary"' in anchor
        assert 'data-confirm-field-confirm="1"' in anchor
        assert 'data-confirm-initial-focus="cancel"' in anchor
        assert 'hx-boost="false"' in anchor

    def test_new_sale_card_when_draft_has_no_items_should_go_directly(self) -> None:
        setup = arm_sale_cart()
        setup.http.post(reverse("sales:remove_item", args=[setup.product.pk]))

        anchor = anchor_with_attribute(
            _home_body(setup), 'data-home-action="sales:create"'
        )

        assert "border border-gray-200" in anchor
        assert f'href="{reverse("sales:create")}"' in anchor
        assert "data-confirm-open" not in anchor
        assert 'hx-boost="false"' not in anchor

    def test_new_sale_card_without_draft_should_keep_the_primary_border(self) -> None:
        vendor = cast(User, VendorFactory())

        anchor = anchor_with_attribute(
            hub_body(vendor), 'data-home-action="sales:create"'
        )

        assert "border-2 border-blue-600" in anchor
        assert "data-confirm-open" not in anchor


class TestSidebarDraftIndicator:
    """The shell always signals a live draft next to Nueva venta."""

    def test_home_should_expose_the_cart_flags_for_the_shell_sync(self) -> None:
        setup = arm_sale_cart()

        html = _home_html(setup)

        assert 'data-sale-cart="true"' in html
        assert 'data-sale-cart-has-items="true"' in html
        assert "data-sidebar-cart-indicator" in html
        assert 'id="sidebar-draft-badge"' in html
        assert 'data-sale-cart-active="true"' in html

    def test_shell_should_sync_the_indicator_from_the_swapped_page(self) -> None:
        setup = arm_sale_cart()

        html = _home_html(setup)

        assert "data-sale-cart-has-items" in html
        assert "document.querySelector('#sidebar-draft-badge')" in html
        assert "classList.toggle('hidden', !saleCart)" in html
        assert "setAttribute('data-confirm-open', '')" in html
        assert "removeAttribute('data-confirm-open')" in html

    def test_shell_should_revalidate_bfcache_and_htmx_history(self) -> None:
        setup = arm_sale_cart()

        html = _home_html(setup)

        assert "window.addEventListener('pageshow'" in html
        assert "event.persisted" in html
        assert "htmx:historyRestore" in html
        assert "window.location.reload()" in html

    def test_shell_should_not_reload_a_fresh_history_cache_miss(self) -> None:
        """UIX-107/UIX-109: a cache miss syncs from its fresh response.

        htmx swaps only the children of ``#main-content`` on a cache miss, so
        the response main's ``data-page-title``/``data-active-nav`` must be
        adopted before ``syncUI`` runs; otherwise the header and sidebar keep
        the page being left. Reloading is reserved for a cached snapshot.
        """
        setup = arm_sale_cart()

        html = _home_html(setup)

        assert "event.detail" in html
        assert "cacheMiss" in html
        assert "if (event.detail && event.detail.cacheMiss) {" in html
        assert "adoptRestoredMainAttributes" in html
        assert "serverResponse" in html
        assert "data-page-title" in html
        assert "syncUI();" in html

    def test_shell_should_close_overlays_before_saving_or_restoring_history(
        self,
    ) -> None:
        setup = arm_sale_cart()

        html = _home_html(setup)

        assert 'id="mobile-drawer-overlay"' in html
        assert "closeShellOverlays" in html
        assert "htmx:beforeHistorySave" in html
        assert "pagehide" in html
        assert "shell:before-navigation" in html
        assert "leave(cancelUrl)" in html
        assert "modal.style.display = 'none'" in html

    def test_sidebar_when_cart_has_items_should_show_badge_and_guard(self) -> None:
        setup = arm_sale_cart(price=10000, units=1)

        anchor = anchor_with_attribute(_home_html(setup), 'data-sale-cart-link="true"')

        assert "data-sidebar-cart-indicator" in anchor
        assert "venta en curso" in anchor
        assert "data-confirm-open" in anchor
        assert f'data-confirm-url="{reverse("sales:new_sale")}"' in anchor
        assert f'data-confirm-cancel-url="{reverse("sales:create")}"' in anchor
        assert 'data-confirm-cancel-tone="primary"' in anchor
        assert 'data-confirm-field-confirm="1"' in anchor
        assert "~$ 10.000" in anchor
        assert 'hx-boost="false"' in anchor

    def test_sidebar_when_cart_has_no_items_should_show_badge_without_guard(
        self,
    ) -> None:
        setup = arm_sale_cart()
        setup.http.post(reverse("sales:remove_item", args=[setup.product.pk]))

        anchor = anchor_with_attribute(_home_html(setup), 'data-sale-cart-link="true"')

        assert "data-sidebar-cart-indicator" in anchor
        assert "data-confirm-open" not in anchor

    def test_sidebar_on_another_page_should_show_the_badge_and_generic_guard(
        self,
    ) -> None:
        setup = arm_sale_cart()

        html = setup.http.get(reverse("products:list")).content.decode()
        anchor = anchor_with_attribute(html, 'data-sale-cart-link="true"')

        assert "data-sidebar-cart-indicator" in anchor
        assert "data-confirm-open" in anchor
        assert 'data-confirm-title="Tienes una venta en curso"' in anchor
        assert "Ya tienes un pedido iniciado. Si empiezas una nueva venta" in anchor
        assert "~$" not in anchor

    def test_sidebar_without_a_cart_should_hide_the_badge(self) -> None:
        vendor = cast(User, VendorFactory())
        http = signed_in_as(vendor)

        html = http.get(reverse("accounts:dashboard")).content.decode()
        anchor = anchor_with_attribute(html, 'data-sale-cart-link="true"')

        assert "data-sidebar-cart-indicator" in anchor
        assert "bg-amber-500 hidden" in anchor
        assert "data-confirm-open" not in anchor


class TestActiveCartCardStates:
    """Only a live, owned cart with a Client produces the card."""

    def test_home_without_a_cart_should_not_render_the_card(self) -> None:
        vendor = cast(User, VendorFactory())

        body = hub_body(vendor)

        assert CARD_MARKER not in body
        assert "Venta en curso" not in body

    def test_card_when_sales_create_is_missing_should_not_render_or_read_the_cart(
        self,
    ) -> None:
        setup = arm_sale_cart()
        set_user_permission(
            setup.user, "sales.create", grant=False, actor=AdminFactory()
        )

        with patch("apps.accounts.views.read_owned_cart") as read:
            body = _home_body(setup)

        read.assert_not_called()
        assert CARD_MARKER not in body

    def test_card_when_cart_belongs_to_another_user_should_be_dropped_and_explained(
        self,
    ) -> None:
        setup = arm_sale_cart()
        intruder = cast(User, VendorFactory())
        http = with_foreign_cart(intruder, setup)

        body = screen_markup(http.get(reverse("accounts:dashboard")))

        assert CARD_MARKER not in body
        assert "Este carrito de venta no es tuyo y se descartó." in body
        assert SESSION_CART_KEY not in http.session

    def test_card_when_cart_is_expired_should_not_render_and_should_be_cleared(
        self,
    ) -> None:
        setup = arm_sale_cart()
        session = setup.session
        cart = session[SESSION_CART_KEY]
        cart["cart_saved_at"] = (timezone.now() - timedelta(hours=13)).isoformat()
        session.save()

        body = _home_body(setup)

        assert CARD_MARKER not in body
        assert SESSION_CART_KEY not in setup.session

    def test_card_when_cart_has_no_selected_client_should_not_render(self) -> None:
        setup = arm_sale_cart()
        session = setup.session
        cart = session[SESSION_CART_KEY]
        cart.pop("client_id")
        session.save()

        body = _home_body(setup)

        assert CARD_MARKER not in body
        assert SESSION_CART_KEY in setup.session


class TestActiveCartCardPerformance:
    """The preview resolves one Client and never one price per line."""

    def test_card_query_count_when_lines_grow_should_not_grow(self) -> None:
        setup = arm_sale_cart(price=1500, units=1)
        http = setup.http
        assert http.get(reverse("accounts:dashboard")).status_code == 200

        with CaptureQueriesContext(connection) as one_line:
            response = http.get(reverse("accounts:dashboard"))

        assert response.status_code == 200
        assert CARD_MARKER in screen_markup(response)

        for index in range(4):
            extra = ProductFactory(name=f"Papas Extra {index}")
            add_pricelist_item(setup.client_obj.price_list, extra, 1500)
            http.post(
                reverse("sales:add_item"),
                {"product": str(extra.pk), "quantity": "1"},
            )

        with CaptureQueriesContext(connection) as five_lines:
            response = http.get(reverse("accounts:dashboard"))

        assert response.status_code == 200
        assert "5 productos" in _card(screen_markup(response))
        assert len(one_line) == VENDOR_HOME_CART_QUERY_BASELINE
        assert len(five_lines) == VENDOR_HOME_CART_QUERY_BASELINE
