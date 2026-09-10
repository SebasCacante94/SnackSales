"""Views for the products domain.

Presentation layer for product-facing screens. In the MVP, most product
management is handled through Django Admin - this module is reserved for
any custom views needed beyond the admin interface, such as the Vendor
read-only product catalog.
"""

from __future__ import annotations

from typing import cast

from django.contrib.auth.decorators import login_required
from django.http import HttpRequest, HttpResponse
from django.shortcuts import render
from django.utils.decorators import method_decorator
from django.views import View

from apps.accounts.models import User
from apps.accounts.navigation import sidebar_groups_for
from apps.accounts.permissions import ViewDecorator, require_catalog_permission
from apps.products.models import Product

PRODUCT_CATALOG_PERMISSION: list[ViewDecorator] = [
    login_required(login_url="accounts:login"),
    require_catalog_permission("products.view"),
]


@method_decorator(PRODUCT_CATALOG_PERMISSION, name="dispatch")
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
