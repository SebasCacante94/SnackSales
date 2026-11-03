"""HTTP-seam tests for integrity and repair, ticket 07.

Two per-product endpoints share one shipped service pair. ``inventory:integrity``
runs ``check_stock_consistency`` and renders exactly one verdict (coherent,
balance divergence, chain corruption or orphaned movements) inside the
Configurar expansion, next to the stored balance and the ledger sum. It is a
diagnosis: it requires only ``inventory.view``, writes neither the balance nor
the ledger, and its verdict audit row lands in the transaction of the
operation that triggered it. ``inventory:repair`` is the only endpoint that
recomputes a divergent balance from the ledger; it requires
``inventory.adjust``, is offered only for a divergence and only behind the
shared confirmation dialog, and refuses a corrupt chain or orphaned movements
with ``StockLedgerCorruptError`` without touching anything.

The suite pins the ticket's checklist over HTTP: the permissions of both
endpoints (403 rather than the trigger's absence), the four verdicts and their
two numbers, the incident explanation with no action, the repair trigger's
dialog contract and its withheld state for a viewer without ``inventory.adjust``,
the repaired row and its recomputed state, the audit rows with their actor,
and the unchanged balance/ledger after a verification.
"""

from __future__ import annotations

import re
from typing import Any
from urllib.parse import urlencode

import pytest
from django.test import Client
from django.urls import reverse

from apps.accounts.models import User
from apps.accounts.tests.factories import (
    AdminFactory,
    VendorFactory,
)
from apps.audit.models import AuditLog
from apps.inventory.models import StockLevel, StockMovement
from apps.inventory.tests.http_auth import _admin_with, _login
from apps.inventory.tests.ledger_support import (
    _seed_balance_divergence,
    _seed_chain_corruption,
    _seed_movement_without_a_level,
    _seed_orphan_beyond_generation,
)
from apps.inventory.tests.stock_list_support import (
    _cells,
    _controlled_product,
    _detail_for,
    _html,
    _row_for,
)
from apps.products.models import Product
from apps.products.tests.factories import ProductFactory
from tests.markup import confirm_trigger_count, control_opening_tag, page_body

pytestmark = pytest.mark.django_db

VIEW = "inventory.view"
ADJUST = "inventory.adjust"
CONFIGURE = "inventory.configure"

#: The microcopy the incident verdict must state: the ledger disagrees with
#: itself, nothing is repaired automatically and the Product needs a human.
INCIDENT = (
    "El libro no cuadra consigo mismo. No se repara automáticamente; "
    "requiere revisión técnica."
)


def _integrity_url(product: Product, params: dict[str, str] | None = None) -> str:
    """The verification endpoint of ``product``, with the list state."""
    url = reverse("inventory:integrity", args=[product.pk])
    if params:
        url = f"{url}?{urlencode(params)}"
    return url


def _repair_url(product: Product, params: dict[str, str] | None = None) -> str:
    """The repair endpoint of ``product``, with the list state."""
    url = reverse("inventory:repair", args=[product.pk])
    if params:
        url = f"{url}?{urlencode(params)}"
    return url


def _open_panel(
    user: User, product: Product, params: dict[str, str] | None = None
) -> str:
    """Return the rendered Configurar expansion of ``product`` for ``user``."""
    url = reverse("inventory:configure", args=[product.pk])
    if params:
        url = f"{url}?{urlencode(params)}"
    return _login(user).get(url).content.decode()


def _verify(
    user: User,
    product: Product,
    params: dict[str, str] | None = None,
    *,
    htmx: bool = False,
) -> Any:
    """POST one verification, as the expansion's Verificar button does."""
    headers = {"HTTP_HX_REQUEST": "true"} if htmx else {}
    return _login(user).post(_integrity_url(product, params), **headers)


def _repair(
    user: User,
    product: Product,
    params: dict[str, str] | None = None,
    *,
    htmx: bool = False,
    follow: bool = False,
) -> Any:
    """POST one repair, as the shared confirmation dialog does."""
    headers = {"HTTP_HX_REQUEST": "true"} if htmx else {}
    return _login(user).post(_repair_url(product, params), follow=follow, **headers)


def _integrity_audit_rows(product: Product) -> Any:
    """The verdict audit rows recorded for ``product``."""
    return AuditLog.objects.filter(
        action=AuditLog.Action.STOCK_INTEGRITY_CHECKED, entity_id=product.pk
    )


