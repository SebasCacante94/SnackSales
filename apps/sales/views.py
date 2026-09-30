"""Presentation layer for the sales domain.

Views handle HTTP requests, call services, and render templates or
HTMX fragments. Business rules are delegated to services.py.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime, timedelta
from typing import Any, TypedDict, cast

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db.models import Count, QuerySet, Sum
from django.http import Http404, HttpRequest, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.utils.decorators import method_decorator
from django.views import View

from apps.accounts.models import User
from apps.accounts.navigation import sidebar_groups_for
from apps.accounts.permissions import (
    ViewDecorator,
    has_permission,
    require_catalog_permission,
)
from apps.customers.models import Client
from apps.pricing.exceptions import UnresolvablePriceError
from apps.pricing.services import (
    is_product_available_for_client,
    listing_for_client,
    resolve_price,
)
from apps.products.models import Product
from apps.sales.exceptions import (
    CannotModifyCancelledSaleError,
    InactiveClientError,
    InactiveProductForSaleError,
    InvalidCancellationReasonError,
    ProductAlreadyInSaleError,
    QuantityAboveMaximumError,
    SaleNotOwnedByVendorError,
    SaleOperationNotPermittedError,
    SaleVersionConflictError,
)
from apps.sales.forms import (
    CancelSaleForm,
    ClientSearchForm,
    ModifySaleForm,
    ProductSearchForm,
    SaleLineForm,
    SalesFilterForm,
)
from apps.sales.models import Sale
from apps.sales.services import (
    SaleItemInput,
    SaleItemUpdate,
    cancel_sale,
    is_administrator,
    modify_sale,
    register_sale,
)

SALES_VIEW_PERMISSION: list[ViewDecorator] = [
    login_required(login_url="accounts:login"),
    require_catalog_permission("sales.view"),
]

SALES_CREATE_PERMISSION: list[ViewDecorator] = [
    login_required(login_url="accounts:login"),
    require_catalog_permission("sales.create"),
]

SALES_UPDATE_PERMISSION: list[ViewDecorator] = [
    login_required(login_url="accounts:login"),
    require_catalog_permission("sales.update"),
]

SALES_CANCEL_PERMISSION: list[ViewDecorator] = [
    login_required(login_url="accounts:login"),
    require_catalog_permission("sales.cancel"),
]

SESSION_CART_KEY = "sale_cart"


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


class _CartLineView(TypedDict):
    """A cart line used for display: product, quantity, prices, and subtotal."""

    product: Product
    quantity: int
    unit_price: int
    subtotal: int


class _CartSummaryView(TypedDict):
    """A display-ready summary of the in-progress sale cart."""

    client: Client
    lines: list[_CartLineView]
    total: int
    unavailable: list[Product]


def _get_cart(request: HttpRequest) -> dict[str, Any] | None:
    """Return the in-progress sale cart from the session, or None.

    Every agent-facing view reads/writes the cart through this accessor so
    the shape is defined in one place. The cart is
    ``{"client_id": str, "items": {product_id_str: quantity_int},
    "idempotency_key": str}``. Returns None when no cart exists yet in the
    session.
    """
    cart = request.session.get(SESSION_CART_KEY)
    if not isinstance(cart, dict) or not cart:
        return None
    return cart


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
    confirmed for the first time.
    """
    _ensure_idempotency_key(cart)
    request.session[SESSION_CART_KEY] = cart
    request.session.modified = True


def _clear_cart(request: HttpRequest) -> None:
    """Remove the in-progress sale cart from the session.

    This also retires the cart's ``idempotency_key``: the next cart gets a
    fresh one, so a replayed confirmation for the finished cart can never
    resurrect it as a second Sale.
    """
    request.session.pop(SESSION_CART_KEY, None)
    request.session.modified = True


