"""Shared Sale setup for the sales test suites.

``register_sale`` is the canonical way to build a real Sale with frozen
prices, items and a Receipt. Several suites need the same minimal world - an
owned Sale with one priced line - and the modification endpoints need the
same target-state POST body, so both live here rather than as per-module
``_make_sale`` / ``_modify_payload`` copies (AGENTS.md section 11).

These are test seams, not domain factories: they call the real services and
build no model instance directly.
"""

from __future__ import annotations

from apps.accounts.models import User
from apps.customers.tests.factories import ClientFactory
from apps.pricing.services import add_pricelist_item
from apps.pricing.tests.factories import default_price_list
from apps.products.tests.factories import ProductFactory
from apps.sales.models import Sale
from apps.sales.services import cancel_sale, modify_sale, register_sale

DEFAULT_BUSINESS_NAME = "Tienda Don Jorge"
DEFAULT_PRODUCT_NAME = "Papas Limón"
DEFAULT_UNIT_PRICE = 1500
DEFAULT_UNITS = 2


def registered_sale_for(actor: User) -> Sale:
    """Register a two-unit Sale owned by ``actor`` and return it."""
    client_obj = ClientFactory(
        price_list=default_price_list(),
        business_name=DEFAULT_BUSINESS_NAME,
    )
    product = ProductFactory(name=DEFAULT_PRODUCT_NAME)
    add_pricelist_item(client_obj.price_list, product, DEFAULT_UNIT_PRICE)
    return register_sale(
        actor=actor,
        client=client_obj,
        items=[{"product": product, "quantity": DEFAULT_UNITS}],
    )


def modify_payload(sale: Sale, **overrides: str) -> dict[str, str]:
    """Build a modify POST body that keeps every line as it currently is.

    The screen is submitted as a target state, so a test that only cares about
    one line still has to send the others. ``overrides`` replaces individual
    values by field name (``f"item_qty_{item.pk}"``,
    ``f"new_qty_{product.pk}"``, ``f"remove_item_{item.pk}"``, ``version``).
    """
    payload: dict[str, str] = {"version": str(sale.version)}
    for item in sale.items.all():
        payload[f"item_qty_{item.pk}"] = str(item.quantity)
    payload.update(overrides)
    return payload


def change_first_line_quantity(actor: User, sale: Sale, quantity: int) -> Sale:
    """Change the first line's quantity, producing real ``SALE_MODIFIED`` rows.

    Both receipt suites need a genuine modification - not a fabricated audit
    row - and the service is the only correct way to create one. Keeping the
    four-line call here avoids a per-module copy that would drift from the
    ``expected_version`` contract.
    """
    item = sale.items.first()
    assert item is not None
    return modify_sale(
        actor=actor,
        sale=sale,
        items=[{"item": item, "quantity": quantity}],
        expected_version=sale.version,
    )


def cancel_with_reason(
    actor: User,
    sale: Sale,
    reason: str,
    notes: str = "",
) -> Sale:
    """Cancel ``sale`` through the real service with the caller's reason."""
    return cancel_sale(actor=actor, sale=sale, reason=reason, notes=notes)
