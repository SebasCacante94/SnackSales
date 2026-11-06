"""Application services for the sales domain.

Use cases for sale registration, modification, cancellation, and receipt
generation live here, alongside the read-only queries the Vendor screens
need - the personal day summary included (``vendor_day_summary``). Services
enforce business rules from docs/PRD.md and never import HTTP-layer code.

The registration use case (``register_sale``) is the canonical atomic
multi-model write of the system (ADR 0003): confirming a Sale creates the
Sale, its SaleItems (unit prices frozen at confirmation time, BR-005), and
the Receipt - all in one transaction. The Receipt number is consumed from a
per-year ``ReceiptSequence`` row under ``SELECT ... FOR UPDATE``, so
concurrent registrations never produce duplicate or out-of-order numbers
even though they are merged server-side.

Three concurrency controls coexist here, and they solve different problems:

* ``SELECT ... FOR UPDATE`` on the Sale row serializes concurrent writers on
  the same sale and lets the cancelled-state re-check happen under the lock.
* ``Sale.version`` detects a *stale screen*: the editing form sends the
  version it read, and a submission based on stale data is rejected instead
  of silently overwriting someone else's change.
* ``Sale.idempotency_key`` with a database unique constraint makes a
  repeated confirmation return the already-created Sale instead of
  registering a second one.

A fourth, the ``SaleConfirmationAttempt`` (ADR 0017), sits in front of the
registration path: a keyed confirmation must carry one, and its row lock is
the first database operation of the sale transaction. The attempt serializes
retries, survives the session for recovery, and reaches ``confirmed`` in the
same commit as the Sale. Without it a key is only storage-level uniqueness;
with it the replay is resolved under a mutex and a failed takeover can never
be undone by a late request.

Modification (``modify_sale``) edits quantities on existing SaleItems (their
unit_price stays frozen at registration value, BR-005), removes lines the
Vendor no longer wants, and adds new lines priced with the current resolution
rules; status moves to ``modified`` (ADR 0005) only on a real change.
Cancellation (``cancel_sale``) moves a Sale to ``cancelled`` with a reason
from a closed vocabulary; from then on it is read-only. Stock follows the
physical truth of those two moves (ADR 0016): a modification adjusts every
touched line with the sign of its change inside the same transaction, and a
cancellation writes no movement at all. Ownership is
enforced here, not merely in the UI: a Vendor may only modify/cancel sales
they registered (BR-007), while an Administrator may act on any sale
(FR-021). Both operations also require the matching catalog codename
(``sales.update`` / ``sales.cancel``), so a caller reaching the service
without the permission is denied at the call.

All money is whole Colombian pesos as ``int`` end to end (BR-011): no
``Decimal``, no float, no rounding. Frozen identifying data is captured here
too, because this is the transaction that creates the rows the Receipt will
later display (ADR 0010).
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import date, datetime
from typing import Literal, TypedDict

from django.db import IntegrityError, OperationalError, transaction
from django.db.models import Count, Q, Sum
from django.utils import timezone

from apps.accounts.models import User
from apps.accounts.permissions import has_permission
from apps.audit.models import AuditLog
from apps.audit.services import log_action
from apps.customers.models import Client
from apps.inventory.services import (
    adjust_stock_for_sale_modification,
    deduct_stock_for_sale,
)
from apps.pricing.exceptions import UnresolvablePriceError
from apps.pricing.services import (
    listing_for_client,
    resolve_price,
    resolve_price_or_none,
    resolved_prices_for_client,
)
from apps.products.models import Product
from apps.sales.access import SaleAction, sale_action_decision
from apps.sales.exceptions import (
    CannotModifyCancelledSaleError,
    ConfirmationAttemptFailedError,
    ConfirmationAttemptNotConfirmedError,
    ConfirmationAttemptNotOwnedError,
    ConfirmationAttemptNotPresentedError,
    ConfirmationAttemptRequiredError,
    EmptySaleItemsError,
    InactiveClientError,
    InactiveClientForModificationError,
    InactiveProductForSaleError,
    InvalidCancellationReasonError,
    InvalidQuantityError,
    ProductAlreadyInSaleError,
    QuantityAboveMaximumError,
    SaleNotOwnedByVendorError,
    SaleOperationNotPermittedError,
    SaleVersionConflictError,
    UnresolvablePriceForIncreaseError,
)
from apps.sales.models import (
    CONFIRMATION_ATTEMPT_ACKNOWLEDGED_RETENTION,
    CONFIRMATION_ATTEMPT_FAILED_RETENTION,
    CONFIRMATION_ATTEMPT_LEASE,
    MAX_ITEM_QUANTITY,
    Receipt,
    ReceiptSequence,
    Sale,
    SaleConfirmationAttempt,
    SaleItem,
)
from core.local_day import local_day_window

SALE_ENTITY_TYPE = "sales.sale"

#: PostgreSQL SQLSTATE for "a lock could not be obtained without waiting".
#: Recovery uses ``FOR UPDATE NOWAIT``: this exact code means the original
#: transaction still holds the attempt, so the answer is "in progress", never
#: "failed" (ADR 0017). Any other operational error is a genuine failure.
ATTEMPT_LOCK_NOT_AVAILABLE_SQLSTATE = "55P03"

#: Operational failure codes stored on a failed attempt. They are metadata,
#: not an audit trail: the attempt itself emits no ``AuditLog`` row.
ATTEMPT_FAILURE_DOMAIN_REJECTION = "domain_rejection"
ATTEMPT_FAILURE_LEASE_EXPIRED = "lease_expired"


class SaleItemInput(TypedDict):
    """A single product line requested for a sale.

    ``product`` is the persisted Product instance; ``quantity`` is the
    number of units, a positive int. Prices are never part of the input -
    they are resolved inside ``register_sale`` and frozen (BR-005).
    """

    product: Product
    quantity: int


class SaleItemUpdate(TypedDict):
    """A single line of the target state of a modified Sale.

    Identifies either a persisted SaleItem (``item``) whose quantity is
    being edited - its ``unit_price`` stays frozen at registration value
    (BR-005) - or a Product being added anew (``product``), whose price is
    resolved at modification time. Exactly one of ``item``/``product`` is
    set (the other is ``None``); ``quantity`` is a positive int.
    """

    item: SaleItem | None
    product: Product | None
    quantity: int


IncreaseBlockReason = Literal[
    "client_inactive",
    "product_inactive",
    "price_unavailable",
]
"""Why an existing line may not be increased.

