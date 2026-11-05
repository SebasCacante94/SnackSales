"""The Sale Cart's own lifetime and its device-local recovery copy (ADR 0017).

The Sale Cart lives in the Django session and the server is its authority. The
local recovery copy is a mirror of the last state the server confirmed: the
browser writes it to ``localStorage``, scoped per User, and it expires after 12
hours. It is never an authority, never confirms a Sale and never sets a price.

Everything the browser sends back is untrusted, so this module owns the
structural validation of the copy (schema version, owning User, Client,
Products, quantities, duplicates, idempotency key and timestamp). It performs
no ORM reads: the view resolves the Client and Products the payload names,
which keeps the parsing rules testable without a database and gives the
server cart and the recovery copy one definition of their shared lifetime.

The two 12-hour windows are distinct objects even when they carry the same
value: the Server Cart is discarded on read once its ``cart_saved_at`` is past,
while the local copy is only offered for an explicit restore during its own
window. Neither is the Django session's configured 14-day lifetime.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, TypeGuard

from django.utils import timezone

from apps.sales.models import MAX_ITEM_QUANTITY

#: How long a saved Sale Cart remains valid. Independent of
#: ``SESSION_COOKIE_AGE`` (14 days by default): the session surviving does not
#: keep a stale cart alive.
SALE_CART_LIFETIME = timedelta(hours=12)

#: The local recovery copy's payload version. A copy written by a future
#: shape is never guessed at: the restore endpoint refuses it and the browser
#: does not offer it.
SALE_CART_RECOVERY_SCHEMA_VERSION = 1

#: Prefix of the per-User ``localStorage`` key. The server composes the whole
#: key so the User scoping is decided in one place rather than by every script
#: that touches the copy.
SALE_CART_RECOVERY_STORAGE_PREFIX = "snacksales.sale-cart-recovery"

#: Cart keys shared by the server cart and the recovery payload. They are
#: defined here, next to the recovery rules, and imported by the views so the
#: two representations cannot drift.
CART_OWNER_KEY = "owner_id"
CART_SAVED_AT_KEY = "cart_saved_at"
CART_CLIENT_KEY = "client_id"
CART_ITEMS_KEY = "items"
CART_ITEM_SEQS_KEY = "item_seqs"
CART_IDEMPOTENCY_KEY = "idempotency_key"
ACCEPTED_PRICES_KEY = "accepted_prices"
PRESENTED_PRICES_KEY = "presented_prices"

#: A line's quantity follows the sold line's own 1..999 rule (BR-022). The
#: ceiling is the model's own constant so the two copies cannot drift apart.
MIN_LINE_QUANTITY = 1
MAX_LINE_QUANTITY = MAX_ITEM_QUANTITY

#: Upper bounds on an untrusted payload. They are not business limits: they
#: keep a crafted request from making the parser do unbounded work.
MAX_RECOVERY_LINES = 200
MAX_RECOVERY_PAYLOAD_LENGTH = 200_000

#: The key the server mints with ``uuid.uuid4().hex``. Only that format is
#: accepted back; anything else is not a key this system produced.
IDEMPOTENCY_KEY_LENGTH = 32

#: Tolerance for a device clock that is slightly ahead of the server. A
#: timestamp further in the future is not "fresh", it is invalid.
FUTURE_TIMESTAMP_TOLERANCE = timedelta(minutes=1)


class CartRecoveryError(ValueError):
    """The browser's recovery copy is not a structurally valid cart mirror."""


class RecoveryCopyExpiredError(CartRecoveryError):
    """The copy is well-formed but past its own 12-hour window."""


@dataclass(frozen=True, slots=True)
class RecoveredSaleCart:
    """The structure a validated recovery copy rebuilds.

    Attributes:
        client_id: The Client the cart was being built for.
        items: ``product_id`` (as canonical UUID text) to quantity.
        item_seqs: ``product_id`` to the last line edit sequence the server
            had confirmed, so out-of-order edits keep resolving against it.
        idempotency_key: The key the server had already minted, reused by the
            restored cart so a later confirmation is still idempotent.
        accepted_prices: The per-product price the Vendor had last accepted.
        presented_prices: The per-product prices the last difference block
            showed, when one was on screen.
        product_ids: The parsed Product identifiers, for the view's one read.
    """

    client_id: uuid.UUID
    items: dict[str, int]
    item_seqs: dict[str, int]
    idempotency_key: str
    accepted_prices: dict[str, int]
    presented_prices: dict[str, int]
    product_ids: list[uuid.UUID]


def recovery_storage_key(owner_id: uuid.UUID | str) -> str:
    """Return the per-User ``localStorage`` key of the recovery copy."""
    return f"{SALE_CART_RECOVERY_STORAGE_PREFIX}.{owner_id}"


