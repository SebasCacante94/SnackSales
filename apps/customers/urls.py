"""URL configuration for the customers application.

In the MVP the custom customer screens are the Vendor ``Cartera de
clientes`` and the Administrator ``Gestión de clientes`` module inside the
Application Shell (ADR 0007): list, detail, create and update are real
screens; the status toggle arrives in its own ticket.
"""

from django.urls import path

from apps.customers import views

app_name = "customers"

urlpatterns = [
    path("clientes/", views.ClientListView.as_view(), name="list"),
    path("clientes/gestion/", views.AdminClientListView.as_view(), name="admin_list"),
    path("clientes/nuevo/", views.AdminClientCreateView.as_view(), name="create"),
    path(
        "clientes/<uuid:pk>/editar/",
        views.AdminClientUpdateView.as_view(),
        name="update",
    ),
    path(
        "clientes/<uuid:pk>/estado/",
        views.ClientStatusToggleView.as_view(),
        name="toggle_status",
    ),
    path(
        "clientes/<uuid:pk>/",
        views.AdminClientDetailView.as_view(),
        name="detail",
    ),
]
