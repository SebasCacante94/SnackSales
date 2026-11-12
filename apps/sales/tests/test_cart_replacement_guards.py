"""Server-side guards for replacing an assembled Sale Cart (UIX-067).

The UI opens the shared dialog and sends a hidden ``confirm=1`` field when the
cart has lines. These tests pin the second half of that contract: a direct or
stale POST without the acknowledgement cannot silently discard the draft, while
an empty cart keeps its direct one-step path.
"""

from __future__ import annotations

import pytest
from django.urls import reverse

from apps.sales.tests.armed_cart import arm_sale_cart
from apps.sales.views import SESSION_CART_KEY

pytestmark = [pytest.mark.django_db, pytest.mark.integration]

UNCONFIRMED_MESSAGE = "Confirma desde el diálogo"


class TestChangeClientReplacementGuard:
    """Changing Client with lines needs the dialog acknowledgement."""

    def test_with_items_and_no_confirmation_should_keep_the_cart(self) -> None:
        setup = arm_sale_cart()

        response = setup.http.post(reverse("sales:change_client"))

        assert response.status_code == 400
        assert UNCONFIRMED_MESSAGE in response.content.decode()
        assert SESSION_CART_KEY in setup.session

    def test_with_items_and_confirmation_should_clear_the_cart(self) -> None:
        setup = arm_sale_cart()

        response = setup.http.post(reverse("sales:change_client"), {"confirm": "1"})

        assert response.status_code == 302
        assert response["Location"] == reverse("sales:create")
        assert SESSION_CART_KEY not in setup.session

    def test_without_items_should_keep_the_direct_path(self) -> None:
        setup = arm_sale_cart()
        setup.http.post(reverse("sales:remove_item", args=[setup.product.pk]))

        response = setup.http.post(
            reverse("sales:change_client"), HTTP_HX_REQUEST="true"
        )

        assert response.status_code == 200
        assert "Selecciona un cliente" in response.content.decode()
        assert SESSION_CART_KEY not in setup.session


class TestNewSaleReplacementGuard:
    """Starting a new sale over assembled lines needs the same acknowledgement."""

    def test_with_items_and_no_confirmation_should_keep_the_cart(self) -> None:
        setup = arm_sale_cart()

        response = setup.http.post(reverse("sales:new_sale"))

        assert response.status_code == 400
        assert UNCONFIRMED_MESSAGE in response.content.decode()
        assert SESSION_CART_KEY in setup.session

    def test_with_items_and_confirmation_should_clear_the_cart(self) -> None:
        setup = arm_sale_cart()

        response = setup.http.post(reverse("sales:new_sale"), {"confirm": "1"})

        assert response.status_code == 302
        assert response["Location"] == reverse("sales:create")
        assert SESSION_CART_KEY not in setup.session

    def test_without_items_should_keep_the_direct_path(self) -> None:
        setup = arm_sale_cart()
        setup.http.post(reverse("sales:remove_item", args=[setup.product.pk]))

        response = setup.http.post(reverse("sales:new_sale"))

        assert response.status_code == 302
        assert response["Location"] == reverse("sales:create")
        assert SESSION_CART_KEY not in setup.session
