"""Recovery from a stale modification version (ticket 10).

A version conflict must not force the Vendor to rebuild an edit. The rejected
target state - quantities, removals and newly added Products - is kept as
session form state for 30 minutes. Opening the review or the reopened form
does not consume it; a successful save, an explicit discard or expiry do. The
attempt is only ever a prefill for the ordinary modification form against the
Sale's current version, so ``modify_sale`` revalidates every rule.

The screen never merges the two states: it shows the current Sale and the
attempt side by side, and the only action that turns the attempt into values
is the explicit reopen, which is withheld when the Sale was cancelled or its
line structure no longer matches.
"""

from __future__ import annotations

import html
import re
import uuid
from dataclasses import dataclass
from datetime import timedelta
from typing import Any, cast

import pytest
from django.http import HttpResponseBase
from django.test import Client as HttpClient
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import User
from apps.accounts.tests.factories import AdministratorFactory, VendorFactory
from apps.audit.models import AuditLog
from apps.customers.models import Client
from apps.customers.services import deactivate_client
from apps.customers.tests.factories import ClientFactory
from apps.inventory.services import activate_stock_control
from apps.pricing.models import PriceListItem
from apps.pricing.services import add_pricelist_item, update_pricelist_item
from apps.pricing.tests.factories import default_price_list
from apps.products.models import Product
from apps.products.services import deactivate_product
from apps.products.tests.factories import ProductFactory
from apps.sales.models import Sale, SaleItem
from apps.sales.modification_conflict import (
    MODIFICATION_FORM_STRUCTURE_FIELD,
    REAPPLY_CONFLICT_FIELD,
    sign_modification_form_structure,
)
from apps.sales.services import (
    SaleItemUpdate,
    cancel_sale,
    modify_sale,
    register_sale,
)
from apps.sales.tests.sale_setup import modify_payload
from apps.sales.views import (
    MODIFICATION_CONFLICT_CANCELLED_MESSAGE,
    MODIFICATION_CONFLICT_INCOMPATIBLE_MESSAGE,
    MODIFICATION_CONFLICT_NEW_LINE_MESSAGE,
    SESSION_MODIFICATION_CONFLICT_KEY,
)
from tests.markup import confirm_trigger_count
from tests.sessions import screen_markup, signed_in_as

pytestmark = pytest.mark.django_db

FIRST_PRODUCT_NAME = "Papas Limón"
SECOND_PRODUCT_NAME = "Chocorramo"
NEW_PRODUCT_NAME = "Gaseosa Personal"
CONCURRENT_PRODUCT_NAME = "Galletas de avena"

FIRST_PRICE = 1500
SECOND_PRICE = 2000
NEW_PRICE = 2500
CONCURRENT_PRICE = 1800

#: The quantities the attempt and the other actor move around. They are
#: deliberately different so a screen assertion can tell "current" from
#: "attempt" without relying on position alone.
STALE_FIRST_QUANTITY = 4
OTHER_ACTOR_QUANTITY = 3
NEW_LINE_QUANTITY = 3
CONCURRENT_LINE_QUANTITY = 2


@dataclass
class ConflictSetup:
    """A signed-in Vendor, a two-line Sale and a third Product to add."""

    user: User
    http: HttpClient
    sale: Sale
    client_obj: Client
    first_product: Product
    second_product: Product
    new_product: Product

    @property
    def first_item(self) -> SaleItem:
        """The Sale's line for the first Product."""
        return SaleItem.objects.get(sale=self.sale, product=self.first_product)

    @property
    def second_item(self) -> SaleItem:
        """The Sale's line for the second Product."""
        return SaleItem.objects.get(sale=self.sale, product=self.second_product)

    @property
    def current(self) -> Sale:
        """The Sale as stored now, never the stale in-memory copy."""
        return Sale.objects.get(pk=self.sale.pk)

    def attempt_fields(self) -> dict[str, str]:
        """The target state the Vendor is about to lose: qty, removal, add."""
        return {
            f"item_qty_{self.first_item.pk}": str(STALE_FIRST_QUANTITY),
            f"remove_item_{self.second_item.pk}": "on",
            f"new_qty_{self.new_product.pk}": str(NEW_LINE_QUANTITY),
            f"new_price_{self.new_product.pk}": str(NEW_PRICE),
        }

    def reapply_payload(self, **overrides: str) -> dict[str, str]:
        """The body the reopened form submits against the current version."""
        return modify_payload(self.current, **self.attempt_fields(), **overrides)

    def post_modify(self, payload: dict[str, str]) -> HttpResponseBase:
        """POST a target state to the ordinary modification endpoint."""
        return self.http.post(
            reverse("sales:modify", args=[self.sale.pk]),
            payload,
        )

    def start_conflict(self, **overrides: str) -> HttpResponseBase:
        """Submit ``overrides`` against the version the screen read, then lose."""
        payload = modify_payload(self.current, **overrides)
        _move_version(self)
        response = self.post_modify(payload)
        assert response.status_code == 302
        assert response.url == reverse("sales:modify_conflict", args=[self.sale.pk])
        return response

    def review(self) -> HttpResponseBase:
        """GET the conflict review screen."""
        return self.http.get(reverse("sales:modify_conflict", args=[self.sale.pk]))

    def reopen(self) -> HttpResponseBase:
        """GET the explicit reopen route."""
        return self.http.get(
            reverse("sales:modify_conflict_reopen", args=[self.sale.pk])
        )


