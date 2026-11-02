"""URL configuration for the inventory application.

Two routes so far (tickets 01-02 of the inventory-admin UI):
``inventory:stocks`` at ``/inventario/`` and the first row expansion,
``inventory:configure``, at ``/inventario/<product>/configurar/`` - English
URL name, Spanish path, as in the sibling modules. The expansion keeps the
list state in its own query string, so opening, saving and cancelling all
return to the same filtered page. The remaining operation routes and screens
(Movimientos, Conteo masivo) deliberately do not exist yet - a URL is added
with the operation that justifies it, never before.
"""

from django.urls import path

from apps.inventory import views

app_name = "inventory"

urlpatterns = [
    path("inventario/", views.stocks, name="stocks"),
    path(
        "inventario/<uuid:product_id>/configurar/",
        views.configure,
        name="configure",
    ),
]
