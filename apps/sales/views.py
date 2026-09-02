"""Presentation layer for the sales domain.

Views handle HTTP requests, call services, and render templates or
HTMX fragments. Business rules are delegated to services.py.
"""

from __future__ import annotations

from decimal import Decimal

from django.contrib.auth.decorators import login_required, permission_required
from django.db.models import Count, DecimalField, QuerySet, Sum
from django.http import HttpRequest, HttpResponse
from django.shortcuts import get_object_or_404, render
from django.utils.decorators import method_decorator
from django.views import View

from apps.sales.forms import SalesFilterForm
from apps.sales.models import Sale

sales_view_permission = [
    login_required(login_url="accounts:login"),
    permission_required("sales.view_sale", raise_exception=True),
]


def _apply_filters(queryset: QuerySet[Sale], form: SalesFilterForm) -> QuerySet[Sale]:
    """Apply filter form fields to a Sale queryset.

    Each non-empty form field narrows the queryset. Empty fields are
    treated as "no filter" and leave the queryset unchanged for that
    dimension.
    """
    cleaned = form.cleaned_data
    if cleaned.get("date_from"):
        queryset = queryset.filter(created_at__date__gte=cleaned["date_from"])
    if cleaned.get("date_to"):
        queryset = queryset.filter(created_at__date__lte=cleaned["date_to"])
    if cleaned.get("client"):
        queryset = queryset.filter(client=cleaned["client"])
    if cleaned.get("vendor"):
        queryset = queryset.filter(vendor=cleaned["vendor"])
    if cleaned.get("status"):
        queryset = queryset.filter(status=cleaned["status"])
    return queryset


def _compute_totals(queryset: QuerySet[Sale]) -> dict[str, int | Decimal]:
    """Compute aggregate count and total amount for a filtered queryset.

    Returns a dict with ``count`` (int) and ``total`` (Decimal).
    """
    agg = queryset.aggregate(
        count=Count("id"),
        total=Sum("total", default=Decimal("0"), output_field=DecimalField()),
    )
    count = int(agg["count"] or 0)
    total = agg["total"] or Decimal("0")
    return {"count": count, "total": total}


@method_decorator(sales_view_permission, name="dispatch")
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
        return render(
            request,
            "sales/admin_sales_list.html",
            {
                "form": form,
                "sales": queryset,
                "totals": totals,
            },
        )


@method_decorator(sales_view_permission, name="dispatch")
class AdminSaleDetailView(View):
    """Detail view for a single sale, showing all line items."""

    def get(self, request: HttpRequest, pk: str) -> HttpResponse:
        """Render sale detail with all SaleItems."""
        sale = get_object_or_404(
            Sale.objects.select_related("client", "vendor"),
            pk=pk,
        )
        return render(
            request,
            "sales/admin_sale_detail.html",
            {"sale": sale},
        )


@method_decorator(sales_view_permission, name="dispatch")
class AdminSaleReceiptView(View):
    """Receipt view: responsive, printable, with @media print stylesheet.

    Shows the receipt number, date/time, client info, vendor name,
    line items, and total. No fiscal data (FR-026 scope).
    """

    def get(self, request: HttpRequest, pk: str) -> HttpResponse:
        """Render the receipt for a given sale."""
        sale = get_object_or_404(
            Sale.objects.select_related("client", "vendor", "receipt"),
            pk=pk,
        )
        return render(
            request,
            "sales/admin_sale_receipt.html",
            {"sale": sale},
        )
