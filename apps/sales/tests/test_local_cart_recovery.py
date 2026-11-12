"""Local Sale Cart recovery copy and explicit restoration (ticket 08).

Three deadlines meet on this screen and must never be confused:

* the Django session keeps its configured 14-day lifetime, untouched;
* the Sale Cart has its own 12-hour ``cart_saved_at`` and is discarded on read
  once it ages out;
* the device-local recovery copy has its own 12-hour window and is only ever
  offered back through an explicit action.

The tests assert the HTTP boundary - the rendered snapshot, the restore
endpoint's refusals and its rebuilt session cart, the commercial conditions it
leaves for the existing render/confirmation rules, and the markup contract that
writes and clears the browser copy. Browser storage is not executed here; the
server-observable half is pinned instead, following the count-draft precedent.
"""

from __future__ import annotations

import json
import re
import uuid
from datetime import timedelta
from typing import Any, cast

import pytest
from django.conf import settings
from django.test import Client as HttpClient
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import User
from apps.accounts.tests.factories import AdministratorFactory, VendorFactory
from apps.customers.services import deactivate_client
from apps.inventory.services import activate_stock_control
from apps.pricing.models import PriceListItem
from apps.pricing.services import update_pricelist_item
from apps.sales.cart_recovery import (
    SALE_CART_LIFETIME,
    SALE_CART_RECOVERY_SCHEMA_VERSION,
    SALE_CART_RECOVERY_STORAGE_PREFIX,
    parse_cart_saved_at,
    recovery_storage_key,
)
from apps.sales.models import Sale, SaleConfirmationAttempt
from apps.sales.services import (
    begin_confirmation_attempt,
    fail_confirmation_attempt,
)
from apps.sales.tests.armed_cart import ArmedSaleCart, arm_sale_cart
from apps.sales.views import (
    RECOVERY_COPY_EXPIRED_MESSAGE,
    RECOVERY_COPY_INVALID_MESSAGE,
    RECOVERY_COPY_RESTORED_MESSAGE,
    RECOVERY_COPY_SERVER_CART_MESSAGE,
    SESSION_CART_KEY,
)
from tests.markup import page_body
from tests.sessions import screen_markup, signed_in_as

pytestmark = pytest.mark.django_db

#: The JSON script the cart fragment renders for the browser to mirror.
_SNAPSHOT_RE = re.compile(
    r'<script id="sale-cart-recovery-snapshot" type="application/json">'
    r"(.*?)</script>",
    re.DOTALL,
)

#: The exact field set a local copy may contain. Anything else - a name, an
#: address, a credential - would make the mirror a privacy leak.
SNAPSHOT_FIELDS = {
    "schema_version",
    "owner_id",
    "client_id",
    "lines",
    "idempotency_key",
    "accepted_prices",
    "presented_prices",
    "cart_saved_at",
}


def _snapshot(markup: str) -> dict[str, Any]:
    """Parse the server-rendered recovery snapshot out of a page/fragment."""
    match = _SNAPSHOT_RE.search(markup)
    assert match is not None, "the cart render carries no recovery snapshot"
    return cast(dict[str, Any], json.loads(match.group(1)))


def _messages(response: Any) -> str:
    """Return the queued messages of a rendered page as one string."""
    return " ".join(message.message for message in response.context["messages"])


def _payload(
    setup: ArmedSaleCart,
    *,
    hours_ago: float = 1,
    **overrides: Any,
) -> dict[str, Any]:
    """Build a structurally valid copy from an armed cart.

    Args:
        setup: The cart whose client, lines and price are mirrored.
        hours_ago: How old the copy is, in hours.
        **overrides: Fields this particular test replaces. Supplying
            ``idempotency_key`` avoids reading the session cart, which a
            test may already have retired.

    Returns:
        The payload dictionary a browser would POST back.
    """
    key = overrides.get("idempotency_key")
    if key is None:
        key = setup.cart["idempotency_key"]
    payload: dict[str, Any] = {
        "schema_version": SALE_CART_RECOVERY_SCHEMA_VERSION,
        "owner_id": str(setup.user.pk),
        "client_id": str(setup.client_obj.pk),
        "lines": [_line(setup)],
        "idempotency_key": key,
        "accepted_prices": {str(setup.product.pk): setup.price},
        "presented_prices": {},
        "cart_saved_at": (timezone.now() - timedelta(hours=hours_ago)).isoformat(),
    }
    payload.update(overrides)
    return payload


