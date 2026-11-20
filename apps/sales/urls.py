"""URL configuration for the sales application.

Routes for the Administrator's sales query views (list with filters, sale
detail, receipt display) and its modification editor and cancellation screen,
the Vendor's mobile sale-registration flow
(create, starting a new sale from the receipt, client search/selection,
product list, cart, the Home's explicit discard, confirm, the
post-confirmation receipt, and the confirmation recovery screen), and the
Vendor's own-sales management
("Mis ventas" list, detail, receipt, modify, addable-product fragment, and
cancel).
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
        "ventas/exportar/",
        views.AdminSalesExportView.as_view(),
        name="export",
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
    # The Administrator's canonical modification entry point. The editor is
    # shared with the Vendor surface, but the Administrator reaches it under
    # the sales module they came from instead of the Vendor's /mis-ventas/.
    path(
        "ventas/<uuid:pk>/modificar/",
        views.VendorModifySaleView.as_view(),
        name="admin_modify",
    ),
    # The cancellation screen is shared too. The route the actor came from
    # decides the shell entry and the way back, so the Administrator stays
    # under /ventas/ and the Vendor under /mis-ventas/.
    path(
        "ventas/<uuid:pk>/cancelar/",
        views.SaleCancelView.as_view(),
        name="admin_cancel",
    ),
    # Vendor mobile sale-registration flow
    path(
        "registrar/",
        views.VendorSaleCreateView.as_view(),
        name="create",
    ),
    path(
        "registrar/nueva-venta/",
        views.VendorStartNewSaleView.as_view(),
        name="new_sale",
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
        "registrar/descartar/",
        views.VendorDiscardCartView.as_view(),
        name="discard_cart",
    ),
    path(
        "registrar/restaurar/",
        views.VendorRestoreCartView.as_view(),
        name="restore_cart",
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
    path(
        "registrar/recuperar/<uuid:pk>/",
        views.ConfirmationRecoveryView.as_view(),
        name="resolve_confirmation",
    ),
    # Vendor's own sales management
    path(
        "mis-ventas/",
        views.VendorMySalesListView.as_view(),
        name="my_sales",
    ),
    path(
        "mis-ventas/<uuid:pk>/",
        views.VendorSaleDetailView.as_view(),
        name="detail",
    ),
    path(
        "mis-ventas/<uuid:pk>/comprobante/",
        views.VendorSaleReceiptView.as_view(),
        name="receipt",
    ),
    path(
        "mis-ventas/<uuid:pk>/modificar/",
        views.VendorModifySaleView.as_view(),
        name="modify",
    ),
    path(
        "mis-ventas/<uuid:pk>/modificar/conflicto/",
        views.ModificationConflictView.as_view(),
        name="modify_conflict",
    ),
    path(
        "mis-ventas/<uuid:pk>/modificar/conflicto/reabrir/",
        views.ModificationConflictReopenView.as_view(),
        name="modify_conflict_reopen",
    ),
    path(
        "mis-ventas/<uuid:pk>/modificar/conflicto/descartar/",
        views.ModificationConflictDiscardView.as_view(),
        name="modify_conflict_discard",
    ),
    path(
        "mis-ventas/<uuid:pk>/productos/",
        views.ModifyProductListView.as_view(),
        name="modify_products",
    ),
    path(
        "mis-ventas/<uuid:pk>/cancelar/",
        views.SaleCancelView.as_view(),
        name="cancel",
    ),
]