def _repair_audit_rows(product: Product) -> Any:
    """The balance-adjustment audit rows recorded for ``product``."""
    return AuditLog.objects.filter(
        action=AuditLog.Action.STOCK_ADJUSTMENT_REGISTERED, entity_id=product.pk
    )


def _divergent_product(name: str = "Papas Clásicas") -> Product:
    """Return one controlled Product whose balance lies about its ledger.

    The control opens with a minimum above the ledger sum, so a repaired
    balance classifies as ``low`` while the tampered one reads ``normal`` -
    which is what proves the re-rendered state was recomputed, not merely
    re-rendered.
    """
    _, product = _controlled_product(name, quantity=10, min_level=20)
    _seed_balance_divergence(product, tampered_balance=99)
    return product


class TestIntegrityPermissions:
    """Both endpoints enforce their own codename; the listing is not a gate."""

    def test_verifying_should_need_only_inventory_view(self) -> None:
        """Reading a verdict is a diagnosis, not an adjustment (ticket 07)."""
        _, product = _controlled_product()
        viewer = _admin_with(VIEW)

        response = _verify(viewer, product)

        assert response.status_code == 200
        assert "Coherente" in _detail_for(response.content.decode(), product)

    def test_verify_without_view_should_be_forbidden(self) -> None:
        _, product = _controlled_product()

        response = _verify(_admin_with(ADJUST, CONFIGURE), product)

        assert response.status_code == 403
        assert _integrity_audit_rows(product).count() == 0

    def test_verify_by_a_vendor_should_be_forbidden(self) -> None:
        _, product = _controlled_product()

        response = _verify(VendorFactory(), product)

        assert response.status_code == 403

    def test_repair_without_adjust_should_be_forbidden_and_write_nothing(self) -> None:
        product = _divergent_product()
        viewer = _admin_with(VIEW, CONFIGURE)

        response = _repair(viewer, product)

        assert response.status_code == 403
        assert StockLevel.objects.get(product=product).quantity == 99
        assert _repair_audit_rows(product).count() == 0
        assert _integrity_audit_rows(product).count() == 0

    def test_repair_without_view_should_be_forbidden(self) -> None:
        product = _divergent_product()

        response = _repair(_admin_with(ADJUST, CONFIGURE), product)

        assert response.status_code == 403
        assert StockLevel.objects.get(product=product).quantity == 99

    def test_anonymous_should_be_redirected_to_login_from_both(self) -> None:
        _, product = _controlled_product()
        http = Client()

        verify = http.get(_integrity_url(product))
        repair = http.post(_repair_url(product))

        assert verify.status_code == 302
        assert "login" in verify["Location"]
        assert repair.status_code == 302
        assert "login" in repair["Location"]

    def test_technical_superuser_should_be_redirected_to_admin(self) -> None:
        """The business routes deny the technical superuser (ADR 0014)."""
        _, product = _controlled_product()
        superuser = AdminFactory()

        verify = _login(superuser).get(_integrity_url(product))
        repair = _login(superuser).get(_repair_url(product))

        assert verify.status_code == 302
        assert "/admin/" in verify["Location"]
        assert repair.status_code == 302
        assert "/admin/" in repair["Location"]

    def test_verifying_with_get_should_be_rejected(self) -> None:
        """Verification writes an audit row, so it is never a GET."""
        _, product = _controlled_product()

        response = _login(_admin_with(VIEW)).get(_integrity_url(product))

        assert response.status_code == 405

    def test_repair_with_get_should_be_rejected(self) -> None:
        product = _divergent_product()

        response = _login(_admin_with(VIEW, ADJUST)).get(_repair_url(product))

        assert response.status_code == 405

    def test_routes_are_the_agreed_ones(self) -> None:
        product = ProductFactory()

        assert _integrity_url(product) == f"/inventario/{product.pk}/integridad/"
        assert _repair_url(product) == f"/inventario/{product.pk}/reparar/"


class TestIntegrityTrigger:
    """Verificar integridad lives in Configurar, only with active control."""

    def test_configurar_should_offer_verification_on_a_controlled_row(self) -> None:
        administrator, product = _controlled_product()
        administrator = _admin_with(VIEW, CONFIGURE)

        detail = _detail_for(_open_panel(administrator, product), product)

        assert "Verificar integridad" in detail

    def test_uncontrolled_row_should_explain_instead_of_offering_it(self) -> None:
        administrator = _admin_with(VIEW, CONFIGURE)
        product = ProductFactory(name="Yogur Natural")

        detail = _detail_for(_open_panel(administrator, product), product)

        assert "Active el control para verificar la integridad." in detail
        assert "Verificar integridad" not in detail

    def test_the_physical_operation_panels_should_offer_no_verification(self) -> None:
        administrator, product = _controlled_product()

        for url_name in ("inventory:entry", "inventory:loss", "inventory:correction"):
            response = _login(administrator).get(
                reverse(url_name, args=[product.pk]),
                follow=True,
            )
            detail = _detail_for(response.content.decode(), product)
            assert "Verificar integridad" not in detail, url_name

    def test_the_verification_form_should_carry_the_list_state(self) -> None:
        administrator, product = _controlled_product()

        detail = _detail_for(
            _open_panel(administrator, product, params={"q": "papas"}),
            product,
        )

        assert "q=papas" in detail


