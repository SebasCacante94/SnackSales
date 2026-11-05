"""The Sale Confirmation Attempt: integrity, lock and idempotency (ticket 06).

A keyed confirmation is no longer just a unique key on ``Sale``: it carries an
operational ``SaleConfirmationAttempt`` (ADR 0017) whose row lock is the first
database operation of the sale transaction. The attempt is the mutex that
serializes retries, the record recovery reads after a lost response, and the
place where ``confirmed``/``failed`` become durable facts. It stores no
client, lines, prices or totals and is never a draft Sale.

The database is part of the contract here: state/sale and state/resolution are
single ``CheckConstraint``s with OR alternatives, presentation and
acknowledgment have their own terminal-state rules, the timestamp order is
enforced, and a composite foreign key binds a confirmed attempt to its Sale's
actor and key. Those are asserted with direct writes, because a hand-written
row is exactly what the constraints exist to refuse.

Concurrency is exercised on the real test database with two connections: one
holds the attempt lock while recovery asks for it, and the answer must be
"in progress", never "failed".
"""

from __future__ import annotations

import threading
from datetime import datetime, timedelta
from typing import cast

import pytest
from django.db import IntegrityError, connections, transaction
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import User
from apps.accounts.tests.factories import AdministratorFactory, VendorFactory
from apps.audit.models import AuditLog
from apps.customers.models import Client
from apps.customers.services import deactivate_client
from apps.customers.tests.factories import ClientFactory
from apps.inventory.models import EntryOrigin, StockMovement
from apps.inventory.services import activate_stock_control, register_entry
from apps.pricing.services import add_pricelist_item
from apps.pricing.tests.factories import default_price_list
from apps.products.models import Product
from apps.products.tests.factories import ProductFactory
from apps.sales.exceptions import (
    ConfirmationAttemptFailedError,
    ConfirmationAttemptNotOwnedError,
    ConfirmationAttemptRequiredError,
)
from apps.sales.models import (
    CONFIRMATION_ATTEMPT_LEASE,
    Receipt,
    ReceiptSequence,
    Sale,
    SaleConfirmationAttempt,
)
from apps.sales.services import (
    ATTEMPT_FAILURE_DOMAIN_REJECTION,
    ATTEMPT_FAILURE_LEASE_EXPIRED,
    begin_confirmation_attempt,
    fail_confirmation_attempt,
    recover_confirmation_attempt,
    register_sale,
)
from apps.sales.tests.armed_cart import arm_sale_cart
from apps.sales.tests.factories import (
    SaleConfirmationAttemptFactory,
    SaleFactory,
)
from apps.sales.views import SESSION_CART_KEY

pytestmark = pytest.mark.django_db

#: One whole key a test can use when it does not care about the value.
A_KEY = "confirmation-key"


def _priced_scenario() -> tuple[User, Client, Product]:
    """Return a Vendor, a Client and a Product sellable at 1500 COP."""
    vendor = cast(User, VendorFactory())
    client = cast(Client, ClientFactory(price_list=default_price_list()))
    product = cast(Product, ProductFactory())
    add_pricelist_item(client.price_list, product, 1500)
    return vendor, client, product


def _expire_attempt(attempt: SaleConfirmationAttempt) -> None:
    """Move the attempt's static claim window into the past.

    ``created_at`` and ``claimed_at`` move together so the timestamp-order
    constraint stays valid; only the lease has elapsed, which is exactly the
    state recovery is allowed to take over.
    """
    past = timezone.now() - timedelta(minutes=10)
    SaleConfirmationAttempt.objects.filter(pk=attempt.pk).update(
        created_at=past,
        claimed_at=past,
        lease_expires_at=past + CONFIRMATION_ATTEMPT_LEASE,
    )


def _just_before(instant: datetime) -> datetime:
    """Return an instant one second earlier, keeping chronology valid."""
    return instant - timedelta(seconds=1)


def _assert_update_violates(pk: object, **fields: object) -> None:
    """Assert the database refuses an UPDATE of one attempt.

    The savepoint keeps the surrounding test transaction usable after the
    expected integrity error, which is what lets one test check several
    refusal cases in sequence.
    """
    with pytest.raises(IntegrityError), transaction.atomic():
        SaleConfirmationAttempt.objects.filter(pk=pk).update(**fields)


