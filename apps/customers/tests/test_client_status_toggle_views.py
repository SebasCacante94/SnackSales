"""HTTP-seam tests for the Client status toggle (ticket 05).

``POST /clientes/<uuid>/estado/`` (customers:toggle_status) drives the
idempotent ``deactivate_client``/``activate_client`` services behind a
single shared Alpine confirmation modal (ticket 05). The endpoint accepts
``action=activate|deactivate`` and ``scope=list|detail``, is gated by the
``customers.deactivate`` catalog permission, returns 400 for an invalid or
missing ``action``/``scope``, 404 for an unknown Client UUID (regardless of
``action``/``scope``), and 405 for any non-POST method. Each real transition
emits exactly one atomic CLIENT_DEACTIVATED / CLIENT_ACTIVATED audit row
with the acting Administrator; repeated same-state POSTs are no-ops with no
duplicate audit and no phantom write. Deactivation never touches historical
Sale data (BR-009). Every fragment response is bare (no Application Shell,
no ``data-active-nav``), and the modal is the only confirmation affordance
- no ``window.confirm`` and no ``hx-confirm``. Client-side Alpine/HTMX
behavior itself is not tested.
"""

import re
from decimal import Decimal
from uuid import uuid4

import pytest
from django.test import Client as DjangoTestClient
from django.urls import reverse

from apps.audit.models import AuditLog
from apps.customers.tests.factories import ClientFactory
from apps.customers.tests.test_admin_list_views import (
    PASSWORD,
    _admin_with,
    _login,
)
from apps.sales.models import Sale
from apps.sales.tests.factories import ReceiptFactory, SaleFactory, SaleItemFactory
from tests.markup import confirm_trigger_count

pytestmark = pytest.mark.django_db


def _toggle_url(pk: object) -> str:
    return reverse("customers:toggle_status", args=[pk])


def _toggle_data(**overrides: str) -> dict[str, str]:
    """Return canonical toggle POST data, overridable per parameter."""
    data = {"action": "deactivate", "scope": "list"}
    data.update(overrides)
    return data


class TestTogglePermissions:
    """The endpoint is gated by ``customers.deactivate`` in both directions."""

    def test_deactivate_without_customers_deactivate_is_forbidden(self) -> None:
        admin = _admin_with("customers.view")
        client_obj = ClientFactory()

        response = _login(admin).post(
            _toggle_url(client_obj.pk), _toggle_data(action="deactivate")
        )

        assert response.status_code == 403
        client_obj.refresh_from_db()
        assert client_obj.is_active is True

    def test_activate_without_customers_deactivate_is_forbidden(self) -> None:
        admin = _admin_with("customers.view")
        client_obj = ClientFactory(is_active=False)

        response = _login(admin).post(
            _toggle_url(client_obj.pk), _toggle_data(action="activate")
        )

        assert response.status_code == 403
        client_obj.refresh_from_db()
        assert client_obj.is_active is False

    def test_anonymous_redirects_to_login(self) -> None:
        client_obj = ClientFactory()

        response = DjangoTestClient().post(_toggle_url(client_obj.pk), _toggle_data())

        assert response.status_code == 302
        assert "login" in response["Location"]


