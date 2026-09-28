"""Audit-wiring tests for the pricing domain (ticket 11).

PriceList and PriceListItem operations must each emit exactly the
semantic rows (PRICE_LIST_CREATED/UPDATED/DEFAULT_CHANGED/DEACTIVATED/
ACTIVATED and PRICE_CHANGED) with the acting User as ``user`` and the
correct entity (the list or the item). No-op operations emit nothing, and
a failed audit write aborts the business write (same transaction).
"""

import pytest

from apps.accounts.tests.factories import AdminFactory
from apps.audit.models import AuditLog
from apps.pricing.models import PriceList
from apps.pricing.services import (
    activate_pricelist,
    add_pricelist_item,
    create_pricelist,
    deactivate_pricelist,
    remove_pricelist_item,
    set_default_pricelist,
    update_pricelist,
    update_pricelist_item,
)
from apps.products.tests.factories import ProductFactory


def _default_pricelist() -> PriceList:
    """Return the single default list seeded by the bootstrap migration."""
    return PriceList.objects.get(is_default=True)


@pytest.mark.django_db
class TestCreatePriceListAudit:
    """create_pricelist leaves exactly one PRICE_LIST_CREATED row."""

    def test_create_should_record_single_row_with_actor_and_entity(self) -> None:
        """The list is the entity; the Administrator is the actor."""
        administrator = AdminFactory()
        created = create_pricelist(name="Lista Centro", actor=administrator)
        rows = AuditLog.objects.filter(
            action=AuditLog.Action.PRICE_LIST_CREATED,
            entity_type="pricing.pricelist",
            entity_id=created.pk,
        )
        assert rows.count() == 1
        row = rows.get()
        assert row.user_id == administrator.pk

    def test_create_when_audit_fails_should_rollback_creation(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A failing audit write aborts the operation: no list, no orphan."""
        from apps.audit.exceptions import AuditLogWriteError

        def explode(**_: object) -> AuditLog:
            raise AuditLogWriteError()

        monkeypatch.setattr(
            "apps.pricing.services.log_action",
            explode,
        )
        with pytest.raises(AuditLogWriteError):
            create_pricelist(name="Lista Fantasma")
        assert not PriceList.objects.filter(name="Lista Fantasma").exists()
        assert AuditLog.objects.filter(entity_type="pricing.pricelist").count() == 0


@pytest.mark.django_db
class TestUpdatePriceListAudit:
    """update_pricelist emits one PRICE_LIST_UPDATED row per changed field."""

    def test_update_fields_should_emit_one_row_per_field(self) -> None:
        """A name+code edit produces two rows with old/new values."""
        administrator = AdminFactory()
        price_list = create_pricelist(
            name="Lista Centro", code="OLD", actor=administrator
        )
        old_name = price_list.name
        update_pricelist(
            price_list, name="Lista Norte", code="NEW", actor=administrator
        )
        rows = list(
            AuditLog.objects.filter(
                action=AuditLog.Action.PRICE_LIST_UPDATED, entity_id=price_list.pk
            ).order_by("field")
        )
        by_field = {row.field: row for row in rows}
        assert set(by_field) == {"name", "code"}
        assert by_field["name"].user_id == administrator.pk
        assert by_field["name"].old_value == old_name
        assert by_field["name"].new_value == "Lista Norte"
        assert by_field["code"].old_value == "OLD"
        assert by_field["code"].new_value == "NEW"

    def test_update_when_nothing_changed_should_emit_no_rows(self) -> None:
        """Re-submitting identical values writes no audit rows."""
        price_list = create_pricelist(name="Lista Centro", code="C1")
        update_pricelist(
            price_list,
            name=price_list.name,
            code=price_list.code,
            actor=AdminFactory(),
        )
        assert (
            AuditLog.objects.filter(
                action=AuditLog.Action.PRICE_LIST_UPDATED, entity_id=price_list.pk
            ).count()
            == 0
        )


@pytest.mark.django_db
class TestDefaultChangeAudit:
    """set_default_pricelist records both sides of the handover."""

    def test_promotion_should_record_old_default_loses_and_new_wins(self) -> None:
        """Two PRICE_LIST_DEFAULT_CHANGED rows reference both real pks."""
        administrator = AdminFactory()
        old_default = _default_pricelist()
        promoted = create_pricelist(name="Lista Nueva", actor=administrator)
        set_default_pricelist(promoted, actor=administrator)
        rows = list(
            AuditLog.objects.filter(
                action=AuditLog.Action.PRICE_LIST_DEFAULT_CHANGED
            ).order_by("old_value")
        )
        assert rows[0].entity_id == promoted.pk
        assert rows[0].user_id == administrator.pk
        assert rows[0].field == "is_default"
        assert (rows[0].old_value, rows[0].new_value) == ("false", "true")
        assert rows[1].entity_id == old_default.pk
        assert (rows[1].old_value, rows[1].new_value) == ("true", "false")

    def test_promotion_when_already_default_should_emit_no_rows(self) -> None:
        """Promoting the current default is a no-op and records nothing."""
        default = _default_pricelist()
        set_default_pricelist(default, actor=AdminFactory())
        assert (
            AuditLog.objects.filter(
                action=AuditLog.Action.PRICE_LIST_DEFAULT_CHANGED
            ).count()
            == 0
        )


@pytest.mark.django_db
class TestPriceListActivationAudit:
    """deactivate/activate emit one semantic row per real transition."""

    def test_full_cycle_should_be_traceable(self) -> None:
        """created -> deactivated -> (idempotent) -> activated is explicit."""
        administrator = AdminFactory()
        price_list = create_pricelist(name="Lista Centro", actor=administrator)
        deactivate_pricelist(price_list, actor=administrator)
        deactivate_pricelist(price_list, actor=administrator)  # no extra row
        activate_pricelist(price_list, actor=administrator)
        actions = list(
            AuditLog.objects.filter(entity_id=price_list.pk)
            .order_by("created_at", "id")
            .values_list("action", "field", "old_value", "new_value")
        )
        assert actions == [
            (AuditLog.Action.PRICE_LIST_CREATED, None, None, None),
            (AuditLog.Action.PRICE_LIST_DEACTIVATED, "is_active", "true", "false"),
            (AuditLog.Action.PRICE_LIST_ACTIVATED, "is_active", "false", "true"),
        ]


@pytest.mark.django_db
class TestPriceListItemAudit:
    """Item operations emit PRICE_CHANGED rows with correct entity/values."""

    def test_add_should_record_price_from_none(self) -> None:
        """Adding a price records old=None -> new price against the item."""
        administrator = AdminFactory()
        price_list = _default_pricelist()
        product = ProductFactory()
        item = add_pricelist_item(price_list, product, 2000, actor=administrator)
        rows = AuditLog.objects.filter(
            action=AuditLog.Action.PRICE_CHANGED, entity_id=item.pk
        )
        assert rows.count() == 1
        row = rows.get()
        assert row.user_id == administrator.pk
        assert row.entity_type == "pricing.pricelistitem"
        assert row.field == "price"
        assert row.old_value is None
        assert row.new_value == "2000"

    def test_price_update_should_record_old_and_new(self) -> None:
        """A price-only edit records the old->new values against the item."""
        price_list = _default_pricelist()
        product = ProductFactory()
        item = add_pricelist_item(price_list, product, 2000)
        update_pricelist_item(item, product=product, price=2500, actor=AdminFactory())
        rows = list(
            AuditLog.objects.filter(entity_id=item.pk).order_by("created_at", "id")
        )
        assert [row.action for row in rows] == [
            AuditLog.Action.PRICE_CHANGED,
            AuditLog.Action.PRICE_CHANGED,
        ]
        assert (rows[0].old_value, rows[0].new_value) == (None, "2000")
        assert (rows[1].old_value, rows[1].new_value) == ("2000", "2500")

    def test_price_when_unchanged_should_emit_no_rows(self) -> None:
        """Updating with the same price is a no-op and records nothing."""
        price_list = _default_pricelist()
        product = ProductFactory()
        item = add_pricelist_item(price_list, product, 2000)
        before = AuditLog.objects.count()
        update_pricelist_item(item, product=product, price=2000)
        assert AuditLog.objects.count() == before

    def test_product_switch_should_record_product_and_price(self) -> None:
        """A product switch logs a product row and a price row (new item pk)."""
        administrator = AdminFactory()
        price_list = _default_pricelist()
        old_product = ProductFactory()
        new_product = ProductFactory()
        item = add_pricelist_item(price_list, old_product, 2000)
        original_item_pk = item.pk
        new_item = update_pricelist_item(
            item, product=new_product, price=3000, actor=administrator
        )
        rows = list(
            AuditLog.objects.filter(
                action=AuditLog.Action.PRICE_CHANGED,
                entity_id=new_item.pk,
            ).order_by("field")
        )
        by_field = {row.field: row for row in rows}
        assert set(by_field) == {"product", "price"}
        assert by_field["product"].entity_type == "pricing.pricelistitem"
        assert by_field["product"].user_id == administrator.pk
        assert by_field["product"].old_value == str(old_product.pk)
        assert by_field["product"].new_value == str(new_product.pk)
        assert by_field["price"].old_value == "2000"
        assert by_field["price"].new_value == "3000"
        # The add row stays attached to the removed pk; the switch rows move
        # to the surviving (re-created) item's pk. (``item.pk`` is nulled by
        # its ``delete()``, so the original pk must be captured up front.)
        assert (
            AuditLog.objects.filter(
                entity_id=original_item_pk,
                field="price",
            ).count()
            == 1
        )

    def test_remove_should_record_price_to_none(self) -> None:
        """Removing a price records old=price -> None against the removed item.

        The removed item's own primary key is the audited entity. ``delete()``
        nulls the instance's pk, so the service has to capture it first: this
        assertion pins that the removal row really names the item (filtering on
        ``item.pk`` after the removal would silently match the ``None`` it just
        became, and pass even if the service recorded nothing).
        """
        price_list = _default_pricelist()
        product = ProductFactory()
        item = add_pricelist_item(price_list, product, 2000)
        item_id = item.pk
        remove_pricelist_item(item, actor=AdminFactory())
        rows = AuditLog.objects.filter(
            action=AuditLog.Action.PRICE_CHANGED,
            entity_id=item_id,
            field="price",
            new_value__isnull=True,
        )
        assert rows.count() == 1
        row = rows.get()
        assert row.entity_id == item_id
        assert (row.old_value, row.new_value) == ("2000", None)
