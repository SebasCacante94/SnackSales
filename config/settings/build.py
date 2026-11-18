"""Settings used only by ``collectstatic`` during the Docker image build.

This is not a runtime environment. It exists so the image can generate its
manifest/gzip static files without injecting real production secrets, a
database connection or an SMTP server into the build.

The guard below makes accidental use impossible: the module only loads when
the Docker build sets ``STATIC_BUILD=1`` and the process is actually running
``collectstatic``.
"""

import os
import sys

from django.core.exceptions import ImproperlyConfigured

if os.environ.get("STATIC_BUILD") != "1" or "collectstatic" not in sys.argv:
    raise ImproperlyConfigured(
        "config.settings.build is only available to the collectstatic step "
        "of the Docker image build."
    )

from config.settings.base import *
from config.settings.base import COMPRESSED_STATICFILES_STORAGE

DEBUG = False
ALLOWED_HOSTS = ["localhost"]

# collectstatic never queries the database. The dummy backend makes that
# explicit instead of pretending a real PostgreSQL connection is available.
DATABASES = {"default": {"ENGINE": "django.db.backends.dummy"}}

STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    "staticfiles": {"BACKEND": COMPRESSED_STATICFILES_STORAGE},
}
WHITENOISE_KEEP_ONLY_HASHED_FILES = True