def _line(setup: ArmedSaleCart, **overrides: Any) -> dict[str, Any]:
    """Return one recovery line for ``setup``'s Product, with overrides."""
    line: dict[str, Any] = {
        "product_id": str(setup.product.pk),
        "quantity": setup.units,
        "seq": 1,
    }
    line.update(overrides)
    return line


def _restore(http: HttpClient, payload: object) -> Any:
    """POST a recovery copy to the explicit restore endpoint."""
    raw = payload if isinstance(payload, str) else json.dumps(payload)
    return http.post(reverse("sales:restore_cart"), {"payload": raw})


def _fresh_session(setup: ArmedSaleCart) -> HttpClient:
    """Sign the same Vendor in again, with no session cart (a lost session)."""
    return signed_in_as(setup.user)


def _no_cart(http: HttpClient) -> None:
    """Assert the session has no in-progress cart."""
    assert SESSION_CART_KEY not in http.session


class TestServerCartLifetime:
    """The Sale Cart has its own 12 hours, independent of the session."""

    def test_a_cart_saved_almost_twelve_hours_ago_should_still_work(self) -> None:
        setup = arm_sale_cart()
        almost_stale = timezone.now() - SALE_CART_LIFETIME + timedelta(minutes=1)
        session = setup.session
        cart = setup.cart
        cart["cart_saved_at"] = almost_stale.isoformat()
        session[SESSION_CART_KEY] = cart
        session.save()

        response = setup.http.get(reverse("sales:create"))

        body = screen_markup(response)
        assert "Productos disponibles" in body
        assert setup.client_obj.business_name in body

    def test_a_cart_saved_more_than_twelve_hours_ago_should_be_discarded(
        self,
    ) -> None:
        """The session may still be valid; the cart it holds is not."""
        setup = arm_sale_cart()
        stale = timezone.now() - SALE_CART_LIFETIME - timedelta(minutes=1)
        session = setup.session
        cart = setup.cart
        cart["cart_saved_at"] = stale.isoformat()
        session[SESSION_CART_KEY] = cart
        session.save()

        response = setup.http.get(reverse("sales:create"))

        body = screen_markup(response)
        assert "Selecciona un cliente" in body
        assert "Cambiar cliente" not in body
        assert "Productos disponibles" not in body
        assert SESSION_CART_KEY not in setup.session
        # The session itself did not expire: only the cart did.
        assert setup.session.get("_auth_user_id") == str(setup.user.pk)

    def test_every_successful_cart_write_should_refresh_the_saved_at(self) -> None:
        setup = arm_sale_cart()
        previous = timezone.now() - timedelta(hours=11)
        session = setup.session
        cart = setup.cart
        cart["cart_saved_at"] = previous.isoformat()
        session[SESSION_CART_KEY] = cart
        session.save()

        setup.http.post(
            reverse("sales:add_item"),
            {"product": str(setup.product.pk), "quantity": "3"},
        )

        saved_at = parse_cart_saved_at(setup.cart["cart_saved_at"])
        assert saved_at is not None
        assert saved_at > previous + timedelta(minutes=1)

    def test_a_cart_without_a_saved_at_should_be_discarded(self) -> None:
        """A cart that cannot prove its age is not granted a fresh window."""
        setup = arm_sale_cart()
        session = setup.session
        cart = setup.cart
        cart.pop("cart_saved_at")
        session[SESSION_CART_KEY] = cart
        session.save()

        response = setup.http.get(reverse("sales:create"))

        assert "Selecciona un cliente" in screen_markup(response)
        assert SESSION_CART_KEY not in setup.session

    def test_the_session_lifetime_should_not_be_changed(self) -> None:
        """The cart's TTL is not a session policy change (ADR 0017)."""
        assert settings.SESSION_COOKIE_AGE == 14 * 24 * 60 * 60


