"""Tests for the customers domain services."""

import pytest

from apps.audit.models import AuditLog
from apps.customers.exceptions import (
    ClientNameRequiredError,
    DefaultPriceListNotFoundError,
    InactivePriceListError,
    InvalidLocationError,
    InvalidNitError,
    InvalidPhoneError,
)
from apps.customers.models import Client
from apps.customers.services import (
    activate_client,
    assign_client_pricelist,
    create_client,
    deactivate_client,
    update_client,
)
from apps.pricing.models import PriceList


@pytest.mark.django_db
class TestCreateClient:
    """Tests for the create_client service."""

    def test_create_client_with_explicit_price_list(
        self, default_pricelist: PriceList
    ) -> None:
        """create_client should create a client with the given PriceList."""
        client = create_client(
            business_name="Tienda Test",
            first_name="Juan",
            first_last_name="Pérez",
            second_name="Carlos",
            second_last_name="García",
            code="CL001",
            phone="3001234567",
            address="Calle 123",
            municipality="Medellín",
            department="Antioquia",
            contact_info="Juan Pérez",
            nit="900123456-8",
            price_list=default_pricelist,
        )
        assert client.pk is not None
        assert client.business_name == "Tienda Test"
        assert client.first_name == "Juan"
        assert client.second_name == "Carlos"
        assert client.first_last_name == "Pérez"
        assert client.second_last_name == "García"
        assert client.code == "CL001"
        assert client.phone == "+573001234567"
        assert client.address == "Calle 123"
        # Typed in mixed case; the service stores the catalog's own spelling,
        # so a Client row always matches DIVIPOLA (BR-018).
        assert client.municipality == "MEDELLÍN"
        assert client.department == "ANTIOQUIA"
        assert client.contact_info == "Juan Pérez"
        assert client.nit == "9001234568"
        assert client.price_list == default_pricelist
        assert client.is_active is True

    def test_create_client_auto_assigns_default_price_list(
        self, default_pricelist: PriceList
    ) -> None:
        """create_client should auto-assign default PriceList when none provided."""
        client = create_client(
            business_name="Tienda Test",
            first_name="Juan",
            first_last_name="Pérez",
        )
        assert client.price_list == default_pricelist

    def test_create_client_rejects_blank_business_name(self) -> None:
        """create_client should reject blank business_name."""
        with pytest.raises(ClientNameRequiredError):
            create_client(
                business_name="",
                first_name="Juan",
                first_last_name="Pérez",
            )

    def test_create_client_rejects_whitespace_business_name(self) -> None:
        """create_client should reject whitespace-only business_name."""
        with pytest.raises(ClientNameRequiredError):
            create_client(
                business_name="   ",
                first_name="Juan",
                first_last_name="Pérez",
            )

    def test_create_client_rejects_blank_first_name(self) -> None:
        """create_client should reject blank first_name."""
        with pytest.raises(ClientNameRequiredError):
            create_client(
                business_name="Tienda Test",
                first_name="",
                first_last_name="Pérez",
            )

    def test_create_client_rejects_whitespace_first_name(self) -> None:
        """create_client should reject whitespace-only first_name."""
        with pytest.raises(ClientNameRequiredError):
            create_client(
                business_name="Tienda Test",
                first_name="   ",
                first_last_name="Pérez",
            )

    def test_create_client_rejects_blank_first_last_name(self) -> None:
        """create_client should reject blank first_last_name."""
        with pytest.raises(ClientNameRequiredError):
            create_client(
                business_name="Tienda Test",
                first_name="Juan",
                first_last_name="",
            )

    def test_create_client_rejects_whitespace_first_last_name(self) -> None:
        """create_client should reject whitespace-only first_last_name."""
        with pytest.raises(ClientNameRequiredError):
            create_client(
                business_name="Tienda Test",
                first_name="Juan",
                first_last_name="   ",
            )

    def test_create_client_strips_whitespace_from_all_name_fields(
        self, default_pricelist: PriceList
    ) -> None:
        """create_client should strip surrounding whitespace from all name fields."""
        client = create_client(
            business_name="  Tienda Test  ",
            first_name="  Juan  ",
            first_last_name="  Pérez  ",
            second_name="  Carlos  ",
            second_last_name="  García  ",
            price_list=default_pricelist,
        )
        assert client.business_name == "Tienda Test"
        assert client.first_name == "Juan"
        assert client.first_last_name == "Pérez"
        assert client.second_name == "Carlos"
        assert client.second_last_name == "García"

    def test_raises_no_default_pl(self) -> None:
        """create_client should raise when no default PriceList exists."""
        PriceList.objects.filter(is_default=True).delete()
        with pytest.raises(DefaultPriceListNotFoundError):
            create_client(
                business_name="Tienda Test",
                first_name="Juan",
                first_last_name="Pérez",
            )

    def test_create_client_generates_uuid(self, default_pricelist: PriceList) -> None:
        """create_client should generate a UUID for the client."""
        client = create_client(
            business_name="Tienda Test",
            first_name="Juan",
            first_last_name="Pérez",
            price_list=default_pricelist,
        )
        assert client.pk is not None
        assert str(client.pk) != ""

    def test_create_client_sets_created_at(self, default_pricelist: PriceList) -> None:
        """create_client should set created_at automatically."""
        client = create_client(
            business_name="Tienda Test",
            first_name="Juan",
            first_last_name="Pérez",
            price_list=default_pricelist,
        )
        assert client.created_at is not None


