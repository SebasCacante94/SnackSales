"""Views for the pricing domain.

Presentation layer for the Administrator ``Gestión de listas de precios``
module inside the Application Shell (ADR 0009), the third surface to leave
Django Admin after Clients (ADR 0007) and Products (ADR 0008). The domain
itself is untouched: price resolution, the list lifecycle, the default-list
invariants and the 5-active quota all stay in ``services.py``, and these
views only read and render around them.

The ``Gestión de listas de precios`` table (ticket 02) and the read-only
detail screen (ticket 03) are the module's first real screens; the remaining
ones still render the shared ``pricing/stub.html`` placeholder and the two POST
endpoints answer 501 until their own ticket (06).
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
from django.db.models import Count, Q, QuerySet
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
from apps.pricing.models import MAX_ACTIVE_PRICELISTS, PriceList
from apps.products.models import Product

PRICE_LIST_VIEW_PERMISSION: list[ViewDecorator] = [
    login_required(login_url="accounts:login"),
    require_catalog_permission("price_lists.view"),
]

PRICE_LIST_CREATE_PERMISSION: list[ViewDecorator] = [
    login_required(login_url="accounts:login"),
    require_catalog_permission("price_lists.create"),
]

PRICE_LIST_UPDATE_PERMISSION: list[ViewDecorator] = [
    login_required(login_url="accounts:login"),
    require_catalog_permission("price_lists.update"),
]

# ``price_lists.delete`` is the catalog's soft-deactivation verb: the state
# toggle only ever activates or deactivates a list (BR-009/BR-013/BR-014).
PRICE_LIST_TOGGLE_PERMISSION: list[ViewDecorator] = [
    login_required(login_url="accounts:login"),
    require_catalog_permission("price_lists.delete"),
]

ACTIVE_NAV = "pricing:admin_list"

NOT_IMPLEMENTED = "Todavía no hay una pantalla para esta operación."

DEFAULT_STATUS = "activas"
ADMIN_PRICE_LIST_PAGE_SIZE = 10

# (value, Spanish label) for the status filter select; "activas" is default.
ADMIN_STATUS_CHOICES: tuple[tuple[str, str], ...] = (
    ("activas", "Activas"),
    ("inactivas", "Inactivas"),
    ("todas", "Todas"),
)

# Token-AND search field set: the list screen searches the two fields the
# Administrator can identify a list by (name and code), per the list contract.
PRICE_LIST_SEARCH_FIELDS: tuple[str, ...] = ("name", "code")

# The id of the detail screen's status fragment. The view owns it because
# ticket 06 both re-renders that fragment in place (``scope=detail``) and
# swaps it, so the id is a contract between the page and the endpoint rather
# than a literal living in two templates.
DETAIL_STATUS_AREA_ID = "price-list-status-area"


def _shell_context(request: HttpRequest, page_title: str) -> dict[str, Any]:
    """Build the Application Shell context shared by the pricing views.

    Every screen of the module declares the same ``active_nav`` - the
    ``Listas de precios`` sidebar item - so the highlight is exact-match
    reflection of one value, never a URL heuristic (ADR 0006/0007/0008).
    """
    user = cast(User, request.user)
    return {
        "sidebar_nav": sidebar_groups_for(user),
        "active_nav": ACTIVE_NAV,
        "page_title": page_title,
    }


def _status_modal_included(*, can_update: bool, can_toggle: bool) -> bool:
    """Whether a screen must include the shared confirmation dialog.

    Decided by permission, not by the list's state: the ticket's rule
    "include the dialog with ``price_lists.delete``" contradicts its own "no
    dead buttons", because the promotion trigger is gated by
    ``price_lists.update`` - including the dialog only with ``delete`` would
    leave a "Marcar como predeterminada" button with no dialog to open. Ticket
    02 took the same resolution for the table.

    Deliberately *not* refined per list: whether a given list can actually
    render a trigger also depends on the blocking rules (default list, Clients
    assigned), and mirroring those in the view would duplicate domain decisions
    in the presentation layer and let the two disagree. A viewer who can mutate
    a module may therefore get a dialog no trigger opens - inert, and the only
    safe direction to err in; a trigger with no dialog is a dead button.

    Both screens ask this one function instead of deciding twice.
    """
    return can_toggle or can_update


def _render_stub(request: HttpRequest, page_title: str) -> HttpResponse:
    """Render the module placeholder inside the Application Shell.

    A single shared placeholder template for every skeleton screen: it keeps
    the shell contract (sidebar, header, one ``<main>``, ``data-page-title``)
    true from the first commit, so the later tickets only replace content.
    """
    return render(
        request,
        "pricing/stub.html",
        {
            **_shell_context(request, page_title),
            "stub_message": NOT_IMPLEMENTED,
        },
    )


@dataclass(frozen=True, slots=True)
class PriceListListState:
    """The canonical query-string state of the price-list administration table.

    Only three keys, because the list offers no column sorting in v1: ``q``
    (search), ``status`` and ``page``. Every list interaction preserves this
    state, so a fresh GET with the same query string restores the same table -
    the screen holds no server-side state at all (spec-mvp, list contract).
    """

    q: str = ""
    status: str = DEFAULT_STATUS
    page: str = "1"

    def query(self, **overrides: str) -> str:
        """Return the URL-encoded query string for this state, with overrides.

        ``status`` is always serialized so the URL is self-describing; an empty
        ``q`` and a default ``page`` of 1 are omitted because a fresh GET
        restores them anyway. Around a hypothetical page-3 search, dropping
        ``page`` on an override is what makes search/filter changes reset
        pagination without the caller having to remember to strip it.
        "Limpiar filtros" is the one explicit reset: it links to the bare
        ``pricing:admin_list`` URL.
        """
        data = asdict(self)
        data.update(overrides)
        parts: list[tuple[str, str]] = []
        if data["q"]:
            parts.append(("q", data["q"]))
        parts.append(("status", data["status"]))
        if data["page"] != "1":
            parts.append(("page", data["page"]))
        return urlencode(parts)

    def url(self, **overrides: str) -> str:
        """Return the absolute ``pricing:admin_list`` URL for this state."""
        query = self.query(**overrides)
        return (
            f"{reverse('pricing:admin_list')}?{query}"
            if query
            else reverse("pricing:admin_list")
        )


def _price_list_token_query(token: str) -> Q:
    """Return the combined ``icontains`` OR for one token across the fields."""
    return reduce(
        or_, (Q(**{f"{field}__icontains": token}) for field in PRICE_LIST_SEARCH_FIELDS)
    )


def _parse_admin_list_state(request: HttpRequest) -> PriceListListState:
    """Build the canonical list state from a GET query string.

    An unknown ``status`` and a non-numeric ``page`` fall back to their
    defaults. Normalizing once here keeps the rest of the view free of
    defensive parsing and stops a junk parameter from being echoed back into
    the list's own links.
    """
    get = request.GET
    status = get.get("status", DEFAULT_STATUS)
    if status not in dict(ADMIN_STATUS_CHOICES):
        status = DEFAULT_STATUS
    page = get.get("page", "1")
    return PriceListListState(
        q=get.get("q", "").strip(),
        status=status,
        page=page if page.isdigit() else "1",
    )


def _admin_list_queryset(state: PriceListListState) -> QuerySet[PriceList]:
    """Return the filtered, deterministically ordered PriceList queryset.

    The two counters the table shows are annotated here, each with
    ``distinct=True`` because a single row joins both ``items`` and ``clients``:
    without it the cross-product would inflate both numbers. Ordering is fixed
    by name (the model ordering) with ``pk`` as a tie-breaker, so pagination
    stays stable when two lists share a name and no query parameter can change
    it - v1 has no column sorting.
    """
    price_lists = PriceList.objects.annotate(
        items_count=Count("items", distinct=True),
        clients_count=Count("clients", distinct=True),
    )
    if state.status == "activas":
        price_lists = price_lists.filter(is_active=True)
    elif state.status == "inactivas":
        price_lists = price_lists.filter(is_active=False)
    for token in state.q.split():
        price_lists = price_lists.filter(_price_list_token_query(token))
    return price_lists.order_by("name", "pk")


def _detail_queryset() -> QuerySet[PriceList]:
    """Return the annotated queryset that backs the detail screen.

    Three numbers, all local counts that the template never computes:
    ``items_count`` (the list's own prices), ``clients_count`` (its assigned
    Clients, which also decides the deactivation blocker) and
    ``active_priced_count`` (how much of the *active* catalog this list prices).
    The filtered aggregate must still be ``distinct`` because the same row also
    joins ``clients``, whose multiplicity would otherwise inflate it.

    The detail status fragment re-renders the same annotations on a state
    change (ticket 06), so they live in one place: the screen and its fragment
    can never disagree about the numbers.
    """
    return PriceList.objects.annotate(
        items_count=Count("items", distinct=True),
        clients_count=Count("clients", distinct=True),
        active_priced_count=Count(
            "items", filter=Q(items__product__is_active=True), distinct=True
        ),
    )


@method_decorator(PRICE_LIST_VIEW_PERMISSION, name="dispatch")
class PriceListAdminListView(View):
    """Administrator "Gestión de listas de precios" table in the shell.

    Fully query-string driven (``q``, ``status``, ``page``): a fresh GET
    restores the same table, so the view holds no server-side state. Reading
    requires ``price_lists.view``; the create, edit, promotion and
    state-toggle entries are additionally gated by ``price_lists.create``,
    ``price_lists.update`` and ``price_lists.delete``.

    The active-quota occupancy is computed here and handed to the template as
    two numbers, together with ``MAX_ACTIVE_PRICELISTS`` from the domain: the
    "5" is a domain constant and is never re-decided in the view or the
    template.

    Row blocking (default list, assigned Clients) is *preventive UX*, decided
    per row in the row template from the row's own state and the counts
    annotated here - the spec calls these row rules preventive precisely so an
    impossible entry is never offered. The rules themselves stay untouched in
    ``services.py``: the domain remains the authority on the POST, which is why
    this ticket ships no endpoint and no service call.
    """

    def get(self, request: HttpRequest) -> HttpResponse:
        """Render the filtered, paginated administrator table."""
        user = cast(User, request.user)
        state = _parse_admin_list_state(request)
        paginator = Paginator(_admin_list_queryset(state), ADMIN_PRICE_LIST_PAGE_SIZE)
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

        can_create = has_permission(user, "price_lists.create")
        can_update = has_permission(user, "price_lists.update")
        can_toggle = has_permission(user, "price_lists.delete")
        context = {
            **_shell_context(request, "Gestión de listas de precios"),
            "q": state.q,
            "status": state.status,
            "price_lists": page_obj.object_list,
            "page_obj": page_obj,
            "status_choices": ADMIN_STATUS_CHOICES,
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
            "clear_url": reverse("pricing:admin_list"),
            "total_count": paginator.count,
            "active_count": PriceList.objects.filter(is_active=True).count(),
            "max_active_price_lists": MAX_ACTIVE_PRICELISTS,
            "catalog_empty": not PriceList.objects.exists(),
            "can_create": can_create,
            "can_update": can_update,
            "can_toggle": can_toggle,
            "show_status_modal": _status_modal_included(
                can_update=can_update, can_toggle=can_toggle
            ),
        }
        return render(request, "pricing/admin_price_list.html", context)


@method_decorator(PRICE_LIST_VIEW_PERMISSION, name="dispatch")
class PriceListDetailView(View):
    """Read-only PriceList detail screen (ticket 03).

    The stable reading surface of a list: its identity (name, code, the
    "Predeterminada" and "Activa"/"Inactiva" badges, creation date), the
    active-quota occupancy, an informative price summary, and the Clients
    currently assigned to it. Reading requires ``price_lists.view``; the three
    ``price_lists.update`` entries (edit name/code, manage prices, promote to
    default) and the ``price_lists.delete`` state toggle are each authorized by
    their own codename, so access to the module never enables an operation.

    The screen is read-only by construction: it writes nothing and calls no
    service. The assigned Clients are *information* - reassignment belongs to
    the Clients module alone - and the price summary counts this list's items
    against the active catalog without ever resolving a per-Product price,
    which is exclusively ``resolve_price``'s job.

    Because deactivation is logical (BR-009), an inactive list still renders
    (200) and stays fully administrable; only an unknown UUID 404s.

    State blocking (the default list, a list assigned to Clients) is the same
    preventive UX the table renders, decided from the list's own state and the
    annotated counts: the reason is shown where the state entry would be, never
    as a dead button. The rules themselves stay untouched in ``services.py``,
    which stays the authority on the POST (ticket 06).
    """

    def get(self, request: HttpRequest, pk: UUID) -> HttpResponse:
        """Render the detail page for ``pk``."""
        user = cast(User, request.user)
        price_list = get_object_or_404(_detail_queryset(), pk=pk)
        can_update = has_permission(user, "price_lists.update")
        can_toggle = has_permission(user, "price_lists.delete")
        return render(
            request,
            "pricing/price_list_detail.html",
            {
                **_shell_context(request, "Detalle de lista de precios"),
                "price_list": price_list,
                # Read-only relation traversal: no import of the customers app
                # and no write. Clients are ordered by business name (the model
                # ordering) with a ``pk`` tie-breaker, so two shops sharing a
                # name never swap places between renders.
                "clients": price_list.clients.order_by("business_name", "pk"),
                "active_count": PriceList.objects.filter(is_active=True).count(),
                "max_active_price_lists": MAX_ACTIVE_PRICELISTS,
                "active_products_count": Product.objects.filter(is_active=True).count(),
                "status_area_id": DETAIL_STATUS_AREA_ID,
                "can_update": can_update,
                "can_toggle": can_toggle,
                "show_status_modal": _status_modal_included(
                    can_update=can_update, can_toggle=can_toggle
                ),
            },
        )


@method_decorator(PRICE_LIST_CREATE_PERMISSION, name="dispatch")
class PriceListCreateView(View):
    """Administrator "Nueva lista de precios" form (ticket 04).

    Placeholder until its own ticket: creating requires
    ``price_lists.create``; the domain rule that a list is always created
    active and never default is enforced by ``create_pricelist``, not here.
    """

    def get(self, request: HttpRequest) -> HttpResponse:
        """Render the create placeholder in the shell."""
        return _render_stub(request, "Crear lista de precios")


@method_decorator(PRICE_LIST_UPDATE_PERMISSION, name="dispatch")
class PriceListUpdateView(View):
    """Administrator "Editar lista de precios" form (ticket 04).

    Placeholder until its own ticket: editing requires
    ``price_lists.update``; ``is_active``/``is_default`` are never form
    fields, so this screen can only ever delegate to ``update_pricelist``.
    """

    def get(self, request: HttpRequest, pk: UUID) -> HttpResponse:
        """Render the edit placeholder in the shell."""
        del pk
        return _render_stub(request, "Editar lista de precios")


@method_decorator(PRICE_LIST_UPDATE_PERMISSION, name="dispatch")
class PriceListManageItemsView(View):
    """Per-row price grid for one PriceList (ticket 05).

    Placeholder until its own ticket: managing prices requires
    ``price_lists.update`` (the same verb that promotes a list to default).
    The grid is not a bulk editor and never resolves the default-list
    fallback - that is exclusively ``resolve_price``'s job.
    """

    def get(self, request: HttpRequest, pk: UUID) -> HttpResponse:
        """Render the price-grid placeholder in the shell."""
        del pk
        return _render_stub(request, "Gestionar precios")


@method_decorator(PRICE_LIST_TOGGLE_PERMISSION, name="dispatch")
class PriceListStatusToggleView(View):
    """POST-only activate/deactivate endpoint (ticket 06).

    Placeholder until its own ticket: a permitted POST answers 501 without
    touching the domain, so the idempotent ``activate_pricelist`` /
    ``deactivate_pricelist`` services (and their blocking rules for the
    default list and for lists assigned to Clients) are not engaged yet. Any
    other method is 405, exactly as the real endpoint will be.
    """

    def post(self, request: HttpRequest, pk: UUID) -> HttpResponse:
        """Answer 501 until the real endpoint lands."""
        del request, pk
        return HttpResponse(NOT_IMPLEMENTED, status=501)


@method_decorator(PRICE_LIST_UPDATE_PERMISSION, name="dispatch")
class PriceListSetDefaultView(View):
    """POST-only "mark as default" endpoint (ticket 06).

    Placeholder until its own ticket: promoting a list follows the update
    mapping (``price_lists.update`` - no new codename) and ends in a redirect
    to ``pricing:admin_list``, because the operation is bulk-visible across
    the list. A permitted POST answers 501 without touching the domain.
    """

    def post(self, request: HttpRequest, pk: UUID) -> HttpResponse:
        """Answer 501 until the real endpoint lands."""
        del request, pk
        return HttpResponse(NOT_IMPLEMENTED, status=501)