class TestAttemptIsRequiredForKeyedConfirmation:
    """A key without its attempt is a contract violation, not a race."""

    def test_a_keyed_confirmation_without_an_attempt_should_write_nothing(self) -> None:
        """The rejection happens before the sale transaction opens."""
        vendor, client, product = _priced_scenario()

        with pytest.raises(ConfirmationAttemptRequiredError):
            register_sale(
                actor=vendor,
                client=client,
                items=[{"product": product, "quantity": 1}],
                idempotency_key=A_KEY,
            )

        assert not Sale.objects.exists()
        assert not SaleConfirmationAttempt.objects.exists()
        assert not Receipt.objects.exists()
        assert not ReceiptSequence.objects.exists()

    def test_a_keyless_call_should_still_register_a_sale(self) -> None:
        """Tests, seeds and internal automations keep the key-less path."""
        vendor, client, product = _priced_scenario()

        sale = register_sale(
            actor=vendor,
            client=client,
            items=[{"product": product, "quantity": 1}],
        )

        assert sale.pk is not None
        assert not SaleConfirmationAttempt.objects.exists()

    def test_another_actors_attempt_should_never_resolve_the_sale(self) -> None:
        """Actor scope is enforced before any Sale is touched."""
        vendor, client, product = _priced_scenario()
        other_vendor = cast(User, VendorFactory())
        begin_confirmation_attempt(actor=vendor, idempotency_key=A_KEY)

        with pytest.raises(ConfirmationAttemptNotOwnedError):
            register_sale(
                actor=other_vendor,
                client=client,
                items=[{"product": product, "quantity": 1}],
                idempotency_key=A_KEY,
            )

        assert not Sale.objects.exists()
        assert SaleConfirmationAttempt.objects.get().actor_id == vendor.pk