class TestSnapshotEmission:
    """Only a server render can produce the copy, and only its minimum fields."""

    def test_the_cart_render_should_emit_the_minimal_snapshot(self) -> None:
        setup = arm_sale_cart()

        snapshot = _snapshot(setup.http.get(reverse("sales:create")).content.decode())

        assert set(snapshot) == SNAPSHOT_FIELDS
        assert snapshot["schema_version"] == SALE_CART_RECOVERY_SCHEMA_VERSION
        assert snapshot["owner_id"] == str(setup.user.pk)
        assert snapshot["client_id"] == str(setup.client_obj.pk)
        assert snapshot["idempotency_key"] == setup.cart["idempotency_key"]
        assert snapshot["lines"] == [
            {
                "product_id": str(setup.product.pk),
                "quantity": setup.units,
                "seq": 0,
            }
        ]
        assert snapshot["accepted_prices"] == {str(setup.product.pk): setup.price}
        assert parse_cart_saved_at(snapshot["cart_saved_at"]) is not None

    def test_the_snapshot_should_not_contain_personal_data(self) -> None:
        setup = arm_sale_cart()
        snapshot = _snapshot(setup.http.get(reverse("sales:create")).content.decode())
        serialized = json.dumps(snapshot)

        forbidden = [
            setup.client_obj.business_name,
            setup.client_obj.full_name,
            setup.client_obj.first_name,
            setup.client_obj.first_last_name,
            setup.client_obj.nit,
            setup.client_obj.phone,
            setup.client_obj.address,
            setup.product.name,
            setup.user.first_name,
            setup.user.last_name,
            setup.user.email,
        ]
        for value in forbidden:
            if value:
                assert value not in serialized

    def test_an_add_item_response_should_carry_the_fresh_snapshot(self) -> None:
        setup = arm_sale_cart()

        response = setup.http.post(
            reverse("sales:add_item"),
            {"product": str(setup.product.pk), "quantity": "3"},
        )

        snapshot = _snapshot(response.content.decode())
        assert snapshot["lines"][0]["quantity"] == 3
        assert snapshot["idempotency_key"] == setup.cart["idempotency_key"]

    def test_the_no_client_step_should_not_emit_a_snapshot(self) -> None:
        setup = arm_sale_cart()

        markup = _fresh_session(setup).get(reverse("sales:create")).content.decode()

        assert _SNAPSHOT_RE.search(markup) is None

    def test_the_writer_should_mirror_only_the_whitelisted_fields(self) -> None:
        """The browser copies the server JSON; it never reads the DOM inputs."""
        markup = arm_sale_cart().http.get(reverse("sales:create")).content.decode()

        writer = markup.split("function writeSnapshot()", 1)[1].split(
            "function clearCurrentCopy()", 1
        )[0]

        assert "element.textContent" in writer
        assert ".value" not in writer
        assert "SNAPSHOT_FIELDS" in writer

    def test_the_shell_should_ship_the_recovery_script_once(self) -> None:
        setup = arm_sale_cart()

        markup = setup.http.get(reverse("sales:create")).content.decode()

        assert markup.count("window.saleCartRestore = saleCartRestore;") == 1
        assert SALE_CART_RECOVERY_STORAGE_PREFIX in markup


class TestRestorePanelContract:
    """The explicit restore offer is rendered only where a cart may be absent."""

    def test_the_no_client_step_should_offer_the_explicit_restore(self) -> None:
        setup = arm_sale_cart()

        body = screen_markup(_fresh_session(setup).get(reverse("sales:create")))

        assert "saleCartRestore(" in body
        assert recovery_storage_key(setup.user.pk) in body
        assert str(setup.user.pk) in body
        assert reverse("sales:restore_cart") in body
        assert 'name="payload"' in body
        assert "Restaurar venta" in body
        assert "Descartar" in body
        assert "x-cloak" in body
        assert "Selecciona un cliente" in body

    def test_the_panel_should_not_show_on_the_workspace(self) -> None:
        setup = arm_sale_cart()

        body = screen_markup(setup.http.get(reverse("sales:create")))

        assert "saleCartRestore(" not in body

    def test_deleting_the_local_copy_should_not_touch_the_attempt(self) -> None:
        """Storage is a courtesy; the attempt is the server-side guarantee."""
        setup = arm_sale_cart()
        setup.confirm()
        attempt = SaleConfirmationAttempt.objects.get()

        fresh = _fresh_session(setup)
        response = fresh.get(reverse("sales:resolve_confirmation", args=[attempt.pk]))

        assert response.status_code == 200
        assert Sale.objects.get().receipt.number in screen_markup(response)