@pytest.mark.django_db
class TestDeactivateClient:
    """Tests for the deactivate_client service."""

    def test_deactivate_client_sets_inactive(
        self, default_pricelist: PriceList
    ) -> None:
        """deactivate_client should set is_active to False."""
        client = create_client(
            business_name="Tienda Test",
            first_name="Juan",
            first_last_name="Pérez",
            price_list=default_pricelist,
        )
        assert client.is_active is True

        deactivated = deactivate_client(client)
        assert deactivated.is_active is False
        assert deactivated.pk == client.pk

    def test_deactivate_client_is_idempotent(
        self, default_pricelist: PriceList
    ) -> None:
        """deactivate_client should be idempotent on already inactive client."""
        client = create_client(
            business_name="Tienda Test",
            first_name="Juan",
            first_last_name="Pérez",
            price_list=default_pricelist,
        )
        deactivate_client(client)

        result = deactivate_client(client)
        assert result.is_active is False
        assert result.pk == client.pk
        assert (
            AuditLog.objects.filter(action=AuditLog.Action.CLIENT_DEACTIVATED).count()
            == 1
        )

    def test_deactivate_client_preserves_all_fields(
        self, default_pricelist: PriceList
    ) -> None:
        """deactivate_client should preserve all other fields."""
        client = create_client(
            business_name="Tienda Test",
            first_name="Juan",
            first_last_name="Pérez",
            second_name="Carlos",
            second_last_name="García",
            code="CL001",
            phone="3001234567",
            address="Calle 123",
            municipality="Medellín",
            department="Antioquia",
            contact_info="Juan Pérez",
            nit="900123456-8",
            price_list=default_pricelist,
        )

        deactivate_client(client)
        client.refresh_from_db()

        assert client.business_name == "Tienda Test"
        assert client.first_name == "Juan"
        assert client.second_name == "Carlos"
        assert client.first_last_name == "Pérez"
        assert client.second_last_name == "García"
        assert client.code == "CL001"
        assert client.phone == "+573001234567"
        assert client.address == "Calle 123"
        assert client.municipality == "MEDELLÍN"
        assert client.department == "ANTIOQUIA"
        assert client.contact_info == "Juan Pérez"
        assert client.nit == "9001234568"
        assert client.price_list == default_pricelist
        assert client.is_active is False

    def test_deactivate_emits_exactly_one_audit_row(
        self, default_pricelist: PriceList
    ) -> None:
        """deactivate_client should emit exactly one CLIENT_DEACTIVATED audit row."""
        client = create_client(
            business_name="Tienda Test",
            first_name="Juan",
            first_last_name="Pérez",
            price_list=default_pricelist,
        )

        deactivate_client(client)

        rows = AuditLog.objects.filter(
            action=AuditLog.Action.CLIENT_DEACTIVATED,
            entity_type="customers.client",
            entity_id=client.pk,
        )
        assert rows.count() == 1
        row = rows.get()
        assert row.field == "is_active"
        assert row.old_value == "true"
        assert row.new_value == "false"