def _cart_summary(request: HttpRequest) -> _CartSummaryView | None:
    """Build a display-ready summary of the session cart.

    Resolves each carted Product's current price for the selected Client
    through the pricing service (``resolve_price``) and computes subtotals
    and the running total for the Vendor screen. This is a thin
    presentation read over already-resolved prices; the authoritative price
    is frozen by ``register_sale`` at confirmation time.

    Returns:
        A summary dict or None when there is no cart or no selected Client.
    """
    cart = _get_cart(request)
    if not cart or not cart.get("client_id"):
        return None
    try:
        client = Client.objects.get(pk=cart["client_id"])
    except (Client.DoesNotExist, ValueError):
        _clear_cart(request)
        return None

    cart_item_ids = [pid for pid in cart.get("items", {}) if pid is not None]
    products_by_id: dict[str, Product] = {}
    if cart_item_ids:
        try:
            valid_ids = [uuid.UUID(pid) for pid in cart_item_ids]
        except ValueError:
            valid_ids = []
        if valid_ids:
            products_by_id = {
                str(p.pk): p for p in Product.objects.filter(pk__in=valid_ids)
            }

    lines: list[_CartLineView] = []
    unavailable: list[Product] = []
    total = 0
    for product_id, quantity in cart.get("items", {}).items():
        product = products_by_id.get(product_id)
        if product is None:
            continue
        if not product.is_active:
            unavailable.append(product)
            continue
        try:
            unit_price = resolve_price(client, product)
        except UnresolvablePriceError:
            # Product is no longer sellable for this client (price removed).
            # It is not shown in the running total, but it is tracked as
            # unavailable so confirmation can be blocked with a clear message
            # rather than silently dropping the line from the registered Sale
            # (BR-006 / US 40).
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
    return {
        "client": client,
        "lines": lines,
        "total": total,
        "unavailable": unavailable,
    }


class _ProductRowView(TypedDict):
    """A sellable Product with its resolved price and current cart state."""

    product: Product
    price: int
    in_cart: int | None


def _product_rows(
    client: Client,
    in_cart: dict[str, int] | None = None,
    search: str = "",
) -> list[_ProductRowView]:
    """Build display rows (product, resolved price, carted quantity) for a Client.

    Delegates availability and price resolution to the pricing service
    (``listing_for_client``) and joins the session cart's quantities so the
    template renders each row's state without template-side lookups.
    """
    cart = in_cart or {}
    return [
        {
            "product": product,
            "price": price,
            "in_cart": cart.get(str(product.pk)),
        }
        for product, price in listing_for_client(client, search=search)
    ]