class TestRestoreRefusals:
    """Structure, identity and the server cart are validated before any write."""

    def test_the_server_cart_should_win_when_both_exist(self) -> None:
        setup = arm_sale_cart()
        payload = _payload(setup)
        before = dict(setup.cart)

        response = _restore(setup.http, payload)
        page = setup.http.get(response["Location"])

        assert response.status_code == 302
        assert response["Location"] == reverse("sales:create")
        assert setup.cart == before
        assert RECOVERY_COPY_SERVER_CART_MESSAGE in _messages(page)

    def test_an_expired_copy_should_not_be_restored(self) -> None:
        setup = arm_sale_cart()
        fresh = _fresh_session(setup)
        payload = _payload(setup, hours_ago=13)

        response = _restore(fresh, payload)

        assert response["Location"] == reverse("sales:create")
        _no_cart(fresh)
        assert RECOVERY_COPY_EXPIRED_MESSAGE in _messages(
            fresh.get(response["Location"])
        )

    def test_a_copy_belonging_to_another_user_should_be_refused(self) -> None:
        setup = arm_sale_cart()
        other = cast(User, VendorFactory())
        fresh = _fresh_session(setup)
        payload = _payload(setup, owner_id=str(other.pk))

        response = _restore(fresh, payload)

        assert response["Location"] == reverse("sales:create")
        _no_cart(fresh)
        assert RECOVERY_COPY_INVALID_MESSAGE in _messages(
            fresh.get(response["Location"])
        )

    def test_a_confirmed_attempt_key_should_never_start_a_second_cart(self) -> None:
        """A copy left behind after a confirmation points at its result."""
        setup = arm_sale_cart()
        key = setup.cart["idempotency_key"]
        setup.confirm()
        created = setup.http.get(reverse("sales:created", args=[Sale.objects.get().pk]))
        assert created.status_code == 200
        setup.http.post(reverse("sales:new_sale"))
        attempt = SaleConfirmationAttempt.objects.get(
            idempotency_key=key, status=SaleConfirmationAttempt.Status.CONFIRMED
        )
        assert attempt.acknowledged_at is not None
        fresh = _fresh_session(setup)
        payload = _payload(setup, idempotency_key=key)

        response = _restore(fresh, payload)

        assert response["Location"] == reverse(
            "sales:resolve_confirmation", args=[attempt.pk]
        )
        _no_cart(fresh)

    def test_a_failed_attempt_key_should_be_retired_on_restore(self) -> None:
        setup = arm_sale_cart()
        stale_key = uuid.uuid4().hex
        begin_confirmation_attempt(actor=setup.user, idempotency_key=stale_key)
        fail_confirmation_attempt(actor=setup.user, idempotency_key=stale_key)
        fresh = _fresh_session(setup)
        payload = _payload(setup, idempotency_key=stale_key)

        response = _restore(fresh, payload)

        assert response["Location"] == reverse("sales:create")
        assert fresh.session[SESSION_CART_KEY]["idempotency_key"] != stale_key

    def test_a_pending_attempt_should_block_the_restore(self) -> None:
        setup = arm_sale_cart()
        attempt = begin_confirmation_attempt(
            actor=setup.user, idempotency_key=uuid.uuid4().hex
        )
        fresh = _fresh_session(setup)

        response = _restore(fresh, _payload(setup))

        assert response["Location"] == reverse(
            "sales:resolve_confirmation", args=[attempt.pk]
        )
        _no_cart(fresh)

    def test_restore_should_require_sales_create(self) -> None:
        setup = arm_sale_cart()
        administrator = cast(User, AdministratorFactory())
        http = signed_in_as(administrator)

        response = _restore(http, _payload(setup))

        assert response.status_code == 403
        _no_cart(http)

    def test_get_should_not_be_allowed(self) -> None:
        setup = arm_sale_cart()

        response = setup.http.get(reverse("sales:restore_cart"))

        assert response.status_code == 405

    @pytest.mark.parametrize(
        "overrides",
        [
            {"schema_version": SALE_CART_RECOVERY_SCHEMA_VERSION + 1},
            {"owner_id": "not-a-uuid"},
            {"client_id": "not-a-uuid"},
            {"client_id": str(uuid.uuid4())},
            {"lines": [{"product_id": "not-a-uuid"}]},
            {"lines": [{"product_id": "REPLACE", "quantity": 0}]},
            {"lines": [{"product_id": "REPLACE", "quantity": 1000}]},
            {"lines": [{"product_id": "REPLACE", "quantity": "2"}]},
            {"lines": [{"product_id": "REPLACE", "quantity": True}]},
            {"lines": "duplicate"},
            {"idempotency_key": "abc"},
            {"idempotency_key": "A" * 32},
            {"cart_saved_at": "not-a-date"},
            {"cart_saved_at": (timezone.now() + timedelta(hours=1)).isoformat()},
        ],
    )
    def test_a_structurally_invalid_copy_should_be_refused(
        self, overrides: dict[str, Any]
    ) -> None:
        setup = arm_sale_cart()
        fresh = _fresh_session(setup)
        resolved = dict(overrides)
        lines = resolved.get("lines")
        if isinstance(lines, list) and lines:
            resolved["lines"] = [
                {**line, "product_id": str(setup.product.pk)} for line in lines
            ]
        if lines == "duplicate":
            duplicate = _line(setup)
            resolved["lines"] = [duplicate, dict(duplicate)]
        payload = _payload(setup, **resolved)

        response = _restore(fresh, payload)

        assert response["Location"] == reverse("sales:create")
        _no_cart(fresh)
        assert RECOVERY_COPY_INVALID_MESSAGE in _messages(
            fresh.get(response["Location"])
        )

    def test_a_payload_that_is_not_json_should_be_refused(self) -> None:
        setup = arm_sale_cart()
        fresh = _fresh_session(setup)

        response = _restore(fresh, "{not json")

        assert response["Location"] == reverse("sales:create")
        _no_cart(fresh)
        assert RECOVERY_COPY_INVALID_MESSAGE in _messages(
            fresh.get(response["Location"])
        )

    def test_an_oversized_payload_should_be_refused(self) -> None:
        setup = arm_sale_cart()
        fresh = _fresh_session(setup)

        response = _restore(fresh, "x" * 200_001)

        assert response["Location"] == reverse("sales:create")
        _no_cart(fresh)


