"""Views for the pricing domain.

Presentation layer for the Administrator ``Gestión de listas de precios``
module inside the Application Shell (ADR 0009), the third surface to leave
Django Admin after Clients (ADR 0007) and Products (ADR 0008). The domain
itself is untouched: price resolution, the list lifecycle, the default-list
invariants and the 5-active quota all stay in ``services.py``, and these
views only read and render around them.

The ``Gestión de listas de precios`` table (ticket 02), the read-only detail
screen (ticket 03), the create/edit forms (ticket 04) and the per-list price
grid (ticket 05) are the module's real screens; the two POST endpoints of the
list lifecycle answer 501 until their own ticket (06).
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import asdict, dataclass
from functools import partial, reduce
from operator import or_
from typing import Any, cast
from urllib.parse import urlencode
from uuid import UUID

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.db.models import Count, Q, QuerySet
from django.http import HttpRequest, HttpResponse, HttpResponseBadRequest
from django.shortcuts import get_object_or_404, redirect, render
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
from apps.pricing.exceptions import (
    PriceListMaxActiveError,
    PriceListNameRequiredError,
)
from apps.pricing.forms import PriceListForm, PriceListItemForm
from apps.pricing.models import (
    MAX_ACTIVE_PRICELISTS,
    MIN_PRICE,
    PriceList,
    PriceListItem,
)
from apps.pricing.services import (
    add_pricelist_item,
    create_pricelist,
    remove_pricelist_item,
    update_pricelist,
    update_pricelist_item,
)
from apps.products.models import Product
from core.exceptions import SnackSalesError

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
PRICE_GRID_PAGE_SIZE = 10

# (value, Spanish label) for the status filter select; "activas" is default.
ADMIN_STATUS_CHOICES: tuple[tuple[str, str], ...] = (
    ("activas", "Activas"),
    ("inactivas", "Inactivas"),
    ("todas", "Todas"),
)

# Token-AND search field set: the list screen searches the two fields the
# Administrator can identify a list by (name and code), per the list contract.
PRICE_LIST_SEARCH_FIELDS: tuple[str, ...] = ("name", "code")

# The price grid is a Product catalog, so it searches the two fields that
# identify a *product* - its own name and code - never a price list's.
PRODUCT_SEARCH_FIELDS: tuple[str, ...] = ("name", "code")

# The id of the detail screen's status fragment. The view owns it because
# ticket 06 both re-renders that fragment in place (``scope=detail``) and
# swaps it, so the id is a contract between the page and the endpoint rather
# than a literal living in two templates.
DETAIL_STATUS_AREA_ID = "price-list-status-area"

# The two actions a grid row can submit. A missing ``action`` is a save, never a
# removal: an empty price submission is a no-op, so nothing but the explicit
# removal may ever delete a price.
PRICE_ITEM_SAVE_ACTION = "save"
PRICE_ITEM_REMOVE_ACTION = "remove_price"
PRICE_ITEM_ACTIONS: tuple[str, ...] = (
    PRICE_ITEM_SAVE_ACTION,
    PRICE_ITEM_REMOVE_ACTION,
)

# Per-row outcome copy, rendered inside the row that caused it and hidden by
# Alpine after a moment. A grid POST answers with one row, never a page, so a
# global ``messages`` flash would be invisible to the swap.
PRICE_SAVED_FLASH = "✓ Precio actualizado"
PRICE_REMOVED_FLASH = "✓ Precio eliminado"

# A row that names no product, or one of these actions, is not a price edit at
# all: answering 400 keeps a malformed or tampered submission from looking like
# a successful save. Not a rendered message - a 400 body is a developer's view.
INVALID_ROW_RESPONSE = "Fila de precio no válida."
INVALID_ACTION_RESPONSE = "Acción de fila de precio no válida."

# Truthy spellings of the ``include_inactive`` checkbox, accepted in the query
# string (the checkbox posts one of them) and by an override on a link.
INCLUDE_INACTIVE_TRUE: frozenset[str] = frozenset({"1", "true", "on"})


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


def _token_query(token: str, fields: tuple[str, ...]) -> Q:
    """Return the combined ``icontains`` OR for one token across ``fields``.

    One definition of the module's token-AND search, shared by the two tabular
    screens: the list table searches a list's identifying fields and the price
    grid searches a product's, so the rule lives once and each screen only names
    its own field set.
    """
    return reduce(or_, (Q(**{f"{field}__icontains": token}) for field in fields))


def _pagination_links(
    paginator: Paginator[Any], current_page: int, url: Callable[..., str]
) -> list[dict[str, Any]]:
    """Return the template-ready page links of ``paginator``.

    The two tabular screens of the module (the price lists table and the price
    grid) paginate identically and must both preserve their own query-string
    state in every link, so the elided range is built once here and each
    screen passes its own ``state.url`` as the link builder. A "link" is a
    plain dict the templates only read; the ellipsis marker is flagged instead
    of being rendered, because a disabled ellipsis is a dead control.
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
                    "href": url(page=str(item)),
                    "is_current": item == current_page,
                    "is_ellipsis": False,
                }
            )
    return links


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
        price_lists = price_lists.filter(_token_query(token, PRICE_LIST_SEARCH_FIELDS))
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

        page_links = _pagination_links(paginator, page_obj.number, state.url)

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
    """Administrator "Nueva lista de precios" screen (ticket 04).

    Renders the creation form inside the Application Shell with the LISTAS DE
    PRECIOS sidebar item highlighted (``active_nav = "pricing:admin_list"``).
    Creating requires ``price_lists.create`` - the backend is the barrier, the
    "+ Nueva lista" affordance in the table is only convenience.

    Two fields and nothing else: the name and the free-form code (FR-026, whose
    format is still undecided, so the form validates its shape - the model's
    ``max_length`` - and nothing more). ``is_active`` and ``is_default`` are not
    fields, so a tampered POST parameter is dropped by the form and a list is
    always created active and never default (``create_pricelist`` decides).
    The non-blank name rule lives only in the service, so the view attaches
    ``PriceListNameRequiredError``'s own message to the name field instead of
    paraphrasing the rule.

    This is the only screen that shows the active-quota occupancy, because it
    is the only one where the answer changes what is possible: at the ceiling
    the submit is disabled and the page explains that a list must be
    deactivated first. That is prevention, not enforcement - a POST that still
    reaches the screen with a full quota (or that arrives between the check and
    a concurrent creation) is rejected by ``create_pricelist`` under its
    advisory lock, and ``PriceListMaxActiveError`` is presented as a non-field
    error on the same page. There is no "create it inactive" affordance: it
    would dodge the very ceiling the screen reports.

    Success is a POST -> redirect -> GET to ``pricing:detail`` with a
    confirmation message, so a reload never re-posts.
    """

    def get(self, request: HttpRequest) -> HttpResponse:
        """Render the create form with the current quota occupancy."""
        return self._render(request, PriceListForm())

    def post(self, request: HttpRequest) -> HttpResponse:
        """Persist through ``create_pricelist``, or re-render with errors."""
        form = PriceListForm(request.POST)
        if not form.is_valid():
            return self._render(request, form)
        cleaned = form.cleaned_data
        try:
            price_list = create_pricelist(
                name=cleaned["name"],
                code=cleaned["code"],
                actor=cast(User, request.user),
            )
        except PriceListNameRequiredError as exc:
            form.add_error("name", str(exc))
        except PriceListMaxActiveError as exc:
            form.add_error(None, str(exc))
        else:
            messages.success(request, "Lista de precios creada correctamente.")
            return redirect("pricing:detail", pk=price_list.pk)
        return self._render(request, form)

    @staticmethod
    def _render(request: HttpRequest, form: PriceListForm) -> HttpResponse:
        """Render the create page for GET or a rejected POST.

        ``is_quota_full`` is derived from the counts the domain already owns
        (``active_count`` against ``MAX_ACTIVE_PRICELISTS``) and used only to
        present the ceiling: the service re-checks it, so a stale ``False`` here
        can never let a sixth active list through.
        """
        active_count = PriceList.objects.filter(is_active=True).count()
        return render(
            request,
            "pricing/price_list_create.html",
            {
                **_shell_context(request, "Crear lista de precios"),
                "form": form,
                "required_name_fields": form.required_name_fields,
                "active_count": active_count,
                "max_active_price_lists": MAX_ACTIVE_PRICELISTS,
                "is_quota_full": active_count >= MAX_ACTIVE_PRICELISTS,
            },
        )


