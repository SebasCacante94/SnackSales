"""Validators for the Product photo field (photo contract, ADR 0008).

The photo contract from ADR 0008 and ``docs/spec-mvp.md``: validation by real
content sniffing with Pillow - never the file extension - formats JPEG/PNG/WebP
and a 5 MB ceiling. This single validator is reused by the create/update
services (authoritative enforcement) and by the presentation forms (early
inline feedback), with the message text imported from
``apps.products.exceptions`` so there is exactly one canonical wording across
services, forms, and views.

Decompression bombs and oversized pixel dimensions are rejected explicitly.
Pillow signals a suspicious pixel count with ``DecompressionBombWarning`` at
its own threshold and raises ``DecompressionBombError`` beyond twice it; both
are turned into one comprehensible validation error instead of a 500, and a
lower project ceiling keeps ordinary oversized photos out before the decode
cost grows. Animated images are rejected outright: the product photo is a
single still frame, and an animated file would otherwise pass the format check
and be silently flattened by the browser.
"""

from __future__ import annotations

import warnings
from typing import Any

from django.core.exceptions import ValidationError
from django.core.files import File
from PIL import Image

from apps.products.exceptions import (
    PHOTO_ANIMATED_MESSAGE,
    PHOTO_FORMAT_MESSAGE,
    PHOTO_NOT_IMAGE_MESSAGE,
    PHOTO_TOO_LARGE_MESSAGE,
    PHOTO_TOO_MANY_PIXELS_MESSAGE,
)

MAX_PRODUCT_PHOTO_SIZE = 5 * 1024 * 1024

#: A still photo below this ceiling keeps the decode cost bounded. It is far
#: above a modern phone camera's output and well below Pillow's own bomb
#: threshold, so ordinary photos pass while a deliberately huge file is
#: rejected before its pixel buffer is allocated.
MAX_PRODUCT_PHOTO_PIXELS = 40_000_000

ALLOWED_PRODUCT_PHOTO_FORMATS: frozenset[str] = frozenset({"JPEG", "PNG", "WEBP"})


def validate_product_photo(value: File[Any] | None) -> None:
    """Validate a Product photo against the photo contract (ADR 0008).

    The file byte size is checked first (5 MB ceiling) so an oversized file
    is rejected before Pillow decodes anything; the format is then decided by
    real content via ``Image.open`` + ``verify``, never by the extension, and
    must be JPEG, PNG or WebP. A ``None`` value is accepted because the photo
    is optional.

    The pixel count is checked after opening but before the full decode, and a
    Pillow decompression-bomb signal is translated into the same rejection.
    Animated files are rejected because the field stores a single still image.

    Args:
        value: The uploaded photo file, or ``None``.

    Raises:
        ValidationError: If the file exceeds 5 MB, is not a decodable image,
            is an image whose format is not JPEG/PNG/WebP, is animated, or has
            too many pixels.
    """
    if value is None:
        return
    if value.size > MAX_PRODUCT_PHOTO_SIZE:
        raise ValidationError(PHOTO_TOO_LARGE_MESSAGE)
    try:
        # ``Image.open`` only reads the header, so ``size``/``format`` are
        # available before the expensive decode. Treat Pillow's bomb warning as
        # an error so it cannot slip through as a silent warning.
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            image = Image.open(value)
    except (Image.DecompressionBombError, Image.DecompressionBombWarning) as exc:
        raise ValidationError(PHOTO_TOO_MANY_PIXELS_MESSAGE) from exc
    except (OSError, ValueError) as exc:
        raise ValidationError(PHOTO_NOT_IMAGE_MESSAGE) from exc

    with image:
        width, height = image.size
        if width * height > MAX_PRODUCT_PHOTO_PIXELS:
            raise ValidationError(PHOTO_TOO_MANY_PIXELS_MESSAGE)
        if image.format not in ALLOWED_PRODUCT_PHOTO_FORMATS:
            raise ValidationError(PHOTO_FORMAT_MESSAGE)
        if getattr(image, "is_animated", False) or getattr(image, "n_frames", 1) > 1:
            raise ValidationError(PHOTO_ANIMATED_MESSAGE)
        try:
            image.verify()
        except (OSError, ValueError) as exc:
            raise ValidationError(PHOTO_NOT_IMAGE_MESSAGE) from exc
