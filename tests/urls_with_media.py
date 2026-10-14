"""URLconf serving media unconditionally, for the boundary's media test.

``config.urls`` appends the media prefix with ``static()`` only while ``DEBUG``
is on. The boundary test turns ``DEBUG`` on through ``override_settings`` after
``config.urls`` has already been imported (with ``DEBUG`` off under the test
settings), so it cannot rely on that conditional. This URLconf keeps every real
route and adds the media prefix itself.

The serving view reads ``settings.MEDIA_ROOT`` per request rather than binding
it at import time the way ``static()`` does, so a test can point media at a
``tmp_path`` with ``override_settings``.
"""

from __future__ import annotations

import re

from django.conf import settings
from django.http import HttpRequest, HttpResponseBase
from django.urls import re_path
from django.views.static import serve

from config.urls import urlpatterns as app_urlpatterns


def _serve_media(request: HttpRequest, path: str) -> HttpResponseBase:
    """Serve ``path`` from the media root resolved at request time."""
    return serve(request, path, document_root=str(settings.MEDIA_ROOT))


_MEDIA_PREFIX = re.escape(settings.MEDIA_URL.lstrip("/"))

urlpatterns = [
    *app_urlpatterns,
    re_path(rf"^{_MEDIA_PREFIX}(?P<path>.*)$", _serve_media),
]
