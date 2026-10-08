"""HTTP-seam tests for the PriceList state toggle (ticket 06).

``POST /listas-de-precios/<uuid>/estado/`` (pricing:toggle_status) drives the
idempotent ``activate_pricelist``/``deactivate_pricelist`` services behind the
single shared Alpine confirmation modal, from both the list table and the detail
screen. The endpoint accepts ``action=activate|deactivate`` and
``scope=list|detail``, is gated by the ``price_lists.deactivate`` catalog permission
(the catalog's soft-deactivation verb), returns 400 for an invalid or missing
``action``/``scope``, 404 for an unknown PriceList UUID (regardless of
``action``/``scope``), and 405 for any other method. Each real transition emits
exactly one atomic ``PRICE_LIST_ACTIVATED``/``PRICE_LIST_DEACTIVATED`` audit row
with the acting Administrator; repeated same-state POSTs are no-ops with no
duplicate audit and no phantom write.

This is the first module in the project whose toggle the *domain can reject*,
which is the whole point of the ticket: the default list is untouchable
(BR-013), a list assigned to Clients cannot be deactivated (BR-014) and
reactivation respects the 5-active quota (BR-015/BR-016). Those rejections are
translated into friendly feedback in the fragment the Administrator is looking
at, never a raw exception, and the list is left exactly as it was.

Every fragment response is bare (no Application Shell, no ``data-active-nav``),
and the shared modal is the only confirmation affordance - no ``window.confirm``
and no ``hx-confirm``. The trigger contract and the preventive blocking reasons
themselves are owned by the list and detail modules (tickets 02/03); what is
asserted here is that they survive a swap (one text set per trigger). Alpine and
HTMX behavior itself is not tested.
"""

import re
from uuid import uuid4

import pytest
from django.test import Client as DjangoTestClient
from django.urls import reverse

from apps.audit.models import AuditLog
from apps.customers.tests.factories import ClientFactory
from apps.pricing.models import MAX_ACTIVE_PRICELISTS, PriceList
from apps.pricing.tests.factories import PriceListFactory, PriceListItemFactory
from apps.pricing.tests.http_auth import PASSWORD, _admin_with, _login

pytestmark = pytest.mark.django_db


def _toggle_url(pk: object) -> str:
    return reverse("pricing:toggle_status", args=[pk])


def _toggle_data(**overrides: str) -> dict[str, str]:
    """Return canonical toggle POST data, overridable per parameter."""
    data = {"action": "deactivate", "scope": "list"}
    data.update(overrides)
    return data


def _data_without(*keys: str) -> dict[str, str]:
    """Return the canonical data with ``keys`` dropped entirely.

    An absent key and an empty value are different submissions that happen to
    reach the same 400, so both are exercised rather than one standing in for
    the other.
    """
    return {k: v for k, v in _toggle_data().items() if k not in keys}


def _filled_quota() -> None:
    """Fill the active quota with free lists, so a reactivation cannot pass.

    The seeded default list counts toward the ceiling (the domain says so), so
    only ``MAX_ACTIVE_PRICELISTS - 1`` extra active lists are created.
    """
    PriceListFactory.create_batch(MAX_ACTIVE_PRICELISTS - 1)


class TestTogglePermissions:
    """The endpoint is gated by ``price_lists.deactivate`` in both directions."""

    def test_deactivate_without_price_lists_deactivate_is_forbidden(self) -> None:
        admin = _admin_with("price_lists.view")
        price_list = PriceListFactory()

        response = _login(admin).post(
            _toggle_url(price_list.pk), _toggle_data(action="deactivate")
        )

        assert response.status_code == 403
        price_list.refresh_from_db()
        assert price_list.is_active is True

    def test_activate_without_price_lists_deactivate_is_forbidden(self) -> None:
        admin = _admin_with("price_lists.view")
        price_list = PriceListFactory(is_active=False)

        response = _login(admin).post(
            _toggle_url(price_list.pk), _toggle_data(action="activate")
        )

        assert response.status_code == 403
        price_list.refresh_from_db()
        assert price_list.is_active is False

    def test_price_lists_update_alone_does_not_toggle_state(self) -> None:
        """``price_lists.update`` edits the list, never changes its state."""
        admin = _admin_with("price_lists.view", "price_lists.update")
        price_list = PriceListFactory()

        response = _login(admin).post(_toggle_url(price_list.pk), _toggle_data())

        assert response.status_code == 403
        price_list.refresh_from_db()
        assert price_list.is_active is True

    def test_anonymous_redirects_to_login(self) -> None:
        price_list = PriceListFactory()

        response = DjangoTestClient().post(_toggle_url(price_list.pk), _toggle_data())

        assert response.status_code == 302
        assert "login" in response["Location"]