def _select_client_in_cart(request: HttpRequest, client: Client) -> None:
    """Record ``client`` as the selected client of the in-progress sale.

    Prices are per-Client, so choosing a different Client discards any
    previously carted items (they belong to the previous Client's price
    resolution and are meaningless for the new one). It also retires the
    cart's idempotency key, because a key that already produced a Sale must
    never be reused for a different set of lines: the emptied key makes
    ``_set_cart`` mint a fresh one for the new Client.
    """
    cart = _get_cart(request) or {"client_id": "", "items": {}}
    previous_client = cart.get("client_id")
    if previous_client != str(client.pk):
        cart["items"] = {}
        cart["idempotency_key"] = ""
    cart["client_id"] = str(client.pk)
    _set_cart(request, cart)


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
        """
        summary = _cart_summary(request)
        ctx = self._context(request, summary)
        ctx.update(_shell_context(request, "sales:create", "Registrar venta"))
        return render(request, "sales/create.html", ctx)

    def _context(
        self,
        request: HttpRequest,
        summary: _CartSummaryView | None,
    ) -> dict[str, Any]:
        """Build the shared context for the create page and its fragments."""
        if summary is None:
            return {"client_search_form": ClientSearchForm()}
        cart = _get_cart(request) or {}
        items = cart.get("items", {})
        return {
            "summary": summary,
            "product_form": ProductSearchForm(),
            "products": _product_rows(summary["client"], items),
        }


@method_decorator(SALES_CREATE_PERMISSION, name="dispatch")
class VendorClientSearchView(View):
    """HTMX fragment returning active Clients matching a search term.

    Per US 27-28 the Vendor searches by business name and only active
    Clients are returned. On a plain (non-HTMX) request it renders the
    fragment inline on the create page.
    """

    def get(self, request: HttpRequest) -> HttpResponse:
        """Render the client search results fragment."""
        form = ClientSearchForm(request.GET)
        query = ""
        if form.is_valid():
            query = form.cleaned_data["search"]
        clients = Client.objects.filter(is_active=True)
        if query:
            clients = clients.filter(business_name__icontains=query)
        clients = clients.order_by("business_name")
        return render(
            request,
            "sales/partials/client_results.html",
            {"clients": clients, "query": query},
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
        """Process the client selection."""
        client = get_object_or_404(Client, pk=pk)
        if not client.is_active:
            messages.error(
                request,
                "Este cliente está desactivado y no puede recibir ventas.",
            )
            return redirect("sales:create")
        _select_client_in_cart(request, client)
        if _is_htmx(request):
            summary = _cart_summary(request)
            return render(
                request,
                "sales/partials/sale_workspace.html",
                self._context(summary),
            )
        return redirect("sales:create")

    def _context(self, summary: _CartSummaryView | None) -> dict[str, Any]:
        """Build the shared workspace context."""
        assert summary is not None
        return {
            "summary": summary,
            "product_form": ProductSearchForm(),
            "products": _product_rows(summary["client"]),
        }


@method_decorator(SALES_CREATE_PERMISSION, name="dispatch")
class VendorProductListView(View):
    """HTMX fragment listing a Client's sellable Products.

    Adds the carted quantities so the Vendor sees what is already in the
    order. Only products with a resolvable price for the selected Client
    appear (BR-006 / US 29-30).
    """

    def get(self, request: HttpRequest) -> HttpResponse:
        """Render the product list fragment for the selected Client."""
        summary = _cart_summary(request)
        if summary is None:
            raise Http404("No hay cliente seleccionado para la venta.")
        form = ProductSearchForm(request.GET)
        query = ""
        if form.is_valid():
            query = form.cleaned_data["search"]
        cart = _get_cart(request) or {}
        items = cart.get("items", {})
        return render(
            request,
            "sales/partials/product_list.html",
            {
                "summary": summary,
                "products": _product_rows(summary["client"], items, search=query),
            },
        )


@method_decorator(SALES_CREATE_PERMISSION, name="dispatch")
class VendorAddItemView(View):
    """Add a Product (with quantity) to the in-progress cart.

    Validates the submitted line is a Product that is active and has a
    resolvable price for the selected Client; only then is it carted. The
    cart is ephemeral session state - the authoritative write happens at
    confirmation via ``register_sale``.
    """

    def post(self, request: HttpRequest) -> HttpResponse:
        """Process adding/updating a cart line."""
        summary = _cart_summary(request)
        if summary is None:
            raise Http404("No hay cliente seleccionado para la venta.")
        form = SaleLineForm(request.POST)
        if not form.is_valid():
            return render(
                request,
                "sales/partials/cart.html",
                {"summary": summary, "form": form},
                status=400,
            )
        product = get_object_or_404(Product, pk=form.cleaned_data["product"])
        if not is_product_available_for_client(summary["client"], product):
            messages.error(
                request,
                "Este producto no está disponible para el cliente seleccionado.",
            )
            return render(
                request,
                "sales/partials/cart.html",
                {"summary": summary},
            )
        quantity = int(form.cleaned_data["quantity"])
        cart = _get_cart(request) or {}
        items = dict(cart.get("items", {}))
        items[str(product.pk)] = quantity
        cart["items"] = items
        _set_cart(request, cart)
        summary = _cart_summary(request)
        assert summary is not None
        return render(request, "sales/partials/cart.html", {"summary": summary})


@method_decorator(SALES_CREATE_PERMISSION, name="dispatch")
class VendorRemoveItemView(View):
    """Remove a Product from the in-progress cart (no business rule)."""

    def post(self, request: HttpRequest, pk: uuid.UUID) -> HttpResponse:
        """Process removing a cart line."""
        summary = _cart_summary(request)
        if summary is None:
            raise Http404("No hay cliente seleccionado para la venta.")
        cart = _get_cart(request) or {}
        items = dict(cart.get("items", {}))
        items.pop(str(pk), None)
        cart["items"] = items
        _set_cart(request, cart)
        summary = _cart_summary(request)
        assert summary is not None
        return render(request, "sales/partials/cart.html", {"summary": summary})


@method_decorator(SALES_CREATE_PERMISSION, name="dispatch")
class VendorChangeClientView(View):
    """Reset the in-progress cart so the Vendor can pick another Client."""

    def post(self, request: HttpRequest) -> HttpResponse:
        """Clear the cart and return to the client search step."""
        _clear_cart(request)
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

    The confirmation carries the cart's idempotency key, so a retried submit
    (double tap, refresh, flaky connection) returns the Sale already
    registered under that key rather than registering a second one and
    consuming a second receipt number. On success the cart - key included -
    is cleared, so the next sale starts from a fresh key.
    """

    def post(self, request: HttpRequest) -> HttpResponse:
        """Process the sale confirmation."""
        cart = _get_cart(request)
        summary = _cart_summary(request)
        if cart is None or summary is None:
            return redirect("sales:create")
        if summary["unavailable"]:
            names = ", ".join(p.name for p in summary["unavailable"])
            messages.error(
                request,
                "Estos productos ya no están disponibles para el cliente y "
                f"deben quitarse de la venta: {names}.",
            )
            return redirect("sales:create")
        if not summary["lines"]:
            messages.error(request, "Agrega al menos un producto a la venta.")
            return redirect("sales:create")
        items: list[SaleItemInput] = [
            {"product": line["product"], "quantity": line["quantity"]}
            for line in summary["lines"]
        ]
        idempotency_key = _ensure_idempotency_key(cart)
        _set_cart(request, cart)
        try:
            sale = register_sale(
                actor=cast(User, request.user),
                client=summary["client"],
                items=items,
                idempotency_key=idempotency_key,
            )
        except InactiveClientError as exc:
            messages.error(
                request,
                f"El cliente {exc.client_name} fue desactivado y no puede recibir "
                "la venta. Selecciona otro cliente.",
            )
            _clear_cart(request)
            return redirect("sales:create")
        except InactiveProductForSaleError as exc:
            messages.error(request, str(exc))
            return redirect("sales:create")
        except SaleNotOwnedByVendorError:
            # The key was minted for a different user (a reused or forged
            # session): drop the cart rather than leak anything about the
            # Sale it points at.
            _clear_cart(request)
            messages.error(request, "No se pudo confirmar la venta. Intenta de nuevo.")
            return redirect("sales:create")
        except (UnresolvablePriceError, QuantityAboveMaximumError) as exc:
            messages.error(
                request,
                f"{exc} Revise los productos del carrito.",
            )
            return redirect("sales:create")
        _clear_cart(request)
        return redirect("sales:created", pk=sale.pk)