The classification is a domain read, not a template decision: the same
reasons drive the modify screen's explanation and ``modify_sale``'s
rejection, so a line the screen marks as non-increasable can never be
accepted by the service (BR-024).
"""


@dataclass(frozen=True)
class ModificationLineState:
    """One existing line with the reason its quantity may not grow.

    ``increase_block`` is ``None`` when the Product is active, has a current
    price for the Client and the Client is active - the three conditions a
    new-unit operation requires. Corrections (keeping, reducing or removing
    the line) remain allowed regardless of this value.
    """

    item: SaleItem
    increase_block: IncreaseBlockReason | None


@dataclass(frozen=True)
class ModificationState:
    """The editable state of a Sale's existing lines during a modification.

    A read-only projection over the Sale used by the modify screen, so the
    explanation of why a line cannot be increased and the enforcement in
    ``modify_sale`` share one rule. ``client_is_active`` is separate because
    an inactive Client blocks additions even before any line is considered.
    """

    client_is_active: bool
    lines: list[ModificationLineState]


@dataclass(frozen=True)
class _ExistingLineChange:
    """An existing SaleItem kept by the target, with its requested quantity."""

    item: SaleItem
    quantity: int


@dataclass(frozen=True)
class _NewSaleLine:
    """A Product added by the target, priced once during validation."""

    product: Product
    quantity: int
    unit_price: int


@dataclass(frozen=True)
class _ModificationPlan:
    """The validated target of a modification, built before any write.

    Separating classification from application is what makes "no partial
    writes" structural rather than a consequence of the transaction: every
    correction/new-unit rule, every Product state, every current price and
    the duplicate-Product check are decided here, so an invalid target never
    reaches the first ``delete``/``save``.
    """

    removals: list[SaleItem]
    existing: list[_ExistingLineChange]
    additions: list[_NewSaleLine]

    @property
    def has_changes(self) -> bool:
        """Return whether applying this target would change anything."""
        if self.removals or self.additions:
            return True
        return any(line.quantity != line.item.quantity for line in self.existing)


class SaleCartLine(TypedDict):
    """A display line of the in-progress sale cart.

    Business data the sale screen shows: the carted Product, its quantity,
    its current resolved price for the Client, and the line subtotal. The
    price and totals are computed here (from the pricing service), never
    re-derived by a view or template.
    """

    product: Product
    quantity: int
    unit_price: int
    subtotal: int


class SaleCartSummary(TypedDict):
    """The resolved state of the in-progress sale cart.

    ``lines`` holds every carted Product that is still sellable for the
    Client, with its current price and subtotal; ``total`` is their sum.
    ``unavailable`` holds the carted Products that are no longer sellable
    (deactivated or unpriced for the Client) so the confirm step can block
    the sale with a clear message instead of silently dropping a line
    (BR-006 / US 40).
    """

    lines: list[SaleCartLine]
    total: int
    unavailable: list[Product]


def sale_cart_summary_for(client: Client, items: dict[str, int]) -> SaleCartSummary:
    """Resolve the in-progress cart for a Client into a display-ready summary.

    This is the business read behind ``sales:create`` and its fragments: for
    each carted Product it decides, through the pricing service, whether the
    Product is still sellable for the Client and at what current price, then
    computes subtotals and the running total. Product availability and price
    resolution are pricing domain rules and are delegated here; a view must
    not re-run ``resolve_price`` or re-classify inactive products itself.

    Products whose carted id no longer resolves to a persisted Product (a
    Product deleted after being carted, or a malformed session value) are
    skipped: there is nothing to offer or block.

    Args:
        client: The Client selected for the in-progress sale. Its assigned
            PriceList prices the cart (default list as fallback).
        items: The cart mapping of ``product_id`` (as string) to quantity.

    Returns:
        A ``SaleCartSummary`` with the sellable lines, the running total, and
        the list of unavailable Products that block confirmation.
    """
    product_ids = [pid for pid in items if pid is not None]
    try:
        parsed_ids = [uuid.UUID(pid) for pid in product_ids]
    except ValueError:
        parsed_ids = []
    products_by_id: dict[uuid.UUID, Product] = {}
    if parsed_ids:
        products_by_id = {p.pk: p for p in Product.objects.filter(pk__in=parsed_ids)}

    lines: list[SaleCartLine] = []
    unavailable: list[Product] = []
    total = 0
    for product_id, quantity in items.items():
        if product_id is None:
            continue
        try:
            product = products_by_id.get(uuid.UUID(product_id))
        except ValueError:
            continue
        if product is None:
            continue
        unit_price = resolve_price_or_none(client, product)
        if unit_price is None:
            unavailable.append(product)
            continue
        subtotal = unit_price * quantity
        total += subtotal
        lines.append(
            {
                "product": product,
                "quantity": quantity,
                "unit_price": unit_price,
                "subtotal": subtotal,
            }
        )
    return {"lines": lines, "total": total, "unavailable": unavailable}


#: The Sale states that count as a valid sale in the Vendor's personal day
#: summary (vendor-home UI spec, section 11.1). The set is declared once here
#: so neither the view nor the template redefines "valid sale".
VENDOR_DAY_STATUSES: tuple[str, ...] = (Sale.Status.ACTIVE, Sale.Status.MODIFIED)


@dataclass(frozen=True, slots=True)
class VendorDaySummary:
    """The Vendor Home's personal summary of one local day.

    Attributes:
        count: Number of the Vendor's Sales created today whose current status
            is ``active`` or ``modified``.
        total: Sum of ``Sale.total`` over those valid Sales, in whole COP.
        cancelled_count: Number of the Vendor's Sales created today whose
            current status is ``cancelled``. They never enter ``count`` or
            ``total``; they are the complementary note of the card.
    """

    count: int
    total: int
    cancelled_count: int


def vendor_day_summary(
    vendor: User,
    *,
    today: date | None = None,
) -> VendorDaySummary:
    """Aggregate the Vendor's own Sales created during one local day.

    "Today" is the active business day (``America/Bogota`` in settings), with
    the half-open window shared by every date filter (``core.local_day``): a
    Sale at 23:59 belongs to the day and the next 00:00 does not. The
    cancelled count is a conditional aggregate over the same base queryset as
    the valid figures - never a filter applied before it, which would always
    report zero - so the card can show the note without altering the numbers.

    Args:
        vendor: The Vendor whose personal day is summarized.
        today: The local calendar day to resolve, or ``None`` for today's
            local date. Tests pass it explicitly; production never does.

    Returns:
        The valid-sale count and total plus the separate cancelled count.
    """
    day = today or timezone.localdate()
    start, end = local_day_window(day)
    valid = Q(status__in=VENDOR_DAY_STATUSES)
    row = Sale.objects.filter(
        vendor=vendor,
        created_at__gte=start,
        created_at__lt=end,
    ).aggregate(
        count=Count("id", filter=valid),
        total=Sum("total", filter=valid, default=0),
        cancelled_count=Count("id", filter=Q(status=Sale.Status.CANCELLED)),
    )
    return VendorDaySummary(
        count=int(row["count"] or 0),
        total=int(row["total"] or 0),
        cancelled_count=int(row["cancelled_count"] or 0),
    )


def require_active_client(client: Client) -> None:
    """Raise unless ``client`` is active and may receive a sale.

    Only an active Client may be selected for, or keep, a sale (BR-002 /
    spec-mvp US 28). ``register_sale`` re-validates the Client under its row
    lock at confirmation time; this is the lighter check the selection step
    uses so an inactive Client is not even offered to the Vendor.

    Args:
        client: The Client being checked.

    Raises:
        InactiveClientError: If ``client.is_active`` is False.
    """
    if not client.is_active:
        raise InactiveClientError(client.display_name)


def addable_products_for_sale(
    sale: Sale,
    *,
    search: str = "",
    exclude: set[uuid.UUID] | None = None,
) -> list[tuple[Product, int]]:
    """Return the Products that may be newly added to a Sale being modified.

    Only currently active Products with a resolvable price for the Sale's
    Client that are not already on the Sale may be newly added (ticket 09
    US 43-44). ``exclude`` further drops Products the Vendor has already
    added in this editing session so they are not offered twice. The
    availability and price decisions come from ``listing_for_client``; this
    only applies the "not already present / not already added" rule.

    An inactive Client closes the screen to additions entirely: adding a
    Product is a new commercial act, and ``modify_sale`` rejects it whole
    (BR-024). Returning nothing here keeps the picker from offering an
    operation the service would refuse.

    Args:
        sale: The Sale being modified (its original lines are preserved).
        search: Optional Product name substring filter.
        exclude: Optional set of Product UUIDs already added in this edit.

    Returns:
        A list of ``(Product, price)`` pairs, ordered by Product name.
    """
    if not sale.client.is_active:
        return []
    in_sale = set(sale.items.values_list("product_id", flat=True))
    withheld = exclude or set()
    return [
        (product, price)
        for product, price in listing_for_client(sale.client, search=search)
        if product.pk not in in_sale and product.pk not in withheld
    ]


def current_price_for(client: Client, product: Product) -> int | None:
    """Return the price ``product`` currently carries for ``client``, or None.

    A read wrapper over the pricing service for the modify page: a Product
    that has since lost its resolvable price for the Sale's Client (or was
    deactivated) contributes no price, so the row can be shown as
    non-priced rather than crashing the render. None means "no longer
    sellable", which ``modify_sale`` will reject anyway if it is submitted.

    Args:
        client: The Sale's Client (prices the additions).
        product: The Product being priced.

    Returns:
        The current price in whole COP, or None when unresolvable.
    """
    return resolve_price_or_none(client, product)


def _increase_block_reason(
    client: Client,
    item: SaleItem,
    *,
    prices: dict[uuid.UUID, int],
) -> IncreaseBlockReason | None:
    """Return why ``item`` may not be increased, or None when it may.

    This is the single classification behind both the modify screen and
    ``modify_sale``. The order is deliberate: an inactive Client blocks every
    new-unit operation regardless of the Product, then an inactive Product
    blocks it, and only then does the missing current price matter. Keeping,
    reducing or removing the line is never blocked by any of these reasons.

    ``prices`` is the whole-client price map (``resolved_prices_for_client``),
    passed in so a screen with several lines pays one read rather than one
    per line.
    """
    if not client.is_active:
        return "client_inactive"
    if not item.product.is_active:
        return "product_inactive"
    if item.product_id not in prices:
        return "price_unavailable"
    return None


def modification_editability(sale: Sale) -> ModificationState:
    """Return what a modification may do with each existing line of ``sale``.

    The modify screen renders this projection instead of re-deriving "can
    this line grow?" from the Product and the PriceList: that decision is
    BR-024's, and ``modify_sale`` must reach the same answer when the form is
    submitted. A line reported here as blocked can still be kept, reduced or
    removed - those are corrections, always allowed.

    Args:
        sale: The Sale being modified.

    Returns:
        A ``ModificationState`` with the Client's active flag and one
        ``ModificationLineState`` per existing SaleItem.
    """
    items = list(sale.items.select_related("product").all())
    prices = (
        {} if not sale.client.is_active else resolved_prices_for_client(sale.client)
    )
    return ModificationState(
        client_is_active=sale.client.is_active,
        lines=[
            ModificationLineState(
                item=item,
                increase_block=_increase_block_reason(sale.client, item, prices=prices),
            )
            for item in items
        ],
    )


def _plan_modification(
    sale: Sale,
    existing_items: dict[uuid.UUID, SaleItem],
    items: list[SaleItemUpdate],
) -> _ModificationPlan:
    """Classify and validate a modification target before any write.

    The correction/new-unit rules, the Product state and current price of
    every operation that adds units, and the duplicate-Product check are all
    decided here. Only a fully valid target reaches the application step, so
    a rejection cannot leave a deleted line, an audit row or a version bump
    behind - even before the transaction's rollback is considered (BR-024).
    Stock availability is deliberately not part of this projection: it is
    judged under the StockLevel locks by the inventory service, still inside
    the same transaction.

    Args:
        sale: The locked Sale being modified.
        existing_items: The Sale's current items, keyed by primary key.
        items: The submitted target lines.

    Returns:
        The validated plan.

    Raises:
        InactiveClientForModificationError: If the target adds units and the
            Client is inactive.
        InactiveProductForSaleError: If an added line or an increased line
            uses a deactivated Product.
        UnresolvablePriceForIncreaseError: If an increased line has no
            current price for the Client.
        UnresolvablePriceError: If an added Product has no current price.
        ProductAlreadyInSaleError: If an added Product is already on the Sale.
    """
    target_item_pks = {entry["item"].pk for entry in items if entry["item"] is not None}
    removals = [
        item for pk, item in existing_items.items() if pk not in target_item_pks
    ]
    existing_products = {item.product_id for item in existing_items.values()}
    has_new_units = any(
        entry["item"] is None
        or entry["quantity"] > existing_items[entry["item"].pk].quantity
        for entry in items
    )
    # One whole-client price read covers every increase and addition; an
    # inactive Client is rejected before any price matters, so it pays none.
    prices = (
        resolved_prices_for_client(sale.client)
        if has_new_units and sale.client.is_active
        else {}
    )

    existing: list[_ExistingLineChange] = []
    additions: list[_NewSaleLine] = []
    for entry in items:
        if entry["item"] is not None:
            item = existing_items[entry["item"].pk]
            quantity = entry["quantity"]
            if quantity > item.quantity:
                block = _increase_block_reason(sale.client, item, prices=prices)
                if block == "client_inactive":
                    raise InactiveClientForModificationError(sale.client.display_name)
                if block == "product_inactive":
                    raise InactiveProductForSaleError(item.product.name)
                if block == "price_unavailable":
                    raise UnresolvablePriceForIncreaseError(
                        item.product.name, sale.client.display_name
                    )
            existing.append(_ExistingLineChange(item=item, quantity=quantity))
            continue

        product = entry["product"]
        assert product is not None
        if not sale.client.is_active:
            raise InactiveClientForModificationError(sale.client.display_name)
        if not product.is_active:
            raise InactiveProductForSaleError(product.name)
        if product.pk in existing_products:
            raise ProductAlreadyInSaleError(product.name)
        if product.pk not in prices:
            raise UnresolvablePriceError(product.name, sale.client.display_name)
        additions.append(
            _NewSaleLine(
                product=product,
                quantity=entry["quantity"],
                unit_price=prices[product.pk],
            )
        )
    return _ModificationPlan(removals=removals, existing=existing, additions=additions)


def _require_sale_authorization(sale: Sale, actor: User, action: SaleAction) -> None:
    """Raise unless ``actor`` may modify/cancel ``sale``.

    The decision itself lives in ``apps.sales.access.sale_action_decision`` so
    the same answer drives the detail screens' visibility and this service
    gate; this function only translates it into the domain exceptions. A
    Vendor may only modify or cancel Sales they registered (BR-007); an actor
    holding the corresponding ``sales.*_all`` catalog codename (an
    Administrator) may act on any Sale (FR-021). The rule is enforced here, in
    the service, so a Vendor is denied at the service call - not merely
    because the UI happened to omit the action.

    Args:
        sale: The Sale being targeted.
        actor: The acting User.
        action: The operation's short verb - ``"update"`` or ``"cancel"``.

    Raises:
        SaleOperationNotPermittedError: If ``actor`` effectively holds
            neither the ``*_own`` nor the ``*_all`` codename for ``action``.
        SaleNotOwnedByVendorError: If ``actor`` holds only the ``*_own``
            codename and is not the registering Vendor.
    """
    scope = sale_action_decision(actor, sale, action)
    if scope in ("all", "own"):
        return
    if scope == "not_owner":
        raise SaleNotOwnedByVendorError(
            str(sale.pk),
            actor.get_full_name() or actor.email,
        )
    raise SaleOperationNotPermittedError(f"sales.{action}_own")


def _validate_quantities(
    items: list[SaleItemInput] | list[SaleItemUpdate],
) -> None:
    """Reject empty item lists and out-of-range integer quantities.

    Shared by ``register_sale`` and ``modify_sale``: a Sale without lines
    has no economic meaning, and a line quantity must be a whole number
    between 1 and ``MAX_ITEM_QUANTITY``. Bool is rejected despite being an
    ``int`` subclass (it would otherwise slip through as the value 0/1).

    The floor of 1 is additionally a database ``CheckConstraint``; the
    ceiling is a business rule owned here only, and deliberately not a
    constraint (see ``apps.sales.models.MAX_ITEM_QUANTITY``).

    Args:
        items: The item entries whose ``quantity`` values are being checked.

    Raises:
        EmptySaleItemsError: If ``items`` is empty.
        InvalidQuantityError: If any entry's quantity is not a positive int.
        QuantityAboveMaximumError: If any entry's quantity exceeds the cap.
    """
    if not items:
        raise EmptySaleItemsError()
    for entry in items:
        quantity = entry["quantity"]
        if type(quantity) is not int or quantity < 1:
            raise InvalidQuantityError(quantity)
        if quantity > MAX_ITEM_QUANTITY:
            raise QuantityAboveMaximumError(quantity)


def _client_snapshot(client: Client) -> dict[str, str]:
    """Return the frozen Client values the Receipt displays (ADR 0010).

    ``full_name`` is snapshotted as the composed string rather than as its
    four parts, because the Receipt shows the composed value and the parts
    are an implementation detail of ``Client``'s name structure.
    ``department`` and ``municipality`` are copied as the DIVIPOLA strings
    already stored on ``Client`` - the catalogue is a CSV loaded at process
    start, not a table to relate to.

    Args:
        client: The Client the sale is for.

    Returns:
        Keyword arguments for ``Sale.objects.create`` / ``update``.
    """
    return {
        "client_business_name": client.business_name,
        "client_full_name": client.full_name,
        "client_nit": client.nit,
        "client_address": client.address,
        "client_department": client.department,
        "client_municipality": client.municipality,
        "client_phone": client.phone,
    }


def _product_snapshot(product: Product) -> dict[str, str]:
    """Return the frozen Product values the Receipt displays (ADR 0010).

    Args:
        product: The Product on the line being created.

    Returns:
        Keyword arguments for ``SaleItem.objects.create``.
    """
    return {"product_name": product.name, "product_code": product.code}


def register_sale(
    *,
    actor: User,
    client: Client,
    items: list[SaleItemInput],
    idempotency_key: str | None = None,
) -> Sale:
    """Register a confirmed Sale with its items and Receipt atomically.

    A Sale is always paid immediately and confirmed in the same step (no
    draft stage, BR-001), always tied to a Client, and its unit prices are
    resolved at confirmation time via ``resolve_price`` and frozen on the
    SaleItem (FR-018/BR-004/BR-005). The Receipt - including its sequential
    YYYY-NNNNN number - is generated in the same transaction (FR-019,
    ADR 0003), so a failure anywhere rolls everything back and never burns
    a receipt number.

    Prices are resolved *here*, not from whatever the screen showed. If a
    price changed, or a Product was deactivated, or it lost its resolvable
    price between the cart being filled and the confirmation, the operation
    fails and the Vendor is told to review - the sale is never registered
    with a stale price. Price lists are never locked while a cart is being
    assembled; the re-resolution is the safeguard, not a long-held lock.

    The Client is re-validated as active here, at confirmation time, not
    just at selection time; the read locks the row so a concurrent
    deactivation cannot slip between the check and the sale commit.

    The identifying data the Receipt displays is frozen onto the Sale and
    its SaleItems in this same transaction (ADR 0010), so a later edit to a
    Client or Product can never rewrite an issued receipt.

    ``idempotency_key`` makes a repeated confirmation safe. The Sale Cart
    owns the key and reuses it across retries; a submit that arrives with a
    key that already produced a Sale returns that Sale instead of
    registering a second one, so a double tap or a retried request cannot
    consume a second receipt number. A key is only accepted back to its own
    actor - presenting another Vendor's key yields no access to their sale.

    A keyed confirmation is resolved through its ``SaleConfirmationAttempt``
    (ADR 0017), which must already exist: the attempt's row is locked as the
    very first database operation of the sale transaction, before the Client,
    the Sale, any ``StockLevel`` and the ``ReceiptSequence``. That lock, not
    the savepoint below, is what serializes retries; the Sale, items, stock,
    Receipt, audit and the attempt's ``confirmed`` transition commit together,
    and a rollback leaves the attempt ``pending``. A ``failed`` attempt aborts
    before any write - no Sale can be created after a takeover declared it
    failed. The nested savepoint survives only as a defensive fallback for a
    key collision outside the attempt contract. Key-less calls skip the
    attempt path entirely and stay limited to tests, seeds and internal
    automations.

    While a Product's stock control is active, this transaction additionally
    deducts each controlled line (ADR 0016): the ``StockLevel`` rows are locked
    by ascending Product id after the attempt lock and before the receipt
    number, insufficient stock rejects the whole confirmation, and a Product
    without control is simply skipped. The deduction is the inventory
    domain's write; the sale transaction only hosts it so the Sale, its items,
    its Receipt and its stock can never disagree.

    Args:
        actor: The Vendor registering the sale (also recorded as the Sale's vendor).
        client: The Client receiving the sale (must be active).
        items: The requested product lines. A Product may appear at most
            once per Sale (DB ``unique_sale_product``); a duplicate raises
            ``IntegrityError``.
        idempotency_key: Key identifying this confirmation attempt, unique in
            the database. ``None`` skips the attempt/replay path, which is
            what direct service callers and tests use.

    Returns:
        The newly created, already-persisted Sale (with items and receipt),
        or the previously created Sale when ``idempotency_key`` was replayed.

    Raises:
        SaleOperationNotPermittedError: If ``actor`` does not effectively
            hold ``sales.create``. The confirmation view maps this denial to
            HTTP 403 instead of letting it become a server error.
        ConfirmationAttemptRequiredError: If a key is supplied without its
            attempt. Raised before the sale transaction opens.
        ConfirmationAttemptNotOwnedError: If the key belongs to another
            actor's attempt.
        ConfirmationAttemptFailedError: If the attempt was already declared
            failed; a late original request aborts.
        EmptySaleItemsError: If ``items`` is empty.
        InvalidQuantityError: If any item quantity is not a positive int.
        QuantityAboveMaximumError: If any quantity exceeds the per-line cap.
        InactiveClientError: If ``client`` is deactivated at confirmation
            time.
        InactiveProductForSaleError: If a Product was deactivated between
            filling the cart and confirming.
        SaleNotOwnedByVendorError: If ``idempotency_key`` belongs to a Sale
            registered by another user.
        UnresolvablePriceError: If any product has no price in the Client's
            list or the default list (BR-006).
        InsufficientStockError: If a controlled Product's line exceeds its
            available stock; the whole confirmation is rejected and nothing is
            registered (ADR 0016).
        StockContentionError: If a stock lock could not be taken (contention
            or deadlock); retryable (ADR 0016).
        IntegrityError: If a product appears more than once in ``items``.
    """
    if not has_permission(actor, "sales.create"):
        raise SaleOperationNotPermittedError("sales.create")
    _validate_quantities(items)

    # A keyed confirmation is resolved through its attempt, never through a
    # bare key lookup (ADR 0017): the attempt must already exist - the view
    # creates or resumes it before calling here - and it is locked as the
    # first database operation of the sale transaction below. Requiring it
    # before the transaction is what turns "a key with no attempt" into a
    # clean contract violation instead of a silently unprotected race.
    attempt: SaleConfirmationAttempt | None = None
    if idempotency_key is not None:
        attempt = _require_confirmation_attempt(actor, idempotency_key)

    with transaction.atomic():
        if attempt is not None:
            assert idempotency_key is not None
            try:
                attempt = _lock_confirmation_attempt(actor, idempotency_key)
            except SaleConfirmationAttempt.DoesNotExist:
                # The pre-check saw it and it vanished before the lock: treat
                # the key as missing rather than letting a DoesNotExist leak.
                raise ConfirmationAttemptRequiredError() from None
            replayed = _resolve_attempt_replay(attempt, actor, idempotency_key)
            if replayed is not None:
                return replayed

        current_client = Client.objects.select_for_update().get(pk=client.pk)
        if not current_client.is_active:
            raise InactiveClientError(current_client.display_name)

        try:
            with transaction.atomic():
                sale = Sale.objects.create(
                    client=current_client,
                    vendor=actor,
                    payment_method=Sale.PaymentMethod.CASH,
                    idempotency_key=idempotency_key,
                    vendor_full_name=actor.get_full_name(),
                    **_client_snapshot(current_client),
                )
        except IntegrityError:
            if idempotency_key is None:
                raise
            # Defensive fallback only (ADR 0017): the attempt lock is the
            # normal arbiter, but if a collision outside that contract still
            # reaches the unique key, the savepoint rolled the failed INSERT
            # back and this transaction can read the committed winner. The
            # attempt, if present, is associated with it in this same unit.
            replayed = _find_replayed_sale(actor, idempotency_key)
            if replayed is None:
                raise
            if attempt is not None:
                _confirm_attempt(attempt, replayed)
            return replayed

        total = 0
        for entry in items:
            product = entry["product"]
            quantity = entry["quantity"]
            if not product.is_active:
                raise InactiveProductForSaleError(product.name)
            unit_price = resolve_price(current_client, product)
            subtotal = unit_price * quantity
            total += subtotal
            SaleItem.objects.create(
                sale=sale,
                product=product,
                quantity=quantity,
                unit_price=unit_price,
                subtotal=subtotal,
                **_product_snapshot(product),
            )
        sale.total = total
        sale.save(update_fields=["total"])

        # Stock joins this very transaction (ADR 0016), placed after the
        # idempotency savepoint so a replayed confirmation never deducts
        # twice. It runs before the ReceiptSequence lock, matching the global
        # lock order (Client -> Sale -> StockLevel -> ReceiptSequence).
        deduct_stock_for_sale(
            sale=sale,
            lines=[(entry["product"], entry["quantity"]) for entry in items],
            actor=actor,
        )

        year = timezone.localtime(sale.created_at).year
        number = _next_receipt_number(year)
        Receipt.objects.create(sale=sale, number=number)
        log_action(
            user=actor,
            action=AuditLog.Action.SALE_REGISTERED,
            entity_type=SALE_ENTITY_TYPE,
            entity_id=sale.pk,
        )
        # The attempt reaches its terminal state in the very transaction that
        # created the Sale (ADR 0017). A rollback anywhere above leaves it
        # pending, so recovery can still take over; a commit can never leave
        # a visible Sale without its confirmed attempt.
        if attempt is not None:
            _confirm_attempt(attempt, sale)
    return sale


def _find_replayed_sale(actor: User, idempotency_key: str) -> Sale | None:
    """Return the Sale ``idempotency_key`` already produced, if any.

    A key is minted into a Vendor's own Sale Cart, so it is strictly bound to
    the actor who created it: presenting another Vendor's key never hands
    back their Sale, not even to an Administrator. An Administrator can
    already reach any Sale through the detail views, so letting the replay
    guard become a second path into someone else's confirmation would only
    widen the surface for no benefit.

    Args:
        actor: The User re-submitting the confirmation.
        idempotency_key: The key carried by the submission.

    Returns:
        The existing Sale for this ``actor`` and key, or ``None`` when the
        key is unused.

    Raises:
        SaleNotOwnedByVendorError: If the key exists but belongs to another
            Vendor.
    """
    existing = (
        Sale.objects.filter(idempotency_key=idempotency_key)
        .select_related("receipt")
        .first()
    )
    if existing is None:
        return None
    if existing.vendor_id != actor.pk:
        raise SaleNotOwnedByVendorError(
            str(existing.pk), actor.get_full_name() or actor.email
        )
    return existing


AttemptRecoveryOutcome = Literal["in_progress", "confirmed", "failed"]
"""The three answers recovery may give for one attempt.

``in_progress`` means the original confirmation still holds the row lock (or
is inside its lease window) and no terminal answer exists yet; ``confirmed``
means a visible Sale exists and has been associated; ``failed`` means no Sale
was registered and the key may be abandoned.
"""


@dataclass(frozen=True)
class ConfirmationAttemptRecovery:
    """The outcome of resolving one attempt, with the row it was read from.

    ``sale`` is the confirmed Sale when ``outcome`` is ``confirmed`` and None
    otherwise. The attempt is returned even for ``in_progress`` so a caller
    can show its claim window without a second read.
    """

    outcome: AttemptRecoveryOutcome
    attempt: SaleConfirmationAttempt
    sale: Sale | None


def _sqlstate_of(exc: BaseException) -> str | None:
    """Return the PostgreSQL SQLSTATE carried by ``exc``, if any.

    Kept local to the sales services, like each app's token-search helper:
    recovery needs exactly one code (``55P03``), and coupling the sales
    attempt to the inventory module's private helper would spread a database
    detail across two domains for three lines of code. Django wraps driver
    errors and drops the code, keeping the original psycopg exception on
    ``__cause__``, so both are inspected.
    """
    for candidate in (exc, exc.__cause__):
        sqlstate = getattr(candidate, "sqlstate", None)
        if isinstance(sqlstate, str):
            return sqlstate
    return None


def _require_attempt_owner(attempt: SaleConfirmationAttempt, actor: User) -> None:
    """Raise unless ``attempt`` belongs to ``actor``.

    The key is globally unique in storage and actor-scoped in access, so an
    attempt found by another User's key is never resolved, associated or
    exposed through this one.
    """
    if attempt.actor_id != actor.pk:
        raise ConfirmationAttemptNotOwnedError()


def _require_confirmation_attempt(
    actor: User, idempotency_key: str
) -> SaleConfirmationAttempt:
    """Return the key's existing attempt, or reject the confirmation.

    Called before ``register_sale`` opens its transaction: a key without an
    attempt is outside the contract, and an attempt belonging to another
    actor is never a way to reach their Sale.
    """
    attempt = SaleConfirmationAttempt.objects.filter(
        idempotency_key=idempotency_key
    ).first()
    if attempt is None:
        raise ConfirmationAttemptRequiredError()
    _require_attempt_owner(attempt, actor)
    return attempt


def _lock_confirmation_attempt(
    actor: User, idempotency_key: str
) -> SaleConfirmationAttempt:
    """Lock the key's attempt and validate it belongs to ``actor``.

    The caller must already be inside the transaction whose first database
    operation is this lock. A missing attempt is a contract violation, not a
    lock failure.
    """
    attempt = SaleConfirmationAttempt.objects.select_for_update().get(
        idempotency_key=idempotency_key
    )
    _require_attempt_owner(attempt, actor)
    return attempt


def _visible_sale_for(actor: User, idempotency_key: str) -> Sale | None:
    """Return the Sale this actor's key already produced, if visible."""
    return (
        Sale.objects.filter(idempotency_key=idempotency_key, vendor=actor)
        .select_related("receipt")
        .first()
    )


def _confirm_attempt(attempt: SaleConfirmationAttempt, sale: Sale) -> None:
    """Move a pending attempt to ``confirmed`` and associate its Sale.

    Must run inside the transaction that created/replayed the Sale, while the
    attempt row is locked. ``resolved_at`` is the terminal timestamp; the
    presentation fields stay for the recovery flow (ticket 07).
    """
    attempt.status = SaleConfirmationAttempt.Status.CONFIRMED
    attempt.sale = sale
    attempt.resolved_at = timezone.now()
    attempt.failure_code = ""
    attempt.save(update_fields=["status", "sale", "resolved_at", "failure_code"])


def _fail_attempt(attempt: SaleConfirmationAttempt, failure_code: str) -> None:
    """Move a pending attempt to ``failed``; no Sale may exist under it."""
    attempt.status = SaleConfirmationAttempt.Status.FAILED
    attempt.resolved_at = timezone.now()
    attempt.failure_code = failure_code
    attempt.save(update_fields=["status", "resolved_at", "failure_code"])


def _resolve_attempt_replay(
    attempt: SaleConfirmationAttempt,
    actor: User,
    idempotency_key: str,
) -> Sale | None:
    """Return the Sale this attempt already produced, resolving a replay.

    Runs under the attempt lock, before any Client, Sale, StockLevel or
    ReceiptSequence write. A confirmed attempt returns its Sale untouched; a
    pending attempt that nevertheless has a visible Sale (an inconsistency
    the lock cannot produce, but a defensive read can) is associated and
    returned without writing stock, Receipt, sequence or audit. A failed
    attempt aborts: once recovery declared it failed, no Sale may appear.
    """
    if attempt.status == SaleConfirmationAttempt.Status.FAILED:
        raise ConfirmationAttemptFailedError()
    if attempt.status == SaleConfirmationAttempt.Status.CONFIRMED:
        assert attempt.sale_id is not None
        return Sale.objects.select_related("receipt").get(pk=attempt.sale_id)
    sale = _visible_sale_for(actor, idempotency_key)
    if sale is not None:
        _confirm_attempt(attempt, sale)
    return sale


def begin_confirmation_attempt(
    *, actor: User, idempotency_key: str
) -> SaleConfirmationAttempt:
    """Create or resume the attempt that carries one confirmation key.

    The attempt is committed in its own transaction before the sale
    transaction opens, with a static five-minute lease that is never renewed.
    A concurrent creation loses the unique-key race and reads back the
    winner; either way the same actor/key pair resolves to one row, so
    retries and double taps share one mutex.

    Args:
        actor: The User confirming the sale.
        idempotency_key: The cart's key, non-empty and at most 64 characters.

    Returns:
        The existing attempt (whatever its state) or a newly created pending
        one.

    Raises:
        ConfirmationAttemptRequiredError: If ``idempotency_key`` is empty.
        ConfirmationAttemptNotOwnedError: If the key already belongs to
            another User.
    """
    if not idempotency_key:
        raise ConfirmationAttemptRequiredError()
    existing = SaleConfirmationAttempt.objects.filter(
        idempotency_key=idempotency_key
    ).first()
    if existing is not None:
        _require_attempt_owner(existing, actor)
        return existing

    now = timezone.now()
    try:
        with transaction.atomic():
            return SaleConfirmationAttempt.objects.create(
                actor=actor,
                idempotency_key=idempotency_key,
                created_at=now,
                claimed_at=now,
                lease_expires_at=now + CONFIRMATION_ATTEMPT_LEASE,
            )
    except IntegrityError:
        existing = SaleConfirmationAttempt.objects.filter(
            idempotency_key=idempotency_key
        ).first()
        if existing is None:
            raise
        _require_attempt_owner(existing, actor)
        return existing


def blocking_confirmation_attempt(actor: User) -> SaleConfirmationAttempt | None:
    """Return the oldest attempt that currently forbids another Sale.

    A ``pending`` attempt is an unresolved confirmation: the original request
    may still be running or may have left a Sale nobody has seen, so starting
    or confirming another Sale must wait (ADR 0017). A ``confirmed`` attempt
    keeps blocking until its result is acknowledged: the Vendor must see the
    receipt before the next sale starts. A ``failed`` attempt blocks nothing -
    it is the recorded answer that no Sale was registered. A confirmed
    attempt whose acknowledgment was already written is historical and does
    not block either.

    The lookup is actor-scoped, so another User's unresolved confirmation is
    invisible here. Oldest first so resolving one at a time is deterministic.

    Args:
        actor: The User whose blocking attempt is being looked for.

    Returns:
        The oldest blocking attempt, or None when the actor may start a Sale.
    """
    return (
        SaleConfirmationAttempt.objects.filter(
            Q(status=SaleConfirmationAttempt.Status.PENDING)
            | Q(
                status=SaleConfirmationAttempt.Status.CONFIRMED,
                acknowledged_at__isnull=True,
            ),
            actor=actor,
        )
        .order_by("created_at", "pk")
        .first()
    )


def present_confirmation_attempt(
    attempt: SaleConfirmationAttempt,
) -> SaleConfirmationAttempt:
    """Record that the server rendered this attempt's result, once.

    ``presented_at`` means "the server put the result on screen for its
    actor", never "the User read it" (ADR 0017). It is written by the first
    render of a terminal result - confirmed or failed - and never moves
    afterwards, so a reload cannot be mistaken for a new presentation. A
    pending attempt has no result yet and is left untouched; the database
    itself refuses a presentation timestamp on a pending row.

    The conditional UPDATE is what makes concurrent renders idempotent: only
    the first sets the value, the loser re-reads the winner's instant instead
    of overwriting it.

    Args:
        attempt: The attempt whose result is being rendered.

    Returns:
        The same attempt, refreshed with the stored ``presented_at`` when one
        exists.
    """
    if (
        attempt.status == SaleConfirmationAttempt.Status.PENDING
        or attempt.presented_at is not None
    ):
        return attempt
    now = timezone.now()
    updated = SaleConfirmationAttempt.objects.filter(
        pk=attempt.pk,
        presented_at__isnull=True,
        status__in=[
            SaleConfirmationAttempt.Status.CONFIRMED,
            SaleConfirmationAttempt.Status.FAILED,
        ],
    ).update(presented_at=now)
    if updated:
        attempt.presented_at = now
    else:
        attempt.refresh_from_db(fields=["status", "presented_at"])
    return attempt


def acknowledge_confirmation_attempt(
    *, attempt: SaleConfirmationAttempt, actor: User
) -> SaleConfirmationAttempt:
    """Acknowledge a presented, confirmed result and unblock new Sales.

    The acknowledgment is the explicit authenticated POST the recovery screen
    requires after the receipt was rendered. It only applies to a confirmed
    attempt: a pending one has no result yet, and a failed one needs no
    acknowledgment because it already stopped blocking. The presentation
    timestamp is a precondition, not a formality - acknowledging a result the
    server never put on screen would let the Vendor skip the only evidence
    that the receipt was available to them.

    The row is locked so a repeated POST cannot write two different
    acknowledgment instants; an already-acknowledged attempt is returned
    unchanged, which keeps the POST idempotent.

    Args:
        attempt: The attempt being acknowledged.
        actor: The User acknowledging it; must be its actor.

    Returns:
        The acknowledged attempt.

    Raises:
        ConfirmationAttemptNotOwnedError: If the row no longer belongs to
            ``actor`` (or vanished), so no other User can acknowledge it.
        ConfirmationAttemptNotConfirmedError: If the attempt has no confirmed
            Sale to acknowledge.
        ConfirmationAttemptNotPresentedError: If the result was never
            rendered, so the Vendor cannot have seen it.
    """
    with transaction.atomic():
        try:
            locked = SaleConfirmationAttempt.objects.select_for_update().get(
                pk=attempt.pk, actor=actor
            )
        except SaleConfirmationAttempt.DoesNotExist:
            raise ConfirmationAttemptNotOwnedError() from None
        if locked.status != SaleConfirmationAttempt.Status.CONFIRMED:
            raise ConfirmationAttemptNotConfirmedError()
        if locked.presented_at is None:
            raise ConfirmationAttemptNotPresentedError()
        if locked.acknowledged_at is None:
            locked.acknowledged_at = timezone.now()
            locked.save(update_fields=["acknowledged_at"])
    return locked


def fail_confirmation_attempt(
    *,
    actor: User,
    idempotency_key: str,
    failure_code: str = ATTEMPT_FAILURE_DOMAIN_REJECTION,
) -> SaleConfirmationAttempt:
    """Mark a pending attempt failed after a definitive rejection.

    Runs in its own transaction and locks only the attempt - never Client,
    StockLevel or ReceiptSequence. If the attempt is already terminal it is
    returned untouched: a confirmed attempt is never downgraded by a losing
    request that happened to be rejected, and a failed one is idempotent. A
    visible Sale is associated instead of failing, because a committed Sale
    is proof the confirmation succeeded.

    Raises:
        ConfirmationAttemptRequiredError: If no attempt exists for the key.
        ConfirmationAttemptNotOwnedError: If it belongs to another User.
    """
    with transaction.atomic():
        try:
            attempt = _lock_confirmation_attempt(actor, idempotency_key)
        except SaleConfirmationAttempt.DoesNotExist:
            raise ConfirmationAttemptRequiredError() from None
        if attempt.status != SaleConfirmationAttempt.Status.PENDING:
            return attempt
        sale = _visible_sale_for(actor, idempotency_key)
        if sale is not None:
            _confirm_attempt(attempt, sale)
        else:
            _fail_attempt(attempt, failure_code)
        return attempt


def recover_confirmation_attempt(
    *, actor: User, idempotency_key: str
) -> ConfirmationAttemptRecovery | None:
    """Resolve what happened to one attempt, without declaring a live one failed.

    The row is taken with ``FOR UPDATE NOWAIT``. If the lock is unavailable
    the original transaction is still running, so the answer is
    ``in_progress`` - absence of a visible Sale never proves failure. With the
    lock held, the original cannot be inside its sale transaction, so a
    visible Sale can be associated safely, a pending attempt past its lease
    can be declared failed, and a live pending attempt is still
    ``in_progress``. Recovery locks only the attempt.

    Args:
        actor: The User whose attempts may be resolved.
        idempotency_key: The key whose outcome is being checked.

    Returns:
        The recovery outcome, or None when this actor has no attempt for the
        key. Another User's attempt is indistinguishable from a missing one.
    """
    attempt = SaleConfirmationAttempt.objects.filter(
        idempotency_key=idempotency_key, actor=actor
    ).first()
    if attempt is None:
        return None

    try:
        with transaction.atomic():
            locked = SaleConfirmationAttempt.objects.select_for_update(nowait=True).get(
                pk=attempt.pk
            )
            _require_attempt_owner(locked, actor)
            outcome: AttemptRecoveryOutcome
            sale: Sale | None = None
            if locked.status == SaleConfirmationAttempt.Status.CONFIRMED:
                assert locked.sale_id is not None
                sale = Sale.objects.select_related("receipt").get(pk=locked.sale_id)
                outcome = "confirmed"
            elif locked.status == SaleConfirmationAttempt.Status.FAILED:
                outcome = "failed"
            else:
                sale = _visible_sale_for(actor, idempotency_key)
                if sale is not None:
                    _confirm_attempt(locked, sale)
                    outcome = "confirmed"
                elif locked.lease_expires_at <= timezone.now():
                    _fail_attempt(locked, ATTEMPT_FAILURE_LEASE_EXPIRED)
                    outcome = "failed"
                else:
                    outcome = "in_progress"
    except SaleConfirmationAttempt.DoesNotExist:
        return None
    except OperationalError as exc:
        if _sqlstate_of(exc) != ATTEMPT_LOCK_NOT_AVAILABLE_SQLSTATE:
            raise
        return ConfirmationAttemptRecovery(
            outcome="in_progress",
            attempt=attempt,
            sale=None,
        )
    return ConfirmationAttemptRecovery(outcome=outcome, attempt=locked, sale=sale)


def purge_confirmation_attempts(*, now: datetime | None = None) -> int:
    """Delete resolved attempts whose retention window has elapsed.

    Cleanup is deliberately narrow, because deleting an attempt changes what
    the Vendor can recover. It never touches a ``pending`` attempt (an
    unresolved confirmation: the original request may still be running or may
    have produced a Sale nobody has seen) and never touches a ``confirmed``
    attempt without ``acknowledged_at`` (the result must stay recoverable and
    must keep blocking new Sales until the Vendor sees it). Only two groups
    are eligible:

    * ``confirmed`` attempts acknowledged at or before ``now - 90 days``;
    * ``failed`` attempts resolved at or before ``now - 365 days``.

    Deleting an attempt never deletes the Sale, its items, its receipt or any
    audit row: the attempt is operational state (ADR 0017) and the commercial
    record is independent. The attempt's globally unique key stops being
    reserved with the row; if an inconsistent Sale carries the same key,
    ``Sale.idempotency_key`` keeps it reserved on its own table.

    The policy is one ``DELETE`` statement. PostgreSQL re-evaluates the
    predicate after any row-lock wait, so a concurrent acknowledgment or
    recovery can never be overtaken: a row that becomes newer than the cutoff
    is not deleted. Running it twice therefore deletes nothing the second
    time.

    Args:
        now: The instant the retention windows are measured from. Defaults to
            the current time; tests pin an explicit instant at the boundary.

    Returns:
        The number of attempt rows deleted.
    """
    reference = now if now is not None else timezone.now()
    acknowledged_cutoff = reference - CONFIRMATION_ATTEMPT_ACKNOWLEDGED_RETENTION
    failed_cutoff = reference - CONFIRMATION_ATTEMPT_FAILED_RETENTION
    _, deleted_by_model = SaleConfirmationAttempt.objects.filter(
        Q(
            status=SaleConfirmationAttempt.Status.CONFIRMED,
            acknowledged_at__lte=acknowledged_cutoff,
        )
        | Q(
            status=SaleConfirmationAttempt.Status.FAILED,
            resolved_at__lte=failed_cutoff,
        )
    ).delete()
    return deleted_by_model.get(SaleConfirmationAttempt._meta.label, 0)


def _lock_and_consume(year: int) -> ReceiptSequence:
    """Lock the year's sequence row and consume one number on it.

    Args:
        year: The calendar year (in the configured local timezone).

    Returns:
        The locked sequence, incremented by one (not yet saved).

    Raises:
        ReceiptSequence.DoesNotExist: If no row exists for the year yet.
    """
    sequence = ReceiptSequence.objects.select_for_update().get(year=year)
    sequence.last_number += 1
    return sequence


def _next_receipt_number(year: int) -> str:
    """Consume and return the next receipt number for ``year`` as YYYY-NNNNN.

    One ``ReceiptSequence`` row exists per calendar year; the row is locked
    with ``SELECT ... FOR UPDATE`` and incremented inside the enclosing
    transaction (ADR 0003). Because the lock is held until the outer
    transaction commits, concurrent registrations serialize on the row and
    every number is consumed exactly once, in order - matching how the
    Receipt is created in the same transaction (a rollback also rolls back
    the increment, so no number is ever burned).

    Args:
        year: The calendar year (in the configured local timezone).

    Returns:
        The formatted number, e.g. ``"2026-00042"``.
    """
    with transaction.atomic():
        try:
            sequence = _lock_and_consume(year)
        except ReceiptSequence.DoesNotExist:
            try:
                with transaction.atomic():
                    sequence = ReceiptSequence.objects.create(year=year, last_number=1)
            except IntegrityError:
                # A concurrent registration created the year's row first;
                # lock it and consume the next number on top of theirs.
                sequence = _lock_and_consume(year)
        sequence.save(update_fields=["last_number"])
        return f"{year:04d}-{sequence.last_number:05d}"


def modify_sale(
    *,
    sale: Sale,
    actor: User,
    items: list[SaleItemUpdate],
    expected_version: int | None = None,
) -> Sale:
    """Modify an existing Sale in place (mutable lifecycle, ADR 0005).

    The target state of the Sale is given as ``items``: existing SaleItems
    keep their frozen ``unit_price`` (BR-005) and may have their quantity
    changed, lines the Vendor no longer wants are removed, and Products may
    be added anew. New lines are priced at modification time via
    ``resolve_price`` with the current rules, so they reflect the price list
    as it is now, not as it was at registration.

    Corrections and new-unit operations are different acts (BR-024).
    Keeping an existing line, reducing its quantity or removing it is a
    correction: it is always allowed, even when the Product is inactive or
    has no current price and even when the Client is inactive, because it
    fixes an existing commitment. Increasing an existing line or adding a
    new one is a new-unit operation and requires an active Product, a
    current resolvable price for the Client and an active Client. An
    increased line keeps its frozen ``unit_price`` for every unit - the
    current price only permits the increase and never reprices the line -
    while a new line is priced at the current resolution. A modification
    that mixes a correction with a new-unit operation while the Client is
    inactive is rejected whole, so the Vendor never receives a partial edit.

    Removal is allowed but not to the point of emptiness: a Sale with no
    lines has no economic meaning, so the target must keep at least one.
    A previously deactivated Product already in the Sale stays available as
    historical content - it can be kept, reduced or removed, but not
    increased or re-added after removal, because that would be a new sale of
    a product that is no longer offered.

    The operation locks the Sale row for update, so a concurrent cancel or
    second modification serializes on the same row instead of clobbering
    each other, and recomputes the total from the resulting lines in whole
    pesos. On a genuine change the status moves to ``modified`` and
    ``version`` is incremented; submitting the identical state is a no-op
    that leaves both untouched, so a double submit cannot manufacture a
    change or an audit row. A genuine change also stamps ``updated_at``, the
    technical last-update timestamp; the no-op leaves it alone too. It is
    never the semantic record of who changed what - that remains the
    ``AuditLog`` row.

    ``expected_version`` is the optimistic-concurrency guard: the editing
    screen passes the ``version`` it read. If the stored version has moved
    on, this submission is based on data that no longer exists and is
    rejected rather than merged - silently overwriting would destroy the
    other edit. ``None`` skips the check for direct service callers.

    The Receipt is not regenerated: it is the immutable snapshot of the
    registered Sale (ADR 0003) and is intentionally left as the original
    document.

    While a Product's stock control is active, the edit additionally adjusts
    stock with the sign of the physical change (FR-038 / ADR 0016): a line
    that shrank or was dropped restocks its difference as a positive
    movement, a line added or grown deducts its own as a negative one, and a
    line nobody edited writes nothing at all. The adjustment runs inside this
    same transaction, after the Sale row lock (so the global lock order
    Client -> Sale -> StockLevel holds) and before the version bump, which is
    what makes the movements, the ``SALE_MODIFIED`` audit rows and the new
    version land together or not at all (BR-029). A modification whose
    increase exceeds the available stock is rejected as a whole by
    ``InsufficientStockError``, leaving the Sale's previous content, audit
    trail and version exactly as they were. Cancellation - the sibling use
    case - deliberately writes no movement: voiding a record never claims
    merchandise came back to the warehouse.

    Args:
        sale: The persisted Sale being modified.
        actor: The User performing the modification.
        items: The target lines. Existing SaleItems use ``item``; new lines
            use ``product``. A Product may appear at most once per Sale, so
            a ``product`` that collides with an already-present line raises
            ``ProductAlreadyInSaleError``.
        expected_version: The ``Sale.version`` the caller read, or ``None``
            to skip the stale-screen check.

    Returns:
        The modified, refreshed Sale (``status`` is ``modified`` and
        ``version`` incremented when a change was applied, unchanged
        otherwise).

    Raises:
        SaleOperationNotPermittedError: If ``actor`` does not effectively
            hold ``sales.update_own`` nor ``sales.update_all``.
        SaleNotOwnedByVendorError: If ``actor`` holds only the ``*_own``
            codename and is not the registering Vendor (BR-007 / FR-021).
        CannotModifyCancelledSaleError: If the Sale is already cancelled.
        SaleVersionConflictError: If ``expected_version`` does not match the
            stored version.
        EmptySaleItemsError: If ``items`` is empty.
        InvalidQuantityError: If any item quantity is not a positive int.
        QuantityAboveMaximumError: If any quantity exceeds the per-line cap.
        InactiveClientForModificationError: If the target increases a line
            or adds a Product while the Client is inactive (BR-024).
        InactiveProductForSaleError: If a new line, or an increase of an
            existing line, uses a deactivated Product.
        ProductAlreadyInSaleError: If a new ``product`` is already on the
            Sale.
        UnresolvablePriceError: If a new Product has no price for the
            Sale's Client (BR-006).
        UnresolvablePriceForIncreaseError: If an existing line is increased
            while its Product has no current price for the Client, even
            though the line itself keeps its frozen price.
        InsufficientStockError: If an added or increased line exceeds the
            available stock of a controlled Product; the whole modification
            is rejected and the Sale keeps its previous content and version
            (FR-038).
        StockContentionError: If a stock lock could not be taken (contention
            or deadlock); retryable (ADR 0016).
    """
    _require_sale_authorization(sale, actor, "update")
    _validate_quantities(items)

    with transaction.atomic():
        locked: Sale = Sale.objects.select_for_update().get(pk=sale.pk)
        if locked.status == Sale.Status.CANCELLED:
            raise CannotModifyCancelledSaleError()
        if expected_version is not None and expected_version != locked.version:
            raise SaleVersionConflictError(expected_version, locked.version)

        existing_items = {
            item.pk: item for item in locked.items.select_related("product").all()
        }
        # The whole target is classified and validated before the first
        # write: a rejected correction/new-unit mix can never leave an
        # earlier deletion or audit row behind (BR-024). The transaction
        # below is still what makes the stock and version writes atomic.
        plan = _plan_modification(locked, existing_items, items)
        if not plan.has_changes:
            return locked

        # The physical change each edited line implies, in the sign the
        # ledger records (positive = stock back on the shelf, negative =
        # stock leaving, FR-038). Lines nobody edited never land here, so
        # they cannot invent a movement.
        stock_changes: list[tuple[Product, int]] = []
        for removed_item in plan.removals:
            log_action(
                user=actor,
                action=AuditLog.Action.SALE_MODIFIED,
                entity_type=SALE_ENTITY_TYPE,
                entity_id=sale.pk,
                field=f"item.{removed_item.product_id}.removed",
                old_value=removed_item.quantity,
                new_value=None,
            )
            removed_item.delete()
            stock_changes.append((removed_item.product, removed_item.quantity))

        new_total = 0
        for change in plan.existing:
            item = change.item
            quantity = change.quantity
            if item.quantity != quantity:
                old_quantity = item.quantity
                item.quantity = quantity
                item.subtotal = item.unit_price * quantity
                item.save(update_fields=["quantity", "subtotal"])
                stock_changes.append((item.product, old_quantity - quantity))
                log_action(
                    user=actor,
                    action=AuditLog.Action.SALE_MODIFIED,
                    entity_type=SALE_ENTITY_TYPE,
                    entity_id=sale.pk,
                    field=f"item.{item.product_id}.quantity",
                    old_value=old_quantity,
                    new_value=quantity,
                )
            new_total += item.subtotal

        for addition in plan.additions:
            subtotal = addition.unit_price * addition.quantity
            new_total += subtotal
            SaleItem.objects.create(
                sale=locked,
                product=addition.product,
                quantity=addition.quantity,
                unit_price=addition.unit_price,
                subtotal=subtotal,
                **_product_snapshot(addition.product),
            )
            stock_changes.append((addition.product, -addition.quantity))
            log_action(
                user=actor,
                action=AuditLog.Action.SALE_MODIFIED,
                entity_type=SALE_ENTITY_TYPE,
                entity_id=sale.pk,
                field=f"item.{addition.product.pk}.quantity",
                old_value=None,
                new_value=addition.quantity,
            )
            log_action(
                user=actor,
                action=AuditLog.Action.SALE_MODIFIED,
                entity_type=SALE_ENTITY_TYPE,
                entity_id=sale.pk,
                field=f"item.{addition.product.pk}.unit_price",
                old_value=None,
                new_value=addition.unit_price,
            )

        # Stock joins this very transaction (ADR 0016). The Sale row is
        # already locked above, so the StockLevel locks follow the global
        # order (Client -> Sale -> StockLevel), and running before the
        # version bump makes the movements, the audit rows written while the
        # target state was applied, and the new version one atomic unit
        # (BR-029): a shortfall or a contention error rolls the whole edit
        # back, leaving the Sale exactly as it was.
        adjust_stock_for_sale_modification(
            sale=locked,
            changes=stock_changes,
            actor=actor,
        )

        locked.total = new_total
        locked.status = Sale.Status.MODIFIED
        locked.version += 1
        locked.save(update_fields=["total", "status", "version", "updated_at"])
    # Mutate the caller's object in place so callers holding the pre-lock
    # instance (e.g. a view's loaded model) observe the persisted state.
    sale.status = locked.status
    sale.total = locked.total
    sale.version = locked.version
    sale.updated_at = locked.updated_at
    return sale


def cancel_sale(
    *,
    sale: Sale,
    actor: User,
    reason: str,
    notes: str = "",
) -> Sale:
    """Cancel a Sale, moving it to the read-only ``cancelled`` state.

    A cancellation is a status change only: the Sale, its items, and its
    Receipt are never deleted (a cancelled Sale remains in history and its
    receipt number is never reused, ADR 0003). Cancelling an already
    cancelled Sale is a no-op (idempotent), so a double submit cannot raise.
    A real transition stamps ``updated_at``, the technical last-update
    timestamp; the repeated cancellation leaves it (and the version, and the
    audit trail) untouched. ``AuditLog`` stays the semantic record of who
    cancelled and when.

    It writes no stock movement of any kind, either (FR-038 / BR-029): the
    merchandise did not walk back into the warehouse because a record was
    voided, so the balance and the ledger stay exactly where the Sale left
    them. Restocking is always an explicit, audited physical operation of the
    Administrator - never a side effect of cancellation.

    A reason from a closed vocabulary is mandatory, and ``otro``
    additionally requires a note: a cancellation nobody can explain is not
    auditable, and the reason is what makes a later review of the numbers
    possible. The rule is enforced here, not only in the form, because the
    service is the authority.

    The Sale row is locked for update so a concurrent modification or second
    cancellation cannot race past this call, and the reason is validated
    under that lock. No ``expected_version`` is required: cancellation is not
    an edit of a stale form but a deliberate state change, and the locked
    re-read of the current status is what protects it.

    Args:
        sale: The persisted Sale being cancelled.
        actor: The User performing the cancellation.
        reason: One of ``Sale.CancellationReason``'s values.
        notes: Free-text explanation. Required when ``reason`` is ``otro``,
            ignored otherwise.

    Returns:
        The cancelled Sale.

    Raises:
        SaleOperationNotPermittedError: If ``actor`` does not effectively
            hold ``sales.cancel_own`` nor ``sales.cancel_all``.
        SaleNotOwnedByVendorError: If ``actor`` holds only the ``*_own``
            codename and is not the registering Vendor (BR-007 / FR-021).
        InvalidCancellationReasonError: If ``reason`` is outside the closed
            vocabulary or ``otro`` carries no note.
    """
    _require_sale_authorization(sale, actor, "cancel")

    with transaction.atomic():
        locked: Sale = Sale.objects.select_for_update().get(pk=sale.pk)
        if locked.status == Sale.Status.CANCELLED:
            # Idempotent replay: the row is already where this call would
            # put it, so nothing is written. Refresh the caller's object
            # from the locked row so it observes the stored contract even
            # when it was loaded before another request cancelled.
            sale.status = locked.status
            sale.cancel_reason = locked.cancel_reason
            sale.cancel_notes = locked.cancel_notes
            sale.version = locked.version
            sale.updated_at = locked.updated_at
            return sale
        if reason not in locked.CancellationReason.values:
            raise InvalidCancellationReasonError()
        clean_notes = notes.strip()
        if reason == Sale.CancellationReason.OTHER and not clean_notes:
            raise InvalidCancellationReasonError()

        previous_status = locked.status
        locked.status = Sale.Status.CANCELLED
        locked.cancel_reason = reason
        locked.cancel_notes = clean_notes
        locked.version += 1
        locked.save(
            update_fields=[
                "status",
                "cancel_reason",
                "cancel_notes",
                "version",
                "updated_at",
            ]
        )
        log_action(
            user=actor,
            action=AuditLog.Action.SALE_CANCELLED,
            entity_type=SALE_ENTITY_TYPE,
            entity_id=sale.pk,
            field="status",
            old_value=previous_status,
            new_value=Sale.Status.CANCELLED,
        )
        log_action(
            user=actor,
            action=AuditLog.Action.SALE_CANCELLED,
            entity_type=SALE_ENTITY_TYPE,
            entity_id=sale.pk,
            field="cancel_reason",
            old_value=None,
            new_value=reason,
        )
        if clean_notes:
            log_action(
                user=actor,
                action=AuditLog.Action.SALE_CANCELLED,
                entity_type=SALE_ENTITY_TYPE,
                entity_id=sale.pk,
                field="cancel_notes",
                old_value=None,
                new_value=clean_notes,
            )
    sale.status = locked.status
    sale.cancel_reason = locked.cancel_reason
    sale.cancel_notes = locked.cancel_notes
    sale.version = locked.version
    sale.updated_at = locked.updated_at
    return sale