class TestToggleTransitions:
    """A real transition persists the new state and one audit row."""

    def test_deactivate_makes_active_list_inactive(self) -> None:
        admin = _admin_with("price_lists.deactivate")
        price_list = PriceListFactory()

        response = _login(admin).post(
            _toggle_url(price_list.pk), _toggle_data(action="deactivate")
        )

        assert response.status_code == 200
        price_list.refresh_from_db()
        assert price_list.is_active is False

    def test_activate_makes_inactive_list_active(self) -> None:
        admin = _admin_with("price_lists.deactivate")
        price_list = PriceListFactory(is_active=False)

        response = _login(admin).post(
            _toggle_url(price_list.pk), _toggle_data(action="activate")
        )

        assert response.status_code == 200
        price_list.refresh_from_db()
        assert price_list.is_active is True

    def test_reactivation_never_promotes_to_default(self) -> None:
        """Reactivation and promotion are separate operations (FR-028)."""
        admin = _admin_with("price_lists.deactivate")
        price_list = PriceListFactory(is_active=False)

        _login(admin).post(_toggle_url(price_list.pk), _toggle_data(action="activate"))

        price_list.refresh_from_db()
        assert price_list.is_active is True
        assert price_list.is_default is False

    def test_deactivate_emits_single_audit_row_with_actor(self) -> None:
        admin = _admin_with("price_lists.deactivate")
        price_list = PriceListFactory()

        response = _login(admin).post(
            _toggle_url(price_list.pk), _toggle_data(action="deactivate")
        )

        assert response.status_code == 200
        rows = AuditLog.objects.filter(
            action=AuditLog.Action.PRICE_LIST_DEACTIVATED,
            entity_type="pricing.pricelist",
            entity_id=price_list.pk,
        )
        assert rows.count() == 1
        row = rows.get()
        assert row.user_id == admin.pk
        assert row.field == "is_active"
        assert row.old_value == "true"
        assert row.new_value == "false"

    def test_activate_emits_single_audit_row_with_actor(self) -> None:
        admin = _admin_with("price_lists.deactivate")
        price_list = PriceListFactory(is_active=False)

        response = _login(admin).post(
            _toggle_url(price_list.pk), _toggle_data(action="activate")
        )

        assert response.status_code == 200
        rows = AuditLog.objects.filter(
            action=AuditLog.Action.PRICE_LIST_ACTIVATED,
            entity_type="pricing.pricelist",
            entity_id=price_list.pk,
        )
        assert rows.count() == 1
        row = rows.get()
        assert row.user_id == admin.pk
        assert row.field == "is_active"
        assert row.old_value == "false"
        assert row.new_value == "true"


class TestDeactivationIsLogical:
    """Deactivation is logical (BR-009): nothing historical is destroyed."""

    def test_deactivation_keeps_the_list_its_prices_and_its_uuid(self) -> None:
        admin = _admin_with("price_lists.deactivate")
        price_list = PriceListFactory(name="Lista Mayorista")
        item = PriceListItemFactory(price_list=price_list, price=4200)
        original_pk = price_list.pk

        response = _login(admin).post(
            _toggle_url(price_list.pk), _toggle_data(action="deactivate")
        )

        assert response.status_code == 200
        price_list.refresh_from_db()
        assert price_list.pk == original_pk
        assert price_list.is_active is False
        assert price_list.items.filter(pk=item.pk).exists()
        item.refresh_from_db()
        assert item.price == 4200


