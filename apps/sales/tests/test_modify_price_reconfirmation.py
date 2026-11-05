"""New-line price reconfirmation in the modification flow (ticket 05).

A modification may add Products, and a new line is priced at the current
resolution. If an Administrator edits that price between the moment the
Vendor added the line and the moment they save, the modification must not be
applied silently: nothing is written, the screen shows previous -> new and the
updated total, and only an explicit acceptance saves with the current prices.

The rule mirrors the Sale Cart's accepted-price reconfirmation (ADR 0015,
BR-026): the price shown when the line was added is the *reference*, the
server resolves the current price itself, and the browser's amount is never
charged. The difference snapshot is what makes a second price change before
the acceptance re-present instead of registering an amount nobody saw.
Existing lines never enter the comparison - their frozen unit price is
untouched.

Everything is asserted through the modify endpoints (GET and POST) with the
Django test client: status, rendered content, database state and audit rows.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import cast

import pytest
from django.http import HttpResponseBase
from django.test import Client as HttpClient
from django.urls import reverse

from apps.accounts.models import User
from apps.accounts.tests.factories import VendorFactory
from apps.audit.models import AuditLog
from apps.customers.models import Client
from apps.customers.tests.factories import ClientFactory
from apps.inventory.exceptions import InsufficientStockError, StockShortfall
from apps.pricing.models import PriceListItem
from apps.pricing.services import add_pricelist_item, update_pricelist_item
from apps.pricing.tests.factories import default_price_list
from apps.products.models import Product
from apps.products.tests.factories import ProductFactory
from apps.sales.models import Sale, SaleItem
from apps.sales.services import register_sale
from apps.sales.tests.sale_setup import modify_payload, registered_sale_for
from tests.sessions import screen_markup, signed_in_as

pytestmark = pytest.mark.django_db

#: The wording the difference block opens with, and the label of the one
#: explicit action that saves with the prices on screen. Pinned so a reworded
#: template cannot silently drop the only thing telling the Vendor why the
#: modification did not save.
DIFF_HEADING = "Algunos precios cambiaron"
ACCEPT_LABEL = "Guardar con estos precios"

#: The registered line's price and the price of the cheapest addable Product.
EXISTING_PRICE = 1500
NEW_PRICE = 2000

#: The amounts the new line is moved through while a difference is pending.
FIRST_RAISE = 2500
SECOND_RAISE = 3000

EXISTING_PRODUCT_NAME = "Papas Limón"
NEW_PRODUCT_NAME = "Papas BBQ"


def _money(amount: int) -> str:
    """Format whole COP the way the screen renders it (``$ 1.500``)."""
    return f"$ {amount:,}".replace(",", ".")


@dataclass
class ModifySetup:
    """A signed-in Vendor with a one-line Sale and a priced Product to add."""

    user: User
    http: HttpClient
    sale: Sale
    client_obj: Client
    existing_product: Product
    new_product: Product
    new_price: int

    @property
    def existing_item(self) -> SaleItem:
        """The Sale's original line, as the screen edits it."""
        return self.sale.items.get(product=self.existing_product)

    def post(self, **fields: str) -> HttpResponseBase:
        """POST the target state the modify form would submit."""
        return self.http.post(
            reverse("sales:modify", args=[self.sale.pk]),
            modify_payload(self.sale, **fields),
        )


def _modify_setup(
    *,
    new_price: int = NEW_PRICE,
) -> ModifySetup:
    """Build the minimal world of a modification that adds one Product.

    The Sale itself comes from the shared ``registered_sale_for`` seam - the
    same two-unit, 1500-peso world every modification suite starts from - and
    this helper only adds the Product the test is about to put on it.
    """
    vendor = cast(User, VendorFactory())
    sale = registered_sale_for(vendor)
    client_obj = sale.client
    existing = sale.items.get().product
    new = cast(Product, ProductFactory(name=NEW_PRODUCT_NAME))
    add_pricelist_item(client_obj.price_list, new, new_price)
    return ModifySetup(
        user=vendor,
        http=signed_in_as(vendor),
        sale=sale,
        client_obj=client_obj,
        existing_product=existing,
        new_product=new,
        new_price=new_price,
    )