def _setup() -> ConflictSetup:
    """Build the minimal world every conflict test starts from."""
    vendor = cast(User, VendorFactory())
    client_obj = cast(Client, ClientFactory(price_list=default_price_list()))
    first = cast(Product, ProductFactory(name=FIRST_PRODUCT_NAME))
    second = cast(Product, ProductFactory(name=SECOND_PRODUCT_NAME))
    new = cast(Product, ProductFactory(name=NEW_PRODUCT_NAME))
    add_pricelist_item(client_obj.price_list, first, FIRST_PRICE)
    add_pricelist_item(client_obj.price_list, second, SECOND_PRICE)
    add_pricelist_item(client_obj.price_list, new, NEW_PRICE)
    sale = register_sale(
        actor=vendor,
        client=client_obj,
        items=[
            {"product": first, "quantity": 2},
            {"product": second, "quantity": 1},
        ],
    )
    return ConflictSetup(
        user=vendor,
        http=signed_in_as(vendor),
        sale=sale,
        client_obj=client_obj,
        first_product=first,
        second_product=second,
        new_product=new,
    )


def _move_version(
    setup: ConflictSetup,
    *,
    quantity: int = OTHER_ACTOR_QUANTITY,
) -> Sale:
    """Change one line as another user, keeping the rest of the structure."""
    administrator = cast(User, AdministratorFactory())
    fresh = Sale.objects.get(pk=setup.sale.pk)
    items = [
        {
            "item": item,
            "quantity": (
                quantity if item.product_id == setup.first_product.pk else item.quantity
            ),
        }
        for item in fresh.items.all()
    ]
    modified = modify_sale(
        actor=administrator,
        sale=fresh,
        items=items,
        expected_version=fresh.version,
    )
    setup.sale.refresh_from_db()
    return modified


def _remove_second_line(setup: ConflictSetup) -> Sale:
    """Change the line structure: the attempt knew a line that is now gone."""
    administrator = cast(User, AdministratorFactory())
    fresh = Sale.objects.get(pk=setup.sale.pk)
    first = fresh.items.get(product=setup.first_product)
    modified = modify_sale(
        actor=administrator,
        sale=fresh,
        items=[{"item": first, "quantity": first.quantity}],
        expected_version=fresh.version,
    )
    setup.sale.refresh_from_db()
    return modified


def _reprice_new_line(setup: ConflictSetup, price: int) -> None:
    """Move the new Product's price as an Administrator edit would."""
    item = PriceListItem.objects.get(
        price_list=setup.client_obj.price_list,
        product=setup.new_product,
    )
    update_pricelist_item(item, product=setup.new_product, price=price)


def _form_value(markup: str, name: str) -> str:
    """Return the value of the named hidden or quantity input."""
    match = re.search(rf'name="{re.escape(name)}"[^>]*value="([^"]*)"', markup)
    assert match is not None, f"the rendered form has no field {name!r}"
    return html.unescape(match.group(1))


def _rendered_modify_payload(http: HttpClient, sale: Sale) -> dict[str, str]:
    """Submit the exact structure the modify screen rendered for ``sale``.

    The signed structure token is read from the real GET response, so the test
    follows the same path a browser does instead of minting evidence itself.
    """
    response = http.get(reverse("sales:modify", args=[sale.pk]))
    assert response.status_code == 200
    markup = response.content.decode()
    payload = {
        "version": _form_value(markup, "version"),
        MODIFICATION_FORM_STRUCTURE_FIELD: _form_value(
            markup, MODIFICATION_FORM_STRUCTURE_FIELD
        ),
    }
    for item in sale.items.all():
        payload[f"item_qty_{item.pk}"] = _form_value(markup, f"item_qty_{item.pk}")
    return payload


def _priced_concurrent_product(setup: ConflictSetup) -> Product:
    """Create and price one Product another actor can add to the Sale."""
    product = cast(Product, ProductFactory(name=CONCURRENT_PRODUCT_NAME))
    add_pricelist_item(setup.client_obj.price_list, product, CONCURRENT_PRICE)
    return product


def _add_line(
    setup: ConflictSetup,
    product: Product,
    *,
    quantity: int = CONCURRENT_LINE_QUANTITY,
) -> Sale:
    """Add ``product`` to the Sale as an Administrator, bumping its version."""
    administrator = cast(User, AdministratorFactory())
    fresh = Sale.objects.get(pk=setup.sale.pk)
    items: list[SaleItemUpdate] = [
        {"item": item, "quantity": item.quantity} for item in fresh.items.all()
    ]
    items.append({"item": None, "product": product, "quantity": quantity})
    modified = modify_sale(
        actor=administrator,
        sale=fresh,
        items=items,
        expected_version=fresh.version,
    )
    setup.sale.refresh_from_db()
    return modified


