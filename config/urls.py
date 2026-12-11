"""URL configuration for config project.

The ``urlpatterns`` list routes URLs to views. For more information please see:
    https://docs.djangoproject.com/en/6.1/topics/http/urls/

Examples:
    Function views
        1. Add an import:  from my_app import views
        2. Add a URL to urlpatterns:  path('', views.home, name='home')
    Class-based views
        1. Add an import:  from other_app.views import Home
        2. Add a URL to urlpatterns:  path('', Home.as_view(), name='home')
    Including another URLconf
        1. Import the include() function: from django.urls import include, path
        2. Add a URL to urlpatterns:  path('blog/', include('blog.urls'))
"""

from django.conf import settings
from django.conf.urls.static import static
from django.contrib import admin
from django.urls import include, path
from django.views.generic import RedirectView

from apps.products.views import product_photo
from config.health import health, health_db

# The default error handlers render with ``request``, which runs the company
# identity context processor and reads the logo singleton. The custom ones
# render a plain context without the request, so an error page survives a
# database outage (ADR 0022). The 500 handler adds a literal fallback for a
# broken template or URLconf. The CSRF failure view is wired through
# ``CSRF_FAILURE_VIEW`` in the base settings because Django calls it from the
# middleware, not through a ``handler`` hook.
handler400 = "config.error_pages.bad_request"
handler403 = "config.error_pages.permission_denied"
handler404 = "config.error_pages.page_not_found"
handler500 = "config.error_pages.server_error"

urlpatterns = [
    path("admin/", admin.site.urls),
    # Liveness and database readiness are infrastructure surfaces. The app
    # check never queries the database; the DB check is a separate readiness
    # probe. See config/health.py.
    path("health/", health, name="health"),
    path("health/db/", health_db, name="health_db"),
    # The root is one non-permanent redirect to the role-aware hub, never a
    # second role dispatcher (ADR 0022). Routing it also means the technical
    # superuser boundary sees a resolved route and answers ``/admin/`` instead
    # of the URL resolver answering 404.
    path(
        "",
        RedirectView.as_view(pattern_name="accounts:dashboard", permanent=False),
        name="root",
    ),
    path("", include("apps.accounts.urls")),
    path("", include("apps.sales.urls")),
    path("", include("apps.customers.urls")),
    path("", include("apps.products.urls")),
    path("", include("apps.pricing.urls")),
    path("", include("apps.audit.urls")),
    path("", include("apps.inventory.urls")),
    path("", include("apps.company.urls")),
]

if settings.DEBUG:
    # Serving media files (uploaded images) in a local development environment
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)
else:
    # Production has no generic media route (ADR 0022). Product photos are the
    # one media family a business screen renders; the authenticated view serves
    # only files owned by a Product.photo and never the private company logo.
    urlpatterns += [
        path(
            "media/products/<path:path>",
            product_photo,
            name="product_photo",
        ),
    ]