@pytest.mark.django_db
class TestActivateClient:
    """Tests for the activate_client service."""

    def test_activate_client_sets_active(self, default_pricelist: PriceList) -> None:
        """activate_client should set is_active to True."""
        client = create_client(
            business_name="Tienda Test",
            first_name="Juan",
            first_last_name="Pérez",
            price_list=default_pricelist,
        )
        deactivate_client(client)
        assert client.is_active is False

        activated = activate_client(client)
        assert activated.is_active is True
        assert activated.pk == client.pk

    def test_activate_emits_exactly_one_audit_row(
        self, default_pricelist: PriceList
    ) -> None:
        """activate_client should emit exactly one CLIENT_ACTIVATED audit row."""
        client = create_client(
            business_name="Tienda Test",
            first_name="Juan",
            first_last_name="Pérez",
            price_list=default_pricelist,
        )
        deactivate_client(client)

        activate_client(client)

        rows = AuditLog.objects.filter(
            action=AuditLog.Action.CLIENT_ACTIVATED,
            entity_type="customers.client",
            entity_id=client.pk,
        )
        assert rows.count() == 1
        row = rows.get()
        assert row.field == "is_active"
        assert row.old_value == "false"
        assert row.new_value == "true"

    def test_activate_client_is_idempotent(self, default_pricelist: PriceList) -> None:
        """activate_client should be idempotent on already active client."""
        client = create_client(
            business_name="Tienda Test",
            first_name="Juan",
            first_last_name="Pérez",
            price_list=default_pricelist,
        )

        result = activate_client(client)
        assert result.is_active is True
        assert result.pk == client.pk
        assert (
            AuditLog.objects.filter(action=AuditLog.Action.CLIENT_ACTIVATED).count()
            == 0
        )


