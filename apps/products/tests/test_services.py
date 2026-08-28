"""Tests for the products domain services."""

from io import BytesIO

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from PIL import Image

from apps.products.models import Product
from apps.products.services import create_product, deactivate_product


def _make_photo(name: str = "chip.png") -> SimpleUploadedFile:
    """Return a small valid PNG for photo upload tests."""
    buffer = BytesIO()
    Image.new("RGB", (8, 8), color="red").save(buffer, format="PNG")
    buffer.seek(0)
    return SimpleUploadedFile(name, buffer.read(), content_type="image/png")


class TestCreateProduct:
    """Tests for create_product."""

    @pytest.mark.django_db
    def test_create_with_name_should_activate_by_default(self) -> None:
        """A product created with a name should be active by default."""
        product = create_product(name="Papas Fritas Clásicas")
        assert product.name == "Papas Fritas Clásicas"
        assert product.is_active is True

    @pytest.mark.django_db
    def test_create_with_optional_fields_should_persist_them(self) -> None:
        """Optional code, description, and photo should be persisted."""
        photo = _make_photo()
        product = create_product(
            name="Papas Limón",
            code="P-002",
            description="Sabor limón 150g",
            photo=photo,
        )
        assert product.code == "P-002"
        assert product.description == "Sabor limón 150g"
        stored_photo = product.photo
        assert stored_photo
        stored_name = stored_photo.name
        assert stored_name
        assert stored_name.startswith("products/")

    @pytest.mark.django_db
    def test_create_without_optional_fields_should_use_empty_defaults(self) -> None:
        """Products without optional fields should use empty defaults."""
        product = create_product(name="Solo Nombre")
        assert product.code == ""
        assert product.description == ""
        assert product.photo == ""

    @pytest.mark.django_db
    def test_created_product_should_be_persisted(self) -> None:
        """create_product should persist the product to the database."""
        product = create_product(name="Papas BBQ")
        assert Product.objects.filter(pk=product.pk).exists()


class TestDeactivateProduct:
    """Tests for deactivate_product."""

    @pytest.mark.django_db
    def test_deactivate_should_set_is_active_false(self) -> None:
        """Deactivating a product should set is_active to False."""
        product = create_product(name="Papas Fritas")
        deactivate_product(product)
        product.refresh_from_db()
        assert product.is_active is False

    @pytest.mark.django_db
    def test_deactivate_when_already_inactive_should_be_idempotent(self) -> None:
        """Deactivating an already-inactive product should not raise."""
        product = create_product(name="Papas Fritas")
        deactivate_product(product)
        deactivate_product(product)
        product.refresh_from_db()
        assert product.is_active is False
