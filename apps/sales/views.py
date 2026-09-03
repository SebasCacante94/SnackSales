"""Presentation layer for the sales domain.

Views handle HTTP requests, call services, and render templates or
HTMX fragments. Business rules are delegated to services.py.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime, timedelta
from decimal import Decimal

from django.contrib.auth.decorators import login_required, permission_required
from django.db.models import Count, DecimalField, QuerySet, Sum
from django.http import HttpRequest, HttpResponse
from django.shortcuts import get_object_or_404, render
from django.utils import timezone
from django.utils.decorators import method_decorator
from django.views import View

from apps.sales.forms import SalesFilterForm
from apps.sales.models import Sale

SALES_VIEW_PERMISSION = [
    login_required(login_url="accounts:login"),
    permission_required("sales.view_sale", raise_exception=True),
]


def _date_to_datetime_lower(d: date) -> datetime:
    """Convert a date to a timezone-aware datetime at start of day (inclusive).

    Uses the project's active timezone (America/Bogota) so the boundary
    matches what the user expects when they pick a date in the filter.
    """
    return timezone.make_aware(
        datetime(d.year, d.month, d.day),
    )


def _date_to_datetime_upper(d: date) -> datetime:
    """Convert a date to a timezone-aware datetime one day after (exclusive).

    The upper bound is exclusive so a simple ``>=`` / ``<`` pair covers the
    full calendar day, allowing PostgreSQL to use a plain B-tree index on
    the ``created_at`` column.
    """
    return _date_to_datetime_lower(d + timedelta(days=1))


def _apply_filters(queryset: QuerySet[Sale], form: SalesFilterForm) -> QuerySet[Sale]:
    """Apply filter form fields to a Sale queryset.

    Each non-empty form field narrows the queryset. Empty fields are
    treated as "no filter" and leave the queryset unchanged for that
    dimension.

    Date filters use timezone-aware datetime boundaries instead of
    ``__date`` lookups so a normal B-tree index on ``created_at`` can
    be used effectively.
    """
    cleaned = form.cleaned_data
    if cleaned.get("date_from"):
        queryset = queryset.filter(
            created_at__gte=_date_to_datetime_lower(cleaned["date_from"]),
        )
    if cleaned.get("date_to"):
        queryset = queryset.filter(
            created_at__lt=_date_to_datetime_upper(cleaned["date_to"]),
        )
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


@method_decorator(SALES_VIEW_PERMISSION, name="dispatch")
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


@method_decorator(SALES_VIEW_PERMISSION, name="dispatch")
class AdminSaleDetailView(View):
    """Detail view for a single sale, showing all line items."""

    def get(self, request: HttpRequest, pk: uuid.UUID) -> HttpResponse:
        """Render sale detail with all SaleItems."""
        sale = get_object_or_404(
            Sale.objects.select_related("client", "vendor").prefetch_related(
                "items__product",
            ),
            pk=pk,
        )
        return render(
            request,
            "sales/admin_sale_detail.html",
            {"sale": sale},
        )


@method_decorator(SALES_VIEW_PERMISSION, name="dispatch")
class AdminSaleReceiptView(View):
    """Receipt view: responsive, printable, with @media print stylesheet.

    Shows the receipt number, date/time, client info, vendor name,
    line items, and total. No fiscal data (FR-026 scope).
    """

    def get(self, request: HttpRequest, pk: uuid.UUID) -> HttpResponse:
        """Render the receipt for a given sale."""
        sale = get_object_or_404(
            Sale.objects.select_related(
                "client",
                "vendor",
                "receipt",
            ).prefetch_related(
                "items__product",
            ),
            pk=pk,
        )
        return render(
            request,
            "sales/admin_sale_receipt.html",
            {"sale": sale},
        )