class TestIntegrityVerdicts:
    """Each request renders exactly one named verdict and its two numbers."""

    def test_a_coherent_ledger_should_report_coherent_with_both_numbers(self) -> None:
        _, product = _controlled_product(quantity=10)

        response = _verify(_admin_with(VIEW), product)
        detail = _detail_for(response.content.decode(), product)

        assert "Coherente" in detail
        assert "Saldo guardado:" in detail
        assert "Suma del libro:" in detail
        assert "10" in detail
        assert "Saldo divergente" not in detail
        assert "Cadena corrupta" not in detail
        assert "Movimientos huérfanos" not in detail

    def test_a_divergence_should_report_both_numbers(self) -> None:
        product = _divergent_product()

        response = _verify(_admin_with(VIEW, CONFIGURE), product)
        detail = _detail_for(response.content.decode(), product)

        assert "Saldo divergente" in detail
        assert "99" in detail
        assert "10" in detail
        assert "Coherente" not in detail

    def test_a_broken_chain_should_report_the_chain_incident(self) -> None:
        _, product = _controlled_product(quantity=10)
        _seed_chain_corruption(product, broken_balance_after=999)

        response = _verify(_admin_with(VIEW, CONFIGURE), product)
        detail = _detail_for(response.content.decode(), product)

        assert "Cadena corrupta" in detail
        assert INCIDENT in detail
        assert "Reparar saldo" not in detail

    def test_orphaned_movements_should_report_the_orphan_incident(self) -> None:
        _, product = _controlled_product(quantity=10)
        _seed_orphan_beyond_generation(product)

        response = _verify(_admin_with(VIEW, CONFIGURE), product)
        detail = _detail_for(response.content.decode(), product)

        assert "Movimientos huérfanos" in detail
        assert INCIDENT in detail
        assert "Reparar saldo" not in detail

    def test_a_movement_without_a_balance_row_should_render_the_orphan_verdict(
        self,
    ) -> None:
        """A crafted URL may diagnose a Product nobody activated."""
        product = ProductFactory(name="Yogur Natural")
        _seed_movement_without_a_level(product)

        response = _verify(_admin_with(VIEW), product)
        detail = _detail_for(response.content.decode(), product)

        assert "Movimientos huérfanos" in detail
        assert re.search(r"Saldo guardado:.*?—.*?Suma del libro:", detail, re.DOTALL), (
            "an absent stored balance renders as the dash"
        )

    def test_a_verification_should_be_for_one_product_only(self) -> None:
        _, first = _controlled_product("Papas Clásicas", quantity=10)
        _, second = _controlled_product("Yogur Natural", quantity=20)
        viewer = _admin_with(VIEW)

        _verify(viewer, first)

        assert _integrity_audit_rows(first).count() == 1
        assert _integrity_audit_rows(second).count() == 0

    def test_a_never_controlled_product_should_explain_inline(self) -> None:
        product = ProductFactory(name="Yogur Natural")

        response = _verify(_admin_with(VIEW), product)
        detail = _detail_for(response.content.decode(), product)

        assert response.status_code == 400
        assert "nunca ha tenido control de existencias activo" in detail
        assert _integrity_audit_rows(product).count() == 0

    def test_a_verdict_whose_row_left_the_page_should_be_announced(self) -> None:
        """A diagnosis is never swallowed because its row moved off the page."""
        viewer = _admin_with(VIEW)
        _, product = _controlled_product(quantity=10)

        response = _verify(viewer, product, params={"state": "out_of_stock"})
        html = response.content.decode()

        assert _detail_for(html, product) == ""
        assert "Integridad: Coherente." in page_body(html)
        assert "Saldo guardado: 10." in page_body(html)
        assert "Suma del libro: 10." in page_body(html)

    def test_an_htmx_verification_should_answer_the_bare_region(self) -> None:
        _, product = _controlled_product(quantity=10)

        response = _verify(_admin_with(VIEW), product, htmx=True)
        html = response.content.decode()

        assert response.status_code == 200
        assert 'id="main-content"' not in html
        assert 'id="stock-results"' in html
        assert "Coherente" in _detail_for(html, product)


