"""Server-side validation and processing of the company logo image.

The browser sends the result of a definitive square crop; the server never
trusts its extension or MIME type. It opens the bytes with Pillow, verifies
the real format (PNG, JPEG or WebP), the 5 MB ceiling, the square shape
between 512 and 1024 pixels, rejects animations and fully transparent images,
applies the EXIF orientation, normalizes to RGBA and re-encodes PNG.

The three variants are generated here, in memory, before the service touches
the database or storage (ADR 0019 protocol): a 1024 square master without the
shape and 512/128 display variants with the shape mask applied. Metadata
(EXIF, ICC, textual chunks) never reaches the stored bytes: the processed
images are rebuilt as plain RGBA and saved without the source's ``info``.

The shape mask is applied by the server, not by CSS or a client export, so the
served asset is the same in print and on screen. ``rounded`` uses a radius of
22% of the side, the documented visual default; ``circle`` uses an ellipse.
"""

from __future__ import annotations

import io
from dataclasses import dataclass
from typing import Any

from django.core.files import File
from PIL import Image, ImageChops, ImageDraw, ImageOps, UnidentifiedImageError

from apps.company.exceptions import (
    LOGO_ANIMATED_MESSAGE,
    LOGO_FORMAT_MESSAGE,
    LOGO_NOT_IMAGE_MESSAGE,
    LOGO_NOT_SQUARE_MESSAGE,
    LOGO_TOO_LARGE_MESSAGE,
    LOGO_TOO_MANY_PIXELS_MESSAGE,
    LOGO_TRANSPARENT_MESSAGE,
    InvalidCompanyLogoError,
)
from apps.company.shapes import ROUNDED_LOGO_RADIUS_RATIO, LogoShape

#: The upload ceiling, the same contract Product photos already use.
MAX_COMPANY_LOGO_BYTES = 5 * 1024 * 1024

#: The accepted source formats. SVG is deliberately absent: it is rasterized
#: by the browser and never reaches this server.
ALLOWED_COMPANY_LOGO_FORMATS: frozenset[str] = frozenset({"PNG", "JPEG", "WEBP"})

#: The accepted side of the already-cropped square, in pixels.
MIN_COMPANY_LOGO_SIDE = 512
MAX_COMPANY_LOGO_SIDE = 1024

#: The smallest side the browser accepts from a raster source *before* the
#: crop (UIX-101). It is an earlier, browser-only gate: the square the editor
#: exports is still validated against ``MIN_COMPANY_LOGO_SIDE`` by the server.
MIN_COMPANY_LOGO_SOURCE_SIDE = 256

#: The stored resolutions (ADR 0019): master without shape, display/small with.
MASTER_SIZE = 1024
DISPLAY_SIZE = 512
SMALL_SIZE = 128

#: A defensive cap against decompression bombs before the image is resized.
#: Pillow's own default is higher; this one is stated here so the refusal is a
#: domain decision rather than an implementation detail of the library.
MAX_SOURCE_PIXELS = 40_000_000

#: The mask is drawn at this multiple and downsampled, which keeps the edge
#: smooth instead of visibly stepped at 128 px.
MASK_SUPERSAMPLE = 4


@dataclass(frozen=True, slots=True)
class ProcessedLogo:
    """The three PNG payloads ready to be written to storage.

    Attributes:
        master: 1024 square RGBA PNG without the shape.
        display: 512 RGBA PNG with the chosen shape applied.
        small: 128 RGBA PNG with the chosen shape applied.
    """

    master: bytes
    display: bytes
    small: bytes


def process_logo_image(image: File[Any], *, shape: LogoShape) -> ProcessedLogo:
    """Validate ``image`` and return the three encoded variants.

    Args:
        image: The uploaded, already-cropped raster file.
        shape: The shape to apply to the display and small variants.

    Returns:
        The three PNG payloads.

    Raises:
        InvalidCompanyLogoError: If the upload exceeds 5 MB, is not a
            decodable PNG/JPEG/WebP, is animated, is not a square between
            512 and 1024 pixels, exceeds the source pixel cap, or is fully
            transparent.
    """
    if image.size is not None and image.size > MAX_COMPANY_LOGO_BYTES:
        raise InvalidCompanyLogoError(LOGO_TOO_LARGE_MESSAGE)

    rgba = _load_rgba(image)
    _validate_square(rgba)

    master = _resize_square(rgba, MASTER_SIZE)
    display = _apply_shape(_resize_square(master, DISPLAY_SIZE), shape)
    small = _apply_shape(_resize_square(master, SMALL_SIZE), shape)
    return ProcessedLogo(
        master=_encode_png(master),
        display=_encode_png(display),
        small=_encode_png(small),
    )