class TestToggleIdempotency:
    """Repeating a state the PriceList already holds is a write-free no-op."""

    def test_repeated_deactivate_is_noop_write_and_audit(self) -> None:
        admin = _admin_with("price_lists.deactivate")
        price_list = PriceListFactory()
        http = _login(admin)
        url = _toggle_url(price_list.pk)

        first = http.post(url, _toggle_data(action="deactivate"))
        assert first.status_code == 200
        assert (
            AuditLog.objects.filter(
                action=AuditLog.Action.PRICE_LIST_DEACTIVATED
            ).count()
            == 1
        )

        second = http.post(url, _toggle_data(action="deactivate"))
        assert second.status_code == 200
        price_list.refresh_from_db()
        assert price_list.is_active is False
        assert (
            AuditLog.objects.filter(
                action=AuditLog.Action.PRICE_LIST_DEACTIVATED
            ).count()
            == 1
        )

    def test_repeated_activate_is_noop_write_and_audit(self) -> None:
        admin = _admin_with("price_lists.deactivate")
        price_list = PriceListFactory(is_active=False)
        http = _login(admin)
        url = _toggle_url(price_list.pk)

        first = http.post(url, _toggle_data(action="activate"))
        assert first.status_code == 200
        assert (
            AuditLog.objects.filter(action=AuditLog.Action.PRICE_LIST_ACTIVATED).count()
            == 1
        )

        second = http.post(url, _toggle_data(action="activate"))
        assert second.status_code == 200
        price_list.refresh_from_db()
        assert price_list.is_active is True
        assert (
            AuditLog.objects.filter(action=AuditLog.Action.PRICE_LIST_ACTIVATED).count()
            == 1
        )

    @pytest.mark.parametrize(
        ("is_active", "action", "expected_flash"),
        [
            (True, "activate", "La lista ya estaba activa, no hay cambios."),
            (False, "deactivate", "La lista ya estaba inactiva, no hay cambios."),
        ],
    )
    def test_detail_noop_reports_no_changes(
        self, is_active: bool, action: str, expected_flash: str
    ) -> None:
        admin = _admin_with("price_lists.deactivate")
        price_list = PriceListFactory(is_active=is_active)

        response = _login(admin).post(
            _toggle_url(price_list.pk),
            _toggle_data(action=action, scope="detail"),
        )
        content = response.content.decode()

        assert response.status_code == 200
        assert 'id="price-list-status-area"' in content
        assert expected_flash in content
        assert (
            AuditLog.objects.filter(
                action=AuditLog.Action.PRICE_LIST_DEACTIVATED
            ).count()
            == 0
        )
        assert (
            AuditLog.objects.filter(action=AuditLog.Action.PRICE_LIST_ACTIVATED).count()
            == 0
        )
        price_list.refresh_from_db()
        assert price_list.is_active is is_active


