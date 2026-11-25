"""Server-side validation and processing of the company logo image.

The browser sends the result of a definitive square crop; the server never
trusts its extension or MIME type. It opens the bytes with Pillow, verifies
the real format (PNG, JPEG or WebP), the 5 MB ceiling, the square shape
between 512 and 1024 pixels, rejects animations and fully transparent images,
applies the EXIF orientation, normalizes to RGBA and re-encodes PNG.

The logo variants and the three derived Site icons are generated here, in
memory, before the service touches the database or storage (ADR 0019 and ADR
0022): a 1024 square master without the shape, 512/128 display variants with
the shape mask applied, a 32 square PNG with the shape and transparency, a
16/32/48 ICO whose frames are each resized and masked, and a 180 Apple Touch
icon built from the unshaped master at 80% over opaque white. Metadata (EXIF,
ICC, textual chunks) never reaches the stored bytes: the processed images are
rebuilt as plain pixels and saved without the source's ``info``.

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
from apps.company.site_icons import (
    APPLE_TOUCH_ICON_CONTENT_RATIO,
    APPLE_TOUCH_ICON_SIZE,
    ICO_FRAME_SIZES,
    SITE_ICON_32_SIZE,
)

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
    """The six payloads one stored version writes to storage.

    Attributes:
        master: 1024 square RGBA PNG without the shape.
        display: 512 RGBA PNG with the chosen shape applied.
        small: 128 RGBA PNG with the chosen shape applied.
        site_icon_32: 32 square RGBA PNG with the chosen shape applied.
        site_icon_ico: Multi-size ICO with 16, 32 and 48 shaped frames.
        apple_touch_icon: 180 square opaque PNG with the unshaped master at
            80% over white.
    """

    master: bytes
    display: bytes
    small: bytes
    site_icon_32: bytes
    site_icon_ico: bytes
    apple_touch_icon: bytes


@dataclass(frozen=True, slots=True)
class ProcessedSiteIcons:
    """The three Site icon payloads derived from one stored master.

    The backfill needs exactly these three files and must not rewrite the
    master, display or small variants, so it shares the composition of the
    normal write path without paying for the other three encodings.
    """

    site_icon_32: bytes
    site_icon_ico: bytes
    apple_touch_icon: bytes


def process_logo_image(image: File[Any], *, shape: LogoShape) -> ProcessedLogo:
    """Validate ``image`` and return the six encoded payloads.

    Args:
        image: The uploaded, already-cropped raster file.
        shape: The shape to apply to the display, small and tab variants.

    Returns:
        The three logo PNGs, the multi-size ICO and the Apple Touch PNG.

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
    site_icon_32, site_icon_ico, apple_touch_icon = _site_icon_payloads(master, shape)
    return ProcessedLogo(
        master=_encode_png(master),
        display=_encode_png(display),
        small=_encode_png(small),
        site_icon_32=site_icon_32,
        site_icon_ico=site_icon_ico,
        apple_touch_icon=apple_touch_icon,
    )


def process_master_image(master: bytes, *, shape: LogoShape) -> ProcessedLogo:
    """Regenerate the six files from the stored master, without an upload.

    A shape-only change reads the current 1024 master (which deliberately
    carries no shape mask) and writes the same master bytes back under the new
    version token, with fresh display/small variants and Site icons masked with
    ``shape``. Rewriting the master keeps every version self-contained, so the
    retention pruning can delete a version's six names without touching a
    master another version still references.

    Args:
        master: The bytes read from the current master storage name.
        shape: The new shape to apply to the display and small variants.

    Returns:
        The six payloads for the new version.

    Raises:
        InvalidCompanyLogoError: If the stored master is not a clean 1024
            square PNG. The service translates this into a user-facing
            "upload a new image" failure; it is never an upload rejection.
    """
    clean_master = _load_clean_master(master)
    display = _apply_shape(_resize_square(clean_master, DISPLAY_SIZE), shape)
    small = _apply_shape(_resize_square(clean_master, SMALL_SIZE), shape)
    site_icon_32, site_icon_ico, apple_touch_icon = _site_icon_payloads(
        clean_master, shape
    )
    return ProcessedLogo(
        master=_encode_png(clean_master),
        display=_encode_png(display),
        small=_encode_png(small),
        site_icon_32=site_icon_32,
        site_icon_ico=site_icon_ico,
        apple_touch_icon=apple_touch_icon,
    )