@method_decorator(SALES_CREATE_PERMISSION, name="dispatch")
class VendorSaleCreatedView(View):
    """Show the Receipt immediately after a Sale is confirmed (US 33/35/50)."""

    def get(self, request: HttpRequest, pk: uuid.UUID) -> HttpResponse:
        """Render the newly generated receipt."""
        sale = get_object_or_404(
            Sale.objects.select_related(
                "client",
                "vendor",
                "receipt",
            ).prefetch_related("items__product"),
            pk=pk,
            vendor=request.user,
        )
        ctx = {"sale": sale}
        ctx.update(_shell_context(request, "sales:my_sales", "Venta registrada"))
        return render(request, "sales/created.html", ctx)


def _load_sale_for_actor(request: HttpRequest, pk: uuid.UUID) -> Sale:
    """Load a Sale the current user may see, else raise ``Http404``.

    A Vendor may only access (view, modify, cancel) Sales they registered
    (BR-007); an Administrator may access any Sale (FR-021). A 404 rather
    than a 403 is intentional: it avoids leaking which sale UUIDs exist to a
    Vendor who is not the registered one. The row is preloaded with the
    relations the vendor pages render.
    """
    user = cast(User, request.user)
    queryset = Sale.objects.select_related("client", "vendor").prefetch_related(
        "items__product",
    )
    try:
        sale = queryset.get(pk=pk)
    except Sale.DoesNotExist:
        raise Http404("No se encontró la venta.") from None
    if sale.vendor_id != user.pk and not is_administrator(user):
        raise Http404("No se encontró la venta.")
    return sale


