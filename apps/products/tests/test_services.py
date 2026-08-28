"""Tests for the products domain services."""

from io import BytesIO

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from PIL import Image

from apps.products.exceptions import ProductNameRequiredError
from apps.products.models import Product
from apps.products.services import (
    activate_product,
    create_product,
    deactivate_product,
)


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

    @pytest.mark.django_db
    def test_create_should_strip_surrounding_whitespace(self) -> None:
        """create_product should trim name, code, and description."""
        product = create_product(
            name="  Papas Fritas  ",
            code="   P-003   ",
            description="   Sabor original 150g   ",
        )
        assert product.name == "Papas Fritas"
        assert product.code == "P-003"
        assert product.description == "Sabor original 150g"

    @pytest.mark.django_db
    def test_create_should_reject_whitespace_only_name(self) -> None:
        """A name made only of spaces must not create a blank-name product."""
        with pytest.raises(ProductNameRequiredError):
            create_product(name="   ")
        assert Product.objects.count() == 0

    @pytest.mark.django_db
    def test_create_should_reject_empty_name(self) -> None:
        """An empty name must not create a blank-name product."""
        with pytest.raises(ProductNameRequiredError):
            create_product(name="")
        assert Product.objects.count() == 0

    @pytest.mark.django_db
    def test_create_should_collapse_whitespace_only_code_to_empty(self) -> None:
        """A code made only of spaces should be stored as an empty string."""
        product = create_product(name="Papas Fritas", code="   ")
        assert product.code == ""

    @pytest.mark.django_db
    def test_create_should_accept_free_form_code_without_validation(self) -> None:
        """Code is free-form; any non-whitespace string is accepted."""
        product = create_product(name="Papas Fritas", code="abc-123 XYZ")
        assert product.code == "abc-123 XYZ"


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

    @pytest.mark.django_db
    def test_deactivate_should_preserve_uuid(self) -> None:
        """Deactivating should keep the product's UUID unchanged."""
        product = create_product(name="Papas Fritas")
        original_id = product.pk
        deactivate_product(product)
        product.refresh_from_db()
        assert product.pk == original_id

    @pytest.mark.django_db
    def test_deactivate_should_not_delete_the_record_physically(self) -> None:
        """Deactivation is a soft delete - the row must survive in the DB."""
        product = create_product(name="Papas Fritas")
        deactivate_product(product)
        assert Product.objects.filter(pk=product.pk).exists()


class TestActivateProduct:
    """Tests for activate_product."""

    @pytest.mark.django_db
    def test_activate_should_set_is_active_true(self) -> None:
        """Activating an inactive product should set is_active to True."""
        product = create_product(name="Papas Fritas")
        deactivate_product(product)
        activate_product(product)
        product.refresh_from_db()
        assert product.is_active is True

    @pytest.mark.django_db
    def test_activate_when_already_active_should_be_idempotent(self) -> None:
        """Activating an already-active product should not raise."""
        product = create_product(name="Papas Fritas")
        activate_product(product)
        activate_product(product)
        product.refresh_from_db()
        assert product.is_active is True

    @pytest.mark.django_db
    def test_activate_should_preserve_uuid(self) -> None:
        """Activating should keep the product's UUID unchanged."""
        product = create_product(name="Papas Fritas")
        original_id = product.pk
        deactivate_product(product)
        activate_product(product)
        product.refresh_from_db()
        assert product.pk == original_id


class TestProductLifecycleTransitions:
    """State transitions for active/inactive without physical deletion."""

    @pytest.mark.django_db
    def test_active_to_deactivate_should_end_inactive(self) -> None:
        """Active -> deactivate -> inactive."""
        product = create_product(name="Papas")
        original_id = product.pk
        deactivate_product(product)
        product.refresh_from_db()
        assert product.is_active is False
        assert product.pk == original_id
        assert Product.objects.filter(pk=product.pk).exists()

    @pytest.mark.django_db
    def test_inactive_to_deactivate_should_stay_inactive(self) -> None:
        """Inactive -> deactivate -> inactive (no-op)."""
        product = create_product(name="Papas")
        original_id = product.pk
        deactivate_product(product)
        deactivate_product(product)
        product.refresh_from_db()
        assert product.is_active is False
        assert product.pk == original_id
        assert Product.objects.filter(pk=product.pk).exists()

    @pytest.mark.django_db
    def test_inactive_to_activate_should_end_active(self) -> None:
        """Inactive -> activate -> active."""
        product = create_product(name="Papas")
        original_id = product.pk
        deactivate_product(product)
        activate_product(product)
        product.refresh_from_db()
        assert product.is_active is True
        assert product.pk == original_id
        assert Product.objects.filter(pk=product.pk).exists()

    @pytest.mark.django_db
    def test_active_to_activate_should_stay_active(self) -> None:
        """Active -> activate -> active (no-op)."""
        product = create_product(name="Papas")
        original_id = product.pk
        activate_product(product)
        product.refresh_from_db()
        assert product.is_active is True
        assert product.pk == original_id
        assert Product.objects.filter(pk=product.pk).exists()
