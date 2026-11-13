"""Recovery after logout for a confirmation with an uncertain outcome.

A confirmation whose response was lost must be resolvable by the server
alone: after signing in again - from a fresh session, another device, or with
no local copy of anything - the Vendor lands on the attempt's result and
learns whether the Sale was registered. The row is found by actor, never by a
key kept in the previous session or in ``localStorage`` (ADR 0017).

Three states, three consequences:

* ``pending`` - the original request may still be running. The screen says so
  and offers one explicit verification; it never declares failure while the
  lock is held, and only this state blocks starting or confirming another Sale.
* ``confirmed`` - the receipt is rendered through the normal Sale ownership
  rules. Confirming is final (UIX-070): there is no acknowledgment POST and
  the next sale may start immediately.
* ``failed`` - no Sale was registered, nothing blocks, and the screen says so.

Everything is asserted through the HTTP surface and the persisted attempt:
status codes, redirects, rendered content, the store timestamps and the
number of Sales. The armed cart comes from the shared ``armed_cart`` seam.
"""

from __future__ import annotations

from typing import cast

import pytest
from django.test import Client as HttpClient
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import User
from apps.accounts.tests.factories import VendorFactory
from apps.sales.models import Receipt, Sale, SaleConfirmationAttempt
from apps.sales.services import (
    begin_confirmation_attempt,
    cancel_sale,
    fail_confirmation_attempt,
    modify_sale,
)
from apps.sales.tests.armed_cart import ArmedSaleCart, arm_sale_cart
from apps.sales.tests.attempts import expire_confirmation_attempt
from apps.sales.views import SESSION_CART_KEY
from tests.sessions import screen_markup, signed_in_as

pytestmark = pytest.mark.django_db

#: The two state labels the recovery screen must make unmistakable. The
#: confirmed state reuses the receipt's own "Venta registrada" badge; these
#: are the other two answers.
IN_PROGRESS_WORDING = "Confirmación en curso"
FAILED_WORDING = "Venta no registrada"

#: The explicit verification the pending screen offers instead of polling.
VERIFY_LABEL = "Verificar de nuevo"


def _confirmed_sale(setup: ArmedSaleCart) -> tuple[Sale, SaleConfirmationAttempt]:
    """Confirm the armed cart and return its Sale and attempt."""
    setup.confirm()
    return Sale.objects.get(), SaleConfirmationAttempt.objects.get()


def _recovery_url(attempt: SaleConfirmationAttempt) -> str:
    """Return the recovery screen URL of one attempt."""
    return reverse("sales:resolve_confirmation", args=[attempt.pk])


def _recovery_body(http: HttpClient, attempt: SaleConfirmationAttempt) -> str:
    """GET the recovery screen as ``http`` and return the screen markup."""
    response = http.get(_recovery_url(attempt))
    assert response.status_code == 200
    return screen_markup(response)


def _second_cart_for(setup: ArmedSaleCart, key: str) -> dict[str, object]:
    """Return a cart owned by ``setup``'s Vendor with a different key.

    Written directly into the session on purpose: the create/confirm flow
    will not build a second cart while an attempt blocks it, which is the
    rule under test here. The shape is the one every cart accessor reads.
    """
    return {
        "client_id": str(setup.client_obj.pk),
        "items": {str(setup.product.pk): 1},
        "idempotency_key": key,
        "owner_id": str(setup.user.pk),
        "cart_saved_at": timezone.now().isoformat(),
    }