class TestRestoreOutcome:
    """A valid copy rebuilds the server cart, which remains the authority."""

    def test_a_valid_copy_should_rebuild_the_cart(self) -> None:
        setup = arm_sale_cart()
        payload = _payload(setup)
        fresh = _fresh_session(setup)

        response = _restore(fresh, payload)

        assert response["Location"] == reverse("sales:create")
        cart = fresh.session[SESSION_CART_KEY]
        assert cart["owner_id"] == str(setup.user.pk)
        assert cart["client_id"] == str(setup.client_obj.pk)
        assert cart["items"] == {str(setup.product.pk): setup.units}
        assert cart["idempotency_key"] == payload["idempotency_key"]
        assert cart["accepted_prices"] == {str(setup.product.pk): setup.price}
        page = fresh.get(reverse("sales:create"))
        assert "Productos disponibles" in screen_markup(page)
        assert setup.client_obj.business_name in screen_markup(page)
        assert RECOVERY_COPY_RESTORED_MESSAGE in _messages(page)

    def test_the_restored_cart_should_start_a_fresh_server_lifetime(self) -> None:
        setup = arm_sale_cart()
        fresh = _fresh_session(setup)
        restored_at = timezone.now()

        _restore(fresh, _payload(setup, hours_ago=11))

        saved_at = parse_cart_saved_at(fresh.session[SESSION_CART_KEY]["cart_saved_at"])
        assert saved_at is not None
        assert saved_at >= restored_at - timedelta(minutes=1)

    def test_a_missing_product_should_be_skipped_and_the_rest_restored(self) -> None:
        setup = arm_sale_cart()
        payload = _payload(setup)
        payload["lines"] = [
            _line(setup, quantity=2),
            {
                "product_id": str(uuid.uuid4()),
                "quantity": 1,
                "seq": 1,
            },
        ]
        fresh = _fresh_session(setup)

        response = _restore(fresh, payload)

        assert response["Location"] == reverse("sales:create")
        cart = fresh.session[SESSION_CART_KEY]
        assert cart["items"] == {str(setup.product.pk): 2}
        page = fresh.get(response["Location"])
        assert "Se omitió 1 producto" in _messages(page)