def parse_cart_saved_at(value: object) -> datetime | None:
    """Parse a cart save timestamp, returning None when it is unusable.

    Session and browser values are read defensively: an older shape, a
    tampered entry or a non-string must read as "no usable timestamp" instead
    of raising on a GET. A naive value is interpreted in the active time zone,
    which is the business zone the server stamps with.
    """
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    if timezone.is_naive(parsed):
        parsed = timezone.make_aware(parsed)
    return parsed


def cart_is_stale(saved_at: datetime, *, now: datetime | None = None) -> bool:
    """Return whether ``saved_at`` is past the Sale Cart's 12-hour window."""
    reference = now if now is not None else timezone.now()
    return reference - saved_at > SALE_CART_LIFETIME


def recovery_snapshot(
    cart: Mapping[str, Any],
    *,
    owner_id: str,
) -> dict[str, Any] | None:
    """Build the minimal snapshot the browser may mirror for ``cart``.

    The copy deliberately carries identifiers, quantities, edit sequences,
    the idempotency key, the two price references and the save timestamp - and
    nothing else. Names, NIT, phone, address, product names, credentials and
    tokens never leave the server through this path (ADR 0017).

    Args:
        cart: The server's persisted cart, as every cart accessor reads it.
        owner_id: The authenticated User the copy is scoped to.

    Returns:
        A JSON-serializable snapshot, or None when the cart has no selected
        Client yet (there is no sale in progress to recover).
    """
    client_id = cart.get(CART_CLIENT_KEY)
    if not isinstance(client_id, str) or not client_id:
        return None
    saved_at = cart.get(CART_SAVED_AT_KEY)
    if not isinstance(saved_at, str) or not saved_at:
        return None
    raw_items = cart.get(CART_ITEMS_KEY)
    items = raw_items if isinstance(raw_items, dict) else {}
    raw_seqs = cart.get(CART_ITEM_SEQS_KEY)
    seqs = raw_seqs if isinstance(raw_seqs, dict) else {}
    lines: list[dict[str, Any]] = []
    for product_id, quantity in items.items():
        if not isinstance(product_id, str) or not _is_quantity(quantity):
            continue
        try:
            uuid.UUID(product_id)
        except ValueError:
            continue
        sequence = seqs.get(product_id, 0)
        lines.append(
            {
                "product_id": product_id,
                "quantity": quantity,
                "seq": sequence if _is_sequence(sequence) else 0,
            }
        )
    line_ids = {line["product_id"] for line in lines}
    key = cart.get(CART_IDEMPOTENCY_KEY)
    if not _is_idempotency_key(key):
        # A cart without the key this system mints cannot be restored: writing
        # a copy that the endpoint would refuse would only announce a recovery
        # the browser could never complete.
        return None
    return {
        "schema_version": SALE_CART_RECOVERY_SCHEMA_VERSION,
        "owner_id": owner_id,
        "client_id": client_id,
        "lines": lines,
        "idempotency_key": key,
        "accepted_prices": _price_map(cart.get(ACCEPTED_PRICES_KEY), line_ids),
        "presented_prices": _price_map(cart.get(PRESENTED_PRICES_KEY), line_ids),
        "cart_saved_at": saved_at,
    }