class TestLoginFindsTheActorsAttempt:
    """The hub resolves after login by actor, with no session or local key."""

    def test_a_pending_attempt_should_send_the_hub_to_its_result(self) -> None:
        """The Vendor sees "in progress", not the workspace, after login."""
        vendor = cast(User, VendorFactory())
        attempt = begin_confirmation_attempt(actor=vendor, idempotency_key="pending-1")
        http = signed_in_as(vendor)

        response = http.get(reverse("accounts:dashboard"))

        assert response.status_code == 302
        assert response["Location"] == _recovery_url(attempt)
        body = screen_markup(http.get(response["Location"]))
        assert IN_PROGRESS_WORDING in body
        assert VERIFY_LABEL in body

    def test_a_confirmed_attempt_should_not_block_the_hub(self) -> None:
        """A confirmed Sale is final: Inicio opens without a second step.

        The attempt remains available for recovery by direct URL, but it never
        intercepts ordinary navigation (UIX-070).
        """
        setup = arm_sale_cart()
        _sale, _attempt = _confirmed_sale(setup)
        http = signed_in_as(setup.user)

        response = http.get(reverse("accounts:dashboard"))

        assert response.status_code == 200
        assert 'data-home-action="sales:create"' in screen_markup(response)

    def test_a_failed_attempt_should_not_send_the_hub_anywhere(self) -> None:
        """Failure already answered the question, so the workspace opens."""
        vendor = cast(User, VendorFactory())
        attempt = begin_confirmation_attempt(actor=vendor, idempotency_key="failed-1")
        fail_confirmation_attempt(actor=vendor, idempotency_key=attempt.idempotency_key)
        http = signed_in_as(vendor)

        response = http.get(reverse("accounts:dashboard"))

        assert response.status_code == 200

    def test_another_users_attempt_should_be_invisible_to_the_hub(self) -> None:
        """The lookup is actor-scoped, so one Vendor never blocks another."""
        owner = cast(User, VendorFactory())
        begin_confirmation_attempt(actor=owner, idempotency_key="owned-by-other")
        http = signed_in_as(cast(User, VendorFactory()))

        response = http.get(reverse("accounts:dashboard"))

        assert response.status_code == 200

    def test_a_fresh_session_should_still_resolve_the_attempt(self) -> None:
        """No session and no localStorage: the actor's row is the whole input.

        The confirmation is produced in one client, then a brand-new login
        (the previous session is gone) opens the recovery screen directly.
        """
        setup = arm_sale_cart()
        sale, attempt = _confirmed_sale(setup)

        fresh = signed_in_as(setup.user)
        response = fresh.get(_recovery_url(attempt))

        assert response.status_code == 200
        assert sale.receipt.number in screen_markup(response)


class TestBlockingWhileTheResultIsUnresolved:
    """Only a pending result forbids starting another Sale."""

    def test_the_create_screen_when_pending_should_redirect_to_recovery(self) -> None:
        vendor = cast(User, VendorFactory())
        attempt = begin_confirmation_attempt(actor=vendor, idempotency_key="pending-2")
        http = signed_in_as(vendor)

        response = http.get(reverse("sales:create"))

        assert response.status_code == 302
        assert response["Location"] == _recovery_url(attempt)

    def test_the_create_screen_when_confirmed_should_open_normally(self) -> None:
        """A confirmed Sale never intercepts the next sale (UIX-070)."""
        setup = arm_sale_cart()
        _sale, _attempt = _confirmed_sale(setup)

        response = setup.http.get(reverse("sales:create"))

        assert response.status_code == 200
        assert "Selecciona un cliente" in screen_markup(response)

    def test_a_client_selection_when_pending_should_not_create_a_cart(self) -> None:
        """An HTMX interaction is redirected before it can start a cart."""
        setup = arm_sale_cart()
        attempt = begin_confirmation_attempt(
            actor=setup.user, idempotency_key="pending-selection"
        )
        fresh = signed_in_as(setup.user)

        response = fresh.post(
            reverse("sales:select_client", args=[setup.client_obj.pk]),
            HTTP_HX_REQUEST="true",
        )

        assert response.status_code == 200
        assert response["HX-Redirect"] == _recovery_url(attempt)
        assert SESSION_CART_KEY not in fresh.session

    def test_confirming_a_different_cart_when_pending_should_register_nothing(
        self,
    ) -> None:
        """A different key is a second Sale, so it waits for the first result."""
        setup = arm_sale_cart()
        attempt = begin_confirmation_attempt(
            actor=setup.user, idempotency_key="pending-confirm"
        )
        session = setup.http.session
        session[SESSION_CART_KEY] = _second_cart_for(setup, "another-key")
        session.modified = True
        session.save()

        response = setup.http.post(reverse("sales:confirm"))

        assert response.status_code == 302
        assert response["Location"] == _recovery_url(attempt)
        assert not Sale.objects.exists()

    def test_a_pending_attempt_with_the_same_key_should_allow_the_retry(self) -> None:
        """The same key is the same Sale, resolved under the attempt lock."""
        setup = arm_sale_cart()
        key = cast(str, setup.cart["idempotency_key"])
        begin_confirmation_attempt(actor=setup.user, idempotency_key=key)

        response = setup.confirm()

        sale = Sale.objects.get()
        attempt = SaleConfirmationAttempt.objects.get()
        assert response["Location"] == reverse("sales:created", args=[sale.pk])
        assert attempt.status == SaleConfirmationAttempt.Status.CONFIRMED

    def test_starting_a_new_sale_when_pending_should_not_clear_the_cart(self) -> None:
        """The explicit "Nueva venta" also waits for the unresolved result."""
        setup = arm_sale_cart()
        attempt = begin_confirmation_attempt(
            actor=setup.user, idempotency_key="pending-3"
        )

        response = setup.http.post(reverse("sales:new_sale"))

        assert response.status_code == 302
        assert response["Location"] == _recovery_url(attempt)
        assert SESSION_CART_KEY in setup.session

    def test_a_failed_attempt_should_not_block_a_new_sale(self) -> None:
        setup = arm_sale_cart()
        attempt = begin_confirmation_attempt(
            actor=setup.user, idempotency_key="failed-2"
        )
        fail_confirmation_attempt(
            actor=setup.user, idempotency_key=attempt.idempotency_key
        )

        response = setup.http.get(reverse("sales:create"))

        assert response.status_code == 200