class TestToggleTransitions:
    """A real transition persists the new state and one audit row."""

    def test_deactivate_makes_active_client_inactive(self) -> None:
        admin = _admin_with("customers.deactivate")
        client_obj = ClientFactory()

        response = _login(admin).post(
            _toggle_url(client_obj.pk), _toggle_data(action="deactivate")
        )

        assert response.status_code == 200
        client_obj.refresh_from_db()
        assert client_obj.is_active is False

    def test_activate_makes_inactive_client_active(self) -> None:
        admin = _admin_with("customers.deactivate")
        client_obj = ClientFactory(is_active=False)

        response = _login(admin).post(
            _toggle_url(client_obj.pk), _toggle_data(action="activate")
        )

        assert response.status_code == 200
        client_obj.refresh_from_db()
        assert client_obj.is_active is True

    def test_deactivate_emits_single_audit_row_with_actor(self) -> None:
        admin = _admin_with("customers.deactivate")
        client_obj = ClientFactory()

        response = _login(admin).post(
            _toggle_url(client_obj.pk), _toggle_data(action="deactivate")
        )

        assert response.status_code == 200
        rows = AuditLog.objects.filter(
            action=AuditLog.Action.CLIENT_DEACTIVATED,
            entity_type="customers.client",
            entity_id=client_obj.pk,
        )
        assert rows.count() == 1
        row = rows.get()
        assert row.user_id == admin.pk
        assert row.field == "is_active"
        assert row.old_value == "true"
        assert row.new_value == "false"

    def test_activate_emits_single_audit_row_with_actor(self) -> None:
        admin = _admin_with("customers.deactivate")
        client_obj = ClientFactory(is_active=False)

        response = _login(admin).post(
            _toggle_url(client_obj.pk), _toggle_data(action="activate")
        )

        assert response.status_code == 200
        rows = AuditLog.objects.filter(
            action=AuditLog.Action.CLIENT_ACTIVATED,
            entity_type="customers.client",
            entity_id=client_obj.pk,
        )
        assert rows.count() == 1
        row = rows.get()
        assert row.user_id == admin.pk
        assert row.field == "is_active"
        assert row.old_value == "false"
        assert row.new_value == "true"


class TestToggleIdempotency:
    """Repeating a state the Client already holds is a write-free no-op."""

    def test_repeated_deactivate_is_noop_write_and_audit(self) -> None:
        admin = _admin_with("customers.deactivate")
        client_obj = ClientFactory()
        http = _login(admin)
        url = _toggle_url(client_obj.pk)

        first = http.post(url, _toggle_data(action="deactivate"))
        assert first.status_code == 200
        assert (
            AuditLog.objects.filter(action=AuditLog.Action.CLIENT_DEACTIVATED).count()
            == 1
        )

        second = http.post(url, _toggle_data(action="deactivate"))
        assert second.status_code == 200
        client_obj.refresh_from_db()
        assert client_obj.is_active is False
        assert (
            AuditLog.objects.filter(action=AuditLog.Action.CLIENT_DEACTIVATED).count()
            == 1
        )

    def test_repeated_activate_is_noop_write_and_audit(self) -> None:
        admin = _admin_with("customers.deactivate")
        client_obj = ClientFactory(is_active=False)
        http = _login(admin)
        url = _toggle_url(client_obj.pk)

        first = http.post(url, _toggle_data(action="activate"))
        assert first.status_code == 200
        assert (
            AuditLog.objects.filter(action=AuditLog.Action.CLIENT_ACTIVATED).count()
            == 1
        )

        second = http.post(url, _toggle_data(action="activate"))
        assert second.status_code == 200
        client_obj.refresh_from_db()
        assert client_obj.is_active is True
        assert (
            AuditLog.objects.filter(action=AuditLog.Action.CLIENT_ACTIVATED).count()
            == 1
        )


class TestToggleHttpSemantics:
    """HTTP contract: 400 for bad input, 404 for unknown UUID, 405 otherwise."""

    def test_invalid_action_returns_400(self) -> None:
        admin = _admin_with("customers.deactivate")
        client_obj = ClientFactory()

        response = _login(admin).post(
            _toggle_url(client_obj.pk), _toggle_data(action="explode")
        )

        assert response.status_code == 400
        client_obj.refresh_from_db()
        assert client_obj.is_active is True

    def test_missing_action_returns_400(self) -> None:
        admin = _admin_with("customers.deactivate")
        client_obj = ClientFactory()

        response = _login(admin).post(
            _toggle_url(client_obj.pk), _toggle_data(action="")
        )

        assert response.status_code == 400

    def test_invalid_scope_returns_400(self) -> None:
        admin = _admin_with("customers.deactivate")
        client_obj = ClientFactory()

        response = _login(admin).post(
            _toggle_url(client_obj.pk), _toggle_data(scope="top")
        )

        assert response.status_code == 400
        client_obj.refresh_from_db()
        assert client_obj.is_active is True

    def test_missing_scope_returns_400(self) -> None:
        admin = _admin_with("customers.deactivate")
        client_obj = ClientFactory()

        response = _login(admin).post(
            _toggle_url(client_obj.pk), _toggle_data(scope="")
        )

        assert response.status_code == 400

    def test_unknown_uuid_returns_404(self) -> None:
        admin = _admin_with("customers.deactivate")

        response = _login(admin).post(_toggle_url(uuid4()), _toggle_data())

        assert response.status_code == 404

    def test_unknown_uuid_takes_precedence_over_invalid_action(self) -> None:
        admin = _admin_with("customers.deactivate")

        response = _login(admin).post(
            _toggle_url(uuid4()), _toggle_data(action="explode")
        )

        assert response.status_code == 404

    def test_get_returns_405_and_does_not_change_state(self) -> None:
        admin = _admin_with("customers.deactivate")
        client_obj = ClientFactory()

        response = _login(admin).get(_toggle_url(client_obj.pk))

        assert response.status_code == 405
        assert response["Allow"] == "POST"
        client_obj.refresh_from_db()
        assert client_obj.is_active is True