def process_site_icons(master: bytes, *, shape: LogoShape) -> ProcessedSiteIcons:
    """Regenerate only the three Site icons from the stored master.

    The backfill adds the derived variants to a version stored before ADR 0022
    without touching the master, display or small names. It shares the exact
    composition and validation of :func:`process_master_image`, so a repaired
    legacy logo gets the same bytes the normal write path would have stored.

    Args:
        master: The bytes read from the current master storage name.
        shape: The shape the version currently carries.

    Returns:
        The 32 PNG, the multi-size ICO and the Apple Touch PNG.

    Raises:
        InvalidCompanyLogoError: If the stored master is not a clean 1024
            square PNG. The backfill translates this into its operator-facing
            master-unavailable message; it is never an upload rejection.
    """
    clean_master = _load_clean_master(master)
    site_icon_32, site_icon_ico, apple_touch_icon = _site_icon_payloads(
        clean_master, shape
    )
    return ProcessedSiteIcons(
        site_icon_32=site_icon_32,
        site_icon_ico=site_icon_ico,
        apple_touch_icon=apple_touch_icon,
    )


def _load_clean_master(master: bytes) -> Image.Image:
    """Decode and normalize the stored master, rejecting a non-1024 square."""
    rgba = _load_rgba(io.BytesIO(master))
    if rgba.size != (MASTER_SIZE, MASTER_SIZE):
        raise InvalidCompanyLogoError(LOGO_NOT_SQUARE_MESSAGE)
    return _resize_square(rgba, MASTER_SIZE)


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


def _site_icon_payloads(
    master: Image.Image,
    shape: LogoShape,
) -> tuple[bytes, bytes, bytes]:
    """Build the 32 PNG, the multi-size ICO and the 180 Apple Touch icon.

    The master is the unshaped 1024 square. The two browser-tab variants are
    generated at their own size and masked there, so the 32 px transparency
    and the three ICO frames are not a downscale of a single shaped image.
    The Apple Touch icon deliberately uses the unshaped master: iOS applies its
    own mask, and the opaque white background prevents transparency from
    turning black on the home screen.

    Returns:
        ``(site_icon_32, site_icon_ico, apple_touch_icon)`` as encoded bytes.
    """
    site_icon_32 = _apply_shape(_resize_square(master, SITE_ICON_32_SIZE), shape)
    ico_frames = {
        size: _apply_shape(_resize_square(master, size), shape)
        for size in ICO_FRAME_SIZES
    }
    return (
        _encode_png(site_icon_32),
        _encode_ico(ico_frames),
        _encode_apple_touch_icon(master),
    )


def _encode_ico(frames: dict[int, Image.Image]) -> bytes:
    """Encode the already-masked frames as one multi-size ICO.

    Pillow reuses an ``append_images`` entry whose size matches a requested
    frame exactly, so every frame keeps the mask drawn at its own resolution
    instead of being resampled from the largest one.
    """
    sizes = sorted(frames)
    largest = frames[sizes[-1]]
    buffer = io.BytesIO()
    largest.save(
        buffer,
        format="ICO",
        sizes=[(size, size) for size in sizes],
        append_images=[frames[size] for size in sizes[:-1]],
    )
    return buffer.getvalue()


def _encode_apple_touch_icon(master: Image.Image) -> bytes:
    """Encode the opaque 180 Apple Touch icon from the unshaped master.

    The master is centered at 80% of the side over opaque white. The content is
    composited over white before pasting so a transparent source cannot turn
    black in the final RGB image.
    """
    canvas = Image.new("RGB", (APPLE_TOUCH_ICON_SIZE, APPLE_TOUCH_ICON_SIZE), "white")
    content_side = round(APPLE_TOUCH_ICON_SIZE * APPLE_TOUCH_ICON_CONTENT_RATIO)
    content = _resize_square(master, content_side)
    white = Image.new("RGBA", (content_side, content_side), (255, 255, 255, 255))
    white.alpha_composite(content)
    offset = (APPLE_TOUCH_ICON_SIZE - content_side) // 2
    canvas.paste(white.convert("RGB"), (offset, offset))
    return _encode_png(canvas)


def _encode_png(image: Image.Image) -> bytes:
    """Encode an RGBA image as a PNG without any metadata."""
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()
