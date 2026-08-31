"""Tests for the customers domain models."""

import pytest
from django.db import IntegrityError

from apps.customers.models import Client
from apps.pricing.models import PriceList


class TestClientModel:
    """Tests for the Client model."""

    def test_str_should_return_client_name(self) -> None:
        """Client.__str__ should return the client name."""
        client = Client(name="Tienda Don Pepe")
        assert str(client) == "Tienda Don Pepe"

    def test_client_has_all_fields(self) -> None:
        """Client should have all required fields."""
        # This is a smoke test that the model can be instantiated with all fields
        client = Client(
            name="Test Client",
            code="CL001",
            phone="3001234567",
            address="Calle 123",
            municipality="Medellín",
            department="Antioquia",
            contact_info="Juan Pérez - 3001234567",
            nit="900123456-7",
            is_active=True,
        )
        assert client.name == "Test Client"
        assert client.code == "CL001"
        assert client.phone == "3001234567"
        assert client.address == "Calle 123"
        assert client.municipality == "Medellín"
        assert client.department == "Antioquia"
        assert client.contact_info == "Juan Pérez - 3001234567"
        assert client.nit == "900123456-7"
        assert client.is_active is True

    def test_client_defaults(self) -> None:
        """Client should have correct default values."""
        client = Client(name="Test Client")
        assert client.code == ""
        assert client.phone == ""
        assert client.address == ""
        assert client.municipality == ""
        assert client.department == ""
        assert client.contact_info == ""
        assert client.nit == ""
        assert client.is_active is True

    def test_client_price_list_required(self) -> None:
        """Client.price_list should be required at database level."""
        # We can't easily test the DB constraint without a real database,
        # but we can verify the field is non-nullable
        field = Client._meta.get_field("price_list")
        assert field.null is False
        assert field.blank is False


@pytest.mark.django_db
class TestClientModelDB:
    """Tests for the Client model that require a database."""

    @pytest.mark.usefixtures("default_pricelist")
    def test_create_with_price_list(self) -> None:
        """Client can be created with an explicit PriceList."""
        default_pricelist = PriceList.objects.get(is_default=True)
        client = Client.objects.create(
            name="Tienda Test",
            price_list=default_pricelist,
        )
        assert client.pk is not None
        assert client.price_list == default_pricelist
        assert client.is_active is True

    @pytest.mark.usefixtures("default_pricelist")
    def test_price_list_not_null_db(self) -> None:
        """Client.price_list should be enforced as NOT NULL at database level."""
        default_pricelist = PriceList.objects.get(is_default=True)
        _ = default_pricelist  # ensure fixture runs
        client = Client(name="Test Client")
        # Don't set price_list - should fail at DB level
        with pytest.raises(IntegrityError):
            client.save()

    @pytest.mark.usefixtures("default_pricelist")
    def test_soft_deactivate_preserves_data(self) -> None:
        """Deactivating a client should preserve all data."""
        default_pricelist = PriceList.objects.get(is_default=True)
        client = Client.objects.create(
            name="Tienda Test",
            price_list=default_pricelist,
            code="CL001",
            phone="3001234567",
            address="Calle 123",
        )
        client_pk = client.pk
        client_name = client.name
        client_code = client.code

        client.is_active = False
        client.save()

        # Refresh from DB
        client.refresh_from_db()
        assert client.pk == client_pk
        assert client.name == client_name
        assert client.code == client_code
        assert client.is_active is False
        # All other fields preserved
        assert client.phone == "3001234567"
        assert client.address == "Calle 123"
