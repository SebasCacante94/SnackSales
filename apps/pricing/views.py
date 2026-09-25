"""Views for the pricing domain.

Presentation layer for the Administrator ``Gestión de listas de precios``
module inside the Application Shell (ADR 0009), the third surface to leave
Django Admin after Clients (ADR 0007) and Products (ADR 0008). The domain
itself is untouched: price resolution, the list lifecycle, the default-list
invariants and the 5-active quota all stay in ``services.py``, and these
views only read and render around them.

This module is currently the module's **skeleton** (ticket 01): the route
names, paths, catalog gates, ``active_nav`` and shell placement every later
ticket inherits. Each screen renders the shared ``pricing/stub.html``
placeholder and the two POST endpoints answer 501 until their own ticket
(06), so no business rule is decided here and no service is called.
"""

from __future__ import annotations

from typing import Any, cast
from uuid import UUID

from django.contrib.auth.decorators import login_required
from django.http import HttpRequest, HttpResponse
from django.shortcuts import render
from django.utils.decorators import method_decorator
from django.views import View

from apps.accounts.models import User
from apps.accounts.navigation import sidebar_groups_for
from apps.accounts.permissions import (
    ViewDecorator,
    require_catalog_permission,
)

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


@method_decorator(PRICE_LIST_VIEW_PERMISSION, name="dispatch")
class PriceListAdminListView(View):
    """Administrator "Gestión de listas de precios" list (ticket 02).

    Placeholder until its own ticket: reads require ``price_lists.view``, and
    the screen is reached from the Administrator sidebar instead of the
    Django Admin changelist (ADR 0009).
    """

    def get(self, request: HttpRequest) -> HttpResponse:
        """Render the list placeholder in the shell."""
        return _render_stub(request, "Gestión de listas de precios")


@method_decorator(PRICE_LIST_VIEW_PERMISSION, name="dispatch")
class PriceListDetailView(View):
    """Read-only PriceList detail screen (ticket 03).

    Placeholder until its own ticket: reading requires ``price_lists.view``,
    and the UUID resolution (including the 404 for an unknown one) is that
    ticket's business, not this skeleton's.
    """

    def get(self, request: HttpRequest, pk: UUID) -> HttpResponse:
        """Render the detail placeholder in the shell."""
        del pk
        return _render_stub(request, "Detalle de lista de precios")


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
