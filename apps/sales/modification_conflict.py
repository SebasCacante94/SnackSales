"""The Modification Conflict Attempt: form state kept across a stale save (ticket 10).

A version conflict is a rejection, not a lost edit. The Vendor already
expressed a complete target state - quantities, removals and newly added
Products - when ``modify_sale`` refused the submission because someone else
had changed the Sale. Throwing that work away would make the optimistic guard
punish the person it protects, so the attempt is kept in the session for 30
minutes as form state.

It is deliberately **not** a draft Sale and not a business record: nothing here
writes a Sale, stock, audit or Receipt, and no value is ever applied
automatically. Reapplying goes through the ordinary modification form against
the Sale's *current* version, so ``modify_sale`` revalidates permissions, the
Client, every Product, prices, quantities and inventory exactly as it does for
a fresh edit.

The compatibility rule is structural and conservative. The attempt was built
on a specific set of SaleItems; if the current Sale has a different set (a line
was added or removed, or an added Product is already there), prefilling would
mix the attempt with a line the Vendor never reviewed, which is the silent
merge the version guard exists to prevent. In that case the screen still shows
the attempt, but offers no prefill. Sales whose status is cancelled are also
never prefilled.

An attempt recovered from a form that failed validation is narrower. A signed
form-structure token proves which SaleItems that render actually showed, and
the attempt is kept only when every rendered field arrived with a valid
quantity and the only errors are the required fields of lines that appeared
afterwards. The new lines are never assigned a quantity; the compatibility
rule above then keeps such an attempt review-only while they exist.

The payload is stored in the session, which is server-controlled but can carry
an older shape after a deployment; the parser therefore validates every field
defensively, like the local Sale Cart recovery copy.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from django.core import signing
from django.utils import timezone

from apps.sales.forms import (
    ITEM_QUANTITY_FIELD_PREFIX,
    NEW_LINE_PRICE_FIELD_PREFIX,
    NEW_LINE_QUANTITY_FIELD_PREFIX,
    REMOVE_ITEM_FIELD_PREFIX,
)
from apps.sales.models import MAX_ITEM_QUANTITY

#: How long a conflicted modification stays available for an explicit reapply.
#: Independent of the Django session's configured lifetime: the session
#: surviving does not keep a stale attempt alive.
MODIFICATION_CONFLICT_LIFETIME = timedelta(minutes=30)

#: Payload version. A future shape is never guessed at.
MODIFICATION_CONFLICT_SCHEMA_VERSION = 1

#: Hidden field carrying the signed structure of the modify form's last render.
#: It is evidence of which SaleItems were on screen, never an authorization to
#: write: a valid token can only turn an invalid stale submission into session
#: form state, and the service still revalidates every rule on any save.
MODIFICATION_FORM_STRUCTURE_FIELD = "modification_structure"

#: Salt namespacing the form-structure signature. A token minted for another
#: purpose cannot be replayed here even though both use ``SECRET_KEY``.
MODIFICATION_FORM_STRUCTURE_SALT = "sales.modification-form-structure"

#: Payload version of the signed form-structure token.
MODIFICATION_FORM_STRUCTURE_SCHEMA_VERSION = 1

#: A quantity follows the sold line's own 1..999 rule (BR-022).
MIN_LINE_QUANTITY = 1
MAX_LINE_QUANTITY = MAX_ITEM_QUANTITY

#: Upper bounds on an untrusted session payload. They are not business limits;
#: they keep a malformed value from making the parser do unbounded work.
MAX_CONFLICT_LINES = 500
MAX_CONFLICT_ADDITIONS = 500

#: Hidden field carried only by the form rendered from an explicit reopen. It
#: tells the save that the attempt was reviewed, so even an identical target
#: that ``modify_sale`` applies as a no-op consumes it. A normal editor never
#: carries it, which is what keeps an unchanged ordinary save from destroying
#: an attempt the Vendor has not reviewed.
REAPPLY_CONFLICT_FIELD = "reapply_conflict"


class ModificationConflictError(ValueError):
    """The session payload is not a structurally valid Modification Conflict."""


class ModificationFormStructureError(ValueError):
    """The signed form-structure token is missing, malformed or not ours."""


@dataclass(frozen=True, slots=True)
class ModificationFormStructure:
    """The SaleItems a modify-form render actually put on screen.

    Attributes:
        sale_id: The Sale whose modify screen was rendered.
        owner_id: The User who received that render. It is not a second
            authorization check; it keeps a token from one session from being
            presented by another.
        version: The value of the form's hidden ``version`` field at that
            render. It is not necessarily the Sale's current version: after a
            rejected POST the re-render keeps the submitted version while
            showing the current lines.
        item_ids: Every SaleItem for which that render declared a quantity
            field. A line absent here cannot have had a field in the form.
    """

    sale_id: uuid.UUID
    owner_id: uuid.UUID
    version: int
    item_ids: frozenset[uuid.UUID]


@dataclass(frozen=True, slots=True)
class ModificationConflictLine:
    """One existing SaleItem as the rejected attempt wanted it.

    Attributes:
        item_id: The ``SaleItem`` the attempt edited.
        product_id: The Product on that line, kept for display when the line
            no longer exists in the current Sale.
        quantity: The quantity the attempt submitted.
        removed: Whether the attempt marked the line for removal.
    """

    item_id: uuid.UUID
    product_id: uuid.UUID
    quantity: int
    removed: bool


@dataclass(frozen=True, slots=True)
class ModificationConflictAddition:
    """One new line the rejected attempt wanted to add.

    ``price`` is the amount the Vendor was shown - the accepted reference the
    ordinary modification flow compares against the domain's current price.
    It is never the price to charge: ``modify_sale`` resolves that itself.
    """

    product_id: uuid.UUID
    quantity: int
    price: int | None


@dataclass(frozen=True, slots=True)
class ModificationConflict:
    """The target state of one rejected modification.

    Attributes:
        sale_id: The Sale the attempt belongs to.
        owner_id: The User whose session holds the attempt. It partitions
            session state; it is not a second authorization check.
        submitted_version: The ``Sale.version`` the rejected submission read.
        stored_at: When the conflict was recorded, used for the 30-minute
            lifetime.
        lines: One entry per SaleItem the attempt knew about, including the
            ones it wanted to remove.
        added: The new Products the attempt wanted to add.
    """

    sale_id: uuid.UUID
    owner_id: uuid.UUID
    submitted_version: int
    stored_at: datetime
    lines: tuple[ModificationConflictLine, ...]
    added: tuple[ModificationConflictAddition, ...]

    @property
    def item_ids(self) -> set[uuid.UUID]:
        """Return the SaleItems the attempt was built on."""
        return {line.item_id for line in self.lines}

    @property
    def added_product_ids(self) -> set[uuid.UUID]:
        """Return the Products the attempt wanted to add."""
        return {addition.product_id for addition in self.added}


def modification_conflict_is_expired(
    conflict: ModificationConflict,
    *,
    now: datetime | None = None,
) -> bool:
    """Return whether the attempt is past its 30-minute window."""
    reference = now if now is not None else timezone.now()
    return reference - conflict.stored_at > MODIFICATION_CONFLICT_LIFETIME


def structure_is_compatible(
    conflict: ModificationConflict,
    *,
    current_item_ids: set[uuid.UUID],
    current_product_ids: set[uuid.UUID],
) -> bool:
    """Return whether the attempt can be prefilled over the current Sale.

    Every current SaleItem must have been known to the attempt: a line the
    Vendor never saw cannot be silently kept by a prefill. In the other
    direction, an attempt line may be missing only when the attempt wanted it
    removed - the other edit already did what this attempt asks for, so the
    target still fits and the form simply omits that line. A missing line the
    attempt wanted to keep (or increase) is a real structural change and is
    never prefilled.

    None of the Products the attempt wanted to add may already be on the
    Sale, and the target must still leave at least one line after the prefill;
    the ordinary form validation decides that last rule. Anything else is a
    structural change: prefilling would either resurrect a line the Vendor
    did not ask for or silently keep one they never saw, so the attempt stays
    a review only.
    """
    attempt_item_ids = conflict.item_ids
    if not current_item_ids <= attempt_item_ids:
        return False
    if any(
        line.item_id not in current_item_ids and not line.removed
        for line in conflict.lines
    ):
        return False
    if conflict.added_product_ids & current_product_ids:
        return False
    if len(conflict.added_product_ids) != len(conflict.added):
        return False
    kept = any(
        not line.removed for line in conflict.lines if line.item_id in current_item_ids
    )
    return kept or bool(conflict.added)


def sign_modification_form_structure(
    *,
    sale_id: uuid.UUID,
    owner_id: uuid.UUID,
    version: int,
    item_ids: list[uuid.UUID],
) -> str:
    """Sign the exact structure a modify-form render put on screen.

    The token is minted from the rendered fields, not from a later query, so
    it proves the set of SaleItems the Vendor could have seen. It carries no
    quantities: the submitted values are validated against the POST, never
    reconstructed from this evidence.
    """
    payload: dict[str, Any] = {
        "schema_version": MODIFICATION_FORM_STRUCTURE_SCHEMA_VERSION,
        "sale_id": str(sale_id),
        "owner_id": str(owner_id),
        "version": version,
        "item_ids": [str(item_id) for item_id in item_ids],
    }
    return signing.dumps(
        payload,
        salt=MODIFICATION_FORM_STRUCTURE_SALT,
        compress=True,
    )


def parse_modification_form_structure(token: object) -> ModificationFormStructure:
    """Validate a signed form-structure token and rebuild the render evidence.

    Every failure is a :class:`ModificationFormStructureError`: the caller
    treats it as "this POST cannot prove what the form showed" and falls back
    to the ordinary inline-error path. No token is ever trusted for anything
    beyond the item ids of the render it describes.
    """
    if not isinstance(token, str) or not token:
        raise ModificationFormStructureError("Falta la estructura del formulario.")
    try:
        raw = signing.loads(token, salt=MODIFICATION_FORM_STRUCTURE_SALT)
    except (signing.BadSignature, ValueError, TypeError):
        raise ModificationFormStructureError(
            "La estructura del formulario no es válida."
        ) from None
    if not isinstance(raw, dict):
        raise ModificationFormStructureError(
            "La estructura del formulario no tiene la forma esperada."
        )
    if raw.get("schema_version") != MODIFICATION_FORM_STRUCTURE_SCHEMA_VERSION:
        raise ModificationFormStructureError(
            "La versión de la estructura del formulario no es compatible."
        )

    sale_id = _parse_uuid(raw.get("sale_id"), field="sale_id")
    owner_id = _parse_uuid(raw.get("owner_id"), field="owner_id")
    version = _parse_positive_int(raw.get("version"), field="version")
    raw_item_ids = raw.get("item_ids")
    if not isinstance(raw_item_ids, list) or not raw_item_ids:
        raise ModificationFormStructureError(
            "La estructura del formulario no tiene líneas."
        )
    if len(raw_item_ids) > MAX_CONFLICT_LINES:
        raise ModificationFormStructureError(
            "La estructura del formulario tiene demasiadas líneas."
        )
    item_ids: set[uuid.UUID] = set()
    for raw_item_id in raw_item_ids:
        item_id = _parse_uuid(raw_item_id, field="item_id")
        if item_id in item_ids:
            raise ModificationFormStructureError(
                "La estructura del formulario repite una línea."
            )
        item_ids.add(item_id)
    return ModificationFormStructure(
        sale_id=sale_id,
        owner_id=owner_id,
        version=version,
        item_ids=frozenset(item_ids),
    )


def conflict_form_data(
    conflict: ModificationConflict,
    *,
    current_version: int,
    current_item_ids: set[uuid.UUID],
) -> dict[str, str]:
    """Return the POST-shaped data that prefills the modification form.

    The hidden version is the Sale's **current** version, never the stale one
    the attempt was submitted against: reopening is a new edit against the
    state on screen, and ``modify_sale`` must be free to reject it again if
    another change lands first. Every value is a string because this is the
    shape ``ModifySaleForm`` reads from a submission.

    The caller only invokes this after :func:`structure_is_compatible` says
    yes. A line the attempt wanted removed may already be absent from the
    current Sale; it contributes no field because there is nothing to edit.
    """
    data: dict[str, str] = {"version": str(current_version)}
    for line in conflict.lines:
        if line.item_id not in current_item_ids:
            continue
        data[f"{ITEM_QUANTITY_FIELD_PREFIX}{line.item_id}"] = str(line.quantity)
        if line.removed:
            data[f"{REMOVE_ITEM_FIELD_PREFIX}{line.item_id}"] = "on"
    for addition in conflict.added:
        data[f"{NEW_LINE_QUANTITY_FIELD_PREFIX}{addition.product_id}"] = str(
            addition.quantity
        )
        if addition.price is not None:
            data[f"{NEW_LINE_PRICE_FIELD_PREFIX}{addition.product_id}"] = str(
                addition.price
            )
    return data


def serialize_modification_conflict(
    conflict: ModificationConflict,
) -> dict[str, Any]:
    """Return the session-safe payload for ``conflict``.

    UUIDs and timestamps become text because Django's default session
    serializer is JSON; nothing is lost - the parser reconstructs the same
    dataclasses.
    """
    return {
        "schema_version": MODIFICATION_CONFLICT_SCHEMA_VERSION,
        "sale_id": str(conflict.sale_id),
        "owner_id": str(conflict.owner_id),
        "submitted_version": conflict.submitted_version,
        "stored_at": conflict.stored_at.isoformat(),
        "lines": [
            {
                "item_id": str(line.item_id),
                "product_id": str(line.product_id),
                "quantity": line.quantity,
                "removed": line.removed,
            }
            for line in conflict.lines
        ],
        "added": [
            {
                "product_id": str(addition.product_id),
                "quantity": addition.quantity,
                "price": addition.price,
            }
            for addition in conflict.added
        ],
    }


def parse_modification_conflict(raw: object) -> ModificationConflict:
    """Validate a session payload and rebuild the attempt.

    Structure is checked before any business question, because the payload is
    read back after navigation and may have been written by an older shape.
    The caller treats any :class:`ModificationConflictError` as "no usable
    attempt" and drops the session value.
    """
    if not isinstance(raw, dict):
        raise ModificationConflictError("El intento no tiene la forma esperada.")
    if raw.get("schema_version") != MODIFICATION_CONFLICT_SCHEMA_VERSION:
        raise ModificationConflictError("La versión del intento no es compatible.")

    sale_id = _parse_uuid(raw.get("sale_id"), field="sale_id")
    owner_id = _parse_uuid(raw.get("owner_id"), field="owner_id")
    submitted_version = _parse_positive_int(
        raw.get("submitted_version"), field="submitted_version"
    )
    stored_at = _parse_timestamp(raw.get("stored_at"))

    raw_lines = raw.get("lines")
    if not isinstance(raw_lines, list):
        raise ModificationConflictError("El intento no tiene líneas.")
    if len(raw_lines) > MAX_CONFLICT_LINES:
        raise ModificationConflictError("El intento tiene demasiadas líneas.")
    lines: list[ModificationConflictLine] = []
    seen_items: set[uuid.UUID] = set()
    for raw_line in raw_lines:
        if not isinstance(raw_line, dict):
            raise ModificationConflictError("Una línea del intento no es válida.")
        item_id = _parse_uuid(raw_line.get("item_id"), field="item_id")
        if item_id in seen_items:
            raise ModificationConflictError("El intento repite una línea.")
        seen_items.add(item_id)
        lines.append(
            ModificationConflictLine(
                item_id=item_id,
                product_id=_parse_uuid(raw_line.get("product_id"), field="product_id"),
                quantity=_parse_quantity(raw_line.get("quantity")),
                removed=_parse_bool(raw_line.get("removed"), field="removed"),
            )
        )

    raw_added = raw.get("added")
    if not isinstance(raw_added, list):
        raise ModificationConflictError("El intento no tiene un listado de nuevos.")
    if len(raw_added) > MAX_CONFLICT_ADDITIONS:
        raise ModificationConflictError("El intento tiene demasiados productos nuevos.")
    added: list[ModificationConflictAddition] = []
    seen_products: set[uuid.UUID] = set()
    for raw_addition in raw_added:
        if not isinstance(raw_addition, dict):
            raise ModificationConflictError(
                "Un producto nuevo del intento no es válido."
            )
        product_id = _parse_uuid(raw_addition.get("product_id"), field="product_id")
        if product_id in seen_products:
            raise ModificationConflictError("El intento repite un producto nuevo.")
        seen_products.add(product_id)
        added.append(
            ModificationConflictAddition(
                product_id=product_id,
                quantity=_parse_quantity(raw_addition.get("quantity")),
                price=_parse_optional_price(raw_addition.get("price")),
            )
        )

    return ModificationConflict(
        sale_id=sale_id,
        owner_id=owner_id,
        submitted_version=submitted_version,
        stored_at=stored_at,
        lines=tuple(lines),
        added=tuple(added),
    )


def _parse_uuid(value: object, *, field: str) -> uuid.UUID:
    """Parse a required UUID field, refusing anything else."""
    if not isinstance(value, str) or not value.strip():
        raise ModificationConflictError(f"Falta {field} en el intento.")
    try:
        return uuid.UUID(value)
    except ValueError:
        raise ModificationConflictError(
            f"{field} no es un identificador válido."
        ) from None


def _parse_positive_int(value: object, *, field: str) -> int:
    """Parse a required integer greater than zero."""
    if isinstance(value, int) and not isinstance(value, bool) and value >= 1:
        return value
    raise ModificationConflictError(f"{field} no es un entero válido.")


def _parse_quantity(value: object) -> int:
    """Parse a line quantity inside 1..999."""
    if (
        isinstance(value, int)
        and not isinstance(value, bool)
        and MIN_LINE_QUANTITY <= value <= MAX_LINE_QUANTITY
    ):
        return value
    raise ModificationConflictError("Una cantidad del intento no es válida.")


def _parse_optional_price(value: object) -> int | None:
    """Parse the shown price of a new line, or ``None`` when absent."""
    if value is None:
        return None
    if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
        return value
    raise ModificationConflictError("Un precio del intento no es válido.")


def _parse_bool(value: object, *, field: str) -> bool:
    """Parse a required boolean field."""
    if isinstance(value, bool):
        return value
    raise ModificationConflictError(f"{field} no es un valor válido.")


def _parse_timestamp(value: object) -> datetime:
    """Parse the attempt's save instant, interpreting a naive value locally."""
    if not isinstance(value, str) or not value.strip():
        raise ModificationConflictError("El intento no tiene una fecha válida.")
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        raise ModificationConflictError(
            "El intento no tiene una fecha válida."
        ) from None
    if timezone.is_naive(parsed):
        parsed = timezone.make_aware(parsed)
    return parsed