# The PriceList display fields the form exposes, matching the PriceList model
# attributes, so ``_price_list_form_initial`` mirrors a list's current values
# into the form. The flags are intentionally absent: they are not form fields,
# so preloading them would be dead data.
_PRICE_LIST_FORM_FIELDS: tuple[str, ...] = ("name", "code")


def _price_list_form_initial(price_list: PriceList) -> dict[str, Any]:
    """Return form initial data carrying ``price_list``'s current values.

    The edit form must load the list's existing name and code on GET, or a
    submit would silently blank the code. Every form field name is a direct
    model attribute, so mirroring the list into the form is a single mapping -
    there is no business logic here, only preloading.

    Args:
        price_list: The PriceList whose values preload the form.

    Returns:
        A mapping of form field name to the PriceList's current value.
    """
    return {field: getattr(price_list, field) for field in _PRICE_LIST_FORM_FIELDS}


@method_decorator(PRICE_LIST_UPDATE_PERMISSION, name="dispatch")
class PriceListUpdateView(View):
    """Administrator "Editar lista de precios" screen (ticket 04).

    Renders the editing form inside the Application Shell with the LISTAS DE
    PRECIOS sidebar item highlighted (``active_nav = "pricing:admin_list"``).
    Editing requires ``price_lists.update``, the same verb that promotes a list
    to default - the screen introduces no new codename.

    The form preloads the list's current name and code and edits only those, so
    the screen can only ever delegate to ``update_pricelist``; ``is_active`` and
    ``is_default`` are not fields, and a tampered POST parameter is ignored.
    Keeping the flags out of the form is what stops this screen and the state
    endpoints (ticket 06) from disagreeing: that service saves with
    ``update_fields=["name", "code"]`` and never touches the flags, and the
    state has its own operations with their own blocking rules (the default
    list, a list assigned to Clients). Every list is editable, active, inactive
    or default - editing a name or a code is data hygiene, not a state change -
    so a soft-deactivated list still renders (200); only an unknown UUID 404s.

    No quota occupancy is shown: an edit never changes the active count, so the
    count would be decoration. Domain rejection (``PriceListNameRequiredError``)
    re-renders the same page with the service's message attached to the name
    field, preserving the submitted values. Success is a POST -> redirect -> GET
    to ``pricing:detail``; the per-field ``PRICE_LIST_UPDATED`` audit rows are
    the service's, emitted only for the fields that actually changed.
    """

    def get(self, request: HttpRequest, pk: UUID) -> HttpResponse:
        """Render the edit form preloaded with the list's current values."""
        price_list = get_object_or_404(_detail_queryset(), pk=pk)
        return self._render(
            request,
            price_list,
            PriceListForm(initial=_price_list_form_initial(price_list)),
        )

    def post(self, request: HttpRequest, pk: UUID) -> HttpResponse:
        """Persist the edit through ``update_pricelist``, or re-render inline."""
        price_list = get_object_or_404(_detail_queryset(), pk=pk)
        form = PriceListForm(request.POST)
        if not form.is_valid():
            return self._render(request, price_list, form)
        cleaned = form.cleaned_data
        try:
            price_list = update_pricelist(
                price_list,
                name=cleaned["name"],
                code=cleaned["code"],
                actor=cast(User, request.user),
            )
        except PriceListNameRequiredError as exc:
            form.add_error("name", str(exc))
        else:
            messages.success(request, "Lista de precios actualizada correctamente.")
            return redirect("pricing:detail", pk=price_list.pk)
        # A rejected write rolled back inside the service, so re-read the row to
        # render its committed state: the form keeps the submitted values, and
        # the stored list is the source of truth for the heading and the badges.
        return self._render(request, PriceList.objects.get(pk=pk), form)

    @staticmethod
    def _render(
        request: HttpRequest, price_list: PriceList, form: PriceListForm
    ) -> HttpResponse:
        """Render the update page for GET or a rejected POST."""
        return render(
            request,
            "pricing/price_list_update.html",
            {
                **_shell_context(request, "Editar lista de precios"),
                "form": form,
                "required_name_fields": form.required_name_fields,
                "price_list": price_list,
            },
        )


