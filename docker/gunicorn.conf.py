"""Gunicorn configuration for the production runtime image.

The worker count stays at the previously agreed 3 until it is measured on a
real host. It is read from ``GUNICORN_WORKERS`` so a later sizing decision is
an environment change, not an image change. Nothing else is tuned here.
"""

import os

bind = "0.0.0.0:8000"
workers = int(os.environ.get("GUNICORN_WORKERS", "3"))
accesslog = "-"
errorlog = "-"
