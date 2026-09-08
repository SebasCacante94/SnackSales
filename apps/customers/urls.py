"""URL configuration for the customers application.

In the MVP the custom customer screen is the Vendor ``Cartera de clientes``;
the rest of customer management lives in Django Admin.
"""

from django.urls import path

from apps.customers import views

app_name = "customers"

urlpatterns = [
    path("clientes/", views.ClientListView.as_view(), name="list"),
]