class TestCommercialConditionsAfterRestore:
    """The server revalidates commerce at render and confirmation, not restore."""

    def test_an_inactive_client_should_restore_but_block_confirmation(self) -> None:
        setup = arm_sale_cart()
        payload = _payload(setup)
        deactivate_client(setup.client_obj)
        fresh = _fresh_session(setup)

        response = _restore(fresh, payload)
        page = fresh.get(response["Location"])

        assert response["Location"] == reverse("sales:create")
        body = screen_markup(page)
        assert "El cliente está inactivo" in body
        assert "No puedes confirmar la venta de este cliente" in body

        confirmation = fresh.post(reverse("sales:confirm"))

        assert not Sale.objects.exists()
        page = fresh.get(confirmation["Location"])
        assert "desactivado" in _messages(page)
        # The rejected confirmation discards the unusable cart, and its page
        # carries the marker that retires the local copy too.
        _no_cart(fresh)
        assert "data-sale-cart-recovery-clear" in page_body(page.content.decode())

    def test_changing_the_client_should_clear_the_restored_lines(self) -> None:
        setup = arm_sale_cart()
        fresh = _fresh_session(setup)
        _restore(fresh, _payload(setup))

        response = fresh.post(reverse("sales:change_client"), {"confirm": "1"})

        assert response["Location"] == reverse("sales:create")
        _no_cart(fresh)

    def test_an_unpriced_product_should_stay_visible_and_removable(self) -> None:
        setup = arm_sale_cart()
        fresh = _fresh_session(setup)
        _restore(fresh, _payload(setup))
        PriceListItem.objects.filter(
            price_list=setup.client_obj.price_list, product=setup.product
        ).delete()

        body = screen_markup(fresh.get(reverse("sales:create")))

        assert setup.product.name in body
        assert "Productos que ya no están disponibles" in body
        assert "Debes quitar estos productos del carrito" in body

        fresh.post(reverse("sales:remove_item", args=[setup.product.pk]))
        assert fresh.session[SESSION_CART_KEY]["items"] == {}

    def test_a_changed_price_should_be_presented_for_acceptance(self) -> None:
        setup = arm_sale_cart()
        payload = _payload(setup)
        item = PriceListItem.objects.get(
            price_list=setup.client_obj.price_list, product=setup.product
        )
        update_pricelist_item(item, product=setup.product, price=setup.price + 300)
        fresh = _fresh_session(setup)

        _restore(fresh, payload)
        body = screen_markup(fresh.get(reverse("sales:create")))

        assert "Algunos precios cambiaron" in body
        assert "Registrar con estos precios" in body

        blocked = fresh.post(reverse("sales:confirm"))
        assert not Sale.objects.exists()
        assert blocked["Location"] == reverse("sales:create")

        accepted = fresh.post(reverse("sales:confirm"), {"accept_prices": "1"})
        sale = Sale.objects.get()
        assert accepted["Location"] == reverse("sales:created", args=[sale.pk])
        assert sale.total == (setup.price + 300) * setup.units

    def test_insufficient_stock_should_reject_the_confirmation(self) -> None:
        setup = arm_sale_cart()
        payload = _payload(setup)
        activate_stock_control(
            setup.product,
            count=1,
            actor=cast(User, AdministratorFactory()),
        )
        fresh = _fresh_session(setup)
        _restore(fresh, payload)

        response = fresh.post(reverse("sales:confirm"))
        page = fresh.get(response["Location"])

        assert not Sale.objects.exists()
        assert "existencias insuficientes" in _messages(page)
        assert SESSION_CART_KEY in fresh.session


