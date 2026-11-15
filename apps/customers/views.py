"""Views for the customers domain.

Presentation layer for customer-facing screens. Two surfaces exist (ADR
0007): the Vendor ``Cartera de clientes`` read-only list and the
Administrator ``Gestión de clientes`` module inside the Application Shell.
The Administrator list, its read-only detail screen, the creation form, the
editing form, and the ``customers:toggle_status`` endpoint driven by the
shared client status modal live here.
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
from django.db import transaction
from django.db.models import Q, QuerySet
from django.http import (
    HttpRequest,
    HttpResponse,
    HttpResponseBadRequest,
    HttpResponseNotAllowed,
)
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
from apps.customers.exceptions import (
    ClientNameRequiredError,
    DefaultPriceListNotFoundError,
    InactivePriceListError,
    InvalidLocationError,
    InvalidNitError,
    InvalidPhoneError,
)
from apps.customers.forms import ClientCreateForm, ClientUpdateForm
from apps.customers.models import Client
from apps.customers.services import (
    activate_client,
    assign_client_pricelist,
    create_client,
    deactivate_client,
    get_default_pricelist,
    update_client,
)
from apps.customers.territories import MUNICIPALITIES_BY_DEPARTMENT
from apps.pricing.models import PriceList

CLIENT_LIST_PERMISSION: list[ViewDecorator] = [
    login_required(login_url="accounts:login"),
    require_catalog_permission("customers.view"),
]

CLIENT_CREATE_PERMISSION: list[ViewDecorator] = [
    login_required(login_url="accounts:login"),
    require_catalog_permission("customers.create"),
]

CLIENT_UPDATE_PERMISSION: list[ViewDecorator] = [
    login_required(login_url="accounts:login"),
    require_catalog_permission("customers.update"),
]

DEFAULT_STATUS = "activos"
DEFAULT_SORT = "cliente"
DEFAULT_DIRECTION = "asc"
ADMIN_CLIENT_LIST_PAGE_SIZE = 25

# (value, Spanish label) for the status filter select; "activos" is default.
ADMIN_STATUS_CHOICES: tuple[tuple[str, str], ...] = (
    ("activos", "Activos"),
    ("inactivos", "Inactivos"),
    ("todos", "Todos"),
)

# sort query-string key -> UI label, in display order.
ADMIN_SORT_COLUMNS: dict[str, str] = {
    "cliente": "Cliente",
    "codigo": "Código",
    "nit": "NIT",
    "municipio": "Municipio",
    "lista_precios": "Lista de precios",
    "estado": "Estado",
}

# sort key -> model field path used by ``order_by``.
ADMIN_SORT_FIELDS: dict[str, str] = {
    "cliente": "business_name",
    "codigo": "code",
    "nit": "nit",
    "municipio": "municipality",
    "lista_precios": "price_list__name",
    "estado": "is_active",
}


def _shell_context(
    request: HttpRequest,
    active_nav: str,
    page_title: str,
) -> dict[str, Any]:
    """Build the Application Shell context shared by the customer views."""
    user = cast(User, request.user)
    return {
        "sidebar_nav": sidebar_groups_for(user),
        "active_nav": active_nav,
        "page_title": page_title,
    }


@dataclass(frozen=True, slots=True)
class AdminClientListState:
    """The canonical query-string state of the Administrator client list.

    Every list interaction preserves this state: ``q`` (search), ``status``
    and ``price_list`` (filters), ``sort`` + ``direction``, and ``page``.
    It is the single source of truth for the list - a fresh GET with the
    same query string restores the same list (spec-mvp, list contract).
    """

    q: str = ""
    status: str = DEFAULT_STATUS
    price_list: UUID | None = None
    sort: str = DEFAULT_SORT
    direction: str = DEFAULT_DIRECTION
    page: str = "1"

    def query(self, **overrides: str) -> str:
        """Return the URL-encoded query string for this state, with overrides.

        ``status``, ``sort`` and ``direction`` are always serialized so the
        URL is self-describing and carries the full list state, as the list
        contract requires (spec-mvp, US 29); empty ``q``/``price_list`` and a
        default ``page`` of 1 are omitted because a fresh GET restores them
        anyway. Around a hypothetical page-3 search, dropping ``page`` on an
        override is what makes search/filter/sort changes reset pagination
        without the caller having to remember to strip it. "Limpiar filtros"
        is the one explicit reset: it links to the bare ``customers:admin_list``
        URL.
        """
        data = asdict(self)
        data.update(overrides)
        parts: list[tuple[str, str]] = []
        if data["q"]:
            parts.append(("q", data["q"]))
        parts.append(("status", data["status"]))
        if data["price_list"]:
            parts.append(("price_list", str(data["price_list"])))
        parts.append(("sort", data["sort"]))
        parts.append(("direction", data["direction"]))
        if data["page"] != "1":
            parts.append(("page", data["page"]))
        return urlencode(parts)

    def url(self, **overrides: str) -> str:
        """Return the absolute ``customers:admin_list`` URL for this state."""
        query = self.query(**overrides)
        return (
            f"{reverse('customers:admin_list')}?{query}"
            if query
            else reverse("customers:admin_list")
        )


# Token-AND search field sets. Both client lists share the base set. The
# Vendor cartera adds the route's location fields so the "zona" placeholder is
# honest; the Administrator list adds ``nit`` instead (ADR 0007). Neither list
# searches the other surface's extra fields by accident.
CLIENT_SEARCH_FIELDS: tuple[str, ...] = (
    "business_name",
    "first_name",
    "second_name",
    "first_last_name",
    "second_last_name",
    "code",
)
CARTERA_SEARCH_FIELDS: tuple[str, ...] = (
    *CLIENT_SEARCH_FIELDS,
    "address",
    "municipality",
    "department",
)
ADMIN_CLIENT_SEARCH_FIELDS: tuple[str, ...] = (*CLIENT_SEARCH_FIELDS, "nit")


def _client_token_query(token: str, fields: tuple[str, ...]) -> Q:
    """Return the combined ``icontains`` OR for one token across ``fields``."""
    return reduce(or_, (Q(**{f"{field}__icontains": token}) for field in fields))


def _admin_filter_clients(clients: QuerySet[Client], query: str) -> QuerySet[Client]:
    """Return Clients matching every whitespace-separated token in ``query``.

    Token AND over ``ADMIN_CLIENT_SEARCH_FIELDS`` (the base set plus ``nit``;
    the Vendor cartera instead adds the location fields, so neither surface
    searches the other's extra fields), with case-insensitive substring
    matching (``icontains``). No accent normalization, no fuzzy matching - the
    searchable field set and granularity are the contract in
    ``docs/spec-mvp.md`` (list contract) and ADR 0007.
    """
    for token in query.split():
        clients = clients.filter(_client_token_query(token, ADMIN_CLIENT_SEARCH_FIELDS))
    return clients


def _parse_admin_list_state(request: HttpRequest) -> AdminClientListState:
    """Build the canonical list state from a GET query string.

    Unknown ``status``/``sort``/``direction`` values and non-numeric pages
    fall back to their defaults, and a ``price_list`` that is not a valid
    UUID is treated as "Todas" (no filter). Normalizing once here keeps the
    rest of the view free of defensive parsing and stops a junk parameter
    from being echoed back into the list's own links.
    """
    get = request.GET
    status = get.get("status", DEFAULT_STATUS)
    if status not in dict(ADMIN_STATUS_CHOICES):
        status = DEFAULT_STATUS
    sort = get.get("sort", DEFAULT_SORT)
    if sort not in ADMIN_SORT_FIELDS:
        sort = DEFAULT_SORT
    direction = get.get("direction", DEFAULT_DIRECTION)
    if direction not in ("asc", "desc"):
        direction = DEFAULT_DIRECTION
    page = get.get("page", "1")
    price_list: UUID | None = None
    raw_price_list = get.get("price_list", "")
    if raw_price_list:
        try:
            price_list = UUID(raw_price_list)
        except ValueError:
            price_list = None
    return AdminClientListState(
        q=get.get("q", "").strip(),
        status=status,
        price_list=price_list,
        sort=sort,
        direction=direction,
        page=page if page.isdigit() else "1",
    )


def _admin_list_queryset(state: AdminClientListState) -> QuerySet[Client]:
    """Return the filtered, deterministically ordered Client queryset.

    Applies the status and price-list filters, the token-AND search, and the
    whitelisted sort. Ordering always appends ``pk`` as a tie-breaker so
    pagination stays stable when the sort column has duplicate values.
    """
    clients = Client.objects.select_related("price_list")
    if state.status == "activos":
        clients = clients.filter(is_active=True)
    elif state.status == "inactivos":
        clients = clients.filter(is_active=False)
    if state.price_list:
        clients = clients.filter(price_list_id=state.price_list)
    if state.q:
        clients = _admin_filter_clients(clients, state.q)
    field = ADMIN_SORT_FIELDS[state.sort]
    if state.direction == "desc":
        field = f"-{field}"
    return clients.order_by(field, "pk")


def _sort_columns(state: AdminClientListState) -> list[dict[str, Any]]:
    """Return the sortable header metadata for the list template.

    Each column carries its label, the URL to sort by it (flipping the
    direction when it is already active, ascending otherwise), and its
    ``aria-sort`` value. Only the active column exposes an ``aria-sort``, so
    the header row never claims an order it is not in.
    """
    columns: list[dict[str, Any]] = []
    for key, label in ADMIN_SORT_COLUMNS.items():
        is_active = key == state.sort
        if is_active:
            aria_sort = "ascending" if state.direction == "asc" else "descending"
            next_direction = "desc" if state.direction == "asc" else "asc"
        else:
            aria_sort = ""
            next_direction = "asc"
        columns.append(
            {
                "key": key,
                "label": label,
                "href": state.url(sort=key, direction=next_direction, page="1"),
                "aria_sort": aria_sort,
            }
        )
    return columns


@method_decorator(CLIENT_LIST_PERMISSION, name="dispatch")
class AdminClientListView(View):
    """Administrator "Gestión de clientes" list in the Application Shell.

    Fully query-string driven (``q``, ``status``, ``price_list``, ``sort``,
    ``direction``, ``page``): a fresh GET restores the same list, so the view
    holds no server-side state. Reading requires ``customers.view``; the
    create and status-toggle affordances are additionally gated by
    ``customers.create`` and ``customers.deactivate``. The Vendor cartera
    (``customers:list``) is a separate, untouched surface.
    """

    def get(self, request: HttpRequest) -> HttpResponse:
        """Render the filtered, sorted, paginated administrator list."""
        user = cast(User, request.user)
        state = _parse_admin_list_state(request)
        paginator = Paginator(_admin_list_queryset(state), ADMIN_CLIENT_LIST_PAGE_SIZE)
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
            **_shell_context(request, "customers:admin_list", "Gestión de clientes"),
            "q": state.q,
            "status": state.status,
            "price_list": str(state.price_list) if state.price_list else "",
            "sort": state.sort,
            "direction": state.direction,
            "clients": page_obj.object_list,
            "page_obj": page_obj,
            "status_choices": ADMIN_STATUS_CHOICES,
            "price_lists": PriceList.objects.order_by("name"),
            "sort_columns": _sort_columns(state),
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
            "clear_url": reverse("customers:admin_list"),
            "total_count": paginator.count,
            "catalog_empty": not Client.objects.exists(),
            "can_create": has_permission(user, "customers.create"),
            "can_toggle": has_permission(user, "customers.deactivate"),
        }
        return render(request, "customers/admin_client_list.html", context)


@method_decorator(CLIENT_LIST_PERMISSION, name="dispatch")
class AdminClientDetailView(View):
    """Read-only detail screen for a single Client.

    Renders the complete Client record inside the Application Shell with the
    CLIENTES sidebar item highlighted (``active_nav = "customers:admin_list"``).
    Reading requires ``customers.view``; the "Editar" and status-toggle
    affordances are additionally gated by ``customers.update`` and
    ``customers.deactivate`` (their destinations arrive in their own tickets -
    this view implements neither editing nor state changes). Because
    deactivation is a soft delete and history must stay consultable, an
    inactive Client still renders (200); only an unknown UUID 404s.
    """

    def get(self, request: HttpRequest, pk: UUID) -> HttpResponse:
        """Render the detail page for ``pk``."""
        user = cast(User, request.user)
        client = get_object_or_404(
            Client.objects.select_related("price_list"),
            pk=pk,
        )
        return render(
            request,
            "customers/client_detail.html",
            {
                **_shell_context(request, "customers:admin_list", "Detalle de cliente"),
                "client": client,
                "can_edit": has_permission(user, "customers.update"),
                "can_toggle": has_permission(user, "customers.deactivate"),
            },
        )


CLIENT_TOGGLE_PERMISSION: list[ViewDecorator] = [
    login_required(login_url="accounts:login"),
    require_catalog_permission("customers.deactivate"),
]

VALID_TOGGLE_ACTIONS = frozenset({"activate", "deactivate"})
VALID_TOGGLE_SCOPES = frozenset({"list", "detail"})


@method_decorator(CLIENT_TOGGLE_PERMISSION, name="dispatch")
class ClientStatusToggleView(View):
    """POST-only soft deactivate/reactivate endpoint for Clients.

    The status toggle (ticket 05) drives the idempotent
    ``deactivate_client``/``activate_client`` services - the backend is the
    barrier, the shared Alpine modal in the list/detail pages is only a
    confirmation affordance. ``action=deactivate|activate`` selects the
    direction and ``scope=list|detail`` selects the fragment swapped back:
    ``list`` returns a fresh ``<tr>`` for the row, ``detail`` returns the
    Client's status area (badge + toggle + a flash describing what happened,
    including an explicit "no changes" message for a no-op). Both directions
    are gated by ``customers.deactivate``.

    Resolution order is deliberate: the Client is fetched first, so an
    unknown UUID is a 404 regardless of ``action``/``scope`` (no "400 for a
    UUID that does not exist"); the action/scope validation comes after.
    Real transitions are audited atomically inside the service; repeated
    same-state posts are write-free no-ops emitting no CLIENT_DEACTIVATED /
    CLIENT_ACTIVATED row. Responses are bare fragments - never the
    Application Shell - because this is an intra-page swap (the list keeps
    ``active_nav = customers:admin_list``). Any other HTTP method is 405.
    """

    def get(self, request: HttpRequest, pk: UUID) -> HttpResponse:
        """Reject non-POST methods with HTTP 405."""
        del request, pk
        return HttpResponseNotAllowed(["POST"])

    def post(self, request: HttpRequest, pk: UUID) -> HttpResponse:
        """Toggle the Client's active state and return an HTMX fragment."""
        client = get_object_or_404(
            Client.objects.select_related("price_list"),
            pk=pk,
        )
        action = request.POST.get("action", "")
        scope = request.POST.get("scope", "")
        if action not in VALID_TOGGLE_ACTIONS:
            return HttpResponseBadRequest("Acción no válida.")
        if scope not in VALID_TOGGLE_SCOPES:
            return HttpResponseBadRequest("Alcance no válido.")

        was_active = client.is_active
        user = cast(User, request.user)
        if action == "deactivate":
            client = deactivate_client(client, actor=user)
        else:
            client = activate_client(client, actor=user)

        status_flash = ""
        if scope == "detail":
            if was_active and not client.is_active:
                status_flash = "Cliente desactivado."
            elif not was_active and client.is_active:
                status_flash = "Cliente reactivado."
            elif not client.is_active:
                status_flash = "El cliente ya se encontraba inactivo, no hay cambios."
            else:
                status_flash = "El cliente ya se encontraba activo, no hay cambios."

        template_name = (
            "customers/_admin_client_row.html"
            if scope == "list"
            else "customers/_client_detail_status.html"
        )
        return render(
            request,
            template_name,
            {
                "client": client,
                "can_toggle": True,
                "status_flash": status_flash,
            },
        )


# The Client display fields the create/update forms expose, in the same order
# the form declares them. These names also match the Client model attributes,
# so ``_client_form_initial`` can mirror a Client's current values into the
# form for editing.
_CLIENT_FORM_FIELDS: tuple[str, ...] = (
    "business_name",
    "first_name",
    "second_name",
    "first_last_name",
    "second_last_name",
    "code",
    "phone",
    "address",
    "municipality",
    "department",
    "contact_info",
    "nit",
    "price_list",
)


def _client_form_initial(client: Client) -> dict[str, Any]:
    """Return form initial data carrying ``client``'s current values.

    The edit form must load the Client's existing values on GET, including
    the assigned PriceList (ticket 04). Every form field name is a direct
    model attribute, so mirroring ``client`` into the form is a single
    mapping - there is no business logic here, only preloading.
    """
    return {field: getattr(client, field) for field in _CLIENT_FORM_FIELDS}


def _territory_context() -> dict[str, Any]:
    """Return the template context the cascading location inputs need.

    The in-memory DIVIPOLA catalog is passed whole, as a
    ``{department: [municipalities]}`` mapping, and the template serializes it
    into the page with ``json_script`` for the Department -> Municipality
    cascade. Handing the mapping over is deliberately a plain read: deciding
    *whether* a pair is valid stays in ``_resolved_location``, and the browser
    only ever uses this data to narrow a list of suggestions.
    """
    return {"municipalities_by_department": MUNICIPALITIES_BY_DEPARTMENT}


def _attach_name_errors(form: ClientCreateForm, _: ClientNameRequiredError) -> None:
    """Route the service's name error onto the name fields that are blank.

    ``create_client``/``update_client`` raise one ``ClientNameRequiredError``
    for any empty required name; attaching it to the specific blank field
    makes the message show up right where the Administrator must fix it. The
    form reports which of its fields are blank; the rule itself lives in the
    service.
    """
    messages = {
        "business_name": "El nombre comercial es obligatorio.",
        "first_name": "El primer nombre es obligatorio.",
        "first_last_name": "El primer apellido es obligatorio.",
    }
    for field in form.blank_name_fields():
        form.add_error(field, messages[field])


@method_decorator(CLIENT_UPDATE_PERMISSION, name="dispatch")
class AdminClientUpdateView(View):
    """Administrator "Editar cliente" screen.

    Renders the Client editing form inside the Application Shell with the
    CLIENTES sidebar item highlighted (``active_nav = "customers:admin_list"``).
    Editing requires ``customers.update`` (the backend is the barrier, the
    "Editar" button in the detail page is only a convenience affordance) -
    but never a new codename: ``customers.change`` does not exist.

    Both active and inactive Clients can be edited; ``is_active`` is not a
    form field, so a soft-deactivated Client's state is untouched by this
    screen (state changes belong to the status toggle, ticket 05, and a
    tampered POST with an ``is_active`` parameter is simply ignored).

    Display fields persist through ``update_client``, which records one
    granular CLIENT_UPDATED row per field that actually changed. When the
    submitted PriceList differs from the Client's current one, the
    reassignment goes through ``assign_client_pricelist`` in the **same**
    transaction: both calls run inside one outer ``transaction.atomic()``, so
    if ``assign_client_pricelist`` raises ``InactivePriceListError`` (inactive
    target) nothing from the same POST is persisted - the name changes are not
    committed either. Domain rejections (``ClientNameRequiredError``,
    ``InactivePriceListError``) re-render the same page preserving every
    submitted value with the error attached inline, never a bare error string
    or a 500. Success is a POST -> redirect -> GET to the Client detail page
    with a confirmation message.
    """

    def get(self, request: HttpRequest, pk: UUID) -> HttpResponse:
        """Render the edit form preloaded with the Client's current values."""
        client = get_object_or_404(
            Client.objects.select_related("price_list"),
            pk=pk,
        )
        return self._render(
            request, client, ClientUpdateForm(initial=_client_form_initial(client))
        )

    def post(self, request: HttpRequest, pk: UUID) -> HttpResponse:
        """Persist the edit, or re-render with inline domain errors."""
        client = get_object_or_404(
            Client.objects.select_related("price_list"),
            pk=pk,
        )
        form = ClientUpdateForm(request.POST)
        if not form.is_valid():
            return self._render(request, client, form)
        cleaned = form.cleaned_data
        target_pricelist = cleaned["price_list"]
        try:
            with transaction.atomic():
                client = update_client(
                    client,
                    business_name=cleaned["business_name"],
                    first_name=cleaned["first_name"],
                    second_name=cleaned["second_name"],
                    first_last_name=cleaned["first_last_name"],
                    second_last_name=cleaned["second_last_name"],
                    code=cleaned["code"],
                    phone=cleaned["phone"],
                    address=cleaned["address"],
                    municipality=cleaned["municipality"],
                    department=cleaned["department"],
                    contact_info=cleaned["contact_info"],
                    nit=cleaned["nit"],
                    actor=cast(User, request.user),
                )
                if client.price_list != target_pricelist:
                    client = assign_client_pricelist(
                        client,
                        target_pricelist,
                        actor=cast(User, request.user),
                    )
        except ClientNameRequiredError as exc:
            _attach_name_errors(form, exc)
        except InactivePriceListError as exc:
            form.add_error("price_list", str(exc))
        except InvalidNitError as exc:
            form.add_error("nit", str(exc))
        except InvalidPhoneError as exc:
            form.add_error("phone", str(exc))
        except InvalidLocationError as exc:
            form.add_error(exc.field, str(exc))
        else:
            messages.success(request, "Cliente actualizado correctamente.")
            return redirect("customers:detail", pk=client.pk)
        # A rejected write rolled back the transaction above, so re-read the
        # Client to render its committed state (the form keeps the submitted
        # values, and the DB is the source of truth for the heading).
        client = Client.objects.select_related("price_list").get(pk=pk)
        return self._render(request, client, form)

    @staticmethod
    def _render(
        request: HttpRequest, client: Client, form: ClientUpdateForm
    ) -> HttpResponse:
        """Render the update page for GET or a rejected POST."""
        return render(
            request,
            "customers/client_update.html",
            {
                **_shell_context(request, "customers:admin_list", "Editar cliente"),
                "client": client,
                "form": form,
                # The form is the single presentation-side record of which
                # fields the domain requires; validation lives in the service.
                "required_name_fields": form.required_name_fields,
                **_territory_context(),
            },
        )


@method_decorator(CLIENT_CREATE_PERMISSION, name="dispatch")
class AdminClientCreateView(View):
    """Administrator "Nuevo cliente" creation screen.

    Renders the Client creation form inside the Application Shell with the
    CLIENTES sidebar item highlighted (``active_nav = "customers:admin_list"``).
    Creating requires ``customers.create`` (no ``customers.add`` is ever
    consulted - the backend is the barrier, the "Crear cliente" button in the
    list is only a convenience affordance).

    The default PriceList is preselected through ``get_default_pricelist`` -
    the domain's single accessor - so the resolution logic is never
    duplicated in the view. The persisted write, the name validation, and
    the CLIENT_CREATED audit row all happen inside ``create_client``. Domain
    rejection (``ClientNameRequiredError``, ``DefaultPriceListNotFoundError``)
    re-renders the same page with the service's message attached inline to
    the relevant field, never a bare error string or a 500. Successful
    creation is a POST -> redirect -> GET: the confirmation message survives
    on the Client detail page.
    """

    def get(self, request: HttpRequest) -> HttpResponse:
        """Render the create form with the default PriceList preselected."""
        form = ClientCreateForm()
        default_pricelist_error = ""
        default = get_default_pricelist()
        if default is None:
            default_pricelist_error = str(DefaultPriceListNotFoundError())
        else:
            form.initial["price_list"] = default
        return self._render(
            request,
            form,
            default_pricelist_error=default_pricelist_error,
        )

    def post(self, request: HttpRequest) -> HttpResponse:
        """Persist through ``create_client``, or re-render with inline errors."""
        form = ClientCreateForm(request.POST)
        if not form.is_valid():
            return self._render(request, form)
        cleaned = form.cleaned_data
        try:
            client = create_client(
                business_name=cleaned["business_name"],
                first_name=cleaned["first_name"],
                second_name=cleaned["second_name"],
                first_last_name=cleaned["first_last_name"],
                second_last_name=cleaned["second_last_name"],
                code=cleaned["code"],
                phone=cleaned["phone"],
                address=cleaned["address"],
                municipality=cleaned["municipality"],
                department=cleaned["department"],
                contact_info=cleaned["contact_info"],
                nit=cleaned["nit"],
                price_list=cleaned["price_list"],
                actor=cast(User, request.user),
            )
        except ClientNameRequiredError as exc:
            _attach_name_errors(form, exc)
        except DefaultPriceListNotFoundError as exc:
            form.add_error("price_list", str(exc))
        except InvalidNitError as exc:
            form.add_error("nit", str(exc))
        except InvalidPhoneError as exc:
            form.add_error("phone", str(exc))
        except InvalidLocationError as exc:
            form.add_error(exc.field, str(exc))
        else:
            messages.success(request, "Cliente creado correctamente.")
            return redirect("customers:detail", pk=client.pk)
        return self._render(request, form)

    def _render(
        self,
        request: HttpRequest,
        form: ClientCreateForm,
        *,
        default_pricelist_error: str = "",
    ) -> HttpResponse:
        """Render the create page for GET or a rejected POST.

        ``default_pricelist_error`` carries the ``DefaultPriceListNotFoundError``
        message when no default list exists (GET). It is separate from
        ``form.non_field_errors`` because that is only populated by the POST
        bind path, and this view never calls ``add_error`` on an unbound form.
        """
        return render(
            request,
            "customers/client_create.html",
            {
                **_shell_context(request, "customers:admin_list", "Crear cliente"),
                "form": form,
                # The form is the single presentation-side record of which
                # fields the domain requires; validation lives in the service.
                "required_name_fields": form.required_name_fields,
                "default_pricelist_error": default_pricelist_error,
                **_territory_context(),
            },
        )


@method_decorator(CLIENT_LIST_PERMISSION, name="dispatch")
class ClientListView(View):
    """Vendor read-only directory of active Clients.

    A lightweight reference ("cartera") any User with ``customers.view`` can
    open: searchable by business name, owner name, or code. It is deliberately
    a directory, not a second sale entry point: Nueva venta is the one
    transactional flow, so the card offers a ``tel:`` action when a phone
    exists and never a quick-sale link (BUG-060 / UIX-060). Starting a Sale
    from here used to post into the sale flow's partial endpoint under the
    shell's boosted navigation, which swapped an empty page.
    """

    def get(self, request: HttpRequest) -> HttpResponse:
        """Render the searchable, active-only client directory."""
        user = cast(User, request.user)
        query = request.GET.get("q", "").strip()
        clients = Client.objects.filter(is_active=True)
        if query:
            clients = _filter_clients(clients, query)
        return render(
            request,
            "customers/client_list.html",
            {
                "clients": clients,
                "query": query,
                "sidebar_nav": sidebar_groups_for(user),
                "active_nav": "customers:list",
                "page_title": "Cartera de clientes",
            },
        )


def _filter_clients(clients: QuerySet[Client], query: str) -> QuerySet[Client]:
    """Return Clients matching every whitespace-separated token in ``query``.

    Each token must appear in at least one of the cartera's searchable fields
    (business name, owner's first/second name and first/second last name,
    code, address, municipality or department) and tokens combine with AND, so
    ``"Juan Carlos"`` finds the owner ``Juan Carlos Pérez`` as well as a client
    whose business name contains ``"Juan"`` and whose owner last name is
    ``Carlos``. Whole tokens, not a single substring, are matched against each
    field - the same token granularity Django Admin uses for
    ``search_fields``. The location fields make the "zona" placeholder honest
    (UIX-062); ``nit`` stays out of the Vendor cartera by ADR 0007.
    """
    for token in query.split():
        clients = clients.filter(_client_token_query(token, CARTERA_SEARCH_FIELDS))
    return clients