class TestToggleHttpSemantics:
    """HTTP contract: 400 for bad input, 404 for an unknown UUID, 405 otherwise."""

    def test_invalid_action_returns_400(self) -> None:
        admin = _admin_with("price_lists.deactivate")
        price_list = PriceListFactory()

        response = _login(admin).post(
            _toggle_url(price_list.pk), _toggle_data(action="explode")
        )

        assert response.status_code == 400
        price_list.refresh_from_db()
        assert price_list.is_active is True

    def test_missing_action_returns_400(self) -> None:
        admin = _admin_with("price_lists.deactivate")
        price_list = PriceListFactory()

        response = _login(admin).post(
            _toggle_url(price_list.pk), _toggle_data(action="")
        )

        assert response.status_code == 400

    def test_absent_action_key_returns_400(self) -> None:
        """A dropped key is not the same submission as an empty one."""
        admin = _admin_with("price_lists.deactivate")
        price_list = PriceListFactory()

        response = _login(admin).post(
            _toggle_url(price_list.pk), _data_without("action")
        )

        assert response.status_code == 400
        price_list.refresh_from_db()
        assert price_list.is_active is True

    def test_invalid_scope_returns_400(self) -> None:
        admin = _admin_with("price_lists.deactivate")
        price_list = PriceListFactory()

        response = _login(admin).post(
            _toggle_url(price_list.pk), _toggle_data(scope="top")
        )

        assert response.status_code == 400
        price_list.refresh_from_db()
        assert price_list.is_active is True

    def test_missing_scope_returns_400(self) -> None:
        admin = _admin_with("price_lists.deactivate")
        price_list = PriceListFactory()

        response = _login(admin).post(
            _toggle_url(price_list.pk), _toggle_data(scope="")
        )

        assert response.status_code == 400

    def test_absent_scope_key_returns_400(self) -> None:
        """A dropped key is not the same submission as an empty one."""
        admin = _admin_with("price_lists.deactivate")
        price_list = PriceListFactory()

        response = _login(admin).post(
            _toggle_url(price_list.pk), _data_without("scope")
        )

        assert response.status_code == 400
        price_list.refresh_from_db()
        assert price_list.is_active is True

    def test_unknown_uuid_returns_404(self) -> None:
        admin = _admin_with("price_lists.deactivate")

        response = _login(admin).post(_toggle_url(uuid4()), _toggle_data())

        assert response.status_code == 404

    def test_unknown_uuid_takes_precedence_over_invalid_action(self) -> None:
        admin = _admin_with("price_lists.deactivate")

        response = _login(admin).post(
            _toggle_url(uuid4()), _toggle_data(action="explode")
        )

        assert response.status_code == 404

    def test_get_returns_405_and_does_not_change_state(self) -> None:
        admin = _admin_with("price_lists.deactivate")
        price_list = PriceListFactory()

        response = _login(admin).get(_toggle_url(price_list.pk))

        assert response.status_code == 405
        price_list.refresh_from_db()
        assert price_list.is_active is True


