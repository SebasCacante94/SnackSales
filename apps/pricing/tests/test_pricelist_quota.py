"""Tests for the active PriceList quota rule.

At most ``MAX_ACTIVE_PRICELISTS`` lists may be active at once (the default
list counts toward the quota). This ceiling cannot be expressed as a
standard SQL constraint and is instead enforced in the services under a
transaction-scoped PostgreSQL advisory lock. The non-concurrency tests
verify the quota and the reactivation/creation interplay; the final test
exercises the lock itself with two threads racing to create at the edge of
the quota against the real test database.
"""

import threading
from collections import Counter

import pytest
from django.db import connections

from apps.pricing.exceptions import PriceListMaxActiveError
from apps.pricing.models import MAX_ACTIVE_PRICELISTS, PriceList
from apps.pricing.services import (
    activate_pricelist,
    create_pricelist,
    deactivate_pricelist,
)


class TestPriceListActiveQuota:
    """Tests for the maximum-active-lists rule."""

    def _fill_up_to_quota(self) -> None:
        """Create lists until exactly ``MAX_ACTIVE_PRICELISTS`` are active."""
        assert PriceList.objects.filter(is_active=True).count() == 1  # the default
        for i in range(1, MAX_ACTIVE_PRICELISTS):
            create_pricelist(name=f"Lista {i}")

    @pytest.mark.django_db
    def test_create_should_set_list_active(self) -> None:
        """A newly created list is active by default."""
        price_list = create_pricelist(name="Lista A")
        price_list.refresh_from_db()
        assert price_list.is_active is True

    @pytest.mark.django_db
    def test_four_extra_lists_should_be_allowed(self) -> None:
        """The default plus four more lists exactly fills the quota."""
        self._fill_up_to_quota()
        assert PriceList.objects.filter(is_active=True).count() == 5
        assert PriceList.objects.all().count() == 5
        assert PriceList.objects.get(is_default=True).is_active is True

    @pytest.mark.django_db
    def test_creating_over_the_quota_should_raise(self) -> None:
        """A list beyond the active ceiling must be rejected."""
        self._fill_up_to_quota()
        with pytest.raises(PriceListMaxActiveError):
            create_pricelist(name="Rebalse")
        assert PriceList.objects.all().count() == 5

    @pytest.mark.django_db
    def test_rejected_creation_should_persist_nothing(self) -> None:
        """A quota-rejected creation must leave no row behind."""
        self._fill_up_to_quota()
        with pytest.raises(PriceListMaxActiveError):
            create_pricelist(name="Rebalse")
        assert not PriceList.objects.filter(name="Rebalse").exists()

    @pytest.mark.django_db
    def test_quota_error_should_report_count_and_limit(self) -> None:
        """The exception carries the current active count and the limit."""
        self._fill_up_to_quota()
        with pytest.raises(PriceListMaxActiveError) as excinfo:
            create_pricelist(name="Rebalse")
        error = excinfo.value
        assert error.active_count == 5
        assert error.limit == 5
        message = str(error)
        assert "5" in message
        assert "activas" in message

    @pytest.mark.django_db
    def test_default_should_count_toward_quota(self) -> None:
        """The default list is active and consumes part of the quota."""
        assert PriceList.objects.filter(is_active=True).count() == 1
        self._fill_up_to_quota()
        assert PriceList.objects.filter(is_active=True).count() == MAX_ACTIVE_PRICELISTS

    @pytest.mark.django_db
    def test_deactivated_lists_should_not_count_toward_quota(self) -> None:
        """Inactive lists free their slot: 3 inactive no longer block."""
        assert PriceList.objects.filter(is_active=True).count() == 1
        first = create_pricelist(name="Primera")
        create_pricelist(name="Segunda")
        deactivate_pricelist(first)
        assert PriceList.objects.filter(is_active=True).count() == 2
        create_pricelist(name="Tercera")
        create_pricelist(name="Cuarta")
        create_pricelist(name="Quinta")
        assert PriceList.objects.filter(is_active=True).count() == 5
        with pytest.raises(PriceListMaxActiveError):
            create_pricelist(name="Rebalse")


