"""Uncertain-outcome recovery and the visual double-submit guard (ticket 07).

A Vendor confirms a sale on the street and the response is lost: the Sale is
registered, but the browser never heard it. Reporting that as a failure is a
lie, and registering it again would be worse. The confirmation is already
idempotent under the cart's key (BR-020, untouched here), and this ticket
adds the other half: when the session *did* persist, the cart is gone, and a
retried confirmation finds a recovery marker pointing at the Sale it already
registered - the Vendor is redirected to that Sale's receipt instead of being
silently parked at the start of the flow.

The marker and the cart's close are written in the same session write, so they
cannot diverge: either both land (a retry recovers through the marker) or
neither does (the cart - key included - survives and the replay dedupes).
The marker is only ever honoured for a Sale owned by the Vendor in session, it
is not consumed by a recovery, and starting a new sale invalidates it.

The visual guard on the confirm control is UX only; the guarantee stays with
the service's idempotency. Everything here is asserted through the Vendor
sales views with the Django test client - status, redirects, rendered
content, session state and database state - never through an internal helper.

The armed cart itself comes from ``apps.sales.tests.armed_cart``, the shared
seam ticket 05/06/07 all sit on.
"""

from __future__ import annotations

import re
import uuid
from typing import cast

import pytest
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import User
from apps.accounts.tests.factories import VendorFactory
from apps.audit.models import AuditLog
from apps.customers.services import deactivate_client
from apps.customers.tests.factories import ClientFactory
from apps.pricing.models import PriceListItem
from apps.pricing.services import update_pricelist_item
from apps.pricing.tests.factories import default_price_list
from apps.sales.models import Receipt, Sale, SaleConfirmationAttempt
from apps.sales.services import (
    acknowledge_confirmation_attempt,
    present_confirmation_attempt,
)
from apps.sales.tests.armed_cart import (
    DEFAULT_UNIT_PRICE,
    ArmedSaleCart,
    arm_sale_cart,
)
from apps.sales.views import LAST_CONFIRMED_SALE_KEY, SESSION_CART_KEY
from tests.markup import page_head, submit_button_opening_tag
from tests.sessions import screen_markup, signed_in_as

pytestmark = pytest.mark.django_db

#: The regular price paid by the fixture cart - the seam's own default, so
#: the price the tests move and the price the cart carries cannot drift apart.
ORIGINAL_PRICE = DEFAULT_UNIT_PRICE

#: The wording that tells the Vendor their last sale is already registered.
#: Pinned so a reworded template cannot quietly turn the recovery into a
#: silent redirect - the whole point is that the Vendor is told what happened.
RECOVERED_WORDING = "ya quedó registrada"

#: The wording that tells the Vendor a confirmation had nothing to confirm.
NO_PROGRESS_WORDING = "No hay ninguna venta en curso"

#: The wording of the one explicit action that accepts the shown prices.
ACCEPT_LABEL = "Registrar con estos precios"


def _reprice(setup: ArmedSaleCart, price: int) -> None:
    """Move the carted Product's price, as an Administrator would.

    Through the pricing service rather than a queryset write, so the change
    is the one the confirmation's own re-validation resolves.
    """
    item = PriceListItem.objects.get(
        price_list=setup.client_obj.price_list, product=setup.product
    )
    update_pricelist_item(item, product=setup.product, price=price)


def _pending_price_difference(setup: ArmedSaleCart) -> None:
    """Leave the cart armed with a difference the confirmation refused."""
    _reprice(setup, ORIGINAL_PRICE + 300)
    setup.confirm()


