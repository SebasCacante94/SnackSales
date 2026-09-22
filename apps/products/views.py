"""Views for the products domain.

Presentation layer for product-facing screens. Two surfaces exist (ADR
0008): the Vendor read-only catalog (``products:list``) and the
Administrator ``Gestión de productos`` module inside the Application
Shell. This ticket ships the Administrator list; the detail and create
routes are placeholders that keep their links resolving inside the shell
until their own tickets (03 and 04) replace them.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from functools import reduce
from operator import or_
from typing import Any, cast
from urllib.parse import urlencode
from uuid import UUID

from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.db.models import Q, QuerySet
from django.http import HttpRequest, HttpResponse
from django.shortcuts import get_object_or_404, render
from django.urls import reverse
from django.utils.decorators import method_decorator
from django.views import View

from apps.accounts.models import User
from apps.accounts.navigation import sidebar_groups_for
from apps.accounts.permissions import (
    ViewDecorator,
    has_permission,
    require_catalog_permission,
)
from apps.products.models import Product

PRODUCT_LIST_PERMISSION: list[ViewDecorator] = [
    login_required(login_url="accounts:login"),
    require_catalog_permission("products.view"),
]

PRODUCT_CREATE_PERMISSION: list[ViewDecorator] = [
    login_required(login_url="accounts:login"),
    require_catalog_permission("products.create"),
]

DEFAULT_STATUS = "activos"
DEFAULT_SORT = "nombre"
DEFAULT_DIRECTION = "asc"
ADMIN_PRODUCT_LIST_PAGE_SIZE = 12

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
    and ``products.delete``. The grid is a card shelf (not a table, per ADR
    0008 - Products carry a ``photo``), and live search swaps only
    ``#product-grid`` so the query input keeps focus. The Vendor catalog
    (``products:list``) is a separate, untouched surface.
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
            "can_toggle": has_permission(user, "products.delete"),
        }
        return render(request, "products/admin_product_list.html", context)


@method_decorator(PRODUCT_CREATE_PERMISSION, name="dispatch")
class ProductCreatePlaceholderView(View):
    """Temporary stand-in for the Product creation screen (ticket 04).

    The list's "Nuevo producto" action points at ``products:create``; this
    placeholder keeps the route resolving inside the shell until the real
    creation form (with the photo contract) lands.
    """

    def get(self, request: HttpRequest) -> HttpResponse:
        """Render the placeholder create page."""
        return render(
            request,
            "products/stub.html",
            {
                **_shell_context(request, "products:admin_list", "Crear producto"),
                "message": "La creación de productos estará disponible próximamente.",
            },
        )


@method_decorator(PRODUCT_LIST_PERMISSION, name="dispatch")
class ProductDetailPlaceholderView(View):
    """Temporary stand-in for the Product detail screen (ticket 03).

    The list's cards already link to ``products:detail``; this placeholder
    keeps that route resolving and rendering inside the Application Shell
    until the real detail screen replaces it. It carries no domain logic
    beyond resolving the Product (so an unknown UUID still 404s).
    """

    def get(self, request: HttpRequest, pk: UUID) -> HttpResponse:
        """Render the placeholder detail page for ``pk``."""
        product = get_object_or_404(Product, pk=pk)
        return render(
            request,
            "products/stub.html",
            {
                **_shell_context(request, "products:admin_list", "Detalle de producto"),
                "message": (
                    f"El detalle de {product.name} estará disponible próximamente."
                ),
            },
        )


@method_decorator(PRODUCT_LIST_PERMISSION, name="dispatch")
class ProductCatalogView(View):
    """Read-only catalog of active Products for any ``products.view`` holder.

    A plain reference list (name, optional code and description) that never
    renders prices: per-Client price resolution is exclusively a pricing +
    sales concern (BR-006 / resolve_price), so showing a Client-less price
    here would be wrong.
    """

    def get(self, request: HttpRequest) -> HttpResponse:
        """Render the active-only product catalog."""
        user = cast(User, request.user)
        products = Product.objects.filter(is_active=True).only(
            "name", "code", "description"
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
