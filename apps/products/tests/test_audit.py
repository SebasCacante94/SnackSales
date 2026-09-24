"""Audit-wiring tests for the products domain (ticket 11).

Product lifecycle operations must each emit exactly the semantic row
(PRODUCT_CREATED/UPDATED/DEACTIVATED/ACTIVATED) with the acting User as
``user`` and the Product as the ``entity``. Field-level edits produce one
row per changed field, no-op operations emit nothing, and a failed audit
write aborts the business write (same transaction).
"""

import pytest

from apps.accounts.tests.factories import AdminFactory
from apps.audit.models import AuditLog
from apps.products.models import Product
from apps.products.services import (
    activate_product,
    create_product,
    deactivate_product,
    update_product,
)
from apps.products.tests.photo import make_photo


@pytest.mark.django_db
class TestCreateProductAudit:
    """create_product leaves exactly one PRODUCT_CREATED row."""

    def test_create_should_record_single_row_with_actor_and_entity(self) -> None:
        """The Product is the entity; the Administrator is the actor."""
        administrator = AdminFactory()
        created = create_product(name="Papas Limón", actor=administrator)
        rows = AuditLog.objects.filter(
            action=AuditLog.Action.PRODUCT_CREATED,
            entity_type="products.product",
            entity_id=created.pk,
        )
        assert rows.count() == 1
        row = rows.get()
        assert row.user_id == administrator.pk

    def test_create_when_audit_fails_should_rollback_creation(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A failing audit write aborts the operation: no product, no orphan."""
        from apps.audit.exceptions import AuditLogWriteError

        def explode(**_: object) -> AuditLog:
            raise AuditLogWriteError()

        monkeypatch.setattr(
            "apps.products.services.log_action",
            explode,
        )
        with pytest.raises(AuditLogWriteError):
            create_product(name="Papas Fantasma")
        assert not Product.objects.filter(name="Papas Fantasma").exists()
        assert AuditLog.objects.filter(entity_type="products.product").count() == 0


@pytest.mark.django_db
class TestUpdateProductAudit:
    """update_product emits one PRODUCT_UPDATED row per changed field."""

    def test_update_multiple_fields_should_emit_one_row_per_field(self) -> None:
        """A two-field edit produces two rows with old/new values."""
        administrator = AdminFactory()
        product = create_product(name="Papas Limón", code="OLD")
        old_name = product.name
        update_product(
            product,
            name="Papas Limón y Sal",
            code="NEW",
            description="",
            actor=administrator,
        )
        rows = list(
            AuditLog.objects.filter(
                action=AuditLog.Action.PRODUCT_UPDATED, entity_id=product.pk
            ).order_by("field")
        )
        by_field = {row.field: row for row in rows}
        assert set(by_field) == {"name", "code"}
        assert by_field["name"].user_id == administrator.pk
        assert by_field["name"].old_value == old_name
        assert by_field["name"].new_value == "Papas Limón y Sal"
        assert by_field["code"].old_value == "OLD"
        assert by_field["code"].new_value == "NEW"

    def test_update_when_nothing_changed_should_emit_no_rows(self) -> None:
        """Re-submitting identical values writes no audit rows."""
        product = create_product(name="Papas Limón", code="C1", description="d")
        update_product(
            product,
            name=product.name,
            code=product.code,
            description=product.description,
            actor=AdminFactory(),
        )
        assert (
            AuditLog.objects.filter(
                action=AuditLog.Action.PRODUCT_UPDATED, entity_id=product.pk
            ).count()
            == 0
        )

    def test_photo_replacement_should_emit_single_photo_row_with_old_and_new_names(
        self,
    ) -> None:
        """Replacing the photo records one row with before/after file names."""
        administrator = AdminFactory()
        product = create_product(name="Papas Limón", photo=make_photo(name="vieja"))
        old_name = product.photo.name
        assert old_name

        update_product(
            product,
            name=product.name,
            code=product.code,
            description=product.description,
            photo=make_photo(name="nueva"),
            actor=administrator,
        )

        rows = list(
            AuditLog.objects.filter(
                action=AuditLog.Action.PRODUCT_UPDATED, entity_id=product.pk
            )
        )
        assert len(rows) == 1
        row = rows[0]
        assert row.field == "photo"
        assert row.user_id == administrator.pk
        assert row.old_value == old_name
        assert row.new_value == product.photo.name

    def test_clearing_photo_should_emit_photo_row_with_empty_new_value(self) -> None:
        """Removing the photo records the file name as before and '' as after."""
        administrator = AdminFactory()
        product = create_product(name="Papas Limón", photo=make_photo(name="vieja"))
        old_name = product.photo.name
        assert old_name

        update_product(
            product,
            name=product.name,
            code=product.code,
            description=product.description,
            clear_photo=True,
            actor=administrator,
        )

        rows = list(
            AuditLog.objects.filter(
                action=AuditLog.Action.PRODUCT_UPDATED, entity_id=product.pk
            )
        )
        assert len(rows) == 1
        row = rows[0]
        assert row.field == "photo"
        assert row.old_value == old_name
        assert row.new_value == ""

    def test_keeping_photo_should_emit_no_photo_row(self) -> None:
        """Leaving the photo untouched writes no photo audit row."""
        product = create_product(name="Papas Limón", photo=make_photo(name="vieja"))

        update_product(
            product,
            name=product.name,
            code=product.code,
            description=product.description,
            actor=AdminFactory(),
        )

        assert not AuditLog.objects.filter(
            action=AuditLog.Action.PRODUCT_UPDATED, entity_id=product.pk
        ).exists()


@pytest.mark.django_db
class TestProductActivationAudit:
    """deactivate/activate emit one semantic row per real transition."""

    def test_full_cycle_should_be_traceable(self) -> None:
        """created -> deactivated -> (idempotent) -> activated is explicit."""
        administrator = AdminFactory()
        product = create_product(name="Papas Limón", actor=administrator)
        deactivate_product(product, actor=administrator)
        deactivate_product(product, actor=administrator)  # no extra row
        activate_product(product, actor=administrator)
        actions = list(
            AuditLog.objects.filter(entity_id=product.pk)
            .order_by("created_at", "id")
            .values_list("action", "field", "old_value", "new_value")
        )
        assert actions == [
            (AuditLog.Action.PRODUCT_CREATED, None, None, None),
            (AuditLog.Action.PRODUCT_DEACTIVATED, "is_active", "true", "false"),
            (AuditLog.Action.PRODUCT_ACTIVATED, "is_active", "false", "true"),
        ]
