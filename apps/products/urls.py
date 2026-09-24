"""URL configuration for the products application.

In the MVP the custom product screens are the Vendor read-only catalog
(``products:list``) and the Administrator ``Gestión de productos`` module
inside the Application Shell (ADR 0008): the list, the creation form, the
detail screen and the editing form (ticket 05) are real, and the status-toggle
endpoint powers the shared confirmation modal.
"""

from django.urls import path

from apps.products import views

app_name = "products"

urlpatterns = [
    path("productos/", views.ProductCatalogView.as_view(), name="list"),
    path("productos/gestion/", views.AdminProductListView.as_view(), name="admin_list"),
    path("productos/nuevo/", views.ProductCreateView.as_view(), name="create"),
    path(
        "productos/<uuid:pk>/editar/",
        views.ProductUpdateView.as_view(),
        name="update",
    ),
    path(
        "productos/<uuid:pk>/estado/",
        views.ProductStatusToggleView.as_view(),
        name="toggle_status",
    ),
    path(
        "productos/<uuid:pk>/",
        views.ProductDetailView.as_view(),
        name="detail",
    ),
]
