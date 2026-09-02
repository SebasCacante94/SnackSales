"""URL configuration for the sales application.

Routes for the Administrator's sales query views: list with filters,
sale detail, and receipt display.
"""

from django.urls import path

from apps.sales import views

app_name = "sales"

urlpatterns = [
    path(
        "ventas/",
        views.AdminSalesListView.as_view(),
        name="admin_sales_list",
    ),
    path(
        "ventas/<uuid:pk>/",
        views.AdminSaleDetailView.as_view(),
        name="admin_sale_detail",
    ),
    path(
        "ventas/<uuid:pk>/recibo/",
        views.AdminSaleReceiptView.as_view(),
        name="admin_sale_receipt",
    ),
]