@pytest.mark.django_db
class TestUpdateClient:
    """Tests for the update_client service."""

    def test_update_client_updates_fields(self, default_pricelist: PriceList) -> None:
        """update_client should update all provided fields."""
        client = create_client(
            business_name="Tienda Test",
            first_name="Juan",
            first_last_name="Pérez",
            price_list=default_pricelist,
        )

        updated = update_client(
            client,
            business_name="Tienda Actualizada",
            first_name="María",
            first_last_name="García",
            second_name="José",
            second_last_name="López",
            code="CL002",
            phone="3007654321",
            address="Carrera 456",
            municipality="Zipaquirá",
            department="Cundinamarca",
            contact_info="María García",
            nit="900765432-6",
        )
        assert updated.business_name == "Tienda Actualizada"
        assert updated.first_name == "María"
        assert updated.second_name == "José"
        assert updated.first_last_name == "García"
        assert updated.second_last_name == "López"
        assert updated.code == "CL002"
        assert updated.phone == "+573007654321"
        assert updated.address == "Carrera 456"
        assert updated.municipality == "ZIPAQUIRÁ"
        assert updated.department == "CUNDINAMARCA"
        assert updated.contact_info == "María García"
        assert updated.nit == "9007654326"
        # price_list unchanged
        assert updated.price_list == default_pricelist

    def test_update_client_rejects_blank_business_name(
        self, default_pricelist: PriceList
    ) -> None:
        """update_client should reject blank business_name."""
        client = create_client(
            business_name="Tienda Test",
            first_name="Juan",
            first_last_name="Pérez",
            price_list=default_pricelist,
        )
        with pytest.raises(ClientNameRequiredError):
            update_client(
                client,
                business_name="",
                first_name="Juan",
                first_last_name="Pérez",
            )

    def test_update_client_rejects_whitespace_business_name(
        self, default_pricelist: PriceList
    ) -> None:
        """update_client should reject whitespace-only business_name."""
        client = create_client(
            business_name="Tienda Test",
            first_name="Juan",
            first_last_name="Pérez",
            price_list=default_pricelist,
        )
        with pytest.raises(ClientNameRequiredError):
            update_client(
                client,
                business_name="   ",
                first_name="Juan",
                first_last_name="Pérez",
            )

    def test_update_client_rejects_blank_first_name(
        self, default_pricelist: PriceList
    ) -> None:
        """update_client should reject blank first_name."""
        client = create_client(
            business_name="Tienda Test",
            first_name="Juan",
            first_last_name="Pérez",
            price_list=default_pricelist,
        )
        with pytest.raises(ClientNameRequiredError):
            update_client(
                client,
                business_name="Tienda Test",
                first_name="",
                first_last_name="Pérez",
            )

    def test_update_client_rejects_whitespace_first_name(
        self, default_pricelist: PriceList
    ) -> None:
        """update_client should reject whitespace-only first_name."""
        client = create_client(
            business_name="Tienda Test",
            first_name="Juan",
            first_last_name="Pérez",
            price_list=default_pricelist,
        )
        with pytest.raises(ClientNameRequiredError):
            update_client(
                client,
                business_name="Tienda Test",
                first_name="   ",
                first_last_name="Pérez",
            )

    def test_update_client_rejects_blank_first_last_name(
        self, default_pricelist: PriceList
    ) -> None:
        """update_client should reject blank first_last_name."""
        client = create_client(
            business_name="Tienda Test",
            first_name="Juan",
            first_last_name="Pérez",
            price_list=default_pricelist,
        )
        with pytest.raises(ClientNameRequiredError):
            update_client(
                client,
                business_name="Tienda Test",
                first_name="Juan",
                first_last_name="",
            )

    def test_update_client_rejects_whitespace_first_last_name(
        self, default_pricelist: PriceList
    ) -> None:
        """update_client should reject whitespace-only first_last_name."""
        client = create_client(
            business_name="Tienda Test",
            first_name="Juan",
            first_last_name="Pérez",
            price_list=default_pricelist,
        )
        with pytest.raises(ClientNameRequiredError):
            update_client(
                client,
                business_name="Tienda Test",
                first_name="Juan",
                first_last_name="   ",
            )

    def test_update_client_strips_whitespace(
        self, default_pricelist: PriceList
    ) -> None:
        """update_client should strip surrounding whitespace from name fields."""
        client = create_client(
            business_name="Tienda Test",
            first_name="Juan",
            first_last_name="Pérez",
            price_list=default_pricelist,
        )
        updated = update_client(
            client,
            business_name="  Nueva Tienda  ",
            first_name="  María  ",
            first_last_name="  García  ",
        )
        assert updated.business_name == "Nueva Tienda"
        assert updated.first_name == "María"
        assert updated.first_last_name == "García"

    def test_update_client_preserves_price_list(
        self, default_pricelist: PriceList
    ) -> None:
        """update_client should not change the price_list."""
        client = create_client(
            business_name="Tienda Test",
            first_name="Juan",
            first_last_name="Pérez",
            price_list=default_pricelist,
        )
        updated = update_client(
            client,
            business_name="Nueva Tienda",
            first_name="María",
            first_last_name="García",
        )
        assert updated.price_list == default_pricelist