def _stale_payload_with_new_line(
    setup: ConflictSetup,
) -> tuple[dict[str, str], Product]:
    """Render the original form, then let another actor add a line.

    The returned payload is exactly what the Vendor's open form would submit:
    the signed structure of the render, the rendered line fields, and the
    Vendor's own target changes. The concurrent line is added afterwards.
    """
    payload = _rendered_modify_payload(setup.http, setup.sale)
    payload.update(setup.attempt_fields())
    concurrent = _priced_concurrent_product(setup)
    _add_line(setup, concurrent)
    return payload, concurrent


def _stored_attempt(setup: ConflictSetup) -> dict[str, Any]:
    """Return the raw session payload the conflict left behind."""
    return cast(dict[str, Any], setup.http.session[SESSION_MODIFICATION_CONFLICT_KEY])


def _line_by_item(attempt: dict[str, Any], item: SaleItem) -> dict[str, Any]:
    """Return one attempt line by its SaleItem id."""
    for line in attempt["lines"]:
        if line["item_id"] == str(item.pk):
            return cast(dict[str, Any], line)
    raise AssertionError(f"the attempt has no line for {item.pk}")


def _assert_attempt_not_applied(setup: ConflictSetup) -> None:
    """The rejected submission wrote no Sale change and no audit by its actor."""
    sale = setup.current
    assert sale.version == setup.sale.version
    assert sale.items.count() == 2
    assert not AuditLog.objects.filter(
        action=AuditLog.Action.SALE_MODIFIED,
        entity_id=sale.pk,
        user=setup.user,
    ).exists()


class TestConflictKeepsTheAttempt:
    """A stale save stores the whole target instead of discarding it."""

    def test_modify_when_version_is_stale_should_keep_the_whole_target(
        self,
    ) -> None:
        setup = _setup()
        setup.start_conflict(**setup.attempt_fields())

        attempt = _stored_attempt(setup)
        assert attempt["sale_id"] == str(setup.sale.pk)
        assert attempt["submitted_version"] == 1
        assert _line_by_item(attempt, setup.first_item)["quantity"] == (
            STALE_FIRST_QUANTITY
        )
        assert _line_by_item(attempt, setup.second_item)["removed"] is True
        assert attempt["added"] == [
            {
                "product_id": str(setup.new_product.pk),
                "quantity": NEW_LINE_QUANTITY,
                "price": NEW_PRICE,
            }
        ]
        _assert_attempt_not_applied(setup)

    def test_review_when_a_conflict_is_saved_should_show_current_state_and_attempt(
        self,
    ) -> None:
        setup = _setup()
        setup.start_conflict(**setup.attempt_fields())

        response = setup.review()

        assert response.status_code == 200
        body = screen_markup(response)
        assert "Estado actual de la venta" in body
        assert f"Versión {setup.current.version}" in body
        assert f"{OTHER_ACTOR_QUANTITY} und." in body
        assert "Tu intento" in body
        assert f"{STALE_FIRST_QUANTITY} und." in body
        assert "Quitar esta línea" in body
        assert f"Agregar {NEW_LINE_QUANTITY} &times; {NEW_PRODUCT_NAME}" in body
        assert "Preparado sobre la versión 1" in body
        assert "Reabrir formulario con mi intento" in body
        assert confirm_trigger_count(response.content.decode()) == 1
        assert "{#" not in body

    def test_detail_when_an_attempt_is_pending_should_link_to_the_review(self) -> None:
        setup = _setup()
        setup.start_conflict(**setup.attempt_fields())

        response = setup.http.get(reverse("sales:detail", args=[setup.sale.pk]))

        body = screen_markup(response)
        assert "Tienes un intento de modificación sin aplicar" in body
        assert reverse("sales:modify_conflict", args=[setup.sale.pk]) in body
        assert "{#" not in body

    def test_review_when_opened_should_not_consume_the_attempt(self) -> None:
        setup = _setup()
        setup.start_conflict(**setup.attempt_fields())

        first = setup.review()
        second = setup.review()

        assert first.status_code == 200
        assert second.status_code == 200
        assert SESSION_MODIFICATION_CONFLICT_KEY in setup.http.session

    def test_reopen_form_when_opened_should_not_consume_the_attempt(self) -> None:
        setup = _setup()
        setup.start_conflict(**setup.attempt_fields())

        first = setup.reopen()
        second = setup.reopen()

        assert first.status_code == 200
        assert second.status_code == 200
        assert SESSION_MODIFICATION_CONFLICT_KEY in setup.http.session


