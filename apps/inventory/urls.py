"""URL configuration for the inventory application.

Single read-only route so far (ticket 01 of the inventory-admin UI):
``inventory:stocks`` at ``/inventario/`` (English URL name, Spanish path, as
in the sibling modules). The row-action routes (configure minimum, activate /
deactivate control) and the operations screens (Movimientos, Conteo masivo)
deliberately do not exist yet - a URL is added with the operation that
justifies it, never before.
"""

from django.urls import path

from apps.inventory import views

app_name = "inventory"

urlpatterns = [
    path("inventario/", views.stocks, name="stocks"),
]
