"""HTTP tests for the safe "Cambiar cliente" guard (UIX-065).

Changing Client discards the assembled lines because prices are resolved per
Client. The cart header now states that consequence before the POST when there
is work to lose, and keeps the direct fragment swap when the cart is empty.
This module owns that visible contract; the endpoint's clearing behaviour
stays pinned by the sale-flow suite.
"""

from __future__ import annotations

import re

import pytest
from django.urls import reverse

from apps.sales.tests.armed_cart import arm_sale_cart
from tests.markup import confirm_trigger_count
from tests.sessions import screen_markup

pytestmark = [pytest.mark.django_db, pytest.mark.integration]

_CHANGE_CLIENT_RE = re.compile(r"<button\b[^>]*\bdata-change-client\b[^>]*>")


def _change_client_tag(body: str) -> str:
    """Return the cart header's Change Client opening tag."""
    match = _CHANGE_CLIENT_RE.search(body)
    assert match is not None, "the change-client control did not render"
    return match.group(0)


class TestChangeClientGuard:
    """Assembled lines require a confirmation; an empty cart stays direct."""

    def test_change_client_when_cart_has_items_should_confirm_the_reset(self) -> None:
        setup = arm_sale_cart()

        response = setup.http.get(reverse("sales:create"))
        body = screen_markup(response)
        tag = _change_client_tag(body)

        # Two triggers on an armed cart: the Change Client guard and the
        # sale confirmation dialog that the green bar control opens (UIX-071).
        assert confirm_trigger_count(response.content.decode()) == 2
        assert "data-confirm-open" in tag
        assert 'data-confirm-title="Cambiar cliente"' in tag
        assert setup.business_name in tag
        assert "Se quitarán los productos agregados." in tag
        assert "los precios se resolverán de nuevo" in tag
        assert 'data-confirm-mode="form"' in tag
        assert 'data-confirm-method="POST"' in tag
        assert f'data-confirm-url="{reverse("sales:change_client")}"' in tag
        assert 'data-confirm-field-confirm="1"' in tag
        assert 'data-confirm-initial-focus="cancel"' in tag
        assert "hx-post" not in tag

    def test_change_client_when_cart_is_empty_should_swap_directly(self) -> None:
        setup = arm_sale_cart()
        setup.http.post(reverse("sales:remove_item", args=[setup.product.pk]))

        body = screen_markup(setup.http.get(reverse("sales:create")))
        tag = _change_client_tag(body)

        assert "data-confirm-open" not in tag
        assert 'data-confirm-field-confirm="1"' not in tag
        assert f'hx-post="{reverse("sales:change_client")}"' in tag
        assert 'hx-target="#sale-workspace"' in tag
        assert 'hx-swap="innerHTML"' in tag
        assert 'hx-select="unset"' in tag