class TestIntegrityAudit:
    """The verdict is audited once, with its actor and both numbers."""

    def test_a_coherent_verdict_should_audit_both_numbers(self) -> None:
        viewer = _admin_with(VIEW)
        _, product = _controlled_product(quantity=10)

        _verify(viewer, product)

        row = _integrity_audit_rows(product).get()
        assert row.user_id == viewer.pk
        assert row.entity_type == "products.product"
        assert row.field == "stock_integrity.consistent"
        assert row.old_value == "10"
        assert row.new_value == "10"

    def test_a_divergent_verdict_should_audit_the_stored_balance_and_the_sum(
        self,
    ) -> None:
        viewer = _admin_with(VIEW)
        product = _divergent_product()

        _verify(viewer, product)

        row = _integrity_audit_rows(product).get()
        assert row.field == "stock_integrity.balance_divergence"
        assert row.old_value == "99"
        assert row.new_value == "10"

    def test_a_verification_should_change_neither_balance_nor_ledger(self) -> None:
        product = _divergent_product()
        movements_before = StockMovement.objects.filter(product=product).count()

        _verify(_admin_with(VIEW), product)

        assert StockLevel.objects.get(product=product).quantity == 99
        assert StockMovement.objects.filter(product=product).count() == movements_before


class TestRepairTrigger:
    """Reparar saldo appears only for a divergence, an adjust holder, a dialog."""

    def test_a_divergence_should_offer_repair_behind_the_shared_dialog(self) -> None:
        product = _divergent_product()
        administrator = _admin_with(VIEW, ADJUST, CONFIGURE)

        response = _verify(administrator, product)
        html = response.content.decode()
        detail = _detail_for(html, product)
        trigger = control_opening_tag(detail, "Reparar saldo")

        assert "data-confirm-open" in trigger
        assert 'data-confirm-title="Reparar saldo"' in trigger
        assert 'data-confirm-tone="danger"' in trigger
        assert 'data-confirm-target="#stock-results"' in trigger
        assert f"/inventario/{product.pk}/reparar/" in trigger
        assert "Recalcula la existencia guardada" in detail

    def test_a_coherent_verdict_should_offer_no_repair(self) -> None:
        administrator, product = _controlled_product(quantity=10)

        response = _verify(administrator, product)
        detail = _detail_for(response.content.decode(), product)

        assert "Coherente" in detail
        assert "Reparar saldo" not in detail

    def test_a_viewer_without_adjust_should_be_offered_no_repair(self) -> None:
        product = _divergent_product()
        viewer = _admin_with(VIEW, CONFIGURE)

        response = _verify(viewer, product)
        html = response.content.decode()
        detail = _detail_for(html, product)

        assert "Saldo divergente" in detail
        assert "Reparar saldo" not in detail
        assert confirm_trigger_count(html) == 1, "only the deactivation dialog"

    def test_a_view_only_holder_should_read_the_verdict_without_an_action(self) -> None:
        product = _divergent_product()
        viewer = _admin_with(VIEW)

        response = _verify(viewer, product)
        html = response.content.decode()
        detail = _detail_for(html, product)

        assert "Saldo divergente" in detail
        assert "Reparar saldo" not in detail
        assert "Desactivar control" not in detail
        assert confirm_trigger_count(html) == 0

    def test_an_incident_should_offer_no_action(self) -> None:
        administrator, product = _controlled_product(quantity=10)
        _seed_chain_corruption(product, broken_balance_after=999)

        response = _verify(administrator, product)
        html = response.content.decode()
        detail = _detail_for(html, product)

        assert INCIDENT in detail
        assert "Reparar saldo" not in detail
        assert confirm_trigger_count(html) == 1, "only the deactivation dialog"