class TestToggleFragments:
    """scope= list swaps the row; scope=detail swaps the status area + flash.

    Both responses are bare fragments: no Application Shell, no sidebar,
    no ``data-active-nav`` - page navigation keeps ``active_nav`` on the
    full list/detail pages only.
    """

    def test_list_scope_returns_row_fragment_without_shell(self) -> None:
        admin = _admin_with("customers.deactivate")
        client_obj = ClientFactory(business_name="Tienda Fila")

        response = _login(admin).post(
            _toggle_url(client_obj.pk), _toggle_data(action="deactivate", scope="list")
        )
        content = response.content.decode()

        assert f'id="client-row-{client_obj.pk}"' in content
        assert "Tienda Fila" in content
        assert "Inactivo" in content
        assert "Activar" in content
        assert 'class="shell-sidebar' not in content
        assert "data-active-nav" not in content
        assert "<main" not in content
        client_obj.refresh_from_db()
        assert client_obj.is_active is False

    def test_detail_scope_replaces_status_area_with_flash(self) -> None:
        admin = _admin_with("customers.deactivate")
        client_obj = ClientFactory()

        response = _login(admin).post(
            _toggle_url(client_obj.pk),
            _toggle_data(action="deactivate", scope="detail"),
        )
        content = response.content.decode()

        assert 'id="client-status-area"' in content
        assert "Inactivo" in content
        assert "Cliente desactivado." in content
        assert 'class="shell-sidebar' not in content
        assert "data-active-nav" not in content
        client_obj.refresh_from_db()
        assert client_obj.is_active is False

    def test_detail_noop_shows_no_change_flash(self) -> None:
        admin = _admin_with("customers.deactivate")
        client_obj = ClientFactory(is_active=False)

        response = _login(admin).post(
            _toggle_url(client_obj.pk),
            _toggle_data(action="deactivate", scope="detail"),
        )
        content = response.content.decode()

        assert response.status_code == 200
        assert 'id="client-status-area"' in content
        assert "El cliente ya se encontraba inactivo, no hay cambios." in content
        assert (
            AuditLog.objects.filter(action=AuditLog.Action.CLIENT_DEACTIVATED).count()
            == 0
        )

    def test_detail_activate_shows_reactivado_flash(self) -> None:
        admin = _admin_with("customers.deactivate")
        client_obj = ClientFactory(is_active=False)

        response = _login(admin).post(
            _toggle_url(client_obj.pk),
            _toggle_data(action="activate", scope="detail"),
        )

        assert "Cliente reactivado." in response.content.decode()
        assert "Activo" in response.content.decode()


