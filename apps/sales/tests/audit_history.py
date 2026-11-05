"""Test scaffolding for a Sale's dated audit history.

``AuditLog`` is append-only (ADR 0002) and its manager refuses every bulk
mutation, so a test that needs a *deterministic* history cannot simply wait for
the clock: a modification and the receipt it belongs to both happen today, and
an assertion could no longer tell "read from the trail" from "read from
``Sale.updated_at``" or from the receipt's own issue date.

These helpers fabricate that history through a plain ``QuerySet`` on purpose.
The application must never be able to update or delete these rows; the test
must, to prove a surface really depends on them.
"""

from __future__ import annotations

from datetime import datetime

from django.db import models
from django.utils import timezone

from apps.audit.models import AuditLog
from apps.sales.models import Sale


def local_stamp(when: datetime) -> str:
    """Format an audit timestamp as the templates' ``date`` filter renders it.

    ``created_at`` is stored in UTC and the filter converts to the active
    timezone, so comparing a raw ``created_at`` against the rendered markup
    would break near midnight.
    """
    return timezone.localtime(when).strftime("%d/%m/%Y %H:%M")


def pin_audit_dates(
    sale: Sale,
    action: str,
    when: datetime,
    *,
    after: datetime | None = None,
) -> datetime:
    """Move every matching ``action`` row for ``sale`` to ``when`` and return it.

    Args:
        sale: The Sale whose audit rows are being dated.
        action: The semantic action to move, e.g. ``SALE_MODIFIED``.
        when: The timestamp every matching row should carry.
        after: When given, only rows strictly newer than this instant are
            moved. That is how a second modification is dated without also
            restamping the first one, so a "latest wins" assertion has two
            distinguishable events to choose between.

    Returns:
        ``when``, so a caller can feed it straight into ``local_stamp``.
    """
    queryset: models.QuerySet[AuditLog] = models.QuerySet(model=AuditLog).filter(
        entity_type="sales.sale",
        entity_id=sale.pk,
        action=action,
    )
    if after is not None:
        queryset = queryset.filter(created_at__gt=after)
    queryset.update(created_at=when)
    return when


def delete_audit_rows(sale: Sale) -> None:
    """Delete every audit row for ``sale``.

    The application may never delete a row (ADR 0002), but proving a screen
    does not *depend* on the trail requires removing it.
    """
    models.QuerySet(model=AuditLog).filter(
        entity_type="sales.sale", entity_id=sale.pk
    ).delete()