class TestStaleInvalidFormRecovery:
    """Only a proven structural change turns an invalid stale form into an attempt."""

    def test_modify_when_a_line_was_added_after_render_should_keep_a_partial_attempt(
        self,
    ) -> None:
        setup = _setup()
        payload = _rendered_modify_payload(setup.http, setup.sale)
        payload.update(setup.attempt_fields())
        concurrent = _priced_concurrent_product(setup)
        _add_line(setup, concurrent)

        response = setup.post_modify(payload)

        assert response.status_code == 302
        assert response.url == reverse("sales:modify_conflict", args=[setup.sale.pk])
        attempt = _stored_attempt(setup)
        assert attempt["submitted_version"] == 1
        assert _line_by_item(attempt, setup.first_item)["quantity"] == (
            STALE_FIRST_QUANTITY
        )
        assert _line_by_item(attempt, setup.second_item)["removed"] is True
        current = setup.current
        concurrent_item = current.items.get(product=concurrent)
        assert str(concurrent_item.pk) not in {
            line["item_id"] for line in attempt["lines"]
        }
        assert attempt["added"] == [
            {
                "product_id": str(setup.new_product.pk),
                "quantity": NEW_LINE_QUANTITY,
                "price": NEW_PRICE,
            }
        ]
        assert current.version == 2
        assert current.items.count() == 3
        assert not AuditLog.objects.filter(
            action=AuditLog.Action.SALE_MODIFIED,
            entity_id=current.pk,
            user=setup.user,
        ).exists()

    def test_review_when_a_line_was_added_should_show_the_attempt_without_prefill(
        self,
    ) -> None:
        setup = _setup()
        payload, _concurrent = _stale_payload_with_new_line(setup)
        setup.post_modify(payload)

        review = setup.review()
        body = screen_markup(review)

        assert review.status_code == 200
        assert CONCURRENT_PRODUCT_NAME in body
        assert f"{STALE_FIRST_QUANTITY} und." in body
        assert MODIFICATION_CONFLICT_NEW_LINE_MESSAGE in body
        assert MODIFICATION_CONFLICT_INCOMPATIBLE_MESSAGE not in body
        assert "Reabrir formulario con mi intento" not in body
        assert "Descartar intento" in body
        assert confirm_trigger_count(review.content.decode()) == 1

        reopen = setup.reopen()
        assert reopen.status_code == 302
        assert reopen.url == reverse(
            "sales:modify_conflict",
            args=[setup.sale.pk],
        )
        assert SESSION_MODIFICATION_CONFLICT_KEY in setup.http.session


class TestStaleInvalidFormRejection:
    """An incomplete, manipulated or ordinary invalid form never becomes an attempt."""

    def test_modify_when_a_rendered_line_field_is_missing_should_not_keep_an_attempt(
        self,
    ) -> None:
        setup = _setup()
        payload, _concurrent = _stale_payload_with_new_line(setup)
        payload.pop(f"item_qty_{setup.first_item.pk}")

        response = setup.post_modify(payload)

        assert response.status_code == 400
        assert SESSION_MODIFICATION_CONFLICT_KEY not in setup.http.session
        assert "obligatorio" in screen_markup(response).lower()

    @pytest.mark.parametrize(
        "invalid_value",
        ["", "0", "1000", "no-es-un-numero"],
    )
    def test_modify_when_a_rendered_line_value_is_invalid_should_not_keep_an_attempt(
        self,
        invalid_value: str,
    ) -> None:
        setup = _setup()
        payload, _concurrent = _stale_payload_with_new_line(setup)
        payload[f"item_qty_{setup.first_item.pk}"] = invalid_value

        response = setup.post_modify(payload)

        assert response.status_code == 400
        assert SESSION_MODIFICATION_CONFLICT_KEY not in setup.http.session

    def test_modify_with_token_for_another_user_should_not_keep_an_attempt(
        self,
    ) -> None:
        setup = _setup()
        payload, _concurrent = _stale_payload_with_new_line(setup)
        payload[MODIFICATION_FORM_STRUCTURE_FIELD] = sign_modification_form_structure(
            sale_id=setup.sale.pk,
            owner_id=uuid.uuid4(),
            version=1,
            item_ids=[setup.first_item.pk, setup.second_item.pk],
        )

        response = setup.post_modify(payload)

        assert response.status_code == 400
        assert SESSION_MODIFICATION_CONFLICT_KEY not in setup.http.session

    def test_modify_when_an_added_line_is_invalid_should_not_keep_an_attempt(
        self,
    ) -> None:
        setup = _setup()
        payload, _concurrent = _stale_payload_with_new_line(setup)
        payload[f"new_qty_{setup.new_product.pk}"] = "0"

        response = setup.post_modify(payload)

        assert response.status_code == 400
        assert SESSION_MODIFICATION_CONFLICT_KEY not in setup.http.session

    def test_modify_without_structure_token_should_not_keep_an_attempt(
        self,
    ) -> None:
        setup = _setup()
        payload = modify_payload(setup.sale, **setup.attempt_fields())
        concurrent = _priced_concurrent_product(setup)
        _add_line(setup, concurrent)
        payload.pop(MODIFICATION_FORM_STRUCTURE_FIELD, None)

        response = setup.post_modify(payload)

        assert response.status_code == 400
        assert SESSION_MODIFICATION_CONFLICT_KEY not in setup.http.session

    def test_modify_when_the_structure_token_is_tampered_should_not_keep_an_attempt(
        self,
    ) -> None:
        setup = _setup()
        payload, _concurrent = _stale_payload_with_new_line(setup)
        payload[MODIFICATION_FORM_STRUCTURE_FIELD] = (
            f"{payload[MODIFICATION_FORM_STRUCTURE_FIELD]}x"
        )

        response = setup.post_modify(payload)

        assert response.status_code == 400
        assert SESSION_MODIFICATION_CONFLICT_KEY not in setup.http.session

    def test_modify_with_token_for_another_sale_should_not_keep_an_attempt(
        self,
    ) -> None:
        setup = _setup()
        other_sale = register_sale(
            actor=setup.user,
            client=setup.client_obj,
            items=[{"product": setup.first_product, "quantity": 1}],
        )
        other_payload = _rendered_modify_payload(setup.http, other_sale)
        payload, _concurrent = _stale_payload_with_new_line(setup)
        payload[MODIFICATION_FORM_STRUCTURE_FIELD] = other_payload[
            MODIFICATION_FORM_STRUCTURE_FIELD
        ]

        response = setup.post_modify(payload)

        assert response.status_code == 400
        assert SESSION_MODIFICATION_CONFLICT_KEY not in setup.http.session

    def test_modify_without_version_change_should_not_keep_an_attempt(
        self,
    ) -> None:
        setup = _setup()
        payload = _rendered_modify_payload(setup.http, setup.sale)
        payload[f"item_qty_{setup.first_item.pk}"] = "0"

        response = setup.post_modify(payload)

        assert response.status_code == 400
        assert SESSION_MODIFICATION_CONFLICT_KEY not in setup.http.session

    def test_rerender_after_an_invalid_post_should_sign_the_structure_it_shows(
        self,
    ) -> None:
        setup = _setup()
        payload, _concurrent = _stale_payload_with_new_line(setup)
        payload[f"item_qty_{setup.first_item.pk}"] = ""

        rejected = setup.post_modify(payload)

        assert rejected.status_code == 400
        assert SESSION_MODIFICATION_CONFLICT_KEY not in setup.http.session
        rerendered = screen_markup(rejected)
        second_payload = {
            "version": _form_value(rerendered, "version"),
            MODIFICATION_FORM_STRUCTURE_FIELD: _form_value(
                rerendered,
                MODIFICATION_FORM_STRUCTURE_FIELD,
            ),
            f"item_qty_{setup.first_item.pk}": str(STALE_FIRST_QUANTITY),
            f"item_qty_{setup.second_item.pk}": str(setup.second_item.quantity),
            # The line added concurrently is deliberately omitted.
        }

        response = setup.post_modify(second_payload)

        assert response.status_code == 400
        assert SESSION_MODIFICATION_CONFLICT_KEY not in setup.http.session