class TestToggleAuditRollback:
    """A failing audit write aborts the state change (same transaction)."""

    def test_audit_failure_rolls_back_state_and_returns_500(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def explode(**_: object) -> None:
            raise RuntimeError("audit exploded")

        monkeypatch.setattr("apps.customers.services.log_action", explode)
        admin = _admin_with("customers.deactivate")
        client_obj = ClientFactory()
        http = _login(admin)
        http.raise_request_exception = False

        response = http.post(
            _toggle_url(client_obj.pk), _toggle_data(action="deactivate")
        )

        assert response.status_code == 500
        client_obj.refresh_from_db()
        assert client_obj.is_active is True
        assert AuditLog.objects.filter(entity_type="customers.client").count() == 0


class TestHistoricalSalesUntouched:
    """Deactivation never touches historical Sale data (BR-009)."""

    def test_deactivation_does_not_touch_historical_sales(self) -> None:
        admin = _admin_with("customers.deactivate")
        client_obj = ClientFactory()
        sale = SaleFactory(client=client_obj, total=Decimal("5000.00"))

        response = _login(admin).post(
            _toggle_url(client_obj.pk), _toggle_data(action="deactivate")
        )

        assert response.status_code == 200
        refreshed = Sale.objects.get(pk=sale.pk)
        assert refreshed.client_id == client_obj.pk
        assert refreshed.status == Sale.Status.ACTIVE
        assert refreshed.total == Decimal("5000.00")

    def test_deactivation_does_not_touch_historical_sale_items(self) -> None:
        admin = _admin_with("customers.deactivate")
        client_obj = ClientFactory()
        sale = SaleFactory(client=client_obj)
        item = SaleItemFactory(
            sale=sale,
            quantity=3,
            unit_price=Decimal("2500.00"),
            subtotal=Decimal("7500.00"),
        )

        response = _login(admin).post(
            _toggle_url(client_obj.pk), _toggle_data(action="deactivate")
        )

        assert response.status_code == 200
        from apps.sales.models import SaleItem

        refreshed = SaleItem.objects.get(pk=item.pk)
        assert refreshed.sale_id == sale.pk
        assert refreshed.quantity == 3
        assert refreshed.unit_price == Decimal("2500.00")
        assert refreshed.subtotal == Decimal("7500.00")

    def test_deactivation_does_not_touch_historical_receipts(self) -> None:
        admin = _admin_with("customers.deactivate")
        client_obj = ClientFactory()
        sale = SaleFactory(client=client_obj)
        receipt = ReceiptFactory(sale=sale, number="2026-00001")

        response = _login(admin).post(
            _toggle_url(client_obj.pk), _toggle_data(action="deactivate")
        )

        assert response.status_code == 200
        from apps.sales.models import Receipt

        refreshed = Receipt.objects.get(pk=receipt.pk)
        assert refreshed.sale_id == sale.pk
        assert refreshed.number == "2026-00001"

    def test_reactivation_does_not_touch_historical_sales(self) -> None:
        admin = _admin_with("customers.deactivate")
        client_obj = ClientFactory(is_active=False)
        sale = SaleFactory(client=client_obj, total=Decimal("3000.00"))

        response = _login(admin).post(
            _toggle_url(client_obj.pk), _toggle_data(action="activate")
        )

        assert response.status_code == 200
        refreshed = Sale.objects.get(pk=sale.pk)
        assert refreshed.client_id == client_obj.pk
        assert refreshed.status == Sale.Status.ACTIVE
        assert refreshed.total == Decimal("3000.00")


class TestCsrf:
    """The modal form POST carries a CSRF token through the seam."""

    def test_post_without_csrf_token_is_forbidden(self) -> None:
        admin = _admin_with("customers.deactivate")
        client_obj = ClientFactory()
        http = DjangoTestClient(enforce_csrf_checks=True)
        assert http.login(email=admin.email, password=PASSWORD)

        response = http.post(
            _toggle_url(client_obj.pk), _toggle_data(action="deactivate")
        )

        assert response.status_code == 403
        client_obj.refresh_from_db()
        assert client_obj.is_active is True

    def test_post_with_valid_csrf_token_succeeds(self) -> None:
        admin = _admin_with("customers.view", "customers.deactivate")
        client_obj = ClientFactory()
        http = DjangoTestClient(enforce_csrf_checks=True)
        assert http.login(email=admin.email, password=PASSWORD)
        page = http.get(reverse("customers:admin_list")).content.decode()
        match = re.search(r'name="csrfmiddlewaretoken" value="([^"]+)"', page)
        assert match is not None

        response = http.post(
            _toggle_url(client_obj.pk),
            _toggle_data(
                action="deactivate",
                **{"csrfmiddlewaretoken": match.group(1)},
            ),
        )

        assert response.status_code == 200
        client_obj.refresh_from_db()
        assert client_obj.is_active is False


class TestSharedModal:
    """The shell always ships one dialog; the screen gates the triggers.

    The dialog moved into ``templates/base.html`` and is no longer included
    per screen, so the invariant is now trigger-gated: a destructive entry
    appears exactly when ``customers.deactivate`` is held, and never otherwise.
    """

    def test_list_renders_no_trigger_without_permission(self) -> None:
        ClientFactory(business_name="Tienda Modal")
        url = reverse("customers:admin_list")

        without = _login(_admin_with("customers.view")).get(url).content.decode()
        assert confirm_trigger_count(without) == 0

        with_permission = (
            _login(_admin_with("customers.view", "customers.deactivate"))
            .get(url)
            .content.decode()
        )
        assert confirm_trigger_count(with_permission) > 0
        # The dialog is the shell's, so it is there either way.
        assert without.count('id="status-modal"') == 1

    def test_detail_renders_no_trigger_without_permission(self) -> None:
        client_obj = ClientFactory(business_name="Tienda Modal")
        url = reverse("customers:detail", args=[client_obj.pk])

        without = _login(_admin_with("customers.view")).get(url).content.decode()
        assert confirm_trigger_count(without) == 0
        assert "Activo" in without

        with_permission = (
            _login(_admin_with("customers.view", "customers.deactivate"))
            .get(url)
            .content.decode()
        )
        assert confirm_trigger_count(with_permission) > 0

    def test_toggle_entries_carry_scope_and_toggle_url(self) -> None:
        admin = _admin_with("customers.view", "customers.deactivate")
        client_obj = ClientFactory()
        toggle_url = _toggle_url(client_obj.pk)
        url = reverse("customers:admin_list")

        http = _login(admin)
        list_content = http.get(url).content.decode()
        assert 'data-confirm-field-scope="list"' in list_content
        assert f'data-confirm-url="{toggle_url}"' in list_content
        assert f'data-confirm-target="#client-row-{client_obj.pk}"' in list_content
        assert 'data-confirm-field-action="deactivate"' in list_content
        assert list_content.count(":hx-post") == 1

        detail_content = http.get(
            reverse("customers:detail", args=[client_obj.pk])
        ).content.decode()
        assert 'data-confirm-field-scope="detail"' in detail_content
        assert f'data-confirm-url="{toggle_url}"' in detail_content
        assert 'data-confirm-target="#client-status-area"' in detail_content
        assert detail_content.count(":hx-post") == 1

    def test_inactive_client_entry_confirms_activation_not_deactivation(self) -> None:
        """One text set per trigger: the partial renders the operation it performs."""
        admin = _admin_with("customers.view", "customers.deactivate")
        client_obj = ClientFactory(is_active=False)
        url = reverse("customers:detail", args=[client_obj.pk])

        content = _login(admin).get(url).content.decode()

        assert 'data-confirm-title="Activar cliente"' in content
        assert 'data-confirm-label="Activar"' in content
        assert 'data-confirm-field-action="activate"' in content
        assert 'data-confirm-title="Desactivar cliente"' not in content

    def test_modal_form_declares_post_csrf_and_cancel_without_request(
        self,
    ) -> None:
        admin = _admin_with("customers.view", "customers.deactivate")
        ClientFactory()

        content = _login(admin).get(reverse("customers:admin_list")).content.decode()

        assert 'id="status-modal"' in content
        assert 'role="dialog"' in content
        assert 'name="csrfmiddlewaretoken"' in content
        assert ':hx-post="url"' in content
        assert 'hx-select="unset"' in content
        assert 'hx-swap="outerHTML"' in content
        assert 'data-confirm-field-action="deactivate"' in content
        assert 'data-confirm-field-scope="list"' in content
        assert "Cancelar" in content
        assert 'type="button"' in content
        assert 'type="submit"' in content

    def test_page_uses_modal_not_native_confirm(self) -> None:
        admin = _admin_with("customers.view", "customers.deactivate")
        ClientFactory()

        content = _login(admin).get(reverse("customers:admin_list")).content.decode()

        assert "hx-confirm" not in content
        assert "window.confirm" not in content
        assert "confirm(" not in content
