"""URL configuration for the inventory application.

The Existencias list (ticket 01) and its row expansions: the minimum's
Configurar endpoint (ticket 02) plus Entrada, Merma and Corrección (ticket
03), the individual count page (ticket 04) and the Conteo masivo shelf walk
(ticket 05). URL names are English and paths Spanish, as in the sibling
modules; each expansion keeps the list state in its own query string, so
opening, saving and cancelling all return to the same filtered page, and the
count page carries it so its return link lands on the same filtered list. The
remaining operation routes and screens (Movimientos, activation, integrity)
deliberately do not exist yet - a URL is added with the operation that
justifies it, never before.
"""

from django.urls import path

from apps.inventory import views

app_name = "inventory"

urlpatterns = [
    path("inventario/", views.stocks, name="stocks"),
    path(
        "inventario/conteo-masivo/",
        views.batch_count,
        name="batch_count",
    ),
    path(
        "inventario/<uuid:product_id>/configurar/",
        views.configure,
        name="configure",
    ),
    path(
        "inventario/<uuid:product_id>/entrada/",
        views.entry,
        name="entry",
    ),
    path(
        "inventario/<uuid:product_id>/merma/",
        views.loss,
        name="loss",
    ),
    path(
        "inventario/<uuid:product_id>/correccion/",
        views.correction,
        name="correction",
    ),
    path(
        "inventario/<uuid:product_id>/conteo/",
        views.count,
        name="count",
    ),
]