class TestAttemptLifecycle:
    """Creating, failing and recovering the operational record."""

    def test_begin_should_create_a_pending_attempt_with_a_static_lease(self) -> None:
        """Creation stamps the claim and leaves every resolution field empty."""
        vendor = cast(User, VendorFactory())

        attempt = begin_confirmation_attempt(actor=vendor, idempotency_key=A_KEY)

        assert attempt.status == SaleConfirmationAttempt.Status.PENDING
        assert attempt.sale_id is None
        assert attempt.actor_id == vendor.pk
        assert attempt.idempotency_key == A_KEY
        assert attempt.created_at == attempt.claimed_at
        assert (
            attempt.lease_expires_at - attempt.claimed_at == CONFIRMATION_ATTEMPT_LEASE
        )
        assert attempt.resolved_at is None
        assert attempt.presented_at is None
        assert attempt.acknowledged_at is None
        assert attempt.failure_code == ""

    def test_begin_should_resume_without_renewing_the_lease(self) -> None:
        """Two calls resolve to one row and one unchanged claim window."""
        vendor = cast(User, VendorFactory())
        first = begin_confirmation_attempt(actor=vendor, idempotency_key=A_KEY)

        second = begin_confirmation_attempt(actor=vendor, idempotency_key=A_KEY)

        assert second.pk == first.pk
        assert second.claimed_at == first.claimed_at
        assert second.lease_expires_at == first.lease_expires_at
        assert SaleConfirmationAttempt.objects.count() == 1

    def test_begin_should_reject_an_empty_key(self) -> None:
        """A confirmation always carries a non-empty key."""
        vendor = cast(User, VendorFactory())

        with pytest.raises(ConfirmationAttemptRequiredError):
            begin_confirmation_attempt(actor=vendor, idempotency_key="")

    def test_begin_should_reject_another_actors_key(self) -> None:
        """Resuming is actor-scoped; another User's key is not adopted."""
        vendor = cast(User, VendorFactory())
        other_vendor = cast(User, VendorFactory())
        begin_confirmation_attempt(actor=vendor, idempotency_key=A_KEY)

        with pytest.raises(ConfirmationAttemptNotOwnedError):
            begin_confirmation_attempt(actor=other_vendor, idempotency_key=A_KEY)

    def test_fail_should_reject_a_missing_attempt(self) -> None:
        """Failing a key that never began is a contract violation."""
        vendor = cast(User, VendorFactory())

        with pytest.raises(ConfirmationAttemptRequiredError):
            fail_confirmation_attempt(actor=vendor, idempotency_key=A_KEY)

    def test_fail_should_reject_another_actors_key(self) -> None:
        """Another User's attempt is never resolved through this one."""
        vendor = cast(User, VendorFactory())
        other_vendor = cast(User, VendorFactory())
        begin_confirmation_attempt(actor=vendor, idempotency_key=A_KEY)

        with pytest.raises(ConfirmationAttemptNotOwnedError):
            fail_confirmation_attempt(actor=other_vendor, idempotency_key=A_KEY)

        assert (
            SaleConfirmationAttempt.objects.get().status
            == SaleConfirmationAttempt.Status.PENDING
        )

    def test_fail_should_resolve_a_pending_attempt_once(self) -> None:
        """A second failure leaves the first resolution untouched."""
        vendor = cast(User, VendorFactory())
        attempt = begin_confirmation_attempt(actor=vendor, idempotency_key=A_KEY)

        failed = fail_confirmation_attempt(actor=vendor, idempotency_key=A_KEY)
        first_resolved_at = failed.resolved_at

        again = fail_confirmation_attempt(
            actor=vendor, idempotency_key=A_KEY, failure_code="another-code"
        )

        assert failed.status == SaleConfirmationAttempt.Status.FAILED
        assert failed.failure_code == ATTEMPT_FAILURE_DOMAIN_REJECTION
        assert first_resolved_at is not None
        assert again.status == SaleConfirmationAttempt.Status.FAILED
        assert again.resolved_at == first_resolved_at
        assert again.failure_code == ATTEMPT_FAILURE_DOMAIN_REJECTION
        assert attempt.sale_id is None

    def test_fail_should_not_downgrade_a_confirmed_attempt(self) -> None:
        """A confirmed Sale is proof; a losing request cannot erase it."""
        vendor, client, product = _priced_scenario()
        begin_confirmation_attempt(actor=vendor, idempotency_key=A_KEY)
        sale = register_sale(
            actor=vendor,
            client=client,
            items=[{"product": product, "quantity": 1}],
            idempotency_key=A_KEY,
        )

        attempt = fail_confirmation_attempt(actor=vendor, idempotency_key=A_KEY)

        assert attempt.status == SaleConfirmationAttempt.Status.CONFIRMED
        assert attempt.sale_id == sale.pk
        assert attempt.resolved_at is not None

    def test_fail_should_associate_a_visible_sale_instead_of_failing(self) -> None:
        """A committed Sale wins over a contradictory rejection signal."""
        vendor = cast(User, VendorFactory())
        client = ClientFactory(price_list=default_price_list())
        begin_confirmation_attempt(actor=vendor, idempotency_key=A_KEY)
        sale = SaleFactory(
            vendor=vendor,
            client=client,
            idempotency_key=A_KEY,
        )

        attempt = fail_confirmation_attempt(actor=vendor, idempotency_key=A_KEY)

        assert attempt.status == SaleConfirmationAttempt.Status.CONFIRMED
        assert attempt.sale_id == sale.pk

    def test_begin_should_return_an_existing_failed_attempt(self) -> None:
        """Resuming never resets a terminal state; the caller decides."""
        vendor = cast(User, VendorFactory())
        first = begin_confirmation_attempt(actor=vendor, idempotency_key=A_KEY)
        fail_confirmation_attempt(actor=vendor, idempotency_key=A_KEY)

        resumed = begin_confirmation_attempt(actor=vendor, idempotency_key=A_KEY)

        assert resumed.pk == first.pk
        assert resumed.status == SaleConfirmationAttempt.Status.FAILED

    def test_recover_should_return_none_for_another_actor(self) -> None:
        """Another User's attempt is indistinguishable from a missing one."""
        vendor = cast(User, VendorFactory())
        other_vendor = cast(User, VendorFactory())
        begin_confirmation_attempt(actor=vendor, idempotency_key=A_KEY)

        assert (
            recover_confirmation_attempt(actor=other_vendor, idempotency_key=A_KEY)
            is None
        )

    def test_recover_should_report_in_progress_inside_the_lease(self) -> None:
        """A live pending attempt is not an outcome yet."""
        vendor = cast(User, VendorFactory())
        begin_confirmation_attempt(actor=vendor, idempotency_key=A_KEY)

        recovery = recover_confirmation_attempt(actor=vendor, idempotency_key=A_KEY)

        assert recovery is not None
        assert recovery.outcome == "in_progress"
        assert recovery.sale is None
        assert recovery.attempt.status == SaleConfirmationAttempt.Status.PENDING

    def test_recover_should_fail_an_expired_attempt_without_a_sale(self) -> None:
        """After the lease, no visible Sale means the attempt failed."""
        vendor = cast(User, VendorFactory())
        attempt = begin_confirmation_attempt(actor=vendor, idempotency_key=A_KEY)
        _expire_attempt(attempt)

        recovery = recover_confirmation_attempt(actor=vendor, idempotency_key=A_KEY)

        assert recovery is not None
        assert recovery.outcome == "failed"
        recovery.attempt.refresh_from_db()
        assert recovery.attempt.status == SaleConfirmationAttempt.Status.FAILED
        assert recovery.attempt.failure_code == ATTEMPT_FAILURE_LEASE_EXPIRED
        assert recovery.attempt.resolved_at is not None

    def test_recover_should_confirm_a_visible_sale_of_a_pending_attempt(self) -> None:
        """A committed Sale is associated without writing stock or receipt."""
        vendor = cast(User, VendorFactory())
        client = ClientFactory(price_list=default_price_list())
        begin_confirmation_attempt(actor=vendor, idempotency_key=A_KEY)
        sale = SaleFactory(
            vendor=vendor,
            client=client,
            idempotency_key=A_KEY,
        )

        recovery = recover_confirmation_attempt(actor=vendor, idempotency_key=A_KEY)

        assert recovery is not None
        assert recovery.outcome == "confirmed"
        assert recovery.sale is not None
        assert recovery.sale.pk == sale.pk
        recovery.attempt.refresh_from_db()
        assert recovery.attempt.status == SaleConfirmationAttempt.Status.CONFIRMED
        assert recovery.attempt.sale_id == sale.pk
        assert not Receipt.objects.exists()
        assert not StockMovement.objects.exists()

    def test_recover_should_answer_an_already_confirmed_attempt(self) -> None:
        """Once confirmed, recovery returns the associated Sale."""
        vendor, client, product = _priced_scenario()
        begin_confirmation_attempt(actor=vendor, idempotency_key=A_KEY)
        sale = register_sale(
            actor=vendor,
            client=client,
            items=[{"product": product, "quantity": 1}],
            idempotency_key=A_KEY,
        )

        recovery = recover_confirmation_attempt(actor=vendor, idempotency_key=A_KEY)

        assert recovery is not None
        assert recovery.outcome == "confirmed"
        assert recovery.sale is not None
        assert recovery.sale.pk == sale.pk

    def test_recover_should_answer_an_already_failed_attempt(self) -> None:
        """A failed attempt stays failed and reports no Sale."""
        vendor = cast(User, VendorFactory())
        begin_confirmation_attempt(actor=vendor, idempotency_key=A_KEY)
        fail_confirmation_attempt(actor=vendor, idempotency_key=A_KEY)

        recovery = recover_confirmation_attempt(actor=vendor, idempotency_key=A_KEY)

        assert recovery is not None
        assert recovery.outcome == "failed"
        assert recovery.sale is None