class TestToggleDomainRejections:
    """Domain rejections are friendly feedback, never raw exceptions.

    The preventive UX of tickets 02/03 already refuses to offer an impossible
    action, so these are the direct-POST paths (a stale page, a double click, a
    tampered form). The list must come back exactly as it went in, and the
    Administrator must learn why in the fragment they are looking at.
    """

    @pytest.mark.parametrize("scope", ["list", "detail"])
    def test_deactivating_the_default_list_is_refused_with_its_reason(
        self, scope: str
    ) -> None:
        admin = _admin_with("price_lists.deactivate")
        price_list = PriceList.objects.get(is_default=True)

        response = _login(admin).post(
            _toggle_url(price_list.pk),
            _toggle_data(action="deactivate", scope=scope),
        )
        content = response.content.decode()

        assert response.status_code == 200
        # The domain's own sentence, not the entry's preventive copy: the entry
        # renders "La lista predeterminada no puede desactivarse" on a plain GET
        # too, so only the exception text proves the flash carried the refusal.
        assert "La lista de precios predeterminada no puede desactivarse." in content
        assert "La lista predeterminada no puede desactivarse" in content
        assert 'data-confirm-title="Desactivar lista de precios"' not in content
        price_list.refresh_from_db()
        assert price_list.is_active is True
        assert price_list.is_default is True
        assert (
            AuditLog.objects.filter(
                action=AuditLog.Action.PRICE_LIST_DEACTIVATED
            ).count()
            == 0
        )

    @pytest.mark.parametrize(
        ("client_count", "expected_reason"),
        [(1, "En uso por 1 cliente"), (2, "En uso por 2 clientes")],
    )
    def test_deactivating_an_assigned_list_reports_the_client_count(
        self, client_count: int, expected_reason: str
    ) -> None:
        admin = _admin_with("price_lists.deactivate")
        price_list = PriceListFactory()
        ClientFactory.create_batch(client_count, price_list=price_list)

        response = _login(admin).post(
            _toggle_url(price_list.pk),
            _toggle_data(action="deactivate", scope="detail"),
        )
        content = response.content.decode()

        assert response.status_code == 200
        assert expected_reason in content
        # "asignada a N clientes" is the domain's own wording; the preventive
        # copy in the entry says "En uso por N clientes" instead. Asserting the
        # domain phrasing is what pins the flash, not just the rendered reason.
        assert f"asignada a {client_count} cliente" in content
        assert "Reasigna a los clientes antes" in content
        assert 'data-confirm-title="Desactivar lista de precios"' not in content
        price_list.refresh_from_db()
        assert price_list.is_active is True
        deactivated = AuditLog.objects.filter(
            action=AuditLog.Action.PRICE_LIST_DEACTIVATED
        )
        assert deactivated.count() == 0

    @pytest.mark.parametrize("scope", ["list", "detail"])
    def test_reactivating_with_a_full_quota_is_refused(self, scope: str) -> None:
        admin = _admin_with("price_lists.deactivate")
        price_list = PriceListFactory(is_active=False)
        _filled_quota()

        response = _login(admin).post(
            _toggle_url(price_list.pk),
            _toggle_data(action="activate", scope=scope),
        )
        content = response.content.decode()

        assert response.status_code == 200
        assert "No se pueden tener más de 5 listas de precios activas" in content
        assert "Activar" in content
        price_list.refresh_from_db()
        assert price_list.is_active is False
        activated = AuditLog.objects.filter(action=AuditLog.Action.PRICE_LIST_ACTIVATED)
        assert activated.count() == 0

    def test_a_rejected_list_scope_shows_the_reason_inside_the_row(self) -> None:
        """A table swap must not swallow a rejection with an identical row."""
        admin = _admin_with("price_lists.deactivate", "price_lists.view")
        price_list = PriceList.objects.get(is_default=True)

        response = _login(admin).post(
            _toggle_url(price_list.pk),
            _toggle_data(action="deactivate", scope="list"),
        )
        content = response.content.decode()

        assert f'id="price-list-row-{price_list.pk}"' in content
        assert "La lista predeterminada no puede desactivarse" in content


