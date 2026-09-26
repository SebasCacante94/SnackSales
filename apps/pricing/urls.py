"""URL configuration for the pricing application.

In the MVP the custom pricing screens are the Administrator ``Gestión de
listas de precios`` module inside the Application Shell (ADR 0009), the
third surface to leave Django Admin after Clients (ADR 0007) and Products
(ADR 0008). English URL names, Spanish paths; every screen declares
``active_nav = "pricing:admin_list"``.

The whole route set lands at once, as the module's guardian (ticket 01), so
the later tickets (list, detail, create/update, price grid, state/default)
inherit agreed names and paths instead of re-deriving them. Each screen
replaces its placeholder in its own ticket - ``admin_list`` (02), ``detail``
(03) and ``create``/``update`` (04) are live; ``manage_items`` is still a
placeholder and the two POST endpoints answer 501 until ticket 06.
"""

from django.urls import path

from apps.pricing import views

app_name = "pricing"

urlpatterns = [
    path(
        "listas-de-precios/gestion/",
        views.PriceListAdminListView.as_view(),
        name="admin_list",
    ),
    path(
        "listas-de-precios/nueva/",
        views.PriceListCreateView.as_view(),
        name="create",
    ),
    path(
        "listas-de-precios/<uuid:pk>/editar/",
        views.PriceListUpdateView.as_view(),
        name="update",
    ),
    path(
        "listas-de-precios/<uuid:pk>/precios/",
        views.PriceListManageItemsView.as_view(),
        name="manage_items",
    ),
    path(
        "listas-de-precios/<uuid:pk>/estado/",
        views.PriceListStatusToggleView.as_view(),
        name="toggle_status",
    ),
    path(
        "listas-de-precios/<uuid:pk>/predeterminada/",
        views.PriceListSetDefaultView.as_view(),
        name="set_default",
    ),
    path(
        "listas-de-precios/<uuid:pk>/",
        views.PriceListDetailView.as_view(),
        name="detail",
    ),
]