class TestRegisterSaleAttemptIntegration:
    """The attempt and the Sale commit or roll back as one unit."""

    def test_a_successful_confirmation_should_confirm_the_attempt(self) -> None:
        """The Sale and its confirmed attempt land in the same commit."""
        vendor, client, product = _priced_scenario()
        begin_confirmation_attempt(actor=vendor, idempotency_key=A_KEY)

        sale = register_sale(
            actor=vendor,
            client=client,
            items=[{"product": product, "quantity": 2}],
            idempotency_key=A_KEY,
        )

        attempt = SaleConfirmationAttempt.objects.get()
        assert attempt.status == SaleConfirmationAttempt.Status.CONFIRMED
        assert attempt.sale_id == sale.pk
        assert attempt.resolved_at is not None

    def test_a_rollback_should_leave_the_attempt_pending(self) -> None:
        """If the sale transaction rolls back, the attempt is still open."""
        vendor, client, product = _priced_scenario()
        begin_confirmation_attempt(actor=vendor, idempotency_key=A_KEY)

        with transaction.atomic():
            register_sale(
                actor=vendor,
                client=client,
                items=[{"product": product, "quantity": 1}],
                idempotency_key=A_KEY,
            )
            transaction.set_rollback(True)

        assert not Sale.objects.exists()
        assert not Receipt.objects.exists()
        assert not ReceiptSequence.objects.exists()
        attempt = SaleConfirmationAttempt.objects.get()
        assert attempt.status == SaleConfirmationAttempt.Status.PENDING
        assert attempt.sale_id is None
        assert attempt.resolved_at is None

    def test_a_failed_attempt_should_block_every_sale_under_its_key(self) -> None:
        """No Sale may appear after a takeover declared the attempt failed."""
        vendor, client, product = _priced_scenario()
        begin_confirmation_attempt(actor=vendor, idempotency_key=A_KEY)
        fail_confirmation_attempt(actor=vendor, idempotency_key=A_KEY)

        with pytest.raises(ConfirmationAttemptFailedError):
            register_sale(
                actor=vendor,
                client=client,
                items=[{"product": product, "quantity": 1}],
                idempotency_key=A_KEY,
            )

        assert not Sale.objects.exists()
        assert SaleConfirmationAttempt.objects.get().status == (
            SaleConfirmationAttempt.Status.FAILED
        )

    def test_a_late_original_should_abort_after_lease_takeover(self) -> None:
        """Recovery failed it after the lease; the late call creates nothing."""
        vendor, client, product = _priced_scenario()
        attempt = begin_confirmation_attempt(actor=vendor, idempotency_key=A_KEY)
        _expire_attempt(attempt)
        recovery = recover_confirmation_attempt(actor=vendor, idempotency_key=A_KEY)
        assert recovery is not None
        assert recovery.outcome == "failed"

        with pytest.raises(ConfirmationAttemptFailedError):
            register_sale(
                actor=vendor,
                client=client,
                items=[{"product": product, "quantity": 1}],
                idempotency_key=A_KEY,
            )

        assert not Sale.objects.exists()

    def test_a_replay_should_not_duplicate_stock_receipt_sequence_or_audit(
        self,
    ) -> None:
        """The confirmed attempt returns the Sale before any write happens."""
        admin = cast(User, AdministratorFactory())
        vendor, client, product = _priced_scenario()
        level = activate_stock_control(product, count=10, actor=admin)
        begin_confirmation_attempt(actor=vendor, idempotency_key=A_KEY)
        items = [{"product": product, "quantity": 3}]

        first = register_sale(
            actor=vendor,
            client=client,
            items=items,
            idempotency_key=A_KEY,
        )
        second = register_sale(
            actor=vendor,
            client=client,
            items=items,
            idempotency_key=A_KEY,
        )

        assert first.pk == second.pk
        level.refresh_from_db()
        assert level.quantity == 7
        assert (
            StockMovement.objects.filter(
                product=product, kind=StockMovement.Kind.SALE
            ).count()
            == 1
        )
        assert Receipt.objects.count() == 1
        assert ReceiptSequence.objects.get().last_number == 1
        assert (
            AuditLog.objects.filter(action=AuditLog.Action.SALE_REGISTERED).count() == 1
        )


