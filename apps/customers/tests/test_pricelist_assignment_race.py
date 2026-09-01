"""Regression test for the PriceList assign/deactivate concurrency race.

``assign_client_pricelist`` checks a list's ``is_active`` state and then
writes ``client.price_list``. ``deactivate_pricelist`` counts a list's
Clients and then writes ``is_active = False``. Under default READ COMMITTED
isolation neither operation takes a lock on the target PriceList row, so a
deactivation can count zero Clients, then an assign can land a Client on the
list while it is still active on disk, and only then the deactivation commits
``is_active = False``. The result - a Client assigned to an inactive
PriceList - violates the invariant that a list assigned to a Client can never
be deactivated.

This test forces the exploitable ordering deterministically: the main
connection holds ``FOR UPDATE`` on the target list's row. That parks
``deactivate_pricelist`` (without the fix it has already counted zero
Clients and blocks on its final ``UPDATE``; with the fix it blocks acquiring
the row lock). While the deactivation is parked, the test re-assigns the
Client onto the still-active list and commits, then releases the lock. On
the buggy code the deactivation then completes, leaving the Client pointing
at an inactive list and failing the invariant assertion; with the fix that
serializes the two operations the deactivation observes the (now assigned)
Client and is blocked, or the assign observes the list already inactive, so
the invariant always holds.
"""

import threading
import time

import pytest
from django.db import connections, transaction

from apps.customers.models import Client
from apps.customers.services import assign_client_pricelist
from apps.pricing.exceptions import PriceListAssignedToClientsError
from apps.pricing.models import PriceList
from apps.pricing.services import deactivate_pricelist


class TestAssignDeactivateRace:
    """Concurrency tests over assign_client_pricelist + deactivate_pricelist."""

    @pytest.mark.django_db(transaction=True)
    def test_assign_racing_deactivate_should_never_leave_client_on_inactive_list(
        self,
    ) -> None:
        """A Client must never end up assigned to a list that turns inactive.

        The deactivation must either observe the Client before it is
        reassigned (and then be blocked because it has Clients) or the
        assign must observe the list already inactive (and raise). At no
        point may a persisted Client reference an inactive PriceList.
        """
        list_a = PriceList.objects.create(name="Lista A", is_active=True)
        list_p = PriceList.objects.create(name="Lista P", is_active=True)
        client = Client.objects.create(
            business_name="Tienda",
            first_name="Juan",
            first_last_name="Pérez",
            price_list=list_a,
        )
        results: dict[str, str] = {}
        thread_errors: list[BaseException] = []

        def deactivate_worker() -> None:
            connections.close_all()
            try:
                # Fresh load so this thread operates on its own copy whose
                # in-memory is_active reflects the committed, still-active row.
                deactivate_pricelist(PriceList.objects.get(pk=list_p.pk))
                results["deactivate"] = "succeeded"
            except PriceListAssignedToClientsError:
                # Safe, not an error: the assign already put a Client on the
                # list, so the deactivation is correctly blocked.
                results["deactivate"] = "blocked"
            except BaseException as exc:  # pragma: no cover - unexpected
                thread_errors.append(exc)
            finally:
                connections.close_all()

        worker = threading.Thread(target=deactivate_worker)
        worker.daemon = True
        with transaction.atomic():
            # Hold the target list's row lock so the deactivation blocks on
            # it (on the fix) after it has counted (zero) Clients (without
            # the fix, it blocks on the UPDATE having already counted zero).
            list(PriceList.objects.select_for_update().filter(pk=list_p.pk))
            worker.start()
            # Give the worker time to reach the row lock before we perform
            # the assign below.
            time.sleep(1.0)
            # Fresh load: from the main connection the committed row is still
            # active. Reassign the Client onto it; this write does not need
            # the list's row lock.
            still_active_p = PriceList.objects.get(pk=list_p.pk)
            assign_client_pricelist(client, still_active_p)
        # Exiting the atomic block commits the reassignment and releases the
        # list's row lock, letting the deactivation evaluate the final state.
        worker.join(timeout=10)
        assert not worker.is_alive()
        assert not thread_errors
        assert results["deactivate"] in {"succeeded", "blocked"}

        client.refresh_from_db()
        list_p.refresh_from_db()
        assert not (  # the invariant: no Client references an inactive list
            client.price_list_id == list_p.pk and not list_p.is_active
        )