class TestCancelledStaleFormRecovery:
    """A structural change before cancellation still preserves the attempt."""

    def test_modify_when_a_line_was_added_before_cancellation_should_keep_the_attempt(
        self,
    ) -> None:
        setup = _setup()
        payload, _concurrent = _stale_payload_with_new_line(setup)
        cancel_sale(
            actor=setup.user,
            sale=setup.current,
            reason=Sale.CancellationReason.ERROR_AL_REGISTRAR,
        )
        setup.sale.refresh_from_db()

        response = setup.post_modify(payload)

        assert response.status_code == 302
        assert response.url == reverse("sales:modify_conflict", args=[setup.sale.pk])
        assert SESSION_MODIFICATION_CONFLICT_KEY in setup.http.session
        review_body = screen_markup(setup.review())
        assert MODIFICATION_CONFLICT_CANCELLED_MESSAGE in review_body
        assert "Reabrir formulario con mi intento" not in review_body
        sale = setup.current
        assert sale.status == Sale.Status.CANCELLED
        assert sale.version == 3
        assert sale.items.count() == 3
        assert not AuditLog.objects.filter(
            action=AuditLog.Action.SALE_MODIFIED,
            entity_id=sale.pk,
            user=setup.user,
        ).exists()


class TestExplicitReapply:
    """The attempt becomes form values only through an explicit action."""

    def test_reopen_when_structure_matches_should_prefill_with_the_current_version(
        self,
    ) -> None:
        setup = _setup()
        setup.start_conflict(**setup.attempt_fields())

        response = setup.reopen()

        assert response.status_code == 200
        body = screen_markup(response)
        assert "Estás reaplicando tu intento guardado" in body
        assert f'name="version" value="{setup.current.version}"' in body
        assert (
            f'name="item_qty_{setup.first_item.pk}" value="{STALE_FIRST_QUANTITY}"'
        ) in body
        assert re.search(
            rf'name="remove_item_{setup.second_item.pk}"[^>]*checked', body
        )
        assert (
            f'name="new_qty_{setup.new_product.pk}" value="{NEW_LINE_QUANTITY}"'
        ) in body
        assert f'name="new_price_{setup.new_product.pk}" value="{NEW_PRICE}"' in body

    def test_reopen_when_saved_should_apply_and_consume_the_attempt(
        self,
    ) -> None:
        setup = _setup()
        setup.start_conflict(**setup.attempt_fields())
        current = setup.current

        response = setup.post_modify(setup.reapply_payload())

        assert response.status_code == 302
        assert response.url == reverse("sales:detail", args=[setup.sale.pk])
        sale = setup.current
        assert sale.version == current.version + 1
        assert sale.items.get(product=setup.first_product).quantity == (
            STALE_FIRST_QUANTITY
        )
        assert not sale.items.filter(product=setup.second_product).exists()
        added = sale.items.get(product=setup.new_product)
        assert added.quantity == NEW_LINE_QUANTITY
        assert added.unit_price == NEW_PRICE
        assert SESSION_MODIFICATION_CONFLICT_KEY not in setup.http.session

    def test_modify_when_a_new_conflict_arrives_should_replace_it(self) -> None:
        setup = _setup()
        setup.start_conflict(**setup.attempt_fields())

        second_payload = modify_payload(
            setup.current,
            **{f"item_qty_{setup.first_item.pk}": "6"},
        )
        _move_version(setup, quantity=5)
        response = setup.post_modify(second_payload)

        assert response.status_code == 302
        assert response.url == reverse("sales:modify_conflict", args=[setup.sale.pk])
        attempt = _stored_attempt(setup)
        assert attempt["submitted_version"] == 2
        assert _line_by_item(attempt, setup.first_item)["quantity"] == 6
        assert _line_by_item(attempt, setup.second_item)["removed"] is False
        assert attempt["added"] == []

    def test_reopen_when_the_attempted_removal_is_already_done_should_keep_the_rest(
        self,
    ) -> None:
        """An already-satisfied removal does not make the target incompatible."""
        setup = _setup()
        setup.start_conflict(**setup.attempt_fields())
        removed_item_id = setup.second_item.pk
        _remove_second_line(setup)

        review = setup.review()
        review_body = screen_markup(review)
        assert MODIFICATION_CONFLICT_INCOMPATIBLE_MESSAGE not in review_body
        assert "Ya no está en la venta, como pediste." in review_body
        assert "Reabrir formulario con mi intento" in review_body

        reopen = setup.reopen()
        reopen_body = screen_markup(reopen)
        assert reopen.status_code == 200
        assert f'name="version" value="{setup.current.version}"' in reopen_body
        assert (
            f'name="item_qty_{setup.first_item.pk}" value="{STALE_FIRST_QUANTITY}"'
        ) in reopen_body
        assert f'name="remove_item_{removed_item_id}"' not in reopen_body

        response = setup.post_modify(
            modify_payload(
                setup.current,
                **{
                    f"item_qty_{setup.first_item.pk}": str(STALE_FIRST_QUANTITY),
                    f"new_qty_{setup.new_product.pk}": str(NEW_LINE_QUANTITY),
                    f"new_price_{setup.new_product.pk}": str(NEW_PRICE),
                },
            )
        )

        assert response.status_code == 302
        sale = setup.current
        assert sale.items.get(product=setup.first_product).quantity == (
            STALE_FIRST_QUANTITY
        )
        assert not sale.items.filter(product=setup.second_product).exists()
        assert sale.items.get(product=setup.new_product).quantity == NEW_LINE_QUANTITY
        assert SESSION_MODIFICATION_CONFLICT_KEY not in setup.http.session

    def test_reopen_when_client_became_inactive_should_be_revalidated_by_the_service(
        self,
    ) -> None:
        """The reopened form is a normal edit, not an automatic replay."""
        setup = _setup()
        setup.start_conflict(**setup.attempt_fields())
        administrator = cast(User, AdministratorFactory())
        deactivate_client(setup.current.client, actor=administrator)

        response = setup.post_modify(setup.reapply_payload())

        assert response.status_code == 400
        assert "está inactivo" in screen_markup(response)
        _assert_attempt_not_applied(setup)
        assert SESSION_MODIFICATION_CONFLICT_KEY in setup.http.session

    def test_reopen_when_the_new_line_price_moved_should_reconfirm(self) -> None:
        """A price change after the conflict is reconfirmed, never charged silently."""
        setup = _setup()
        setup.start_conflict(**setup.attempt_fields())
        _reprice_new_line(setup, 3000)

        blocked = setup.post_modify(setup.reapply_payload())

        assert blocked.status_code == 400
        body = screen_markup(blocked)
        assert "Algunos precios cambiaron" in body
        _assert_attempt_not_applied(setup)
        assert SESSION_MODIFICATION_CONFLICT_KEY in setup.http.session

        accepted = setup.post_modify(
            setup.reapply_payload(
                accept_prices="1",
                **{f"presented_price_{setup.new_product.pk}": "3000"},
            )
        )

        assert accepted.status_code == 302
        sale = setup.current
        assert sale.items.get(product=setup.new_product).unit_price == 3000
        assert SESSION_MODIFICATION_CONFLICT_KEY not in setup.http.session

    def test_reopen_when_the_increased_product_is_inactive_should_be_revalidated(
        self,
    ) -> None:
        setup = _setup()
        setup.start_conflict(**setup.attempt_fields())
        administrator = cast(User, AdministratorFactory())
        deactivate_product(setup.first_product, actor=administrator)

        response = setup.post_modify(setup.reapply_payload())

        assert response.status_code == 400
        assert "está inactivo" in screen_markup(response)
        _assert_attempt_not_applied(setup)
        assert SESSION_MODIFICATION_CONFLICT_KEY in setup.http.session

    def test_reopen_when_stock_is_short_should_be_revalidated(self) -> None:
        setup = _setup()
        setup.start_conflict(**setup.attempt_fields())
        administrator = cast(User, AdministratorFactory())
        activate_stock_control(setup.new_product, count=0, actor=administrator)

        response = setup.post_modify(setup.reapply_payload())

        assert response.status_code == 400
        assert "faltante" in screen_markup(response)
        _assert_attempt_not_applied(setup)
        assert SESSION_MODIFICATION_CONFLICT_KEY in setup.http.session

    def test_reopen_when_the_sale_changed_again_should_conflict_again(
        self,
    ) -> None:
        setup = _setup()
        setup.start_conflict(**setup.attempt_fields())
        reopened_version = setup.current.version
        _move_version(setup, quantity=5)

        response = setup.post_modify(
            setup.reapply_payload(version=str(reopened_version))
        )

        assert response.status_code == 302
        assert response.url == reverse("sales:modify_conflict", args=[setup.sale.pk])
        assert _stored_attempt(setup)["submitted_version"] == reopened_version