class TestDatabaseConstraints:
    """Impossible attempt rows are refused by the database itself."""

    def test_a_pending_attempt_should_not_carry_a_sale(self) -> None:
        """``pending`` is defined as no Sale."""
        vendor = cast(User, VendorFactory())
        attempt = SaleConfirmationAttemptFactory(actor=vendor, idempotency_key=A_KEY)
        sale = SaleFactory(vendor=vendor, idempotency_key=A_KEY)

        _assert_update_violates(attempt.pk, sale=sale)

    def test_a_confirmed_attempt_should_require_a_sale(self) -> None:
        """``confirmed`` without its Sale is not a state."""
        now = timezone.now()
        with pytest.raises(IntegrityError), transaction.atomic():
            SaleConfirmationAttemptFactory(
                idempotency_key=A_KEY,
                created_at=_just_before(now),
                status=SaleConfirmationAttempt.Status.CONFIRMED,
                resolved_at=now,
            )

    def test_a_failed_attempt_should_not_carry_a_sale(self) -> None:
        """``failed`` never has a Sale, even when one exists for the actor."""
        vendor = cast(User, VendorFactory())
        attempt = SaleConfirmationAttemptFactory(actor=vendor, idempotency_key=A_KEY)
        sale = SaleFactory(vendor=vendor, idempotency_key=A_KEY)

        _assert_update_violates(
            attempt.pk,
            status=SaleConfirmationAttempt.Status.FAILED,
            sale=sale,
            resolved_at=timezone.now(),
        )

    def test_a_pending_attempt_should_not_be_resolved(self) -> None:
        """Resolution belongs to terminal states only."""
        attempt = SaleConfirmationAttemptFactory(idempotency_key=A_KEY)

        _assert_update_violates(attempt.pk, resolved_at=timezone.now())

    def test_a_terminal_attempt_should_require_resolution(self) -> None:
        """A terminal state without ``resolved_at`` is refused."""
        vendor = cast(User, VendorFactory())
        sale = SaleFactory(vendor=vendor, idempotency_key=A_KEY)

        with pytest.raises(IntegrityError), transaction.atomic():
            SaleConfirmationAttemptFactory(
                actor=vendor,
                idempotency_key=A_KEY,
                status=SaleConfirmationAttempt.Status.CONFIRMED,
                sale=sale,
            )

    def test_a_pending_attempt_should_not_be_presented(self) -> None:
        """Presentation is a terminal-state event."""
        attempt = SaleConfirmationAttemptFactory(idempotency_key=A_KEY)

        _assert_update_violates(attempt.pk, presented_at=timezone.now())

    def test_presentation_before_resolution_should_be_refused(self) -> None:
        """The server cannot present a result before resolving it."""
        vendor = cast(User, VendorFactory())
        sale = SaleFactory(vendor=vendor, idempotency_key=A_KEY)
        now = timezone.now()
        attempt = SaleConfirmationAttemptFactory(
            actor=vendor,
            idempotency_key=A_KEY,
            created_at=_just_before(now),
            status=SaleConfirmationAttempt.Status.CONFIRMED,
            sale=sale,
            resolved_at=now,
        )

        _assert_update_violates(attempt.pk, presented_at=now - timedelta(seconds=1))

    def test_acknowledgment_without_presentation_should_be_refused(self) -> None:
        """Acknowledgment is only possible after the result was presented."""
        vendor = cast(User, VendorFactory())
        sale = SaleFactory(vendor=vendor, idempotency_key=A_KEY)
        now = timezone.now()
        attempt = SaleConfirmationAttemptFactory(
            actor=vendor,
            idempotency_key=A_KEY,
            created_at=_just_before(now),
            status=SaleConfirmationAttempt.Status.CONFIRMED,
            sale=sale,
            resolved_at=now,
        )

        _assert_update_violates(attempt.pk, acknowledged_at=now + timedelta(seconds=1))

    def test_acknowledgment_before_presentation_should_be_refused(self) -> None:
        """The acknowledgment can never predate what it acknowledges."""
        vendor = cast(User, VendorFactory())
        sale = SaleFactory(vendor=vendor, idempotency_key=A_KEY)
        now = timezone.now()
        attempt = SaleConfirmationAttemptFactory(
            actor=vendor,
            idempotency_key=A_KEY,
            created_at=_just_before(now),
            status=SaleConfirmationAttempt.Status.CONFIRMED,
            sale=sale,
            resolved_at=now,
            presented_at=now,
        )

        _assert_update_violates(attempt.pk, acknowledged_at=now - timedelta(seconds=1))

    def test_claim_before_creation_should_be_refused(self) -> None:
        """``created_at <= claimed_at`` is enforced."""
        attempt = SaleConfirmationAttemptFactory(idempotency_key=A_KEY)

        _assert_update_violates(
            attempt.pk, claimed_at=attempt.created_at - timedelta(seconds=1)
        )

    def test_a_lease_not_after_the_claim_should_be_refused(self) -> None:
        """``claimed_at < lease_expires_at`` is enforced, not assumed."""
        attempt = SaleConfirmationAttemptFactory(idempotency_key=A_KEY)

        _assert_update_violates(attempt.pk, lease_expires_at=attempt.claimed_at)

    def test_resolution_before_creation_should_be_refused(self) -> None:
        """``resolved_at >= created_at`` keeps chronology meaningful."""
        attempt = SaleConfirmationAttemptFactory(idempotency_key=A_KEY)

        _assert_update_violates(
            attempt.pk,
            status=SaleConfirmationAttempt.Status.FAILED,
            resolved_at=attempt.created_at - timedelta(seconds=1),
        )

    def test_duplicate_keys_should_be_refused(self) -> None:
        """The key is globally unique on the attempt too."""
        SaleConfirmationAttemptFactory(idempotency_key=A_KEY)

        with pytest.raises(IntegrityError), transaction.atomic():
            SaleConfirmationAttemptFactory(idempotency_key=A_KEY)

    def test_two_attempts_should_not_share_a_sale(self) -> None:
        """The attempt-to-Sale relation is one-to-one."""
        vendor = cast(User, VendorFactory())
        sale = SaleFactory(vendor=vendor, idempotency_key=A_KEY)
        now = timezone.now()
        first = SaleConfirmationAttemptFactory(
            actor=vendor,
            idempotency_key=A_KEY,
            created_at=_just_before(now),
            status=SaleConfirmationAttempt.Status.CONFIRMED,
            sale=sale,
            resolved_at=now,
        )
        second = SaleConfirmationAttemptFactory(
            actor=vendor,
            idempotency_key="second-key",
        )

        _assert_update_violates(
            second.pk,
            status=SaleConfirmationAttempt.Status.CONFIRMED,
            sale=first.sale,
            resolved_at=timezone.now(),
        )

    def test_a_different_actor_should_not_be_linked_to_the_sale(self) -> None:
        """The composite key pins the attempt's actor to the Sale's vendor."""
        vendor = cast(User, VendorFactory())
        other_vendor = cast(User, VendorFactory())
        sale = SaleFactory(vendor=vendor, idempotency_key=A_KEY)
        attempt = SaleConfirmationAttemptFactory(
            actor=other_vendor,
            idempotency_key=A_KEY,
        )

        _assert_update_violates(
            attempt.pk,
            status=SaleConfirmationAttempt.Status.CONFIRMED,
            sale=sale,
            resolved_at=timezone.now(),
        )

    def test_a_different_key_should_not_be_linked_to_the_sale(self) -> None:
        """The composite key also pins the attempt's key to the Sale's key."""
        vendor = cast(User, VendorFactory())
        sale = SaleFactory(vendor=vendor, idempotency_key="sale-key")
        attempt = SaleConfirmationAttemptFactory(
            actor=vendor,
            idempotency_key=A_KEY,
        )

        _assert_update_violates(
            attempt.pk,
            status=SaleConfirmationAttempt.Status.CONFIRMED,
            sale=sale,
            resolved_at=timezone.now(),
        )

    def test_a_matching_actor_and_key_should_link_the_sale(self) -> None:
        """The same key and actor satisfy the composite foreign key."""
        vendor = cast(User, VendorFactory())
        sale = SaleFactory(vendor=vendor, idempotency_key=A_KEY)
        attempt = SaleConfirmationAttemptFactory(
            actor=vendor,
            idempotency_key=A_KEY,
        )

        SaleConfirmationAttempt.objects.filter(pk=attempt.pk).update(
            status=SaleConfirmationAttempt.Status.CONFIRMED,
            sale=sale,
            resolved_at=timezone.now(),
        )

        attempt.refresh_from_db()
        assert attempt.sale_id == sale.pk


