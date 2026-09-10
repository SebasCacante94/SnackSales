"""Views for the customers domain.

Presentation layer for customer-facing screens. In the MVP, most customer
management is handled through Django Admin - this module is reserved for
any custom views needed beyond the admin interface, such as the Vendor
``Cartera de clientes`` read-only list.
"""

from __future__ import annotations

from typing import cast

from django.contrib.auth.decorators import login_required
from django.db.models import Q, QuerySet
from django.http import HttpRequest, HttpResponse
from django.shortcuts import render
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

CLIENT_LIST_PERMISSION: list[ViewDecorator] = [
    login_required(login_url="accounts:login"),
    require_catalog_permission("customers.view"),
]


@method_decorator(CLIENT_LIST_PERMISSION, name="dispatch")
class ClientListView(View):
    """Vendor read-only list of active Clients.

    A lightweight reference ("cartera") any User with ``customers.view`` can
    open: searchable by business name, owner name, or code. When the User
    also effectively holds ``sales.create``, each row offers a quick-sale
    link; the actual sale is still driven by the existing ``sales:select_client``
    endpoint so the sale flow's business rules are never reimplemented here
    (BR-002: only active Clients may receive sales).
    """

    def get(self, request: HttpRequest) -> HttpResponse:
        """Render the searchable, active-only client list."""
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
                "can_create_sale": has_permission(user, "sales.create"),
                "sidebar_nav": sidebar_groups_for(user),
                "active_nav": "customers:list",
                "page_title": "Cartera de clientes",
            },
        )


def _filter_clients(clients: QuerySet[Client], query: str) -> QuerySet[Client]:
    """Return Clients matching every whitespace-separated token in ``query``.

    Each token must appear in at least one of the searchable fields
    (business name, owner's first/second name and first/second last name,
    or code) and tokens combine with AND, so ``"Juan Carlos"`` finds the
    owner ``Juan Carlos Pérez`` as well as a client whose business name
    contains ``"Juan"`` and whose owner last name is ``Carlos``. Whole
    tokens, not a single substring, are matched against each field - the
    same token granularity Django Admin uses for ``search_fields``.
    """
    for token in query.split():
        clients = clients.filter(
            Q(business_name__icontains=token)
            | Q(first_name__icontains=token)
            | Q(second_name__icontains=token)
            | Q(first_last_name__icontains=token)
            | Q(second_last_name__icontains=token)
            | Q(code__icontains=token)
        )
    return clients
