"""Views for the pricing domain.

Presentation layer for the Administrator ``Gestión de listas de precios``
module inside the Application Shell (ADR 0009), the third surface to leave
Django Admin after Clients (ADR 0007) and Products (ADR 0008). The domain
itself is untouched: price resolution, the list lifecycle, the default-list
invariants and the 5-active quota all stay in ``services.py``, and these
views only read and render around them.

The ``Gestión de listas de precios`` table (ticket 02), the read-only detail
screen (ticket 03) and the create/edit forms (ticket 04) are the module's real
screens so far; the price grid still renders the shared ``pricing/stub.html``
placeholder and the two POST endpoints answer 501 until their own ticket (06).
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from functools import reduce
from operator import or_
from typing import Any, cast
from urllib.parse import urlencode
from uuid import UUID

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.db.models import Count, Q, QuerySet
from django.http import HttpRequest, HttpResponse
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
from apps.pricing.forms import PriceListForm
from apps.pricing.models import MAX_ACTIVE_PRICELISTS, PriceList
from apps.pricing.services import create_pricelist, update_pricelist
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
