"""URL configuration for the sales application.

Routes for the Administrator's sales query views (list with filters, sale
detail, and receipt display) and the Vendor's mobile sale-registration flow
(create, client search/selection, product list, cart, confirm, and the
post-confirmation receipt).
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
    # Vendor mobile sale-registration flow
    path(
        "registrar/",
        views.VendorSaleCreateView.as_view(),
        name="create",
    ),
    path(
        "registrar/clientes/buscar/",
        views.VendorClientSearchView.as_view(),
        name="client_search",
    ),
    path(
        "registrar/clientes/<uuid:pk>/seleccionar/",
        views.VendorSelectClientView.as_view(),
        name="select_client",
    ),
    path(
        "registrar/productos/",
        views.VendorProductListView.as_view(),
        name="products",
    ),
    path(
        "registrar/productos/agregar/",
        views.VendorAddItemView.as_view(),
        name="add_item",
    ),
    path(
        "registrar/productos/<uuid:pk>/quitar/",
        views.VendorRemoveItemView.as_view(),
        name="remove_item",
    ),
    path(
        "registrar/cambiar-cliente/",
        views.VendorChangeClientView.as_view(),
        name="change_client",
    ),
    path(
        "registrar/confirmar/",
        views.VendorConfirmSaleView.as_view(),
        name="confirm",
    ),
    path(
        "registrar/<uuid:pk>/creada/",
        views.VendorSaleCreatedView.as_view(),
        name="created",
    ),
]