class TestNoPrefill:
    """A cancelled Sale or a changed structure is reviewed, never prefilled."""

    def test_review_when_sale_is_cancelled_should_not_prefill(self) -> None:
        setup = _setup()
        setup.start_conflict(**setup.attempt_fields())
        cancel_sale(
            actor=setup.user,
            sale=setup.current,
            reason=Sale.CancellationReason.ERROR_AL_REGISTRAR,
        )

        review = setup.review()
        reopen = setup.reopen()

        assert review.status_code == 200
        body = screen_markup(review)
        assert MODIFICATION_CONFLICT_CANCELLED_MESSAGE in body
        assert "Reabrir formulario con mi intento" not in body
        assert "Descartar intento" in body
        assert reopen.status_code == 302
        assert reopen.url == reverse("sales:modify_conflict", args=[setup.sale.pk])

    def test_review_when_structure_is_incompatible_should_not_prefill(self) -> None:
        setup = _setup()
        # The attempt wants to keep the second line; the other edit removes
        # it. That is a real structural change, not an already-satisfied
        # removal.
        setup.start_conflict(
            **{f"item_qty_{setup.first_item.pk}": str(STALE_FIRST_QUANTITY)}
        )
        _remove_second_line(setup)

        review = setup.review()
        reopen = setup.reopen()

        assert review.status_code == 200
        body = screen_markup(review)
        assert MODIFICATION_CONFLICT_INCOMPATIBLE_MESSAGE in body
        assert "Esta línea ya no existe en la venta actual." in body
        assert "Reabrir formulario con mi intento" not in body
        assert reopen.status_code == 302
        assert reopen.url == reverse("sales:modify_conflict", args=[setup.sale.pk])

    def test_review_when_payload_is_malformed_should_discard_it_on_read(self) -> None:
        setup = _setup()
        session = setup.http.session
        session[SESSION_MODIFICATION_CONFLICT_KEY] = {"garbage": True}
        session.save()

        response = setup.review()

        assert response.status_code == 302
        assert response.url == reverse("sales:detail", args=[setup.sale.pk])
        assert SESSION_MODIFICATION_CONFLICT_KEY not in setup.http.session


