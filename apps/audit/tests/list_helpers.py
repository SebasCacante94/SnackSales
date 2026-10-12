"""Seeding and rendering helpers shared by the audit list test modules.

The pagination suite (Ticket 06) and the HTMX-parity suite (Ticket 07) both
need to seed a page's worth of rows and read back the ids the view rendered.
Keeping those two operations here - next to ``time_helpers.log_at`` they build
on - is the per-app way to avoid the copy-pasted ``_seed``/``_rows`` helpers
that AGENTS.md section 11 rejects. The module is deliberately not named
``test_*`` so pytest does not collect it.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta
from typing import Any

from django.http import HttpResponse
from django.utils import timezone

from apps.audit.models import AuditLog
from apps.audit.tests.time_helpers import log_at


def seed_many(count: int, **overrides: Any) -> list[AuditLog]:
    """Create ``count`` rows at distinct instants on the first of the month.

    The instants are one minute apart, oldest first, so the default
    ``-created_at`` order is the reverse of the returned list and every row
    sits inside the current-month default range on any day of the month.
    ``overrides`` are forwarded to :func:`log_at`; passing ``entity_id`` pins
    every row to the same record, while the default mints a fresh one per row.
    """
    first = timezone.localdate().replace(day=1)
    base = timezone.make_aware(datetime(first.year, first.month, first.day))
    rows: list[AuditLog] = []
    for index in range(count):
        fields = {"entity_id": uuid.uuid4(), **overrides}
        rows.append(log_at(base + timedelta(minutes=index + 1), **fields))
    return rows


def row_ids(response: HttpResponse) -> list[uuid.UUID]:
    """Return the ``AuditLog`` ids of the rendered page, in display order."""
    return [row.log.id for row in response.context["rows"]]
