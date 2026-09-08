"""URL configuration for the products application.

In the MVP the custom product screen is the Vendor read-only catalog; the
rest of product management lives in Django Admin.
"""

from django.urls import path

from apps.products import views

app_name = "products"

urlpatterns = [
    path("productos/", views.ProductCatalogView.as_view(), name="list"),
]