def _addable_products(
    sale: Sale,
    *,
    search: str = "",
    exclude: set[uuid.UUID] | None = None,
) -> list[tuple[Product, int]]:
    """Return the Products that may be added to a Sale being modified.

    Only currently active Products with a resolvable price for the Sale's
    Client that are not already on the Sale may be newly added (ticket 09
    US 43-44); the pricing service already filters inactive and unpriced
    Products, so this only removes the ones already present. ``exclude``
    further drops products the Vendor has already added in this editing
    session so they are not offered twice.

    Args:
        sale: The Sale being modified (its original lines are preserved).
        search: Optional Product name substring filter.
        exclude: Optional set of Product UUIDs already added in this edit.

    Returns:
        A list of ``(Product, price)`` pairs, ordered by Product name.
    """
    in_sale = set(sale.items.values_list("product_id", flat=True))
    withheld = exclude or set()
    return [
        (product, price)
        for product, price in listing_for_client(sale.client, search=search)
        if product.pk not in in_sale and product.pk not in withheld
    ]


def _added_product_rows(
    sale: Sale,
    added: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Resolve submitted ``new_qty_<pk>`` additions into display rows.

    Turns the form's ``added_products`` shape (list of ``{"product_pk":
    uuid.UUID, "quantity": int}``) into rows carrying the persisted Product
    instance and its current price, so the modify page can re-render the
    Vendor's selections (with running total intact) after a failed
    submission; the added lines are otherwise client-side only.

    Args:
        sale: The Sale being modified (its Client prices the additions).
        added: The validated added-product entries from ``ModifySaleForm``.

    Returns:
        A list of ``{"product", "quantity", "price"}`` rows for the products
        that still exist (price 0 if it can no longer be resolved).
    """
    if not added:
        return []
    products = {
        str(p.pk): p
        for p in Product.objects.filter(pk__in=[entry["product_pk"] for entry in added])
    }
    rows: list[dict[str, Any]] = []
    for entry in added:
        product = products.get(str(entry["product_pk"]))
        if product is None:
            continue
        try:
            price = resolve_price(sale.client, product)
        except UnresolvablePriceError:
            price = 0
        rows.append({"product": product, "quantity": entry["quantity"], "price": price})
    return rows


def _target_items(form: ModifySaleForm) -> list[SaleItemUpdate]:
    """Build the service-level target lines from a validated modify form.

    Every existing SaleItem the submission did not remove contributes a line
    (its frozen ``unit_price`` is edited in place by the service) and each
    validated added product contributes a new line. Lines the Vendor marked
    for removal are simply absent from the target, which is how the service
    learns to drop them. The service is the authority on availability and
    prices; this only assembles the input it expects.

    Args:
        form: The validated ``ModifySaleForm`` for this Sale.

    Returns:
        The ``SaleItemUpdate`` list for ``modify_sale``.
    """
    items: list[SaleItemUpdate] = []
    for item in form.kept_items:
        items.append(
            {
                "item": item,
                "product": None,
                "quantity": form.cleaned_data[f"item_qty_{item.pk}"],
            }
        )
    added = form.cleaned_data["added_products"]
    products = {
        p.pk: p
        for p in Product.objects.filter(pk__in=[entry["product_pk"] for entry in added])
    }
    for entry in added:
        product = products.get(entry["product_pk"])
        if product is None:
            continue
        items.append({"item": None, "product": product, "quantity": entry["quantity"]})
    return items


@method_decorator(SALES_VIEW_PERMISSION, name="dispatch")
class VendorMySalesListView(View):
    """List of the current Vendor's own Sales ("Mis ventas", US 41).

    Scoped to the logged-in Vendor: a Vendor only ever sees the Sales they
    registered, with status, date, client, and total. An Administrator
    reaching this page sees their own registered Sales too; their full
    system-wide view is ``AdminSalesListView``.
    """

    def get(self, request: HttpRequest) -> HttpResponse:
        """Render the Vendor's own sales list."""
        sales = (
            Sale.objects.select_related("client", "vendor")
            .filter(vendor=cast(User, request.user))
            .order_by("-created_at")
        )
        ctx = {"sales": sales}
        ctx.update(_shell_context(request, "sales:my_sales", "Mis ventas"))
        return render(request, "sales/my_sales.html", ctx)