class TestToggleFragments:
    """scope=list swaps the row; scope=detail swaps the status area + flash.

    Both responses are bare fragments: no Application Shell, no sidebar, no
    ``data-active-nav`` - page navigation keeps ``active_nav`` on the full
    list/detail pages only.
    """

    def test_list_scope_returns_row_fragment_without_shell(self) -> None:
        admin = _admin_with("price_lists.deactivate")
        price_list = PriceListFactory(name="Lista Distribuidor")

        response = _login(admin).post(
            _toggle_url(price_list.pk), _toggle_data(action="deactivate", scope="list")
        )
        content = response.content.decode()

        assert response.status_code == 200
        assert f'id="price-list-row-{price_list.pk}"' in content
        assert "Lista Distribuidor" in content
        assert "Inactiva" in content
        assert 'class="shell-sidebar' not in content
        assert "data-active-nav" not in content
        assert "<main" not in content
        assert "<!DOCTYPE" not in content
        price_list.refresh_from_db()
        assert price_list.is_active is False

    def test_detail_scope_returns_status_area_with_flash(self) -> None:
        admin = _admin_with("price_lists.deactivate")
        price_list = PriceListFactory()

        response = _login(admin).post(
            _toggle_url(price_list.pk),
            _toggle_data(action="deactivate", scope="detail"),
        )
        content = response.content.decode()

        assert 'id="price-list-status-area"' in content
        assert "Inactiva" in content
        assert "Lista de precios desactivada." in content
        assert 'class="shell-sidebar' not in content
        assert "data-active-nav" not in content
        price_list.refresh_from_db()
        assert price_list.is_active is False

    def test_detail_activate_reports_the_reactivation(self) -> None:
        admin = _admin_with("price_lists.deactivate")
        price_list = PriceListFactory(is_active=False)

        response = _login(admin).post(
            _toggle_url(price_list.pk),
            _toggle_data(action="activate", scope="detail"),
        )
        content = response.content.decode()

        assert "Lista de precios reactivada." in content
        assert "Activa" in content

    def test_swapped_row_offers_the_new_state_trigger(self) -> None:
        """One text set per trigger: the swapped row confirms the next change."""
        admin = _admin_with("price_lists.deactivate")
        price_list = PriceListFactory()

        content = (
            _login(admin)
            .post(_toggle_url(price_list.pk), _toggle_data(action="deactivate"))
            .content.decode()
        )

        assert 'data-confirm-title="Activar lista de precios"' in content
        assert 'data-confirm-label="Activar"' in content
        assert 'data-confirm-field-action="activate"' in content
        assert 'data-confirm-field-scope="list"' in content
        assert f'data-confirm-url="{_toggle_url(price_list.pk)}"' in content
        assert f'data-confirm-target="#price-list-row-{price_list.pk}"' in content
        assert 'data-confirm-title="Desactivar lista de precios"' not in content
        assert "hx-confirm" not in content
        assert "window.confirm" not in content

    def test_swapped_status_area_keeps_the_detail_scope(self) -> None:
        admin = _admin_with("price_lists.deactivate")
        price_list = PriceListFactory()

        content = (
            _login(admin)
            .post(
                _toggle_url(price_list.pk),
                _toggle_data(action="deactivate", scope="detail"),
            )
            .content.decode()
        )

        assert 'data-confirm-field-scope="detail"' in content
        assert 'data-confirm-target="#price-list-status-area"' in content

    def test_swapped_status_area_drops_promotion_while_inactive(self) -> None:
        """The detail scope must not leave a promotion the domain would refuse.

        The promotion entry's visibility depends on ``is_active``, which is
        exactly what this swap changes, so it has to live inside the status area.
        Rendered anywhere else, a deactivation arriving through the detail scope
        would leave the page offering "Marcar como predeterminada" for a list
        ``set_default_pricelist`` rejects - the dead affordance the whole entry
        design exists to prevent.
        """
        admin = _admin_with("price_lists.deactivate", "price_lists.set_default")
        price_list = PriceListFactory()

        content = (
            _login(admin)
            .post(
                _toggle_url(price_list.pk),
                _toggle_data(action="deactivate", scope="detail"),
            )
            .content.decode()
        )

        assert "Inactiva" in content
        assert "Marcar como predeterminada" not in content

    def test_swapped_status_area_keeps_promotion_while_active(self) -> None:
        """Moving the entry into the fragment must not drop it on reactivation."""
        admin = _admin_with("price_lists.deactivate", "price_lists.set_default")
        price_list = PriceListFactory(is_active=False)

        content = (
            _login(admin)
            .post(
                _toggle_url(price_list.pk),
                _toggle_data(action="activate", scope="detail"),
            )
            .content.decode()
        )

        assert "Marcar como predeterminada" in content
        promote_url = reverse("pricing:set_default", args=[price_list.pk])
        assert f'data-confirm-url="{promote_url}"' in content

    def test_swapped_row_keeps_the_update_entries_of_the_page(self) -> None:
        """The row fragment is re-rendered for the same viewer, not a wider one."""
        admin = _admin_with(
            "price_lists.view", "price_lists.deactivate", "price_lists.update"
        )
        price_list = PriceListFactory()
        update_url = reverse("pricing:update", args=[price_list.pk])

        content = (
            _login(admin)
            .post(_toggle_url(price_list.pk), _toggle_data(action="deactivate"))
            .content.decode()
        )

        assert f'href="{update_url}"' in content
        assert "Editar" in content

    def test_swapped_row_never_gains_entries_the_viewer_lacks(self) -> None:
        admin = _admin_with("price_lists.view", "price_lists.deactivate")
        price_list = PriceListFactory()
        update_url = reverse("pricing:update", args=[price_list.pk])

        content = (
            _login(admin)
            .post(_toggle_url(price_list.pk), _toggle_data(action="deactivate"))
            .content.decode()
        )

        assert f'href="{update_url}"' not in content
        assert "Marcar como predeterminada" not in content

    def test_swapped_row_drops_promotion_while_the_list_is_inactive(self) -> None:
        """An inactive list can never be promoted: the row must not offer it."""
        admin = _admin_with(
            "price_lists.view", "price_lists.deactivate", "price_lists.set_default"
        )
        price_list = PriceListFactory()

        content = (
            _login(admin)
            .post(_toggle_url(price_list.pk), _toggle_data(action="deactivate"))
            .content.decode()
        )

        promote_url = reverse("pricing:set_default", args=[price_list.pk])

        assert "Marcar como predeterminada" not in content
        assert f'data-confirm-url="{promote_url}"' not in content

    def test_swapped_row_offers_promotion_again_after_reactivation(self) -> None:
        admin = _admin_with(
            "price_lists.view", "price_lists.deactivate", "price_lists.set_default"
        )
        price_list = PriceListFactory(is_active=False)

        content = (
            _login(admin)
            .post(_toggle_url(price_list.pk), _toggle_data(action="activate"))
            .content.decode()
        )

        assert "Marcar como predeterminada" in content
        assert 'data-confirm-mode="form"' in content

    def test_swapped_row_keeps_the_annotated_counters(self) -> None:
        """The fragment re-reads the annotations, so the numbers stay truthful."""
        admin = _admin_with("price_lists.deactivate")
        price_list = PriceListFactory()
        PriceListItemFactory.create_batch(2, price_list=price_list)
        ClientFactory.create_batch(3, price_list=price_list)

        content = (
            _login(admin)
            .post(_toggle_url(price_list.pk), _toggle_data(action="deactivate"))
            .content.decode()
        )

        assert "En uso por 3 clientes" in content
        assert '<td class="px-3 py-2 text-gray-600">2</td>' in content