class TestLocalCopyCleanupContract:
    """The browser clears the mirror on logout and once a Sale exists."""

    def test_the_created_page_should_mark_the_copy_as_spent(self) -> None:
        setup = arm_sale_cart()
        setup.confirm()
        sale = Sale.objects.get()

        page = setup.http.get(reverse("sales:created", args=[sale.pk]))
        body = page_body(page.content.decode())

        assert "data-sale-cart-recovery-clear" in body

    def test_the_confirmed_recovery_result_should_mark_the_copy_as_spent(
        self,
    ) -> None:
        setup = arm_sale_cart()
        setup.confirm()
        attempt = SaleConfirmationAttempt.objects.get()

        page = _fresh_session(setup).get(
            reverse("sales:resolve_confirmation", args=[attempt.pk])
        )

        assert "data-sale-cart-recovery-clear" in page_body(page.content.decode())

    def test_the_pending_recovery_result_should_not_clear_the_copy(self) -> None:
        setup = arm_sale_cart()
        attempt = begin_confirmation_attempt(
            actor=setup.user, idempotency_key=uuid.uuid4().hex
        )
        page = _fresh_session(setup).get(
            reverse("sales:resolve_confirmation", args=[attempt.pk])
        )

        assert "data-sale-cart-recovery-clear" not in page_body(page.content.decode())

    def test_the_writer_should_keep_the_newest_server_response(self) -> None:
        """Out-of-order tab responses never roll the mirror back."""
        markup = arm_sale_cart().http.get(reverse("sales:create")).content.decode()

        writer = markup.split("function writeSnapshot()", 1)[1].split(
            "function clearCurrentCopy()", 1
        )[0]

        assert "incomingSaved < previousSaved" in writer
        assert "return;" in writer

    def test_the_shell_should_clear_the_copy_on_logout(self) -> None:
        setup = arm_sale_cart()

        markup = setup.http.get(reverse("sales:create")).content.decode()

        assert f'data-sale-cart-owner="{setup.user.pk}"' in markup
        assert f'data-logout-url="{reverse("accounts:logout")}"' in markup
        assert "clearCurrentCopy" in markup
        assert "removeItem(storageKey(ownerId))" in markup
        assert '"submit"' in markup

    def test_changing_the_client_should_mark_the_copy_as_spent(self) -> None:
        setup = arm_sale_cart()

        response = setup.http.post(
            reverse("sales:change_client"),
            {"confirm": "1"},
            HTTP_HX_REQUEST="true",
        )

        body = response.content.decode()
        assert "data-sale-cart-recovery-clear" in body
        assert "saleCartRestore(" not in body
        _no_cart(setup.http)

    def test_the_change_client_redirect_should_mark_the_create_page(self) -> None:
        setup = arm_sale_cart()

        response = setup.http.post(reverse("sales:change_client"), {"confirm": "1"})

        assert response["Location"] == reverse("sales:create")
        page = setup.http.get(response["Location"])
        body = page_body(page.content.decode())
        assert "data-sale-cart-recovery-clear" in body
        assert "saleCartRestore(" not in body

    def test_starting_a_new_sale_should_mark_the_copy_as_spent(self) -> None:
        setup = arm_sale_cart()

        response = setup.http.post(reverse("sales:new_sale"), {"confirm": "1"})

        assert response["Location"] == reverse("sales:create")
        page = setup.http.get(response["Location"])
        body = page_body(page.content.decode())
        assert "data-sale-cart-recovery-clear" in body
        assert "saleCartRestore(" not in body
        _no_cart(setup.http)
