"""URL configuration for the company identity application.

The public versioned display/small route is the one brand asset the anonymous
login page and every open page need; the public versioned Site icon route
serves the browser-tab variants derived from the same version (ADR 0022). Both
are deliberately single URL names with the variant in the path, so the superuser
boundary has one public exemption per asset family to declare. The stable Site
icon route adds the current-version representation for pages without a stored
version (error pages) and ``/favicon.ico``; both are public assets, never the
master. The master, the Empresa page and the removal endpoint are protected
assets and are never exempt from the technical-superuser boundary.
"""

from django.urls import path

from apps.company import views

app_name = "company"

urlpatterns = [
    path(
        "empresa/",
        views.identity,
        name="identity",
    ),
    path(
        "empresa/logo/maestro/",
        views.master_logo,
        name="logo_master",
    ),
    path(
        "empresa/logo/quitar/",
        views.remove_logo,
        name="remove_logo",
    ),
    path(
        "empresa/logo/<int:version>/<str:variant>/",
        views.public_logo,
        name="logo",
    ),
    path(
        "favicon.ico",
        views.favicon_ico,
        name="favicon_ico",
    ),
    path(
        "empresa/icono/actual/<str:variant>/",
        views.site_icon_current,
        name="site_icon_current",
    ),
    path(
        "empresa/icono/<int:version>/<str:variant>/",
        views.site_icon,
        name="site_icon",
    ),
]