class TestToggleAuditRollback:
    """A failing audit write aborts the state change (same transaction)."""

    def test_audit_failure_rolls_back_state_and_returns_500(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def explode(**_: object) -> None:
            raise RuntimeError("audit exploded")

        monkeypatch.setattr("apps.pricing.services.log_action", explode)
        admin = _admin_with("price_lists.deactivate")
        price_list = PriceListFactory()
        http = _login(admin)
        http.raise_request_exception = False

        response = http.post(
            _toggle_url(price_list.pk), _toggle_data(action="deactivate")
        )

        assert response.status_code == 500
        price_list.refresh_from_db()
        assert price_list.is_active is True
        assert AuditLog.objects.filter(entity_type="pricing.pricelist").count() == 0


class TestCsrf:
    """The modal's HTMX form POST carries a CSRF token through the seam."""

    def test_post_without_csrf_token_is_forbidden(self) -> None:
        admin = _admin_with("price_lists.deactivate")
        price_list = PriceListFactory()
        http = DjangoTestClient(enforce_csrf_checks=True)
        assert http.login(email=admin.email, password=PASSWORD)

        response = http.post(
            _toggle_url(price_list.pk), _toggle_data(action="deactivate")
        )

        assert response.status_code == 403
        price_list.refresh_from_db()
        assert price_list.is_active is True

    def test_post_with_valid_csrf_token_succeeds(self) -> None:
        admin = _admin_with("price_lists.view", "price_lists.deactivate")
        price_list = PriceListFactory()
        http = DjangoTestClient(enforce_csrf_checks=True)
        assert http.login(email=admin.email, password=PASSWORD)
        page = http.get(reverse("pricing:admin_list")).content.decode()
        match = re.search(r'name="csrfmiddlewaretoken" value="([^"]+)"', page)
        assert match is not None

        response = http.post(
            _toggle_url(price_list.pk),
            _toggle_data(
                action="deactivate",
                **{"csrfmiddlewaretoken": match.group(1)},
            ),
        )

        assert response.status_code == 200
        price_list.refresh_from_db()
        assert price_list.is_active is False
