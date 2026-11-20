"""Cancellation restitution against the stock ledger (ADR 0021, ticket 01).

Cancelling a Sale is, from the inventory's point of view, removing every line
of it: the units the Sale still has deducted in the control generation in force
walk back into the warehouse as one positive ``sale_cancellation`` movement per
Product, computed as ``max(0, pending)`` from the immutable ledger. The act is
terminal, atomic and idempotent, never restitutes a closed generation and never
creates deferred debt for a Product whose control is inactive.

The world is always built through the sanctioned seams - ``register_sale``,
``activate_stock_control`` and the service under test - because a
``StockLevel`` without its bridging movement or a Sale without its receipt is
not a state the system can produce. The double-cancellation case runs against
real PostgreSQL over two connections, like the receipt-numbering and
quota-race seams it mirrors.
"""

from __future__ import annotations

from threading import Barrier, Thread
from typing import cast

import pytest
from django.db import OperationalError, connections
from django.test import Client as HttpClient
from django.urls import reverse

from apps.accounts.models import User
from apps.accounts.permissions import sync_permission_catalog
from apps.accounts.tests.factories import AdministratorFactory, VendorFactory
from apps.audit.models import AuditLog
from apps.customers.models import Client
from apps.customers.tests.factories import ClientFactory
from apps.inventory.exceptions import (
    EntryCurrentGenerationSaleError,
    PriorGenerationReturnError,
    SaleReturnExceedsPendingError,
    StockContentionError,
)
from apps.inventory.models import (
    ConsistencyVerdict,
    EntryOrigin,
    StockLevel,
    StockMovement,
)
from apps.inventory.services import (
    activate_stock_control,
    check_stock_consistency,
    deactivate_stock_control,
    pending_deduction,
    record_sale_return,
    register_entry,
    sale_linked_entry_quota,
)
from apps.inventory.tests.ledger_support import seed_historical_restock
from apps.products.models import Product
from apps.products.tests.factories import ProductFactory
from apps.sales.exceptions import (
    InvalidCancellationReasonError,
    SaleNotOwnedByVendorError,
)
from apps.sales.models import Sale, SaleItem
from apps.sales.services import cancel_sale, modify_sale
from apps.sales.tests.sale_setup import register_sale_with_lines
from tests.markup import form_opening_tag, page_body

pytestmark = pytest.mark.django_db

REASON = Sale.CancellationReason.VENTA_DUPLICADA
CANCELLATION = StockMovement.Kind.SALE_CANCELLATION
#: Literal on purpose: the ticket and ADR pin this exact copy, so importing
#: ``CANCELLATION_CONTENTION_MESSAGE`` would let a wording drift still pass.
CONTENTION_MESSAGE = (
    "No se pudo anular la venta porque el inventario está siendo modificado. "
    "Intenta de nuevo."
)


class _ContentionCauseError(Exception):
    """Minimal psycopg-like error carrying the lock-timeout SQLSTATE."""

    sqlstate = "55P03"


def _force_stock_contention(monkeypatch: pytest.MonkeyPatch) -> None:
    """Make the next stock lock fail with a lock-timeout-shaped error."""

    def _contended(_product_ids: list[object]) -> list[StockLevel]:
        try:
            raise _ContentionCauseError("lock not available")
        except _ContentionCauseError as exc:
            raise OperationalError("lock timeout") from exc

    monkeypatch.setattr("apps.inventory.services._acquire_stock_locks", _contended)


def _administrator() -> User:
    """Return a persisted business Administrator."""
    return cast(User, AdministratorFactory())


def _vendor() -> User:
    """Return a persisted Vendor holding the base group."""
    return cast(User, VendorFactory())


