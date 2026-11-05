"""Retention and cleanup of resolved confirmation attempts (ticket 09).

A confirmation attempt is operational state, not the commercial record. The
cleanup policy separates the two: a ``pending`` attempt is never deleted while
it is pending, and a ``confirmed`` attempt whose result was never acknowledged
is never deleted automatically either, because deleting it would silently
unblock a Sale the Vendor has not seen. Only rows whose retention window has
elapsed are removed - acknowledged confirmations after 90 days and failed
attempts one year after resolution.

Deleting an attempt never deletes the Sale it produced, its items, its receipt
or any audit row. A failed attempt reserves its idempotency key only while the
row exists; a Sale carrying the same key, if one existed through an
inconsistency, keeps that key reserved on its own table.
"""

from __future__ import annotations

import uuid
from datetime import timedelta
from threading import Event, Thread
from typing import cast

import pytest
from django.core.management import call_command
from django.db import IntegrityError, connections, transaction
from django.utils import timezone

from apps.accounts.models import User
from apps.accounts.tests.factories import UserFactory
from apps.audit.models import AuditLog
from apps.audit.tests.factories import AuditLogFactory
from apps.sales.models import (
    Receipt,
    Sale,
    SaleConfirmationAttempt,
    SaleItem,
)
from apps.sales.services import (
    blocking_confirmation_attempt,
    purge_confirmation_attempts,
)
from apps.sales.tests.attempts import (
    confirmed_attempt,
    failed_attempt,
    pending_attempt,
)
from apps.sales.tests.factories import (
    ReceiptFactory,
    SaleConfirmationAttemptFactory,
    SaleFactory,
    SaleItemFactory,
)

pytestmark = pytest.mark.django_db


def _exists(attempt: SaleConfirmationAttempt) -> bool:
    """Return whether the attempt row still exists."""
    return SaleConfirmationAttempt.objects.filter(pk=attempt.pk).exists()


class TestNeverDeletedAttempts:
    """States whose deletion would change what the Vendor can recover."""

    def test_a_pending_attempt_when_old_should_never_be_deleted(self) -> None:
        """Pending is unresolved work, however old its claim window is."""
        now = timezone.now()
        attempt = pending_attempt(created_at=now - timedelta(days=800))

        deleted = purge_confirmation_attempts(now=now)

        assert deleted == 0
        assert _exists(attempt)

    def test_a_confirmed_unacknowledged_attempt_when_old_should_not_be_deleted(
        self,
    ) -> None:
        """The result was never acknowledged: it still blocks and recovers."""
        now = timezone.now()
        attempt = confirmed_attempt(
            resolved_at=now - timedelta(days=800),
            presented_at=now - timedelta(days=799),
            acknowledged_at=None,
        )

        deleted = purge_confirmation_attempts(now=now)

        assert deleted == 0
        assert _exists(attempt)
        blocking = blocking_confirmation_attempt(attempt.actor)
        assert blocking is not None
        assert blocking.pk == attempt.pk


class TestRetentionWindows:
    """A terminal attempt is deleted only once its own window has elapsed."""

    def test_a_confirmed_acknowledged_attempt_when_ninety_days_old_should_be_deleted(
        self,
    ) -> None:
        """Acknowledgment starts the 90-day clock; one second less is kept."""
        now = timezone.now()
        due = confirmed_attempt(
            resolved_at=now - timedelta(days=120),
            presented_at=now - timedelta(days=100),
            acknowledged_at=now - timedelta(days=90),
        )
        not_due = confirmed_attempt(
            resolved_at=now - timedelta(days=800),
            presented_at=now - timedelta(days=700),
            acknowledged_at=now - timedelta(days=90) + timedelta(seconds=1),
        )

        deleted = purge_confirmation_attempts(now=now)

        assert deleted == 1
        assert not _exists(due)
        assert _exists(not_due)

    def test_a_failed_attempt_when_one_year_old_should_be_deleted(self) -> None:
        """Resolution starts the one-year clock; one second less is kept."""
        now = timezone.now()
        due = failed_attempt(resolved_at=now - timedelta(days=365))
        not_due = failed_attempt(
            resolved_at=now - timedelta(days=365) + timedelta(seconds=1)
        )

        deleted = purge_confirmation_attempts(now=now)

        assert deleted == 1
        assert not _exists(due)
        assert _exists(not_due)

    def test_purge_when_run_twice_should_be_safe(self) -> None:
        """An already-elapsed attempt is not counted twice."""
        now = timezone.now()
        failed_attempt(resolved_at=now - timedelta(days=400))

        assert purge_confirmation_attempts(now=now) == 1
        assert purge_confirmation_attempts(now=now) == 0


