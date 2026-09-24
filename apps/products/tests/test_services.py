"""Tests for the products domain services."""

from io import BytesIO

import pytest
from django.core.files.storage import default_storage
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from PIL import Image

from apps.products.exceptions import (
    CannotReplaceAndClearPhotoError,
    InvalidProductPhotoError,
    ProductNameRequiredError,
)
from apps.products.models import Product
from apps.products.services import (
    activate_product,
    create_product,
    deactivate_product,
    update_product,
)
from apps.products.tests.photo import make_photo
from apps.products.validators import MAX_PRODUCT_PHOTO_SIZE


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
        photo = make_photo()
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


@pytest.mark.django_db
class TestCreateProductPhotoValidation:
    """create_product enforces the photo contract (ADR 0008, ticket 04).

    The service is the authority: an invalid photo must reject the whole
    creation, persisting neither the Product nor its photo, even though the
    form already provides early feedback.
    """

    def test_invalid_photo_rejects_with_typed_error_and_persists_nothing(self) -> None:
        fake = SimpleUploadedFile("falso.jpg", b"esto no es una imagen")

        with pytest.raises(InvalidProductPhotoError):
            create_product(name="Papas Falsas", photo=fake)

        assert Product.objects.count() == 0

    def test_oversized_photo_rejects_before_persisting(self) -> None:
        oversized = SimpleUploadedFile(
            "grande.jpg",
            b"\x00" * (MAX_PRODUCT_PHOTO_SIZE + 1),
            content_type="image/jpeg",
        )

        with pytest.raises(InvalidProductPhotoError) as excinfo:
            create_product(name="Papas Grandes", photo=oversized)

        assert Product.objects.count() == 0
        assert str(excinfo.value) == "La foto no puede superar los 5 MB."

    def test_unsupported_format_rejects_by_content_not_extension(self) -> None:
        buffer = BytesIO()
        Image.new("RGB", (8, 8), color="blue").save(buffer, format="BMP")
        buffer.seek(0)
        bmp = SimpleUploadedFile("bmp.png", buffer.read(), content_type="image/png")

        with pytest.raises(InvalidProductPhotoError) as excinfo:
            create_product(name="Papas BMP", photo=bmp)

        assert Product.objects.count() == 0
        assert str(excinfo.value) == "La foto debe estar en formato JPEG, PNG o WebP."

    def test_valid_photo_is_kept(self) -> None:
        product = create_product(name="Papas Con Foto", photo=make_photo(name="chip"))

        photo_name = product.photo.name
        assert product.photo
        assert photo_name is not None
        assert photo_name.startswith("products/")


class TestUpdateProduct:
    """Tests for update_product."""

    @pytest.mark.django_db
    def test_update_should_change_display_fields(self) -> None:
        """Name, code, and description persist through update_product."""
        product = create_product(name="Papas Fritas", code="OLD", description="antes")

        update_product(product, name="Papas Limón", code="NEW", description="después")

        product.refresh_from_db()
        assert product.name == "Papas Limón"
        assert product.code == "NEW"
        assert product.description == "después"

    @pytest.mark.django_db
    def test_update_should_strip_surrounding_whitespace(self) -> None:
        """update_product trims all three editable text fields."""
        product = create_product(name="Papas")

        update_product(
            product,
            name="  Papas Cítricas  ",
            code="   P-04   ",
            description="   sabor cítrico   ",
        )

        product.refresh_from_db()
        assert product.name == "Papas Cítricas"
        assert product.code == "P-04"
        assert product.description == "sabor cítrico"

    @pytest.mark.django_db
    def test_update_single_field_should_preserve_the_others(self) -> None:
        """Editing one field never touches the other non-empty fields."""
        product = create_product(name="Papas", code="C1", description="original")

        update_product(product, name="Papas 2", code="C1", description="original")

        product.refresh_from_db()
        assert product.name == "Papas 2"
        assert product.code == "C1"
        assert product.description == "original"

    @pytest.mark.django_db
    def test_update_should_reject_blank_name_and_leave_product_unchanged(self) -> None:
        """A whitespace-only name aborts the edit and changes nothing."""
        product = create_product(name="Papas", code="C1")

        with pytest.raises(ProductNameRequiredError):
            update_product(product, name="   ", code="C1", description="")

        product.refresh_from_db()
        assert product.name == "Papas"
        assert product.code == "C1"

    @pytest.mark.django_db
    def test_update_without_changes_should_be_a_noop(self) -> None:
        """Re-submitting identical values leaves the product untouched."""
        product = create_product(name="Papas", code="C1", description="d")

        update_product(
            product,
            name=product.name,
            code=product.code,
            description=product.description,
        )

        product.refresh_from_db()
        assert product.name == "Papas"
        assert product.is_active is True

    @pytest.mark.django_db
    def test_update_should_never_touch_is_active(self) -> None:
        """is_active is never editable; an inactive edited product stays so."""
        product = create_product(name="Papas")
        deactivate_product(product)

        update_product(product, name="Papas 2", code="", description="")

        product.refresh_from_db()
        assert product.name == "Papas 2"
        assert product.is_active is False