def _controlled_sale(
    *,
    quantity: int = 3,
    stock: int = 10,
    administrator: User | None = None,
    vendor: User | None = None,
) -> tuple[User, User, Client, Product, Sale, StockLevel]:
    """Return a controlled Product and a registered Sale that deducted it."""
    admin = administrator or _administrator()
    seller = vendor or _vendor()
    client = cast(Client, ClientFactory())
    product = cast(Product, ProductFactory(name="Papas Limón"))
    level = activate_stock_control(product, count=stock, actor=admin)
    sale = register_sale_with_lines(
        actor=seller,
        client=client,
        lines=[(product, quantity, 1500)],
    )
    return admin, seller, client, product, sale, level


class TestCancellationRestitution:
    """What a cancellation writes, and what it deliberately never writes."""

    def test_cancel_when_one_line_has_pending_should_restitute_it_once(self) -> None:
        """One movement, with the Sale, actor, generation, balance and next seq."""
        _admin, vendor, _client, product, sale, level = _controlled_sale()
        level.refresh_from_db()
        assert level.quantity == 7
        assert pending_deduction(sale, product) == 3

        cancel_sale(sale=sale, actor=vendor, reason=REASON)

        level.refresh_from_db()
        assert level.quantity == 10
        movements = StockMovement.objects.filter(product=product, kind=CANCELLATION)
        assert movements.count() == 1
        movement = movements.get()
        assert movement.delta == 3
        assert movement.balance_after == 10
        assert movement.sale_id == sale.pk
        assert movement.actor_id == vendor.pk
        assert movement.control_generation == level.control_generation
        assert movement.seq == 3
        assert movement.note == ""
        assert pending_deduction(sale, product) == 0
        assert not AuditLog.objects.filter(
            action=AuditLog.Action.SALE_CANCELLED,
            entity_id=sale.pk,
            field__startswith="stock",
        ).exists()
        assert (
            sum(
                StockMovement.objects.filter(product=product).values_list(
                    "delta", flat=True
                )
            )
            == level.quantity
        )

    def test_cancel_when_several_lines_have_pending_should_restitute_each(self) -> None:
        """A multi-line Sale writes one movement per Product, none for zero."""
        admin = _administrator()
        vendor = _vendor()
        client = cast(Client, ClientFactory())
        first = cast(Product, ProductFactory(name="Papas Limón"))
        second = cast(Product, ProductFactory(name="Papas Naturales"))
        first_level = activate_stock_control(first, count=10, actor=admin)
        second_level = activate_stock_control(second, count=10, actor=admin)
        sale = register_sale_with_lines(
            actor=vendor,
            client=client,
            lines=[(first, 3, 1500), (second, 4, 2000)],
        )
        record_sale_return(sale, second, quantity=4, actor=admin)
        assert pending_deduction(sale, second) == 0

        cancel_sale(sale=sale, actor=vendor, reason=REASON)

        cancellation = StockMovement.objects.get(sale=sale, kind=CANCELLATION)
        assert cancellation.product_id == first.pk
        assert cancellation.delta == 3
        assert not StockMovement.objects.filter(
            sale=sale, product=second, kind=CANCELLATION
        ).exists()
        first_level.refresh_from_db()
        second_level.refresh_from_db()
        assert first_level.quantity == 10
        assert second_level.quantity == 10

    def test_cancel_when_sale_was_modified_should_restitute_the_net_pending(
        self,
    ) -> None:
        """The edit's own movement already restocked the removed units."""
        _admin, vendor, _client, product, sale, level = _controlled_sale(quantity=5)
        item = SaleItem.objects.get(sale=sale, product=product)
        modify_sale(
            sale=sale,
            actor=vendor,
            items=[{"item": item, "product": None, "quantity": 2}],
        )
        assert pending_deduction(sale, product) == 2

        cancel_sale(sale=sale, actor=vendor, reason=REASON)

        movement = StockMovement.objects.get(sale=sale, kind=CANCELLATION)
        assert movement.delta == 2
        level.refresh_from_db()
        assert level.quantity == 10

    def test_cancel_after_a_capped_reduction_should_write_no_movement(self) -> None:
        """A reduction that already spent the pending leaves nothing to restitute.

        The return consumed most of the pending and the capped reduction
        applied the last unit, so the cancellation finds a pending of zero
        and writes no second movement (AC-24). The linked-entry quota stays
        at zero, because the deduction belonged to the generation in force.
        """
        admin, vendor, _client, product, sale, level = _controlled_sale(quantity=5)
        record_sale_return(sale, product, quantity=4, actor=admin)
        item = SaleItem.objects.get(sale=sale, product=product)
        modify_sale(
            sale=sale,
            actor=vendor,
            items=[{"item": item, "product": None, "quantity": 1}],
        )
        assert pending_deduction(sale, product) == 0
        level.refresh_from_db()
        assert level.quantity == 10

        cancel_sale(sale=sale, actor=vendor, reason=REASON)

        assert not StockMovement.objects.filter(sale=sale, kind=CANCELLATION).exists()
        level.refresh_from_db()
        assert level.quantity == 10
        assert sale_linked_entry_quota(sale, product) == 0
        assert Sale.objects.get(pk=sale.pk).status == Sale.Status.CANCELLED

    def test_cancel_when_sale_predates_control_should_write_no_movement(self) -> None:
        """The ledger, not the commercial quantity, decides the restitution."""
        admin = _administrator()
        vendor = _vendor()
        client = cast(Client, ClientFactory())
        product = cast(Product, ProductFactory(name="Papas Limón"))
        sale = register_sale_with_lines(
            actor=vendor, client=client, lines=[(product, 3, 1500)]
        )
        level = activate_stock_control(product, count=10, actor=admin)
        assert pending_deduction(sale, product) == 0

        cancel_sale(sale=sale, actor=vendor, reason=REASON)

        assert not StockMovement.objects.filter(sale=sale, kind=CANCELLATION).exists()
        level.refresh_from_db()
        assert level.quantity == 10

    def test_cancel_when_deduction_is_in_a_closed_generation_should_keep_its_quota(
        self,
    ) -> None:
        """The fresh activation count already re-established physical reality."""
        admin, vendor, _client, product, sale, _level = _controlled_sale()
        deactivate_stock_control(product, actor=admin)
        reopened = activate_stock_control(product, count=7, actor=admin)
        quota_before = sale_linked_entry_quota(sale, product)
        assert quota_before == 3

        cancel_sale(sale=sale, actor=vendor, reason=REASON)

        assert not StockMovement.objects.filter(sale=sale, kind=CANCELLATION).exists()
        reopened.refresh_from_db()
        assert reopened.quantity == 7
        assert sale_linked_entry_quota(sale, product) == quota_before
        with pytest.raises(PriorGenerationReturnError):
            record_sale_return(sale, product, quantity=1, actor=admin)

    def test_cancel_when_control_is_inactive_should_write_no_movement_or_debt(
        self,
    ) -> None:
        """A frozen Product accepts nothing at cancellation and nothing later."""
        admin, vendor, _client, product, sale, level = _controlled_sale()
        deactivate_stock_control(product, actor=admin)

        cancel_sale(sale=sale, actor=vendor, reason=REASON)

        level.refresh_from_db()
        assert level.quantity == 7
        assert not StockMovement.objects.filter(sale=sale, kind=CANCELLATION).exists()
        reopened = activate_stock_control(product, count=7, actor=admin)
        assert not StockMovement.objects.filter(sale=sale, kind=CANCELLATION).exists()
        assert pending_deduction(sale, product) == 0
        assert sale_linked_entry_quota(sale, product) == 3
        reopened.refresh_from_db()
        assert reopened.quantity == 7

    def test_cancel_when_sale_increased_in_a_new_generation_should_restitute_it(
        self,
    ) -> None:
        """A closed-generation deduction stays out; the new units come back."""
        admin, vendor, _client, product, sale, _level = _controlled_sale()
        deactivate_stock_control(product, actor=admin)
        reopened = activate_stock_control(product, count=7, actor=admin)
        item = SaleItem.objects.get(sale=sale, product=product)
        modify_sale(
            sale=sale,
            actor=vendor,
            items=[{"item": item, "product": None, "quantity": 5}],
        )
        assert pending_deduction(sale, product) == 2

        cancel_sale(sale=sale, actor=vendor, reason=REASON)

        movement = StockMovement.objects.get(sale=sale, kind=CANCELLATION)
        assert movement.delta == 2
        assert movement.control_generation == reopened.control_generation == 2
        reopened.refresh_from_db()
        assert reopened.quantity == 7
        assert sale_linked_entry_quota(sale, product) == 3

    def test_cancel_when_pending_is_negative_should_write_no_movement(self) -> None:
        """A historical over-restock is history: the cancellation writes zero.

        A positive ``sale_modification`` above the deduction can only come
        from the implementation before ADR 0021, so it is seeded directly
        instead of through the capped modification writer.
        """
        _admin, vendor, _client, product, sale, level = _controlled_sale()
        seed_historical_restock(sale, product, units=5, actor=vendor)
        assert pending_deduction(sale, product) == -2

        cancel_sale(sale=sale, actor=vendor, reason=REASON)

        assert not StockMovement.objects.filter(sale=sale, kind=CANCELLATION).exists()
        level.refresh_from_db()
        assert level.quantity == 12

    def test_cancel_with_a_historical_positive_modification_should_net_its_quota(
        self,
    ) -> None:
        """A pre-ADR-0021 over-restock is not rewritten; the entry quota nets it.

        H1 of the approved matrix: the Sale deducted 10 in a closed
        generation and a historical positive ``sale_modification`` in the
        current one already returned 5. The cancellation writes nothing
        because the current pending is -5, and the linked entry may re-enter
        only the 5 units the Sale still owes physically, so the total
        restituted never exceeds what was deducted.
        """
        admin = _administrator()
        vendor = _vendor()
        client = cast(Client, ClientFactory())
        product = cast(Product, ProductFactory(name="Papas Limón"))
        activate_stock_control(product, count=20, actor=admin)
        sale = register_sale_with_lines(
            actor=vendor, client=client, lines=[(product, 10, 1500)]
        )
        deactivate_stock_control(product, actor=admin)
        reopened = activate_stock_control(product, count=10, actor=admin)
        historical = seed_historical_restock(sale, product, units=5, actor=vendor)
        assert pending_deduction(sale, product) == -5
        assert sale_linked_entry_quota(sale, product) == 5

        cancel_sale(sale=sale, actor=vendor, reason=REASON)

        assert not StockMovement.objects.filter(sale=sale, kind=CANCELLATION).exists()
        reopened.refresh_from_db()
        assert reopened.quantity == 15
        assert sale_linked_entry_quota(sale, product) == 5

        register_entry(
            product,
            quantity=5,
            origin=EntryOrigin.SALE_RETURN,
            actor=admin,
            note="Devolución de la generación cerrada",
            sale=sale,
        )

        reopened.refresh_from_db()
        assert reopened.quantity == 20
        assert sale_linked_entry_quota(sale, product) == 0
        stored = StockMovement.objects.get(pk=historical.pk)
        assert stored.delta == 5
        assert stored.kind == StockMovement.Kind.SALE_MODIFICATION

    def test_cancel_when_stock_changed_after_registration_should_use_the_locked_balance(
        self,
    ) -> None:
        """The restitution starts from the balance read under the lock (AC-13)."""
        admin, vendor, _client, product, sale, level = _controlled_sale()
        register_entry(
            product,
            quantity=5,
            origin=EntryOrigin.GENERAL,
            actor=admin,
        )
        level.refresh_from_db()
        assert level.quantity == 12

        cancel_sale(sale=sale, actor=vendor, reason=REASON)

        movement = StockMovement.objects.get(sale=sale, kind=CANCELLATION)
        assert movement.balance_after == 15
        level.refresh_from_db()
        assert level.quantity == 15

    def test_cancel_when_generation_closes_should_not_inflate_the_linked_entry_quota(
        self,
    ) -> None:
        """The restitution nets the prior deduction once its generation closes.

        Membership in ``PENDING_DEDUCTION_KINDS`` is load-bearing (ADR 0021):
        if the cancellation row were outside the lifecycle formula, closing
        the generation would leave the Sale's prior deduction at the sold
        quantity and the linked entry could re-enter units already restituted.
        """
        admin, vendor, _client, product, sale, _level = _controlled_sale()
        cancel_sale(sale=sale, actor=vendor, reason=REASON)
        deactivate_stock_control(product, actor=admin)
        reopened = activate_stock_control(product, count=10, actor=admin)
        assert reopened.quantity == 10

        assert sale_linked_entry_quota(sale, product) == 0
        with pytest.raises(EntryCurrentGenerationSaleError):
            register_entry(
                product,
                quantity=1,
                origin=EntryOrigin.SALE_RETURN,
                actor=admin,
                note="Devolución de ruta",
                sale=sale,
            )

    @pytest.mark.parametrize(
        ("reason", "notes"),
        [
            ("porque_si", ""),
            (Sale.CancellationReason.OTHER, "   "),
        ],
    )
    def test_cancel_when_reason_is_invalid_should_leave_stock_untouched(
        self, reason: str, notes: str
    ) -> None:
        """The reason is validated before any stock lock or movement (§5.3)."""
        _admin, vendor, _client, _product, sale, level = _controlled_sale()

        with pytest.raises(InvalidCancellationReasonError):
            cancel_sale(sale=sale, actor=vendor, reason=reason, notes=notes)

        sale.refresh_from_db()
        assert sale.status == Sale.Status.ACTIVE
        assert sale.version == 1
        assert not StockMovement.objects.filter(kind=CANCELLATION).exists()
        level.refresh_from_db()
        assert level.quantity == 7

    def test_cancel_when_sale_is_already_cancelled_should_keep_the_stored_reason(
        self,
    ) -> None:
        """Idempotence: one restitution, one version bump, the stored reason."""
        _admin, vendor, _client, _product, sale, level = _controlled_sale()
        cancel_sale(sale=sale, actor=vendor, reason=REASON)
        audit_rows = AuditLog.objects.filter(
            action=AuditLog.Action.SALE_CANCELLED, entity_id=sale.pk
        ).count()
        assert audit_rows == 2
        stored = Sale.objects.get(pk=sale.pk)
        movement_id = StockMovement.objects.get(sale=sale, kind=CANCELLATION).pk

        cancel_sale(
            sale=stored,
            actor=vendor,
            reason=Sale.CancellationReason.ERROR_AL_REGISTRAR,
        )

        stored.refresh_from_db()
        assert stored.status == Sale.Status.CANCELLED
        assert stored.cancel_reason == REASON
        assert stored.version == 2
        assert StockMovement.objects.get(sale=sale, kind=CANCELLATION).pk == movement_id
        assert (
            AuditLog.objects.filter(
                action=AuditLog.Action.SALE_CANCELLED, entity_id=sale.pk
            ).count()
            == audit_rows
        )
        level.refresh_from_db()
        assert level.quantity == 10

    def test_cancel_when_vendor_does_not_own_the_sale_should_refuse_without_movement(
        self,
    ) -> None:
        """Ownership is judged in the service, before any stock is touched."""
        _admin, owner, _client, _product, sale, level = _controlled_sale()
        other_vendor = _vendor()

        with pytest.raises(SaleNotOwnedByVendorError):
            cancel_sale(sale=sale, actor=other_vendor, reason=REASON)

        sale.refresh_from_db()
        assert sale.status == Sale.Status.ACTIVE
        assert sale.version == 1
        assert not StockMovement.objects.filter(sale=sale, kind=CANCELLATION).exists()
        level.refresh_from_db()
        assert level.quantity == 7
        assert owner.pk == sale.vendor_id

    def test_cancel_when_administrator_cancels_any_sale_should_record_their_actor(
        self,
    ) -> None:
        """The all-scope path works and the movement names the Administrator."""
        admin, _vendor_owner, _client, _product, sale, level = _controlled_sale()

        cancel_sale(sale=sale, actor=admin, reason=REASON)

        movement = StockMovement.objects.get(sale=sale, kind=CANCELLATION)
        assert movement.actor_id == admin.pk
        level.refresh_from_db()
        assert level.quantity == 10

    def test_cancel_when_stock_lock_fails_should_roll_back_the_whole_cancellation(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A lock that cannot be taken leaves the Sale, ledger and audit intact."""
        _admin, vendor, _client, _product, sale, level = _controlled_sale()
        before = Sale.objects.get(pk=sale.pk)
        _force_stock_contention(monkeypatch)

        with pytest.raises(StockContentionError):
            cancel_sale(sale=sale, actor=vendor, reason=REASON)

        sale.refresh_from_db()
        assert sale.status == before.status
        assert sale.version == before.version
        assert sale.updated_at == before.updated_at
        assert not StockMovement.objects.filter(sale=sale, kind=CANCELLATION).exists()
        assert not AuditLog.objects.filter(
            action=AuditLog.Action.SALE_CANCELLED, entity_id=sale.pk
        ).exists()
        level.refresh_from_db()
        assert level.quantity == 7

    def test_cancel_should_leave_the_consistency_check_coherent(self) -> None:
        """The ledger and the balance still agree after the restitution."""
        admin, vendor, _client, product, sale, _level = _controlled_sale()

        cancel_sale(sale=sale, actor=vendor, reason=REASON)

        result = check_stock_consistency(product, actor=admin)
        assert result.verdict is ConsistencyVerdict.CONSISTENT
        assert result.stored_balance == 10
        assert result.ledger_sum == 10

    def test_record_sale_return_when_sale_was_cancelled_should_name_the_cancellation(
        self,
    ) -> None:
        """The current-generation return door is closed by the zero pending."""
        admin, vendor, _client, product, sale, _level = _controlled_sale()
        cancel_sale(sale=sale, actor=vendor, reason=REASON)

        with pytest.raises(SaleReturnExceedsPendingError) as excinfo:
            record_sale_return(sale, product, quantity=1, actor=admin)

        assert excinfo.value.pending == 0
        assert "la anulación ya restituyó sus unidades" in str(excinfo.value)
        assert not StockMovement.objects.filter(
            sale=sale, kind=StockMovement.Kind.SALE_RETURN
        ).exists()


class TestCancellationOverHttp:
    """The shared view keeps ownership and permission in the service."""

    def test_cancel_when_vendor_requests_a_foreign_sale_should_answer_404(
        self,
    ) -> None:
        """Exactly the service's ownership refusal, at the HTTP boundary."""
        _admin, _owner, _client, _product, sale, level = _controlled_sale()
        other_vendor = _vendor()
        http = HttpClient()
        http.force_login(other_vendor)

        response = http.post(
            reverse("sales:cancel", args=[sale.pk]), {"reason": REASON.value}
        )

        assert response.status_code == 404
        sale.refresh_from_db()
        assert sale.status == Sale.Status.ACTIVE
        assert not StockMovement.objects.filter(sale=sale, kind=CANCELLATION).exists()
        level.refresh_from_db()
        assert level.quantity == 7

    def test_cancel_when_administrator_uses_the_admin_route_should_record_their_actor(
        self,
    ) -> None:
        """The Administrator's canonical route cancels any Sale."""
        admin, _owner, _client, _product, sale, level = _controlled_sale()
        http = HttpClient()
        http.force_login(admin)

        response = http.post(
            reverse("sales:admin_cancel", args=[sale.pk]), {"reason": REASON.value}
        )

        assert response.status_code == 302
        sale.refresh_from_db()
        assert sale.status == Sale.Status.CANCELLED
        movement = StockMovement.objects.get(sale=sale, kind=CANCELLATION)
        assert movement.actor_id == admin.pk
        level.refresh_from_db()
        assert level.quantity == 10

    def test_cancel_when_stock_is_contended_over_http_should_answer_409(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A contention renders the full page with its exact retry message."""
        _admin, vendor, _client, _product, sale, level = _controlled_sale()
        before = Sale.objects.get(pk=sale.pk)
        http = HttpClient()
        http.force_login(vendor)
        _force_stock_contention(monkeypatch)
        url = reverse("sales:cancel", args=[sale.pk])

        response = http.post(url, {"reason": REASON.value})

        assert response.status_code == 409
        body = page_body(response.content.decode())
        form = form_opening_tag(body, url)
        assert CONTENTION_MESSAGE in body
        assert 'method="post"' in form
        assert 'hx-boost="false"' in form
        sale.refresh_from_db()
        assert sale.status == before.status
        assert sale.version == before.version
        assert sale.updated_at == before.updated_at
        assert not StockMovement.objects.filter(sale=sale, kind=CANCELLATION).exists()
        assert not AuditLog.objects.filter(
            action=AuditLog.Action.SALE_CANCELLED, entity_id=sale.pk
        ).exists()
        level.refresh_from_db()
        assert level.quantity == 7

    def test_cancel_when_contention_clears_should_restitute_once(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The retry is safe and restitutes exactly once once locks are free."""
        _admin, vendor, _client, _product, sale, level = _controlled_sale()
        http = HttpClient()
        http.force_login(vendor)
        _force_stock_contention(monkeypatch)

        contended = http.post(
            reverse("sales:cancel", args=[sale.pk]), {"reason": REASON.value}
        )
        assert contended.status_code == 409

        monkeypatch.undo()
        retried = http.post(
            reverse("sales:cancel", args=[sale.pk]), {"reason": REASON.value}
        )

        assert retried.status_code == 302
        sale.refresh_from_db()
        assert sale.status == Sale.Status.CANCELLED
        assert StockMovement.objects.filter(sale=sale, kind=CANCELLATION).count() == 1
        level.refresh_from_db()
        assert level.quantity == 10


@pytest.mark.django_db(transaction=True)
class TestConcurrentCancelation:
    """Two real connections cancel the same Sale: exactly one restitutes."""

    def test_cancel_when_two_connections_race_should_restitute_once(self) -> None:
        """The loser sees the cancelled state and writes nothing."""
        sync_permission_catalog()
        _admin, vendor, _client, product, sale, level = _controlled_sale()
        level.refresh_from_db()
        assert level.quantity == 7
        barrier = Barrier(2)
        unexpected: list[BaseException] = []

        def cancel() -> None:
            connections.close_all()
            try:
                barrier.wait()
                cancel_sale(
                    sale=Sale.objects.get(pk=sale.pk),
                    actor=vendor,
                    reason=REASON,
                )
            except BaseException as exc:  # pragma: no cover - unexpected
                unexpected.append(exc)
            finally:
                connections.close_all()

        threads = [Thread(target=cancel), Thread(target=cancel)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=60)

        assert not unexpected, f"unexpected failure (deadlock?): {unexpected}"
        assert not any(thread.is_alive() for thread in threads)
        assert StockMovement.objects.filter(sale=sale, kind=CANCELLATION).count() == 1
        assert StockMovement.objects.get(sale=sale, kind=CANCELLATION).delta == 3
        level.refresh_from_db()
        assert level.quantity == 10
        stored = Sale.objects.get(pk=sale.pk)
        assert stored.status == Sale.Status.CANCELLED
        assert stored.version == 2
        assert (
            AuditLog.objects.filter(
                action=AuditLog.Action.SALE_CANCELLED,
                entity_id=sale.pk,
                field="status",
            ).count()
            == 1
        )
        assert (
            sum(
                StockMovement.objects.filter(product=product).values_list(
                    "delta", flat=True
                )
            )
            == level.quantity
        )
