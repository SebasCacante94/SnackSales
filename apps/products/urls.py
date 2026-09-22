"""URL configuration for the products application.

In the MVP the custom product screens are the Vendor read-only catalog
(``products:list``) and the Administrator ``Gestión de productos`` module
inside the Application Shell (ADR 0008): the list is a real screen, and the
detail and create routes are placeholders until their own tickets land.
"""

from django.urls import path

from apps.products import views

app_name = "products"

urlpatterns = [
    path("productos/", views.ProductCatalogView.as_view(), name="list"),
    path("productos/gestion/", views.AdminProductListView.as_view(), name="admin_list"),
    path(
        "productos/nuevo/", views.ProductCreatePlaceholderView.as_view(), name="create"
    ),
    path(
        "productos/<uuid:pk>/",
        views.ProductDetailPlaceholderView.as_view(),
        name="detail",
    ),
]