@method_decorator(SALES_VIEW_PERMISSION, name="dispatch")
class VendorSaleDetailView(View):
    """Detail of one of the current Vendor's Sales (US 42).

    Shows the line items with product, quantity, frozen unit_price, and
    subtotal. Modification and cancellation actions are offered only while
    the Sale is not cancelled (cancelled sales are read-only everywhere) and
    only to an actor who effectively holds ``sales.update`` / ``sales.cancel``
    - the buttons are hidden, the service still refuses.
    """

    def get(self, request: HttpRequest, pk: uuid.UUID) -> HttpResponse:
        """Render one of the current Vendor's sales in detail."""
        sale = _load_sale_for_actor(request, pk)
        user = cast(User, request.user)
        ctx = {
            "sale": sale,
            "can_update": has_permission(user, "sales.update"),
            "can_cancel": has_permission(user, "sales.cancel"),
        }
        ctx.update(_shell_context(request, "sales:my_sales", "Detalle de venta"))
        return render(request, "sales/detail.html", ctx)


@method_decorator(SALES_UPDATE_PERMISSION, name="dispatch")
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
    the save instead of overwriting it, and the Vendor is sent to the detail
    page to reload.
    """

    def get(self, request: HttpRequest, pk: uuid.UUID) -> HttpResponse:
        """Render the modification form for a sale."""
        sale = _load_sale_for_actor(request, pk)
        if sale.status == Sale.Status.CANCELLED:
            return redirect("sales:detail", pk=sale.pk)
        form = ModifySaleForm(sale)
        return render(
            request,
            "sales/modify.html",
            self._context(
                sale,
                form,
                [],
                _addable_products(sale),
                search="",
                request=request,
            ),
        )

    def post(self, request: HttpRequest, pk: uuid.UUID) -> HttpResponse:
        """Apply the submitted target state via ``modify_sale``."""
        sale = _load_sale_for_actor(request, pk)
        if sale.status == Sale.Status.CANCELLED:
            messages.error(
                request,
                "Una venta cancelada es de solo lectura y no puede modificarse.",
            )
            return redirect("sales:detail", pk=sale.pk)
        form = ModifySaleForm(sale, request.POST)
        if not form.is_valid():
            return self._render_invalid(request, sale, form)
        try:
            modified = modify_sale(
                sale=sale,
                actor=cast(User, request.user),
                items=_target_items(form),
                expected_version=form.cleaned_data["version"],
            )
        except SaleOperationNotPermittedError:
            raise Http404("No se encontró la venta.") from None
        except SaleNotOwnedByVendorError:
            raise Http404("No se encontró la venta.") from None
        except SaleVersionConflictError as exc:
            messages.error(request, str(exc))
            return redirect("sales:detail", pk=sale.pk)
        except CannotModifyCancelledSaleError as exc:
            messages.error(request, str(exc))
            return redirect("sales:detail", pk=sale.pk)
        except (
            InactiveProductForSaleError,
            ProductAlreadyInSaleError,
            QuantityAboveMaximumError,
        ) as exc:
            messages.error(request, str(exc))
            return self._render_invalid(request, sale, form)
        except UnresolvablePriceError as exc:
            messages.error(
                request,
                f"{exc} Revisa los precios antes de modificar la venta.",
            )
            return self._render_invalid(request, sale, form)
        messages.success(request, "La venta fue modificada.")
        return redirect("sales:detail", pk=modified.pk)

    def _render_invalid(
        self,
        request: HttpRequest,
        sale: Sale,
        form: ModifySaleForm,
    ) -> HttpResponse:
        """Re-render the modify page, preserving the submitted additions.

        After a failed submission the page is re-rendered with form errors
        (inline) and the client-side ``new_qty_<pk>`` lines reconstructed
        server-side, so the Vendor does not lose their edits.
        """
        added = form.cleaned_data["added_products"]
        exclude: set[uuid.UUID] | None = (
            {entry["product_pk"] for entry in added} if added else None
        )
        return render(
            request,
            "sales/modify.html",
            self._context(
                sale,
                form,
                _added_product_rows(sale, added),
                _addable_products(sale, exclude=exclude),
                search="",
                request=request,
            ),
            status=400,
        )

    def _context(
        self,
        sale: Sale,
        form: ModifySaleForm,
        added_rows: list[dict[str, Any]],
        available_products: list[tuple[Product, int]],
        *,
        search: str,
        request: HttpRequest | None = None,
    ) -> dict[str, Any]:
        """Build the shared context for the modify page renders."""
        ctx: dict[str, Any] = {
            "sale": sale,
            "form": form,
            "version_field": form["version"],
            "existing_rows": [
                {
                    "item": item,
                    "field": form[f"item_qty_{item.pk}"],
                    "field_name": f"item_qty_{item.pk}",
                    "remove_field": form[f"remove_item_{item.pk}"],
                    "remove_field_name": f"remove_item_{item.pk}",
                    "is_removed": form.is_removed(item),
                }
                for item in form.existing_items
            ],
            "added_rows": added_rows,
            "available_products": available_products,
            "search": search,
        }
        if request is not None:
            ctx.update(_shell_context(request, "sales:my_sales", "Modificar venta"))
        return ctx


@method_decorator(SALES_CREATE_PERMISSION, name="dispatch")
class ModifyProductListView(View):
    """HTMX fragment listing the Products addable to a Sale being modified.

    Only active Products with a resolvable price for the Sale's Client that
    are not already on the Sale may be added (ticket 09 US 43-44); existing
    historical lines, even deactivated ones, are never offered. Re-rendered
    as the Vendor types in the search box.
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
                "products": _addable_products(sale, search=query),
            },
        )


