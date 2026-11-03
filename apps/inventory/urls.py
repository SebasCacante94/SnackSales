"""URL configuration for the inventory application.

The Existencias list (ticket 01) and its row expansions: the minimum's
Configurar endpoint (ticket 02) plus Entrada, Merma and Corrección (ticket
03), the individual count page (ticket 04), the Conteo masivo shelf walk
(ticket 05), the control lifecycle (ticket 06: the Activar control page and
the Desactivar control endpoint the shared confirmation dialog posts to) and
integrity (ticket 07: the per-product verification and the audited repair the
shared dialog posts to). URL names are English and paths Spanish, as in the
sibling modules; each expansion keeps the list state in its own query string,
so opening, saving and cancelling all return to the same filtered page, and
the count and activation pages carry it so their return links land on the
same filtered list. The remaining operation routes and screens (Movimientos
and history) deliberately do not exist yet - a URL is added with the operation
that justifies it, never before.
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
    path(
        "inventario/<uuid:product_id>/activar/",
        views.activate,
        name="activate",
    ),
    path(
        "inventario/<uuid:product_id>/desactivar/",
        views.deactivate,
        name="deactivate",
    ),
    path(
        "inventario/<uuid:product_id>/integridad/",
        views.integrity,
        name="integrity",
    ),
    path(
        "inventario/<uuid:product_id>/reparar/",
        views.repair,
        name="repair",
    ),
]