@pytest.mark.django_db
class TestUpdateProductPhotoLifecycle:
    """update_product photo lifecycle (ADR 0008, ticket 05).

    Three explicit photo states: keep (no photo + no clear), replace (a new
    file), remove (clear_photo). Replacing/removing never touches storage
    until the DB transaction commits (``transaction.on_commit``), so a
    rollback can never leave a live DB reference pointing at a deleted file.
    """

    def test_no_photo_signal_keeps_stored_photo(self) -> None:
        """Omitting both signals keeps the current photo in DB and storage."""
        product = create_product(name="Papas", photo=make_photo(name="vieja"))
        stored_before = product.photo.name
        assert stored_before

        update_product(product, name="Papas 2", code="", description="")

        product.refresh_from_db()
        assert product.photo.name == stored_before
        assert default_storage.exists(stored_before)

    def test_replacement_swaps_row_immediately_and_deletes_old_file_after_commit(
        self,
    ) -> None:
        """A new file replaces the DB photo now, the old file only on commit."""
        product = create_product(name="Papas", photo=make_photo(name="vieja"))
        old_name = product.photo.name
        assert old_name

        with TestCase.captureOnCommitCallbacks(execute=False) as callbacks:
            update_product(
                product,
                name="Papas",
                code="",
                description="",
                photo=make_photo(name="nueva"),
            )

        product.refresh_from_db()
        new_name = product.photo.name
        assert new_name != old_name
        assert default_storage.exists(new_name)
        # The physical deletion is deferred until the DB transaction commits,
        # so the replaced file still exists while the transaction is open.
        assert default_storage.exists(old_name)

        for callback in callbacks:
            callback()
        assert not default_storage.exists(old_name)

    def test_clear_photo_empties_column_and_deletes_file_after_commit(self) -> None:
        """clear_photo removes the photo from the row and deletes its file."""
        product = create_product(name="Papas", photo=make_photo(name="vieja"))
        old_name = product.photo.name
        assert old_name

        with TestCase.captureOnCommitCallbacks(execute=True):
            update_product(
                product, name="Papas", code="", description="", clear_photo=True
            )

        product.refresh_from_db()
        assert not product.photo
        assert not default_storage.exists(old_name)

    def test_clear_photo_without_stored_photo_is_a_noop(self) -> None:
        """Removing a photo that does not exist changes nothing."""
        product = create_product(name="Papas")

        update_product(
            product, name="Papas Actualizado", code="", description="", clear_photo=True
        )

        product.refresh_from_db()
        assert not product.photo
        assert product.name == "Papas Actualizado"

    def test_photo_and_clear_photo_together_should_reject(self) -> None:
        """A replace+remove request is a contradiction and must be rejected."""
        product = create_product(name="Papas", photo=make_photo(name="vieja"))
        old_name = product.photo.name
        assert old_name

        with pytest.raises(CannotReplaceAndClearPhotoError):
            update_product(
                product,
                name="Papas",
                code="",
                description="",
                photo=make_photo(name="nueva"),
                clear_photo=True,
            )

        product.refresh_from_db()
        assert product.photo.name == old_name
        assert default_storage.exists(old_name)

    def test_invalid_photo_rejects_update_and_keeps_original(self) -> None:
        """The photo contract is enforced inside update_product too."""
        product = create_product(name="Papas", photo=make_photo(name="vieja"))
        old_name = product.photo.name
        assert old_name
        fake = SimpleUploadedFile("falso.jpg", b"esto no es una imagen")

        with pytest.raises(InvalidProductPhotoError):
            update_product(product, name="Papas", code="", description="", photo=fake)

        product.refresh_from_db()
        assert product.name == "Papas"
        assert product.photo.name == old_name
        assert default_storage.exists(old_name)

    def test_oversized_photo_rejects_update(self) -> None:
        """An oversized replacement is rejected before any write."""
        product = create_product(name="Papas")
        oversized = SimpleUploadedFile(
            "grande.jpg",
            b"\x00" * (MAX_PRODUCT_PHOTO_SIZE + 1),
            content_type="image/jpeg",
        )

        with pytest.raises(InvalidProductPhotoError):
            update_product(
                product, name="Papas", code="", description="", photo=oversized
            )

        product.refresh_from_db()
        assert not product.photo

    def test_replacement_tolerates_missing_old_file(self) -> None:
        """A replacement never fails if the old file is already gone."""
        product = create_product(name="Papas", photo=make_photo(name="vieja"))
        old_name = product.photo.name
        assert old_name
        default_storage.delete(old_name)

        with TestCase.captureOnCommitCallbacks(execute=True):
            update_product(
                product,
                name="Papas",
                code="",
                description="",
                photo=make_photo(name="nueva"),
            )

        product.refresh_from_db()
        assert product.photo.name != old_name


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
