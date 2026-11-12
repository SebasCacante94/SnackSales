"""HTTP tests for the Vendor Home's explicit cart discard (UIX-041).

The Home card offers "Descartar" behind the shared confirmation dialog. This
module pins the endpoint behind that trigger: it clears only the caller's
server cart, marks the local recovery copy as spent, keeps the registered-Sale
contracts untouched, and refuses to run while a confirmation result is still
unresolved.
"""

from __future__ import annotations

from typing import cast

import pytest
from django.urls import reverse

from apps.accounts.models import User
from apps.accounts.permissions import set_user_permission
from apps.accounts.tests.factories import AdminFactory, VendorFactory
from apps.sales.cart import SESSION_CLEAR_RECOVERY_KEY
from apps.sales.models import Sale
from apps.sales.services import begin_confirmation_attempt
from apps.sales.tests.armed_cart import arm_sale_cart, with_foreign_cart
from apps.sales.views import SESSION_CART_KEY
from tests.sessions import screen_markup, signed_in_as

pytestmark = [pytest.mark.django_db, pytest.mark.integration]


class TestDiscardActiveCart:
    """The explicit discard clears the draft and returns to Inicio."""

    def test_discard_when_cart_exists_should_clear_it_and_redirect_home(self) -> None:
        setup = arm_sale_cart()

        response = setup.http.post(reverse("sales:discard_cart"), {"confirm": "1"})

        assert response.status_code == 302
        assert response["Location"] == reverse("accounts:dashboard")
        assert SESSION_CART_KEY not in setup.session
        assert Sale.objects.count() == 0

    def test_discard_should_mark_the_local_recovery_copy_as_spent(self) -> None:
        setup = arm_sale_cart()

        setup.http.post(reverse("sales:discard_cart"), {"confirm": "1"})
        assert setup.session[SESSION_CLEAR_RECOVERY_KEY] is True

        page = screen_markup(setup.http.get(reverse("accounts:dashboard")))

        assert "Venta en curso descartada." in page
        assert "data-sale-cart-recovery-clear" in page
        assert SESSION_CLEAR_RECOVERY_KEY not in setup.session

    def test_discard_message_should_render_below_the_greeting_and_auto_dismiss(
        self,
    ) -> None:
        setup = arm_sale_cart()

        setup.http.post(reverse("sales:discard_cart"), {"confirm": "1"})
        page = screen_markup(setup.http.get(reverse("accounts:dashboard")))

        assert page.count("Venta en curso descartada.") == 1
        assert page.index("Hola, ") < page.index("Venta en curso descartada.")
        assert page.index("Venta en curso descartada.") < page.index(
            'data-home-action="sales:create"'
        )
        assert 'data-auto-dismiss="4000"' in page
        assert 'x-init="start()"' in page
        assert 'aria-label="Cerrar aviso"' in page
        assert "h-11 w-11" in page
        assert 'role="status"' in page

    def test_discard_when_no_cart_exists_should_say_so_without_clearing_anything(
        self,
    ) -> None:
        vendor = cast(User, VendorFactory())
        http = signed_in_as(vendor)

        response = http.post(reverse("sales:discard_cart"))

        assert response.status_code == 302
        assert response["Location"] == reverse("accounts:dashboard")
        page = screen_markup(http.get(reverse("accounts:dashboard")))
        assert "No hay una venta en curso para descartar." in page
        assert SESSION_CLEAR_RECOVERY_KEY not in http.session

    def test_discard_when_cart_belongs_to_another_user_should_drop_and_explain(
        self,
    ) -> None:
        setup = arm_sale_cart()
        intruder = cast(User, VendorFactory())
        http = with_foreign_cart(intruder, setup)

        response = http.post(reverse("sales:discard_cart"))

        assert response.status_code == 302
        assert response["Location"] == reverse("accounts:dashboard")
        assert SESSION_CART_KEY not in http.session
        page = screen_markup(http.get(reverse("accounts:dashboard")))
        assert "Este carrito de venta no es tuyo y se descartó." in page


class TestDiscardActiveCartGuards:
    """Only a permitted POST can discard, and never around an unresolved attempt."""

    def test_discard_when_cart_has_items_without_confirmation_should_keep_it(
        self,
    ) -> None:
        setup = arm_sale_cart()

        response = setup.http.post(reverse("sales:discard_cart"))

        assert response.status_code == 400
        assert SESSION_CART_KEY in setup.session
        assert Sale.objects.count() == 0

    def test_discard_when_a_confirmation_is_pending_should_not_clear_the_cart(
        self,
    ) -> None:
        setup = arm_sale_cart()
        attempt = begin_confirmation_attempt(
            actor=setup.user, idempotency_key="home-discard-pending"
        )

        response = setup.http.post(reverse("sales:discard_cart"))

        assert response.status_code == 302
        assert response["Location"] == reverse(
            "sales:resolve_confirmation", args=[attempt.pk]
        )
        assert SESSION_CART_KEY in setup.session

    def test_discard_when_sales_create_is_missing_should_be_forbidden(self) -> None:
        setup = arm_sale_cart()
        set_user_permission(
            setup.user, "sales.create", grant=False, actor=AdminFactory()
        )

        response = setup.http.post(reverse("sales:discard_cart"))

        assert response.status_code == 403
        assert SESSION_CART_KEY in setup.session

    def test_discard_when_requested_with_get_should_be_rejected(self) -> None:
        setup = arm_sale_cart()

        response = setup.http.get(reverse("sales:discard_cart"))

        assert response.status_code == 405
        assert SESSION_CART_KEY in setup.session
