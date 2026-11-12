"""Tests for the customers domain models."""

import pytest
from django.db import IntegrityError

from apps.customers.models import Client
from apps.pricing.models import PriceList


class TestClientModel:
    """Tests for the Client model."""

    def test_str_should_return_display_name(self) -> None:
        """Client.__str__ should return display_name (business_name or full_name)."""
        client = Client(
            business_name="Tienda Don Pepe",
            first_name="Juan",
            first_last_name="Pérez",
        )
        assert str(client) == "Tienda Don Pepe"

    def test_str_fallback_to_full_name_when_no_business_name(self) -> None:
        """Client.__str__ should fall back to full_name when business_name empty."""
        client = Client(
            business_name="",
            first_name="Juan",
            second_name="Carlos",
            first_last_name="Pérez",
            second_last_name="García",
        )
        assert str(client) == "Juan Carlos Pérez García"

    def test_full_name_property(self) -> None:
        """Client.full_name should combine all name parts."""
        client = Client(
            first_name="Juan",
            second_name="Carlos",
            first_last_name="Pérez",
            second_last_name="García",
        )
        assert client.full_name == "Juan Carlos Pérez García"

    def test_full_name_property_skips_empty_parts(self) -> None:
        """Client.full_name should skip empty optional parts."""
        client = Client(
            first_name="Juan",
            second_name="",
            first_last_name="Pérez",
            second_last_name="",
        )
        assert client.full_name == "Juan Pérez"

    def test_full_name_property_should_strip_padded_parts(self) -> None:
        """Padded fields never leak double spaces into the display name."""
        client = Client(
            first_name=" Juan ",
            second_name="",
            first_last_name=" Pérez ",
            second_last_name=" ",
        )
        assert client.full_name == "Juan Pérez"

    def test_short_name_property(self) -> None:
        """The sale card keeps only the first name and first last name."""
        client = Client(
            first_name="Alejandro",
            second_name="José",
            first_last_name="Florez",
            second_last_name="Gómez",
        )
        assert client.short_name == "Alejandro Florez"

    def test_short_name_property_skips_blank_parts(self) -> None:
        """A missing last name never leaves a trailing or double space."""
        client = Client(first_name="Alejandro", first_last_name="")
        assert client.short_name == "Alejandro"

    def test_full_location_property(self) -> None:
        """The directory card joins address and municipality/department."""
        client = Client(
            address="Calle 37c #12b45",
            municipality="Santa Rosa de Cabal",
            department="Risaralda",
        )
        assert (
            client.full_location == "Calle 37c #12b45 · Santa Rosa de Cabal, Risaralda"
        )

    def test_full_location_property_normalizes_uppercase_catalog_names(
        self,
    ) -> None:
        """DIVIPOLA uppercase becomes Spanish title case with lowercase connectors."""
        client = Client(
            municipality="SANTA ROSA DE CABAL",
            department="ARCHIPIÉLAGO DE SAN ANDRÉS, PROVIDENCIA Y SANTA CATALINA",
        )
        assert client.full_location == (
            "Santa Rosa de Cabal, Archipiélago de San Andrés, "
            "Providencia y Santa Catalina"
        )

    def test_location_display_properties_keep_dotted_acronyms(self) -> None:
        """A dotted acronym keeps its conventional uppercase spelling."""
        client = Client(municipality="BOGOTÁ D.C.", department="CUNDINAMARCA")
        assert client.municipality_display == "Bogotá D.C."
        assert client.department_display == "Cundinamarca"

    def test_full_location_property_omits_missing_parts(self) -> None:
        """No empty optional field leaves an orphan separator behind."""
        assert (
            Client(
                address="",
                municipality="Bogotá",
                department="Cundinamarca",
            ).full_location
            == "Bogotá, Cundinamarca"
        )
        assert (
            Client(
                address="Calle 1",
                municipality="",
                department="",
            ).full_location
            == "Calle 1"
        )
        assert Client().full_location == ""

    def test_phone_display_should_separate_the_country_code(self) -> None:
        """The visible phone gains one space after +57; the stored value does not."""
        client = Client(phone="+573147162295")
        assert client.phone_display == "+57 3147162295"
        assert client.phone == "+573147162295"

    def test_phone_display_should_leave_a_bare_national_number_untouched(
        self,
    ) -> None:
        """A value without an international prefix is not given a fake one."""
        client = Client(phone="3001234567")
        assert client.phone_display == "3001234567"

    def test_nit_base_display_should_group_without_the_verification_digit(
        self,
    ) -> None:
        """The compact sale card shows the grouped base only."""
        client = Client(nit="9001234567")
        assert client.nit_base_display == "900.123.456"

    def test_nit_display_should_group_with_the_verification_digit(self) -> None:
        """The directory card keeps the verification digit after a dash."""
        client = Client(nit="10881234567")
        assert client.nit_display == "1.088.123.456-7"

    def test_nit_display_should_be_empty_without_a_nit(self) -> None:
        """A blank NIT renders nothing, not a lone dash."""
        client = Client(nit="")
        assert client.nit_base_display == ""
        assert client.nit_display == ""

    def test_display_name_property(self) -> None:
        """Client.display_name should return business_name when present."""
        client = Client(
            business_name="Mi Tienda",
            first_name="Juan",
            first_last_name="Pérez",
        )
        assert client.display_name == "Mi Tienda"

    def test_display_name_fallback(self) -> None:
        """Client.display_name falls back to full_name when business_name empty."""
        client = Client(
            business_name="",
            first_name="Juan",
            first_last_name="Pérez",
        )
        assert client.display_name == "Juan Pérez"

    def test_client_has_all_fields(self) -> None:
        """Client should have all required fields."""
        client = Client(
            business_name="Test Client",
            first_name="Juan",
            first_last_name="Pérez",
            second_name="Carlos",
            second_last_name="García",
            code="CL001",
            phone="3001234567",
            address="Calle 123",
            municipality="Medellín",
            department="Antioquia",
            contact_info="Juan Pérez - 3001234567",
            nit="900123456-7",
            is_active=True,
        )
        assert client.business_name == "Test Client"
        assert client.first_name == "Juan"
        assert client.second_name == "Carlos"
        assert client.first_last_name == "Pérez"
        assert client.second_last_name == "García"
        assert client.code == "CL001"
        assert client.phone == "3001234567"
        assert client.address == "Calle 123"
        assert client.municipality == "Medellín"
        assert client.department == "Antioquia"
        assert client.contact_info == "Juan Pérez - 3001234567"
        assert client.nit == "900123456-7"
        assert client.is_active is True

    def test_client_defaults(self) -> None:
        """Client should have correct default values for optional fields."""
        client = Client(
            business_name="Test Client",
            first_name="Juan",
            first_last_name="Pérez",
        )
        assert client.code == ""
        assert client.phone == ""
        assert client.address == ""
        assert client.municipality == ""
        assert client.department == ""
        assert client.contact_info == ""
        assert client.nit == ""
        assert client.second_name == ""
        assert client.second_last_name == ""
        assert client.is_active is True

    def test_client_price_list_required(self) -> None:
        """Client.price_list should be required at database level."""
        field = Client._meta.get_field("price_list")
        assert field.null is False
        assert field.blank is False

    def test_client_ordering_by_business_name(self) -> None:
        """Client Meta ordering should be by business_name."""
        assert Client._meta.ordering == ["business_name"]