@method_decorator(SALES_CANCEL_PERMISSION, name="dispatch")
class VendorCancelSaleView(View):
    """Cancel a Sale, collecting why before doing it (US 48).

    A dedicated screen rather than a bare "are you sure?": a cancellation
    cannot be undone, and a cancellation nobody can explain is not
    auditable, so the reason is captured here and re-validated under the row
    lock by ``cancel_sale``. The detail page reaches this screen through the
    shared confirmation dialog, so the irreversible consequence is stated
    once and the reason is chosen deliberately.

    A cancellation is a status change only; the Sale, its items, and its
    Receipt remain in history. Cancelling an already-cancelled Sale is a
    no-op that just redirects to the detail page.
    """

    def get(self, request: HttpRequest, pk: uuid.UUID) -> HttpResponse:
        """Render the cancellation screen with its reason form."""
        sale = _load_sale_for_actor(request, pk)
        if sale.status == Sale.Status.CANCELLED:
            return redirect("sales:detail", pk=sale.pk)
        form = CancelSaleForm(initial={"reason": sale.cancel_reason})
        ctx = {"sale": sale, "form": form}
        ctx.update(_shell_context(request, "sales:my_sales", "Anular venta"))
        return render(request, "sales/cancel.html", ctx)

    def post(self, request: HttpRequest, pk: uuid.UUID) -> HttpResponse:
        """Process the cancellation with its reason."""
        sale = _load_sale_for_actor(request, pk)
        if sale.status == Sale.Status.CANCELLED:
            return redirect("sales:detail", pk=sale.pk)
        form = CancelSaleForm(request.POST)
        if not form.is_valid():
            ctx = {"sale": sale, "form": form}
            ctx.update(_shell_context(request, "sales:my_sales", "Anular venta"))
            return render(request, "sales/cancel.html", ctx, status=400)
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
            ctx = {"sale": sale, "form": form}
            ctx.update(_shell_context(request, "sales:my_sales", "Anular venta"))
            return render(request, "sales/cancel.html", ctx, status=400)
        messages.success(request, "La venta fue anulada.")
        return redirect("sales:detail", pk=sale.pk)


def _date_to_datetime_lower(d: date) -> datetime:
    """Convert a date to a timezone-aware datetime at start of day (inclusive).

    Uses the project's active timezone (America/Bogota) so the boundary
    matches what the user expects when they pick a date in the filter.
    """
    return timezone.make_aware(
        datetime(d.year, d.month, d.day),
    )