class TestConsumption:
    """Only success, explicit discard and expiry end a live attempt."""

    def test_discard_when_explicit_should_consume_the_attempt(self) -> None:
        setup = _setup()
        setup.start_conflict(**setup.attempt_fields())
        version_before = setup.current.version

        response = setup.http.post(
            reverse("sales:modify_conflict_discard", args=[setup.sale.pk])
        )

        assert response.status_code == 302
        assert response.url == reverse("sales:detail", args=[setup.sale.pk])
        assert SESSION_MODIFICATION_CONFLICT_KEY not in setup.http.session
        assert setup.current.version == version_before

    def test_review_when_30_minutes_passed_should_consume_the_attempt(self) -> None:
        setup = _setup()
        setup.start_conflict(**setup.attempt_fields())
        session = setup.http.session
        attempt = dict(setup.http.session[SESSION_MODIFICATION_CONFLICT_KEY])
        attempt["stored_at"] = (timezone.now() - timedelta(minutes=31)).isoformat()
        session[SESSION_MODIFICATION_CONFLICT_KEY] = attempt
        session.modified = True
        session.save()

        response = setup.review()

        assert response.status_code == 302
        assert response.url == reverse("sales:detail", args=[setup.sale.pk])
        assert SESSION_MODIFICATION_CONFLICT_KEY not in setup.http.session

    def test_modify_when_target_is_unchanged_should_keep_the_attempt(self) -> None:
        """The ordinary editor does not prefill, so an unchanged save is no reapply."""
        setup = _setup()
        setup.start_conflict(**setup.attempt_fields())
        version_before = setup.current.version

        response = setup.post_modify(modify_payload(setup.current))

        assert response.status_code == 302
        assert response.url == reverse("sales:detail", args=[setup.sale.pk])
        assert setup.current.version == version_before
        assert SESSION_MODIFICATION_CONFLICT_KEY in setup.http.session

    def test_reopen_when_the_target_is_already_current_should_consume_the_attempt(
        self,
    ) -> None:
        """An explicitly reviewed reapply is consumed even when it changes nothing."""
        setup = _setup()
        setup.start_conflict(
            **{
                f"item_qty_{setup.first_item.pk}": str(STALE_FIRST_QUANTITY),
                f"remove_item_{setup.second_item.pk}": "on",
            }
        )
        administrator = cast(User, AdministratorFactory())
        fresh = Sale.objects.get(pk=setup.sale.pk)
        first = fresh.items.get(product=setup.first_product)
        modify_sale(
            actor=administrator,
            sale=fresh,
            items=[{"item": first, "quantity": STALE_FIRST_QUANTITY}],
            expected_version=fresh.version,
        )
        setup.sale.refresh_from_db()

        reopen = setup.reopen()
        body = screen_markup(reopen)
        assert reopen.status_code == 200
        assert f'name="{REAPPLY_CONFLICT_FIELD}" value="1"' in body

        response = setup.post_modify(
            modify_payload(
                setup.current,
                **{
                    f"item_qty_{setup.first_item.pk}": str(STALE_FIRST_QUANTITY),
                    REAPPLY_CONFLICT_FIELD: "1",
                },
            )
        )

        assert response.status_code == 302
        assert response.url == reverse("sales:detail", args=[setup.sale.pk])
        assert setup.current.version == 3
        assert SESSION_MODIFICATION_CONFLICT_KEY not in setup.http.session

    def test_modify_when_sale_is_cancelled_should_keep_the_attempt(self) -> None:
        """A stale tab submitting after cancellation still keeps its work."""
        setup = _setup()
        payload = setup.reapply_payload(version=str(setup.current.version))
        cancel_sale(
            actor=setup.user,
            sale=setup.current,
            reason=Sale.CancellationReason.ERROR_AL_REGISTRAR,
        )

        response = setup.post_modify(payload)

        assert response.status_code == 302
        assert response.url == reverse("sales:modify_conflict", args=[setup.sale.pk])
        assert SESSION_MODIFICATION_CONFLICT_KEY in setup.http.session
        review_body = screen_markup(setup.review())
        assert MODIFICATION_CONFLICT_CANCELLED_MESSAGE in review_body
        assert "Reabrir formulario con mi intento" not in review_body

    def test_modify_when_sale_is_cancelled_before_the_lock_should_keep_the_attempt(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """A cancellation between load and lock still preserves the edit."""
        setup = _setup()
        real_modify_sale = modify_sale

        def _cancel_then_modify(
            *,
            sale: Sale,
            actor: User,
            items: list[SaleItemUpdate],
            expected_version: int | None = None,
        ) -> Sale:
            cancel_sale(
                actor=setup.user,
                sale=Sale.objects.get(pk=sale.pk),
                reason=Sale.CancellationReason.ERROR_AL_REGISTRAR,
            )
            return real_modify_sale(
                sale=sale,
                actor=actor,
                items=items,
                expected_version=expected_version,
            )

        monkeypatch.setattr("apps.sales.views.modify_sale", _cancel_then_modify)
        response = setup.post_modify(
            modify_payload(
                setup.current,
                **{f"item_qty_{setup.first_item.pk}": "5"},
            )
        )

        assert response.status_code == 302
        assert response.url == reverse("sales:modify_conflict", args=[setup.sale.pk])
        assert SESSION_MODIFICATION_CONFLICT_KEY in setup.http.session
        review_body = screen_markup(setup.review())
        assert MODIFICATION_CONFLICT_CANCELLED_MESSAGE in review_body
        assert "Reabrir formulario con mi intento" not in review_body

    def test_modify_when_another_sale_is_saved_should_not_consume_the_attempt(
        self,
    ) -> None:
        """Success consumes only the attempt of the Sale it edited."""
        setup = _setup()
        setup.start_conflict(**setup.attempt_fields())
        other_sale = register_sale(
            actor=setup.user,
            client=setup.client_obj,
            items=[{"product": setup.first_product, "quantity": 1}],
        )

        response = setup.http.post(
            reverse("sales:modify", args=[other_sale.pk]),
            modify_payload(
                other_sale,
                **{f"item_qty_{other_sale.items.get().pk}": "2"},
            ),
        )

        assert response.status_code == 302
        assert SESSION_MODIFICATION_CONFLICT_KEY in setup.http.session
        review = setup.review()
        assert review.status_code == 200
        assert "Tu intento" in screen_markup(review)


class TestConflictPermissions:
    """The review and reopen routes apply the same update scope as the editor."""

    def test_review_and_reopen_without_update_permission_should_deny(self) -> None:
        setup = _setup()
        setup.start_conflict(**setup.attempt_fields())
        setup.user.groups.clear()

        review = setup.review()
        reopen = setup.reopen()
        discard = setup.http.post(
            reverse("sales:modify_conflict_discard", args=[setup.sale.pk])
        )

        assert review.status_code == 403
        assert reopen.status_code == 403
        assert discard.status_code == 403
        assert SESSION_MODIFICATION_CONFLICT_KEY in setup.http.session