class TestRecoveryOfALostResponse:
    """A retried confirmation finds the Sale that was already registered."""

    def test_a_retry_redirects_to_the_receipt_of_the_registered_sale(self) -> None:
        """The lost response is answered with the Sale it actually produced.

        The retry lands on an empty cart - the session persisted - so without
        a recovery reference it would be a silent redirect to the start that
        reads as a failure. Here it is a redirect to that Sale's receipt, with
        a message that says the Sale was registered after all.
        """
        setup = arm_sale_cart()
        first = setup.confirm()
        sale = Sale.objects.get()

        retried = setup.confirm()

        assert first["Location"] == reverse("sales:created", args=[sale.pk])
        assert retried["Location"] == first["Location"]
        body = screen_markup(setup.http.get(retried["Location"]))
        assert sale.receipt.number in body
        assert "Venta registrada" in body
        assert RECOVERED_WORDING in body

    def test_a_double_tap_registers_one_sale_and_both_answers_agree(self) -> None:
        """The server is what refuses the duplicate, guard or no guard.

        The second tap is sent as if the visual guard did not exist, which is
        exactly the premise the guarantee rests on (US 59): one Sale, one
        Receipt, one registration audit row, and the second answer pointing
        at the very same receipt rather than at a second sale.
        """
        setup = arm_sale_cart()

        first = setup.confirm()
        second = setup.confirm()

        assert Sale.objects.count() == 1
        assert Receipt.objects.count() == 1
        assert (
            AuditLog.objects.filter(action=AuditLog.Action.SALE_REGISTERED).count() == 1
        )
        assert second["Location"] == first["Location"]

    def test_a_session_write_lost_before_it_persisted_still_registers_once(
        self,
    ) -> None:
        """The other route needs no marker: the cart itself carries the key.

        The process died before Django saved the session, so the session
        still holds exactly what it held when the Vendor armed the cart -
        the cart with its idempotency key, and no recovery marker, because
        the write that would have carried both is the one that never landed.
        The retry replays that key and the service returns the Sale already
        registered under it instead of a second one (BR-020).
        """
        setup = arm_sale_cart()
        lost_cart = dict(setup.cart)
        idempotency_key = lost_cart["idempotency_key"]
        setup.confirm()
        sale = Sale.objects.get()

        session = setup.session
        session[SESSION_CART_KEY] = lost_cart
        session.pop(LAST_CONFIRMED_SALE_KEY, None)
        session.modified = True
        session.save()
        assert LAST_CONFIRMED_SALE_KEY not in setup.session

        retried = setup.confirm()

        assert retried["Location"] == reverse("sales:created", args=[sale.pk])
        assert Sale.objects.count() == 1
        assert Receipt.objects.count() == 1
        assert Sale.objects.get().idempotency_key == idempotency_key

    def test_the_recovery_keeps_working_on_repeated_retries(self) -> None:
        """The receipt is recoverable more than once, until a new sale starts.

        The marker is a pointer, not a ticket consumed on first use: a Vendor
        who loses the response twice still reaches the same receipt (US 55).
        """
        setup = arm_sale_cart()
        setup.confirm()
        sale = Sale.objects.get()

        for _ in range(3):
            retried = setup.confirm()
            assert retried["Location"] == reverse("sales:created", args=[sale.pk])

        assert setup.session[LAST_CONFIRMED_SALE_KEY] == str(sale.pk)


class TestRecoveryMarkerLifecycle:
    """What writes the marker, and what retires it."""

    def test_a_registration_retires_the_cart_and_records_the_sale_together(
        self,
    ) -> None:
        """One session write carries both facts, so they cannot diverge.

        A cart closed without its marker would strand the Vendor on the
        route-1 replay; a marker without the close would be the only
        evidence left of a cart still armed. Both are asserted on the one
        persisted session the confirmation produced.
        """
        setup = arm_sale_cart()

        response = setup.confirm()

        sale = Sale.objects.get()
        session = setup.session
        assert response["Location"] == reverse("sales:created", args=[sale.pk])
        assert SESSION_CART_KEY not in session
        assert session[LAST_CONFIRMED_SALE_KEY] == str(sale.pk)

    def test_a_new_sale_invalidates_the_previous_recovery(self) -> None:
        """From the next sale on, the old receipt must never come back.

        A confirmation that finds no cart after a new sale started would
        otherwise resurrect the previous receipt as if it were the answer to
        the current attempt (US 56). Ticket 07 requires the confirmed result
        to be acknowledged before the next cart may exist, so the
        acknowledgment is written first - outside ``new_sale``, which would
        retire the reference by itself and hide the code path this test
        pins: the cart's birth is what forgets the marker.
        """
        setup = arm_sale_cart()
        setup.confirm()
        sale = Sale.objects.get()
        attempt = SaleConfirmationAttempt.objects.get()
        present_confirmation_attempt(attempt)
        acknowledge_confirmation_attempt(attempt=attempt, actor=setup.user)
        assert setup.session[LAST_CONFIRMED_SALE_KEY] == str(sale.pk)
        other_client = ClientFactory(
            price_list=default_price_list(), business_name="Tienda El Recodo"
        )

        setup.http.post(reverse("sales:select_client", args=[other_client.pk]))

        assert LAST_CONFIRMED_SALE_KEY not in setup.session

        setup.http.post(reverse("sales:change_client"))
        response = setup.confirm()

        assert response["Location"] == reverse("sales:create")
        body = screen_markup(setup.http.get(response["Location"]))
        assert NO_PROGRESS_WORDING in body

    def test_a_recovered_sale_stays_recoverable_after_the_redirect(self) -> None:
        """Following the recovery does not spend the reference.

        The redirect lands on the receipt; going back to the flow and
        confirming again must reach the same receipt, not a dead end.
        """
        setup = arm_sale_cart()
        setup.confirm()
        sale = Sale.objects.get()

        setup.http.get(reverse("sales:created", args=[sale.pk]))
        retried = setup.confirm()

        assert retried["Location"] == reverse("sales:created", args=[sale.pk])
        assert setup.session[LAST_CONFIRMED_SALE_KEY] == str(sale.pk)


