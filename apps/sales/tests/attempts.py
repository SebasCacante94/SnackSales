"""Shared setup for exercising a confirmation attempt's claim window.

Two sales test modules need the same intermediate state: a ``pending``
attempt whose static lease has elapsed, which is exactly the state recovery
may take over. The update has to move ``created_at`` and ``claimed_at``
together to keep the row-level timestamp order valid, so copying it into a
second module is a second place that can get the constraint wrong.

It lives next to the app's factories because it is setup for a domain row,
not an assertion helper; the name says what it produces rather than the
private ``_expire_attempt`` each module used to carry.
"""

from __future__ import annotations

from datetime import timedelta

from django.utils import timezone

from apps.sales.models import CONFIRMATION_ATTEMPT_LEASE, SaleConfirmationAttempt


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
