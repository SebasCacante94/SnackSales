"""Out-of-band synchronization of the sidebar badge and Change guard (UIX-067).

Cart mutations are fragment requests that never re-render the shell's sidebar.
These tests pin the OOB bridge: every relevant response carries a fresh badge
and the Change control with the guard state matching the new item count.
"""

from __future__ import annotations

import re
from typing import cast

import pytest
from django.urls import reverse

from apps.accounts.models import User
from apps.accounts.tests.factories import VendorFactory
from apps.customers.tests.factories import ClientFactory
from apps.pricing.tests.factories import default_price_list
from apps.sales.tests.armed_cart import arm_sale_cart
from tests.sessions import signed_in_as

pytestmark = [pytest.mark.django_db, pytest.mark.integration]

BADGE_ID = "sidebar-draft-badge"
CONTROL_ID = "change-client-control"


def _opening_tag(body: str, element_id: str) -> str:
    """Return the opening tag of the element carrying ``element_id``."""
    pattern = rf"<[a-zA-Z][^>]*\bid=\"{re.escape(element_id)}\"[^>]*>"
    match = re.search(pattern, body, re.DOTALL)
    assert match is not None, f"missing {element_id} in {body[:120]!r}"
    return match.group(0)


class TestCartMutationSync:
    """Adding/removing a line keeps the outside shell in step."""

    def test_adding_an_item_should_oob_update_the_guard_and_badge(self) -> None:
        setup = arm_sale_cart()
        setup.http.post(reverse("sales:remove_item", args=[setup.product.pk]))

        response = setup.http.post(
            reverse("sales:add_item"),
            {"product": str(setup.product.pk), "quantity": "1"},
        )

        body = response.content.decode()
        control = _opening_tag(body, CONTROL_ID)
        badge = _opening_tag(body, BADGE_ID)
        assert 'hx-swap-oob="true"' in control
        assert "data-confirm-open" in control
        assert 'data-confirm-field-confirm="1"' in control
        assert 'hx-swap-oob="true"' in badge
        assert 'data-sale-cart-active="true"' in badge
        assert 'data-sale-cart-has-items="true"' in badge

    def test_removing_the_last_item_should_oob_restore_the_direct_control(self) -> None:
        setup = arm_sale_cart()

        response = setup.http.post(
            reverse("sales:remove_item", args=[setup.product.pk])
        )

        body = response.content.decode()
        control = _opening_tag(body, CONTROL_ID)
        badge = _opening_tag(body, BADGE_ID)
        assert 'hx-swap-oob="true"' in control
        assert "data-confirm-open" not in control
        assert f'hx-post="{reverse("sales:change_client")}"' in control
        assert 'data-sale-cart-active="true"' in badge
        assert 'data-sale-cart-has-items="false"' in badge
        assert "hidden" in badge

    def test_live_edit_should_also_carry_the_oob_sync(self) -> None:
        setup = arm_sale_cart()

        response = setup.http.post(
            reverse("sales:add_item"),
            {"product": str(setup.product.pk), "quantity": "2", "live": "1"},
        )

        body = response.content.decode()
        assert 'id="change-client-control"' in body
        assert 'hx-swap-oob="true"' in _opening_tag(body, CONTROL_ID)
        assert 'hx-swap-oob="true"' in _opening_tag(body, BADGE_ID)


class TestStepTransitionsSync:
    """Selecting and leaving the client step also updates the shell."""

    def test_selecting_a_client_should_oob_activate_the_badge(self) -> None:
        vendor = cast(User, VendorFactory())
        client_obj = ClientFactory(price_list=default_price_list())
        http = signed_in_as(vendor)

        response = http.post(
            reverse("sales:select_client", args=[client_obj.pk]),
            HTTP_HX_REQUEST="true",
        )

        badge = _opening_tag(response.content.decode(), BADGE_ID)
        assert 'hx-swap-oob="true"' in badge
        assert 'data-sale-cart-active="true"' in badge
        assert 'data-sale-cart-has-items="false"' in badge

    def test_changing_client_without_items_should_oob_hide_the_badge(self) -> None:
        setup = arm_sale_cart()
        setup.http.post(reverse("sales:remove_item", args=[setup.product.pk]))

        response = setup.http.post(
            reverse("sales:change_client"), HTTP_HX_REQUEST="true"
        )

        badge = _opening_tag(response.content.decode(), BADGE_ID)
        assert 'hx-swap-oob="true"' in badge
        assert 'data-sale-cart-active="false"' in badge
        assert 'data-sale-cart-has-items="false"' in badge
        assert "hidden" in badge
