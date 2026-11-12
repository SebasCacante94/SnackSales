"""The server Sale Cart's session accessors and its Vendor Home preview.

The Sale Cart lives in the Django session and the server is its authority
(ADR 0017). The sale flow and, since UIX-041, the Vendor Home read the same
cart, so this module owns the one definition of the session slot, its 12-hour
lifetime, its ownership rule and the "local copy is spent" flag.

It deliberately performs no price resolution. The Home card's approximate
total is the sum of the accepted-price reference the sale flow stamped when it
last showed the cart; the authoritative total remains
``sale_cart_summary_for`` at the sale screen and ``register_sale`` at
confirmation. The Home read therefore costs at most one query (the selected
Client) and never grows with the number of cart lines.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, TypeGuard
from uuid import UUID

from django.contrib.sessions.backends.base import SessionBase

from apps.customers.models import Client
from apps.sales.cart_recovery import (
    ACCEPTED_PRICES_KEY,
    CART_CLIENT_KEY,
    CART_ITEMS_KEY,
    CART_OWNER_KEY,
    CART_SAVED_AT_KEY,
    cart_is_stale,
    parse_cart_saved_at,
)

#: Session slot holding the in-progress Sale Cart. Defined here, next to the
#: accessors, and imported by the views so every surface reads the same slot.
SESSION_CART_KEY = "sale_cart"

#: Session flag marking the local recovery copy as spent. Clearing the server
#: cart and clearing the browser mirror are different writes: the server can
#: only set this flag before the redirect, and the page that renders next turns
#: it into the markup the shell's script reads (ADR 0017).
SESSION_CLEAR_RECOVERY_KEY = "sale_cart_recovery_clear"

#: What the Vendor is told when the session cart belongs to another User.
#: Deliberately about the cart alone: the other User's client, products and
#: amounts must not be echoed back, and neither must the other User's name.
FOREIGN_CART_MESSAGE = (
    "Este carrito de venta no es tuyo y se descartó. Inicia una nueva venta."
)


@dataclass(frozen=True, slots=True)
class CartRead:
    """The result of an ownership-aware cart read.

    Attributes:
        cart: The caller's live cart, or None when there is nothing usable.
        foreign_dropped: True when a cart that was not the caller's (or could
            not prove its owner) was found and discarded. The caller may
            explain that loss; the cart itself is already gone.
    """

    cart: dict[str, Any] | None
    foreign_dropped: bool = False


@dataclass(frozen=True, slots=True)
class ActiveCartPreview:
    """The Vendor Home's compact view of an in-progress Sale Cart.

    Attributes:
        client: The Client the cart is being built for.
        product_count: Distinct carted Products, never units.
        total: Approximate amount in whole COP, summed from the accepted-price
            reference. Zero means no price reference was recorded; the card
            then shows the count alone.
    """

    client: Client
    product_count: int
    total: int


def cart_is_expired(cart: object) -> bool:
    """Return whether a persisted cart cannot prove it is still within 12h.

    A non-cart is not classified here (the callers already distinguish
    "nothing there"), while a cart whose save instant is missing, unparseable
    or past the window is expired. That keeps the ownership check from
    mistaking aging-out for a foreign cart.
    """
    if not isinstance(cart, dict) or not cart:
        return False
    saved_at = parse_cart_saved_at(cart.get(CART_SAVED_AT_KEY))
    return saved_at is None or cart_is_stale(saved_at)


def read_cart(session: SessionBase) -> dict[str, Any] | None:
    """Return the live cart from ``session``, or None.

    Every agent-facing view reads the cart through this accessor so the shape
    and the 12-hour lifetime are defined in one place. A cart read past its
    ``cart_saved_at`` window is discarded here, so no surface can act on stale
    work; a cart whose timestamp is missing or unreadable cannot prove its age
    and is discarded too.
    """
    raw = session.get(SESSION_CART_KEY)
    if not isinstance(raw, dict) or not raw:
        return None
    if cart_is_expired(raw):
        clear_cart(session)
        return None
    return raw


def clear_cart(session: SessionBase) -> None:
    """Remove the in-progress cart from the session.

    This also retires the cart's ``idempotency_key``: the next cart gets a
    fresh one, so a replayed confirmation for the finished cart can never
    resurrect it as a second Sale.
    """
    session.pop(SESSION_CART_KEY, None)
    session.modified = True


def read_owned_cart(session: SessionBase, *, actor_id: UUID) -> CartRead:
    """Read the cart after verifying the signed-in User created it.

    The cart is anonymous session state that a shared or otherwise disturbed
    session could hand to somebody who did not build it, so every surface that
    reads or acts on it verifies ownership first. Expiry is checked before the
    ownership question: aging out is not a foreign cart, and reporting it as
    one would accuse the session of something it simply outlived.
    """
    raw = session.get(SESSION_CART_KEY)
    if raw is None:
        return CartRead(cart=None)
    if not isinstance(raw, dict) or not raw:
        clear_cart(session)
        return CartRead(cart=None, foreign_dropped=bool(raw))
    if cart_is_expired(raw):
        clear_cart(session)
        return CartRead(cart=None)
    owner = raw.get(CART_OWNER_KEY)
    if isinstance(owner, str) and owner == str(actor_id):
        return CartRead(cart=raw)
    clear_cart(session)
    return CartRead(cart=None, foreign_dropped=True)


def cart_has_items(cart: Mapping[str, Any]) -> bool:
    """Return whether ``cart`` holds at least one positive-quantity line.

    The Home and the shell only need "is there assembled work?"; this is the
    one definition of that question, parsed defensively from the session. It
    deliberately does not resolve Products or prices.
    """
    raw_items = cart.get(CART_ITEMS_KEY)
    if not isinstance(raw_items, dict):
        return False
    return any(
        isinstance(product_id, str) and _is_positive_int(quantity)
        for product_id, quantity in raw_items.items()
    )


def cart_preview(cart: Mapping[str, Any]) -> ActiveCartPreview | None:
    """Build the Vendor Home's preview of ``cart``, or None without a Client.

    A cart with no selected Client has nothing the card could name, so it is
    not previewed. A Client that no longer resolves (or an unreadable value)
    is treated the same way; the next visit to the sale screen clears it
    through the flow's own ``_selected_client`` rule.

    The amount is approximate on purpose and uses no price query: the cart's
    accepted-price reference is the last amount the server showed the Vendor.
    Products with no recorded reference contribute nothing, which the card
    reflects by showing the count alone when the sum is zero.
    """
    client_id = _parse_uuid(cart.get(CART_CLIENT_KEY))
    if client_id is None:
        return None
    client = Client.objects.filter(pk=client_id).first()
    if client is None:
        return None

    raw_items = cart.get(CART_ITEMS_KEY)
    items = raw_items if isinstance(raw_items, dict) else {}
    quantities = {
        product_id: quantity
        for product_id, quantity in items.items()
        if isinstance(product_id, str) and _is_positive_int(quantity)
    }
    prices = _accepted_prices(cart)
    total = sum(
        prices.get(product_id, 0) * quantity
        for product_id, quantity in quantities.items()
    )
    return ActiveCartPreview(
        client=client,
        product_count=len(quantities),
        total=total,
    )


def mark_recovery_copy_for_clearing(session: SessionBase) -> None:
    """Mark the browser's recovery copy as spent by a deliberate reset.

    The server cannot remove a ``localStorage`` entry; it can only state the
    decision and let the next rendered page carry it. Used where the server
    cart is discarded on purpose - changing Client, starting a new Sale, the
    Home's explicit discard, and a confirmation the Client's deactivation
    blocked - so the mirror is not offered back as if that work were current
    (ADR 0017).
    """
    session[SESSION_CLEAR_RECOVERY_KEY] = True
    session.modified = True


def take_recovery_copy_clear(session: SessionBase) -> bool:
    """Consume the "copy is spent" flag, returning whether this page carries it."""
    return bool(session.pop(SESSION_CLEAR_RECOVERY_KEY, False))


def _parse_uuid(value: object) -> UUID | None:
    """Parse a session value that should be a UUID, returning None otherwise."""
    if not isinstance(value, str) or not value:
        return None
    try:
        return UUID(value)
    except ValueError:
        return None


def _accepted_prices(cart: Mapping[str, Any]) -> dict[str, int]:
    """Return the accepted-price reference, defensively parsed.

    A session value is not evidence: an entry left by an older shape, or
    tampered with, must not crash the screen nor be mistaken for an amount.
    """
    raw = cart.get(ACCEPTED_PRICES_KEY)
    if not isinstance(raw, dict):
        return {}
    return {
        product_id: price
        for product_id, price in raw.items()
        if isinstance(product_id, str) and _is_non_negative_int(price)
    }


def _is_positive_int(value: object) -> TypeGuard[int]:
    """Return whether ``value`` is a whole quantity of at least one unit."""
    return isinstance(value, int) and not isinstance(value, bool) and value > 0


def _is_non_negative_int(value: object) -> TypeGuard[int]:
    """Return whether ``value`` is a whole, non-negative amount."""
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0