def _line_fields(
    product: Product,
    quantity: int,
    *,
    reference: int | None = None,
    presented: int | None = None,
) -> dict[str, str]:
    """Build the form fields of one newly added line."""
    fields = {f"new_qty_{product.pk}": str(quantity)}
    if reference is not None:
        fields[f"new_price_{product.pk}"] = str(reference)
    if presented is not None:
        fields[f"presented_price_{product.pk}"] = str(presented)
    return fields


def _reprice(setup: ModifySetup, product: Product, price: int) -> None:
    """Move a Product's price in the Client's list, as an Administrator would.

    Through the pricing service rather than a queryset write, so the test
    exercises the same path the real edit takes - the resolution the modify
    gate compares against is the one this call changes.
    """
    item = PriceListItem.objects.get(
        price_list=setup.client_obj.price_list, product=product
    )
    update_pricelist_item(item, product=product, price=price)


def _diff_block(body: str) -> str:
    """Return the difference block's own markup, without the rest of the page.

    The affected Product's name also appears in the added-line row, so a bare
    substring assertion cannot tell "listed as changed" from "present on the
    screen". Slicing the block keeps the assertion about what it names.
    """
    _, separator, rest = body.partition(DIFF_HEADING)
    assert separator, "the difference block is not rendered"
    block, separator, _ = rest.partition(ACCEPT_LABEL)
    assert separator, "the difference block offers no acceptance action"
    return block


def _assert_no_write(setup: ModifySetup) -> None:
    """The Sale kept its registered state and wrote no modification audit."""
    setup.sale.refresh_from_db()
    assert setup.sale.status == Sale.Status.ACTIVE
    assert setup.sale.version == 1
    assert setup.sale.total == 2 * EXISTING_PRICE
    assert setup.sale.items.count() == 1
    assert not AuditLog.objects.filter(
        action=AuditLog.Action.SALE_MODIFIED, entity_id=setup.sale.pk
    ).exists()


class TestNewLinePriceReference:
    """The screen shows the price each new line will use, and a match saves."""

    def test_the_addable_product_row_shows_the_price_the_line_will_use(
        self,
    ) -> None:
        """The Product picker is the screen that shows the new line's price."""
        setup = _modify_setup()

        response = setup.http.get(reverse("sales:modify", args=[setup.sale.pk]))

        body = screen_markup(response)
        assert NEW_PRODUCT_NAME in body
        assert _money(NEW_PRICE) in body
        assert f"addModifyLine('{setup.new_product.pk}'" in body
        assert "{#" not in body

    def test_a_matching_reference_saves_with_the_current_price(self) -> None:
        """The ordinary case is unchanged: the line is added at its price."""
        setup = _modify_setup()

        response = setup.post(**_line_fields(setup.new_product, 3, reference=NEW_PRICE))

        assert response.status_code == 302
        setup.sale.refresh_from_db()
        assert setup.sale.status == Sale.Status.MODIFIED
        assert setup.sale.version == 2
        added = setup.sale.items.get(product=setup.new_product)
        assert added.quantity == 3
        assert added.unit_price == NEW_PRICE
        assert setup.sale.total == 2 * EXISTING_PRICE + 3 * NEW_PRICE

    def test_a_line_without_a_reference_asks_for_acceptance(self) -> None:
        """A submission with no shown price fails closed, never open.

        The real screen always sends the reference (the server-rendered row
        and the client-side ``addModifyLine`` both write it), so a missing
        value is a stale or crafted submission rather than the user flow. It
        cannot be compared, so the only honest answer is to show the current
        price and require the explicit acceptance - saving at whatever is
        current would be exactly the unseen charge BR-026 removes.
        """
        setup = _modify_setup()

        response = setup.post(**_line_fields(setup.new_product, 2))

        assert response.status_code == 400
        _assert_no_write(setup)
        body = screen_markup(response)
        assert DIFF_HEADING in body
        assert "Precio anterior no disponible" in body
        assert _money(NEW_PRICE) in body
        assert (
            f'name="presented_price_{setup.new_product.pk}" value="{NEW_PRICE}"' in body
        )
        assert f'name="new_price_{setup.new_product.pk}" value=""' in body

        accepted = setup.post(
            **_line_fields(setup.new_product, 2, presented=NEW_PRICE),
            accept_prices="1",
        )

        assert accepted.status_code == 302
        setup.sale.refresh_from_db()
        assert setup.sale.items.get(product=setup.new_product).unit_price == NEW_PRICE

    def test_an_unusable_reference_asks_for_acceptance_instead_of_failing(
        self,
    ) -> None:
        """A crafted non-numeric reference is "unknown", never a 500.

        ``"²"`` is a good probe: ``str.isdigit`` accepts it but ``int`` does
        not, so a naive parser would turn a malformed form into a server
        error. It is read as a missing reference and reconfirmed.
        """
        setup = _modify_setup()

        response = setup.post(
            **{
                f"new_qty_{setup.new_product.pk}": "1",
                f"new_price_{setup.new_product.pk}": "²",
            }
        )

        assert response.status_code == 400
        _assert_no_write(setup)
        assert DIFF_HEADING in screen_markup(response)


