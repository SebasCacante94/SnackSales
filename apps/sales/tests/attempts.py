"""Shared setup for confirmation-attempt rows.

Two sales test modules need the same intermediate states and the same
chronology: a ``pending`` attempt whose static lease has elapsed (recovery's
takeover case), a ``confirmed`` attempt with its Sale, and a ``failed``
attempt. Building them by hand is where the database's row-level checks get
broken - creation, claim and resolution must stay in order, a confirmed row
must carry the Sale it produced with the same actor and key, and an
acknowledgment must follow a presentation - so that setup lives here, next to
the app's factories, rather than copied into every module that needs it.

The functions are setup, not assertions: each returns the persisted row and
leaves the caller free to test the policy it cares about.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta
from typing import cast

from django.utils import timezone

from apps.accounts.models import User
from apps.accounts.tests.factories import UserFactory
from apps.sales.models import (
    CONFIRMATION_ATTEMPT_LEASE,
    Sale,
    SaleConfirmationAttempt,
)
from apps.sales.tests.factories import (
    SaleConfirmationAttemptFactory,
    SaleFactory,
)


def expire_confirmation_attempt(attempt: SaleConfirmationAttempt) -> None:
    """Move an attempt's static claim window into the past.

    Only the lease elapses: creation and claim move together, so the database
    checks still describe a valid row. The attempt itself keeps its state, so
    the caller decides what recovery should do with it.

    Args:
        attempt: The pending attempt whose lease should be over.
    """
    past = timezone.now() - timedelta(minutes=10)
    SaleConfirmationAttempt.objects.filter(pk=attempt.pk).update(
        created_at=past,
        claimed_at=past,
        lease_expires_at=past + CONFIRMATION_ATTEMPT_LEASE,
    )


def pending_attempt(*, created_at: datetime) -> SaleConfirmationAttempt:
    """Create a pending attempt whose claim window is far in the past."""
    return cast(
        SaleConfirmationAttempt,
        SaleConfirmationAttemptFactory(created_at=created_at),
    )


def confirmed_attempt(
    *,
    resolved_at: datetime,
    presented_at: datetime,
    acknowledged_at: datetime | None,
) -> SaleConfirmationAttempt:
    """Create a confirmed attempt with the Sale it produced.

    The actor and key are shared with the Sale, as the composite foreign key
    requires. Timestamps are taken from the caller so a retention test can
    place resolution, presentation and acknowledgment in the past without
    breaking the row's chronology.
    """
    vendor = cast(User, UserFactory())
    key = uuid.uuid4().hex
    sale = cast(Sale, SaleFactory(vendor=vendor, idempotency_key=key))
    return cast(
        SaleConfirmationAttempt,
        SaleConfirmationAttemptFactory(
            actor=vendor,
            idempotency_key=key,
            sale=sale,
            status=SaleConfirmationAttempt.Status.CONFIRMED,
            created_at=resolved_at - timedelta(days=1),
            resolved_at=resolved_at,
            presented_at=presented_at,
            acknowledged_at=acknowledged_at,
        ),
    )


def failed_attempt(
    *,
    resolved_at: datetime,
    actor: User | None = None,
    idempotency_key: str | None = None,
) -> SaleConfirmationAttempt:
    """Create a failed attempt resolved at ``resolved_at``.

    ``actor`` and ``idempotency_key`` are only passed when a test needs the
    row to collide with a specific key; otherwise the factory supplies a
    unique pair.
    """
    fields: dict[str, object] = {
        "status": SaleConfirmationAttempt.Status.FAILED,
        "created_at": resolved_at - timedelta(minutes=1),
        "resolved_at": resolved_at,
    }
    if actor is not None:
        fields["actor"] = actor
    if idempotency_key is not None:
        fields["idempotency_key"] = idempotency_key
    return cast(
        SaleConfirmationAttempt,
        SaleConfirmationAttemptFactory(**fields),
    )
