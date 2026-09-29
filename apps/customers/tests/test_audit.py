"""Audit-wiring tests for the customers domain (ticket 11).

Client lifecycle operations must each emit exactly the semantic row
(CLIENT_CREATED/UPDATED/DEACTIVATED/ACTIVATED/PRICELIST_CHANGED) with
the acting User as ``user`` and the Client as the ``entity``. Field-level
edits produce one row per changed field; no-op operations emit nothing;
and a failed audit write aborts the business write (same transaction).
"""

import pytest

from apps.accounts.tests.factories import AdminFactory
from apps.audit.models import AuditLog
from apps.customers.models import Client
from apps.customers.services import (
    activate_client,
    assign_client_pricelist,
    create_client,
    deactivate_client,
    update_client,
)
from apps.customers.tests.factories import ClientFactory
from apps.pricing.models import PriceList
from apps.pricing.tests.factories import PriceListFactory


@pytest.mark.django_db
class TestCreateClientAudit:
    """create_client leaves exactly one CLIENT_CREATED row."""

    def test_create_should_record_single_row_with_actor_and_entity(
        self, default_pricelist: PriceList
    ) -> None:
        """The Client is the entity; the Administrator is the actor."""
        administrator = AdminFactory()
        created = create_client(
            business_name="Tienda El Sol",
            first_name="Juan",
            first_last_name="Pérez",
            price_list=default_pricelist,
            actor=administrator,
        )
        rows = AuditLog.objects.filter(
            action=AuditLog.Action.CLIENT_CREATED,
            entity_type="customers.client",
            entity_id=created.pk,
        )
        assert rows.count() == 1
        row = rows.get()
        assert row.user_id == administrator.pk
        assert row.field is None
        assert row.old_value is None
        assert row.new_value is None

    def test_create_when_audit_fails_should_rollback_creation(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A failing audit write aborts the operation: no client, no orphan."""
        from apps.audit.exceptions import AuditLogWriteError

        def explode(**_: object) -> AuditLog:
            raise AuditLogWriteError()

        monkeypatch.setattr(
            "apps.customers.services.log_action",
            explode,
        )
        with pytest.raises(AuditLogWriteError):
            create_client(
                business_name="Tienda Fantasma",
                first_name="Juan",
                first_last_name="Pérez",
            )
        assert not Client.objects.filter(business_name="Tienda Fantasma").exists()
        assert AuditLog.objects.filter(entity_type="customers.client").count() == 0


@pytest.mark.django_db
class TestUpdateClientAudit:
    """update_client emits one CLIENT_UPDATED row per changed field."""

    def test_update_multiple_fields_should_emit_one_row_per_field(self) -> None:
        """A three-field edit produces three rows with old/new values."""
        administrator = AdminFactory()
        client = ClientFactory()
        old_business_name = client.business_name
        update_client(
            client,
            business_name="Tienda Renombrada",
            first_name=client.first_name,
            first_last_name=client.first_last_name,
            phone="3000000000",
            code="CL-001",
            municipality="Medellín",
            department="Antioquia",
            actor=administrator,
        )
        rows = list(
            AuditLog.objects.filter(
                action=AuditLog.Action.CLIENT_UPDATED, entity_id=client.pk
            ).order_by("field")
        )
        by_field = {row.field: row for row in rows}
        assert set(by_field) == {
            "business_name",
            "phone",
            "code",
            "municipality",
            "department",
        }
        assert by_field["business_name"].user_id == administrator.pk
        assert by_field["business_name"].old_value == old_business_name
        # Serialized before/after snapshots disagree for the four edited fields.
        assert by_field["business_name"].new_value == "Tienda Renombrada"
        assert by_field["phone"].new_value == "+573000000000"
        assert by_field["code"].new_value == "CL-001"
        assert by_field["municipality"].new_value == "MEDELLÍN"
        assert by_field["department"].new_value == "ANTIOQUIA"

    def test_update_when_nothing_changed_should_emit_no_rows(self) -> None:
        """Re-submitting identical values writes no audit rows."""
        client = ClientFactory()
        update_client(
            client,
            business_name=client.business_name,
            first_name=client.first_name,
            first_last_name=client.first_last_name,
            actor=AdminFactory(),
        )
        assert (
            AuditLog.objects.filter(
                action=AuditLog.Action.CLIENT_UPDATED, entity_id=client.pk
            ).count()
            == 0
        )


@pytest.mark.django_db
class TestClientActivationAudit:
    """deactivate/activate emit one semantic row per real transition."""

    def test_deactivate_should_record_values_and_activate_records_reversal(
        self,
    ) -> None:
        """The full cycle is traceable: created -> deactivated -> activated."""
        administrator = AdminFactory()
        client = create_client(
            business_name="Tienda El Sol",
            first_name="Juan",
            first_last_name="Pérez",
            actor=administrator,
        )
        deactivate_client(client, actor=administrator)
        deactivate_client(client, actor=administrator)  # idempotent: no extra row
        activate_client(client, actor=administrator)
        actions = list(
            AuditLog.objects.filter(entity_id=client.pk)
            .order_by("created_at", "id")
            .values_list("action", "field", "old_value", "new_value")
        )
        assert actions == [
            (AuditLog.Action.CLIENT_CREATED, None, None, None),
            (AuditLog.Action.CLIENT_DEACTIVATED, "is_active", "true", "false"),
            (AuditLog.Action.CLIENT_ACTIVATED, "is_active", "false", "true"),
        ]


@pytest.mark.django_db
class TestAssignPriceListAudit:
    """assign_client_pricelist records the reassignment by pk; no-op emits none."""

    def test_reassign_should_record_old_and_new_list_by_pk(self) -> None:
        """A real A->B reassignment records price_list with both list pks."""
        administrator = AdminFactory()
        client = ClientFactory()
        old_list = client.price_list
        new_list = PriceListFactory()
        assign_client_pricelist(client, new_list, actor=administrator)
        rows = AuditLog.objects.filter(
            action=AuditLog.Action.CLIENT_PRICELIST_CHANGED, entity_id=client.pk
        )
        assert rows.count() == 1
        row = rows.get()
        assert row.user_id == administrator.pk
        assert row.field == "price_list"
        assert row.old_value == str(old_list.pk)
        assert row.new_value == str(new_list.pk)

    def test_reassign_when_same_list_should_emit_no_rows(self) -> None:
        """Reassigning A->A is a no-op and records nothing."""
        client = ClientFactory()
        assign_client_pricelist(client, client.price_list, actor=AdminFactory())
        assert (
            AuditLog.objects.filter(
                action=AuditLog.Action.CLIENT_PRICELIST_CHANGED
            ).count()
            == 0
        )


@pytest.mark.django_db
class TestUpdateClientCanonicalNormalizationAudit:
    """Canonical normalization of phone/NIT must not generate spurious audit rows."""

    def test_update_phone_same_canonical_value_no_audit(self) -> None:
        """Different representation of same E.164 phone emits no audit row."""
        administrator = AdminFactory()
        client = ClientFactory(phone="+573001234567")
        update_client(
            client,
            business_name=client.business_name,
            first_name=client.first_name,
            first_last_name=client.first_last_name,
            phone="300-123-4567",
            actor=administrator,
        )
        assert (
            AuditLog.objects.filter(
                action=AuditLog.Action.CLIENT_UPDATED, entity_id=client.pk
            ).count()
            == 0
        )
        client.refresh_from_db()
        assert client.phone == "+573001234567"

    def test_update_nit_same_canonical_value_no_audit(self) -> None:
        """Different representation of same NIT emits no audit row."""
        administrator = AdminFactory()
        client = ClientFactory(nit="9001234568")
        update_client(
            client,
            business_name=client.business_name,
            first_name=client.first_name,
            first_last_name=client.first_last_name,
            nit="900.123.456-8",
            actor=administrator,
        )
        assert (
            AuditLog.objects.filter(
                action=AuditLog.Action.CLIENT_UPDATED, entity_id=client.pk
            ).count()
            == 0
        )
        client.refresh_from_db()
        assert client.nit == "9001234568"

    def test_update_phone_cleared_emits_audit(self) -> None:
        """Clearing an existing phone generates one CLIENT_UPDATED row."""
        administrator = AdminFactory()
        client = ClientFactory(phone="+573001234567")
        update_client(
            client,
            business_name=client.business_name,
            first_name=client.first_name,
            first_last_name=client.first_last_name,
            phone="",
            actor=administrator,
        )
        rows = AuditLog.objects.filter(
            action=AuditLog.Action.CLIENT_UPDATED, entity_id=client.pk
        )
        assert rows.count() == 1
        row = rows.get()
        assert row.field == "phone"
        assert row.old_value == "+573001234567"
        assert row.new_value == ""
        client.refresh_from_db()
        assert client.phone == ""

    def test_update_nit_cleared_emits_audit(self) -> None:
        """Clearing an existing NIT generates one CLIENT_UPDATED row."""
        administrator = AdminFactory()
        client = ClientFactory(nit="9001234568")
        update_client(
            client,
            business_name=client.business_name,
            first_name=client.first_name,
            first_last_name=client.first_last_name,
            nit="",
            actor=administrator,
        )
        rows = AuditLog.objects.filter(
            action=AuditLog.Action.CLIENT_UPDATED, entity_id=client.pk
        )
        assert rows.count() == 1
        row = rows.get()
        assert row.field == "nit"
        assert row.old_value == "9001234568"
        assert row.new_value == ""
        client.refresh_from_db()
        assert client.nit == ""

    def test_update_phone_already_empty_no_audit(self) -> None:
        """Updating an already-empty phone with empty string emits no row."""
        administrator = AdminFactory()
        client = ClientFactory(phone="")
        update_client(
            client,
            business_name=client.business_name,
            first_name=client.first_name,
            first_last_name=client.first_last_name,
            phone="",
            actor=administrator,
        )
        assert (
            AuditLog.objects.filter(
                action=AuditLog.Action.CLIENT_UPDATED, entity_id=client.pk
            ).count()
            == 0
        )
        client.refresh_from_db()
        assert client.phone == ""

    def test_update_nit_already_empty_no_audit(self) -> None:
        """Updating an already-empty NIT with empty string emits no row."""
        administrator = AdminFactory()
        client = ClientFactory(nit="")
        update_client(
            client,
            business_name=client.business_name,
            first_name=client.first_name,
            first_last_name=client.first_last_name,
            nit="",
            actor=administrator,
        )
        assert (
            AuditLog.objects.filter(
                action=AuditLog.Action.CLIENT_UPDATED, entity_id=client.pk
            ).count()
            == 0
        )
        client.refresh_from_db()
        assert client.nit == ""
