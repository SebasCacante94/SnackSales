"""Application services for the sales domain.

Use cases for sale registration, modification, cancellation, and receipt
generation live here. Services enforce business rules from docs/PRD.md and
never import HTTP-layer code.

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
from typing import Literal, TypedDict

from django.db import IntegrityError, transaction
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
    MAX_ITEM_QUANTITY,
    Receipt,
    ReceiptSequence,
    Sale,
    SaleItem,
)

SALE_ENTITY_TYPE = "sales.sale"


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
    Concurrent submissions with the same key are serialized by the unique
    constraint, and the loser reads back the winner's Sale.

    While a Product's stock control is active, this transaction additionally
    deducts each controlled line (ADR 0016): the ``StockLevel`` rows are locked
    by ascending Product id after the idempotency savepoint and before the
    receipt number, insufficient stock rejects the whole confirmation, and a
    Product without control is simply skipped. The deduction is the inventory
    domain's write; the sale transaction only hosts it so the Sale, its items,
    its Receipt and its stock can never disagree.

    Args:
        actor: The Vendor registering the sale (also recorded as the Sale's vendor).
        client: The Client receiving the sale (must be active).
        items: The requested product lines. A Product may appear at most
            once per Sale (DB ``unique_sale_product``); a duplicate raises
            ``IntegrityError``.
        idempotency_key: Key identifying this confirmation attempt, unique in
            the database. ``None`` skips the replay guard, which is what
            direct service callers and tests use.

    Returns:
        The newly created, already-persisted Sale (with items and receipt),
        or the previously created Sale when ``idempotency_key`` was replayed.

    Raises:
        SaleOperationNotPermittedError: If ``actor`` does not effectively
            hold ``sales.create``. The confirmation view maps this denial to
            HTTP 403 instead of letting it become a server error.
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

    if idempotency_key is not None:
        replayed = _find_replayed_sale(actor, idempotency_key)
        if replayed is not None:
            return replayed

    with transaction.atomic():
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
            # A concurrent confirmation with the same key won the race. The
            # savepoint rolled the failed INSERT back, so this transaction is
            # still usable and can read the committed winner.
            replayed = _find_replayed_sale(actor, idempotency_key)
            if replayed is None:
                raise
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
