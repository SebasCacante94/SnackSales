"""Ticket 06: the sale-cancellation acceptance matrix, closed and verified.

This module is the final cross-slice pass over ``docs/specs/sale-cancellation.md``
and ADR 0021. It does not introduce behavior: it proves the behavior the
earlier tickets shipped, scenario by scenario.

Two matrices live here at the service/ledger seam:

* **N1-N8**, the sequences the new implementation can produce. Every positive
  modification delta obeys ``max(0, min(R, P))``, the cancellation writes
  ``max(0, P)``, and the two return doors never spend the same units.
* **H1-H4**, the inherited states the previous implementation could leave in
  the ledger. Historical positive ``sale_modification`` rows are never
  rewritten; the cancellation writes zero and the linked-entry quota is
  bounded by ``outstanding``.

``ACCEPTANCE_COVERAGE`` maps every AC-01..AC-35 row of the approved matrix to
the automated tests that prove it, including the rows covered by the earlier
tickets' suites. The coverage test
``test_acceptance_matrix_when_read_from_the_spec_should_cover_every_row``
parses the durable spec, imports each referenced test and fails if a row was
silently dropped or a reference stopped existing. It does not re-prove the
referenced suites inside this module: the map is the record that they are the
evidence. No JavaScript or browser harness is added: the native-form,
``400``/``409`` and receipt guarantees are markup/HTTP assertions in the
referenced suites.
"""

from __future__ import annotations

import importlib
import re
from pathlib import Path
from typing import Any, NamedTuple, cast

import pytest
from django.test import Client as HttpClient
from django.urls import reverse