class TestConfirmationThroughHttp:
    """The normal HTTP flow always creates and resolves its attempt."""

    def test_a_confirmation_should_leave_a_confirmed_attempt(self) -> None:
        """The receipt's Sale and the attempt are linked after success."""
        setup = arm_sale_cart()
        key = setup.cart["idempotency_key"]

        response = setup.confirm()

        sale = Sale.objects.get()
        attempt = SaleConfirmationAttempt.objects.get()
        assert response["Location"] == reverse("sales:created", args=[sale.pk])
        assert attempt.idempotency_key == key
        assert attempt.actor_id == setup.user.pk
        assert attempt.status == SaleConfirmationAttempt.Status.CONFIRMED
        assert attempt.sale_id == sale.pk
        assert attempt.resolved_at is not None

    def test_a_definitive_rejection_should_fail_the_attempt(self) -> None:
        """Insufficient stock fails the attempt and the retry starts a new one."""
        setup = arm_sale_cart(units=2)
        admin = cast(User, AdministratorFactory())
        activate_stock_control(setup.product, count=1, actor=admin)
        stale_key = setup.cart["idempotency_key"]

        rejected = setup.confirm()

        assert rejected["Location"] == reverse("sales:create")
        assert not Sale.objects.exists()
        attempt = SaleConfirmationAttempt.objects.get(idempotency_key=stale_key)
        assert attempt.status == SaleConfirmationAttempt.Status.FAILED
        assert attempt.failure_code == ATTEMPT_FAILURE_DOMAIN_REJECTION
        assert attempt.resolved_at is not None
        assert attempt.sale_id is None
        assert setup.cart["idempotency_key"] != stale_key

        register_entry(
            setup.product,
            quantity=10,
            origin=EntryOrigin.GENERAL,
            actor=admin,
        )
        accepted = setup.confirm()

        sale = Sale.objects.get()
        assert accepted["Location"] == reverse("sales:created", args=[sale.pk])
        assert SaleConfirmationAttempt.objects.count() == 2
        confirmed = SaleConfirmationAttempt.objects.get(
            status=SaleConfirmationAttempt.Status.CONFIRMED
        )
        assert confirmed.sale_id == sale.pk
        setup.product.stock_level.refresh_from_db()
        assert setup.product.stock_level.quantity == 9
        assert ReceiptSequence.objects.get().last_number == 1

    def test_an_inactive_client_rejection_should_fail_and_drop_the_cart(self) -> None:
        """No Sale, a failed attempt and no cart left to retry by accident."""
        setup = arm_sale_cart()
        key = setup.cart["idempotency_key"]
        deactivate_client(setup.client_obj)

        response = setup.confirm()

        assert response["Location"] == reverse("sales:create")
        assert not Sale.objects.exists()
        assert SESSION_CART_KEY not in setup.session
        attempt = SaleConfirmationAttempt.objects.get(idempotency_key=key)
        assert attempt.status == SaleConfirmationAttempt.Status.FAILED
        assert attempt.sale_id is None

    def test_a_confirmation_on_a_failed_attempt_should_rekey_without_selling(
        self,
    ) -> None:
        """A failed key never auto-registers; the next tap is a new attempt.

        This is what keeps two concurrent retries of a failed key from each
        minting a private key and creating two Sales: the confirmation that
        meets ``failed`` reports it and retires the key, and only a later
        explicit confirmation starts a fresh attempt.
        """
        setup = arm_sale_cart()
        stale_key = setup.cart["idempotency_key"]
        begin_confirmation_attempt(actor=setup.user, idempotency_key=stale_key)
        fail_confirmation_attempt(actor=setup.user, idempotency_key=stale_key)

        response = setup.confirm()

        assert response["Location"] == reverse("sales:create")
        assert not Sale.objects.exists()
        assert setup.cart["idempotency_key"] != stale_key
        attempt = SaleConfirmationAttempt.objects.get()
        assert attempt.status == SaleConfirmationAttempt.Status.FAILED
        body = setup.http.get(response["Location"]).content.decode()
        assert "declarado fallido" in body


