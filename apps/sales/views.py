"""Presentation layer for the sales domain.

Views handle HTTP requests, call services, and render templates or
HTMX fragments. Business rules are delegated to services.py.
"""

from __future__ import annotations

import io
import uuid
from dataclasses import asdict, dataclass
from datetime import date, datetime, timedelta
from functools import reduce
from operator import or_
from typing import Any, TypedDict, cast
from urllib.parse import urlencode

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.db.models import Count, Max, Q, QuerySet, Sum
from django.http import (
    FileResponse,
    Http404,
    HttpRequest,
    HttpResponse,
    HttpResponseBadRequest,
    HttpResponseBase,
    HttpResponseForbidden,
    HttpResponseNotAllowed,
)
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.decorators import method_decorator
from django.views import View

from apps.accounts.models import User
from apps.accounts.navigation import (
    can_access_admin_dashboard,
    sidebar_groups_for,
)
from apps.accounts.permissions import (
    ViewDecorator,
    get_effective_permissions,
    has_permission,
    require_any_catalog_permission,
    require_catalog_permission,
)
from apps.audit.models import AuditLog
from apps.customers.models import Client
from apps.inventory.exceptions import InsufficientStockError, StockContentionError
from apps.inventory.presentation import VendorAvailability, vendor_availability
from apps.inventory.services import available_balances
from apps.pricing.exceptions import UnresolvablePriceError
from apps.pricing.services import (
    is_product_available_for_client,
    listing_for_client,
)
from apps.products.models import Product
from apps.sales.access import can_view_sale, sale_action_decision
from apps.sales.cart import (
    FOREIGN_CART_MESSAGE,
    SESSION_CART_KEY,
    cart_has_items,
    clear_cart,
    mark_recovery_copy_for_clearing,
    read_cart,
    read_owned_cart,
    take_recovery_copy_clear,
)
from apps.sales.cart_recovery import (
    ACCEPTED_PRICES_KEY,
    CART_CLIENT_KEY,
    CART_IDEMPOTENCY_KEY,
    CART_ITEM_SEQS_KEY,
    CART_ITEMS_KEY,
    CART_OWNER_KEY,
    CART_SAVED_AT_KEY,
    PRESENTED_PRICES_KEY,
    SALE_CART_LIFETIME,
    SALE_CART_RECOVERY_SCHEMA_VERSION,
    CartRecoveryError,
    RecoveryCopyExpiredError,
    parse_recovery_copy,
    recovery_snapshot,
    recovery_storage_key,
)
from apps.sales.exceptions import (
    CannotModifyCancelledSaleError,
    ConfirmationAttemptFailedError,
    ConfirmationAttemptNotOwnedError,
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
from apps.sales.exporting import (
    EXPORT_CONTENT_TYPES,
    EXPORT_WRITERS,
    export_rows,
)
from apps.sales.forms import (
    ITEM_QUANTITY_FIELD_PREFIX,
    REMOVE_ITEM_FIELD_PREFIX,
    AddedSaleLine,
    CancelSaleForm,
    ClientSearchForm,
    ModifySaleForm,
    ProductSearchForm,
    SaleLineForm,
    SalesExportForm,
    SalesFilterForm,
)
from apps.sales.models import (
    MAX_ITEM_QUANTITY,
    Sale,
    SaleConfirmationAttempt,
    SaleItem,
)
from apps.sales.modification_conflict import (
    MODIFICATION_FORM_STRUCTURE_FIELD,
    REAPPLY_CONFLICT_FIELD,
    ModificationConflict,
    ModificationConflictAddition,
    ModificationConflictError,
    ModificationConflictLine,
    ModificationFormStructureError,
    conflict_form_data,
    modification_conflict_is_expired,
    parse_modification_conflict,
    parse_modification_form_structure,
    serialize_modification_conflict,
    sign_modification_form_structure,
    structure_is_compatible,
)
from apps.sales.services import (
    SALE_ENTITY_TYPE,
    AttemptRecoveryOutcome,
    IncreaseBlockReason,
    SaleItemInput,
    SaleItemUpdate,
    addable_products_for_sale,
    begin_confirmation_attempt,
    blocking_confirmation_attempt,
    cancel_sale,
    current_price_for,
    fail_confirmation_attempt,
    modification_editability,
    modify_sale,
    recover_confirmation_attempt,
    register_sale,
    require_active_client,
    sale_cart_summary_for,
)
from core.local_day import local_day_end, local_day_start, local_day_window

SALES_VIEW_OWN_PERMISSION: list[ViewDecorator] = [
    login_required(login_url="accounts:login"),
    require_catalog_permission("sales.view_own"),
]

SALES_VIEW_ALL_PERMISSION: list[ViewDecorator] = [
    login_required(login_url="accounts:login"),
    require_catalog_permission("sales.view_all"),
]

#: Shared sale surfaces (detail, receipt, modify, cancel) are reachable with
#: either scope: ``*_own`` (a Vendor, then constrained to their own Sales by
#: ``_load_sale_for_actor`` / the services) or ``*_all`` (an Administrator,
#: any Sale, FR-021). The route name never encodes the role; the gate accepts
#: both scopes and the ownership decision stays in the view/service.
SALES_VIEW_SHARED_PERMISSION: list[ViewDecorator] = [
    login_required(login_url="accounts:login"),
    require_any_catalog_permission("sales.view_own", "sales.view_all"),
]

SALES_UPDATE_SHARED_PERMISSION: list[ViewDecorator] = [
    login_required(login_url="accounts:login"),
    require_any_catalog_permission("sales.update_own", "sales.update_all"),
]

SALES_CANCEL_SHARED_PERMISSION: list[ViewDecorator] = [
    login_required(login_url="accounts:login"),
    require_any_catalog_permission("sales.cancel_own", "sales.cancel_all"),
]

SALES_CREATE_PERMISSION: list[ViewDecorator] = [
    login_required(login_url="accounts:login"),
    require_catalog_permission("sales.create"),
]

#: The recovery screen resolves an attempt and, when it produced one, shows
#: its Sale. It is reachable with any of the capabilities the flow itself
#: relies on: registering (``sales.create``), seeing one's own Sales
#: (``sales.view_own``) or seeing every Sale (``sales.view_all``). The
#: attempt remains actor-scoped and the confirmed Sale is still loaded
#: through ``_load_sale_for_actor``, so this gate broadens nothing: it only
#: avoids trapping an actor whose create permission was revoked while an
#: unresolved attempt still exists.
SALES_RECOVERY_PERMISSION: list[ViewDecorator] = [
    login_required(login_url="accounts:login"),
    require_any_catalog_permission("sales.create", "sales.view_own", "sales.view_all"),
]

#: Session slot holding the last modification rejected for a stale version
#: (ticket 10). It is form state, not a draft Sale: at most one attempt exists
#: per session and a new conflict replaces the previous one. The value is
#: written and read only through the helpers below, so the 30-minute lifetime
#: and the owner/sale scoping are decided in one place.
SESSION_MODIFICATION_CONFLICT_KEY = "sale_modification_conflict"

#: Shown when the review/reopen routes are reached with no live attempt: it
#: expired, was discarded, or was already applied.
NO_MODIFICATION_CONFLICT_MESSAGE = (
    "No hay un intento de modificación pendiente para esta venta."
)

#: The explicit discard was completed.
MODIFICATION_CONFLICT_DISCARDED_MESSAGE = "Descartaste el intento de modificación."

#: Why a live attempt cannot be prefilled. The review screen states one of
#: these instead of offering a form that would silently mix states.
MODIFICATION_CONFLICT_CANCELLED_MESSAGE = (
    "La venta fue anulada después de tu intento, así que ya no se puede reaplicar."
)
MODIFICATION_CONFLICT_INCOMPATIBLE_MESSAGE = (
    "La estructura de líneas de la venta cambió y tu intento ya no encaja en "
    "el estado actual."
)
MODIFICATION_CONFLICT_NEW_LINE_MESSAGE = (
    "La venta recibió una línea nueva después de que preparaste el intento. "
    "Tu intento se conserva, pero no se precarga para no mezclar estados."
)
MODIFICATION_CONFLICT_MISSING_PRODUCT_MESSAGE = (
    "Uno de los productos que agregaste ya no está disponible, así que el "
    "intento no se puede reaplicar."
)

# The cart's session slot, its accessors and the "copy is spent" flag live in
# ``apps.sales.cart``. The field names shared with the local recovery copy - the
# owner stamp (US 61-63), the accepted-price reference and the presented-price
# snapshot (ticket 06 US 39-47) - live in ``apps.sales.cart_recovery``, so the
# server cart and the ``localStorage`` mirror cannot drift apart.

#: The POST field carrying the Vendor's explicit acceptance of the prices the
#: difference block showed. Its presence means "register with those"; it is a
#: decision, never a price - the amounts themselves are always resolved by
#: the domain, never read from the request.
ACCEPT_PRICES_FIELD = "accept_prices"

#: What the Vendor is told when a confirmation is stopped by a price change.
#: The redirect that carries it re-renders the workspace, where the
#: per-product differences and the updated total are shown in full.
PRICE_CHANGED_MESSAGE = (
    "Algunos precios de la venta cambiaron desde que la armaste. "
    "Revisa las diferencias y acepta los precios actuales para registrarla."
)

#: Session field recording the primary key (as text) of the Sale a
#: confirmation just registered, written by the very same session write that
#: retires the cart (ticket 07 US 53-55). It is the second of the two
#: complementary recovery routes: when the session *did* persist the cart is
#: gone, so the idempotency key alone cannot be reached again - this marker
#: lets the retried confirmation redirect to the Sale's receipt instead of
#: silently parking the Vendor at the start of the flow, which reads as a
#: failure that never happened. It is a pointer for the Vendor who registered
#: that Sale, never a credential: it is only ever honoured when the Sale it
#: names belongs to the User in session.
LAST_CONFIRMED_SALE_KEY = "last_confirmed_sale_id"

#: What the Vendor is told when a retried confirmation finds the Sale it
#: already registered. Deliberately an informational success, not an error:
#: the sale *did* happen, and the redirect shows its receipt.
RECOVERED_SALE_MESSAGE = "Tu última venta ya quedó registrada. Este es su comprobante."

#: What the receipt says after a confirmation succeeded (UIX-069). It is
#: queued by the confirmation and consumed by the receipt page in the very
#: next response, so it can never surface on a later screen where it would no
#: longer describe what the Vendor is looking at.
SALE_REGISTERED_MESSAGE = "Venta registrada correctamente."

#: What the Administrator is told after a real modification lands (UIX-072).
#: It is queued by the modify POST and consumed by the sale detail in the very
#: next response, so it never describes a later screen.
SALE_MODIFIED_MESSAGE = "La venta fue modificada."

#: How long a screen's success banner stays before it fades out (UIX-069 /
#: UIX-072 / UIX-120). Screens that own a transient acknowledgement - the
#: receipt and both sale details - set this in their context: success fades,
#: errors and warnings stay, and every message is closable immediately.
SCREEN_MESSAGE_AUTO_DISMISS_MS = 4000

#: What the Vendor is told when a confirmation arrives with nothing to
#: confirm and no registered Sale to recover. Absorbing that into a silent
#: redirect is exactly the dishonesty this ticket removes, so it is stated.
NO_SALE_IN_PROGRESS_MESSAGE = (
    "No hay ninguna venta en curso. Selecciona un cliente para registrar una venta."
)

#: What the Vendor is told when a confirmation hits a rejected attempt that is
#: not a business-rule refusal (a key belonging to another User, or an attempt
#: that vanished between its creation and the registration call). Deliberately
#: generic: nothing about the other User's confirmation may leak through it.
CONFIRMATION_ATTEMPT_REJECTED_MESSAGE = (
    "No se pudo confirmar la venta. Intenta de nuevo."
)

#: What the Vendor is told when the in-progress cart somehow carries no
#: selected Client. There is no Sale to recover here - the cart was never
#: confirmable - so the answer points at the missing step instead.
CART_WITHOUT_CLIENT_MESSAGE = "Selecciona un cliente para registrar la venta."

#: What the Vendor is told when a confirmation left an unresolved result.
#: Only a pending attempt blocks another sale: its original request may still
#: be running, so the recovery screen is where the answer becomes visible.
#: A confirmed attempt is final and never blocks (UIX-070).
CONFIRMATION_BLOCK_MESSAGE = (
    "Tienes una confirmación de venta sin resolver. Revisa su resultado antes "
    "de iniciar otra venta."
)

#: What the Vendor is told after discarding the Home's in-progress cart. The
#: sentence confirms the draft is gone without implying a registered Sale was
#: touched.
ACTIVE_CART_DISCARDED_MESSAGE = "Venta en curso descartada."

#: What a direct POST to the discard endpoint says when there was no live
#: draft to clear. The Home only renders the action when the cart exists, so
#: this answers a stale tab or a manual request without inventing work.
NO_ACTIVE_CART_MESSAGE = "No hay una venta en curso para descartar."

#: What the Vendor is told when the explicit restore succeeds. It states the
#: two conditions the server will re-check rather than promising the copied
#: amounts are still current: prices and stock are revalidated before the
#: confirmation can register anything (ADR 0017).
RECOVERY_COPY_RESTORED_MESSAGE = (
    "Recuperamos la venta guardada en este dispositivo. Revisa los precios y "
    "las existencias antes de confirmarla."
)

#: What the Vendor is told when a restore is refused because the server still
#: holds a cart. The server cart wins: the local copy is only a mirror of a
#: lost session, never an override of live work.
RECOVERY_COPY_SERVER_CART_MESSAGE = (
    "Ya tienes una venta en curso. El carrito del servidor es el que vale."
)

#: What the Vendor is told when the copy is well-formed but past its 12-hour
#: window. Stated separately from a malformed copy because the Vendor's loss
#: is different: the work aged out, it was not corrupted.
RECOVERY_COPY_EXPIRED_MESSAGE = (
    "La venta guardada en este dispositivo venció. Inicia una nueva venta."
)

#: What the Vendor is told when the copy fails structural validation. The
#: sentence stays generic on purpose: the payload is untrusted and nothing
#: about its contents (or another User's values) may be echoed back.
RECOVERY_COPY_INVALID_MESSAGE = (
    "No se pudo recuperar la venta guardada. Inicia una nueva venta."
)

#: Sales per page on ``/mis-ventas/``. The same 25 the table lists share
#: (UIX-091): enough to scan a page, few enough that the endpoint does not
#: return a Vendor's whole history on every GET.
MY_SALES_PAGE_SIZE = 25

#: Sales per page on the Administrator's Ventas list. It shares the table
#: standard (UIX-091) and paginates before the table reaches the browser, so
#: a growing history never renders in one response.
ADMIN_SALES_LIST_PAGE_SIZE = 25

#: The relative periods the date chips offer. ``all`` is the absence of a time
#: axis, not a separate query: the other filters still apply.
PERIOD_CHOICES: tuple[tuple[str, str], ...] = (
    ("today", "Hoy"),
    ("week", "Esta semana"),
    ("month", "Este mes"),
    ("all", "Todas"),
)

#: Default period: no time axis, so the Vendor sees everything they sold until
#: they narrow it down.
DEFAULT_PERIOD = "all"

#: How many recent clients the empty-search state offers (US 12): enough to
#: cover the stores a route repeats, few enough to be one thumb-scroll.
RECENT_CLIENTS_LIMIT = 5

#: The create screen's shell title. The step's own heading names the action it
#: is asking for (BUG-036 / UIX-036); the shell keeps the flow's short name
#: because it survives the HTMX swap that reveals the product workspace.
SALE_CREATE_PAGE_TITLE = "Nueva venta"

#: Status chips reuse ``Sale.Status`` values and their model labels, so the
#: chip says exactly what the card badge on the row below it says.
SALE_STATUS_CHOICES: tuple[tuple[str, str], ...] = (
    ("", "Todas"),
    *((status.value, status.label) for status in Sale.Status),  # pyright: ignore[reportAssignmentType]
)

#: What the modify screen tells the Vendor about a line it cannot increase.
#: Each sentence names the reason; the corrections that remain are appended
#: by ``_increase_block_message`` because removing the last line is rejected
#: by the "at least one product" rule. The classification is the service's
#: (``modification_editability``); this mapping only translates it.
INCREASE_BLOCK_REASONS: dict[IncreaseBlockReason, str] = {
    "client_inactive": "No puedes aumentar: el cliente está inactivo.",
    "product_inactive": "No puedes aumentar: el producto está inactivo.",
    "price_unavailable": (
        "No puedes aumentar: no tiene precio vigente para este cliente."
    ),
}


def _increase_block_message(
    reason: IncreaseBlockReason,
    *,
    can_remove: bool,
) -> str:
    """Compose the line-level explanation for a non-increasable line.

    A Sale must always keep at least one line, so the screen must not offer
    removal on its only line. ``can_remove`` is true only when another line
    survives; otherwise the correction sentence names keeping and reducing.
    """
    corrections = (
        "Puedes mantener, reducir o quitar esta línea."
        if can_remove
        else (
            "Puedes mantener o reducir esta línea; la venta debe conservar "
            "al menos un producto."
        )
    )
    return f"{INCREASE_BLOCK_REASONS[reason]} {corrections}"


def _inactive_client_modification_message(*, can_remove: bool) -> str:
    """Compose the whole-screen consequence of an inactive Client (BR-024).

    Stated once, while each line still says why it cannot grow. The removal
    clause follows the same "at least one product" rule as the line messages.
    """
    corrections = (
        "Solo puedes mantener, reducir o quitar las líneas existentes;"
        if can_remove
        else "Solo puedes mantener o reducir la línea existente;"
    )
    return (
        f"El cliente está inactivo. {corrections} no puedes aumentar "
        "cantidades ni agregar productos."
    )


def _shell_context(
    request: HttpRequest,
    active_nav: str,
    page_title: str,
) -> dict[str, Any]:
    """Build the Application Shell context for a full-page render."""
    user = cast(User, request.user)
    return {
        "sidebar_nav": sidebar_groups_for(user),
        "active_nav": active_nav,
        "page_title": page_title,
    }


def _is_htmx(request: HttpRequest) -> bool:
    """Return whether the request is an HTMX (partial-page) request.

    Django-htmx sets ``request.htmx`` but django-stubs does not type the
    attribute on ``HttpRequest``; reading the ``HX-Request`` header directly
    is both mypy-clean and the middleware's own source of truth.
    """
    return request.headers.get("HX-Request") == "true"


def _confirmation_result_url(attempt: SaleConfirmationAttempt) -> str:
    """Return the recovery screen URL for one attempt."""
    return reverse("sales:resolve_confirmation", args=[attempt.pk])


def _confirmation_block_response(
    request: HttpRequest, attempt: SaleConfirmationAttempt
) -> HttpResponse:
    """Refuse a sale-flow interaction while an attempt remains unresolved.

    The block belongs to the attempt, not to the route: an unresolved
    confirmation means no new Sale may start or be confirmed (ADR 0017), so
    every cart-writing surface answers with the same destination. An HTMX
    request gets ``HX-Redirect`` because a 302 would be followed as an AJAX
    GET and its full page swapped into a fragment target; a plain form gets a
    normal redirect. Both routes queue the explanation so the recovery screen
    can state why the Vendor was sent there.
    """
    messages.info(request, CONFIRMATION_BLOCK_MESSAGE)
    return _full_page_redirect(request, _confirmation_result_url(attempt))


def _full_page_redirect(request: HttpRequest, url: str) -> HttpResponse:
    """Send every caller to ``url`` as a full page, never as an htmx swap.

    A 302 is transparent to htmx: it follows the redirect and replaces only
    ``#main-content``, leaving the sidebar rendered from the state that existed
    before the request. That is harmless for a screen whose draft state is
    re-synchronized out of band, and wrong for a terminal transition - the
    receipt of a confirmed Sale, or the recovery screen that refuses a new
    one - where the shell must be rebuilt from the session that was just
    changed. ``HX-Redirect`` makes the browser perform that full GET.
    """
    if _is_htmx(request):
        response = HttpResponse("")
        response["HX-Redirect"] = url
        return response
    return redirect(url)


def _blocked_by_confirmation(request: HttpRequest) -> HttpResponse | None:
    """Return the block response when an unresolved attempt exists, else None.

    Every sale-flow entry point that may start or confirm a Sale asks this
    one question before touching the cart. Keeping the question here means
    the surfaces cannot drift on which attempts block, and a caller that gets
    a response simply returns it.
    """
    blocked = blocking_confirmation_attempt(cast(User, request.user))
    if blocked is None:
        return None
    return _confirmation_block_response(request, blocked)


class _CartLineView(TypedDict):
    """A cart line used for display: product, quantity, prices, and subtotal.

    ``seq`` is the per-line edit sequence the cart stored for this Product
    (0 when no request has ever stamped it): the browser bumps it on every
    quantity edit so the server can tell a newer request from a slower one
    that arrived out of order.
    """

    product: Product
    quantity: int
    unit_price: int
    subtotal: int
    seq: int


class _CartLineDisplayView(_CartLineView):
    """A cart line plus the informational stock figures (S10).

    ``availability`` is the balance the inventory read returned together with
    the units still addable to *this* line, or None for a Product not under
    active control (the screen then shows no figure at all). ``step_limit``
    is the highest quantity the input and the ``+`` control may submit: the
    real balance when it is known (at least 1, so an existing line can always
    be corrected), or ``MAX_ITEM_QUANTITY`` when it is not. It is never a
    reservation: the confirmation remains the authority if stock moved since
    the read.
    """

    availability: VendorAvailability | None
    step_limit: int


class _CartSummaryView(TypedDict):
    """A display-ready summary of the in-progress sale cart."""

    client: Client
    lines: list[_CartLineView]
    total: int
    unavailable: list[Product]


class _CartDisplaySummaryView(TypedDict):
    """A cart summary carrying the informational stock figures.

    Rendered by the surfaces that actually draw the cart; the summaries built
    for validation (the confirmation) never pay the inventory read.
    ``item_count`` is what the persistent bottom bar announces: every Product
    still in the cart, including one flagged as unavailable, because the bar
    must not claim a smaller order than the session holds (UIX-039).
    """

    client: Client
    lines: list[_CartLineDisplayView]
    total: int
    unavailable: list[Product]
    item_count: int


class _PriceDifferenceView(TypedDict):
    """One cart line whose accepted price no longer matches the current one.

    ``previous`` is the accepted reference - the price this line last showed
    the Vendor - and ``current`` is what the domain resolves now. Both are
    whole COP integers: the block is a presentation of two already-resolved
    amounts, never a computation of its own.
    """

    product: Product
    previous: int
    current: int


def _get_cart(request: HttpRequest) -> dict[str, Any] | None:
    """Return the live in-progress Sale Cart from the session, or None.

    The accessor is the shared ``apps.sales.cart.read_cart``: every
    agent-facing view reads through it, so the shape, the 12-hour lifetime
    (ADR 0017) and the expiry discard have one definition. A cart whose
    timestamp is missing or unreadable cannot prove its age, so it is
    discarded too rather than granted a fresh window.
    """
    return read_cart(request.session)


def _stored_line_seq(cart: dict[str, Any], product_pk: Any) -> int:
    """Return the edit sequence already applied to one cart line.

    A line no request has ever stamped reads 0, which every real request
    outranks - the browser's per-line counter starts at 1 - so a fresh line
    is never mistaken for a stale one. Session values are read defensively:
    a line left by an older session shape must not crash the screen.
    """
    seqs = cart.get("item_seqs")
    if not isinstance(seqs, dict):
        return 0
    value = seqs.get(str(product_pk), 0)
    return value if isinstance(value, int) else 0


def _requested_line_seq(request: HttpRequest) -> int | None:
    """Return the per-line edit sequence a submission carries, else None.

    The cart's quantity controls stamp every edit with a counter the server
    compares against the one it already applied, so an out-of-order request
    resolves to the last quantity requested. A removal changes no quantity
    and has no form to validate the value, so it is parsed defensively and
    anything unusable is treated as "no sequence".
    """
    raw = request.POST.get("seq", "")
    return int(raw) if raw.isdigit() else None


def _ensure_idempotency_key(cart: dict[str, Any]) -> str:
    """Return the cart's idempotency key, minting one when it has none.

    The key lives with the cart rather than in the submitted form: a Vendor
    whose confirmation POST is retried (double tap, flaky connection, a
    refresh) sends the same key and gets the already-registered Sale back
    instead of a second one. It is minted when the cart is first persisted -
    before any confirmation can be sent - rather than at confirmation time,
    so two confirmations that race before either response has been written
    already carry the same key. The key is reused for every retry of that
    cart and disappears with the cart.

    Args:
        cart: The cart about to be persisted or read, mutated in place when a
            key has to be minted.

    Returns:
        The cart's idempotency key.
    """
    key = cart.get("idempotency_key")
    if not isinstance(key, str) or not key:
        key = uuid.uuid4().hex
        cart["idempotency_key"] = key
    return key


def _set_cart(request: HttpRequest, cart: dict[str, Any]) -> None:
    """Persist the in-progress sale cart into the session.

    Every persisted cart carries an idempotency key, so a confirmation always
    has one to send even if the cart was created before this cart was
    confirmed for the first time. It also carries the moment of this save:
    the cart's own 12-hour lifetime is measured from its last confirmed
    server write, not from the session's configured duration (ADR 0017).
    """
    _ensure_idempotency_key(cart)
    cart[CART_SAVED_AT_KEY] = timezone.now().isoformat()
    request.session[SESSION_CART_KEY] = cart
    request.session.modified = True


def _clear_cart(request: HttpRequest) -> None:
    """Remove the in-progress cart from the session, retiring its key."""
    clear_cart(request.session)


def _mark_recovery_copy_for_clearing(request: HttpRequest) -> None:
    """Mark the browser's recovery copy as spent by a deliberate reset."""
    mark_recovery_copy_for_clearing(request.session)


def _take_recovery_copy_clear(request: HttpRequest) -> bool:
    """Consume the "copy is spent" flag, returning whether this page carries it."""
    return take_recovery_copy_clear(request.session)


def _load_modification_conflict(
    request: HttpRequest,
    sale: Sale,
    *,
    now: datetime | None = None,
) -> ModificationConflict | None:
    """Return the live attempt for ``sale``, dropping an unusable one.

    A malformed payload, another User's attempt or an expired one is consumed
    on read, because none of them may ever be prefilled. A valid attempt for a
    *different* Sale is left untouched: visiting another Sale's conflict screen
    must not destroy work that is still usable elsewhere.

    Expiry is lazy - the session has no clock - but every read checks it, so
    an attempt can never be reapplied after its 30-minute window.
    """
    raw = request.session.get(SESSION_MODIFICATION_CONFLICT_KEY)
    if raw is None:
        return None
    try:
        conflict = parse_modification_conflict(raw)
    except ModificationConflictError:
        request.session.pop(SESSION_MODIFICATION_CONFLICT_KEY, None)
        request.session.modified = True
        return None
    if conflict.owner_id != cast(User, request.user).pk:
        request.session.pop(SESSION_MODIFICATION_CONFLICT_KEY, None)
        request.session.modified = True
        return None
    if conflict.sale_id != sale.pk:
        return None
    if modification_conflict_is_expired(conflict, now=now):
        request.session.pop(SESSION_MODIFICATION_CONFLICT_KEY, None)
        request.session.modified = True
        return None
    return conflict


def _persist_modification_conflict(
    request: HttpRequest,
    sale: Sale,
    *,
    submitted_version: int,
    lines: list[ModificationConflictLine],
    added: list[ModificationConflictAddition],
    now: datetime | None = None,
) -> ModificationConflict:
    """Persist a target state as the session's one live attempt."""
    conflict = ModificationConflict(
        sale_id=sale.pk,
        owner_id=cast(User, request.user).pk,
        submitted_version=submitted_version,
        stored_at=now if now is not None else timezone.now(),
        lines=tuple(lines),
        added=tuple(added),
    )
    request.session[SESSION_MODIFICATION_CONFLICT_KEY] = (
        serialize_modification_conflict(conflict)
    )
    request.session.modified = True
    return conflict


def _store_modification_conflict(
    request: HttpRequest,
    sale: Sale,
    form: ModifySaleForm,
    *,
    now: datetime | None = None,
) -> ModificationConflict:
    """Persist the rejected target state, replacing any previous attempt.

    Only called after ``ModifySaleForm`` reported valid, so the quantities,
    removals and added Products are exactly what the Vendor submitted. The
    price reference of a new line is the one the form carries at this point -
    after an accepted price difference has already been adopted - so reopening
    does not ask the Vendor to accept the same prices again.
    """
    lines = [
        ModificationConflictLine(
            item_id=item.pk,
            product_id=item.product_id,
            quantity=form.cleaned_data[f"{ITEM_QUANTITY_FIELD_PREFIX}{item.pk}"],
            removed=form.is_removed(item),
        )
        for item in form.existing_items
    ]
    added = [
        ModificationConflictAddition(
            product_id=entry["product_pk"],
            quantity=entry["quantity"],
            price=entry["price"],
        )
        for entry in form.cleaned_data["added_products"]
    ]
    return _persist_modification_conflict(
        request,
        sale,
        submitted_version=form.cleaned_data["version"],
        lines=lines,
        added=added,
        now=now,
    )


def _signed_form_structure(
    sale: Sale,
    form: ModifySaleForm,
    user: User,
) -> str:
    """Sign the lines and hidden version this exact render is showing.

    The token is regenerated on every render, including the re-render after a
    rejected POST. That is what keeps it describing what the Vendor saw rather
    than an older structure that is no longer on screen.
    """
    raw_version = form["version"].value()
    try:
        version = int(raw_version)
    except (TypeError, ValueError):
        return ""
    if version < 1 or not form.existing_items:
        return ""
    return sign_modification_form_structure(
        sale_id=sale.pk,
        owner_id=user.pk,
        version=version,
        item_ids=[item.pk for item in form.existing_items],
    )


def _submitted_line_quantity(raw: object) -> int | None:
    """Parse a submitted quantity for a rendered line that no longer exists.

    Current lines are validated by their own form field. This helper covers the
    one remaining gap: a line the signed render proves was on screen but that
    the other edit has since deleted, so the bound form no longer declares its
    field. Its submitted value still has to prove the form was complete.
    """
    if not isinstance(raw, str):
        return None
    try:
        value = int(raw)
    except (TypeError, ValueError):
        return None
    return value if 1 <= value <= MAX_ITEM_QUANTITY else None


def _store_stale_structure_conflict(
    request: HttpRequest,
    sale: Sale,
    form: ModifySaleForm,
    *,
    now: datetime | None = None,
) -> ModificationConflict | None:
    """Keep an invalid stale submission only when the render proves why it failed.

    This is the narrow bridge between a form that cannot pass validation and the
    Modification Conflict Attempt. It never guesses a target: the signed token
    must prove which SaleItems were on screen, every rendered field must have
    arrived with a valid quantity, and the only form errors may be the required
    fields of lines that appeared after that render. Anything else - no token,
    a tampered token, a missing rendered field, an empty or invalid value, a
    non-field error - returns ``None`` so the caller keeps the ordinary inline
    error path and no attempt is created.
    """
    if not form.errors:
        return None
    submitted_version = form.cleaned_data.get("version")
    if not isinstance(submitted_version, int) or submitted_version == sale.version:
        return None
    try:
        structure = parse_modification_form_structure(
            form.data.get(MODIFICATION_FORM_STRUCTURE_FIELD)
        )
    except ModificationFormStructureError:
        return None
    user = cast(User, request.user)
    if structure.sale_id != sale.pk or structure.owner_id != user.pk:
        return None
    if structure.version != submitted_version:
        return None

    current_items = form.existing_items
    current_by_id = {item.pk: item for item in current_items}
    added_item_ids = set(current_by_id) - structure.item_ids
    if not added_item_ids:
        return None
    expected_errors = {
        f"{ITEM_QUANTITY_FIELD_PREFIX}{item_id}" for item_id in added_item_ids
    }
    if set(form.errors) != expected_errors:
        return None

    for item_id in structure.item_ids:
        field_name = f"{ITEM_QUANTITY_FIELD_PREFIX}{item_id}"
        if field_name not in form.data:
            return None
        if item_id in current_by_id:
            if not isinstance(form.cleaned_data.get(field_name), int):
                return None
        elif _submitted_line_quantity(form.data.get(field_name)) is None:
            return None

    for item_id in added_item_ids:
        if f"{ITEM_QUANTITY_FIELD_PREFIX}{item_id}" in form.data:
            return None

    lines = [
        ModificationConflictLine(
            item_id=item.pk,
            product_id=item.product_id,
            quantity=form.cleaned_data[f"{ITEM_QUANTITY_FIELD_PREFIX}{item.pk}"],
            removed=form.is_removed(item),
        )
        for item in current_items
        if item.pk in structure.item_ids
    ]
    added = [
        ModificationConflictAddition(
            product_id=entry["product_pk"],
            quantity=entry["quantity"],
            price=entry["price"],
        )
        for entry in form.cleaned_data.get("added_products", [])
    ]
    if not lines and not added:
        return None
    return _persist_modification_conflict(
        request,
        sale,
        submitted_version=submitted_version,
        lines=lines,
        added=added,
        now=now,
    )


def _clear_modification_conflict(
    request: HttpRequest,
    *,
    sale_id: uuid.UUID | None = None,
) -> bool:
    """Consume the stored attempt, optionally only when it belongs to ``sale_id``.

    A success, an explicit discard and expiry are the only ways an attempt
    stops existing. Passing ``sale_id`` keeps a successful edit of one Sale
    from throwing away an unrelated attempt kept for another Sale; a malformed
    payload is dropped regardless, since it can never be used.
    """
    raw = request.session.get(SESSION_MODIFICATION_CONFLICT_KEY)
    if raw is None:
        return False
    if sale_id is not None:
        try:
            stored = parse_modification_conflict(raw)
        except ModificationConflictError:
            stored = None
        if stored is not None and stored.sale_id != sale_id:
            return False
    request.session.pop(SESSION_MODIFICATION_CONFLICT_KEY, None)
    request.session.modified = True
    return True


def _cart_recovery_snapshot(request: HttpRequest) -> dict[str, Any] | None:
    """Return the server snapshot a cart render may mirror locally.

    The snapshot is built from the persisted cart, never from the request or
    from the rendered DOM: that is what makes the local copy represent the
    last state the server confirmed rather than an edit whose response was
    lost (ADR 0017). It is written into the response by the cart fragment,
    and the shell's script is what copies it to ``localStorage``.
    """
    cart = _get_cart(request)
    if cart is None:
        return None
    return recovery_snapshot(cart, owner_id=str(cast(User, request.user).pk))


def _cart_recovery_storage_key(request: HttpRequest) -> str:
    """Return the per-User ``localStorage`` key the snapshot is written to."""
    return recovery_storage_key(cast(User, request.user).pk)


def _retire_confirmation_key(request: HttpRequest) -> None:
    """Give the kept cart a fresh key after its attempt reached a terminal state.

    A definitive rejection marks the attempt ``failed`` and a late original
    aborts on a failed attempt, so the key must not be reused: reusing it
    would hit the same terminal row forever. The cart itself is preserved so
    the Vendor can adjust quantities and retry; only its key is replaced, and
    the next confirmation mints a new attempt.
    """
    cart = _get_cart(request)
    if cart is None:
        return
    cart["idempotency_key"] = ""
    _set_cart(request, cart)


def _fail_attempt_after_rejection(
    request: HttpRequest,
    idempotency_key: str,
) -> None:
    """Mark the attempt failed after a definitive domain rejection.

    Runs in its own transaction, after ``register_sale`` rolled its sale
    transaction back, exactly as ADR 0017 separates a definitive rejection
    from the attempt's resolution. Missing or foreign attempts are swallowed
    here: the Vendor already receives the rejection that matters, and this is
    operational bookkeeping, not a second error surface.
    """
    try:
        fail_confirmation_attempt(
            actor=cast(User, request.user),
            idempotency_key=idempotency_key,
        )
    except (
        ConfirmationAttemptRequiredError,
        ConfirmationAttemptNotOwnedError,
    ):
        return


def _forget_last_confirmed_sale(request: HttpRequest) -> None:
    """Drop the recovery reference left by the previous registration.

    The marker describes one registered Sale and nothing else; it is dropped
    when a new sale starts (so an old receipt can never be resurrected as the
    answer to a new attempt) and when it turns out to be unusable (a Sale
    that no longer exists, belongs to somebody else, or a value that is not
    an identifier at all).

    "A new sale starts" means exactly two things, both deliberate: the
    receipt's "Nueva venta" action (``VendorStartNewSaleView``, ticket 08)
    and the birth of a cart in ``_select_client_in_cart``. Opening or
    reloading the registration screen is neither - a GET is navigation, not
    the Vendor declaring the previous registration finished - which is what
    keeps the reference alive for a retry after any amount of browsing
    (US 55).
    """
    request.session.pop(LAST_CONFIRMED_SALE_KEY, None)
    request.session.modified = True


def _finish_sale(request: HttpRequest, sale: Sale) -> None:
    """Retire the cart and record the recovery reference in one session write.

    The two facts are written together, on purpose: they must not be able to
    diverge. Both persisted is the ordinary success - the next confirmation
    with no cart recovers ``sale``'s receipt; neither persisted is the
    "process died before the session was saved" case, where the cart - key
    included - is still armed and the service's idempotency answers the
    replay with this very same Sale. A half-written state (marker without the
    close, or close without the marker) is the one that could strand the
    Vendor, so it is not a state this code can produce.

    The recovery reference is deliberately not spent here or by the redirect
    that consumes it: it survives repeated retries until a new sale starts
    (US 55-56).

    The close goes through ``_clear_cart`` so the key-retiring rule has one
    home; both mutations land in the single session write the response
    produces, which is what keeps the pair indivisible.
    """
    _clear_cart(request)
    request.session[LAST_CONFIRMED_SALE_KEY] = str(sale.pk)
    request.session.modified = True


def _recovery_sale(request: HttpRequest) -> Sale | None:
    """Return the Sale a retried confirmation may recover, else None.

    The marker is only honoured for a Sale the User in session registered
    (US 54): the query is scoped to that Vendor, so a marker planted in
    somebody else's session - or one naming a Sale that no longer exists -
    cannot reveal or recover a Sale that is not theirs. An unusable marker is
    dropped rather than kept as a permanent trap, and a malformed value
    simply reads as "nothing to recover" instead of raising.

    This is deliberately not ``_load_sale_for_actor``: that helper answers
    "may this User open the Sale named by this *URL*?" with a 404, which is
    right when the identifier arrived from outside and may belong to
    somebody else. Here the identifier was minted by this same User's own
    confirmation and found in their own session, and the caller is a POST
    being retried: failing loudly would turn a lost response into an error
    page, so an unusable value must instead read as "nothing to recover"
    and be cleared. The ownership scope itself is the same question asked
    of a different input - hence a Vendor-scoped filter, never a blind
    ``Sale.objects.get``.

    Returns:
        The registered Sale to send the Vendor to, or None when there is
        nothing this User may recover.
    """
    raw = request.session.get(LAST_CONFIRMED_SALE_KEY)
    if not isinstance(raw, str) or not raw:
        return None
    try:
        pk = uuid.UUID(raw)
    except ValueError:
        _forget_last_confirmed_sale(request)
        return None
    sale = Sale.objects.filter(pk=pk, vendor=cast(User, request.user)).first()
    if sale is None:
        _forget_last_confirmed_sale(request)
        return None
    return sale


def _drop_foreign_cart(request: HttpRequest) -> bool:
    """Discard the session cart when it was created by a different User.

    The ownership, expiry and unusable-slot rules live in
    ``apps.sales.cart.read_owned_cart`` so the sale flow and the Vendor Home
    cannot drift. This wrapper only adapts the request to that read.

    Nothing about the other User is reported back: the caller learns only
    that a foreign cart was found and dropped, so the answer can be given
    without echoing the other User's client, products or amounts. The
    idempotency key leaves with the dropped cart, exactly as it does on any
    other reset. An expired cart is dropped silently before the ownership
    question is asked.

    Returns:
        True when a foreign or unusable cart was found and discarded, so the
        caller answers with the "start a new sale" response instead of its
        own; False when the slot is empty, holds only an empty remainder,
        holds an expired cart, or holds the caller's own cart.
    """
    result = read_owned_cart(request.session, actor_id=cast(User, request.user).pk)
    return result.foreign_dropped


CART_REPLACEMENT_CONFIRM_FIELD = "confirm"

#: The POST must carry the dialog's hidden acknowledgement whenever it would
#: replace a cart with assembled lines. This is the server-side half of the
#: guard: a stale or crafted request cannot silently discard a draft.
CART_REPLACEMENT_UNCONFIRMED_MESSAGE = (
    "Confirma desde el diálogo que quieres descartar la venta en curso."
)


def _cart_replacement_confirmation_error(
    request: HttpRequest,
) -> HttpResponse | None:
    """Return a 400 when a cart with lines is being replaced without consent.

    Empty carts (including a Client selected with no lines) keep their direct
    path: there is no assembled work to protect. The endpoints remain POST-only
    either way; this guard only makes the destructive transition require the
    confirmation field the shared dialog adds.
    """
    cart = _get_cart(request)
    if cart is None or not cart_has_items(cart):
        return None
    if request.POST.get(CART_REPLACEMENT_CONFIRM_FIELD) == "1":
        return None
    return HttpResponseBadRequest(CART_REPLACEMENT_UNCONFIRMED_MESSAGE)


def _foreign_cart_response(request: HttpRequest) -> HttpResponse:
    """Answer a request whose session cart belonged to another User.

    By the time this runs the cart is already gone, so the answer only has to
    say what happened and how to start over. An HTMX request gets the notice
    as a fragment: it swaps into a region of the workspace, and a whole page
    returned there would nest a document inside a div. Any other request is
    redirected to the create screen, where the shell renders the queued
    message at the top of the page. Neither path shows anything belonging to
    the other User.
    """
    if _is_htmx(request):
        return render(
            request,
            "sales/partials/foreign_cart.html",
            {"message": FOREIGN_CART_MESSAGE},
        )
    messages.error(request, FOREIGN_CART_MESSAGE)
    return redirect("sales:create")


def _selected_client(request: HttpRequest) -> Client | None:
    """Return the Client selected in the session cart, or None.

    The one place every cart surface reads the selected Client, so the
    "unreadable or vanished Client clears the cart" rule is written once. A
    missing cart, a missing selection and a value that no longer resolves all
    read as "no Client selected", and the two latter clear the cart because
    there is nothing left to sell.
    """
    cart = _get_cart(request)
    if not cart or not cart.get("client_id"):
        return None
    try:
        return Client.objects.get(pk=cart["client_id"])
    except (Client.DoesNotExist, ValueError):
        _clear_cart(request)
        return None


def _cart_summary(request: HttpRequest) -> _CartSummaryView | None:
    """Build a display-ready summary of the session cart.

    Reads the selected Client from the session cart and hands the carted
    items to ``sale_cart_summary_for`` (the sales service), which resolves
    each Product's current price through the pricing service and classifies
    the sellable vs. unavailable lines. This view owns only the session
    read, the Client lookup and the attachment of the per-line edit
    sequence - never a price resolution or an availability decision. The
    authoritative price is frozen by ``register_sale`` at confirmation time.

    It deliberately carries no stock figures: this summary also serves the
    confirmation, which renders nothing, and only the surfaces that draw the
    cart pay the inventory read (see :func:`_cart_for_display`).

    Returns:
        A summary dict or None when there is no cart or no selected Client.
    """
    client = _selected_client(request)
    if client is None:
        return None
    cart = _get_cart(request) or {}
    summary = sale_cart_summary_for(client, cart.get("items", {}))
    lines = [
        _CartLineView(
            product=line["product"],
            quantity=line["quantity"],
            unit_price=line["unit_price"],
            subtotal=line["subtotal"],
            seq=_stored_line_seq(cart, line["product"].pk),
        )
        for line in summary["lines"]
    ]
    return {
        "client": client,
        "lines": lines,
        "total": summary["total"],
        "unavailable": summary["unavailable"],
    }


def _cart_for_display(summary: _CartSummaryView) -> _CartDisplaySummaryView:
    """Attach the informational stock figures to a cart about to be rendered.

    One inventory read for the whole cart (S10), never one per line: the
    product the line shows and the units it can still take both come from
    this snapshot, so no client-side arithmetic and no optimistic decrement
    exist. A Product absent from the map is uncontrolled, so its line shows
    no figure at all instead of an invented zero.
    """
    balances = available_balances(line["product"] for line in summary["lines"])
    lines: list[_CartLineDisplayView] = []
    for line in summary["lines"]:
        availability = vendor_availability(
            balances.get(line["product"].pk), line["quantity"]
        )
        # UIX-064 unified the ceiling of both views at the real stock: a
        # quantity typed above it is clamped to this value, never kept at the
        # previous (possibly already over-stock) line quantity.
        step_limit = (
            min(MAX_ITEM_QUANTITY, max(1, availability.balance))
            if availability is not None
            else MAX_ITEM_QUANTITY
        )
        lines.append(
            _CartLineDisplayView(
                product=line["product"],
                quantity=line["quantity"],
                unit_price=line["unit_price"],
                subtotal=line["subtotal"],
                seq=line["seq"],
                availability=availability,
                step_limit=step_limit,
            )
        )
    return {
        "client": summary["client"],
        "lines": lines,
        "total": summary["total"],
        "unavailable": summary["unavailable"],
        "item_count": len(lines) + len(summary["unavailable"]),
    }


def _reference_map(summary: _CartSummaryView) -> dict[str, int]:
    """Return the current resolved price of every sellable cart line.

    Keyed by product id as text, the same shape the two session maps use, so
    the three of them can be compared without a translation step.
    """
    return {str(line["product"].pk): line["unit_price"] for line in summary["lines"]}


def _accepted_prices(cart: dict[str, Any]) -> dict[str, int]:
    """Return the cart's accepted-price reference, defensively parsed.

    A session value is not evidence: an entry left by an older shape, or
    tampered with, must not crash the screen nor be mistaken for an accepted
    price, so anything that is not a whole number is dropped instead of
    being compared against.
    """
    raw = cart.get(ACCEPTED_PRICES_KEY)
    if not isinstance(raw, dict):
        return {}
    return {str(pk): price for pk, price in raw.items() if isinstance(price, int)}


def _presented_prices(cart: dict[str, Any]) -> dict[str, int]:
    """Return the prices the current difference put on screen, defensively parsed.

    Read the same way as the accepted reference for the same reason: this
    snapshot decides whether an acceptance still describes reality, so a
    value that cannot be trusted must read as "nothing was presented".
    """
    raw = cart.get(PRESENTED_PRICES_KEY)
    if not isinstance(raw, dict):
        return {}
    return {str(pk): price for pk, price in raw.items() if isinstance(price, int)}


def _price_differences(
    cart: dict[str, Any],
    summary: _CartSummaryView,
) -> list[_PriceDifferenceView]:
    """Return the lines whose accepted price no longer matches the current one.

    The comparison is between the session's reference and the prices the
    domain just resolved through ``sale_cart_summary_for`` - a view never
    resolves a price itself, and an amount arriving with the request is
    never consulted. A line with no reference yet (one just carted) has
    nothing to differ *from*, so it is not a difference: its reference is
    stamped by the render that shows it.
    """
    accepted = _accepted_prices(cart)
    differences: list[_PriceDifferenceView] = []
    for line in summary["lines"]:
        previous = accepted.get(str(line["product"].pk))
        if previous is not None and previous != line["unit_price"]:
            differences.append(
                _PriceDifferenceView(
                    product=line["product"],
                    previous=previous,
                    current=line["unit_price"],
                )
            )
    return differences


def _remember_presented_prices(
    cart: dict[str, Any],
    summary: _CartSummaryView,
) -> bool:
    """Snapshot the prices this response puts on screen as the diff's "new".

    Called by the render that shows the block and by the confirmation that
    blocks on it - that one records the prices its redirect is about to show,
    so the acceptance is always validated against what the screen says.

    Args:
        cart: The cart being rendered, mutated in place.
        summary: The summary whose resolved prices the block displays.

    Returns:
        Whether the cart actually changed, so the caller can skip persisting
        a session that had nothing to update.
    """
    prices = _reference_map(summary)
    changed = cart.get(PRESENTED_PRICES_KEY) != prices
    cart[PRESENTED_PRICES_KEY] = prices
    return changed


def _advance_accepted_prices(
    cart: dict[str, Any],
    summary: _CartSummaryView,
) -> bool:
    """Adopt the prices just shown as the cart's accepted-price reference.

    This is the write the whole re-validation turns on, so it happens in
    exactly two places: a cart render that showed no difference (the Vendor
    saw these prices and nothing was there to object to), and the explicit
    accept (see ``VendorConfirmSaleView``). Lines no longer in the cart drop
    out with the map being rebuilt - but a carted line that is merely
    *unavailable* keeps the price it was last seen at, because it is still
    part of the sale: the moment it becomes sellable again, the price it
    comes back at must have something to differ against, or it could
    register an amount nobody was ever shown. The presented snapshot goes
    with the adoption - nothing is pending once these prices are the
    accepted ones.

    Args:
        cart: The cart being rendered or accepted, mutated in place.
        summary: The summary whose resolved prices are being adopted.

    Returns:
        Whether the cart actually changed, for the same reason as
        ``_remember_presented_prices``.
    """
    prices = _reference_map(summary)
    accepted = _accepted_prices(cart)
    for product in summary["unavailable"]:
        previous = accepted.get(str(product.pk))
        if previous is not None:
            prices[str(product.pk)] = previous
    changed = cart.get(ACCEPTED_PRICES_KEY) != prices or PRESENTED_PRICES_KEY in cart
    cart[ACCEPTED_PRICES_KEY] = prices
    cart.pop(PRESENTED_PRICES_KEY, None)
    return changed


def _presented_prices_still_hold(
    cart: dict[str, Any],
    summary: _CartSummaryView,
) -> bool:
    """Return whether the prices an acceptance would adopt are still current.

    The accept consents to the prices the difference block showed, not to
    whatever the price happens to be by the time the request lands. Comparing
    the stored snapshot against the freshly resolved prices is therefore the
    difference between honouring that consent and registering an amount
    nobody agreed to; a cart that presented nothing fails the check, because
    there is no consent on file to honour.
    """
    snapshot = _presented_prices(cart)
    return bool(snapshot) and snapshot == _reference_map(summary)


def _sync_price_reference(
    request: HttpRequest,
    summary: _CartSummaryView,
) -> list[_PriceDifferenceView]:
    """Reconcile the accepted-price reference with the prices about to be shown.

    One decision, asked by every surface that renders the cart: a render that
    shows a difference must not quietly adopt what it is objecting to, so it
    records the prices it displayed (the snapshot an acceptance is validated
    against) and leaves the reference alone; a render with nothing to object
    to advances the reference to the prices it just showed. That is what
    makes a difference survive the ordinary edits between arming the cart and
    confirming it, instead of being laundered by the next fragment swap.

    The cart is only written when something actually changed, so browsing a
    cart at parity does not churn the session on every request.

    Args:
        request: The current request, whose session holds the cart.
        summary: The summary about to be rendered.

    Returns:
        The differences to present, or an empty list when the reference was
        advanced because nothing differed.
    """
    cart = _get_cart(request)
    if cart is None:
        return []
    differences = _price_differences(cart, summary)
    changed = (
        _remember_presented_prices(cart, summary)
        if differences
        else _advance_accepted_prices(cart, summary)
    )
    if changed:
        _set_cart(request, cart)
    return differences


def _cart_render_context(
    request: HttpRequest,
    summary: _CartSummaryView,
) -> dict[str, Any]:
    """Build the context shared by every response that draws the cart.

    The price reference is reconciled first, because it may write the cart
    (adopting the prices just shown, or recording the ones a difference
    displayed). The recovery snapshot is read after that write, so the mirror
    always describes the exact state the server just confirmed - and a
    response that shows a difference mirrors that difference instead of
    laundering it away locally.
    """
    differences = _sync_price_reference(request, summary)
    return {
        "summary": _cart_for_display(summary),
        "price_differences": differences,
        "cart_recovery_snapshot": _cart_recovery_snapshot(request),
        "cart_recovery_storage_key": _cart_recovery_storage_key(request),
        # Every cart surface has a selected Client and an owned live cart.
        # The item flag drives the OOB sidebar badge and the Change guard.
        "active_sale_cart": True,
        "active_sale_cart_has_items": bool(summary["lines"] or summary["unavailable"]),
    }


def _render_cart(
    request: HttpRequest,
    summary: _CartSummaryView,
    form: SaleLineForm | None = None,
    status: int = 200,
    catalog_product: Product | None = None,
) -> HttpResponse:
    """Render the cart fragment with its difference block, if any.

    Every HTMX swap that redraws the cart goes through here, so the
    reconciliation in ``_sync_price_reference`` happens on each of them and
    the fragment cannot render a cart whose reference disagrees with what it
    displays. ``status`` exists for the one caller answering an invalid form,
    which has to keep the screen it already has rather than report success.
    This is also where the informational stock figures are attached, so the
    inventory read follows the render and a validation summary pays nothing,
    and where the server snapshot the browser mirrors is emitted (ADR 0017).

    ``catalog_product`` names the Product whose catalog row must travel back
    with the response as an out-of-band swap (UIX-039). The catalog is no
    longer re-rendered by an add: its ``+ Agregar`` control becomes a compact
    stepper and only the server knows the resulting quantity, sequence and
    stock limit. Passing the Product here keeps that row truthful on the
    ordinary add/remove, while a caller that changed no cart line names none.
    """
    context = _cart_render_context(request, summary)
    if form is not None:
        context["form"] = form
    if catalog_product is not None:
        context["catalog_row"] = _catalog_row_after_cart_change(
            request, context["summary"], catalog_product
        )
    return render(
        request,
        "sales/partials/cart_fragment.html",
        context,
        status=status,
    )


def _is_live_cart_edit(request: HttpRequest) -> bool:
    """Return whether the quantity form asked for an out-of-band update.

    UIX-063 makes the quantity fields live: the form posts with
    ``hx-swap="none"`` and expects only OOB fragments back, so the browser
    never replaces the input the Vendor is typing in. The same endpoint keeps
    its full-fragment contract for the initial add, removal and any caller
    that does not opt into the live path.
    """
    return request.POST.get("live") == "1"


def _render_cart_live(
    request: HttpRequest,
    summary: _CartSummaryView,
    *,
    form: SaleLineForm | None = None,
    fallback: bool = False,
    catalog_product: Product | None = None,
) -> HttpResponse:
    """Render the out-of-band answer to a live quantity edit (UIX-063).

    The focused input is sacred: an edit made in the order sheet updates only
    the line subtotal, the limit note, the notices, the catalog row and the two
    summaries; an edit made in the catalog updates the hidden ``#cart`` body
    instead and leaves the catalog input alone. ``fallback`` is for the
    requests that cannot be answered with those small swaps (an invalid form
    or an unavailable Product) and replaces the whole cart body so the error
    is visible.
    """
    context = _cart_render_context(request, summary)
    display_summary: _CartDisplaySummaryView = context["summary"]
    source = request.POST.get("source", "")
    live_mode = "cart"
    live_line: _CartLineDisplayView | None = None
    catalog_row: _ProductRowView | None = None
    if catalog_product is not None and not fallback and source == "cart":
        for line in display_summary["lines"]:
            if line["product"].pk == catalog_product.pk:
                live_line = line
                break
        if live_line is not None:
            live_mode = "line"
            catalog_row = _catalog_row_after_cart_change(
                request, display_summary, catalog_product
            )
    elif fallback and catalog_product is not None and source == "cart":
        # The fallback replaces the cart body, so the catalog row behind the
        # drawer can be refreshed too without stealing the focused input.
        catalog_row = _catalog_row_after_cart_change(
            request, display_summary, catalog_product
        )
    context.update(
        {
            "form": form,
            "live_mode": live_mode,
            "live_line": live_line,
            "catalog_row": catalog_row,
        }
    )
    return render(request, "sales/partials/cart_live_update.html", context)


def _catalog_row_after_cart_change(
    request: HttpRequest,
    display_summary: _CartDisplaySummaryView,
    product: Product,
) -> _ProductRowView | None:
    """Return the catalog row that must follow one cart mutation (UIX-039).

    A line still in the cart already carries everything the row needs in the
    summary the response is about to draw - resolved price, quantity, sequence
    and the inventory snapshot - so it is reused as-is and the render pays no
    second inventory read. A removed line is no longer in that summary, so the
    row is rebuilt from the full listing; a Product that has left the catalog
    yields no row, and htmx simply finds no target to swap.
    """
    for line in display_summary["lines"]:
        if line["product"].pk == product.pk:
            availability = line["availability"]
            return {
                "product": line["product"],
                "price": line["unit_price"],
                "in_cart": line["quantity"],
                "seq": line["seq"],
                "availability": availability,
                "max_quantity": line["step_limit"],
            }
    cart = _get_cart(request) or {}
    for row in _product_rows(
        display_summary["client"],
        cart.get("items", {}),
        cart.get("item_seqs", {}),
    ):
        if row["product"].pk == product.pk:
            return row
    return None


class _ProductRowView(TypedDict):
    """A sellable Product with its resolved price and current cart state.

    ``availability`` is the informational stock figures of a Product under
    active control (S10), or None when the system has no known stock to show.
    The row renders its label ("Disponible: N", "Agotado" at zero), disables
    adding at zero and, once carted, replaces the blue button with a compact
    ``-``/quantity/``+`` stepper (UIX-039). ``max_quantity`` is the highest
    quantity that stepper may submit: the real known balance (UIX-064, shared
    with the cart line) or the domain's ``MAX_ITEM_QUANTITY`` when stock is
    unknown. The classification lives in the presentation layer, never in the
    template.
    """

    product: Product
    price: int
    in_cart: int | None
    seq: int
    availability: VendorAvailability | None
    max_quantity: int


def _product_rows(
    client: Client,
    in_cart: dict[str, int] | None = None,
    item_seqs: dict[str, int] | None = None,
    search: str = "",
) -> list[_ProductRowView]:
    """Build display rows (product, resolved price, carted quantity) for a Client.

    Delegates availability and price resolution to the pricing service
    (``listing_for_client``) and joins the session cart's quantities and edit
    sequences so the template renders each row's state without template-side
    lookups. A carted row renders its stepper with the same quantity/sequence
    contract as the cart line, which is what lets the Vendor keep selling from
    the catalog (UIX-039).

    The stock figures come from one inventory read for the whole listing
    (S10), never one per Product: a Product absent from that map is not under
    active control, so its row shows no availability figure and its stepper is
    bounded only by ``MAX_ITEM_QUANTITY``.
    """
    cart = in_cart or {}
    seqs = item_seqs or {}
    listing = listing_for_client(client, search=search)
    balances = available_balances(product for product, _ in listing)
    rows: list[_ProductRowView] = []
    for product, price in listing:
        raw_quantity = cart.get(str(product.pk), 0)
        quantity = raw_quantity if isinstance(raw_quantity, int) else 0
        availability = vendor_availability(balances.get(product.pk), quantity)
        # The catalog and the order sheet share one stock ceiling (UIX-064):
        # the real balance, never the previous line quantity. Keeping at least
        # 1 lets an existing over-stock line still be corrected downward.
        max_quantity = (
            min(MAX_ITEM_QUANTITY, max(1, availability.balance))
            if availability is not None
            else MAX_ITEM_QUANTITY
        )
        rows.append(
            {
                "product": product,
                "price": price,
                "in_cart": quantity or None,
                "seq": seqs.get(str(product.pk), 0),
                "availability": availability,
                "max_quantity": max_quantity,
            }
        )
    return rows


def _select_client_in_cart(request: HttpRequest, client: Client) -> None:
    """Record ``client`` as the selected client of the in-progress sale.

    Prices are per-Client, so choosing a different Client discards any
    previously carted items (they belong to the previous Client's price
    resolution and are meaningless for the new one). The per-line edit
    sequences go with them - the next Client's cart starts from a clean
    counter, exactly like its lines. It also retires the cart's
    idempotency key, because a key that already produced a Sale must
    never be reused for a different set of lines: the emptied key makes
    ``_set_cart`` mint a fresh one for the new Client.

    This is the one place a cart comes into existence, so it is also where the
    cart is stamped with the User creating it; that stamp is what the
    modifying and confirming views compare themselves against. It is also
    where the previous registration's recovery reference is dropped (US 56):
    from here on, a confirmation that finds no cart must never resurrect the
    receipt of the sale before this one as if it were the answer to the
    current attempt.
    """
    cart = _get_cart(request) or {
        "client_id": "",
        "items": {},
        CART_OWNER_KEY: str(cast(User, request.user).pk),
    }
    _forget_last_confirmed_sale(request)
    previous_client = cart.get("client_id")
    if previous_client != str(client.pk):
        cart["items"] = {}
        cart["item_seqs"] = {}
        cart["idempotency_key"] = ""
        # Prices are per-Client, so the accepted reference and any pending
        # difference belong to the previous Client's resolution too: carrying
        # them over would invent differences against the new Client's prices,
        # or hide real ones behind the old Client's amounts (ticket 06).
        cart.pop(ACCEPTED_PRICES_KEY, None)
        cart.pop(PRESENTED_PRICES_KEY, None)
    cart["client_id"] = str(client.pk)
    _set_cart(request, cart)


def _recent_clients_for(user: User) -> list[Client]:
    """Return the Vendor's most recent distinct Clients, freshest first.

    The one-tap shortcut for the stores a route repeats (US 12-17): the
    distinct active Clients this Vendor most recently sold to, counting only
    Sales that were not cancelled and ordered by the newest such Sale, capped
    at ``RECENT_CLIENTS_LIMIT``. A Client sold to many times appears once, on
    the strength of its freshest real sale.

    Two queries, and the limit belongs in the first one: grouping the
    qualifying Sales per Client and taking the five freshest there means five
    stale Clients can never squeeze out five freshest-but-inactive rows - the
    ``client__is_active`` filter is applied before the cap, not after it.
    ``Client`` has no column that could carry "my latest sale to you", so the
    second query reassembles the order the aggregate computed rather than
    leaving it to an incidental database ordering.

    A plain read, not a service: it encodes no business rule and writes
    nothing, and the spec deliberately adds no query seam for it (tested
    through the rendered view output instead).
    """
    rows = (
        Sale.objects.filter(vendor=user, client__is_active=True)
        .exclude(status=Sale.Status.CANCELLED)
        .values("client_id")
        .annotate(latest_sale_at=Max("created_at"))
        .order_by("-latest_sale_at", "-client_id")[:RECENT_CLIENTS_LIMIT]
    )
    client_ids: list[uuid.UUID] = [row["client_id"] for row in rows]
    clients_by_id = {
        str(client.pk): client for client in Client.objects.filter(pk__in=client_ids)
    }
    return [clients_by_id[str(client_id)] for client_id in client_ids]


def _client_search_lists(user: User) -> tuple[list[Client], QuerySet[Client]]:
    """Return the recent Clients and the rest of the active catalog.

    The Nueva venta client step preloads the whole active catalog so a Vendor
    can start a sale with one tap even before they have any sales history
    (BUG-036 / UIX-036). The recent Clients stay first as the route shortcut
    and are removed from the alphabetical list, so one store never renders
    twice. Alphabetical order is stable (``business_name`` plus the UUID
    tie-breaker) and the list stays a queryset: no in-memory filtering.
    """
    recent_clients = _recent_clients_for(user)
    clients = Client.objects.filter(is_active=True)
    if recent_clients:
        clients = clients.exclude(pk__in=[client.pk for client in recent_clients])
    return recent_clients, clients.order_by("business_name", "pk")


def _client_search_context(request: HttpRequest) -> dict[str, Any]:
    """Build the context of the no-client-selected step: search + lists.

    One definition shared by every surface that renders
    ``sales/partials/client_search.html`` - the create page and the
    change-client step - so the two empty states cannot drift apart.

    It also carries the recovery panel's configuration: the per-User storage
    key, the owning User and the two version/lifetime values. They are
    server-composed so the browser script never guesses the scope of the
    copy it is about to offer (ADR 0017).
    """
    user = cast(User, request.user)
    recent_clients, clients = _client_search_lists(user)
    return {
        "client_search_form": ClientSearchForm(),
        "recent_clients": recent_clients,
        "clients": clients,
        # A no-client step has no live cart to signal: the sidebar badge is
        # off and any cart-fragment OOB badge must say so (UIX-067).
        "active_sale_cart": False,
        "active_sale_cart_has_items": False,
        "cart_recovery": {
            "storage_key": recovery_storage_key(user.pk),
            "owner_id": str(user.pk),
            "schema_version": SALE_CART_RECOVERY_SCHEMA_VERSION,
            "ttl_hours": int(SALE_CART_LIFETIME.total_seconds() // 3600),
        },
    }


@method_decorator(SALES_CREATE_PERMISSION, name="dispatch")
class VendorSaleCreateView(View):
    """Main mobile screen for the Vendor to register a Sale.

    The single entry point of the primary value-creation flow (US 27-33).
    When no Client is selected yet it shows the client search; once a Client
    is selected (held in the session cart) it shows the Client's sellable
    Products with resolved prices, the running cart, and the confirm action.
    In-page updates are driven by HTMX fragments targeting named elements of
    this page, not by re-requesting this view.
    """

    def get(self, request: HttpRequest) -> HttpResponse:
        """Render the vendor sale registration screen.

        Always a full page, including for a boosted HTMX request: the shell
        navigates with ``hx-select="#main-content"``, so returning a bare
        fragment here would empty the page and freeze the header on the
        previous tab's title. Nothing in the templates requests this URL as
        a fragment - the in-page updates target the other views of the flow.

        A cart that is not this User's is dropped before it can be read, and
        the explanation is queued like any other message, so the shell
        renders it at the top of this very page; the workspace below then
        shows the no-client state, because there is no cart left to show.

        Merely opening this screen never retires the previous registration's
        recovery reference (ticket 08): a GET is navigation, not the Vendor
        declaring the last sale finished. That decision lives where the rule
        is applied - see ``_forget_last_confirmed_sale`` - and this view
        deliberately does nothing about it.
        """
        if _drop_foreign_cart(request):
            messages.error(request, FOREIGN_CART_MESSAGE)
        blocked = _blocked_by_confirmation(request)
        if blocked is not None:
            return blocked
        summary = _cart_summary(request)
        ctx = self._context(request, summary)
        ctx.update(_shell_context(request, "sales:create", SALE_CREATE_PAGE_TITLE))
        ctx["cart_recovery_clear"] = _take_recovery_copy_clear(request)
        return render(request, "sales/create.html", ctx)

    def _context(
        self,
        request: HttpRequest,
        summary: _CartSummaryView | None,
    ) -> dict[str, Any]:
        """Build the shared context for the create page and its fragments."""
        if summary is None:
            return _client_search_context(request)
        cart = _get_cart(request) or {}
        context = _cart_render_context(request, summary)
        context.update(
            {
                "product_form": ProductSearchForm(),
                "products": _product_rows(
                    summary["client"],
                    cart.get("items", {}),
                    cart.get("item_seqs", {}),
                ),
            }
        )
        return context


# Token-AND search field set for the Vendor's client search inside the sale
# flow. The Vendor identifies a store by what they know of it: the sign, the
# owner, the code on the route, or where it stands. ``nit``, ``phone``,
# ``department`` and ``contact_info`` are deliberately not searchable here.
VENDOR_CLIENT_SEARCH_FIELDS: tuple[str, ...] = (
    "business_name",
    "first_name",
    "second_name",
    "first_last_name",
    "second_last_name",
    "code",
    "address",
    "municipality",
)


def _filter_clients(clients: QuerySet[Client], query: str) -> QuerySet[Client]:
    """Return Clients matching every whitespace-separated token in ``query``.

    Token AND over case-insensitive substrings across
    ``VENDOR_CLIENT_SEARCH_FIELDS``: each token may hit any field, but all
    of them must hit, so ``"panaderia centro"`` narrows to a store that
    matches both words in any field and any order. Matching stays in the
    database - the queryset is never materialized to be filtered in Python.

    This deliberately mirrors (rather than imports) the token-AND helper of
    the clients module (``apps/customers/views.py``), whose field set
    differs. Every searchable module keeps its own local copy of this
    three-line helper (``accounts``, ``customers``, ``pricing``,
    ``products``); a fifth local copy follows that established convention,
    while a shared generic helper would couple unrelated screens for no
    gain.
    """
    for token in query.split():
        token_query = reduce(
            or_,
            (
                Q(**{f"{field}__icontains": token})
                for field in VENDOR_CLIENT_SEARCH_FIELDS
            ),
        )
        clients = clients.filter(token_query)
    return clients


@method_decorator(SALES_CREATE_PERMISSION, name="dispatch")
class VendorClientSearchView(View):
    """HTMX fragment returning active Clients matching a search term.

    The Vendor searches a store by its business name, its owner's name,
    its code, its address or its municipality - token AND over
    case-insensitive substrings - and only active Clients are returned
    (BR-002 / US 28). With no search term the fragment offers the
    Vendor's own recent Clients first and then the rest of the active
    catalog alphabetically (US 12-20, BUG-036 / UIX-036), so a Vendor with
    no sales history still gets a usable one-tap list instead of an empty
    screen. On a plain (non-HTMX) request it renders the fragment inline on
    the create page.
    """

    def get(self, request: HttpRequest) -> HttpResponse:
        """Render the client search results fragment."""
        form = ClientSearchForm(request.GET)
        query = ""
        if form.is_valid():
            query = form.cleaned_data["search"]
        recent_clients: list[Client]
        clients: QuerySet[Client]
        if query:
            recent_clients = []
            clients = _filter_clients(Client.objects.filter(is_active=True), query)
            clients = clients.order_by("business_name", "pk")
        else:
            recent_clients, clients = _client_search_lists(cast(User, request.user))
        return render(
            request,
            "sales/partials/client_results.html",
            {
                "clients": clients,
                "recent_clients": recent_clients,
                "query": query,
            },
        )


@method_decorator(SALES_CREATE_PERMISSION, name="dispatch")
class VendorSelectClientView(View):
    """Record the selected Client against the in-progress cart.

    Only active Clients may be selected (BR-002 / US 28). Selecting a
    Client resets any previously carted items, since prices are per-Client.
    Redirects to the create screen (or returns the workspace fragment on an
    HTMX request).
    """

    def post(self, request: HttpRequest, pk: uuid.UUID) -> HttpResponse:
        """Process the client selection.

        Selecting a Client writes the cart, so the cart's owner is verified
        first: a cart created by another User is dropped and explained rather
        than pointed at this Client.
        """
        if _drop_foreign_cart(request):
            return _foreign_cart_response(request)
        blocked = _blocked_by_confirmation(request)
        if blocked is not None:
            return blocked
        client = get_object_or_404(Client, pk=pk)
        try:
            require_active_client(client)
        except InactiveClientError:
            messages.error(
                request,
                "Este cliente está desactivado y no puede recibir ventas.",
            )
            return redirect("sales:create")
        _select_client_in_cart(request, client)
        if _is_htmx(request):
            summary = _cart_summary(request)
            context = self._context(request, summary)
            context["sidebar_cart_oob"] = True
            return render(
                request,
                "sales/partials/sale_workspace.html",
                context,
            )
        return redirect("sales:create")

    def _context(
        self, request: HttpRequest, summary: _CartSummaryView | None
    ) -> dict[str, Any]:
        """Build the shared workspace context."""
        assert summary is not None
        cart = _get_cart(request) or {}
        context = _cart_render_context(request, summary)
        context.update(
            {
                "product_form": ProductSearchForm(),
                "products": _product_rows(
                    summary["client"],
                    cart.get("items", {}),
                    cart.get("item_seqs", {}),
                ),
            }
        )
        return context


@method_decorator(SALES_CREATE_PERMISSION, name="dispatch")
class VendorProductListView(View):
    """HTMX fragment listing a Client's sellable Products.

    Adds the carted quantities so the Vendor sees what is already in the
    order. Only products with a resolvable price for the selected Client
    appear (BR-006 / US 29-30).
    """

    def get(self, request: HttpRequest) -> HttpResponse:
        """Render the product list fragment for the selected Client.

        The list is built from the cart, so the cart's owner is verified
        first: a foreign cart is dropped and answered with the notice instead
        of another Vendor's products and prices.

        Only the selected Client and the cart's quantities are read here, not
        the whole display summary: this fragment draws no cart, so it must
        not pay the cart's inventory read (S10).
        """
        if _drop_foreign_cart(request):
            return _foreign_cart_response(request)
        client = _selected_client(request)
        if client is None:
            raise Http404("No hay cliente seleccionado para la venta.")
        form = ProductSearchForm(request.GET)
        query = ""
        if form.is_valid():
            query = form.cleaned_data["search"]
        cart = _get_cart(request) or {}
        return render(
            request,
            "sales/partials/product_list.html",
            {
                "products": _product_rows(
                    client,
                    cart.get("items", {}),
                    cart.get("item_seqs", {}),
                    search=query,
                )
            },
        )


@method_decorator(SALES_CREATE_PERMISSION, name="dispatch")
class VendorAddItemView(View):
    """Add a Product to the in-progress cart, or set its line's quantity.

    Two request shapes land here, both validated by ``SaleLineForm``:

    - the cart's ``-``/``+`` controls and its numeric field submit the
      *absolute* number of units the Vendor is asking for, stamped with the
      line's ``seq`` - a per-line counter the browser bumps on every edit;
    - a catalog tap submits ``delta=1`` to add one unit to the line.

    The absolute shape carries a sequence so that requests reaching the
    server out of order - a slower earlier tap arriving after a newer one -
    resolve to the last quantity requested instead of overwriting it: a
    request whose ``seq`` is not greater than the one already applied for
    that line is ignored, and the current cart is rendered back unchanged.
    The relative shape needs no sequence (increments commute), which is
    exactly what lets a catalog tap add one unit whatever the arrival
    order, even for a line the tap's own render did not know about. The
    accepted trade-off of that blindness: a tap racing a removal of the
    same Product can re-create the line at one unit - refusing delta
    re-creation would break "remove, then tap to re-add", so the tap
    stays the recovery path.

    Validates the submitted line is a Product that is active and has a
    resolvable price for the selected Client; only then is it carted. The
    cart is ephemeral session state - the authoritative write happens at
    confirmation via ``register_sale``.
    """

    def post(self, request: HttpRequest) -> HttpResponse:
        """Process adding/updating a cart line.

        Ownership is checked before anything else here, form validation
        included: a cart that is not this User's is dropped and explained
        before a single line of it can be touched.
        """
        if _drop_foreign_cart(request):
            return _foreign_cart_response(request)
        blocked = _blocked_by_confirmation(request)
        if blocked is not None:
            return blocked
        summary = _cart_summary(request)
        if summary is None:
            raise Http404("No hay cliente seleccionado para la venta.")
        live = _is_live_cart_edit(request)
        form = SaleLineForm(request.POST)
        if not form.is_valid():
            if live:
                # The live contract is "only OOB swaps", so an error has to
                # replace the cart body explicitly to stay visible.
                return _render_cart_live(
                    request,
                    summary,
                    form=form,
                    fallback=True,
                )
            status = 400 if not _is_htmx(request) else 200
            return _render_cart(request, summary, form=form, status=status)
        product = get_object_or_404(Product, pk=form.cleaned_data["product"])
        cart = _get_cart(request) or {}
        seq = form.cleaned_data["seq"]
        if seq is not None and seq <= _stored_line_seq(cart, product.pk):
            # A slower request that reached the server after a newer one for
            # the same line: the newer quantity already won, so this one must
            # write nothing. A live caller is already showing the newer value
            # under the cursor, so its answer is empty; the full-fragment path
            # renders the current cart and the catalog row.
            if live:
                return HttpResponse("")
            return _render_cart(request, summary, catalog_product=product)
        if not is_product_available_for_client(summary["client"], product):
            messages.error(
                request,
                "Este producto no está disponible para el cliente seleccionado.",
            )
            if live:
                return _render_cart_live(
                    request,
                    summary,
                    fallback=True,
                    catalog_product=product,
                )
            return _render_cart(request, summary, catalog_product=product)
        items = dict(cart.get("items", {}))
        delta = form.cleaned_data["delta"]
        if delta is not None:
            current_quantity = items.get(str(product.pk), 0)
            if not isinstance(current_quantity, int):
                current_quantity = 0
            # Clamp to the domain ceiling so the ephemeral cart never
            # displays more than BR-022 allows; the authoritative bound is
            # still enforced by the service when the Sale is registered.
            quantity = min(current_quantity + delta, MAX_ITEM_QUANTITY)
        else:
            quantity = form.cleaned_data["quantity"]
        items[str(product.pk)] = quantity
        cart["items"] = items
        if seq is not None:
            seqs = dict(cart.get("item_seqs", {}))
            seqs[str(product.pk)] = seq
            cart["item_seqs"] = seqs
        _set_cart(request, cart)
        summary = _cart_summary(request)
        assert summary is not None
        if live:
            return _render_cart_live(
                request,
                summary,
                catalog_product=product,
            )
        return _render_cart(request, summary, catalog_product=product)


@method_decorator(SALES_CREATE_PERMISSION, name="dispatch")
class VendorRemoveItemView(View):
    """Remove a Product from the in-progress cart (no business rule)."""

    def post(self, request: HttpRequest, pk: uuid.UUID) -> HttpResponse:
        """Process removing a cart line.

        A removal carries the line's ``seq`` like any other edit, so a
        slower quantity request that was already in flight cannot silently
        resurrect the line the Vendor just removed: the removal raises the
        line's stored sequence and the late request is then older than it.
        Removing is a modification like any other, so the cart's owner is
        verified before the line is dropped.
        """
        if _drop_foreign_cart(request):
            return _foreign_cart_response(request)
        blocked = _blocked_by_confirmation(request)
        if blocked is not None:
            return blocked
        summary = _cart_summary(request)
        if summary is None:
            raise Http404("No hay cliente seleccionado para la venta.")
        cart = _get_cart(request) or {}
        items = dict(cart.get("items", {}))
        items.pop(str(pk), None)
        cart["items"] = items
        seq = _requested_line_seq(request)
        if seq is not None:
            seqs = dict(cart.get("item_seqs", {}))
            seqs[str(pk)] = max(_stored_line_seq(cart, pk), seq)
            cart["item_seqs"] = seqs
        _set_cart(request, cart)
        summary = _cart_summary(request)
        assert summary is not None
        product = Product.objects.filter(pk=pk).first()
        return _render_cart(request, summary, catalog_product=product)


@method_decorator(SALES_CREATE_PERMISSION, name="dispatch")
class VendorChangeClientView(View):
    """Reset the in-progress cart so the Vendor can pick another Client."""

    def post(self, request: HttpRequest) -> HttpResponse:
        """Clear the cart and return to the client search step.

        Discarding is how the Vendor starts over, so this endpoint is also a
        cart touch and verifies ownership first: a foreign cart is dropped
        with the explanation instead of silently disappearing. It also marks
        the local recovery copy as spent: the server cart was discarded on
        purpose, so offering the mirror straight back would resurrect exactly
        the work this action removed. An HTMX response carries the marker
        itself; the full-page redirect records it for the create page to
        render (the server cannot remove a ``localStorage`` entry directly).
        """
        if _drop_foreign_cart(request):
            return _foreign_cart_response(request)
        blocked = _blocked_by_confirmation(request)
        if blocked is not None:
            return blocked
        unconfirmed = _cart_replacement_confirmation_error(request)
        if unconfirmed is not None:
            return unconfirmed
        _clear_cart(request)
        if _is_htmx(request):
            context = _client_search_context(request)
            context["cart_recovery_clear"] = True
            context["sidebar_cart_oob"] = True
            return render(
                request,
                "sales/partials/client_search.html",
                context,
            )
        _mark_recovery_copy_for_clearing(request)
        return redirect("sales:create")


@method_decorator(SALES_CREATE_PERMISSION, name="dispatch")
class VendorRestoreCartView(View):
    """Rebuild the session cart from an explicit local recovery copy.

    The browser holds the last snapshot the server confirmed; this endpoint is
    the only way it can become session state again (ADR 0017). The copy is
    untrusted: structure and identity are validated first, the Client and
    Products it names are resolved on the server, and the cart is rebuilt with
    the authenticated User as its owner. Commercial conditions are *not*
    decided here - inactive or unpriced Products stay in the cart and are
    flagged at render, a changed price is presented for acceptance, and
    insufficient stock is rejected at confirmation - so the Vendor sees what
    changed instead of losing the whole cart.

    The restore is refused when the server already holds a cart: the server
    cart wins and the local copy is only a mirror of a lost session. A
    structurally missing Product is skipped with a message; the rest of the
    lines are restored. A copy whose key already belongs to a terminal
    confirmation attempt is never reused as a second confirmation: a failed
    attempt gets a fresh key, while a confirmed one sends the Vendor to its
    existing result.
    """

    def post(self, request: HttpRequest) -> HttpResponse:
        """Validate the copy, rebuild the cart and return to the workspace."""
        if _drop_foreign_cart(request):
            messages.error(request, FOREIGN_CART_MESSAGE)
            return redirect("sales:create")
        blocked = _blocked_by_confirmation(request)
        if blocked is not None:
            return blocked
        if _get_cart(request) is not None:
            messages.error(request, RECOVERY_COPY_SERVER_CART_MESSAGE)
            return redirect("sales:create")
        actor = cast(User, request.user)
        try:
            recovered = parse_recovery_copy(
                request.POST.get("payload", ""), actor_id=actor.pk
            )
        except RecoveryCopyExpiredError:
            messages.error(request, RECOVERY_COPY_EXPIRED_MESSAGE)
            return redirect("sales:create")
        except CartRecoveryError:
            messages.error(request, RECOVERY_COPY_INVALID_MESSAGE)
            return redirect("sales:create")
        client = Client.objects.filter(pk=recovered.client_id).first()
        if client is None:
            messages.error(request, RECOVERY_COPY_INVALID_MESSAGE)
            return redirect("sales:create")
        idempotency_key = recovered.idempotency_key
        used_by = SaleConfirmationAttempt.objects.filter(
            idempotency_key=idempotency_key
        ).first()
        if used_by is not None:
            if used_by.actor_id != actor.pk:
                messages.error(request, RECOVERY_COPY_INVALID_MESSAGE)
                return redirect("sales:create")
            if used_by.status != SaleConfirmationAttempt.Status.FAILED:
                # A confirmed result already exists: the copy is a stale view
                # of the confirmation, not a new cart to confirm again.
                messages.info(
                    request,
                    "Esta venta guardada ya tiene un resultado registrado. "
                    "Revisa el comprobante.",
                )
                return redirect("sales:resolve_confirmation", pk=used_by.pk)
            # The attempt was definitively rejected, so the copy is still
            # valid work but its key is dead. Retire it before rebuilding.
            idempotency_key = uuid.uuid4().hex
        products = Product.objects.in_bulk(recovered.product_ids)
        kept = {str(product_pk) for product_pk in products}
        items = {
            product_id: quantity
            for product_id, quantity in recovered.items.items()
            if product_id in kept
        }
        if len(items) != len(recovered.items):
            skipped = len(recovered.items) - len(items)
            if skipped == 1:
                message = (
                    "Se omitió 1 producto que ya no existe. "
                    "El resto de la venta se restauró."
                )
            else:
                message = (
                    f"Se omitieron {skipped} productos que ya no existen. "
                    "El resto de la venta se restauró."
                )
            messages.warning(request, message)
        _set_cart(
            request,
            {
                CART_OWNER_KEY: str(actor.pk),
                CART_CLIENT_KEY: str(client.pk),
                CART_ITEMS_KEY: items,
                CART_ITEM_SEQS_KEY: {
                    product_id: sequence
                    for product_id, sequence in recovered.item_seqs.items()
                    if product_id in kept
                },
                ACCEPTED_PRICES_KEY: {
                    product_id: price
                    for product_id, price in recovered.accepted_prices.items()
                    if product_id in kept
                },
                PRESENTED_PRICES_KEY: {
                    product_id: price
                    for product_id, price in recovered.presented_prices.items()
                    if product_id in kept
                },
                CART_IDEMPOTENCY_KEY: idempotency_key,
            },
        )
        messages.success(request, RECOVERY_COPY_RESTORED_MESSAGE)
        return redirect("sales:create")


@method_decorator(SALES_CREATE_PERMISSION, name="dispatch")
class VendorConfirmSaleView(View):
    """Confirm the in-progress sale, calling ``register_sale`` atomically.

    Re-validates the Client as active at confirmation time (US 37-38): if
    the Client was deactivated after being selected, ``InactiveClientError``
    is surfaced as a clear message and the sale is blocked - it is never
    silently created with stale data. Products are re-checked for the same
    reason: one deactivated or unpriced since the cart was filled blocks the
    confirmation instead of being dropped from the registered Sale
    (BR-006). The authoritative prices are resolved inside the service, not
    reused from the cart.

    It also re-validates the *prices* (ticket 06 US 39-47): every line whose
    accepted reference no longer matches the domain's current resolution
    stops the confirmation, and only the explicit acceptance of the prices
    that were shown - refused again if they moved a second time in the
    meantime - lets it proceed. The guards above run first, so that
    acceptance can never carry a deactivated Client or an unsellable line
    through with it.

    The confirmation carries the cart's idempotency key, so a retried submit
    (double tap, refresh, flaky connection) returns the Sale already
    registered under that key rather than registering a second one and
    consuming a second receipt number. On success the cart - key included -
    is cleared and the created Sale is recorded as the recovery reference, in
    one session write, so the next sale starts from a fresh key.

    Every keyed confirmation also creates or resumes its
    ``SaleConfirmationAttempt`` before ``register_sale`` is called (ADR 0017):
    the attempt is committed first, then locked as the first operation of the
    sale transaction, and it reaches ``confirmed`` in the same commit as the
    Sale. A definitive domain rejection marks it ``failed`` in its own
    transaction, and a kept cart gets a fresh key so the retry starts a new
    attempt instead of replaying a dead one. A confirmation that meets an
    already-failed attempt reports the failure and replaces the key without
    registering anything: re-registering automatically would let two
    concurrent retries mint different keys and create two Sales. A key
    belonging to another User is rejected without revealing anything about
    their confirmation.

    An uncertain outcome has two complementary routes (ticket 07 US 53-58):
    when the session write was lost the cart is still armed and the key
    above answers the replay; when it persisted there is no cart left, and
    the recovery reference sends the retried confirmation to the receipt of
    the Sale it already registered - with a message that says so, never a
    silent redirect that reads as a failure. Neither route depends on the
    visual guard on the confirm control, which is UX only: the guarantee is
    the service's idempotency.

    The cart's owner is verified before anything else, so a cart that is not
    this User's registers no Sale at all: it is dropped, the key leaves with
    it, and the Vendor is told to start a new sale without learning anything
    about the Sale the foreign cart would have produced.

    Every outcome is a terminal navigation, even for an htmx caller
    (UIX-069 / UIX-071): each redirect goes through ``_full_page_redirect``,
    so an ``HX-Request`` receives ``200`` plus ``HX-Redirect`` instead of a
    followed 302. The sale page's terminal form uses exactly that contract to
    perform the navigation with ``location.replace`` and leave the receipt in
    the place the closed cart occupied in the browser history. A rejection
    keeps its message queued for the destination GET, because the header
    response renders no screen at all.
    """

    def post(self, request: HttpRequest) -> HttpResponse:
        """Process the sale confirmation."""
        if _drop_foreign_cart(request):
            # The confirmation is terminal even for a fragment-oriented
            # caller, so it always answers with a full-page destination: the
            # message is queued and the next screen renders it once. A bare
            # fragment here would be filtered out by the shell's select and
            # the control would read as dead (UIX-069 / UIX-071).
            messages.error(request, FOREIGN_CART_MESSAGE)
            return _full_page_redirect(request, reverse("sales:create"))
        cart = _get_cart(request)
        if cart is None:
            # Nothing in progress: either this is a retry of a confirmation
            # whose session write did persist (the cart is gone), or there
            # was never anything to confirm. The first must recover the Sale
            # that was actually registered; the second must say so rather
            # than park the Vendor at the start in silence.
            recovered = _recovery_sale(request)
            if recovered is not None:
                messages.info(request, RECOVERED_SALE_MESSAGE)
                return _full_page_redirect(
                    request, reverse("sales:created", args=[recovered.pk])
                )
            # A fresh session has no marker to read, but the server still
            # knows its actor's unresolved attempt: without this branch the
            # Vendor of a lost confirmation would be told nothing was in
            # progress and could start a duplicate (ticket 07).
            blocked = _blocked_by_confirmation(request)
            if blocked is not None:
                return blocked
            messages.error(request, NO_SALE_IN_PROGRESS_MESSAGE)
            return _full_page_redirect(request, reverse("sales:create"))
        pending_attempt = blocking_confirmation_attempt(cast(User, request.user))
        if pending_attempt is not None and pending_attempt.idempotency_key != cart.get(
            "idempotency_key"
        ):
            # Another confirmation is unresolved. The cart at hand may belong
            # to this very attempt only when it carries the same key; a
            # different key is a second sale, which must wait for the first
            # result. The same key is the retry path ticket 06 owns, so it is
            # allowed through to ``register_sale`` and resolved under the
            # attempt lock.
            return _confirmation_block_response(request, pending_attempt)
        summary = _cart_summary(request)
        if summary is None:
            # A cart without a selected Client never held a registerable
            # Sale, so there is nothing to recover either.
            messages.error(request, CART_WITHOUT_CLIENT_MESSAGE)
            return _full_page_redirect(request, reverse("sales:create"))
        if summary["unavailable"]:
            names = ", ".join(p.name for p in summary["unavailable"])
            messages.error(
                request,
                "Estos productos ya no están disponibles para el cliente y "
                f"deben quitarse de la venta: {names}.",
            )
            return _full_page_redirect(request, reverse("sales:create"))
        if not summary["lines"]:
            messages.error(request, "Agrega al menos un producto a la venta.")
            return _full_page_redirect(request, reverse("sales:create"))
        # Re-validation of the prices (ticket 06): the difference is decided
        # here, against the prices the domain just resolved, and only after
        # the Client and availability guards above - accepting a price is
        # consent to an amount, never a waiver of anything else. An amount
        # arriving with the request is not consulted at all; the endpoint
        # takes the acceptance as a flag and re-resolves what it registers.
        differences = _price_differences(cart, summary)
        accepts_prices = request.POST.get(ACCEPT_PRICES_FIELD) == "1"
        if differences and not (
            accepts_prices and _presented_prices_still_hold(cart, summary)
        ):
            # Not accepted, or accepted against prices that moved again in
            # the meantime: re-present the current ones and ask again rather
            # than register an amount nobody agreed to charge.
            if _remember_presented_prices(cart, summary):
                _set_cart(request, cart)
            messages.warning(request, PRICE_CHANGED_MESSAGE)
            return _full_page_redirect(request, reverse("sales:create"))
        if accepts_prices and _advance_accepted_prices(cart, summary):
            # The explicit accept is the second and last way the reference
            # moves, and it moves on the accept itself - so a registration
            # that fails afterwards leaves the accepted prices standing and
            # the Vendor is not asked to accept the same ones twice.
            _set_cart(request, cart)
        items: list[SaleItemInput] = [
            {"product": line["product"], "quantity": line["quantity"]}
            for line in summary["lines"]
        ]
        idempotency_key = _ensure_idempotency_key(cart)
        actor = cast(User, request.user)
        # The attempt is created (or resumed) in its own committed transaction
        # before the sale transaction opens (ADR 0017). It is what makes this
        # confirmation recoverable after logout and what serializes retries;
        # ``register_sale`` then locks it first and refuses to run without it.
        try:
            begin_confirmation_attempt(actor=actor, idempotency_key=idempotency_key)
        except ConfirmationAttemptNotOwnedError:
            # The key belongs to another User: never resolve or expose it.
            _clear_cart(request)
            messages.error(request, CONFIRMATION_ATTEMPT_REJECTED_MESSAGE)
            return _full_page_redirect(request, reverse("sales:create"))
        _set_cart(request, cart)
        try:
            sale = register_sale(
                actor=actor,
                client=summary["client"],
                items=items,
                idempotency_key=idempotency_key,
            )
        except InactiveClientError as exc:
            _fail_attempt_after_rejection(request, idempotency_key)
            messages.error(
                request,
                f"El cliente {exc.client_name} fue desactivado y no puede recibir "
                "la venta. Selecciona otro cliente.",
            )
            # The cart is discarded because the Client it belongs to cannot
            # receive the sale. The local mirror is marked too, so the next
            # create page does not offer the discarded work straight back.
            _clear_cart(request)
            _mark_recovery_copy_for_clearing(request)
            return _full_page_redirect(request, reverse("sales:create"))
        except (InactiveProductForSaleError, InsufficientStockError) as exc:
            # Both sentences are the domain's own and already explain the
            # problem precisely: the Product that can no longer be sold, or
            # every deficient Product with its requested, available and
            # missing units. Availability in the catalog and the cart is
            # informational (BR-033), so the rejection is shown verbatim -
            # this is the authoritative check, never the number on screen.
            # The attempt is failed (a definitive rejection) and the kept cart
            # gets a fresh key so the retry does not hit a dead attempt.
            _fail_attempt_after_rejection(request, idempotency_key)
            _retire_confirmation_key(request)
            messages.error(request, str(exc))
            return _full_page_redirect(request, reverse("sales:create"))
        except ConfirmationAttemptFailedError as exc:
            # A late original lost the takeover race: recovery already
            # declared this attempt failed, so no Sale may be created. The
            # dead key is replaced and the Vendor is told nothing was
            # registered rather than being left with an unusable cart.
            _retire_confirmation_key(request)
            messages.error(request, str(exc))
            return _full_page_redirect(request, reverse("sales:create"))
        except SaleOperationNotPermittedError as exc:
            # The service is the authority on ``sales.create``. A revocation
            # landing between the view gate and the call is a permission
            # failure, not a server error: answer 403 and keep the cart so a
            # transient denial can be retried. The attempt is failed and its
            # key retired because this confirmation definitively registered
            # nothing; leaving it pending would block the next sale until the
            # lease expired for no reason.
            _fail_attempt_after_rejection(request, idempotency_key)
            _retire_confirmation_key(request)
            return HttpResponseForbidden(str(exc))
        except (
            ConfirmationAttemptRequiredError,
            ConfirmationAttemptNotOwnedError,
            SaleNotOwnedByVendorError,
        ):
            # The key was minted for a different user (a reused or forged
            # session) or its attempt vanished: drop the cart rather than leak
            # anything about the Sale it points at.
            _clear_cart(request)
            messages.error(request, CONFIRMATION_ATTEMPT_REJECTED_MESSAGE)
            return _full_page_redirect(request, reverse("sales:create"))
        except (
            UnresolvablePriceError,
            QuantityAboveMaximumError,
            InvalidQuantityError,
            EmptySaleItemsError,
        ) as exc:
            _fail_attempt_after_rejection(request, idempotency_key)
            _retire_confirmation_key(request)
            messages.error(
                request,
                f"{exc} Revise los productos del carrito.",
            )
            return _full_page_redirect(request, reverse("sales:create"))
        _finish_sale(request, sale)
        messages.success(request, SALE_REGISTERED_MESSAGE)
        return _full_page_redirect(request, reverse("sales:created", args=[sale.pk]))


def _load_sale_for_actor(
    request: HttpRequest,
    pk: uuid.UUID,
    *,
    related: tuple[str, ...] = (),
) -> Sale:
    """Load a Sale the current user may see, else raise ``Http404``.

    A Vendor may only access (view, modify, cancel, receipt) Sales they
    registered (BR-007); an Administrator may access any Sale (FR-021). A 404
    rather than a 403 is intentional: it avoids leaking which sale UUIDs exist
    to a Vendor who is not the registered one. The row is preloaded with the
    relations the sale pages render; ``related`` adds screen-specific ones
    (the receipt, for instance) so a caller never pays a lazy extra query per
    relation it did not declare.
    """
    user = cast(User, request.user)
    queryset = Sale.objects.select_related(
        "client",
        "vendor",
        *related,
    ).prefetch_related("items__product")
    try:
        sale = queryset.get(pk=pk)
    except Sale.DoesNotExist:
        raise Http404("No se encontró la venta.") from None
    if not can_view_sale(user, sale):
        raise Http404("No se encontró la venta.")
    return sale


@method_decorator(SALES_CREATE_PERMISSION, name="dispatch")
class VendorSaleCreatedView(View):
    """Show the Receipt immediately after a Sale is confirmed (US 33/35/50)."""

    def get(self, request: HttpRequest, pk: uuid.UUID) -> HttpResponse:
        """Render the newly generated receipt.

        Routed through the shared ownership load, not through a
        ``vendor=request.user`` filter of its own: "the sale I just
        registered" is the same authorization question as every other sale
        screen, and two views answering it differently is how a Vendor ends
        up reading a stranger's customer data.

        The audit transitions are loaded here for the same reason the
        standalone document loads them: this page renders the very same
        ``receipt_body.html``, and reopening the URL after a later
        modification or cancellation must not show a receipt that pretends
        none happened. A fresh registration simply has no such rows, so the
        block stays absent.

        Confirming is final (UIX-070): this page does not record a
        presentation or expect a later acknowledgment. The attempt behind the
        Sale remains only as the recovery handle for a lost response.
        """
        sale = _load_sale_for_actor(request, pk, related=("receipt",))
        ctx = {
            "sale": sale,
            "transitions": _sale_transitions(sale),
            # UIX-069: the receipt consumes the confirmation's success message
            # and lets it fade. UIX-072 extends the same transient lifecycle to
            # the Administrator's sale detail; every other screen keeps the
            # historical static message block.
            "messages_auto_dismiss_ms": SCREEN_MESSAGE_AUTO_DISMISS_MS,
        }
        ctx.update(_shell_context(request, "sales:my_sales", "Venta registrada"))
        return render(request, "sales/created.html", ctx)


@method_decorator(SALES_CREATE_PERMISSION, name="dispatch")
class VendorStartNewSaleView(View):
    """Close the previous registration and hand back a clean flow (US 68).

    The receipt's primary "Nueva venta" action posts here instead of simply
    linking to the registration screen, because two session facts belong to
    the *decision* to start over rather than to arriving at a screen: the
    in-progress cart is discarded (as ``change_client`` does it) and the
    recovery reference ticket 07 reads back on a retried confirmation is
    retired. Tying either to a GET would consume them on a reload or on the
    sidebar's own navigation - navigation is not the Vendor declaring the
    previous sale finished - so only this explicit action ends the
    reference's life (US 55-56), and every other way into the flow keeps a
    lost response retryable.

    ``register_sale`` and its idempotency contract are untouched; this is
    session presentation state only, no model, no migration.

    Confirming is final (UIX-070): a confirmed attempt needs no acknowledgment,
    so this endpoint never inspects or writes one. The only state that still
    blocks is a ``pending`` attempt, whose result is unknown; the Vendor is
    sent to the recovery screen because starting the next sale is exactly what
    must wait for that answer.
    """

    def post(self, request: HttpRequest) -> HttpResponse:
        """Retire the reference, discard the cart, return to the first step.

        The unresolved confirmation is handled first, before either session
        fact is touched: a pending attempt must not be silently discarded
        while its original request may still be running. A confirmed attempt
        is a closed sale and does not block the next one.

        Then the cart's ownership and confirmation gates are applied before
        anything is retired: a foreign cart is explained, and a cart with lines
        requires the hidden confirmation the shared dialog adds. Only then
        does the reference go and the cart clear, under the same ownership rule
        every cart-modifying endpoint follows (US 61-63). Both writes land in
        this one response's session save, so the slot the Vendor returns to is
        empty whichever branch produced the answer.

        The foreign-cart explanation is queued as a message on the redirect
        rather than handed back through ``_foreign_cart_response``'s partial,
        because this endpoint's answer is always a navigation to the
        registration screen: the created page carries no fragment target, so
        a partial would be filtered out by the shell's
        ``hx-select="#main-content"`` and the Vendor would see the click do
        nothing. The receipt form posts natively (UIX-069), so the browser
        loads the whole page and the queued notice renders at its top exactly
        as the create screen's own GET delivers the same notice.
        """
        blocked = _blocked_by_confirmation(request)
        if blocked is not None:
            return blocked
        if _drop_foreign_cart(request):
            messages.error(request, FOREIGN_CART_MESSAGE)
            return redirect("sales:create")
        unconfirmed = _cart_replacement_confirmation_error(request)
        if unconfirmed is not None:
            return unconfirmed
        _forget_last_confirmed_sale(request)
        _clear_cart(request)
        _mark_recovery_copy_for_clearing(request)
        return redirect("sales:create")


@method_decorator(SALES_CREATE_PERMISSION, name="dispatch")
class VendorDiscardCartView(View):
    """Discard the in-progress cart from the Vendor Home (UIX-041).

    The Home's "Venta en curso" card offers a discreet Descartar action behind
    the shared confirmation dialog. This endpoint is where that decision lands:
    it retires the server cart under the same ownership and expiry rules as
    every other cart touch, marks the local recovery copy as spent, and returns
    to Inicio with a confirmation. It never touches a registered Sale or the
    last-confirmed-receipt reference - discarding a draft is not starting a new
    sale, so the existing idempotency and recovery contracts stay untouched.

    A blocking confirmation attempt wins before anything is cleared: while the
    result is unknown, the Vendor must resolve it instead of pretending the
    draft is the only outstanding work. POST-only; a direct GET is a 405.
    """

    def post(self, request: HttpRequest) -> HttpResponse:
        """Clear the caller's draft and return to the Vendor Home."""
        blocked = _blocked_by_confirmation(request)
        if blocked is not None:
            return blocked
        if _drop_foreign_cart(request):
            messages.error(request, FOREIGN_CART_MESSAGE)
            return redirect("accounts:dashboard")
        unconfirmed = _cart_replacement_confirmation_error(request)
        if unconfirmed is not None:
            return unconfirmed
        if _get_cart(request) is None:
            messages.info(request, NO_ACTIVE_CART_MESSAGE)
            return redirect("accounts:dashboard")
        _clear_cart(request)
        _mark_recovery_copy_for_clearing(request)
        messages.success(request, ACTIVE_CART_DISCARDED_MESSAGE)
        return redirect("accounts:dashboard")


@method_decorator(SALES_RECOVERY_PERMISSION, name="dispatch")
class ConfirmationRecoveryView(View):
    """Show and resolve one uncertain sale confirmation (ADR 0017, ticket 07).

    The server finds the attempt by actor, never through the previous session
    or a key in ``localStorage``: after a logout - or from another device - a
    Vendor whose confirmation outcome is unknown still lands here and learns
    whether the Sale was registered. The lookup is actor-scoped, so another
    User's attempt is a 404, and the confirmed Sale is loaded through the
    same ownership rule as every other sale screen (BR-007).

    A GET resolves what happened: a pending attempt whose original request
    still holds the row (or is inside its lease) is reported as in progress,
    an attempt past its lease with no visible Sale is failed, and a visible
    Sale is confirmed. Confirming is final (UIX-070): the terminal result is
    rendered as the receipt, with a direct way back into the flow, and no
    acknowledgment POST or blocking state follows.

    No polling and no WebSockets: checking again is the explicit "Verificar
    de nuevo" GET the screen offers while the original request is still in
    progress.
    """

    def get(self, request: HttpRequest, pk: uuid.UUID) -> HttpResponse:
        """Resolve and render the attempt's current result."""
        actor = cast(User, request.user)
        attempt = get_object_or_404(SaleConfirmationAttempt, pk=pk, actor=actor)
        recovery = recover_confirmation_attempt(
            actor=actor, idempotency_key=attempt.idempotency_key
        )
        if recovery is None:
            raise Http404("No se encontró la confirmación.")
        return self._render(request, recovery.attempt, recovery.outcome)

    def _render(
        self,
        request: HttpRequest,
        attempt: SaleConfirmationAttempt,
        outcome: AttemptRecoveryOutcome,
    ) -> HttpResponse:
        """Render the result screen for one attempt.

        A confirmed Sale is loaded through the shared ownership guard and
        rendered with the definitive receipt representation - including the
        modified/cancelled indication ticket 04 added. Rendering records
        nothing: a confirmed attempt is already final.
        """
        sale: Sale | None = None
        transitions: dict[str, SaleTransition | None] | None = None
        if outcome == "confirmed":
            assert attempt.sale_id is not None
            sale = _load_sale_for_actor(request, attempt.sale_id, related=("receipt",))
            transitions = _sale_transitions(sale)
        ctx: dict[str, Any] = {
            "attempt": attempt,
            "outcome": outcome,
            "sale": sale,
            "transitions": transitions,
        }
        ctx.update(
            _shell_context(request, "sales:create", "Resultado de la confirmación")
        )
        return render(request, "sales/confirmation_result.html", ctx)


def _addable_products(
    sale: Sale,
    *,
    search: str = "",
    exclude: set[uuid.UUID] | None = None,
) -> list[tuple[Product, int]]:
    """Return the Products that may be added to a Sale being modified.

    Thin presentation wrapper: the "may be added" rule - active, priced for
    the Sale's Client, not already on the Sale, not already added in this
    edit - lives in ``addable_products_for_sale`` (the sales service). The
    modify screen and its search fragment call this so both render the exact
    same set the service would accept at submission.
    """
    return addable_products_for_sale(sale, search=search, exclude=exclude)


class _ModifyProductRowView(TypedDict):
    """One addable Product as the modify screen's catalog card renders it.

    ``availability`` is the informational stock figure of a Product under
    active control (S10), or None when the system has no known stock to show.
    The card renders its label ("Disponible: N", "Agotado" at zero) and
    disables adding at zero. ``max_quantity`` is the highest quantity the
    card may put on a new line: the real known balance (UIX-064) or the
    domain's ``MAX_ITEM_QUANTITY`` when stock is unknown.
    """

    product: Product
    price: int
    availability: VendorAvailability | None
    max_quantity: int


def _modify_product_rows(
    sale: Sale,
    *,
    search: str = "",
    exclude: set[uuid.UUID] | None = None,
) -> list[_ModifyProductRowView]:
    """Build display rows for the Products addable to a Sale.

    Delegates eligibility and price resolution to
    ``addable_products_for_sale`` and pays one inventory read for the whole
    listing (S10), never one per Product. The template renders the photo,
    code, price and availability from this row, so it never queries or
    compares a balance itself.
    """
    listing = _addable_products(sale, search=search, exclude=exclude)
    balances = available_balances(product for product, _ in listing)
    rows: list[_ModifyProductRowView] = []
    for product, price in listing:
        availability = vendor_availability(balances.get(product.pk))
        max_quantity = (
            min(MAX_ITEM_QUANTITY, max(1, availability.balance))
            if availability is not None
            else MAX_ITEM_QUANTITY
        )
        rows.append(
            _ModifyProductRowView(
                product=product,
                price=price,
                availability=availability,
                max_quantity=max_quantity,
            )
        )
    return rows


def _added_products_for(added: list[AddedSaleLine]) -> dict[uuid.UUID, Product]:
    """Return the persisted Products behind the submitted new lines.

    One read for the whole submission, shared by the rows the screen
    re-renders, the target the service applies and the price comparison that
    may block the save. A submitted product id that no longer resolves is
    simply absent: there is nothing to show or price.
    """
    if not added:
        return {}
    return {
        product.pk: product
        for product in Product.objects.filter(
            pk__in=[entry["product_pk"] for entry in added]
        )
    }


class _AddedProductRowView(TypedDict):
    """A server-rendered new line on the modify page.

    ``price`` is the current resolved price the line will use; ``reference``
    is the amount the Vendor was shown for it, rendered as empty when the
    submission carried none so the pending acceptance cannot be lost.
    ``subtotal`` is the display projection of price times quantity, so the
    order card can show it without template-side arithmetic.
    """

    product: Product
    quantity: int
    price: int
    reference: str
    subtotal: int


def _added_product_rows(
    sale: Sale,
    added: list[AddedSaleLine],
    products: dict[uuid.UUID, Product] | None = None,
) -> list[_AddedProductRowView]:
    """Resolve submitted ``new_qty_<pk>`` additions into display rows.

    Turns the form's ``added_products`` shape into rows carrying the
    persisted Product instance, the current price for the Sale's Client (the
    price the line will actually use) and the accepted reference the
    submission carried. The price decision - current price or "no longer
    priced" - comes from ``current_price_for`` (the service), never from a
    view re-running ``resolve_price``.

    A line submitted without a reference keeps an empty one here: the price
    this render shows must not be stamped as if the Vendor had already agreed
    to it, because that would let the next plain save skip the explicit
    acceptance.

    Args:
        sale: The Sale being modified (its Client prices the additions).
        added: The validated added-product entries from ``ModifySaleForm``.
        products: Optional prefetched products, so a request that already
            resolved them does not read them twice.

    Returns:
        A list of rows for the products that still exist (price 0 if it can
        no longer be resolved).
    """
    by_id = products if products is not None else _added_products_for(added)
    rows: list[_AddedProductRowView] = []
    for entry in added:
        product = by_id.get(entry["product_pk"])
        if product is None:
            continue
        price = current_price_for(sale.client, product)
        reference = entry["price"]
        effective_price = price or 0
        rows.append(
            _AddedProductRowView(
                product=product,
                quantity=entry["quantity"],
                price=effective_price,
                reference="" if reference is None else str(reference),
                subtotal=effective_price * entry["quantity"],
            )
        )
    return rows


def _target_items(
    form: ModifySaleForm,
    products: dict[uuid.UUID, Product],
) -> list[SaleItemUpdate]:
    """Build the service-level target lines from a validated modify form.

    Every existing SaleItem the submission did not remove contributes a line
    (its frozen ``unit_price`` is edited in place by the service) and each
    validated added product contributes a new line. Lines the Vendor marked
    for removal are simply absent from the target, which is how the service
    learns to drop them. The service is the authority on availability and
    prices; this only assembles the input it expects.

    Args:
        form: The validated ``ModifySaleForm`` for this Sale.
        products: The persisted Products behind the added lines.

    Returns:
        The ``SaleItemUpdate`` list for ``modify_sale``.
    """
    items: list[SaleItemUpdate] = []
    for item in form.kept_items:
        items.append(
            {
                "item": item,
                "product": None,
                "quantity": form.cleaned_data[f"{ITEM_QUANTITY_FIELD_PREFIX}{item.pk}"],
            }
        )
    added = form.cleaned_data["added_products"]
    for entry in added:
        product = products.get(entry["product_pk"])
        if product is None:
            continue
        items.append({"item": None, "product": product, "quantity": entry["quantity"]})
    return items


class _NewLinePriceDifferenceView(TypedDict):
    """One new line whose shown price no longer matches the current one.

    ``previous`` is the price the Vendor last saw - the accepted reference,
    or the price a previous difference block presented, or ``None`` when the
    submission carried no usable reference. ``current`` is what the domain
    resolves now. Both are whole COP integers: the block presents
    already-resolved amounts, never a browser-supplied one.
    """

    product: Product
    quantity: int
    previous: int | None
    current: int


def _new_line_price_differences(
    sale: Sale,
    form: ModifySaleForm,
) -> list[_NewLinePriceDifferenceView]:
    """Return the new lines whose shown price no longer matches the current one.

    Only *added* lines participate (BR-026): an existing line keeps its frozen
    ``unit_price`` and is never repriced, so there is nothing to reconfirm
    about it. The comparison is against the price ``addable_products_for_sale``
    resolves - the service's own current-price map - never against an amount
    taken from the submission; the submitted reference only decides whether
    the Vendor must be asked. A missing or unusable reference reads as "the
    shown price is unknown", so it is reconfirmed instead of saving at the
    current price.

    The eligibility rule is the service's too: a target it is about to reject
    for a structural reason (inactive Client or Product, a Product already on
    the Sale, an unresolvable price) is not turned into a price prompt. The
    guards run before the comparison, so the screen shows the correction/
    new-unit rejection instead of asking the Vendor to accept a price for an
    edit that cannot be saved anyway.

    Args:
        sale: The Sale being modified.
        form: The validated modification form.

    Returns:
        One entry per affected line, empty when nothing must be reconfirmed.
    """
    added = form.cleaned_data["added_products"]
    if not added:
        return []
    addable = {
        product.pk: (product, price)
        for product, price in addable_products_for_sale(sale)
    }
    presented = form.presented_prices
    differences: list[_NewLinePriceDifferenceView] = []
    for entry in added:
        resolved = addable.get(entry["product_pk"])
        if resolved is None:
            return []
        product, current = resolved
        accepted = entry["price"]
        if accepted == current:
            # The amount the Vendor saw is still the current one: nothing to
            # reconfirm, whether or not a stale presented snapshot exists.
            continue
        # The last amount on screen wins over the add-time reference, so a
        # second change reads "the price I just saw -> the new one" instead
        # of repeating the original price as if the first block never ran.
        # A snapshot equal to the current price is not a "previous": it is a
        # render that already showed this very amount without accepting it.
        previous = accepted
        presented_price = presented.get(str(product.pk))
        if (
            presented_price is not None
            and presented_price != current
            and presented_price != accepted
        ):
            previous = presented_price
        differences.append(
            _NewLinePriceDifferenceView(
                product=product,
                quantity=entry["quantity"],
                previous=previous,
                current=current,
            )
        )
    return differences


def _modification_presented_prices_still_hold(
    form: ModifySaleForm,
    differences: list[_NewLinePriceDifferenceView],
) -> bool:
    """Return whether an acceptance still matches the prices on screen.

    The acceptance consents to the amounts the difference block showed, not
    to whatever the price happens to be when the accept lands. Comparing the
    snapshot written by that render against the freshly resolved prices is
    what makes a second change re-present the difference instead of saving an
    amount nobody agreed to. A submission that presented nothing fails the
    check: there is no consent on file to honour.
    """
    presented = form.presented_prices
    return bool(differences) and all(
        presented.get(str(difference["product"].pk)) == difference["current"]
        for difference in differences
    )


def _adopt_presented_prices(
    form: ModifySaleForm,
    differences: list[_NewLinePriceDifferenceView],
) -> None:
    """Record the accepted prices as the added lines' new reference.

    Called only after an acceptance has been validated. The form is what the
    rejected-submission render rebuilds its hidden references from, so
    adopting here is what spares the Vendor accepting the very same prices a
    second time when the save fails for an unrelated reason (a stock
    shortfall, for instance) - the mirror of the cart's acceptance ordering.
    """
    accepted = {
        difference["product"].pk: difference["current"] for difference in differences
    }
    for entry in form.cleaned_data["added_products"]:
        price = accepted.get(entry["product_pk"])
        if price is not None:
            entry["price"] = price


def _target_total_for(
    form: ModifySaleForm,
    added_rows: list[_AddedProductRowView],
) -> int:
    """Return the total the submitted target state would produce.

    Existing lines contribute their frozen ``unit_price`` times the submitted
    quantity (or their current quantity while the form is unbound) and
    removed lines contribute nothing; added lines contribute the current
    price the screen resolved. This is a display projection of the same
    target ``modify_sale`` will apply, built from frozen or service-resolved
    amounts - never from a price taken out of the request.
    """
    cleaned = getattr(form, "cleaned_data", None) or {}
    total = 0
    for item in form.existing_items:
        if form.is_removed(item):
            continue
        quantity = cleaned.get(f"{ITEM_QUANTITY_FIELD_PREFIX}{item.pk}")
        if not isinstance(quantity, int):
            quantity = item.quantity
        total += item.unit_price * quantity
    for row in added_rows:
        total += row["price"] * row["quantity"]
    return total


@dataclass(frozen=True, slots=True)
class MySalesListState:
    """The canonical query-string state of the Vendor's own sales list.

    Every interaction preserves this state: ``period`` (``today`` / ``week`` /
    ``month`` / ``all``), ``date`` (one explicit calendar day), ``status`` (one
    ``Sale.Status`` value), ``q`` (search) and ``page``. It is the single
    source of truth for the list - a fresh GET with the same query string
    restores exactly the same list, so the view holds no server-side state and
    the URL stays shareable and reloadable.

    ``query`` is what the chips link to. Filters reset ``page`` to 1 here, in
    one place, because forgetting it is the classic way a Vendor ends up on
    page 4 of a list that now has two pages.
    """

    period: str = DEFAULT_PERIOD
    date: str = ""
    status: str = ""
    q: str = ""
    page: str = "1"

    def query(self, **overrides: str) -> str:
        """Return the URL-encoded query string for this state, with overrides.

        ``period`` and ``status`` are always serialized so the URL is
        self-describing. A date filter replaces the relative period (choosing
        "Otra fecha" while "Hoy" is active must not send both and let the
        reader guess which one wins), so overriding one clears the other.
        Empty ``q``, a default ``page`` of 1 and an unset ``date`` are omitted
        because a fresh GET restores them anyway.

        ``page`` resets to 1 whenever any filter moves: pagination follows the
        result set, not the history of how the Vendor got there.
        """
        data = asdict(self)
        data.update(overrides)
        filters = ("period", "date", "status", "q")
        if any(name in overrides for name in filters):
            data["page"] = "1"
        parts: list[tuple[str, str]] = []
        if data["period"]:
            parts.append(("period", data["period"]))
        if data["date"]:
            parts.append(("date", data["date"]))
        if data["status"]:
            parts.append(("status", data["status"]))
        if data["q"]:
            parts.append(("q", data["q"]))
        if data["page"] != "1":
            parts.append(("page", data["page"]))
        return urlencode(parts)

    def url(self, **overrides: str) -> str:
        """Return the absolute ``sales:my_sales`` URL for this state."""
        query = self.query(**overrides)
        return (
            f"{reverse('sales:my_sales')}?{query}"
            if query
            else reverse("sales:my_sales")
        )

    def period_chips(self) -> list[dict[str, Any]]:
        """Return the period chips, each with the URL it navigates to.

        Built here rather than in the template because Django's template
        language cannot pass the keyword overrides ``query`` needs, and
        because "which chip is current" is a decision about two axes at once:
        an explicit date is the more specific answer, so it wins over the
        relative period it replaced.
        """
        current = self.date or self.period
        return [
            {
                "value": value,
                "label": label,
                "url": self.url(period=value, date=""),
                "is_current": value == current,
            }
            for value, label in PERIOD_CHOICES
        ]

    def status_chips(self) -> list[dict[str, Any]]:
        """Return the status chips, each preserving the time axis and search."""
        return [
            {
                "value": value,
                "label": label,
                "url": self.url(status=value),
                "is_current": value == self.status,
            }
            for value, label in SALE_STATUS_CHOICES
        ]

    @property
    def has_active_filter(self) -> bool:
        """Whether anything narrows the list below every Sale the Vendor has.

        One decision, asked in one place: the empty-state message and the
        "clear filters" affordance both need it, and a template that re-derives
        it from the same three fields is a third copy free to drift.
        """
        return bool(self.period != DEFAULT_PERIOD or self.date or self.status or self.q)


def _parse_my_sales_state(request: HttpRequest) -> MySalesListState:
    """Build the canonical list state from a GET query string.

    Values outside the vocabulary fall back to their default rather than
    raising: a stale bookmark or a hand-edited URL should show the unfiltered
    list, not a 400. Parsing once here keeps the rest of the view free of
    defensive checks and stops a junk parameter from being echoed back into
    the list's own links.
    """
    get = request.GET
    period = get.get("period", DEFAULT_PERIOD)
    if period not in dict(PERIOD_CHOICES):
        period = DEFAULT_PERIOD
    status = get.get("status", "")
    if status and status not in dict(SALE_STATUS_CHOICES):
        status = ""
    raw_date = get.get("date", "").strip()
    parsed_date = ""
    if raw_date:
        try:
            parsed = date.fromisoformat(raw_date)
        except ValueError:
            parsed = None
        if parsed is not None:
            parsed_date = parsed.isoformat()
    page = get.get("page", "1")
    # A page below 1 is not a page number. Django's ``get_page`` clamps an
    # empty page to the *last* one, so "page=0" would silently show the tail
    # of the list - which reads as data loss rather than as a clamp.
    return MySalesListState(
        period=period,
        date=parsed_date,
        status=status,
        q=get.get("q", "").strip(),
        page=page if page.isdigit() and int(page) >= 1 else "1",
    )


def _my_sales_period_range(
    state: MySalesListState,
) -> tuple[datetime, datetime] | None:
    """Return the inclusive/exclusive local range the period covers, or None.

    The edges come from :func:`core.local_day.local_day_window` for a single
    day and :func:`core.local_day.local_day_start` for a multi-day range, so
    "Hoy" means today in ``America/Bogota`` and the boundaries match the
    Administrator's date filter exactly. ``None`` means "no time axis": either
    ``all`` or an explicit date (which wins over the period).
    """
    if state.date:
        return local_day_window(date.fromisoformat(state.date))
    today = timezone.localdate()
    if state.period == "today":
        return local_day_window(today)
    if state.period == "week":
        monday = today - timedelta(days=today.weekday())
        sunday = monday + timedelta(days=6)
        return local_day_start(monday), local_day_start(sunday + timedelta(days=1))
    if state.period == "month":
        first = today.replace(day=1)
        if first.month == 12:
            following = first.replace(year=first.year + 1, month=1)
        else:
            following = first.replace(month=first.month + 1)
        return local_day_start(first), local_day_start(following)
    return None


def _my_sales_queryset(state: MySalesListState, user: User) -> QuerySet[Sale]:
    """Return the Vendor's own Sales narrowed by the list state.

    Scoped to ``user`` before any filter, so nothing else in this screen can
    widen it. Search runs against the frozen ``client_business_name`` and
    ``client_full_name`` copies (ADR 0010), never the live ``Sale.client``:
    the screen displays the snapshot, so searching the live relation would
    make a historical sale visible but unsearchable by the name on it.

    Ordering appends ``-pk`` as a tie-breaker so two sales in the same instant
    keep a fixed relative position - required for pagination to be stable.
    """
    sales = Sale.objects.filter(vendor=user)
    period_range = _my_sales_period_range(state)
    if period_range is not None:
        lower, upper = period_range
        sales = sales.filter(created_at__gte=lower, created_at__lt=upper)
    if state.status:
        sales = sales.filter(status=state.status)
    if state.q:
        sales = sales.filter(
            Q(client_business_name__icontains=state.q)
            | Q(client_full_name__icontains=state.q)
        )
    return sales.order_by("-created_at", "-pk")


def _my_sales_page_links(
    state: MySalesListState, paginator: Paginator[Sale], current_page: int
) -> list[dict[str, Any]]:
    """Return the template-ready page links, each preserving the filters.

    Every page link is built from ``state.url(page=...)``, so paging through a
    filtered or searched list keeps that state: a Vendor on page 3 of "Hoy +
    La Esperanza" must not have to re-apply either to reach page 4. The
    ellipsis marker is flagged rather than rendered, because a disabled
    ellipsis is a dead control.
    """
    links: list[dict[str, Any]] = []
    for item in paginator.get_elided_page_range(
        current_page, on_each_side=1, on_ends=1
    ):
        if str(item) == str(paginator.ELLIPSIS):
            links.append(
                {"number": None, "href": "", "is_current": False, "is_ellipsis": True}
            )
        else:
            links.append(
                {
                    "number": item,
                    "href": state.url(page=str(item)),
                    "is_current": item == current_page,
                    "is_ellipsis": False,
                }
            )
    return links


def _my_sales_empty_message(state: MySalesListState, has_any_sales: bool) -> str:
    """Return the empty-state sentence that fits the situation.

    Two empties that need different replies: "you have never sold anything"
    wants a call to register a sale, while "nothing matches" wants the filters
    cleared. Collapsing them into one message either nags a new Vendor about
    filters they never set, or leaves a busy one with no way to tell that the
    filter they did set is the reason.
    """
    if not has_any_sales and not state.q and not state.status:
        return "Aún no has registrado ventas."
    if state.period == "today" and not state.date:
        return "No tienes ventas registradas hoy."
    if state.period == "week" and not state.date:
        return "No tienes ventas registradas esta semana."
    if state.period == "month" and not state.date:
        return "No tienes ventas registradas este mes."
    return "No tienes ventas que coincidan con estos filtros."


@method_decorator(SALES_VIEW_OWN_PERMISSION, name="dispatch")
class VendorMySalesListView(View):
    """List of the current Vendor's own Sales ("Mis ventas", US 41).

    Fully query-string driven (``period``, ``date``, ``status``, ``q``,
    ``page``): a fresh GET restores the same list, so the view holds no
    server-side state. Scoped to the logged-in Vendor - a Vendor only ever
    sees the Sales they registered - and an Administrator reaching this page
    sees their own registered Sales too; their full system-wide view is
    ``AdminSalesListView``.

    The filter chips are plain GET links and therefore ride the shell's
    boosted navigation rather than a page-level HTMX swap, which would need
    its own explicit ``hx-select``. The search field is the one interaction
    that swaps only ``#my-sales-results``: the input sits outside that region
    precisely so the swap cannot replace the element the Vendor is typing
    into, which is what keeps focus in the field.

    This screen queries and operates; ``reports`` owns aggregation, so there
    is no period total here.
    """

    def get(self, request: HttpRequest) -> HttpResponse:
        """Render the Vendor's own sales list for the requested state."""
        user = cast(User, request.user)
        state = _parse_my_sales_state(request)
        sales = _my_sales_queryset(state, user)
        paginator = Paginator(sales, MY_SALES_PAGE_SIZE)
        page_obj = paginator.get_page(state.page)

        ctx = {
            "sales": page_obj.object_list,
            "state": state,
            "page_obj": page_obj,
            "page_links": _my_sales_page_links(state, paginator, page_obj.number),
            "previous_url": (
                state.url(page=str(page_obj.previous_page_number()))
                if page_obj.has_previous()
                else ""
            ),
            "next_url": (
                state.url(page=str(page_obj.next_page_number()))
                if page_obj.has_next()
                else ""
            ),
            "clear_url": state.url(period="all", date="", status="", q=""),
            "period_choices": PERIOD_CHOICES,
            "status_choices": SALE_STATUS_CHOICES,
            # The native "Otra fecha" picker's ceiling. A Sale cannot exist in
            # the future, so offering tomorrow (or next month) only produces a
            # pointless empty query. ``timezone.localdate`` (not
            # ``date.today``) because the business runs on ``America/Bogota``
            # and the server host need not be on that clock. The bound is a UX
            # layer, exactly as on the Administrator list and the export
            # dialog: a hand-edited URL still answers with an empty list.
            "today": timezone.localdate(),
            "empty_message": _my_sales_empty_message(
                state, Sale.objects.filter(vendor=user).exists()
            ),
            "can_create": has_permission(user, "sales.create"),
        }
        ctx.update(_shell_context(request, "sales:my_sales", "Mis ventas"))
        return render(request, "sales/my_sales.html", ctx)


@dataclass(frozen=True, slots=True)
class SaleTransition:
    """One audit entry rendered on the Vendor's sale detail.

    Why the audit trail and not a ``modified_at`` column on ``Sale``:
    ``AuditLog`` already records the actor and the timestamp of every
    transition and is append-only (ADR 0002), so a new column would be a
    second source of truth free to disagree with it. Reading the trail also
    means the screen keeps working for sales that were modified before this
    field existed, without a data migration to backfill.
    """

    when: datetime
    by: str


def _sale_transitions(sale: Sale) -> dict[str, SaleTransition | None]:
    """Return the latest modification and cancellation of ``sale``.

    A plain read, so it belongs here rather than in a service: no rule is
    applied, no write happens. Both transitions come from **one** query - a
    Vendor's sale can carry dozens of ``SALE_MODIFIED`` rows (one per changed
    line), and reading them per line would make the query count scale with the
    size of the cart on a phone.

    The receipt uses the same read, deliberately for both statuses: a Sale
    that was modified and later cancelled must still show its modification as
    historical reference, so the query is never narrowed by ``sale.status``.
    That is a fact about the trail, not about the Sale's current state.
    """
    entries = (
        AuditLog.objects.filter(
            entity_type=SALE_ENTITY_TYPE,
            entity_id=sale.pk,
            action__in=(
                AuditLog.Action.SALE_MODIFIED,
                AuditLog.Action.SALE_CANCELLED,
            ),
        )
        .select_related("user")
        .order_by("created_at", "pk")
    )
    # ``action`` is a plain CharField at type level, so the mapping is keyed by
    # the raw value and looked up with the enum members (TextChoices values are
    # str subclasses, so both keys are the same strings).
    latest: dict[str, AuditLog] = {entry.action: entry for entry in entries}
    modified = latest.get(AuditLog.Action.SALE_MODIFIED)
    cancelled = latest.get(AuditLog.Action.SALE_CANCELLED)
    return {
        "modified": None if modified is None else _as_transition(modified),
        "cancelled": None if cancelled is None else _as_transition(cancelled),
    }


def _as_transition(entry: AuditLog) -> SaleTransition:
    """Return one audit entry as a displayable transition.

    A system-initiated audit row has no user; the screen then says "por"
    nothing rather than showing a blank actor. The author of a Sale
    modification is always a real account with mandatory first and last names
    (the ``User`` table's check constraint), so the name is never empty.
    """
    user = entry.user
    return SaleTransition(
        when=entry.created_at,
        by="" if user is None else user.get_full_name(),
    )


@method_decorator(SALES_VIEW_OWN_PERMISSION, name="dispatch")
class VendorSaleDetailView(View):
    """Detail of one of the current Vendor's Sales (US 42).

    Shows the line items with product, quantity, frozen unit_price, and
    subtotal. Modification and cancellation actions are offered only while
    the Sale is not cancelled (cancelled sales are read-only everywhere) and
    only when ``sale_action_decision`` grants the action to this actor - the
    exact decision ``modify_sale`` / ``cancel_sale`` enforce, so the buttons
    and the endpoints cannot disagree.

    Also the one place a Vendor can reach the Receipt of a sale they
    registered: ``sales:receipt`` renders the same document inside the mobile
    Application Shell (BUG-045), so the Vendor keeps the hamburger navigation
    and the back link returns to this detail instead of the Administrator list.
    """

    def get(self, request: HttpRequest, pk: uuid.UUID) -> HttpResponse:
        """Render one of the current Vendor's sales in detail."""
        sale = _load_sale_for_actor(request, pk)
        user = cast(User, request.user)
        effective = get_effective_permissions(user)
        can_update = sale_action_decision(
            user, sale, "update", effective=effective
        ) in ("all", "own")
        can_cancel = sale_action_decision(
            user, sale, "cancel", effective=effective
        ) in ("all", "own")
        ctx = {
            "sale": sale,
            "transitions": _sale_transitions(sale),
            # The review and reopen routes need the update scope, so a viewer
            # who cannot act must not be offered a link that would answer 403.
            "pending_conflict": (
                can_update and _load_modification_conflict(request, sale) is not None
            ),
            "can_update": can_update,
            "can_cancel": can_cancel,
            # UIX-120: the cancellation POST redirects here with its success
            # message. This screen owns the same transient acknowledgement as
            # the Administrator detail (UIX-072), so the Vendor's "La venta fue
            # anulada." banner gains the close control and the four-second fade
            # instead of the historical static block. Errors and warnings still
            # wait to be dismissed.
            "messages_auto_dismiss_ms": SCREEN_MESSAGE_AUTO_DISMISS_MS,
        }
        ctx.update(_shell_context(request, "sales:my_sales", "Detalle de venta"))
        return render(request, "sales/detail.html", ctx)


@method_decorator(SALES_VIEW_OWN_PERMISSION, name="dispatch")
class VendorSaleReceiptView(View):
    """The receipt of one of the current Vendor's Sales, inside the mobile shell.

    BUG-045: the Vendor detail used to link to ``sales:admin_sale_receipt``,
    a standalone document with the Administrator's header and a back link to
    ``/ventas/`` - a route the Vendor cannot open (403). The receipt itself is
    the same document as on the Administrator surface (one Sale, one Receipt),
    rendered through the shared ``receipt_body.html``; only its chrome differs:
    this wrapper extends the Application Shell so the mobile header and its
    hamburger survive, and its back link returns to the Vendor's own detail.

    A Vendor reaches only the receipts they issued (BR-007), through the same
    ``_load_sale_for_actor`` ownership rule as every other sale screen. The
    ``sales.view_own`` gate is the Vendor capability; an Administrator reads
    any receipt through ``sales:admin_sale_receipt``.

    The receipt is a read-time rendering of the frozen Sale values (ADR 0010),
    never a new document, so opening it after a modification or cancellation
    shows the same indication and audit reference as the Administrator copy.
    """

    def get(self, request: HttpRequest, pk: uuid.UUID) -> HttpResponse:
        """Render the Vendor's in-shell receipt for a Sale they registered."""
        sale = _load_sale_for_actor(request, pk, related=("receipt",))
        ctx = {
            "sale": sale,
            "transitions": _sale_transitions(sale),
        }
        ctx.update(_shell_context(request, "sales:my_sales", "Comprobante"))
        return render(request, "sales/vendor_receipt.html", ctx)


#: The two notices the modification screen can carry about a saved attempt.
#: They are mutually exclusive by construction: one status value instead of
#: two independent booleans makes the impossible combination unrepresentable.
MODIFY_CONFLICT_NOTICE_PENDING = "pending"
MODIFY_CONFLICT_NOTICE_REAPPLY = "reapply"


def _modify_context(
    sale: Sale,
    form: ModifySaleForm,
    added_rows: list[_AddedProductRowView],
    available_products: list[_ModifyProductRowView],
    *,
    search: str,
    request: HttpRequest,
    price_differences: list[_NewLinePriceDifferenceView] | None = None,
    conflict_notice: str = "",
) -> dict[str, Any]:
    """Build the shared context for the modify page renders.

    The editable state comes from ``modification_editability`` - the same
    BR-024 classification ``modify_sale`` enforces - so the screen never
    re-derives "can this line grow?" from the Product and PriceList. A
    blocked line's quantity widget gets the current quantity as its ``max``
    (browser guidance only; the service remains the authority) and the
    sentence that names the reason and the allowed corrections.
    ``target_total`` is the display projection of the submitted state, so the
    running total the Vendor sees matches the lines above it - the same
    number the difference block states when a price moved.

    ``available_products`` are the catalog rows the left column renders;
    they carry the photo, code, price and stock figure the screen shows.

    ``conflict_notice`` is either empty, ``pending`` (the ordinary editor
    points at a saved attempt it deliberately did not prefill) or ``reapply``
    (the render reached from the explicit reopen and using the Sale's current
    version). It is a notice, never a prefill: only the reopen route builds
    the form data from the attempt.

    The sidebar entry follows the actor's role: an Administrator reviewing a
    sale keeps "Ventas" highlighted, while a Vendor keeps "Mis ventas". The
    route is shared, so the role - not the URL - is the signal.
    """
    editability = modification_editability(sale)
    blocks = {state.item.pk: state.increase_block for state in editability.lines}
    can_remove = len(form.existing_items) > 1
    existing_rows = []
    for item in form.existing_items:
        block = blocks.get(item.pk)
        field_name = f"{ITEM_QUANTITY_FIELD_PREFIX}{item.pk}"
        quantity_field = form[field_name]
        max_quantity = item.quantity if block is not None else MAX_ITEM_QUANTITY
        quantity_field.field.widget.attrs["max"] = str(max_quantity)
        display_quantity = _display_line_quantity(
            form, field_name=field_name, fallback=item.quantity
        )
        existing_rows.append(
            {
                "item": item,
                "field": quantity_field,
                "field_name": field_name,
                "remove_field": form[f"{REMOVE_ITEM_FIELD_PREFIX}{item.pk}"],
                "remove_field_name": f"{REMOVE_ITEM_FIELD_PREFIX}{item.pk}",
                "is_removed": form.is_removed(item),
                "subtotal": item.unit_price * display_quantity,
                "increase_block_message": (
                    _increase_block_message(block, can_remove=can_remove)
                    if block is not None
                    else None
                ),
            }
        )
    ctx: dict[str, Any] = {
        "sale": sale,
        "form": form,
        "version_field": form["version"],
        "existing_rows": existing_rows,
        "added_rows": added_rows,
        "available_products": available_products,
        "search": search,
        "client_can_add_products": editability.client_is_active,
        "inactive_client_message": (
            None
            if editability.client_is_active
            else _inactive_client_modification_message(can_remove=can_remove)
        ),
        "price_differences": price_differences or [],
        "target_total": _target_total_for(form, added_rows),
        "conflict_notice": conflict_notice,
        "reapply_conflict_field": REAPPLY_CONFLICT_FIELD,
        "structure_field": MODIFICATION_FORM_STRUCTURE_FIELD,
        "structure_token": _signed_form_structure(
            sale,
            form,
            cast(User, request.user),
        ),
        "back_url": _sale_detail_url(request, sale),
        "modify_action": _modify_action_url(request, sale),
    }
    page_title = (
        "Reaplicar intento"
        if conflict_notice == MODIFY_CONFLICT_NOTICE_REAPPLY
        else "Modificar venta"
    )
    active_nav = (
        "sales:admin_sales_list"
        if can_access_admin_dashboard(cast(User, request.user))
        else "sales:my_sales"
    )
    ctx.update(_shell_context(request, active_nav, page_title))
    return ctx


def _sale_detail_url(request: HttpRequest, sale: Sale) -> str:
    """Return the sale detail URL of the actor's own surface.

    The modify route is shared by both roles, but the way back must not
    cross surfaces: an Administrator returns to the sale's Administration
    detail, while a Vendor returns to "Mis ventas". The role decides, exactly
    as it decides the sidebar entry.
    """
    url_name = (
        "sales:admin_sale_detail"
        if can_access_admin_dashboard(cast(User, request.user))
        else "sales:detail"
    )
    return reverse(url_name, args=[sale.pk])


def _modify_action_url(request: HttpRequest, sale: Sale) -> str:
    """Return the modify URL the rendered form should post back to.

    The Administrator has a canonical entry point under ``/ventas/`` while
    the Vendor keeps ``/mis-ventas/``. The form posts to the surface that
    rendered it, so a conflict re-render reached from the review screen keeps
    posting to the ordinary modify endpoint rather than to a GET-only route.
    """
    resolver_match = request.resolver_match
    url_name = (
        "sales:admin_modify"
        if resolver_match is not None and resolver_match.url_name == "admin_modify"
        else "sales:modify"
    )
    return reverse(url_name, args=[sale.pk])


def _display_line_quantity(
    form: ModifySaleForm,
    *,
    field_name: str,
    fallback: int,
) -> int:
    """Return the quantity a line's subtotal should display.

    Mirrors :func:`_target_total_for`: a validated submission contributes the
    quantity the Vendor typed, while an invalid one falls back to the line's
    stored quantity, so the subtotal and the running total never disagree
    about what the page is showing.
    """
    cleaned = getattr(form, "cleaned_data", None) or {}
    value = cleaned.get(field_name)
    return value if isinstance(value, int) else fallback


@method_decorator(SALES_UPDATE_SHARED_PERMISSION, name="dispatch")
class VendorModifySaleView(View):
    """Edit an existing Sale's quantities, drop lines, and add new ones (US 43-46).

    The target state is submitted as one form: each existing SaleItem has a
    quantity field (its ``unit_price`` stays frozen) and a remove checkbox,
    and newly added Products are submitted as ``new_qty_<product_pk>``
    inputs built client-side. The whole target is validated by
    ``ModifySaleForm`` and applied atomically by ``modify_sale``; a failed
    submission re-renders the page with the submitted values preserved.
    Cancelled sales are read-only and redirect to the detail page.

    The form also carries the ``Sale.version`` the screen read. If the sale
    changed underneath (another tab, another person), ``modify_sale`` rejects
    the save instead of overwriting it; the rejected target is stored as
    session form state and the Vendor is sent to the conflict review, where
    the current Sale and the attempt are shown side by side and reopening is
    an explicit action against the current version (ticket 10). A modification
    that exceeds a controlled Product's balance is rejected whole by
    ``modify_sale`` (``InsufficientStockError``); the view only re-renders the
    submitted form with the domain's message, so the Sale, its version, its
    audit trail and the ledger keep their previous state.
    """

    def get(self, request: HttpRequest, pk: uuid.UUID) -> HttpResponse:
        """Render the modification form for a sale."""
        sale = _load_sale_for_actor(request, pk)
        if sale.status == Sale.Status.CANCELLED:
            return redirect(_sale_detail_url(request, sale))
        form = ModifySaleForm(sale)
        conflict = _load_modification_conflict(request, sale)
        return render(
            request,
            "sales/modify.html",
            _modify_context(
                sale,
                form,
                [],
                _modify_product_rows(sale),
                search="",
                request=request,
                conflict_notice=(
                    MODIFY_CONFLICT_NOTICE_PENDING if conflict is not None else ""
                ),
            ),
        )

    def post(self, request: HttpRequest, pk: uuid.UUID) -> HttpResponse:
        """Apply the submitted target state via ``modify_sale``.

        A valid submission is first checked against the prices the Vendor was
        shown for its new lines (BR-026). When one of them moved, nothing is
        written: the page re-renders with previous -> new and the updated
        total, and only the explicit ``accept_prices`` action saves with the
        current prices - in the same step, through the same ``modify_sale``
        call. The acceptance is validated against the prices that render put
        on screen, so a further change re-presents the difference. Existing
        lines never participate: they keep their frozen ``unit_price``.
        """
        sale = _load_sale_for_actor(request, pk)
        form = ModifySaleForm(sale, request.POST)
        if sale.status == Sale.Status.CANCELLED:
            # A tab opened before the cancellation can still submit a complete
            # target. It is not applicable, but it is still the Vendor's work:
            # keep it for the review when the shape is valid, so the screen can
            # show the cancelled Sale and the attempt and withhold the prefill.
            if form.is_valid():
                _store_modification_conflict(request, sale, form)
                return redirect("sales:modify_conflict", pk=sale.pk)
            # An invalid form can still prove a structural conflict: the signed
            # render token shows that a line appeared after the form was drawn.
            # It is kept for review too; the cancelled status still withholds
            # every reapply path.
            if _store_stale_structure_conflict(request, sale, form) is not None:
                return redirect("sales:modify_conflict", pk=sale.pk)
            messages.error(
                request,
                "Una venta cancelada es de solo lectura y no puede modificarse.",
            )
            return redirect(_sale_detail_url(request, sale))
        if not form.is_valid():
            if _store_stale_structure_conflict(request, sale, form) is not None:
                return redirect("sales:modify_conflict", pk=sale.pk)
            return self._render_invalid(request, sale, form)
        added = form.cleaned_data["added_products"]
        products = _added_products_for(added)
        differences = _new_line_price_differences(sale, form)
        if differences and (
            not form.cleaned_data.get("accept_prices")
            or not _modification_presented_prices_still_hold(form, differences)
        ):
            return self._render_invalid(
                request, sale, form, products, price_differences=differences
            )
        if differences:
            _adopt_presented_prices(form, differences)
        version_before = sale.version
        try:
            modified = modify_sale(
                sale=sale,
                actor=cast(User, request.user),
                items=_target_items(form, products),
                expected_version=form.cleaned_data["version"],
            )
        except SaleOperationNotPermittedError:
            raise Http404("No se encontró la venta.") from None
        except SaleNotOwnedByVendorError:
            raise Http404("No se encontró la venta.") from None
        except SaleVersionConflictError:
            # The edit is not applied, but it is not lost either: the target
            # state is kept as session form state so the Vendor can review the
            # current Sale against it and explicitly reopen the form. Nothing
            # here writes the Sale, its audit trail or its stock.
            _store_modification_conflict(request, sale, form)
            return redirect("sales:modify_conflict", pk=sale.pk)
        except CannotModifyCancelledSaleError:
            # The Sale was active when the form was loaded and was cancelled
            # before the service could lock it. The edit cannot be applied,
            # but it is still the Vendor's work: keep it for the review, which
            # will show the cancelled state and withhold the prefill.
            _store_modification_conflict(request, sale, form)
            return redirect("sales:modify_conflict", pk=sale.pk)
        except (
            InactiveClientForModificationError,
            InactiveProductForSaleError,
            ProductAlreadyInSaleError,
            InsufficientStockError,
            QuantityAboveMaximumError,
        ) as exc:
            messages.error(request, str(exc))
            return self._render_invalid(request, sale, form, products)
        except UnresolvablePriceForIncreaseError as exc:
            # The message already names the line, the reason and the
            # corrections that remain, so it is shown verbatim.
            messages.error(request, str(exc))
            return self._render_invalid(request, sale, form, products)
        except UnresolvablePriceError as exc:
            messages.error(
                request,
                f"{exc} Revisa los precios antes de modificar la venta.",
            )
            return self._render_invalid(request, sale, form, products)
        # A real save consumes the attempt for this Sale. A no-op save does not
        # by itself: the ordinary editor does not prefill the attempt, so a
        # Vendor pressing Save without changing anything must not destroy work
        # they never reviewed. The explicit reopen carries a hidden marker, so
        # a reapply whose target is already current consumes it even though
        # ``modify_sale`` applied no change. Attempts for other Sales are left
        # alone too.
        reapplying = bool(request.POST.get(REAPPLY_CONFLICT_FIELD))
        if reapplying or modified.version != version_before:
            _clear_modification_conflict(request, sale_id=modified.pk)
        messages.success(request, SALE_MODIFIED_MESSAGE)
        return redirect(_sale_detail_url(request, modified))

    def _render_invalid(
        self,
        request: HttpRequest,
        sale: Sale,
        form: ModifySaleForm,
        products: dict[uuid.UUID, Product] | None = None,
        *,
        price_differences: list[_NewLinePriceDifferenceView] | None = None,
    ) -> HttpResponse:
        """Re-render the modify page, preserving the submitted additions.

        After a failed submission the page is re-rendered with form errors
        (inline) and the client-side ``new_qty_<pk>`` lines reconstructed
        server-side, so the Vendor does not lose their edits. The submitted
        target survives in full - quantities, removals and every other new
        product - because the same bound form is rendered again.

        A pending price difference is presented here too, never silently
        dropped: the caller that blocked the save passes the differences it
        just computed, and a render reached from a service rejection asks the
        same domain question itself. That keeps one rule for every rejected
        render - nothing is saved at a price the Vendor has not seen and
        accepted - while the prices the render displays are stamped into
        ``presented_price_<pk>`` fields so the acceptance can be checked
        against exactly what is on screen.

        A plain browser submission answers 400; the boosted form (HTMX) gets
        the same page with 200, because HTMX does not swap a 4xx by default
        and the Vendor would otherwise see the error nowhere.
        """
        added = form.cleaned_data["added_products"]
        exclude: set[uuid.UUID] | None = (
            {entry["product_pk"] for entry in added} if added else None
        )
        resolved_products = (
            products if products is not None else _added_products_for(added)
        )
        differences = (
            price_differences
            if price_differences is not None
            else _new_line_price_differences(sale, form)
        )
        return render(
            request,
            "sales/modify.html",
            _modify_context(
                sale,
                form,
                _added_product_rows(sale, added, resolved_products),
                _modify_product_rows(sale, exclude=exclude),
                search="",
                request=request,
                price_differences=differences,
            ),
            status=200 if _is_htmx(request) else 400,
        )


class _ModificationConflictAttemptRowView(TypedDict):
    """One existing line as the saved attempt wanted it, beside the current one.

    ``missing`` means the SaleItem the attempt edited no longer exists. It
    blocks the prefill only when the attempt wanted to keep that line; a
    missing line the attempt wanted removed is already in the requested state
    and the screen says so instead of flagging it as a conflict.
    """

    product_name: str
    quantity: int
    removed: bool
    current_quantity: int | None
    missing: bool


class _ModificationConflictAdditionRowView(TypedDict):
    """One new line the saved attempt wanted to add."""

    product_name: str
    quantity: int
    unavailable: bool


def _reapply_blocked_reason(
    sale: Sale,
    conflict: ModificationConflict,
    *,
    current_items: list[SaleItem],
    products: dict[uuid.UUID, Product],
) -> str:
    """Return why the attempt cannot be prefilled, or ``""`` when it can.

    One decision shared by the review screen and the reopen route, so the
    button the Vendor sees and the endpoint it calls cannot disagree. The
    reasons are presentation-level structural facts; every business rule is
    still revalidated by ``modify_sale`` when the form is saved.
    """
    if sale.status == Sale.Status.CANCELLED:
        return MODIFICATION_CONFLICT_CANCELLED_MESSAGE
    if any(addition.product_id not in products for addition in conflict.added):
        return MODIFICATION_CONFLICT_MISSING_PRODUCT_MESSAGE
    if any(item.pk not in conflict.item_ids for item in current_items):
        return MODIFICATION_CONFLICT_NEW_LINE_MESSAGE
    if not structure_is_compatible(
        conflict,
        current_item_ids={item.pk for item in current_items},
        current_product_ids={item.product_id for item in current_items},
    ):
        return MODIFICATION_CONFLICT_INCOMPATIBLE_MESSAGE
    return ""


def _modification_conflict_context(
    request: HttpRequest,
    sale: Sale,
    conflict: ModificationConflict,
) -> dict[str, Any]:
    """Build the review screen's current-versus-attempt comparison.

    The current state is the Sale exactly as it stands now; the attempt is the
    target the Vendor submitted, rendered with the names the current lines
    carry. Nothing is merged: the two lists sit side by side so the decision
    to reapply is informed and explicit. ``can_reapply`` comes from the single
    structural decision ``_reapply_blocked_reason`` - a cancelled Sale, a
    changed line set or a missing added Product all block the prefill and
    carry the reason that explains it.
    """
    current_items = list(sale.items.all())
    current_by_item = {item.pk: item for item in current_items}

    needed_product_ids = {
        line.product_id
        for line in conflict.lines
        if line.item_id not in current_by_item
    }
    needed_product_ids.update(conflict.added_product_ids)
    products = Product.objects.in_bulk(needed_product_ids)

    attempt_rows: list[_ModificationConflictAttemptRowView] = []
    for line in conflict.lines:
        item = current_by_item.get(line.item_id)
        if item is not None:
            product_name = item.product_name or item.product.name
        else:
            product = products.get(line.product_id)
            product_name = (
                product.name if product is not None else "Producto no disponible"
            )
        attempt_rows.append(
            _ModificationConflictAttemptRowView(
                product_name=product_name,
                quantity=line.quantity,
                removed=line.removed,
                current_quantity=None if item is None else item.quantity,
                missing=item is None,
            )
        )

    added_rows: list[_ModificationConflictAdditionRowView] = []
    for addition in conflict.added:
        product = products.get(addition.product_id)
        added_rows.append(
            _ModificationConflictAdditionRowView(
                product_name=(
                    product.name if product is not None else "Producto no disponible"
                ),
                quantity=addition.quantity,
                unavailable=product is None,
            )
        )

    blocked_reason = _reapply_blocked_reason(
        sale,
        conflict,
        current_items=current_items,
        products=products,
    )
    ctx: dict[str, Any] = {
        "sale": sale,
        "conflict": conflict,
        "current_items": current_items,
        "attempt_rows": attempt_rows,
        "added_rows": added_rows,
        "can_reapply": not blocked_reason,
        "blocked_reason": blocked_reason,
    }
    ctx.update(_shell_context(request, "sales:my_sales", "Revisar intento"))
    return ctx


@method_decorator(SALES_UPDATE_SHARED_PERMISSION, name="dispatch")
class ModificationConflictView(View):
    """Review the saved attempt beside the Sale's current state (ticket 10).

    Reached after a version conflict and from the ordinary editor's notice.
    Opening this screen never consumes the attempt: the Vendor may compare,
    leave, and come back until the 30-minute window closes. Only an explicit
    discard, a successful save or expiry end it; opening the reopened form
    does not either.

    A cancelled Sale or an incompatible line structure still renders the
    comparison - the Vendor's work is shown, never silently dropped - but the
    reopen action is withheld and ``blocked_reason`` states why.
    """

    def get(self, request: HttpRequest, pk: uuid.UUID) -> HttpResponse:
        """Render the current Sale beside the stored attempt."""
        sale = _load_sale_for_actor(request, pk)
        conflict = _load_modification_conflict(request, sale)
        if conflict is None:
            messages.error(request, NO_MODIFICATION_CONFLICT_MESSAGE)
            return redirect("sales:detail", pk=sale.pk)
        return render(
            request,
            "sales/modify_conflict.html",
            _modification_conflict_context(request, sale, conflict),
        )


@method_decorator(SALES_UPDATE_SHARED_PERMISSION, name="dispatch")
class ModificationConflictReopenView(View):
    """Render the ordinary modification form prefilled with the attempt.

    This is the one route that turns the stored attempt into form values, and
    only after the same structural check the review screen shows. The hidden
    version is always the Sale's *current* version, so the save is a fresh
    edit: ``modify_sale`` revalidates permissions, Client, Products, prices,
    quantities and stock, and a new conflict replaces this attempt rather than
    applying it. Opening this screen does not consume anything.

    Expiry governs the stored attempt, not a form already opened from it: once
    the Vendor has explicitly reopened, the submission is an ordinary edit and
    every rule is revalidated against the state at save time.
    """

    def get(self, request: HttpRequest, pk: uuid.UUID) -> HttpResponse:
        """Prefill the edit form from the attempt, or explain why it cannot."""
        sale = _load_sale_for_actor(request, pk)
        conflict = _load_modification_conflict(request, sale)
        if conflict is None:
            messages.error(request, NO_MODIFICATION_CONFLICT_MESSAGE)
            return redirect("sales:detail", pk=sale.pk)
        current_items = list(sale.items.all())
        current_item_ids = {item.pk for item in current_items}
        products = Product.objects.in_bulk(conflict.added_product_ids)
        blocked_reason = _reapply_blocked_reason(
            sale,
            conflict,
            current_items=current_items,
            products=products,
        )
        if blocked_reason:
            messages.error(request, blocked_reason)
            return redirect("sales:modify_conflict", pk=sale.pk)

        form = ModifySaleForm(
            sale,
            conflict_form_data(
                conflict,
                current_version=sale.version,
                current_item_ids=current_item_ids,
            ),
        )
        if not form.is_valid():
            messages.error(request, MODIFICATION_CONFLICT_INCOMPATIBLE_MESSAGE)
            return redirect("sales:modify_conflict", pk=sale.pk)
        added = form.cleaned_data["added_products"]
        return render(
            request,
            "sales/modify.html",
            _modify_context(
                sale,
                form,
                _added_product_rows(sale, added, products),
                _modify_product_rows(
                    sale,
                    exclude={entry["product_pk"] for entry in added},
                ),
                search="",
                request=request,
                conflict_notice=MODIFY_CONFLICT_NOTICE_REAPPLY,
            ),
        )


@method_decorator(SALES_UPDATE_SHARED_PERMISSION, name="dispatch")
class ModificationConflictDiscardView(View):
    """Explicitly abandon the saved attempt (ticket 10).

    POST-only and driven by the shared confirmation dialog: discarding is a
    deliberate decision, not something a navigation or a reload can trigger.
    The Sale is untouched; only the session's form state is consumed.
    """

    def post(self, request: HttpRequest, pk: uuid.UUID) -> HttpResponse:
        """Consume the attempt for this Sale and return to its detail."""
        sale = _load_sale_for_actor(request, pk)
        if _clear_modification_conflict(request, sale_id=sale.pk):
            messages.success(request, MODIFICATION_CONFLICT_DISCARDED_MESSAGE)
        else:
            messages.info(request, NO_MODIFICATION_CONFLICT_MESSAGE)
        return redirect("sales:detail", pk=sale.pk)


@method_decorator(SALES_UPDATE_SHARED_PERMISSION, name="dispatch")
class ModifyProductListView(View):
    """HTMX fragment listing the Products addable to a Sale being modified.

    Only active Products with a resolvable price for the Sale's Client that
    are not already on the Sale may be added (ticket 09 US 43-44); existing
    historical lines, even deactivated ones, are never offered. Re-rendered
    as the Vendor types in the search box.

    Gated on the update scope (``sales.update_own`` or ``sales.update_all``,
    resolved for the actor by the shared modify gate), not on ``sales.create``:
    the base Vendor group holds ``sales.create`` and ``sales.update_own``
    today, so nothing changes for them, but a grant/revoke configuration that
    separates the two would otherwise let a create-only Vendor open the
    product picker of a modification they cannot submit.
    """

    def get(self, request: HttpRequest, pk: uuid.UUID) -> HttpResponse:
        """Render the addable-products fragment for the modify page."""
        sale = _load_sale_for_actor(request, pk)
        form = ProductSearchForm(request.GET)
        query = ""
        if form.is_valid():
            query = form.cleaned_data["search"]
        return render(
            request,
            "sales/partials/modify_products.html",
            {
                "sale": sale,
                "products": _modify_product_rows(sale, search=query),
                "search": query,
            },
        )


#: Exact copy the cancellation screen returns when a stock lock cannot be
#: taken (ADR 0021). It is the view's message, not the stock service's generic
#: confirmation wording: this flow retries a cancellation, not a confirmation.
CANCELLATION_CONTENTION_MESSAGE = (
    "No se pudo anular la venta porque el inventario está siendo modificado. "
    "Intenta de nuevo."
)


@dataclass(frozen=True)
class _CancellationSurface:
    """The route names that decide a cancellation screen's presentation."""

    action: str
    detail: str
    active_nav: str


def _cancel_surface(request: HttpRequest) -> _CancellationSurface:
    """Return the cancellation surface that opened the screen.

    The cancellation screen is shared, like the modification editor. The route
    the actor came from - not their role - decides the active shell entry, the
    form's action and the way back, so the Administrator stays under
    ``/ventas/`` and the Vendor under ``/mis-ventas/`` (ADR 0021, ticket 03).
    Reading the resolver match also keeps a re-rendered rejection on the
    surface that submitted it.
    """
    resolver_match = request.resolver_match
    is_admin = resolver_match is not None and resolver_match.url_name == "admin_cancel"
    if is_admin:
        return _CancellationSurface(
            action="sales:admin_cancel",
            detail="sales:admin_sale_detail",
            active_nav="sales:admin_sales_list",
        )
    return _CancellationSurface(
        action="sales:cancel",
        detail="sales:detail",
        active_nav="sales:my_sales",
    )


def _cancel_detail_url(request: HttpRequest, sale: Sale) -> str:
    """Return the sale detail URL of the surface that opened the screen."""
    return reverse(_cancel_surface(request).detail, args=[sale.pk])


def _cancel_context(
    request: HttpRequest,
    sale: Sale,
    form: CancelSaleForm,
) -> dict[str, Any]:
    """Build the cancellation screen's context for the current surface."""
    surface = _cancel_surface(request)
    ctx: dict[str, Any] = {
        "sale": sale,
        "form": form,
        "cancel_action": reverse(surface.action, args=[sale.pk]),
        "back_url": reverse(surface.detail, args=[sale.pk]),
    }
    ctx.update(_shell_context(request, surface.active_nav, "Anular venta"))
    return ctx


@method_decorator(SALES_CANCEL_SHARED_PERMISSION, name="dispatch")
class SaleCancelView(View):
    """Cancel a Sale, collecting why before doing it (US 48).

    A dedicated screen rather than a bare "are you sure?": a cancellation
    cannot be undone, and a cancellation nobody can explain is not
    auditable, so the reason is captured here and re-validated under the row
    lock by ``cancel_sale``. The detail page reaches this screen through the
    shared confirmation dialog, so the irreversible consequence is stated
    once and the reason is chosen deliberately.

    The screen is shared by both surfaces. ``sales:cancel`` keeps the Vendor's
    shell entry and returns to the Vendor detail; ``sales:admin_cancel`` keeps
    the Administrator's Ventas entry and returns to the administrative detail
    (ADR 0021). Ownership and permission stay in ``_load_sale_for_actor`` and
    ``cancel_sale``; the route only decides presentation.

    A cancellation is terminal: the Sale, its items, and its Receipt remain
    in history, and the units it still has deducted in the current control
    generation are restituted to stock by ``cancel_sale`` (ADR 0021).
    Cancelling an already-cancelled Sale is a no-op that just redirects to
    the detail page. A stock contention answers ``409`` with the full screen
    and the retry message; the Sale, ledger and audit trail stay untouched.

    The form is a native full-page POST. Its template declares
    ``hx-boost="false"`` because htmx does not swap ``4xx`` responses by
    default, and both the invalid-reason ``400`` and the stock-contention
    ``409`` must render with their messages visible.
    """

    def get(self, request: HttpRequest, pk: uuid.UUID) -> HttpResponse:
        """Render the cancellation screen with its reason form."""
        sale = _load_sale_for_actor(request, pk)
        if sale.status == Sale.Status.CANCELLED:
            return redirect(_cancel_detail_url(request, sale))
        form = CancelSaleForm(initial={"reason": sale.cancel_reason})
        return render(
            request,
            "sales/cancel.html",
            _cancel_context(request, sale, form),
        )

    def post(self, request: HttpRequest, pk: uuid.UUID) -> HttpResponse:
        """Process the cancellation with its reason."""
        sale = _load_sale_for_actor(request, pk)
        if sale.status == Sale.Status.CANCELLED:
            return redirect(_cancel_detail_url(request, sale))
        form = CancelSaleForm(request.POST)
        if not form.is_valid():
            return render(
                request,
                "sales/cancel.html",
                _cancel_context(request, sale, form),
                status=400,
            )
        try:
            cancel_sale(
                sale=sale,
                actor=cast(User, request.user),
                reason=form.cleaned_data["reason"],
                notes=form.cleaned_data.get("notes", ""),
            )
        except SaleOperationNotPermittedError:
            raise Http404("No se encontró la venta.") from None
        except SaleNotOwnedByVendorError:
            raise Http404("No se encontró la venta.") from None
        except InvalidCancellationReasonError as exc:
            form.add_error(None, str(exc))
            return render(
                request,
                "sales/cancel.html",
                _cancel_context(request, sale, form),
                status=400,
            )
        except StockContentionError:
            form.add_error(None, CANCELLATION_CONTENTION_MESSAGE)
            return render(
                request,
                "sales/cancel.html",
                _cancel_context(request, sale, form),
                status=409,
            )
        messages.success(request, "La venta fue anulada.")
        return redirect(_cancel_detail_url(request, sale))


def _apply_filters(queryset: QuerySet[Sale], form: SalesFilterForm) -> QuerySet[Sale]:
    """Apply filter form fields to a Sale queryset.

    Each non-empty form field narrows the queryset. Empty fields are
    treated as "no filter" and leave the queryset unchanged for that
    dimension.

    Date filters use the shared half-open local-day edges
    (:func:`core.local_day.local_day_start` / :func:`core.local_day.local_day_end`)
    instead of ``__date`` lookups, so a normal B-tree index on ``created_at``
    applies and the day edge is the same one the audit list and the inventory
    ledger use and the Vendor's day summary must use.
    """
    cleaned = form.cleaned_data
    if cleaned.get("date_from"):
        queryset = queryset.filter(
            created_at__gte=local_day_start(cleaned["date_from"])
        )
    if cleaned.get("date_to"):
        queryset = queryset.filter(created_at__lt=local_day_end(cleaned["date_to"]))
    if cleaned.get("client"):
        queryset = queryset.filter(client=cleaned["client"])
    if cleaned.get("vendor"):
        queryset = queryset.filter(vendor=cleaned["vendor"])
    if cleaned.get("status"):
        queryset = queryset.filter(status=cleaned["status"])
    return queryset


def _compute_totals(queryset: QuerySet[Sale]) -> dict[str, int]:
    """Compute aggregate count and total amount for a filtered queryset.

    ``Sale.total`` is whole COP, so the sum is already an integer: no
    ``Decimal``/``float`` ever touches a money value.

    Returns:
        A dict with ``count`` (int) and ``total`` (int, whole COP pesos).
    """
    agg = queryset.aggregate(count=Count("id"), total=Sum("total", default=0))
    return {"count": int(agg["count"] or 0), "total": int(agg["total"] or 0)}


def _admin_sales_page_url(request: HttpRequest, page: int) -> str:
    """Return the list URL for ``page`` keeping every active filter.

    The date range, client, vendor and status are the filters the screen
    offers; rebuilding the URL from ``request.GET`` keeps all of them without
    spelling each parameter a second time. Page 1 stays implicit, like every
    other list state in the system, so a clean list URL has no ``page``.
    """
    params = request.GET.copy()
    if page <= 1:
        params.pop("page", None)
    else:
        params["page"] = str(page)
    query = params.urlencode()
    base = reverse("sales:admin_sales_list")
    return f"{base}?{query}" if query else base


def _admin_sales_page_links(
    request: HttpRequest, paginator: Paginator[Sale], current_page: int
) -> list[dict[str, Any]]:
    """Return the elided page links of the Administrator's sales list.

    Same bounded window as the other lists (two neighbours per side, one page
    per end), and every link carries the filters through
    :func:`_admin_sales_page_url`.
    """
    links: list[dict[str, Any]] = []
    for item in paginator.get_elided_page_range(
        current_page, on_each_side=1, on_ends=1
    ):
        if str(item) == str(paginator.ELLIPSIS):
            links.append(
                {"number": None, "href": "", "is_current": False, "is_ellipsis": True}
            )
        else:
            number = int(item)
            links.append(
                {
                    "number": number,
                    "href": _admin_sales_page_url(request, number),
                    "is_current": number == current_page,
                    "is_ellipsis": False,
                }
            )
    return links


@method_decorator(SALES_VIEW_ALL_PERMISSION, name="dispatch")
class AdminSalesListView(View):
    """Administrator's view of all sales with filters and aggregated totals.

    Displays every sale in the system (not scoped to a single vendor)
    with filters for date range, client, vendor, and status. Shows
    aggregated sale count and total amount for the current filter. The table
    paginates at ``ADMIN_SALES_LIST_PAGE_SIZE`` on a deterministic
    ``-created_at, -pk`` order (UIX-091), so a page boundary never repeats or
    skips a sale.
    """

    def get(self, request: HttpRequest) -> HttpResponse:
        """Render the filtered, paginated sales list."""
        form = SalesFilterForm(request.GET or None)
        queryset = (
            Sale.objects.select_related("client", "vendor")
            .all()
            .order_by("-created_at", "-pk")
        )
        if form.is_valid():
            queryset = _apply_filters(queryset, form)
        totals = _compute_totals(queryset)
        paginator: Paginator[Sale] = Paginator(queryset, ADMIN_SALES_LIST_PAGE_SIZE)
        raw_page = request.GET.get("page", "1")
        page_number = raw_page if raw_page.isdigit() and int(raw_page) > 0 else "1"
        page_obj = paginator.get_page(page_number)
        user = cast(User, request.user)
        ctx = {
            "form": form,
            "sales": page_obj.object_list,
            "page_obj": page_obj,
            "page_links": _admin_sales_page_links(request, paginator, page_obj.number),
            "previous_url": (
                _admin_sales_page_url(request, page_obj.previous_page_number())
                if page_obj.has_previous()
                else ""
            ),
            "next_url": (
                _admin_sales_page_url(request, page_obj.next_page_number())
                if page_obj.has_next()
                else ""
            ),
            "totals": totals,
            # Hiding an action that cannot succeed is not a security control -
            # the endpoint enforces ``sales.export`` itself. This only avoids
            # offering a button whose every click ends in a 403.
            "can_export": has_permission(user, "sales.export"),
            # The export dialog opens on the filter being looked at, seeded from
            # the list form's *own cleaned filters* rather than from the raw
            # query string: ``SalesExportForm`` accepts a ``format`` key the
            # list screen knows nothing about, and letting ``?format=xlsx``
            # reach this form would be the list URL persisting a format
            # preference nobody asked it to keep. ``initial=`` also leaves the
            # instance unbound, which is what it is - a form to fill in, not a
            # submission.
            "export_form": SalesExportForm(
                initial=form.cleaned_data if form.is_valid() else None,
                auto_id="id_export_",
            ),
            # The dialog's ``max`` bound on both date fields. This is a UX layer
            # only: a sale cannot exist in the future, so the mini-calendar
            # refuses the day before the request is made. ``timezone.localdate``
            # (not ``date.today``) because the business runs on
            # ``America/Bogota`` and the server may not be on that clock; the
            # server-side form rules are unchanged by this and remain the
            # authority.
            "today": timezone.localdate(),
        }
        ctx.update(_shell_context(request, "sales:admin_sales_list", "Ventas"))
        return render(request, "sales/admin_sales_list.html", ctx)


@method_decorator(SALES_VIEW_SHARED_PERMISSION, name="dispatch")
class AdminSaleDetailView(View):
    """Detail view for a single sale, showing all line items.

    The Modify and Cancel triggers are offered only when
    ``sale_action_decision`` grants that action to the actor - the same
    decision ``modify_sale`` / ``cancel_sale`` enforce, including the
    ownership rule. A mixed grant therefore cannot produce a button the
    endpoint rejects: ``sales.view_all`` alone shows neither action, and
    ``sales.cancel_own`` does not show Cancel on somebody else's Sale.

    The route name says "Admin" but the gate is the shared own-or-all view
    scope (``sales.view_own`` or ``sales.view_all``), so ownership is enforced
    by ``_load_sale_for_actor`` (BR-007) rather than by the URL or a hidden
    link: a Vendor reaches only their own Sales (404 otherwise), an
    Administrator any.
    """

    def get(self, request: HttpRequest, pk: uuid.UUID) -> HttpResponse:
        """Render sale detail with all SaleItems."""
        sale = _load_sale_for_actor(request, pk, related=("receipt",))
        user = cast(User, request.user)
        effective = get_effective_permissions(user)
        ctx = {
            "sale": sale,
            # UIX-093: the print-only receipt clone is the shared receipt body,
            # so it needs the same modification trail the standalone receipt
            # renders. An active Sale has no such trail, so skipping the read
            # keeps this screen's fixed cost where it was.
            "transitions": (
                _sale_transitions(sale) if sale.status != Sale.Status.ACTIVE else None
            ),
            # UIX-072: the modification POST redirects here with its success
            # message. This screen owns a transient acknowledgement, so the
            # shared message component gains its close control and the
            # four-second fade; errors and warnings still wait to be dismissed.
            "messages_auto_dismiss_ms": SCREEN_MESSAGE_AUTO_DISMISS_MS,
            "can_update": sale_action_decision(
                user, sale, "update", effective=effective
            )
            in ("all", "own"),
            "can_cancel": sale_action_decision(
                user, sale, "cancel", effective=effective
            )
            in ("all", "own"),
        }
        ctx.update(_shell_context(request, "sales:admin_sales_list", "Venta"))
        return render(
            request,
            "sales/admin_sale_detail.html",
            ctx,
        )


@method_decorator(SALES_VIEW_SHARED_PERMISSION, name="dispatch")
class AdminSaleReceiptView(View):
    """Receipt view: responsive, printable, with @media print stylesheet.

    Shows the receipt number, date/time, client info, vendor name,
    line items, and total. No fiscal data (FR-026 scope).

    A modified Sale keeps its number and issue date and gains the "Venta
    modificada" indication plus the latest ``SALE_MODIFIED`` from AuditLog
    (date and author). A Sale that was modified and later cancelled keeps
    "Venta anulada" as the primary state and shows the modification as
    historical reference - one document, never a second receipt.

    The receipt carries the customer's NIT, address and phone, so it follows
    the same ownership rule as every other sale screen (BR-007): a Vendor
    reaches only the receipts they issued, an Administrator any (FR-021).

    BUG-045: this standalone document is the Administrator's copy. A Vendor
    who reaches this URL - an old link or a typed address - is redirected to
    their canonical in-shell receipt after the ownership check has passed, so
    nobody but an Administrator ever lands on the Admin chrome and its
    ``/ventas/`` back link. A non-owning Vendor still gets the 404 that keeps
    the UUID from leaking.
    """

    def get(self, request: HttpRequest, pk: uuid.UUID) -> HttpResponse:
        """Render the Administrator's standalone receipt for a given sale.

        The receipt is a print artifact rendered at read time from the frozen
        data on the Sale and its SaleItems (ADR 0010), so it intentionally
        stays outside the Application Shell and needs no sidebar or messages.
        The Vendor's copy is ``VendorSaleReceiptView``; this route redirects
        there once the shared ownership check has been applied.
        """
        sale = _load_sale_for_actor(request, pk, related=("receipt",))
        user = cast(User, request.user)
        if not has_permission(user, "sales.view_all"):
            return redirect("sales:receipt", pk=sale.pk)
        return render(
            request,
            "sales/admin_sale_receipt.html",
            {
                "sale": sale,
                "transitions": _sale_transitions(sale),
            },
        )


SALES_EXPORT_PERMISSION: list[ViewDecorator] = [
    login_required(login_url="accounts:login"),
    require_catalog_permission("sales.export"),
]


def _export_filename(date_from: date, date_to: date, extension: str) -> str:
    """Return the download filename for a range.

    For example ``ventas_2026-01-01_2026-01-31.csv``. Built from the submitted
    dates rather than from the data, so the name describes the *request*; a
    range whose first day happened to hold no sale still gets a filename the
    Administrator recognizes.
    """
    return f"ventas_{date_from.isoformat()}_{date_to.isoformat()}.{extension}"


def _export_error_response(form: SalesExportForm) -> HttpResponse:
    """Return the 400 shown when the export submission cannot be built.

    The export form is submitted natively (the response is a file, not a
    fragment), so there is no dialog left open to render errors into - the
    browser navigates here instead. Each error is therefore reported against the
    label of the field that caused it, which keeps "the error shows next to the
    field" true for this surface too instead of collapsing into a bare status.

    Deliberately *not* the sales list re-rendered with the invalid form: with no
    valid range the list would fall back to its unfiltered queryset, and the
    page would show totals for every sale next to a complaint about the export.
    """
    lines: list[str] = []
    for name, errors in form.errors.items():
        label = form.fields[name].label if name in form.fields else name
        lines.append(f"{label}: {' '.join(str(error) for error in errors)}")
    return HttpResponseBadRequest(
        "No se pudo generar la exportación.\n\n"
        + "\n".join(f"- {line}" for line in lines)
    )


@method_decorator(SALES_EXPORT_PERMISSION, name="dispatch")
class AdminSalesExportView(View):
    """POST endpoint producing the Administrator's sales consolidation (ADR 0011).

    Gated on ``sales.export``, deliberately **not** on the salesman-scoped
    view codenames: the base Vendor group carries ``sales.view_own`` (their
    own Sales only), worse still ``sales.view_all``, so an endpoint gated on
    either scope would be broadening the filter set or letting any Vendor
    extract the whole business's sales history. Reading a Sale on
    screen and extracting the dataset out of the system are different
    capabilities (ADR 0011).

    The scope comes from the very same filters the Administrator's list uses -
    ``SalesExportForm`` *is* a ``SalesFilterForm``, and ``_apply_filters`` is
    the one implementation both screens call. "The file matches what I am
    looking at" is therefore structural rather than a promise: there is exactly
    one filter implementation and this view does not own it.

    Unlike the list screen, this view does **not** paginate. The export is the
    whole filtered queryset; if the list later grows a page size, the file must
    still cover every matching sale.
    """

    def post(self, request: HttpRequest) -> HttpResponseBase:
        """Build and stream the export for the submitted filters and range."""
        form = SalesExportForm(request.POST or None)
        if not form.is_valid():
            return _export_error_response(form)

        # The submitted format keys both the content type and the filename's
        # extension. They coincide for today's two formats, but the two
        # decisions stay separate: a future container format would reuse one
        # content type across several extensions.
        export_format = form.cleaned_data["format"]
        rows = export_rows(_apply_filters(Sale.objects.all(), form))
        payload = EXPORT_WRITERS[export_format](rows)

        # ``FileResponse`` derives from ``StreamingHttpResponse``, not from
        # ``HttpResponse``, so this view is typed against the base class every
        # Django response shares.
        response: HttpResponseBase = FileResponse(
            io.BytesIO(payload),
            content_type=EXPORT_CONTENT_TYPES[export_format],
            as_attachment=True,
            filename=_export_filename(
                form.cleaned_data["date_from"],
                form.cleaned_data["date_to"],
                export_format,
            ),
        )
        return response

    def get(self, request: HttpRequest) -> HttpResponseBase:
        """Refuse GET: exporting the whole history must be a deliberate POST."""
        del request  # Django's handler signature; the request is not consulted.
        return HttpResponseNotAllowed(["POST"])