class TestKeyReservation:
    """The unique key is released with the row, never by rewriting a Sale."""

    def test_a_failed_attempt_when_it_exists_should_reserve_its_key(self) -> None:
        """Another attempt cannot take the key before cleanup."""
        now = timezone.now()
        attempt = failed_attempt(resolved_at=now - timedelta(days=10))

        with pytest.raises(IntegrityError), transaction.atomic():
            SaleConfirmationAttemptFactory(
                actor=attempt.actor,
                idempotency_key=attempt.idempotency_key,
            )

    def test_a_failed_attempt_when_deleted_should_release_its_key(self) -> None:
        """After cleanup the same key can back a fresh attempt."""
        now = timezone.now()
        attempt = failed_attempt(resolved_at=now - timedelta(days=400))

        purge_confirmation_attempts(now=now)

        replacement = SaleConfirmationAttemptFactory(
            actor=attempt.actor,
            idempotency_key=attempt.idempotency_key,
        )
        assert _exists(replacement)

    def test_a_sale_with_the_same_key_when_attempt_is_deleted_should_keep_it(
        self,
    ) -> None:
        """An inconsistent Sale still owns its key after the attempt is gone."""
        now = timezone.now()
        vendor = cast(User, UserFactory())
        key = uuid.uuid4().hex
        sale = cast(Sale, SaleFactory(vendor=vendor, idempotency_key=key))
        failed_attempt(
            resolved_at=now - timedelta(days=400),
            actor=vendor,
            idempotency_key=key,
        )

        purge_confirmation_attempts(now=now)

        with pytest.raises(IntegrityError), transaction.atomic():
            SaleFactory(vendor=vendor, idempotency_key=key)
        assert Sale.objects.filter(pk=sale.pk).exists()


class TestCommercialRecord:
    """Cleanup only ever deletes attempts."""

    def test_purge_when_an_attempt_is_due_should_keep_the_commercial_record(
        self,
    ) -> None:
        """The Sale and its documents survive; its state is not rewritten."""
        now = timezone.now()
        attempt = confirmed_attempt(
            resolved_at=now - timedelta(days=120),
            presented_at=now - timedelta(days=100),
            acknowledged_at=now - timedelta(days=90),
        )
        sale = attempt.sale
        assert sale is not None
        item = cast(SaleItem, SaleItemFactory(sale=sale))
        receipt = cast(Receipt, ReceiptFactory(sale=sale))
        audit = AuditLogFactory(entity_id=sale.pk)
        before = Sale.objects.get(pk=sale.pk)
        state = (before.status, before.version, before.updated_at)

        assert purge_confirmation_attempts(now=now) == 1

        assert not _exists(attempt)
        assert Sale.objects.filter(pk=sale.pk).exists()
        assert SaleItem.objects.filter(pk=item.pk).exists()
        assert Receipt.objects.filter(pk=receipt.pk).exists()
        assert AuditLog.objects.filter(pk=audit.pk).exists()
        after = Sale.objects.get(pk=sale.pk)
        assert (after.status, after.version, after.updated_at) == state


class TestConcurrentAcknowledgment:
    """The cleanup never overtakes a row that became newer meanwhile."""

    @pytest.mark.django_db(transaction=True)
    def test_purge_when_an_acknowledgment_commits_meanwhile_should_keep_it(
        self,
    ) -> None:
        """A blocked DELETE re-evaluates the predicate on the committed row."""
        now = timezone.now()
        attempt = confirmed_attempt(
            resolved_at=now - timedelta(days=120),
            presented_at=now - timedelta(days=100),
            acknowledged_at=now - timedelta(days=100),
        )
        locked = Event()
        release = Event()
        purge_started = Event()
        purge_finished = Event()
        results: list[int] = []
        unexpected: list[BaseException] = []

        def acknowledge_meanwhile() -> None:
            connections.close_all()
            try:
                with transaction.atomic():
                    row = SaleConfirmationAttempt.objects.select_for_update().get(
                        pk=attempt.pk
                    )
                    row.acknowledged_at = timezone.now()
                    row.save(update_fields=["acknowledged_at"])
                    locked.set()
                    if not release.wait(timeout=30):  # pragma: no cover - guard
                        raise AssertionError("the release signal never arrived")
            except BaseException as exc:  # pragma: no cover - unexpected
                unexpected.append(exc)
                locked.set()
            finally:
                connections.close_all()

        def purge_meanwhile() -> None:
            connections.close_all()
            try:
                purge_started.set()
                results.append(purge_confirmation_attempts(now=now))
            except BaseException as exc:  # pragma: no cover - unexpected
                unexpected.append(exc)
            finally:
                purge_finished.set()
                connections.close_all()

        holder = Thread(target=acknowledge_meanwhile)
        holder.start()
        try:
            assert locked.wait(timeout=30), "the holder never updated the row"
            worker = Thread(target=purge_meanwhile)
            worker.start()
            assert purge_started.wait(timeout=30), "cleanup never started"
            assert not purge_finished.wait(timeout=0.5), (
                "cleanup did not wait for the row lock"
            )
        finally:
            release.set()
            holder.join(timeout=30)
        worker.join(timeout=30)

        assert not unexpected, f"unexpected failure: {unexpected}"
        assert not worker.is_alive()
        assert results == [0]
        assert _exists(attempt)
        attempt.refresh_from_db()
        assert attempt.acknowledged_at is not None
        assert attempt.acknowledged_at >= now


class TestManagementCommand:
    """The policy is exposed as the operational cleanup command."""

    def test_the_command_when_invoked_should_delete_only_elapsed_attempts(
        self,
    ) -> None:
        """Invoking the command applies the same service policy."""
        now = timezone.now()
        due = failed_attempt(resolved_at=now - timedelta(days=400))
        kept = failed_attempt(resolved_at=now - timedelta(days=10))

        call_command("purge_confirmation_attempts")

        assert not _exists(due)
        assert _exists(kept)