@dataclass(frozen=True, slots=True)
class PriceGridState:
    """The canonical query-string state of one list's price grid.

    ``q`` (search), ``include_inactive`` and ``page``, with the same
    query-string-driven contract as the list table: a fresh GET with the same
    query string restores the same grid, so the screen holds no server-side
    state. The grid queries the *Product* catalog, not this list's items, so its
    only filter is whether deactivated products are shown.
    """

    q: str = ""
    include_inactive: bool = False
    page: str = "1"

    def query(self, **overrides: str) -> str:
        """Return the URL-encoded query string for this state, with overrides.

        Same rules as the list state: an empty ``q`` and a default ``page`` of
        1 are omitted because a fresh GET restores them, and
        ``include_inactive`` is serialized only when it is on, so the canonical
        URL of the unfiltered grid stays the bare one. Dropping ``page`` on an
        override is what makes a search or filter change reset pagination
        without the caller having to remember to strip it. The toggle is read
        through the same truthy spellings the parser accepts, because a link
        turns it on with a string override.
        """
        data = asdict(self)
        data.update(overrides)
        parts: list[tuple[str, str]] = []
        if data["q"]:
            parts.append(("q", data["q"]))
        if str(data["include_inactive"]).lower() in INCLUDE_INACTIVE_TRUE:
            parts.append(("include_inactive", "1"))
        if data["page"] != "1":
            parts.append(("page", data["page"]))
        return urlencode(parts)

    def url(self, pk: UUID, **overrides: str) -> str:
        """Return the ``pricing:manage_items`` URL of ``pk`` for this state.

        The list is not part of the query state - it is the resource the state
        qualifies - so it is passed in rather than serialized, which keeps the
        state a pure description of the grid's own filters.
        """
        base = reverse("pricing:manage_items", args=[pk])
        query = self.query(**overrides)
        return f"{base}?{query}" if query else base


