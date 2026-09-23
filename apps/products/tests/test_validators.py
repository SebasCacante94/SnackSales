"""Unit tests for the Product photo validator (photo contract, ticket 04).

``validate_product_photo`` enforces the photo contract from ADR 0008: real
content sniffing with Pillow (never the file extension), JPEG/PNG/WebP only,
and a 5 MB ceiling. These tests pin the accepted formats, the extension-is-
irrelevant behavior, the size boundary, and the rejections, without touching
the database.
"""

from io import BytesIO

import pytest
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from PIL import Image

from apps.products.exceptions import (
    PHOTO_FORMAT_MESSAGE,
    PHOTO_NOT_IMAGE_MESSAGE,
    PHOTO_TOO_LARGE_MESSAGE,
)
from apps.products.tests.photo import make_photo
from apps.products.validators import (
    MAX_PRODUCT_PHOTO_SIZE,
    validate_product_photo,
)

pytestmark = pytest.mark.unit


class TestAcceptedFormats:
    """JPEG, PNG and WebP pass by real content."""

    @pytest.mark.parametrize("format_", ["JPEG", "PNG", "WEBP"])
    def test_supported_format_accepted(self, format_: str) -> None:
        validate_product_photo(make_photo(format_))

    def test_extension_never_matters_for_a_supported_image(self) -> None:
        """A PNG named ``.jpg`` must pass: content, not extension, decides."""
        validate_product_photo(make_photo("PNG", name="engano"))

    def test_blank_is_accepted(self) -> None:
        validate_product_photo(None)


class TestRejectedByContent:
    """Files whose bytes are not a supported image are rejected."""

    def test_non_image_bytes_rejected(self) -> None:
        with pytest.raises(ValidationError) as excinfo:
            validate_product_photo(
                SimpleUploadedFile("falso.jpg", b"esto no es una imagen")
            )
        assert excinfo.value.messages == [PHOTO_NOT_IMAGE_MESSAGE]

    def test_unsupported_image_format_rejected_by_content(self) -> None:
        """A valid BMP named ``.png`` must be rejected as an unsupported format."""
        buffer = BytesIO()
        Image.new("RGB", (8, 8), color="blue").save(buffer, format="BMP")
        buffer.seek(0)
        with pytest.raises(ValidationError) as excinfo:
            validate_product_photo(
                SimpleUploadedFile("bmp.png", buffer.read(), content_type="image/png")
            )
        assert excinfo.value.messages == [PHOTO_FORMAT_MESSAGE]

    def test_gif_rejected_by_content(self) -> None:
        buffer = BytesIO()
        Image.new("RGB", (8, 8), color="green").save(buffer, format="GIF")
        buffer.seek(0)
        with pytest.raises(ValidationError) as excinfo:
            validate_product_photo(
                SimpleUploadedFile(
                    "animado.gif", buffer.read(), content_type="image/gif"
                )
            )
        assert excinfo.value.messages == [PHOTO_FORMAT_MESSAGE]


class TestSizeLimit:
    """Files over the 5 MB ceiling are rejected before content is read."""

    def test_file_exactly_at_limit_is_accepted(self) -> None:
        """A photo of exactly 5 MB passes: the ceiling rejects strictly over."""
        buffer = BytesIO()
        Image.new("RGB", (8, 8), color="red").save(buffer, format="JPEG")
        content = buffer.getvalue()
        padded = content + b"\x00" * (MAX_PRODUCT_PHOTO_SIZE - len(content))
        photo = SimpleUploadedFile("borde.jpg", padded, content_type="image/jpeg")
        assert photo.size == MAX_PRODUCT_PHOTO_SIZE
        validate_product_photo(photo)

    def test_over_limit_rejected_with_size_message(self) -> None:
        oversized = b"\x00" * (MAX_PRODUCT_PHOTO_SIZE + 1)
        with pytest.raises(ValidationError) as excinfo:
            validate_product_photo(
                SimpleUploadedFile("grande.jpg", oversized, content_type="image/jpeg")
            )
        assert excinfo.value.messages == [PHOTO_TOO_LARGE_MESSAGE]