from apps.accounts.models import User
from apps.accounts.tests.factories import AdministratorFactory, VendorFactory
from apps.audit.models import AuditLog
from apps.customers.models import Client
from apps.customers.tests.factories import ClientFactory
from apps.inventory.exceptions import (
    EntryExceedsReentryQuotaError,
    PriorGenerationReturnError,
    SaleReturnExceedsPendingError,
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
from apps.sales.models import Sale, SaleItem
from apps.sales.services import cancel_sale, modify_sale
from apps.sales.tests.sale_setup import controlled_sale, register_sale_with_lines

pytestmark = pytest.mark.django_db

REASON = Sale.CancellationReason.VENTA_DUPLICADA
CANCELLATION = StockMovement.Kind.SALE_CANCELLATION
MODIFICATION = StockMovement.Kind.SALE_MODIFICATION


class CoverageCase(NamedTuple):
    """One live test that proves an acceptance row."""

    module: str
    node: str


def _case(module: str, node: str) -> CoverageCase:
    """Return a coverage reference to one test in the ``apps`` test tree."""
    dotted = f"apps/{module}".removesuffix(".py").replace("/", ".")
    return CoverageCase(dotted, node)


def _balance(level: StockLevel) -> int:
    """Return the stored balance after refreshing it from the database."""
    level.refresh_from_db()
    return level.quantity


def _ledger_total(product: Product) -> int:
    """Return the sum of every movement delta (the balance invariant)."""
    return sum(
        StockMovement.objects.filter(product=product).values_list("delta", flat=True)
    )


def _movement_deltas(product: Product, kind: str) -> list[int]:
    """Return the deltas of one movement kind in per-product sequence order."""
    return list(
        StockMovement.objects.filter(product=product, kind=kind)
        .order_by("seq")
        .values_list("delta", flat=True)
    )


#: Every row of the approved AC-01..AC-35 matrix and the automated tests that
#: prove it. The final entry in each row is usually the narrowest test; the
#: earlier ones are the ticket that shipped the slice. A row without a live
#: reference fails at the bottom of this module.
ACCEPTANCE_COVERAGE: dict[str, tuple[CoverageCase, ...]] = {
    "AC-01": (
        _case(
            "sales/tests/test_cancel_stock.py",
            "TestCancellationRestitution"
            "::test_cancel_when_one_line_has_pending_should_restitute_it_once",
        ),
        _case(
            "sales/tests/test_sale_cancellation_acceptance.py",
            "TestNewImplementationMatrix"
            "::test_cancel_when_reduction_leaves_pending_should_restore_the_remainder",
        ),
        _case(
            "sales/tests/test_sale_cancellation_acceptance.py",
            "TestCrossSliceAcceptance"
            "::test_cancel_when_sale_is_active_should_increment_the_version_once",
        ),
    ),
    "AC-02": (
        _case(
            "sales/tests/test_cancel_stock.py",
            "TestCancellationRestitution"
            "::test_cancel_when_several_lines_have_pending_should_restitute_each",
        ),
    ),
    "AC-03": (
        _case(
            "sales/tests/test_cancel_stock.py",
            "TestCancellationRestitution"
            "::test_cancel_when_sale_was_modified_should_restitute_the_net_pending",
        ),
        _case(
            "sales/tests/test_sale_cancellation_acceptance.py",
            "TestNewImplementationMatrix"
            "::test_cancel_when_reduction_leaves_pending_should_restore_the_remainder",
        ),
    ),
    "AC-04": (
        _case(
            "sales/tests/test_cancel_stock.py",
            "TestCancellationRestitution"
            "::test_cancel_when_sale_was_modified_should_restitute_the_net_pending",
        ),
    ),
    "AC-05": (
        _case(
            "sales/tests/test_cancel_stock.py",
            "TestCancellationRestitution"
            "::test_cancel_when_sale_predates_control_should_write_no_movement",
        ),
    ),
    "AC-06": (
        _case(
            "sales/tests/test_cancel_stock.py",
            "TestCancellationRestitution"
            "::test_cancel_when_sale_is_already_cancelled_should_keep_the_stored_reason",
        ),
    ),
    "AC-07": (
        _case(
            "sales/tests/test_cancel_stock.py",
            "TestConcurrentCancelation"
            "::test_cancel_when_two_connections_race_should_restitute_once",
        ),
    ),
    "AC-08": (
        _case(
            "sales/tests/test_cancel_stock.py",
            "TestCancellationRestitution"
            "::test_cancel_when_sale_is_already_cancelled_should_keep_the_stored_reason",
        ),
        _case(
            "sales/tests/test_cancel_stock.py",
            "TestCancellationOverHttp"
            "::test_cancel_when_contention_clears_should_restitute_once",
        ),
    ),
    "AC-09": (
        _case(
            "sales/tests/test_cancel_stock.py",
            "TestCancellationRestitution"
            "::test_cancel_when_vendor_does_not_own_the_sale_should_refuse_without_movement",
        ),
        _case(
            "sales/tests/test_cancel_stock.py",
            "TestCancellationOverHttp"
            "::test_cancel_when_vendor_requests_a_foreign_sale_should_answer_404",
        ),
    ),
    "AC-10": (
        _case(
            "sales/tests/test_cancel_stock.py",
            "TestCancellationRestitution"
            "::test_cancel_when_administrator_cancels_any_sale_should_record_their_actor",
        ),
        _case(
            "sales/tests/test_cancel_stock.py",
            "TestCancellationOverHttp"
            "::test_cancel_when_administrator_uses_the_admin_route_should_record_their_actor",
        ),
    ),
    "AC-11": (
        _case(
            "sales/tests/test_vendor_my_sales_views.py",
            "TestVendorCancelPost::test_cancel_without_reason_re_renders_the_form",
        ),
        _case(
            "sales/tests/test_cancel_stock.py",
            "TestCancellationRestitution"
            "::test_cancel_when_reason_is_invalid_should_leave_stock_untouched",
        ),
    ),
    "AC-12": (
        _case(
            "sales/tests/test_vendor_my_sales_views.py",
            "TestVendorCancelPost::test_cancel_reason_otro_requires_a_note",
        ),
        _case(
            "sales/tests/test_cancel_stock.py",
            "TestCancellationRestitution"
            "::test_cancel_when_reason_is_invalid_should_leave_stock_untouched",
        ),
    ),
    "AC-13": (
        _case(
            "sales/tests/test_cancel_stock.py",
            "TestCancellationRestitution"
            "::test_cancel_when_stock_changed_after_registration_should_use_the_locked_balance",
        ),
    ),
    "AC-14": (
        _case(
            "inventory/tests/test_models.py",
            "TestCancellationUniquenessConstraint"
            "::test_a_second_cancellation_for_the_same_sale_and_product_is_rejected",
        ),
        _case(
            "sales/tests/test_cancel_stock.py",
            "TestConcurrentCancelation"
            "::test_cancel_when_two_connections_race_should_restitute_once",
        ),
    ),
    "AC-15": (
        _case(
            "inventory/tests/test_services.py",
            "TestSaleStockReconciliation"
            "::test_reconciliation_when_pending_equals_the_line_should_match_cancellation",
        ),
        _case(
            "inventory/tests/test_services.py",
            "TestSaleStockReconciliation"
            "::test_reconciliation_when_pending_is_below_the_line_should_cap_both",
        ),
        _case(
            "sales/tests/test_sale_cancellation_acceptance.py",
            "TestCrossSliceAcceptance"
            "::test_remove_all_lines_and_cancel_when_pending_equals_the_line_should_match",
        ),
    ),
    "AC-16": (
        _case(
            "sales/tests/test_cancel_stock.py",
            "TestCancellationRestitution"
            "::test_cancel_when_deduction_is_in_a_closed_generation_should_keep_its_quota",
        ),
    ),
    "AC-17": (
        _case(
            "sales/tests/test_cancel_stock.py",
            "TestCancellationRestitution"
            "::test_cancel_when_control_is_inactive_should_write_no_movement_or_debt",
        ),
    ),
    "AC-18": (
        _case(
            "sales/tests/test_cancel_stock.py",
            "TestCancellationOverHttp"
            "::test_cancel_when_stock_is_contended_over_http_should_answer_409",
        ),
        _case(
            "sales/tests/test_cancel_screen.py",
            "TestCancellationScreenSurface"
            "::test_vendor_form_when_rendered_should_be_native_and_stay_on_its_surface",
        ),
    ),
    "AC-19": (
        _case(
            "sales/tests/test_cancelled_receipt_band.py",
            "TestEveryReceiptSurface"
            "::test_a_cancelled_surface_should_show_band_badge_and_facts",
        ),
        _case(
            "sales/tests/test_cancelled_receipt_band.py",
            "TestTheCancellationFacts::test_the_block_should_state_when_and_by_whom",
        ),
        _case(
            "sales/tests/test_cancelled_receipt_band.py",
            "TestThePrimaryState"
            "::test_a_prior_modification_should_stay_as_historical_reference",
        ),
    ),
    "AC-20": (
        _case(
            "reports/tests/test_dashboard_cancelled_sales.py",
            "test_when_cancelled_later_should_leave_the_original_period",
        ),
        _case(
            "sales/tests/test_views.py",
            "TestAdminSalesAggregatedTotals"
            "::test_without_a_status_filter_totals_include_cancelled_sales_as_a_subtotal",
        ),
        _case(
            "sales/tests/test_export_view.py",
            "TestExportScope::test_status_filter_should_scope_the_file",
        ),
    ),
    "AC-21": (
        _case(
            "sales/tests/test_cancel_stock.py",
            "TestCancellationRestitution"
            "::test_cancel_should_leave_the_consistency_check_coherent",
        ),
    ),
    "AC-22": (
        _case(
            "sales/tests/test_modify_cancel.py",
            "TestModifySaleStockAdjustment"
            "::test_modify_when_sale_predates_control_should_write_no_movement",
        ),
        _case(
            "sales/tests/test_modify_cancel.py",
            "TestModifySaleStockAdjustment"
            "::test_modify_when_removing_a_never_deducted_line_should_write_no_movement",
        ),
    ),
    "AC-23": (
        _case(
            "sales/tests/test_modify_cancel.py",
            "TestModifySaleStockAdjustment"
            "::test_modify_when_reducing_beyond_the_pending_should_apply_only_the_pending",
        ),
    ),
    "AC-24": (
        _case(
            "sales/tests/test_cancel_stock.py",
            "TestCancellationRestitution"
            "::test_cancel_after_a_capped_reduction_should_write_no_movement",
        ),
    ),
    "AC-25": (
        _case(
            "sales/tests/test_cancel_stock.py",
            "TestCancellationRestitution"
            "::test_cancel_when_sale_increased_in_a_new_generation_should_restitute_it",
        ),
    ),
    "AC-26": (
        _case(
            "sales/tests/test_cancel_stock.py",
            "TestCancellationRestitution"
            "::test_record_sale_return_when_sale_was_cancelled_should_name_the_cancellation",
        ),
    ),
    "AC-27": (
        _case(
            "sales/tests/test_cancel_stock.py",
            "TestCancellationRestitution"
            "::test_cancel_with_a_historical_positive_modification_should_net_its_quota",
        ),
        _case(
            "sales/tests/test_sale_cancellation_acceptance.py",
            "TestNewImplementationMatrix"
            "::test_cancel_when_control_inactive_then_reactivated_should_use_linked_door",
        ),
        _case(
            "sales/tests/test_sale_cancellation_acceptance.py",
            "TestHistoricalMatrix"
            "::test_cancel_when_historical_restock_in_closed_generation_should_net_quota",
        ),
    ),
    "AC-28": (
        _case(
            "sales/tests/test_cancel_stock.py",
            "TestCancellationRestitution"
            "::test_cancel_when_generation_closes_should_not_inflate_the_linked_entry_quota",
        ),
        _case(
            "sales/tests/test_sale_cancellation_acceptance.py",
            "TestHistoricalMatrix"
            "::test_reactivate_when_a_cancellation_preceded_should_not_inflate_the_quota",
        ),
    ),
    "AC-29": (
        _case(
            "sales/tests/test_sale_cancellation_acceptance.py",
            "TestNewImplementationMatrix"
            "::test_cancel_when_an_increase_is_followed_by_a_reduction_should_restore_the_net",
        ),
        _case(
            "sales/tests/test_cancel_stock.py",
            "TestCancellationRestitution"
            "::test_cancel_when_several_lines_have_pending_should_restitute_each",
        ),
    ),
    "AC-30": (
        _case(
            "sales/tests/test_audit.py",
            "TestCancelSaleAudit::test_cancel_should_record_the_reason",
        ),
        _case(
            "audit/tests/test_filters.py",
            "TestActionFilter::test_real_action_value_filters",
        ),
        _case(
            "sales/tests/test_sale_cancellation_acceptance.py",
            "TestCrossSliceAcceptance"
            "::test_audit_screen_when_filtered_by_cancelled_should_show_reason_and_note",
        ),
    ),
    "AC-31": (
        _case(
            "sales/tests/test_modify_cancel.py",
            "TestModifySaleStockAdjustment"
            "::test_modify_when_reducing_beyond_the_pending_should_apply_only_the_pending",
        ),
        _case(
            "sales/tests/test_modify_cancel.py",
            "TestModifySaleStockAdjustment"
            "::test_modify_when_a_prior_sequence_changed_the_pending_should_read_the_net",
        ),
    ),
    "AC-32": (
        _case(
            "sales/tests/test_cancel_stock.py",
            "TestCancellationRestitution"
            "::test_cancel_with_a_historical_positive_modification_should_net_its_quota",
        ),
        _case(
            "sales/tests/test_sale_cancellation_acceptance.py",
            "TestHistoricalMatrix"
            "::test_cancel_when_historical_restock_in_closed_generation_should_net_quota",
        ),
    ),
    "AC-33": (
        _case(
            "sales/tests/test_cancel_screen.py",
            "TestCancellationScreenSurface"
            "::test_vendor_form_when_rendered_should_be_native_and_stay_on_its_surface",
        ),
        _case(
            "sales/tests/test_vendor_my_sales_views.py",
            "TestVendorCancelPost::test_cancel_without_reason_re_renders_the_form",
        ),
        _case(
            "sales/tests/test_cancel_stock.py",
            "TestCancellationOverHttp"
            "::test_cancel_when_stock_is_contended_over_http_should_answer_409",
        ),
    ),
    "AC-34": (
        _case(
            "sales/tests/test_sale_cancellation_acceptance.py",
            "TestHistoricalMatrix"
            "::test_cancel_when_historical_over_restock_should_not_repair_inflation",
        ),
    ),
    "AC-35": (
        _case(
            "sales/tests/test_modify_cancel.py",
            "TestModifySaleStockAdjustment"
            "::test_modify_when_deduction_is_in_a_closed_generation_should_not_restock",
        ),
    ),
}


class TestNewImplementationMatrix:
    """N1-N8: the sequences the capped writer and the cancellation produce."""

    def test_cancel_when_reduction_leaves_pending_should_restore_the_remainder(
        self,
    ) -> None:
        """N1: 10 sold, reduced to 5, cancellation returns the 5 still out."""
        world = controlled_sale(quantity=10, stock=20)
        item = SaleItem.objects.get(sale=world.sale, product=world.product)
        modify_sale(
            sale=world.sale,
            actor=world.vendor,
            items=[{"item": item, "product": None, "quantity": 5}],
        )
        assert pending_deduction(world.sale, world.product) == 5
        assert _balance(world.level) == 15

        cancel_sale(sale=world.sale, actor=world.vendor, reason=REASON)

        assert _movement_deltas(world.product, MODIFICATION) == [5]
        assert _movement_deltas(world.product, CANCELLATION) == [5]
        assert _balance(world.level) == 20
        assert pending_deduction(world.sale, world.product) == 0
        assert sale_linked_entry_quota(world.sale, world.product) == 0
        assert _ledger_total(world.product) == 20
        assert AuditLog.objects.filter(
            action=AuditLog.Action.SALE_MODIFIED, entity_id=world.sale.pk
        ).exists()
        assert AuditLog.objects.filter(
            action=AuditLog.Action.SALE_CANCELLED, entity_id=world.sale.pk
        ).exists()
        with pytest.raises(SaleReturnExceedsPendingError):
            record_sale_return(
                world.sale, world.product, quantity=1, actor=world.administrator
            )

    def test_cancel_when_increase_lands_in_same_generation_should_restore_sale(
        self,
    ) -> None:
        """N2: 10 sold and increased to 15: the cancellation returns 15."""
        world = controlled_sale(quantity=10, stock=20)
        item = SaleItem.objects.get(sale=world.sale, product=world.product)
        modify_sale(
            sale=world.sale,
            actor=world.vendor,
            items=[{"item": item, "product": None, "quantity": 15}],
        )
        assert pending_deduction(world.sale, world.product) == 15
        assert _balance(world.level) == 5

        cancel_sale(sale=world.sale, actor=world.vendor, reason=REASON)

        assert _movement_deltas(world.product, MODIFICATION) == [-5]
        assert _movement_deltas(world.product, CANCELLATION) == [15]
        assert _balance(world.level) == 20
        assert pending_deduction(world.sale, world.product) == 0
        assert sale_linked_entry_quota(world.sale, world.product) == 0
        assert _ledger_total(world.product) == 20
        with pytest.raises(SaleReturnExceedsPendingError):
            record_sale_return(
                world.sale, world.product, quantity=1, actor=world.administrator
            )

    def test_cancel_when_increase_lands_in_new_generation_should_restore_increase(
        self,
    ) -> None:
        """N3: the increase returns now; the closed-generation 10 stays linked."""
        world = controlled_sale(quantity=10, stock=20)
        deactivate_stock_control(world.product, actor=world.administrator)
        reopened = activate_stock_control(
            world.product, count=10, actor=world.administrator
        )
        item = SaleItem.objects.get(sale=world.sale, product=world.product)
        modify_sale(
            sale=world.sale,
            actor=world.vendor,
            items=[{"item": item, "product": None, "quantity": 15}],
        )
        assert pending_deduction(world.sale, world.product) == 5
        assert _balance(reopened) == 5

        cancel_sale(sale=world.sale, actor=world.vendor, reason=REASON)

        assert _movement_deltas(world.product, CANCELLATION) == [5]
        assert _balance(reopened) == 10
        assert pending_deduction(world.sale, world.product) == 0
        assert sale_linked_entry_quota(world.sale, world.product) == 10
        with pytest.raises(SaleReturnExceedsPendingError):
            record_sale_return(
                world.sale, world.product, quantity=1, actor=world.administrator
            )

        register_entry(
            world.product,
            quantity=10,
            origin=EntryOrigin.SALE_RETURN,
            actor=world.administrator,
            note="Devolución de la generación cerrada",
            sale=world.sale,
        )

        assert _balance(reopened) == 20
        assert sale_linked_entry_quota(world.sale, world.product) == 0
        assert _ledger_total(world.product) == 20

    def test_cancel_when_an_increase_is_followed_by_a_reduction_should_restore_the_net(
        self,
    ) -> None:
        """N4: the positive edit applies 3 of 5 pending; cancellation returns 2."""
        world = controlled_sale(quantity=10, stock=20)
        deactivate_stock_control(world.product, actor=world.administrator)
        reopened = activate_stock_control(
            world.product, count=10, actor=world.administrator
        )
        item = SaleItem.objects.get(sale=world.sale, product=world.product)
        modify_sale(
            sale=world.sale,
            actor=world.vendor,
            items=[{"item": item, "product": None, "quantity": 15}],
        )
        modify_sale(
            sale=world.sale,
            actor=world.vendor,
            items=[{"item": item, "product": None, "quantity": 12}],
        )
        assert pending_deduction(world.sale, world.product) == 2
        assert _movement_deltas(world.product, MODIFICATION) == [-5, 3]
        assert _balance(reopened) == 8

        cancel_sale(sale=world.sale, actor=world.vendor, reason=REASON)

        assert _movement_deltas(world.product, CANCELLATION) == [2]
        assert _balance(reopened) == 10
        assert pending_deduction(world.sale, world.product) == 0
        assert sale_linked_entry_quota(world.sale, world.product) == 10
        with pytest.raises(SaleReturnExceedsPendingError):
            record_sale_return(
                world.sale, world.product, quantity=1, actor=world.administrator
            )

        register_entry(
            world.product,
            quantity=10,
            origin=EntryOrigin.SALE_RETURN,
            actor=world.administrator,
            note="Devolución de la generación cerrada",
            sale=world.sale,
        )

        assert _balance(reopened) == 20
        assert sale_linked_entry_quota(world.sale, world.product) == 0
        assert _ledger_total(world.product) == 20

    def test_cancel_when_a_return_precedes_a_full_reduction_should_restore_nothing(
        self,
    ) -> None:
        """N5: after a 4-unit return, removing the 10-unit line applies only 6.

        The second line keeps the Sale non-empty (a Sale cannot have zero
        lines) and is deliberately uncontrolled, so it contributes no stock
        movement to the scenario.
        """
        admin = cast(User, AdministratorFactory())
        vendor = cast(User, VendorFactory())
        client = cast(Client, ClientFactory())
        product = cast(Product, ProductFactory(name="Papas Limón"))
        kept = cast(Product, ProductFactory(name="Papas BBQ"))
        level = activate_stock_control(product, count=20, actor=admin)
        sale = register_sale_with_lines(
            actor=vendor,
            client=client,
            lines=[(product, 10, 1500), (kept, 1, 2000)],
        )
        record_sale_return(sale, product, quantity=4, actor=admin)
        kept_item = SaleItem.objects.get(sale=sale, product=kept)
        assert pending_deduction(sale, product) == 6

        modify_sale(
            sale=sale,
            actor=vendor,
            items=[{"item": kept_item, "product": None, "quantity": 1}],
        )

        assert pending_deduction(sale, product) == 0
        assert _movement_deltas(product, MODIFICATION) == [6]
        assert _balance(level) == 20
        assert not SaleItem.objects.filter(sale=sale, product=product).exists()

        cancel_sale(sale=sale, actor=vendor, reason=REASON)

        assert not StockMovement.objects.filter(
            sale=sale, product=product, kind=CANCELLATION
        ).exists()
        assert _balance(level) == 20
        assert sale_linked_entry_quota(sale, product) == 0
        assert _ledger_total(product) == 20
        with pytest.raises(SaleReturnExceedsPendingError):
            record_sale_return(sale, product, quantity=1, actor=admin)

    def test_cancel_when_sale_predates_control_should_move_no_stock(self) -> None:
        """N6: activating control later never invents a deduction or a restitution."""
        admin = cast(User, AdministratorFactory())
        vendor = cast(User, VendorFactory())
        client = cast(Client, ClientFactory())
        product = cast(Product, ProductFactory(name="Papas Limón"))
        sale = register_sale_with_lines(
            actor=vendor, client=client, lines=[(product, 10, 1500)]
        )
        level = activate_stock_control(product, count=10, actor=admin)
        item = SaleItem.objects.get(sale=sale, product=product)

        modify_sale(
            sale=sale,
            actor=vendor,
            items=[{"item": item, "product": None, "quantity": 5}],
        )

        assert not StockMovement.objects.filter(
            sale=sale, product=product, kind=MODIFICATION
        ).exists()
        assert _balance(level) == 10
        assert pending_deduction(sale, product) == 0

        cancel_sale(sale=sale, actor=vendor, reason=REASON)

        assert not StockMovement.objects.filter(
            sale=sale, product=product, kind=CANCELLATION
        ).exists()
        assert _balance(level) == 10
        assert sale_linked_entry_quota(sale, product) == 0
        assert _ledger_total(product) == 10
        with pytest.raises(SaleReturnExceedsPendingError):
            record_sale_return(sale, product, quantity=1, actor=admin)

    def test_cancel_when_control_inactive_then_reactivated_should_use_linked_door(
        self,
    ) -> None:
        """N7: a frozen control writes nothing; the fresh count keeps 10 linked."""
        world = controlled_sale(quantity=10, stock=20)
        deactivate_stock_control(world.product, actor=world.administrator)
        cancel_sale(sale=world.sale, actor=world.vendor, reason=REASON)

        assert not StockMovement.objects.filter(
            sale=world.sale, kind=CANCELLATION
        ).exists()
        assert _balance(world.level) == 10

        reopened = activate_stock_control(
            world.product, count=10, actor=world.administrator
        )
        assert sale_linked_entry_quota(world.sale, world.product) == 10

        register_entry(
            world.product,
            quantity=10,
            origin=EntryOrigin.SALE_RETURN,
            actor=world.administrator,
            note="Devolución de la ruta",
            sale=world.sale,
        )

        assert _balance(reopened) == 20
        assert sale_linked_entry_quota(world.sale, world.product) == 0
        assert _ledger_total(world.product) == 20
        with pytest.raises(PriorGenerationReturnError):
            record_sale_return(
                world.sale, world.product, quantity=1, actor=world.administrator
            )

    def test_cancel_when_current_generation_return_landed_should_restore_rest(
        self,
    ) -> None:
        """N8: 10 sold, 3 returned: the cancellation returns the 7 still deducted."""
        world = controlled_sale(quantity=10, stock=20)
        record_sale_return(
            world.sale, world.product, quantity=3, actor=world.administrator
        )
        assert pending_deduction(world.sale, world.product) == 7
        assert _balance(world.level) == 13

        cancel_sale(sale=world.sale, actor=world.vendor, reason=REASON)

        assert _movement_deltas(world.product, CANCELLATION) == [7]
        assert _balance(world.level) == 20
        assert pending_deduction(world.sale, world.product) == 0
        assert sale_linked_entry_quota(world.sale, world.product) == 0
        assert _ledger_total(world.product) == 20
        with pytest.raises(SaleReturnExceedsPendingError):
            record_sale_return(
                world.sale, world.product, quantity=1, actor=world.administrator
            )


class TestHistoricalMatrix:
    """H1-H4: inherited rows are history; the formula nets them, never rewrites."""

    def test_cancel_when_historical_restock_in_closed_generation_should_net_quota(
        self,
    ) -> None:
        """H1: a historical +5 leaves P=-5: cancellation writes 0, quota is 5."""
        world = controlled_sale(quantity=10, stock=20)
        deactivate_stock_control(world.product, actor=world.administrator)
        reopened = activate_stock_control(
            world.product, count=10, actor=world.administrator
        )
        seed_historical_restock(world.sale, world.product, units=5, actor=world.vendor)
        assert pending_deduction(world.sale, world.product) == -5
        assert sale_linked_entry_quota(world.sale, world.product) == 5

        cancel_sale(sale=world.sale, actor=world.vendor, reason=REASON)

        assert not StockMovement.objects.filter(
            sale=world.sale, kind=CANCELLATION
        ).exists()
        assert _balance(reopened) == 15
        assert sale_linked_entry_quota(world.sale, world.product) == 5
        with pytest.raises(SaleReturnExceedsPendingError) as excinfo:
            record_sale_return(
                world.sale, world.product, quantity=1, actor=world.administrator
            )
        assert excinfo.value.pending == -5

        register_entry(
            world.product,
            quantity=5,
            origin=EntryOrigin.SALE_RETURN,
            actor=world.administrator,
            note="Devolución de la generación cerrada",
            sale=world.sale,
        )

        assert _balance(reopened) == 20
        assert sale_linked_entry_quota(world.sale, world.product) == 0
        assert _ledger_total(world.product) == 20
        assert _balance(world.level) == 20
        stored = Sale.objects.get(pk=world.sale.pk)
        stored_receipt = stored.receipt.number
        with pytest.raises(EntryExceedsReentryQuotaError):
            register_entry(
                world.product,
                quantity=1,
                origin=EntryOrigin.SALE_RETURN,
                actor=world.administrator,
                note="Devolución de más",
                sale=world.sale,
            )
        reread = Sale.objects.get(pk=world.sale.pk)
        assert reread.status == Sale.Status.CANCELLED
        assert reread.version == stored.version
        assert reread.receipt.number == stored_receipt

    def test_cancel_when_historical_restock_and_later_increase_should_net_outstanding(
        self,
    ) -> None:
        """H2: +4 historical and -3 current leave P=-1: the entry stops at 9."""
        world = controlled_sale(quantity=10, stock=20)
        deactivate_stock_control(world.product, actor=world.administrator)
        reopened = activate_stock_control(
            world.product, count=10, actor=world.administrator
        )
        seed_historical_restock(world.sale, world.product, units=4, actor=world.vendor)
        item = SaleItem.objects.get(sale=world.sale, product=world.product)
        modify_sale(
            sale=world.sale,
            actor=world.vendor,
            items=[{"item": item, "product": None, "quantity": 13}],
        )
        assert _movement_deltas(world.product, MODIFICATION) == [4, -3]
        assert pending_deduction(world.sale, world.product) == -1
        assert _balance(reopened) == 11
        assert sale_linked_entry_quota(world.sale, world.product) == 9

        cancel_sale(sale=world.sale, actor=world.vendor, reason=REASON)

        assert not StockMovement.objects.filter(
            sale=world.sale, kind=CANCELLATION
        ).exists()
        assert sale_linked_entry_quota(world.sale, world.product) == 9
        with pytest.raises(SaleReturnExceedsPendingError) as excinfo:
            record_sale_return(
                world.sale, world.product, quantity=1, actor=world.administrator
            )
        assert excinfo.value.pending == -1

        register_entry(
            world.product,
            quantity=9,
            origin=EntryOrigin.SALE_RETURN,
            actor=world.administrator,
            note="Devolución de la generación cerrada",
            sale=world.sale,
        )

        assert _balance(reopened) == 20
        assert sale_linked_entry_quota(world.sale, world.product) == 0
        assert _ledger_total(world.product) == 20

    def test_cancel_when_historical_over_restock_should_not_repair_inflation(
        self,
    ) -> None:
        """H3: a 15-unit inflation stays in the ledger; the cancellation writes 0."""
        admin = cast(User, AdministratorFactory())
        vendor = cast(User, VendorFactory())
        client = cast(Client, ClientFactory())
        product = cast(Product, ProductFactory(name="Papas Limón"))
        sale = register_sale_with_lines(
            actor=vendor, client=client, lines=[(product, 15, 1500)]
        )
        level = activate_stock_control(product, count=15, actor=admin)
        historical = seed_historical_restock(sale, product, units=15, actor=vendor)
        assert pending_deduction(sale, product) == -15
        assert _balance(level) == 30

        cancel_sale(sale=sale, actor=vendor, reason=REASON)

        assert not StockMovement.objects.filter(sale=sale, kind=CANCELLATION).exists()
        stored = StockMovement.objects.get(pk=historical.pk)
        assert (stored.kind, stored.delta) == (MODIFICATION, 15)
        assert _balance(level) == 30
        assert sale_linked_entry_quota(sale, product) == 0
        assert _ledger_total(product) == 30
        with pytest.raises(SaleReturnExceedsPendingError) as excinfo:
            record_sale_return(sale, product, quantity=1, actor=admin)
        assert excinfo.value.pending == -15
        report = check_stock_consistency(product, actor=admin)
        assert report.verdict is ConsistencyVerdict.CONSISTENT
        assert (report.stored_balance, report.ledger_sum) == (30, 30)

    def test_reactivate_when_a_cancellation_preceded_should_not_inflate_the_quota(
        self,
    ) -> None:
        """H4: H1 closes and reopens; prior deduction is 5, not 10, and 5 fits."""
        world = controlled_sale(quantity=10, stock=20)
        deactivate_stock_control(world.product, actor=world.administrator)
        reopened = activate_stock_control(
            world.product, count=10, actor=world.administrator
        )
        seed_historical_restock(world.sale, world.product, units=5, actor=world.vendor)
        cancel_sale(sale=world.sale, actor=world.vendor, reason=REASON)
        assert _balance(reopened) == 15
        assert sale_linked_entry_quota(world.sale, world.product) == 5

        deactivate_stock_control(world.product, actor=world.administrator)
        third = activate_stock_control(
            world.product, count=15, actor=world.administrator
        )
        assert third.control_generation == 3
        assert sale_linked_entry_quota(world.sale, world.product) == 5

        register_entry(
            world.product,
            quantity=5,
            origin=EntryOrigin.SALE_RETURN,
            actor=world.administrator,
            note="Devolución de la generación cerrada",
            sale=world.sale,
        )

        assert _balance(third) == 20
        assert sale_linked_entry_quota(world.sale, world.product) == 0
        assert _ledger_total(world.product) == 20
        with pytest.raises(PriorGenerationReturnError):
            record_sale_return(
                world.sale, world.product, quantity=1, actor=world.administrator
            )


class TestCrossSliceAcceptance:
    """The rows that join two slices with no single owning suite."""

    def test_audit_screen_when_filtered_by_cancelled_should_show_reason_and_note(
        self,
    ) -> None:
        """AC-30: filter by Venta cancelada and read the reason and note."""
        world = controlled_sale(quantity=2, stock=10)
        cancel_sale(
            sale=world.sale,
            actor=world.vendor,
            reason=Sale.CancellationReason.OTHER,
            notes="El cliente devolvió mercadería dañada.",
        )
        http = HttpClient()
        http.force_login(world.administrator)

        response = http.get(
            reverse("audit:list"), {"action": AuditLog.Action.SALE_CANCELLED}
        )

        assert response.status_code == 200
        body = response.content.decode()
        assert "Venta cancelada" in body
        assert "Motivo de cancelación" in body
        assert "Notas de cancelación" in body
        assert "El cliente devolvió mercadería dañada." in body
        assert str(world.sale.receipt.number) in body

    def test_cancel_when_sale_is_active_should_increment_the_version_once(self) -> None:
        """AC-01: the status change bumps the version once and keeps the receipt."""
        world = controlled_sale(quantity=3, stock=10)
        receipt_number = world.sale.receipt.number
        assert world.sale.version == 1

        cancel_sale(sale=world.sale, actor=world.vendor, reason=REASON)

        stored = Sale.objects.get(pk=world.sale.pk)
        assert stored.status == Sale.Status.CANCELLED
        assert stored.version == 2
        assert stored.receipt.number == receipt_number
        assert (
            AuditLog.objects.filter(
                action=AuditLog.Action.SALE_CANCELLED, entity_id=world.sale.pk
            ).count()
            == 2
        )
        assert _movement_deltas(world.product, CANCELLATION) == [3]

    def test_remove_all_lines_and_cancel_when_pending_equals_the_line_should_match(
        self,
    ) -> None:
        """AC-15: both public roads restock the same current-generation pending."""
        admin = cast(User, AdministratorFactory())
        vendor = cast(User, VendorFactory())
        client = cast(Client, ClientFactory())
        modified_product = cast(Product, ProductFactory(name="Papas Limón"))
        cancelled_product = cast(Product, ProductFactory(name="Papas Naturales"))
        kept = cast(Product, ProductFactory(name="Papas BBQ"))
        modified_level = activate_stock_control(modified_product, count=20, actor=admin)
        cancelled_level = activate_stock_control(
            cancelled_product, count=20, actor=admin
        )
        modified_sale = register_sale_with_lines(
            actor=vendor,
            client=client,
            lines=[(modified_product, 3, 1500), (kept, 1, 2000)],
        )
        cancelled_sale = register_sale_with_lines(
            actor=vendor,
            client=client,
            lines=[(cancelled_product, 3, 1500)],
        )
        kept_item = SaleItem.objects.get(sale=modified_sale, product=kept)

        modify_sale(
            sale=modified_sale,
            actor=vendor,
            items=[{"item": kept_item, "product": None, "quantity": 1}],
        )
        cancel_sale(sale=cancelled_sale, actor=vendor, reason=REASON)

        assert _balance(modified_level) == _balance(cancelled_level) == 20
        assert pending_deduction(modified_sale, modified_product) == 0
        assert pending_deduction(cancelled_sale, cancelled_product) == 0
        assert _movement_deltas(modified_product, MODIFICATION) == [3]
        assert _movement_deltas(cancelled_product, CANCELLATION) == [3]


class TestAcceptanceMatrix:
    """The coverage record is executable, not a comment that can silently rot."""

    def test_acceptance_matrix_when_read_from_the_spec_should_cover_every_row(
        self,
    ) -> None:
        """The §11 matrix has every row and each maps to a live automated test."""
        spec = (
            Path(__file__).resolve().parents[3]
            / "docs"
            / "specs"
            / "sale-cancellation.md"
        ).read_text(encoding="utf-8")
        matrix = spec.split("## 11. Matriz de aceptación", 1)[1].split("\n## ", 1)[0]
        declared = set(re.findall(r"^\| (AC-\d{2}) \|", matrix, flags=re.MULTILINE))
        expected = {f"AC-{number:02d}" for number in range(1, 36)}

        assert declared == expected
        assert set(ACCEPTANCE_COVERAGE) == expected

        for row, references in ACCEPTANCE_COVERAGE.items():
            assert references, f"{row} has no covering test"
            for reference in references:
                _resolve_test(reference, row)


def _resolve_test(reference: CoverageCase, row: str) -> None:
    """Resolve one coverage node id, failing loudly if it no longer exists."""
    target: Any = importlib.import_module(reference.module)
    for part in reference.node.split("::"):
        target = getattr(target, part, None)
    assert callable(target), f"{row} points at a missing test: {reference}"