def _parse_price_grid_state(request: HttpRequest) -> PriceGridState:
    """Build the canonical grid state from a GET query string.

    A non-numeric ``page`` falls back to 1 and any other ``include_inactive``
    value is false, so a junk parameter is never echoed back into the grid's
    own links.
    """
    get = request.GET
    page = get.get("page", "1")
    return PriceGridState(
        q=get.get("q", "").strip(),
        include_inactive=get.get("include_inactive", "").lower()
        in INCLUDE_INACTIVE_TRUE,
        page=page if page.isdigit() else "1",
    )


def _price_grid_queryset(state: PriceGridState) -> QuerySet[Product]:
    """Return the filtered, deterministically ordered Product queryset.

    The grid is a catalog of Products with a price column, so this is a
    ``Product`` query and never a ``PriceListItem`` one: a product without a
    price in this list is exactly the row the Administrator has to fill in.
    Ordering is fixed by name with ``pk`` as a tie-breaker, so pagination stays
    stable and no query parameter can change it - v1 has no column sorting.
    """
    products = Product.objects.all()
    if not state.include_inactive:
        products = products.filter(is_active=True)
    for token in state.q.split():
        products = products.filter(_token_query(token, PRODUCT_SEARCH_FIELDS))
    return products.order_by("name", "pk")


@dataclass(frozen=True, slots=True)
class PriceRow:
    """One Product and the price this list holds for it, if any.

    The single presentation-side shape behind every rendering of a grid row, so
    the page and the POST fragment cannot disagree: a row is a Product (fixed,
    never swapped) plus its item, the value the input shows, and the row-local
    feedback of the submission that produced it. ``error`` and ``price_flash``
    are empty for a plain GET.
    """

    price_list: PriceList
    product: Product
    item: PriceListItem | None
    price_value: str = ""
    error: str = ""
    price_flash: str = ""


