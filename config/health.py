"""Unauthenticated liveness and database-readiness endpoints.

Docker and a future orchestrator need to tell "the application process is
serving requests" from "PostgreSQL is reachable". They are deliberately
separate:

* ``/health/`` answers from the process alone and never touches the database.
  The container healthcheck uses it, so a transient database outage cannot
  mark the application unhealthy and trigger a restart loop.
* ``/health/db/`` probes the database with a single ``SELECT 1`` and answers
  ``503`` when it is unreachable. It is for readiness and monitoring, never
  for the container restart decision.

Both are public infrastructure surfaces: they expose only a status word, with
no version, host, credential or exception detail, and they are exempt from the
business-route boundaries. They are CSRF-exempt only so a non-GET probe reaches
the view and receives its explicit ``405`` instead of a misleading CSRF
``403``; neither view reads a request body or mutates state.
"""

from __future__ import annotations

from django.db import DatabaseError, connection
from django.http import HttpRequest, JsonResponse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_GET

#: Health answers must never be cached by a proxy or the browser.
NO_STORE = "no-store"


@csrf_exempt
@require_GET
def health(_request: HttpRequest) -> JsonResponse:
    """Report that the application process can serve a request."""
    response = JsonResponse({"status": "ok"})
    response["Cache-Control"] = NO_STORE
    return response


@csrf_exempt
@require_GET
def health_db(_request: HttpRequest) -> JsonResponse:
    """Report whether PostgreSQL answers a trivial query."""
    try:
        with connection.cursor() as cursor:
            cursor.execute("SELECT 1")
            cursor.fetchone()
    except DatabaseError:
        response = JsonResponse(
            {"status": "unavailable", "database": "unavailable"},
            status=503,
        )
    else:
        response = JsonResponse({"status": "ok", "database": "ok"})
    response["Cache-Control"] = NO_STORE
    return response