def parse_recovery_copy(
    raw: object,
    *,
    actor_id: uuid.UUID,
    now: datetime | None = None,
) -> RecoveredSaleCart:
    """Validate an untrusted recovery payload and rebuild its cart structure.

    Structure is checked before any commercial condition: schema version,
    owning User, Client identifier, at most one line per Product, quantities
    1..999, the key format and the 12-hour timestamp. A structurally valid
    line is rebuilt even when its Product is now inactive or unpriced; those
    conditions are classified later, at render and at confirmation, so the
    Vendor sees what changed instead of losing the whole cart.

    Args:
        raw: The POSTed payload, exactly as it was read from ``localStorage``.
        actor_id: The authenticated User the copy must belong to.
        now: The reference instant, injectable for tests.

    Returns:
        The validated cart structure.

    Raises:
        RecoveryCopyExpiredError: If the copy is structurally valid but older
            than its 12-hour window (or claims an implausible future).
        CartRecoveryError: If any structural rule is violated.
    """
    if not isinstance(raw, str) or not raw.strip():
        raise CartRecoveryError("La copia no contiene datos.")
    if len(raw) > MAX_RECOVERY_PAYLOAD_LENGTH:
        raise CartRecoveryError("La copia es demasiado grande.")
    try:
        payload = json.loads(raw)
    except (TypeError, ValueError):
        raise CartRecoveryError("La copia no es un JSON válido.") from None
    if not isinstance(payload, dict):
        raise CartRecoveryError("La copia no tiene la forma esperada.")

    if payload.get("schema_version") != SALE_CART_RECOVERY_SCHEMA_VERSION:
        raise CartRecoveryError("La versión de la copia no es compatible.")

    owner_id = _parse_uuid(payload.get(CART_OWNER_KEY), field="owner_id")
    if owner_id != actor_id:
        raise CartRecoveryError("La copia pertenece a otro usuario.")

    client_id = _parse_uuid(payload.get(CART_CLIENT_KEY), field="client_id")
    idempotency_key = _parse_key(payload.get(CART_IDEMPOTENCY_KEY))
    _parse_recovery_timestamp(payload.get(CART_SAVED_AT_KEY), now=now)

    raw_lines = payload.get("lines")
    if not isinstance(raw_lines, list):
        raise CartRecoveryError("La copia no tiene líneas.")
    if len(raw_lines) > MAX_RECOVERY_LINES:
        raise CartRecoveryError("La copia tiene demasiadas líneas.")

    items: dict[str, int] = {}
    item_seqs: dict[str, int] = {}
    product_ids: list[uuid.UUID] = []
    for raw_line in raw_lines:
        if not isinstance(raw_line, dict):
            raise CartRecoveryError("Una línea de la copia no es válida.")
        product_id = _parse_uuid(raw_line.get("product_id"), field="product_id")
        canonical = str(product_id)
        if canonical in items:
            raise CartRecoveryError("La copia repite un producto.")
        quantity = raw_line.get("quantity")
        if not _is_quantity(quantity):
            raise CartRecoveryError("Una cantidad de la copia no es válida.")
        sequence = raw_line.get("seq", 0)
        if not _is_sequence(sequence):
            raise CartRecoveryError("Una secuencia de la copia no es válida.")
        items[canonical] = quantity
        item_seqs[canonical] = sequence
        product_ids.append(product_id)

    line_ids = set(items)
    return RecoveredSaleCart(
        client_id=client_id,
        items=items,
        item_seqs=item_seqs,
        idempotency_key=idempotency_key,
        accepted_prices=_price_map(payload.get(ACCEPTED_PRICES_KEY), line_ids),
        presented_prices=_price_map(payload.get(PRESENTED_PRICES_KEY), line_ids),
        product_ids=product_ids,
    )


def _parse_uuid(value: object, *, field: str) -> uuid.UUID:
    """Parse a required UUID field, refusing anything else."""
    if not isinstance(value, str) or not value.strip():
        raise CartRecoveryError(f"Falta {field} en la copia.")
    try:
        return uuid.UUID(value)
    except ValueError:
        raise CartRecoveryError(f"{field} no es un identificador válido.") from None


def _parse_key(value: object) -> str:
    """Validate the idempotency key the server mints (``uuid4().hex``)."""
    if not _is_idempotency_key(value):
        raise CartRecoveryError("La clave de la copia no es válida.")
    return value


def _is_idempotency_key(value: object) -> TypeGuard[str]:
    """Return whether ``value`` is in the format the system mints."""
    return (
        isinstance(value, str)
        and len(value) == IDEMPOTENCY_KEY_LENGTH
        and all(character in "0123456789abcdef" for character in value)
    )


def _parse_recovery_timestamp(value: object, *, now: datetime | None) -> datetime:
    """Validate the copy's save instant against its own 12-hour window."""
    saved_at = parse_cart_saved_at(value)
    if saved_at is None:
        raise CartRecoveryError("La copia no tiene una fecha válida.")
    reference = now if now is not None else timezone.now()
    if saved_at > reference + FUTURE_TIMESTAMP_TOLERANCE:
        raise CartRecoveryError("La copia tiene una fecha futura.")
    if cart_is_stale(saved_at, now=reference):
        raise RecoveryCopyExpiredError("La copia ya venció.")
    return saved_at


def _is_quantity(value: object) -> TypeGuard[int]:
    """Return whether ``value`` is a whole quantity inside 1..999."""
    return (
        isinstance(value, int)
        and not isinstance(value, bool)
        and MIN_LINE_QUANTITY <= value <= MAX_LINE_QUANTITY
    )


def _is_sequence(value: object) -> TypeGuard[int]:
    """Return whether ``value`` is a non-negative integer edit sequence."""
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def _price_map(value: object, line_ids: set[str]) -> dict[str, int]:
    """Return the price references that belong to a restored line.

    The map is untrusted session/browser state, so a malformed entry is
    refused rather than compared with. Entries for Products no longer in the
    cart are dropped: they could only describe lines this restore does not
    rebuild.
    """
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise CartRecoveryError("Los precios de referencia no son válidos.")
    prices: dict[str, int] = {}
    for product_id, price in value.items():
        if not isinstance(product_id, str):
            raise CartRecoveryError("Un precio de referencia no es válido.")
        try:
            canonical = str(uuid.UUID(product_id))
        except ValueError:
            raise CartRecoveryError("Un precio de referencia no es válido.") from None
        if not isinstance(price, int) or isinstance(price, bool) or price < 0:
            raise CartRecoveryError("Un precio de referencia no es válido.")
        if canonical in line_ids:
            prices[canonical] = price
    return prices
