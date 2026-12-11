"""Views for the products domain.

Presentation layer for product-facing screens. Two surfaces exist (ADR
0008): the Vendor read-only catalog (``products:list``) and the
Administrator ``Gestión de productos`` module inside the Application
Shell. The Administrator surface ships the list, the read-only detail
screen, the creation form with the photo contract (ticket 04), the
editing form with the photo lifecycle (ticket 05), and the
``products:toggle_status`` endpoint driven by the shared status modal.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from functools import reduce
from operator import or_
from typing import Any, cast
from urllib.parse import urlencode
from uuid import UUID

from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.db.models import Q, QuerySet
from django.http import (
    FileResponse,
    Http404,
    HttpRequest,
    HttpResponse,
    HttpResponseBadRequest,
    HttpResponseNotAllowed,
)
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils.decorators import method_decorator
from django.views import View
from django.views.static import serve

from apps.accounts.models import User
from apps.accounts.navigation import sidebar_groups_for
from apps.accounts.permissions import (
    ViewDecorator,
    has_permission,
    require_catalog_permission,
)
from apps.products.exceptions import (
    CannotReplaceAndClearPhotoError,
    InvalidProductPhotoError,
    ProductNameRequiredError,
)
from apps.products.forms import ProductCreateForm, ProductUpdateForm
from apps.products.models import Product
from apps.products.services import (
    activate_product,
    create_product,
    deactivate_product,
    update_product,
)

PRODUCT_LIST_PERMISSION: list[ViewDecorator] = [
    login_required(login_url="accounts:login"),
    require_catalog_permission("products.view"),
]

PRODUCT_CREATE_PERMISSION: list[ViewDecorator] = [
    login_required(login_url="accounts:login"),
    require_catalog_permission("products.create"),
]

PRODUCT_UPDATE_PERMISSION: list[ViewDecorator] = [
    login_required(login_url="accounts:login"),
    require_catalog_permission("products.update"),
]

PRODUCT_TOGGLE_PERMISSION: list[ViewDecorator] = [
    login_required(login_url="accounts:login"),
    require_catalog_permission("products.deactivate"),
]

#: The catalog permissions that may read a stored product photo. The product
#: screens use ``products.view``/``products.update``; the sale flow renders the
#: same thumbnail and is gated by its sale permissions instead.
PRODUCT_PHOTO_PERMISSIONS: tuple[str, ...] = (
    "products.view",
    "products.update",
    "sales.create",
    "sales.update_own",
    "sales.update_all",
)

#: Private browser cache for a served photo. A replaced photo gets a fresh
#: storage name, so a long private cache cannot show stale bytes at one URL.
PRODUCT_PHOTO_CACHE_CONTROL = "private, max-age=86400"

DEFAULT_STATUS = "activos"
DEFAULT_SORT = "nombre"
DEFAULT_DIRECTION = "asc"
ADMIN_PRODUCT_LIST_PAGE_SIZE = 24

# (value, Spanish label) for the status filter select; "activos" is default.
ADMIN_STATUS_CHOICES: tuple[tuple[str, str], ...] = (
    ("activos", "Activos"),
    ("inactivos", "Inactivos"),
    ("todos", "Todos"),
)

# (value, Spanish label) for the sort-field select, in display order.
ADMIN_PRODUCT_SORT_CHOICES: tuple[tuple[str, str], ...] = (
    ("nombre", "Nombre"),
    ("codigo", "Código"),
)

# (value, Spanish label) for the sort-direction select.
ADMIN_PRODUCT_DIRECTION_CHOICES: tuple[tuple[str, str], ...] = (
    ("asc", "A-Z"),
    ("desc", "Z-A"),
)

# sort query-string key -> model field path used by ``order_by``.
ADMIN_PRODUCT_SORT_FIELDS: dict[str, str] = {
    "nombre": "name",
    "codigo": "code",
}

PRODUCT_SEARCH_FIELDS: tuple[str, ...] = ("name", "code", "description")


def _shell_context(
    request: HttpRequest,
    active_nav: str,
    page_title: str,
) -> dict[str, Any]:
    """Build the Application Shell context shared by the product views."""
    user = cast(User, request.user)
    return {
        "sidebar_nav": sidebar_groups_for(user),
        "active_nav": active_nav,
        "page_title": page_title,
    }


@dataclass(frozen=True, slots=True)
class AdminProductListState:
    """The canonical query-string state of the Administrator product list.

    Every list interaction preserves this state: ``q`` (search), ``status``
    (filter), ``sort`` + ``direction``, and ``page``. It is the single source
    of truth for the list - a fresh GET with the same query string restores
    the same list (ADR 0008, list contract).
    """

    q: str = ""
    status: str = DEFAULT_STATUS
    sort: str = DEFAULT_SORT
    direction: str = DEFAULT_DIRECTION
    page: str = "1"

    def query(self, **overrides: str) -> str:
        """Return the URL-encoded query string for this state, with overrides.

        ``status``, ``sort`` and ``direction`` are always serialized so the
        URL is self-describing and carries the full list state; empty ``q``
        and a default ``page`` of 1 are omitted because a fresh GET restores
        them anyway. Around a hypothetical page-3 search, dropping ``page`` on
        an override is what makes search/filter/sort changes reset pagination
        without the caller having to remember to strip it. "Limpiar filtros"
        is the one explicit reset: it links to the bare ``products:admin_list``
        URL.
        """
        data = asdict(self)
        data.update(overrides)
        parts: list[tuple[str, str]] = []
        if data["q"]:
            parts.append(("q", data["q"]))
        parts.append(("status", data["status"]))
        parts.append(("sort", data["sort"]))
        parts.append(("direction", data["direction"]))
        if data["page"] != "1":
            parts.append(("page", data["page"]))
        return urlencode(parts)

    def url(self, **overrides: str) -> str:
        """Return the absolute ``products:admin_list`` URL for this state."""
        query = self.query(**overrides)
        return (
            f"{reverse('products:admin_list')}?{query}"
            if query
            else reverse("products:admin_list")
        )


def _product_token_query(token: str) -> Q:
    """Return the combined ``icontains`` OR for one token across search fields."""
    return reduce(
        or_, (Q(**{f"{field}__icontains": token}) for field in PRODUCT_SEARCH_FIELDS)
    )


def _admin_filter_products(
    products: QuerySet[Product], query: str
) -> QuerySet[Product]:
    """Return Products matching every whitespace-separated token in ``query``.

    Token AND over ``PRODUCT_SEARCH_FIELDS`` (name, code, description) with
    case-insensitive substring matching (``icontains``). No accent
    normalization, no fuzzy matching - the contract in ADR 0008.
    """
    for token in query.split():
        products = products.filter(_product_token_query(token))
    return products


def _parse_admin_list_state(request: HttpRequest) -> AdminProductListState:
    """Build the canonical list state from a GET query string.

    Unknown ``status``/``sort``/``direction`` values and non-numeric pages
    fall back to their defaults. Normalizing once here keeps the rest of the
    view free of defensive parsing and stops a junk parameter from being
    echoed back into the list's own links.
    """
    get = request.GET
    status = get.get("status", DEFAULT_STATUS)
    if status not in dict(ADMIN_STATUS_CHOICES):
        status = DEFAULT_STATUS
    sort = get.get("sort", DEFAULT_SORT)
    if sort not in ADMIN_PRODUCT_SORT_FIELDS:
        sort = DEFAULT_SORT
    direction = get.get("direction", DEFAULT_DIRECTION)
    if direction not in ("asc", "desc"):
        direction = DEFAULT_DIRECTION
    page = get.get("page", "1")
    return AdminProductListState(
        q=get.get("q", "").strip(),
        status=status,
        sort=sort,
        direction=direction,
        page=page if page.isdigit() else "1",
    )


def _admin_list_queryset(state: AdminProductListState) -> QuerySet[Product]:
    """Return the filtered, deterministically ordered Product queryset.

    Applies the status filter, the token-AND search, and the whitelisted
    sort. Ordering always appends ``pk`` as a tie-breaker so pagination stays
    stable when the sort column has duplicate values.
    """
    products: QuerySet[Product] = Product.objects.all()
    if state.status == "activos":
        products = products.filter(is_active=True)
    elif state.status == "inactivos":
        products = products.filter(is_active=False)
    if state.q:
        products = _admin_filter_products(products, state.q)
    field = ADMIN_PRODUCT_SORT_FIELDS[state.sort]
    if state.direction == "desc":
        field = f"-{field}"
    return products.order_by(field, "pk")


@method_decorator(PRODUCT_LIST_PERMISSION, name="dispatch")
class AdminProductListView(View):
    """Administrator "Gestión de productos" list in the Application Shell.

    Fully query-string driven (``q``, ``status``, ``sort``, ``direction``,
    ``page``): a fresh GET restores the same list, so the view holds no
    server-side state. Reading requires ``products.view``; the create and
    status-toggle affordances are additionally gated by ``products.create``
    and ``products.deactivate``. The grid is a card shelf (not a table, per ADR
    0008 - Products carry a ``photo``), and live search swaps only
    ``#product-grid`` so the query input keeps focus. The Vendor catalog
    (``products:list``) is a separate surface.
    """

    def get(self, request: HttpRequest) -> HttpResponse:
        """Render the filtered, sorted, paginated administrator list."""
        user = cast(User, request.user)
        state = _parse_admin_list_state(request)
        paginator = Paginator(_admin_list_queryset(state), ADMIN_PRODUCT_LIST_PAGE_SIZE)
        page_obj = paginator.get_page(state.page)

        page_links: list[dict[str, Any]] = []
        for item in paginator.get_elided_page_range(
            page_obj.number, on_each_side=1, on_ends=1
        ):
            if str(item) == str(paginator.ELLIPSIS):
                page_links.append(
                    {
                        "number": None,
                        "href": "",
                        "is_current": False,
                        "is_ellipsis": True,
                    }
                )
            else:
                page_links.append(
                    {
                        "number": item,
                        "href": state.url(page=str(item)),
                        "is_current": item == page_obj.number,
                        "is_ellipsis": False,
                    }
                )

        context = {
            **_shell_context(request, "products:admin_list", "Gestión de productos"),
            "q": state.q,
            "status": state.status,
            "sort": state.sort,
            "direction": state.direction,
            "products": page_obj.object_list,
            "page_obj": page_obj,
            "status_choices": ADMIN_STATUS_CHOICES,
            "sort_choices": ADMIN_PRODUCT_SORT_CHOICES,
            "direction_choices": ADMIN_PRODUCT_DIRECTION_CHOICES,
            "page_links": page_links,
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
            "clear_url": reverse("products:admin_list"),
            "total_count": paginator.count,
            "catalog_empty": not Product.objects.exists(),
            "can_create": has_permission(user, "products.create"),
            "can_toggle": has_permission(user, "products.deactivate"),
        }
        return render(request, "products/admin_product_list.html", context)


@method_decorator(PRODUCT_CREATE_PERMISSION, name="dispatch")
class ProductCreateView(View):
    """Administrator "Nuevo producto" creation screen.

    Renders the Product creation form inside the Application Shell with the
    PRODUCTOS sidebar item highlighted (``active_nav = "products:admin_list"``).
    Creating requires ``products.create`` (no model-based permission is ever
    consulted - the backend is the barrier, the "Nuevo producto" affordance in
    the list is only convenience).

    The persisted write, the required-name check, the photo contract, and the
    PRODUCT_CREATED audit row all happen inside ``create_product``; the form
    reuses ``validate_product_photo`` for early inline feedback but is never
    the only barrier (ADR 0008). Products are always created active -
    ``is_active`` is not a form field, so a tampered POST parameter is ignored.
    Domain rejection (``ProductNameRequiredError``, ``InvalidProductPhotoError``)
    re-renders the same page with the service's message attached inline to the
    relevant field, preserving the entered values - never a bare error string
    or a 500. Successful creation is a POST -> redirect -> GET: the
    confirmation message survives on the Product detail page.
    """

    def get(self, request: HttpRequest) -> HttpResponse:
        """Render the create form."""
        return self._render(request, ProductCreateForm())

    def post(self, request: HttpRequest) -> HttpResponse:
        """Persist through ``create_product``, or re-render with inline errors."""
        form = ProductCreateForm(request.POST, request.FILES)
        if not form.is_valid():
            return self._render(request, form)
        cleaned = form.cleaned_data
        try:
            product = create_product(
                name=cleaned["name"],
                code=cleaned["code"],
                description=cleaned["description"],
                photo=cleaned["photo"],
                actor=cast(User, request.user),
            )
        except ProductNameRequiredError as exc:
            form.add_error("name", str(exc))
        except InvalidProductPhotoError as exc:
            form.add_error("photo", str(exc))
        else:
            messages.success(request, "Producto creado correctamente.")
            return redirect("products:detail", pk=product.pk)
        return self._render(request, form)

    @staticmethod
    def _render(request: HttpRequest, form: ProductCreateForm) -> HttpResponse:
        """Render the create page for GET or a rejected POST."""
        return render(
            request,
            "products/product_create.html",
            {
                **_shell_context(request, "products:admin_list", "Crear producto"),
                "form": form,
                # The form is the single presentation-side record of which
                # fields the domain requires; validation lives in the service.
                "required_name_fields": form.required_name_fields,
            },
        )


@method_decorator(PRODUCT_LIST_PERMISSION, name="dispatch")
class ProductDetailView(View):
    """Read-only detail screen for a single Product.

    Renders the complete Product record inside the Application Shell with
    the PRODUCTOS sidebar item highlighted (``active_nav =
    "products:admin_list"``). Reading requires ``products.view``; the
    "Editar" and status-toggle affordances are additionally gated by
    ``products.update`` and ``products.deactivate`` (the toggle endpoint lands
    in ticket 06, the edit screen in ticket 05). Because deactivation is a
    soft delete and history must stay consultable, an inactive Product
    still renders (200); only an unknown UUID 404s. The module never
    renders prices - resolution is exclusively a pricing + sales concern.
    """

    def get(self, request: HttpRequest, pk: UUID) -> HttpResponse:
        """Render the detail page for ``pk``."""
        user = cast(User, request.user)
        product = get_object_or_404(Product, pk=pk)
        return render(
            request,
            "products/product_detail.html",
            {
                **_shell_context(request, "products:admin_list", "Detalle de producto"),
                "product": product,
                "can_edit": has_permission(user, "products.update"),
                "can_toggle": has_permission(user, "products.deactivate"),
            },
        )


# The Product display fields the update form exposes, matching the Product
# model attributes, so ``_product_form_initial`` mirrors a Product's current
# values into the form for editing. The photo is intentionally absent: a
# FileInput cannot be pre-populated, and the edit screen shows the stored
# photo separately.
_PRODUCT_FORM_FIELDS: tuple[str, ...] = ("name", "code", "description")


def _product_form_initial(product: Product) -> dict[str, Any]:
    """Return form initial data carrying ``product``'s current values.

    The edit form must load the Product's existing name/code/description on
    GET. Every form field name is a direct model attribute, so mirroring
    ``product`` into the form is a single mapping - there is no business logic
    here, only preloading.

    Args:
        product: The Product whose values preload the form.

    Returns:
        A mapping of form field name to the Product's current value.
    """
    return {field: getattr(product, field) for field in _PRODUCT_FORM_FIELDS}


@method_decorator(PRODUCT_UPDATE_PERMISSION, name="dispatch")
class ProductUpdateView(View):
    """Administrator "Editar producto" screen (ticket 05).

    Renders the Product editing form inside the Application Shell with the
    PRODUCTOS sidebar item highlighted (``active_nav = "products:admin_list"``).
    Editing requires ``products.update`` (the backend is the barrier, the
    "Editar" button in the detail page is only a convenience affordance) - but
    never a new codename: ``products.change`` does not exist.

    Both active and inactive Products can be edited; ``is_active`` is not a
    form field, so a soft-deactivated Product's state is untouched by this
    screen (state changes belong to the status toggle; a tampered POST with an
    ``is_active``/``status`` parameter is simply ignored).

    The photo field reuses the ticket 04 photo contract (real content with
    Pillow, JPEG/PNG/WebP, 5 MB), enforced inside ``update_product``; the form
    only reuses the same validator for early feedback. The form's
    ``clear_photo`` boolean is the explicit "Quitar imagen" signal - the
    three photo states (keep / replace / remove) translate to the service's
    ``photo``/``clear_photo`` seam, and a simultaneous replace+remove is
    rejected by the service. Display fields persist through ``update_product``,
    which records one granular PRODUCT_UPDATED row per field that actually
    changed (including the photo) and only deletes the replaced/removed photo
    file from storage after the DB transaction commits.

    Domain rejections (``ProductNameRequiredError``,
    ``InvalidProductPhotoError``, ``CannotReplaceAndClearPhotoError``)
    re-render the same page preserving every submitted value with the error
    attached inline, never a bare error string or a 500. Success is a POST ->
    redirect -> GET to the Product detail page with a confirmation message.
    An unknown UUID 404s.
    """

    def get(self, request: HttpRequest, pk: UUID) -> HttpResponse:
        """Render the edit form preloaded with the Product's current values."""
        product = get_object_or_404(Product, pk=pk)
        return self._render(
            request,
            product,
            ProductUpdateForm(initial=_product_form_initial(product)),
        )

    def post(self, request: HttpRequest, pk: UUID) -> HttpResponse:
        """Persist the edit through ``update_product``, or re-render inline."""
        product = get_object_or_404(Product, pk=pk)
        form = ProductUpdateForm(request.POST, request.FILES)
        if not form.is_valid():
            return self._render(request, product, form)
        cleaned = form.cleaned_data
        try:
            product = update_product(
                product,
                name=cleaned["name"],
                code=cleaned["code"],
                description=cleaned["description"],
                photo=cleaned["photo"],
                clear_photo=cleaned["clear_photo"],
                actor=cast(User, request.user),
            )
        except ProductNameRequiredError as exc:
            form.add_error("name", str(exc))
        except InvalidProductPhotoError as exc:
            form.add_error("photo", str(exc))
        except CannotReplaceAndClearPhotoError as exc:
            form.add_error("photo", str(exc))
        else:
            messages.success(request, "Producto actualizado correctamente.")
            return redirect("products:detail", pk=product.pk)
        # A rejected write rolled back the transaction above, so re-read the
        # Product to render its committed state (the form keeps the submitted
        # values, and the DB is the source of truth for the heading).
        product = Product.objects.get(pk=pk)
        return self._render(request, product, form)

    @staticmethod
    def _render(
        request: HttpRequest, product: Product, form: ProductUpdateForm
    ) -> HttpResponse:
        """Render the update page for GET or a rejected POST."""
        return render(
            request,
            "products/product_update.html",
            {
                **_shell_context(request, "products:admin_list", "Editar producto"),
                "product": product,
                "form": form,
                # The form is the single presentation-side record of which
                # fields the domain requires; validation lives in the service.
                "required_name_fields": form.required_name_fields,
            },
        )