class TestPriceDifferenceBlocksTheModification:
    """A new line whose price moved blocks the save and states the difference."""

    def test_a_changed_price_writes_nothing_and_shows_the_difference(
        self,
    ) -> None:
        """Previous -> new and the updated total are shown, with no write."""
        setup = _modify_setup()
        _reprice(setup, setup.new_product, FIRST_RAISE)

        response = setup.post(**_line_fields(setup.new_product, 3, reference=NEW_PRICE))

        assert response.status_code == 400
        _assert_no_write(setup)
        body = screen_markup(response)
        assert DIFF_HEADING in body
        assert NEW_PRODUCT_NAME in body
        assert _money(NEW_PRICE) in body
        assert _money(FIRST_RAISE) in body
        assert "Total actualizado" in body
        updated_total = 2 * EXISTING_PRICE + 3 * FIRST_RAISE
        assert _money(updated_total) in body
        assert "{#" not in body
        # The submitted target is preserved: quantity and the reference the
        # Vendor saw, plus the snapshot of the prices this render showed.
        assert f'name="new_qty_{setup.new_product.pk}" value="3"' in body
        assert f'name="new_price_{setup.new_product.pk}" value="{NEW_PRICE}"' in body
        assert (
            f'name="presented_price_{setup.new_product.pk}" value="{FIRST_RAISE}"'
            in body
        )

    def test_the_plain_save_stays_blocked_after_the_difference(self) -> None:
        """Tapping Save again never slips the modification through unaccepted."""
        setup = _modify_setup()
        _reprice(setup, setup.new_product, FIRST_RAISE)
        fields = _line_fields(setup.new_product, 3, reference=NEW_PRICE)
        setup.post(**fields)

        response = setup.post(**fields)

        assert response.status_code == 400
        _assert_no_write(setup)
        assert DIFF_HEADING in screen_markup(response)

    def test_the_difference_block_lists_only_new_lines(self) -> None:
        """Existing lines are frozen content, not subjects of the comparison."""
        setup = _modify_setup()
        _reprice(setup, setup.existing_product, 1800)
        _reprice(setup, setup.new_product, FIRST_RAISE)

        response = setup.post(**_line_fields(setup.new_product, 1, reference=NEW_PRICE))

        block = _diff_block(screen_markup(response))
        assert NEW_PRODUCT_NAME in block
        assert EXISTING_PRODUCT_NAME not in block


