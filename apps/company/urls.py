"""URL configuration for the company identity application.

The public versioned display/small route is the one brand asset the anonymous
login page and every open page need; it is deliberately a single URL name with
the variant in the path, so the superuser boundary has one public exemption to
declare. The master is the protected editor asset and is never exempt.
"""

from django.urls import path

from apps.company import views

app_name = "company"

urlpatterns = [
    path(
        "empresa/logo/maestro/",
        views.master_logo,
        name="logo_master",
    ),
    path(
        "empresa/logo/<int:version>/<str:variant>/",
        views.public_logo,
        name="logo",
    ),
]