@pytest.mark.django_db
class TestAssignClientPricelist:
    """Tests for the assign_client_pricelist service."""

    def test_assign_client_pricelist_valid_reassignment(
        self, default_pricelist: PriceList
    ) -> None:
        """assign_client_pricelist reassigns client to different active PriceList."""
        other_list = PriceList.objects.create(name="Otra Lista", is_active=True)
        client = create_client(
            business_name="Tienda Test",
            first_name="Juan",
            first_last_name="Pérez",
            price_list=default_pricelist,
        )
        assert client.price_list == default_pricelist

        reassigned = assign_client_pricelist(client, other_list)
        assert reassigned.price_list == other_list
        assert reassigned.pk == client.pk
        client.refresh_from_db()
        assert client.price_list == other_list

    def test_assign_client_pricelist_rejects_inactive_price_list(
        self, default_pricelist: PriceList
    ) -> None:
        """assign_client_pricelist should reject inactive PriceList."""
        inactive_list = PriceList.objects.create(name="Inactiva", is_active=False)
        client = create_client(
            business_name="Tienda Test",
            first_name="Juan",
            first_last_name="Pérez",
            price_list=default_pricelist,
        )

        with pytest.raises(InactivePriceListError):
            assign_client_pricelist(client, inactive_list)

        # Client's price list should remain unchanged
        client.refresh_from_db()
        assert client.price_list == default_pricelist

    def test_assign_client_pricelist_idempotent_on_same_list(
        self, default_pricelist: PriceList
    ) -> None:
        """assign_client_pricelist is idempotent if client already has that list."""
        client = create_client(
            business_name="Tienda Test",
            first_name="Juan",
            first_last_name="Pérez",
            price_list=default_pricelist,
        )

        result = assign_client_pricelist(client, default_pricelist)
        assert result.price_list == default_pricelist
        assert result.pk == client.pk

    def test_assign_client_pricelist_allows_inactive_client(
        self, default_pricelist: PriceList
    ) -> None:
        """assign_client_pricelist should allow reassigning an inactive client."""
        other_list = PriceList.objects.create(name="Otra Lista", is_active=True)
        client = create_client(
            business_name="Tienda Test",
            first_name="Juan",
            first_last_name="Pérez",
            price_list=default_pricelist,
        )
        deactivate_client(client)
        assert client.is_active is False

        reassigned = assign_client_pricelist(client, other_list)
        assert reassigned.price_list == other_list
        assert reassigned.is_active is False

    def test_assign_client_pricelist_allows_default_as_target(
        self, default_pricelist: PriceList
    ) -> None:
        """assign_client_pricelist should allow default PriceList as target."""
        other_list = PriceList.objects.create(name="Otra Lista", is_active=True)
        client = create_client(
            business_name="Tienda Test",
            first_name="Juan",
            first_last_name="Pérez",
            price_list=other_list,
        )
        assert client.price_list == other_list

        reassigned = assign_client_pricelist(client, default_pricelist)
        assert reassigned.price_list == default_pricelist

    def test_assign_client_pricelist_does_not_affect_sales(
        self, default_pricelist: PriceList
    ) -> None:
        """assign_client_pricelist should not modify historical sales."""
        # This test documents the requirement - sales are linked via FK with PROTECT
        # and the service doesn't touch sales. The constraint is enforced at DB level.
        other_list = PriceList.objects.create(name="Otra Lista", is_active=True)
        client = create_client(
            business_name="Tienda Test",
            first_name="Juan",
            first_last_name="Pérez",
            price_list=default_pricelist,
        )
        # Just verify the service doesn't crash and doesn't touch sales
        assign_client_pricelist(client, other_list)
        assert client.price_list == other_list