class TestAttemptLockAcrossConnections:
    """The row lock is the mutex; recovery must never guess failure."""

    @pytest.mark.django_db(transaction=True)
    def test_recovery_should_not_fail_a_locked_attempt_after_its_lease(self) -> None:
        """Lock unavailable means "in progress"; only the unlock can fail it."""
        SaleConfirmationAttempt.objects.all().delete()
        vendor = cast(User, VendorFactory())
        attempt = begin_confirmation_attempt(actor=vendor, idempotency_key=A_KEY)
        _expire_attempt(attempt)

        locked = threading.Event()
        release = threading.Event()
        errors: list[BaseException] = []

        def hold_lock() -> None:
            connections.close_all()
            try:
                with transaction.atomic():
                    SaleConfirmationAttempt.objects.select_for_update().get(
                        pk=attempt.pk
                    )
                    locked.set()
                    assert release.wait(timeout=30)
            except BaseException as exc:  # pragma: no cover - unexpected
                errors.append(exc)
            finally:
                connections.close_all()

        holder = threading.Thread(target=hold_lock)
        holder.start()
        try:
            assert locked.wait(timeout=30)
            while_locked = recover_confirmation_attempt(
                actor=vendor, idempotency_key=A_KEY
            )
        finally:
            release.set()
            holder.join(timeout=30)

        assert not errors
        assert not holder.is_alive()
        assert while_locked is not None
        assert while_locked.outcome == "in_progress"
        attempt.refresh_from_db()
        assert attempt.status == SaleConfirmationAttempt.Status.PENDING

        after_unlock = recover_confirmation_attempt(actor=vendor, idempotency_key=A_KEY)

        assert after_unlock is not None
        assert after_unlock.outcome == "failed"
        attempt.refresh_from_db()
        assert attempt.status == SaleConfirmationAttempt.Status.FAILED
        assert attempt.failure_code == ATTEMPT_FAILURE_LEASE_EXPIRED

        SaleConfirmationAttempt.objects.all().delete()