class TestExplicitAcceptance:
    """The explicit acceptance saves with the current prices in one step."""

    def test_accepting_saves_with_the_domain_price_not_the_browser_price(
        self,
    ) -> None:
        """The amount sent by the browser is a reference, never the charge.

        The form is deliberately submitted with ``new_price_<pk>`` set to a
        value that is neither the shown nor the current one. The acceptance
        is still honoured because it matches the presented snapshot, and the
        saved line carries the price ``modify_sale`` resolved - not the one
        the browser wrote.
        """
        setup = _modify_setup()
        _reprice(setup, setup.new_product, FIRST_RAISE)
        setup.post(**_line_fields(setup.new_product, 3, reference=NEW_PRICE))

        response = setup.post(
            **_line_fields(
                setup.new_product,
                3,
                reference=1,
                presented=FIRST_RAISE,
            ),
            accept_prices="1",
        )

        assert response.status_code == 302
        setup.sale.refresh_from_db()
        assert setup.sale.status == Sale.Status.MODIFIED
        added = setup.sale.items.get(product=setup.new_product)
        assert added.unit_price == FIRST_RAISE
        assert added.subtotal == 3 * FIRST_RAISE
        assert setup.sale.total == 2 * EXISTING_PRICE + 3 * FIRST_RAISE

    def test_a_price_that_changes_again_is_re_presented(self) -> None:
        """Consent is to the prices on screen, so a later change re-asks."""
        setup = _modify_setup()
        _reprice(setup, setup.new_product, FIRST_RAISE)
        setup.post(**_line_fields(setup.new_product, 3, reference=NEW_PRICE))
        _reprice(setup, setup.new_product, SECOND_RAISE)

        stale = setup.post(
            **_line_fields(
                setup.new_product,
                3,
                reference=NEW_PRICE,
                presented=FIRST_RAISE,
            ),
            accept_prices="1",
        )

        assert stale.status_code == 400
        _assert_no_write(setup)
        body = screen_markup(stale)
        assert DIFF_HEADING in body
        block = _diff_block(body)
        # The previous amount is the price the last block showed, not the
        # add-time reference it already superseded.
        assert _money(FIRST_RAISE) in block
        assert _money(SECOND_RAISE) in block
        assert _money(NEW_PRICE) not in block
        assert (
            f'name="presented_price_{setup.new_product.pk}" value="{SECOND_RAISE}"'
            in body
        )

        accepted = setup.post(
            **_line_fields(
                setup.new_product,
                3,
                reference=NEW_PRICE,
                presented=SECOND_RAISE,
            ),
            accept_prices="1",
        )

        assert accepted.status_code == 302
        setup.sale.refresh_from_db()
        assert setup.sale.items.get(product=setup.new_product).unit_price == (
            SECOND_RAISE
        )

    def test_accepting_without_a_presented_price_is_not_honoured(self) -> None:
        """There is no consent on file when no difference was shown."""
        setup = _modify_setup()
        _reprice(setup, setup.new_product, FIRST_RAISE)

        response = setup.post(
            **_line_fields(setup.new_product, 1, reference=NEW_PRICE),
            accept_prices="1",
        )

        assert response.status_code == 400
        _assert_no_write(setup)
        assert DIFF_HEADING in screen_markup(response)

    def test_accepting_with_nothing_to_accept_saves_normally(self) -> None:
        """A stale page with no pending difference is just a save."""
        setup = _modify_setup()

        response = setup.post(
            **_line_fields(setup.new_product, 1, reference=NEW_PRICE),
            accept_prices="1",
        )

        assert response.status_code == 302
        setup.sale.refresh_from_db()
        assert setup.sale.items.get(product=setup.new_product).unit_price == NEW_PRICE

    def test_an_accepted_price_survives_a_failed_save(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The reference advances on the acceptance, not on success.

        A save that fails afterwards for an unrelated reason must not ask the
        Vendor to accept the very same prices a second time. The re-rendered
        form carries the accepted price as its reference and no pending
        difference.
        """
        setup = _modify_setup()
        _reprice(setup, setup.new_product, FIRST_RAISE)
        setup.post(**_line_fields(setup.new_product, 3, reference=NEW_PRICE))

        def _refuse(**_kwargs: object) -> Sale:
            raise InsufficientStockError(
                [
                    StockShortfall(
                        product_name=NEW_PRODUCT_NAME,
                        requested=3,
                        available=1,
                        shortfall=2,
                    )
                ]
            )

        monkeypatch.setattr("apps.sales.views.modify_sale", _refuse)
        response = setup.post(
            **_line_fields(
                setup.new_product,
                3,
                reference=NEW_PRICE,
                presented=FIRST_RAISE,
            ),
            accept_prices="1",
        )

        assert response.status_code == 400
        body = screen_markup(response)
        assert "faltante 2" in body
        assert DIFF_HEADING not in body
        assert f'name="new_price_{setup.new_product.pk}" value="{FIRST_RAISE}"' in body
        assert "presented_price_" not in body

        monkeypatch.undo()
        accepted = setup.post(
            **_line_fields(setup.new_product, 3, reference=FIRST_RAISE)
        )

        assert accepted.status_code == 302
        setup.sale.refresh_from_db()
        assert setup.sale.items.get(product=setup.new_product).unit_price == (
            FIRST_RAISE
        )


class TestExistingLinesAreNeverRepriced:
    """Existing lines keep their frozen unit price and skip the comparison."""

    def test_a_changed_existing_price_does_not_reprice_or_block(self) -> None:
        """Corrections remain corrections even if the list price moved."""
        setup = _modify_setup()
        _reprice(setup, setup.existing_product, 1800)
        item = setup.existing_item

        response = setup.post(**{f"item_qty_{item.pk}": "5"})

        assert response.status_code == 302
        setup.sale.refresh_from_db()
        updated = setup.sale.items.get(product=setup.existing_product)
        assert updated.quantity == 5
        assert updated.unit_price == EXISTING_PRICE
        assert setup.sale.total == 5 * EXISTING_PRICE

    def test_a_new_line_matching_its_reference_survives_an_existing_change(
        self,
    ) -> None:
        """The comparison asks only about the lines being added."""
        setup = _modify_setup()
        _reprice(setup, setup.existing_product, 1800)

        response = setup.post(**_line_fields(setup.new_product, 2, reference=NEW_PRICE))

        assert response.status_code == 302
        setup.sale.refresh_from_db()
        assert setup.sale.items.get(product=setup.existing_product).unit_price == (
            EXISTING_PRICE
        )
        assert setup.sale.items.get(product=setup.new_product).unit_price == NEW_PRICE


class TestReconfirmationPreservesTheSubmittedTarget:
    """Quantities, removals and every other new product survive the block."""

    def test_the_whole_target_survives_and_is_applied_on_acceptance(self) -> None:
        """The blocked render is the same edit, waiting for one decision."""
        vendor = cast(User, VendorFactory())
        client_obj = cast(Client, ClientFactory(price_list=default_price_list()))
        kept = cast(Product, ProductFactory(name=EXISTING_PRODUCT_NAME))
        dropped = cast(Product, ProductFactory(name="Chocorramo"))
        new = cast(Product, ProductFactory(name=NEW_PRODUCT_NAME))
        other_new = cast(Product, ProductFactory(name="Gaseosa Personal"))
        add_pricelist_item(client_obj.price_list, kept, EXISTING_PRICE)
        add_pricelist_item(client_obj.price_list, dropped, 2000)
        add_pricelist_item(client_obj.price_list, new, NEW_PRICE)
        add_pricelist_item(client_obj.price_list, other_new, 2500)
        sale = register_sale(
            actor=vendor,
            client=client_obj,
            items=[
                {"product": kept, "quantity": 2},
                {"product": dropped, "quantity": 1},
            ],
        )
        setup = ModifySetup(
            user=vendor,
            http=signed_in_as(vendor),
            sale=sale,
            client_obj=client_obj,
            existing_product=kept,
            new_product=new,
            new_price=NEW_PRICE,
        )
        kept_item = sale.items.get(product=kept)
        dropped_item = sale.items.get(product=dropped)
        _reprice(setup, new, FIRST_RAISE)

        fields = {
            f"item_qty_{kept_item.pk}": "3",
            f"remove_item_{dropped_item.pk}": "on",
            **_line_fields(other_new, 2, reference=2500),
            **_line_fields(new, 4, reference=NEW_PRICE),
        }
        response = setup.post(**fields)

        assert response.status_code == 400
        body = screen_markup(response)
        assert DIFF_HEADING in body
        assert f'name="item_qty_{kept_item.pk}" value="3"' in body
        assert re.search(rf'name="remove_item_{dropped_item.pk}"[^>]*checked', body)
        assert f'name="new_qty_{other_new.pk}" value="2"' in body
        assert f'name="new_qty_{new.pk}" value="4"' in body
        assert f'name="new_price_{other_new.pk}" value="2500"' in body
        assert f'name="new_price_{new.pk}" value="{NEW_PRICE}"' in body
        assert other_new.name not in _diff_block(body)

        accepted = setup.post(
            **fields,
            accept_prices="1",
            **{f"presented_price_{new.pk}": str(FIRST_RAISE)},
        )

        assert accepted.status_code == 302
        setup.sale.refresh_from_db()
        assert setup.sale.items.count() == 3
        assert setup.sale.items.get(product=kept).quantity == 3
        assert not setup.sale.items.filter(product=dropped).exists()
        assert setup.sale.items.get(product=other_new).quantity == 2
        added = setup.sale.items.get(product=new)
        assert added.quantity == 4
        assert added.unit_price == FIRST_RAISE
        assert setup.sale.total == 3 * EXISTING_PRICE + 2 * 2500 + 4 * FIRST_RAISE