class TestRecoveryIsScopedToItsOwner:
    """The marker is a pointer for its Vendor, never a way into anyone else's."""

    def test_another_vendor_neither_recovers_nor_sees_the_sale(self) -> None:
        """A marker transplanted into another session reveals nothing.

        The confirmation only honours a marker whose Sale the Vendor in
        session registered; anything else is dropped as unusable state and
        answered like a confirmation with nothing to confirm (US 54).
        """
        setup = arm_sale_cart()
        setup.confirm()
        sale = Sale.objects.get()

        intruder = signed_in_as(cast(User, VendorFactory()))
        session = intruder.session
        session[LAST_CONFIRMED_SALE_KEY] = str(sale.pk)
        session.save()

        response = intruder.post(reverse("sales:confirm"))

        assert response.status_code == 302
        assert response["Location"] == reverse("sales:create")
        body = screen_markup(intruder.get(response["Location"]))
        assert sale.receipt.number not in body
        assert "Cambiar cliente" not in body
        assert "Productos disponibles" not in body
        assert LAST_CONFIRMED_SALE_KEY not in intruder.session
        assert Sale.objects.count() == 1

    def test_a_marker_pointing_at_a_missing_sale_is_dropped(self) -> None:
        """An unresolvable reference is discarded, not followed into an error."""
        http = signed_in_as(cast(User, VendorFactory()))
        session = http.session
        session[LAST_CONFIRMED_SALE_KEY] = str(uuid.uuid4())
        session.save()

        response = http.post(reverse("sales:confirm"))

        assert response["Location"] == reverse("sales:create")
        assert LAST_CONFIRMED_SALE_KEY not in http.session

    def test_a_malformed_marker_is_dropped_instead_of_crashing(self) -> None:
        """Session values are not evidence: junk must read as "no reference"."""
        http = signed_in_as(cast(User, VendorFactory()))
        session = http.session
        session[LAST_CONFIRMED_SALE_KEY] = "not-a-uuid"
        session.save()

        response = http.post(reverse("sales:confirm"))

        assert response.status_code == 302
        assert response["Location"] == reverse("sales:create")
        assert LAST_CONFIRMED_SALE_KEY not in http.session


class TestRejectionIsNotAFalseSuccess:
    """A refusal says so; it never wears the shape of a registration."""

    def test_a_rejected_confirmation_reports_the_rejection(self) -> None:
        """The blocked confirmation explains itself and registers nothing.

        The response must not be the receipt, and no recovery reference may
        appear: there is no Sale to recover (US 51).
        """
        setup = arm_sale_cart()
        deactivate_client(setup.client_obj)

        response = setup.confirm()

        assert response["Location"] == reverse("sales:create")
        body = screen_markup(setup.http.get(response["Location"]))
        assert "desactivado" in body
        assert RECOVERED_WORDING not in body
        assert not Sale.objects.exists()
        assert LAST_CONFIRMED_SALE_KEY not in setup.session

    def test_a_confirmation_with_nothing_in_progress_says_so(self) -> None:
        """Nothing to confirm is stated, never absorbed into a silent redirect.

        With neither a cart nor a marker there is no Sale to point at, so the
        Vendor is told the flow is not in progress instead of being parked at
        the start as if nothing had been asked.
        """
        http = signed_in_as(cast(User, VendorFactory()))

        response = http.post(reverse("sales:confirm"))

        assert response.status_code == 302
        assert response["Location"] == reverse("sales:create")
        body = screen_markup(http.get(response["Location"]))
        assert NO_PROGRESS_WORDING in body
        assert not Sale.objects.exists()

    def test_a_cart_without_a_selected_client_is_explained(self) -> None:
        """An in-progress cart that cannot register points at the missing step.

        This is not an uncertain outcome - no Sale was ever registered - so
        the answer is the missing client, not a receipt.
        """
        vendor = cast(User, VendorFactory())
        http = signed_in_as(vendor)
        session = http.session
        session[SESSION_CART_KEY] = {
            "owner_id": str(vendor.pk),
            "items": {},
            "idempotency_key": uuid.uuid4().hex,
            "cart_saved_at": timezone.now().isoformat(),
        }
        session.save()

        response = http.post(reverse("sales:confirm"))

        assert response["Location"] == reverse("sales:create")
        body = screen_markup(http.get(response["Location"]))
        assert "Selecciona un cliente" in body
        assert RECOVERED_WORDING not in body
        assert not Sale.objects.exists()


