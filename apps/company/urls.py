"""URL configuration for the company identity application.

The public versioned display/small route is the one brand asset the anonymous
login page and every open page need; it is deliberately a single URL name with
the variant in the path, so the superuser boundary has one public exemption to
declare. The master, the Empresa page and the removal endpoint are protected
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
]