def _price_grid_rows(
    price_list: PriceList, products: Iterable[Product]
) -> list[PriceRow]:
    """Return one ``PriceRow`` per product, with this list's items resolved.

    The items of the visible page are fetched in a single query and matched by
    product, so the grid costs one query instead of one per row and the page
    size stays independent of the catalog size.
    """
    product_list = list(products)
    items = {
        item.product_id: item
        for item in PriceListItem.objects.filter(
            price_list=price_list, product__in=product_list
        )
    }
    rows: list[PriceRow] = []
    for product in product_list:
        item = items.get(product.pk)
        rows.append(
            PriceRow(
                price_list=price_list,
                product=product,
                item=item,
                price_value=str(item.price) if item is not None else "",
            )
        )
    return rows


def _current_item(price_list: PriceList, product: Product) -> PriceListItem | None:
    """Return the price this list holds for ``product``, or ``None``.

    The one place the grid asks "does this row have a price?", and it is a
    *technical dispatch* between the two services the grid already delegates to,
    never a business rule: the view only learns which of ``add_pricelist_item``
    and ``update_pricelist_item`` the Administrator's single save gesture maps
    to. Every rule - integer pesos, ``MIN_PRICE``, list and product state,
    uniqueness and the ``PRICE_CHANGED`` audit - belongs to those services (or
    to the unique constraint on ``(price_list, product)``) and is answered by
    them; none of it is decided here.

    The two statements are not one transaction, and nothing here promises an
    upsert or a last-write-wins: a concurrent submit that inserts between the
    read and the call is stopped by the unique constraint and surfaces as
    ``DuplicatePriceListItemError`` in its own row, which is a correct outcome
    rather than a lost one.
    """
    return PriceListItem.objects.filter(price_list=price_list, product=product).first()


