"""Validators for the Product photo field (photo contract, ADR 0008).

The photo contract from ADR 0008 and ``docs/spec-mvp.md``: validation by real
content sniffing with Pillow - never the file extension - formats JPEG/PNG/WebP
and a 5 MB ceiling. This single validator is reused by the create/update
services (authoritative enforcement) and by the presentation forms (early
inline feedback), with the message text imported from
``apps.products.exceptions`` so there is exactly one canonical wording across
services, forms, and views.
"""

from __future__ import annotations

from typing import Any

from django.core.exceptions import ValidationError
from django.core.files import File
from PIL import Image

from apps.products.exceptions import (
    PHOTO_FORMAT_MESSAGE,
    PHOTO_NOT_IMAGE_MESSAGE,
    PHOTO_TOO_LARGE_MESSAGE,
)

MAX_PRODUCT_PHOTO_SIZE = 5 * 1024 * 1024

ALLOWED_PRODUCT_PHOTO_FORMATS: frozenset[str] = frozenset({"JPEG", "PNG", "WEBP"})


def validate_product_photo(value: File[Any] | None) -> None:
    """Validate a Product photo against the photo contract (ADR 0008).

    The file byte size is checked first (5 MB ceiling) so an oversized file
    is rejected before Pillow decodes anything; the format is then decided by
    real content via ``Image.open`` + ``verify``, never by the extension, and
    must be JPEG, PNG or WebP. A ``None`` value is accepted because the photo
    is optional.

    Args:
        value: The uploaded photo file, or ``None``.

    Raises:
        ValidationError: If the file exceeds 5 MB, is not a decodable image,
            or is an image whose format is not JPEG/PNG/WebP.
    """
    if value is None:
        return
    if value.size > MAX_PRODUCT_PHOTO_SIZE:
        raise ValidationError(PHOTO_TOO_LARGE_MESSAGE)
    try:
        image = Image.open(value)
        try:
            image.verify()
        except (OSError, ValueError) as exc:
            raise ValidationError(PHOTO_NOT_IMAGE_MESSAGE) from exc
    except (OSError, ValueError) as exc:
        raise ValidationError(PHOTO_NOT_IMAGE_MESSAGE) from exc
    if image.format not in ALLOWED_PRODUCT_PHOTO_FORMATS:
        raise ValidationError(PHOTO_FORMAT_MESSAGE)