@pytest.mark.django_db
class TestClientModelDB:
    """Tests for the Client model that require a database."""

    @pytest.mark.usefixtures("default_pricelist")
    def test_create_with_price_list(self) -> None:
        """Client can be created with an explicit PriceList."""
        default_pricelist = PriceList.objects.get(is_default=True)
        client = Client.objects.create(
            business_name="Tienda Test",
            first_name="Juan",
            first_last_name="Pérez",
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
        client = Client(
            business_name="Test Client",
            first_name="Juan",
            first_last_name="Pérez",
        )
        # Don't set price_list - should fail at DB level
        with pytest.raises(IntegrityError):
            client.save()

    @pytest.mark.usefixtures("default_pricelist")
    def test_soft_deactivate_preserves_data(self) -> None:
        """Deactivating a client should preserve all data."""
        default_pricelist = PriceList.objects.get(is_default=True)
        client = Client.objects.create(
            business_name="Tienda Test",
            first_name="Juan",
            first_last_name="Pérez",
            price_list=default_pricelist,
            code="CL001",
            phone="3001234567",
            address="Calle 123",
        )
        client_pk = client.pk
        client_business_name = client.business_name
        client_first_name = client.first_name
        client_code = client.code

        client.is_active = False
        client.save()

        # Refresh from DB
        client.refresh_from_db()
        assert client.pk == client_pk
        assert client.business_name == client_business_name
        assert client.first_name == client_first_name
        assert client.code == client_code
        assert client.is_active is False
        # All other fields preserved
        assert client.phone == "3001234567"
        assert client.address == "Calle 123"