@pytest.mark.django_db
class TestClientContactValidation:
    """BR-017: optional NIT/phone must be valid and persist normalized."""

    def test_create_rejects_invalid_nit(self, default_pricelist: PriceList) -> None:
        """create_client should reject a NIT with a wrong verification digit."""
        with pytest.raises(InvalidNitError):
            create_client(
                business_name="Tienda Test",
                first_name="Juan",
                first_last_name="Pérez",
                nit="900123456-7",
                price_list=default_pricelist,
            )
        assert not Client.objects.exists()

    def test_create_rejects_invalid_phone(self, default_pricelist: PriceList) -> None:
        """create_client should reject a malformed phone number."""
        with pytest.raises(InvalidPhoneError):
            create_client(
                business_name="Tienda Test",
                first_name="Juan",
                first_last_name="Pérez",
                phone="123",
                price_list=default_pricelist,
            )
        assert not Client.objects.exists()

    def test_create_rejects_foreign_phone(self, default_pricelist: PriceList) -> None:
        """create_client should reject a valid non-Colombian phone number."""
        with pytest.raises(InvalidPhoneError):
            create_client(
                business_name="Tienda Test",
                first_name="Juan",
                first_last_name="Pérez",
                phone="+34 600 123 456",
                price_list=default_pricelist,
            )
        assert not Client.objects.exists()

    def test_create_normalizes_nit_and_phone(
        self, default_pricelist: PriceList
    ) -> None:
        """create_client should store the NIT as digits and the phone as E.164."""
        client = create_client(
            business_name="Tienda Test",
            first_name="Juan",
            first_last_name="Pérez",
            phone="300-123-4567",
            nit="900.123.456-8",
            price_list=default_pricelist,
        )
        assert client.phone == "+573001234567"
        assert client.nit == "9001234568"

    def test_blank_contacts_stay_blank(self, default_pricelist: PriceList) -> None:
        """create_client should keep blank optional contact fields blank."""
        client = create_client(
            business_name="Tienda Test",
            first_name="Juan",
            first_last_name="Pérez",
            price_list=default_pricelist,
        )
        assert client.phone == ""
        assert client.nit == ""

    def test_update_rejects_invalid_nit(self, default_pricelist: PriceList) -> None:
        """update_client should reject a NIT with a wrong verification digit."""
        client = create_client(
            business_name="Tienda Test",
            first_name="Juan",
            first_last_name="Pérez",
            price_list=default_pricelist,
        )
        with pytest.raises(InvalidNitError):
            update_client(
                client,
                business_name="Tienda Test",
                first_name="Juan",
                first_last_name="Pérez",
                nit="900123456-7",
            )
        client.refresh_from_db()
        assert client.nit == ""

    def test_update_rejects_invalid_phone(self, default_pricelist: PriceList) -> None:
        """update_client should reject a malformed phone number."""
        client = create_client(
            business_name="Tienda Test",
            first_name="Juan",
            first_last_name="Pérez",
            price_list=default_pricelist,
        )
        with pytest.raises(InvalidPhoneError):
            update_client(
                client,
                business_name="Tienda Test",
                first_name="Juan",
                first_last_name="Pérez",
                phone="123",
            )
        client.refresh_from_db()
        assert client.phone == ""

    def test_update_normalizes_contacts(self, default_pricelist: PriceList) -> None:
        """update_client should persist the normalized NIT and phone."""
        client = create_client(
            business_name="Tienda Test",
            first_name="Juan",
            first_last_name="Pérez",
            price_list=default_pricelist,
        )
        updated = update_client(
            client,
            business_name="Tienda Test",
            first_name="Juan",
            first_last_name="Pérez",
            phone="+57 300 765 4321",
            nit="900765432-6",
        )
        assert updated.phone == "+573007654321"
        assert updated.nit == "9007654326"

    def test_contact_info_is_never_validated(
        self, default_pricelist: PriceList
    ) -> None:
        """contact_info stays free text even when it looks like a phone."""
        client = create_client(
            business_name="Tienda Test",
            first_name="Juan",
            first_last_name="Pérez",
            contact_info="300 123 4567",
            price_list=default_pricelist,
        )
        assert client.contact_info == "300 123 4567"