class TestRepairing:
    """Repair recomputes from the ledger, is audited and re-renders the row."""

    def test_repair_should_recompute_the_balance_and_its_state(self) -> None:
        product = _divergent_product()
        administrator = _admin_with(VIEW, ADJUST, CONFIGURE)

        response = _repair(administrator, product, follow=True)
        html = response.content.decode()
        cells = _cells(_row_for(html, product.name))

        assert response.status_code == 200
        assert cells[1].strip() == "10"
        assert "Existencia baja" in cells[3]
        assert "Saldo conciliado" in page_body(html)
        assert StockLevel.objects.get(product=product).quantity == 10

    def test_repair_should_audit_the_repair_and_its_verdict(self) -> None:
        product = _divergent_product()
        administrator = _admin_with(VIEW, ADJUST, CONFIGURE)

        _repair(administrator, product)

        repair = _repair_audit_rows(product).get()
        assert repair.user_id == administrator.pk
        assert repair.field == "stock_quantity"
        assert repair.old_value == "99"
        assert repair.new_value == "10"
        verdict = _integrity_audit_rows(product).get()
        assert verdict.field == "stock_integrity.balance_divergence"
        assert verdict.user_id == administrator.pk

    def test_repair_should_never_append_a_movement(self) -> None:
        product = _divergent_product()
        administrator = _admin_with(VIEW, ADJUST, CONFIGURE)
        movements_before = StockMovement.objects.filter(product=product).count()

        _repair(administrator, product)

        assert StockMovement.objects.filter(product=product).count() == movements_before

    def test_repair_should_answer_htmx_with_the_collapsed_region_and_notice(
        self,
    ) -> None:
        product = _divergent_product()
        administrator = _admin_with(VIEW, ADJUST, CONFIGURE)

        response = _repair(administrator, product, htmx=True)
        html = response.content.decode()

        assert response.status_code == 200
        assert 'id="main-content"' not in html
        assert _detail_for(html, product) == ""
        assert "Saldo conciliado" in html
        assert "10" in html

    def test_repair_should_keep_the_active_filters_on_the_redirect(self) -> None:
        product = _divergent_product()
        administrator = _admin_with(VIEW, ADJUST, CONFIGURE)

        response = _repair(administrator, product, params={"q": "papas"})

        assert response.status_code == 302
        assert "q=papas" in response["Location"]

    def test_repair_should_refuse_a_broken_chain_and_leave_everything(self) -> None:
        administrator, product = _controlled_product(quantity=10)
        administrator = _admin_with(VIEW, ADJUST, CONFIGURE)
        _seed_chain_corruption(product, broken_balance_after=999)
        movements_before = StockMovement.objects.filter(product=product).count()

        response = _repair(administrator, product)
        detail = _detail_for(response.content.decode(), product)

        assert response.status_code == 400
        assert "El libro de existencias" in detail
        assert "Cadena corrupta" in detail
        assert StockLevel.objects.get(product=product).quantity == 10
        assert StockMovement.objects.filter(product=product).count() == movements_before
        assert _repair_audit_rows(product).count() == 0
        assert _integrity_audit_rows(product).count() == 0

    def test_repair_should_refuse_orphans_and_leave_everything(self) -> None:
        administrator, product = _controlled_product(quantity=10)
        administrator = _admin_with(VIEW, ADJUST, CONFIGURE)
        _seed_orphan_beyond_generation(product)

        response = _repair(administrator, product)
        detail = _detail_for(response.content.decode(), product)

        assert response.status_code == 400
        assert "Movimientos huérfanos" in detail
        assert StockLevel.objects.get(product=product).quantity == 10
        assert _repair_audit_rows(product).count() == 0
        assert _integrity_audit_rows(product).count() == 0

    def test_an_htmx_repair_refusal_should_answer_the_region_with_the_message(
        self,
    ) -> None:
        administrator, product = _controlled_product(quantity=10)
        administrator = _admin_with(VIEW, ADJUST, CONFIGURE)
        _seed_chain_corruption(product, broken_balance_after=999)

        response = _repair(administrator, product, htmx=True)
        html = response.content.decode()

        assert response.status_code == 200
        assert 'id="main-content"' not in html
        assert "El libro de existencias" in _detail_for(html, product)

    def test_repair_on_a_never_controlled_product_should_explain_inline(self) -> None:
        product = ProductFactory(name="Yogur Natural")
        administrator = _admin_with(VIEW, ADJUST)

        response = _repair(administrator, product)
        detail = _detail_for(response.content.decode(), product)

        assert response.status_code == 400
        assert "nunca ha tenido control de existencias activo" in detail
        assert _repair_audit_rows(product).count() == 0

    def test_the_repair_notice_should_be_absent_from_a_direct_list_visit(self) -> None:
        """The message travels in the signed token, never as free query text."""
        product = _divergent_product()
        administrator = _admin_with(VIEW, ADJUST, CONFIGURE)
        _repair(administrator, product)

        html = _html(administrator)

        assert "Saldo conciliado" not in html