def _date_to_datetime_upper(d: date) -> datetime:
    """Convert a date to a timezone-aware datetime one day after (exclusive).

    The upper bound is exclusive so a simple ``>=`` / ``<`` pair covers the
    full calendar day, allowing PostgreSQL to use a plain B-tree index on
    the ``created_at`` column.
    """
    return _date_to_datetime_lower(d + timedelta(days=1))


def _apply_filters(queryset: QuerySet[Sale], form: SalesFilterForm) -> QuerySet[Sale]:
    """Apply filter form fields to a Sale queryset.

    Each non-empty form field narrows the queryset. Empty fields are
    treated as "no filter" and leave the queryset unchanged for that
    dimension.

    Date filters use timezone-aware datetime boundaries instead of
    ``__date`` lookups so a normal B-tree index on ``created_at`` can
    be used effectively.
    """
    cleaned = form.cleaned_data
    if cleaned.get("date_from"):
        queryset = queryset.filter(
            created_at__gte=_date_to_datetime_lower(cleaned["date_from"]),
        )
    if cleaned.get("date_to"):
        queryset = queryset.filter(
            created_at__lt=_date_to_datetime_upper(cleaned["date_to"]),
        )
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


@method_decorator(SALES_VIEW_PERMISSION, name="dispatch")
class AdminSalesListView(View):
    """Administrator's view of all sales with filters and aggregated totals.

    Displays every sale in the system (not scoped to a single vendor)
    with filters for date range, client, vendor, and status. Shows
    aggregated sale count and total amount for the current filter.
    """

    def get(self, request: HttpRequest) -> HttpResponse:
        """Render the filtered sales list."""
        form = SalesFilterForm(request.GET or None)
        queryset = Sale.objects.select_related("client", "vendor").all()
        if form.is_valid():
            queryset = _apply_filters(queryset, form)
        totals = _compute_totals(queryset)
        ctx = {
            "form": form,
            "sales": queryset,
            "totals": totals,
        }
        ctx.update(_shell_context(request, "sales:admin_sales_list", "Ventas"))
        return render(request, "sales/admin_sales_list.html", ctx)


@method_decorator(SALES_VIEW_PERMISSION, name="dispatch")
class AdminSaleDetailView(View):
    """Detail view for a single sale, showing all line items.

    The cancellation trigger is offered to an Administrator who holds
    ``sales.cancel``: FR-021 lets an Administrator act on any Sale, and the
    same dedicated cancellation screen serves both roles.
    """

    def get(self, request: HttpRequest, pk: uuid.UUID) -> HttpResponse:
        """Render sale detail with all SaleItems."""
        sale = get_object_or_404(
            Sale.objects.select_related("client", "vendor").prefetch_related(
                "items__product",
            ),
            pk=pk,
        )
        ctx = {
            "sale": sale,
            "can_cancel": has_permission(cast(User, request.user), "sales.cancel"),
        }
        ctx.update(_shell_context(request, "sales:admin_sales_list", "Venta"))
        return render(
            request,
            "sales/admin_sale_detail.html",
            ctx,
        )


@method_decorator(SALES_VIEW_PERMISSION, name="dispatch")
class AdminSaleReceiptView(View):
    """Receipt view: responsive, printable, with @media print stylesheet.

    Shows the receipt number, date/time, client info, vendor name,
    line items, and total. No fiscal data (FR-026 scope).
    """

    def get(self, request: HttpRequest, pk: uuid.UUID) -> HttpResponse:
        """Render the receipt for a given sale.

        The receipt is a print artifact rendered at read time from the frozen
        data on the Sale and its SaleItems (ADR 0010), so it intentionally
        stays outside the Application Shell and needs no sidebar or messages.
        """
        sale = get_object_or_404(
            Sale.objects.select_related(
                "client",
                "vendor",
                "receipt",
            ).prefetch_related(
                "items__product",
            ),
            pk=pk,
        )
        return render(
            request,
            "sales/admin_sale_receipt.html",
            {"sale": sale},
        )