def process_master_image(master: bytes, *, shape: LogoShape) -> ProcessedLogo:
    """Regenerate the three variants from the stored master, without an upload.

    A shape-only change reads the current 1024 master (which deliberately
    carries no shape mask) and writes the same master bytes back under the new
    version token, with fresh display/small variants masked with ``shape``.
    Rewriting the master keeps every version self-contained, so the future
    retention pruning can delete a version's three names without touching a
    master another version still references.

    Args:
        master: The bytes read from the current master storage name.
        shape: The new shape to apply to the display and small variants.

    Returns:
        The three PNG payloads for the new version.

    Raises:
        InvalidCompanyLogoError: If the stored master is not a clean 1024
            square PNG. The service translates this into a user-facing
            "upload a new image" failure; it is never an upload rejection.
    """
    rgba = _load_rgba(io.BytesIO(master))
    if rgba.size != (MASTER_SIZE, MASTER_SIZE):
        raise InvalidCompanyLogoError(LOGO_NOT_SQUARE_MESSAGE)

    clean_master = _resize_square(rgba, MASTER_SIZE)
    display = _apply_shape(_resize_square(clean_master, DISPLAY_SIZE), shape)
    small = _apply_shape(_resize_square(clean_master, SMALL_SIZE), shape)
    return ProcessedLogo(
        master=_encode_png(clean_master),
        display=_encode_png(display),
        small=_encode_png(small),
    )


def _load_rgba(source: Any) -> Image.Image:
    """Open ``source``, reject the format contract and return RGBA pixels.

    Shared by the upload path and the stored-master path so the decode errors
    are translated once: a decodable but unsupported format, an animation, a
    decompression bomb, and a non-image all become the same typed rejection.
    EXIF orientation is applied here; the stored master has none, so the same
    step is a no-op there.

    Raises:
        InvalidCompanyLogoError: If Pillow cannot decode the source or the
            format/animation is outside the contract.
    """
    try:
        with Image.open(source) as opened:
            _validate_format_and_animation(opened)
            return _as_rgba(ImageOps.exif_transpose(opened))
    except InvalidCompanyLogoError:
        raise
    except Image.DecompressionBombError as exc:
        raise InvalidCompanyLogoError(LOGO_TOO_MANY_PIXELS_MESSAGE) from exc
    except (UnidentifiedImageError, OSError, ValueError) as exc:
        raise InvalidCompanyLogoError(LOGO_NOT_IMAGE_MESSAGE) from exc


def _validate_format_and_animation(opened: Image.Image) -> None:
    """Reject a format outside the contract and every animated image."""
    if opened.format not in ALLOWED_COMPANY_LOGO_FORMATS:
        raise InvalidCompanyLogoError(LOGO_FORMAT_MESSAGE)
    if getattr(opened, "is_animated", False):
        raise InvalidCompanyLogoError(LOGO_ANIMATED_MESSAGE)


def _validate_square(image: Image.Image) -> None:
    """Reject non-square images and sides outside 512-1024 pixels."""
    width, height = image.size
    if width * height > MAX_SOURCE_PIXELS:
        raise InvalidCompanyLogoError(LOGO_TOO_MANY_PIXELS_MESSAGE)
    if width != height or not MIN_COMPANY_LOGO_SIDE <= width <= MAX_COMPANY_LOGO_SIDE:
        raise InvalidCompanyLogoError(LOGO_NOT_SQUARE_MESSAGE)


def _as_rgba(image: Image.Image) -> Image.Image:
    """Normalize to RGBA and reject a fully transparent result."""
    rgba = image.convert("RGBA")
    if rgba.getchannel("A").getextrema() == (0, 0):
        raise InvalidCompanyLogoError(LOGO_TRANSPARENT_MESSAGE)
    return rgba


def _resize_square(image: Image.Image, size: int) -> Image.Image:
    """Return a clean square RGBA image at ``size`` with no source metadata."""
    resized = image.resize((size, size), Image.Resampling.LANCZOS)
    # Rebuild the image instead of copying ``info``: the stored PNG must not
    # carry EXIF, ICC profiles or textual chunks from the upload.
    clean = Image.new("RGBA", resized.size)
    clean.paste(resized, (0, 0))
    return clean


def _apply_shape(image: Image.Image, shape: LogoShape) -> Image.Image:
    """Apply the server-side shape mask to the image's alpha channel."""
    if shape == "square":
        return image
    side = image.size[0]
    large_side = side * MASK_SUPERSAMPLE
    mask = Image.new("L", (large_side, large_side), 0)
    draw = ImageDraw.Draw(mask)
    if shape == "circle":
        draw.ellipse((0, 0, large_side - 1, large_side - 1), fill=255)
    else:
        radius = round(side * ROUNDED_LOGO_RADIUS_RATIO) * MASK_SUPERSAMPLE
        draw.rounded_rectangle(
            (0, 0, large_side - 1, large_side - 1),
            radius=radius,
            fill=255,
        )
    resized_mask = mask.resize((side, side), Image.Resampling.LANCZOS)
    shaped = image.copy()
    shaped.putalpha(ImageChops.multiply(shaped.getchannel("A"), resized_mask))
    return shaped


def _encode_png(image: Image.Image) -> bytes:
    """Encode an RGBA image as a PNG without any metadata."""
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()