class TestDoubleSubmitGuardIsWiredAndHonest:
    """The guard disables the control in flight; the server keeps the rule."""

    def test_the_plain_confirm_carries_the_in_flight_guard(self) -> None:
        """The confirm control disables itself while the request travels (US 57).

        Asserted as markup: ADR 0009 claims no browser-tested JS, so what is
        pinned here is the wiring a reader can check - the Alpine component
        on the control's own form and the binding on the button the Vendor
        actually taps.
        """
        setup = arm_sale_cart()

        body = screen_markup(setup.http.get(reverse("sales:create")))

        assert 'x-data="confirmSubmitGuard(false)"' in body
        assert ':disabled="sent || blocked"' in submit_button_opening_tag(
            body, label="Confirmar venta"
        )

    def test_the_accept_control_carries_the_same_guard(self) -> None:
        """The reconfirmation action is a confirmation too, and guards itself.

        It registers in the same request as the plain confirmation, so it
        gets the same courtesy - and the same disclaimer: the guarantee
        stays with the idempotency of the service (US 59).
        """
        setup = arm_sale_cart()
        _pending_price_difference(setup)

        body = screen_markup(setup.http.get(reverse("sales:create")))

        assert 'x-data="confirmSubmitGuard()"' in body
        assert ':disabled="sent"' in submit_button_opening_tag(body, label=ACCEPT_LABEL)

    def test_the_guard_carries_the_screen_rule_it_cannot_erase(self) -> None:
        """A pending price difference still starts the confirm control dead.

        The server already refuses that confirmation; the guard folds the
        same rule into its own state (``blocked``) rather than leaving a
        ``:disabled`` binding free to initialize the button back to enabled.
        The acceptance, which is the one live way forward, stays untouched.
        """
        setup = arm_sale_cart()
        _pending_price_difference(setup)

        body = screen_markup(setup.http.get(reverse("sales:create")))

        assert 'x-data="confirmSubmitGuard(true)"' in body
        assert 'x-data="confirmSubmitGuard()"' in body

    def test_the_guard_releases_when_the_request_does_not_complete(self) -> None:
        """A dead button after a failed request would trap the Vendor (US 58).

        The release is keyed on the two signals that the request did not end
        in a navigation - the page coming back into view, and the
        back/forward cache restoring it. Asserted in the page's own script,
        for the same reason as the markup above: the wiring, not a browser.
        """
        setup = arm_sale_cart()

        script = screen_markup(setup.http.get(reverse("sales:create")))

        assert "function confirmSubmitGuard" in script
        assert 'window.addEventListener("pageshow"' in script
        assert "visibilitychange" in script
        assert "document.hidden" in script

    def test_the_guard_ships_inside_the_fragment_that_declares_it(self) -> None:
        """The behavior travels with the markup it belongs to, always.

        The shell does not merge a response's ``<head>`` on a boosted
        navigation (that is the head-support extension, which it does not
        load), and only this fragment is swapped back in after a quantity
        edit - so a function declared in the page's ``extra_head`` would be
        undefined on exactly the paths the Vendor uses. The binding must
        therefore be shipped inside the swapped region itself: this screen's
        own body, and the cart fragment HTMX swaps on its own.
        """
        setup = arm_sale_cart()

        page = setup.http.get(reverse("sales:create"))
        page_html = page.content.decode()
        fragment = setup.http.post(
            reverse("sales:add_item"),
            {"product": str(setup.product.pk), "quantity": "3"},
            HTTP_HX_REQUEST="true",
        )
        fragment_html = fragment.content.decode()

        assert "function confirmSubmitGuard" in screen_markup(page)
        assert "function confirmSubmitGuard" not in page_head(page_html)
        assert "function confirmSubmitGuard" in fragment_html
        assert "function cartLineQuantity" in fragment_html

    def test_the_guard_is_never_a_static_disabled_attribute(self) -> None:
        """The plain confirm stays submit-able without the binding.

        The server refuses and explains an empty cart, an unavailable line or
        a pending difference either way, so baking the rule into a static
        ``disabled`` attribute would only make the control silently dead for
        a browser that did not run the binding - which is what the previous
        markup did. Pinned on the blocked state, since that is the one that
        used to render the attribute.
        """
        setup = arm_sale_cart()
        _pending_price_difference(setup)

        body = screen_markup(setup.http.get(reverse("sales:create")))

        assert not re.search(
            r"""[\s'"]disabled(?=[\s=>])""",
            submit_button_opening_tag(body, label="Confirmar venta"),
        )