VALID_TOGGLE_ACTIONS = frozenset({"activate", "deactivate"})
VALID_TOGGLE_SCOPES = frozenset({"list", "detail"})


@method_decorator(PRODUCT_TOGGLE_PERMISSION, name="dispatch")
class ProductStatusToggleView(View):
    """POST-only soft deactivate/reactivate endpoint for Products.

    The status toggle (ticket 06) drives the idempotent
    ``deactivate_product``/``activate_product`` services - the backend is
    the barrier, the shared Alpine modal in the list/detail pages is only a
    confirmation affordance. ``action=deactivate|activate`` selects the
    direction and ``scope=list|detail`` selects the fragment swapped back:
    ``list`` returns a fresh card for ``#product-card-<pk>``, ``detail``
    returns the Product's status area (badge + toggle + a flash describing
    what happened, including an explicit "no changes" message for a no-op).
    Both directions are gated by ``products.deactivate``.

    Resolution order is deliberate: the Product is fetched first, so an
    unknown UUID is a 404 regardless of ``action``/``scope`` (no "400 for a
    UUID that does not exist"); the action/scope validation comes after.
    Real transitions are audited atomically inside the service; repeated
    same-state posts are write-free no-ops emitting no PRODUCT_DEACTIVATED /
    PRODUCT_ACTIVATED row. Responses are bare fragments - never the
    Application Shell - because this is an intra-page swap (the list keeps
    ``active_nav = products:admin_list``). Any other HTTP method is 405.
    """

    def get(self, request: HttpRequest, pk: UUID) -> HttpResponse:
        """Reject non-POST methods with HTTP 405."""
        del request, pk
        return HttpResponseNotAllowed(["POST"])

    def post(self, request: HttpRequest, pk: UUID) -> HttpResponse:
        """Toggle the Product's active state and return an HTMX fragment."""
        product = get_object_or_404(Product, pk=pk)
        action = request.POST.get("action", "")
        scope = request.POST.get("scope", "")
        if action not in VALID_TOGGLE_ACTIONS:
            return HttpResponseBadRequest("Acción no válida.")
        if scope not in VALID_TOGGLE_SCOPES:
            return HttpResponseBadRequest("Alcance no válido.")

        was_active = product.is_active
        user = cast(User, request.user)
        if action == "deactivate":
            product = deactivate_product(product, actor=user)
        else:
            product = activate_product(product, actor=user)

        status_flash = ""
        if scope == "detail":
            if was_active and not product.is_active:
                status_flash = "Producto desactivado."
            elif not was_active and product.is_active:
                status_flash = "Producto reactivado."
            elif not product.is_active:
                status_flash = "El producto ya se encontraba inactivo, no hay cambios."
            else:
                status_flash = "El producto ya se encontraba activo, no hay cambios."

        template_name = (
            "products/_admin_product_card.html"
            if scope == "list"
            else "products/_product_detail_status.html"
        )
        return render(
            request,
            template_name,
            {
                "product": product,
                "can_toggle": True,
                "status_flash": status_flash,
            },
        )