class TestPendingResolution:
    """A pending attempt past its lease becomes failed on verification."""

    def test_a_pending_attempt_past_its_lease_should_become_failed(self) -> None:
        """Verification resolves the uncertainty; it never guesses failure."""
        vendor = cast(User, VendorFactory())
        attempt = begin_confirmation_attempt(actor=vendor, idempotency_key="stale-1")
        expire_confirmation_attempt(attempt)
        http = signed_in_as(vendor)

        body = _recovery_body(http, attempt)

        attempt.refresh_from_db()
        assert attempt.status == SaleConfirmationAttempt.Status.FAILED
        assert FAILED_WORDING in body
        assert "No se creó ninguna venta" in body


class TestDefinitiveReceipt:
    """The recovery screen shows the current receipt, modified/cancelled included."""

    def test_a_modified_sale_should_be_shown_as_modified(self) -> None:
        """The same representation ticket 04 gave the receipt is used here."""
        setup = arm_sale_cart()
        sale, attempt = _confirmed_sale(setup)
        item = sale.items.get()
        modify_sale(
            sale=sale,
            actor=setup.user,
            items=[
                {
                    "item": item,
                    "product": None,
                    "quantity": item.quantity + 1,
                }
            ],
            expected_version=sale.version,
        )

        body = _recovery_body(setup.http, attempt)

        assert "Venta modificada" in body
        assert "Modificada:" in body
        assert setup.user.get_full_name() in body

    def test_a_cancelled_modified_sale_should_show_cancellation_as_history(
        self,
    ) -> None:
        """Cancellation is the primary state; the modification is not hidden."""
        setup = arm_sale_cart()
        sale, attempt = _confirmed_sale(setup)
        item = sale.items.get()
        modify_sale(
            sale=sale,
            actor=setup.user,
            items=[
                {
                    "item": item,
                    "product": None,
                    "quantity": item.quantity + 1,
                }
            ],
            expected_version=sale.version,
        )
        cancel_sale(sale=sale, actor=setup.user, reason="error_al_registrar")

        body = _recovery_body(setup.http, attempt)

        assert "Venta anulada" in body
        assert "Venta modificada" not in body
        assert "Referencia hist" in body

    def test_the_receipt_identity_should_not_change_on_recovery(self) -> None:
        """Recovery reads the one Receipt; it never issues another number."""
        setup = arm_sale_cart()
        sale, attempt = _confirmed_sale(setup)
        number = sale.receipt.number

        body = _recovery_body(setup.http, attempt)

        assert number in body
        assert Receipt.objects.count() == 1

    def test_the_pending_screen_should_offer_verification_not_polling(self) -> None:
        """Checking again is a deliberate GET, never a timer or a socket."""
        vendor = cast(User, VendorFactory())
        attempt = begin_confirmation_attempt(actor=vendor, idempotency_key="pending-6")
        http = signed_in_as(vendor)

        body = _recovery_body(http, attempt)

        assert VERIFY_LABEL in body
        assert _recovery_url(attempt) in body
        assert 'hx-trigger="every' not in body
        assert "setInterval" not in body