@method_decorator(PRICE_LIST_UPDATE_PERMISSION, name="dispatch")
class PriceListManageItemsView(View):
    """Per-row price grid for one PriceList (ticket 05).

    The module's deep screen and its only writer of ``PriceListItem`` rows, so
    it is gated by ``price_lists.update`` on *both* verbs: managing prices is
    the same verb that promotes a list to default, and a POST that only checked
    ``price_lists.view`` would hand every viewer a write.

    A row is a fixed Product holding a single price, never a bulk editor and
    never a way to change which product a row edits. The grid is a ``Product``
    query, so a product without a price here is a row to fill in, not an error,
    and the grid never resolves or explains the default-list fallback - that is
    exclusively ``resolve_price``'s job at sale time.

    ``GET`` renders the page; ``POST`` answers with just the submitted row's
    ``<tr>``, so one row's save or removal never disturbs its neighbours and
    the grid's search, filter and page survive untouched. Every write goes
    through the domain services with the requesting Administrator as actor, so
    each one emits its own ``PRICE_CHANGED`` audit row; a rejected write (a
    fractional or below-minimum price, a concurrent insert) is reported in the
    same row, keeping the submitted value, and never navigates.

    An empty price is a no-op rather than a removal: a row that says "no price
    in this list" must survive an accidental empty submission, so only the
    confirmed removal action deletes anything.
    """

    def get(self, request: HttpRequest, pk: UUID) -> HttpResponse:
        """Render the filtered, paginated price grid in the Application Shell."""
        price_list = get_object_or_404(PriceList, pk=pk)
        state = _parse_price_grid_state(request)
        paginator = Paginator(_price_grid_queryset(state), PRICE_GRID_PAGE_SIZE)
        page_obj = paginator.get_page(state.page)
        grid_url = partial(state.url, price_list.pk)
        context = {
            **_shell_context(request, "Gestionar precios"),
            "price_list": price_list,
            "q": state.q,
            "include_inactive": state.include_inactive,
            "rows": _price_grid_rows(price_list, list(page_obj.object_list)),
            "page_obj": page_obj,
            "page_links": _pagination_links(paginator, page_obj.number, grid_url),
            "previous_url": (
                grid_url(page=str(page_obj.previous_page_number()))
                if page_obj.has_previous()
                else ""
            ),
            "next_url": (
                grid_url(page=str(page_obj.next_page_number()))
                if page_obj.has_next()
                else ""
            ),
            "clear_url": reverse("pricing:manage_items", args=[price_list.pk]),
            "min_price": MIN_PRICE,
            "catalog_empty": not Product.objects.exists(),
            # "Limpiar filtros" cannot reveal a product that the toggle hides, so
            # an empty grid also offers the toggle itself as the way to widen it.
            "with_inactive_url": (
                "" if state.include_inactive else grid_url(include_inactive="1")
            ),
        }
        return render(request, "pricing/price_list_manage_items.html", context)

    def post(self, request: HttpRequest, pk: UUID) -> HttpResponse:
        """Apply one row submission and answer with that row alone."""
        price_list = get_object_or_404(PriceList, pk=pk)
        action = request.POST.get("action", PRICE_ITEM_SAVE_ACTION)
        if action not in PRICE_ITEM_ACTIONS:
            return HttpResponseBadRequest(INVALID_ACTION_RESPONSE)
        form = PriceListItemForm(request.POST)
        if not form.is_valid():
            return HttpResponseBadRequest(INVALID_ROW_RESPONSE)
        product = get_object_or_404(Product, pk=form.cleaned_data["product_id"])
        if action == PRICE_ITEM_REMOVE_ACTION:
            return self._remove(request, price_list, product)
        return self._save(request, price_list, product, form)

    def _save(
        self,
        request: HttpRequest,
        price_list: PriceList,
        product: Product,
        form: PriceListItemForm,
    ) -> HttpResponse:
        """Create or update the product's price in this list, then re-render it.

        Which of the two services runs is decided by what the row held, so the
        Administrator never chooses the operation: a row without a price creates
        one and a row with a price updates it, and both keep the same URL, the
        same form and the same audit action. That branch is technical dispatch
        between the two services, not a rule (see ``_current_item``); an empty
        submission returns the row untouched - it is the only thing standing
        between a stray keystroke and a deleted price.
        """
        price = cast(str, form.cleaned_data["price"])
        if not price:
            return self._row_response(request, price_list, product)
        item = _current_item(price_list, product)
        actor = cast(User, request.user)
        try:
            if item is None:
                add_pricelist_item(price_list, product, price, actor=actor)
            else:
                update_pricelist_item(item, product=product, price=price, actor=actor)
        except SnackSalesError as exc:
            # A rejected write rolled back inside the service, so the row is
            # re-read from the committed state while the input keeps what was
            # typed: the Administrator corrects one number instead of retyping
            # the whole row.
            return self._row_response(
                request, price_list, product, price_value=price, error=str(exc)
            )
        return self._row_response(
            request, price_list, product, price_flash=PRICE_SAVED_FLASH
        )

    def _remove(
        self, request: HttpRequest, price_list: PriceList, product: Product
    ) -> HttpResponse:
        """Remove the product's price from this list, then re-render the row.

        Idempotent: a removal for a product that has no price here changes
        nothing and audits nothing, mirroring the module's other state changes
        instead of reporting a failure for a state the grid already shows.
        """
        item = _current_item(price_list, product)
        if item is None:
            return self._row_response(request, price_list, product)
        remove_pricelist_item(item, actor=cast(User, request.user))
        return self._row_response(
            request, price_list, product, price_flash=PRICE_REMOVED_FLASH
        )

    def _row_response(
        self,
        request: HttpRequest,
        price_list: PriceList,
        product: Product,
        *,
        price_value: str | None = None,
        error: str = "",
        price_flash: str = "",
    ) -> HttpResponse:
        """Render one grid row from its committed state plus row-local feedback.

        ``price_value`` is only given to keep a rejected submission on screen;
        every other path derives the input's value from the stored item, so the
        row can never show a price the database does not hold.
        """
        item = _current_item(price_list, product)
        if price_value is None:
            price_value = str(item.price) if item is not None else ""
        row = PriceRow(
            price_list=price_list,
            product=product,
            item=item,
            price_value=price_value,
            error=error,
            price_flash=price_flash,
        )
        return render(request, "pricing/_price_list_item_row.html", {"row": row})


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
