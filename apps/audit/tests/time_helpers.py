"""Time-seeded helpers for the audit list tests.

``AuditLog.created_at`` is ``auto_now_add``, so a test cannot pass the value
it wants directly. ``log_at`` pins ``django.utils.timezone.now`` for the
single object creation instead, which is exactly the seam the field uses. The
moment is frozen in the business timezone (America/Bogota) when it arrives
naive, so the stored instant means what the range tests mean by that moment.
"""

from datetime import datetime
from typing import Any, cast
from unittest.mock import patch

from django.utils import timezone

from apps.audit.models import AuditLog
from apps.audit.tests.factories import AuditLogFactory


def log_at(moment: datetime, **kwargs: Any) -> AuditLog:
    """Create an AuditLog whose ``created_at`` is exactly ``moment``.

    Args:
        moment: The instant the row should carry. A naive datetime is
            interpreted in the business timezone (America/Bogota).
        kwargs: Extra fields for the factory.

    Returns:
        The created, persistent row.
    """
    aware = moment if moment.tzinfo else timezone.make_aware(moment)
    with patch("django.utils.timezone.now", return_value=aware):
        return cast(AuditLog, AuditLogFactory(**kwargs))