@method_decorator(PRODUCT_LIST_PERMISSION, name="dispatch")
class ProductCatalogView(View):
    """Read-only catalog of active Products for any ``products.view`` holder.

    A plain reference list (photo, name, optional code and description) that
    never renders prices: per-Client price resolution is exclusively a pricing
    + sales concern (BR-006 / resolve_price), so showing a Client-less price
    here would be wrong. The photo is part of the ``only`` projection: the
    thumbnail is read for every row, and deferring it would cost one extra
    query per Product.
    """

    def get(self, request: HttpRequest) -> HttpResponse:
        """Render the active-only product catalog."""
        user = cast(User, request.user)
        products = Product.objects.filter(is_active=True).only(
            "name", "code", "description", "photo"
        )
        return render(
            request,
            "products/product_list.html",
            {
                "products": products,
                "sidebar_nav": sidebar_groups_for(user),
                "active_nav": "products:list",
                "page_title": "Productos",
            },
        )


def product_photo(request: HttpRequest, path: str) -> HttpResponse | FileResponse:
    """Serve a stored product photo to an authorized business principal.

    Production has no generic ``/media/`` route (ADR 0022). This view is
    registered only when ``DEBUG`` is off and is deliberately mounted under
    ``MEDIA_URL`` so every template and every already-saved
    ``Product.photo.url`` keeps working unchanged. It never serves an arbitrary
    media file: the requested name must belong to a ``Product.photo`` row and
    the principal must hold one of :data:`PRODUCT_PHOTO_PERMISSIONS`. The
    private company logo and any other model's files are therefore unreachable
    through it.

    Anonymous requests and unauthorized principals answer ``404`` instead of a
    login redirect because the caller is a browser ``<img>`` that cannot follow
    one, and a redirect would leak the existence of the route. ``serve`` adds
    the safe path resolution, content type and ``Last-Modified`` handling.
    """
    if not request.user.is_authenticated:
        raise Http404
    if not any(
        has_permission(request.user, codename) for codename in PRODUCT_PHOTO_PERMISSIONS
    ):
        raise Http404
    # A ``Product.photo`` name is always produced by the storage backend, but
    # this view must not rely on that to keep the route inside the product
    # prefix. Reject traversal and Windows separators before any storage call;
    # otherwise a crafted row could resolve to ``company/logo/...`` inside the
    # same MEDIA_ROOT and turn this door into a logo reader.
    if path.startswith("/") or "\\" in path or ".." in path.split("/"):
        raise Http404
    name = f"products/{path}"
    if not Product.objects.filter(photo=name).exists():
        raise Http404
    response = serve(request, name, document_root=str(settings.MEDIA_ROOT))
    response["Cache-Control"] = PRODUCT_PHOTO_CACHE_CONTROL
    return response