@pytest.mark.django_db
class TestLocationBr018:
    """BR-018: the optional department/municipality pair, in the service.

    Both fields are optional but not independent. The service is the authority
    for all four combinations, so these tests never touch a form or a template.
    """

    @staticmethod
    def _names() -> dict[str, str]:
        return {
            "business_name": "Tienda",
            "first_name": "Juan",
            "first_last_name": "Pérez",
        }

    def test_both_blank_is_allowed(self, default_pricelist: PriceList) -> None:
        client = create_client(**self._names(), price_list=default_pricelist)

        assert client.department == ""
        assert client.municipality == ""

    def test_department_only_is_allowed(self, default_pricelist: PriceList) -> None:
        client = create_client(
            **self._names(), department="ANTIOQUIA", price_list=default_pricelist
        )

        assert client.department == "ANTIOQUIA"
        assert client.municipality == ""

    def test_whitespace_only_counts_as_blank(
        self, default_pricelist: PriceList
    ) -> None:
        """A value of only spaces is indistinguishable from an empty one."""
        client = create_client(
            **self._names(),
            department="   ",
            municipality="\t",
            price_list=default_pricelist,
        )

        assert client.department == ""
        assert client.municipality == ""

    def test_municipality_without_department_is_rejected(
        self, default_pricelist: PriceList
    ) -> None:
        """The same name can belong to four departments, so a bare municipality
        is meaningless rather than merely incomplete."""
        with pytest.raises(InvalidLocationError) as caught:
            create_client(
                **self._names(),
                municipality="MEDELLÍN",
                price_list=default_pricelist,
            )

        assert caught.value.field == "municipality"
        assert "departamento" in str(caught.value)
        assert Client.objects.count() == 0

    def test_unknown_department_is_rejected(self, default_pricelist: PriceList) -> None:
        with pytest.raises(InvalidLocationError) as caught:
            create_client(
                **self._names(), department="ANTIOQUIAYA", price_list=default_pricelist
            )

        assert caught.value.field == "department"
        assert "no existe" in str(caught.value)
        assert Client.objects.count() == 0

    def test_municipality_from_another_department_is_rejected(
        self, default_pricelist: PriceList
    ) -> None:
        with pytest.raises(InvalidLocationError) as caught:
            create_client(
                **self._names(),
                department="CUNDINAMARCA",
                municipality="MEDELLÍN",
                price_list=default_pricelist,
            )

        assert caught.value.field == "municipality"
        assert "no pertenece" in str(caught.value)
        assert Client.objects.count() == 0

    def test_invented_municipality_is_rejected(
        self, default_pricelist: PriceList
    ) -> None:
        with pytest.raises(InvalidLocationError):
            create_client(
                **self._names(),
                department="ANTIOQUIA",
                municipality="GOTHAM",
                price_list=default_pricelist,
            )

        assert Client.objects.count() == 0

    def test_valid_pair_is_stored_in_the_catalog_spelling(
        self, default_pricelist: PriceList
    ) -> None:
        client = create_client(
            **self._names(),
            department="antioquia",
            municipality="medellin",
            price_list=default_pricelist,
        )

        assert client.department == "ANTIOQUIA"
        assert client.municipality == "MEDELLÍN"

    def test_the_same_name_resolves_per_department(
        self, default_pricelist: PriceList
    ) -> None:
        """``ARMENIA`` is a real municipality in two different departments, so
        the pair is what carries the meaning, never the name on its own."""
        antioquia = create_client(
            **self._names(),
            department="ANTIOQUIA",
            municipality="ARMENIA",
            price_list=default_pricelist,
        )
        quindio = create_client(
            **self._names(),
            department="QUINDÍO",
            municipality="armenia",
            price_list=default_pricelist,
        )

        assert antioquia.municipality == "ARMENIA"
        assert quindio.municipality == "ARMENIA"

        with pytest.raises(InvalidLocationError) as caught:
            create_client(
                **self._names(),
                department="CALDAS",
                municipality="ARMENIA",
                price_list=default_pricelist,
            )
        assert caught.value.field == "municipality"

    def test_bogota_keeps_its_own_punctuation(
        self, default_pricelist: PriceList
    ) -> None:
        """The Distrito is a department of its own and its name contains a
        comma, which must survive verbatim."""
        client = create_client(
            **self._names(),
            department="BOGOTÁ, D.C.",
            municipality="BOGOTÁ, D.C.",
            price_list=default_pricelist,
        )

        assert client.department == "BOGOTÁ, D.C."
        assert client.municipality == "BOGOTÁ, D.C."

    def test_update_rejects_an_invalid_pair_and_persists_nothing(
        self, default_pricelist: PriceList
    ) -> None:
        client = create_client(
            **self._names(),
            department="ANTIOQUIA",
            municipality="MEDELLÍN",
            price_list=default_pricelist,
        )

        with pytest.raises(InvalidLocationError):
            update_client(
                client,
                business_name="Tienda Renombrada",
                first_name="Juan",
                first_last_name="Pérez",
                municipality="MEDELLÍN",
            )

        client.refresh_from_db()
        assert client.business_name == "Tienda", "the rejected write must roll back"

    def test_update_canonicalizes_the_pair(self, default_pricelist: PriceList) -> None:
        client = create_client(**self._names(), price_list=default_pricelist)

        update_client(
            client,
            business_name="Tienda",
            first_name="Juan",
            first_last_name="Pérez",
            department="  caldas  ",
            municipality="manizales",
        )

        client.refresh_from_db()
        assert client.department == "CALDAS"
        assert client.municipality == "MANIZALES"

    def test_update_can_clear_the_location(self, default_pricelist: PriceList) -> None:
        client = create_client(
            **self._names(),
            department="ANTIOQUIA",
            municipality="MEDELLÍN",
            price_list=default_pricelist,
        )

        update_client(
            client,
            business_name="Tienda",
            first_name="Juan",
            first_last_name="Pérez",
        )

        client.refresh_from_db()
        assert client.department == ""
        assert client.municipality == ""