class TestPriceListReactivationQuota:
    """Tests for reactivation interplay with the quota."""

    @pytest.mark.django_db
    def test_reactivate_when_room_available_should_succeed(self) -> None:
        """A slot freed by a deactivation can be filled by reactivating."""
        price_list = create_pricelist(name="Historica")
        deactivate_pricelist(price_list)
        activate_pricelist(price_list)
        price_list.refresh_from_db()
        assert price_list.is_active is True

    @pytest.mark.django_db
    def test_reactivate_when_quota_full_should_raise_and_stay_inactive(self) -> None:
        """Reactivation cannot push the active count over the ceiling."""
        price_list = create_pricelist(name="Historica")
        create_pricelist(name="Lista 1")
        create_pricelist(name="Lista 2")
        create_pricelist(name="Lista 3")
        assert PriceList.objects.filter(is_active=True).count() == 5
        deactivate_pricelist(price_list)
        assert PriceList.objects.filter(is_active=True).count() == 4
        create_pricelist(name="Nueva Llena")
        assert PriceList.objects.filter(is_active=True).count() == 5
        with pytest.raises(PriceListMaxActiveError):
            activate_pricelist(price_list)
        price_list.refresh_from_db()
        assert price_list.is_active is False

    @pytest.mark.django_db
    def test_activate_is_used_in_deactivate_activate_pair(self) -> None:
        """A full deactivate/activate cycle for a Client-less list works."""
        price_list = create_pricelist(name="Historica")
        deactivate_pricelist(price_list)
        assert price_list.is_active is False
        activate_pricelist(price_list)
        price_list.refresh_from_db()
        assert price_list.is_active is True


class TestPriceListQuotaConcurrency:
    """Tests for the advisory-lock-backed quota under real concurrency.

    The test database is used transactionally (``transaction=True``) so the
    two worker threads talk to PostgreSQL over their own connections, exactly
    like two concurrent HTTP requests would. The non-transactional tests on
    the other suites rely on the bootstrap default list surviving, so this
    test starts from a reconciled state and leaves exactly one active default
    behind in its ``finally`` (the same pattern ``test_migrations.py`` uses).
    """

    def _run_races(self, names: tuple[str, str]) -> dict[str, str]:
        """Run two create_pricelist calls concurrently, one per thread.

        Each thread closes inherited connections and opens its own against
        the same PostgreSQL database, then both release a common barrier
        together so the two creations genuinely overlap.

        Returns:
            A name-to-outcome mapping: each name maps to ``"created"`` or
            ``"rejected"``.

        Raises:
            AssertionError: If a thread errors in any unexpected way or fails
                to finish within the timeout.
        """
        barrier = threading.Barrier(2)
        results: dict[str, str] = {}
        thread_errors: list[BaseException] = []

        def worker(name: str) -> None:
            connections.close_all()
            try:
                barrier.wait()
                try:
                    create_pricelist(name=name)
                    results[name] = "created"
                except PriceListMaxActiveError:
                    results[name] = "rejected"
                except BaseException as exc:  # pragma: no cover - unexpected
                    thread_errors.append(exc)
            finally:
                connections.close_all()

        threads = [threading.Thread(target=worker, args=(name,)) for name in names]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=60)
        assert not thread_errors
        assert not any(thread.is_alive() for thread in threads)
        return results

    @pytest.mark.django_db(transaction=True)
    def test_concurrent_creates_at_quota_edge_should_allow_exactly_one(self) -> None:
        """Two racing creations at 4 active must net exactly one new list.

        Without the advisory lock both threads could observe four active
        lists and both insert, leaving six. The lock serializes them, so one
        creation commits and the second, seeing the committed fifth list,
        raises ``PriceListMaxActiveError``.
        """
        try:
            PriceList.objects.exclude(is_default=True).delete()
            default = PriceList.objects.filter(is_default=True).first()
            if default is None:
                default = PriceList.objects.create(
                    name="Lista predeterminada", is_default=True, is_active=True
                )
            else:
                default.is_active = True
                default.save(update_fields=["is_active"])
            for i in range(3):
                create_pricelist(name=f"Semi Llena {i}")
            assert PriceList.objects.filter(is_active=True).count() == 4

            results = self._run_races(("Concurrente A", "Concurrente B"))

            outcomes = Counter(results.values())
            assert outcomes == {"created": 1, "rejected": 1}
            assert PriceList.objects.filter(is_active=True).count() == 5
            created_name = [
                name for name, outcome in results.items() if outcome == "created"
            ]
            assert len(created_name) == 1
            assert PriceList.objects.filter(
                is_active=True, name=created_name[0]
            ).exists()
        finally:
            PriceList.objects.exclude(is_default=True).delete()
            if not PriceList.objects.filter(is_default=True).exists():
                PriceList.objects.create(
                    name="Lista predeterminada", is_default=True, is_active=True
                )
            else:
                PriceList.objects.filter(is_default=True).update(is_active=True)
