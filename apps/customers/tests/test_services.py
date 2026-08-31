"""Tests for the customers domain services."""

import pytest

from apps.customers.exceptions import (
    ClientNameRequiredError,
    DefaultPriceListNotFoundError,
)
from apps.customers.services import (
    activate_client,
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
            name="Tienda Test",
            code="CL001",
            phone="3001234567",
            address="Calle 123",
            municipality="Medellín",
            department="Antioquia",
            contact_info="Juan Pérez",
            nit="900123456-7",
            price_list=default_pricelist,
        )
        assert client.pk is not None
        assert client.name == "Tienda Test"
        assert client.code == "CL001"
        assert client.phone == "3001234567"
        assert client.address == "Calle 123"
        assert client.municipality == "Medellín"
        assert client.department == "Antioquia"
        assert client.contact_info == "Juan Pérez"
        assert client.nit == "900123456-7"
        assert client.price_list == default_pricelist
        assert client.is_active is True

    def test_create_client_auto_assigns_default_price_list(
        self, default_pricelist: PriceList
    ) -> None:
        """create_client should auto-assign default PriceList when none provided."""
        client = create_client(name="Tienda Test")
        assert client.price_list == default_pricelist

    def test_create_client_rejects_blank_name(self) -> None:
        """create_client should reject blank name."""
        with pytest.raises(ClientNameRequiredError):
            create_client(name="")

    def test_create_client_rejects_whitespace_name(self) -> None:
        """create_client should reject whitespace-only name."""
        with pytest.raises(ClientNameRequiredError):
            create_client(name="   ")

    def test_create_client_strips_name_whitespace(
        self, default_pricelist: PriceList
    ) -> None:
        """create_client should strip surrounding whitespace from name."""
        client = create_client(name="  Tienda Test  ", price_list=default_pricelist)
        assert client.name == "Tienda Test"

    def test_raises_no_default_pl(self) -> None:
        """create_client should raise when no default PriceList exists."""
        # Delete all default price lists
        PriceList.objects.filter(is_default=True).delete()
        with pytest.raises(DefaultPriceListNotFoundError):
            create_client(name="Tienda Test")

    def test_create_client_generates_uuid(self, default_pricelist: PriceList) -> None:
        """create_client should generate a UUID for the client."""
        client = create_client(name="Tienda Test", price_list=default_pricelist)
        assert client.pk is not None
        assert str(client.pk) != ""

    def test_create_client_sets_created_at(self, default_pricelist: PriceList) -> None:
        """create_client should set created_at automatically."""
        client = create_client(name="Tienda Test", price_list=default_pricelist)
        assert client.created_at is not None


@pytest.mark.django_db
class TestDeactivateClient:
    """Tests for the deactivate_client service."""

    def test_deactivate_client_sets_inactive(
        self, default_pricelist: PriceList
    ) -> None:
        """deactivate_client should set is_active to False."""
        client = create_client(name="Tienda Test", price_list=default_pricelist)
        assert client.is_active is True

        deactivated = deactivate_client(client)
        assert deactivated.is_active is False
        assert deactivated.pk == client.pk

    def test_deactivate_client_is_idempotent(
        self, default_pricelist: PriceList
    ) -> None:
        """deactivate_client should be idempotent on already inactive client."""
        client = create_client(name="Tienda Test", price_list=default_pricelist)
        deactivate_client(client)

        # Second call should not raise and should return same client
        result = deactivate_client(client)
        assert result.is_active is False
        assert result.pk == client.pk

    def test_deactivate_client_preserves_all_fields(
        self, default_pricelist: PriceList
    ) -> None:
        """deactivate_client should preserve all other fields."""
        client = create_client(
            name="Tienda Test",
            code="CL001",
            phone="3001234567",
            address="Calle 123",
            municipality="Medellín",
            department="Antioquia",
            contact_info="Juan Pérez",
            nit="900123456-7",
            price_list=default_pricelist,
        )

        deactivate_client(client)
        client.refresh_from_db()

        assert client.name == "Tienda Test"
        assert client.code == "CL001"
        assert client.phone == "3001234567"
        assert client.address == "Calle 123"
        assert client.municipality == "Medellín"
        assert client.department == "Antioquia"
        assert client.contact_info == "Juan Pérez"
        assert client.nit == "900123456-7"
        assert client.price_list == default_pricelist
        assert client.is_active is False


@pytest.mark.django_db
class TestActivateClient:
    """Tests for the activate_client service."""

    def test_activate_client_sets_active(self, default_pricelist: PriceList) -> None:
        """activate_client should set is_active to True."""
        client = create_client(name="Tienda Test", price_list=default_pricelist)
        deactivate_client(client)
        assert client.is_active is False

        activated = activate_client(client)
        assert activated.is_active is True
        assert activated.pk == client.pk

    def test_activate_client_is_idempotent(self, default_pricelist: PriceList) -> None:
        """activate_client should be idempotent on already active client."""
        client = create_client(name="Tienda Test", price_list=default_pricelist)
        # Already active by default

        result = activate_client(client)
        assert result.is_active is True
        assert result.pk == client.pk


@pytest.mark.django_db
class TestUpdateClient:
    """Tests for the update_client service."""

    def test_update_client_updates_fields(self, default_pricelist: PriceList) -> None:
        """update_client should update all provided fields."""
        client = create_client(
            name="Tienda Test",
            code="CL001",
            price_list=default_pricelist,
        )

        updated = update_client(
            client,
            name="Tienda Actualizada",
            code="CL002",
            phone="3007654321",
            address="Carrera 456",
            municipality="Bogotá",
            department="Cundinamarca",
            contact_info="María García",
            nit="900765432-1",
        )
        assert updated.name == "Tienda Actualizada"
        assert updated.code == "CL002"
        assert updated.phone == "3007654321"
        assert updated.address == "Carrera 456"
        assert updated.municipality == "Bogotá"
        assert updated.department == "Cundinamarca"
        assert updated.contact_info == "María García"
        assert updated.nit == "900765432-1"
        # price_list unchanged
        assert updated.price_list == default_pricelist

    def test_update_client_rejects_blank_name(
        self, default_pricelist: PriceList
    ) -> None:
        """update_client should reject blank name."""
        client = create_client(name="Tienda Test", price_list=default_pricelist)
        with pytest.raises(ClientNameRequiredError):
            update_client(client, name="")

    def test_update_client_rejects_whitespace_name(
        self, default_pricelist: PriceList
    ) -> None:
        """update_client should reject whitespace-only name."""
        client = create_client(name="Tienda Test", price_list=default_pricelist)
        with pytest.raises(ClientNameRequiredError):
            update_client(client, name="   ")

    def test_update_client_strips_whitespace(
        self, default_pricelist: PriceList
    ) -> None:
        """update_client should strip surrounding whitespace from name."""
        client = create_client(name="Tienda Test", price_list=default_pricelist)
        updated = update_client(client, name="  Nueva Tienda  ")
        assert updated.name == "Nueva Tienda"

    def test_update_client_preserves_price_list(
        self, default_pricelist: PriceList
    ) -> None:
        """update_client should not change the price_list."""
        client = create_client(name="Tienda Test", price_list=default_pricelist)
        updated = update_client(client, name="Nueva Tienda")
        assert updated.price_list == default_pricelist
