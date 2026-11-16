"""Pillow-backed logo uploads for the company identity tests.

One builder replaces the hand-rolled image setup that would otherwise be
copied across the service and view suites. Tests choose the format, side and
transparency explicitly; the default is the normal 1024 square PNG the Empresa
editor exports.
"""

from __future__ import annotations

from io import BytesIO

from django.core.files.uploadedfile import SimpleUploadedFile
from PIL import Image

_EXTENSIONS = {"PNG": "png", "JPEG": "jpg", "WEBP": "webp"}
_CONTENT_TYPES = {
    "PNG": "image/png",
    "JPEG": "image/jpeg",
    "WEBP": "image/webp",
}


def logo_bytes(
    *,
    size: int | tuple[int, int] = 1024,
    format_: str = "PNG",
    color: tuple[int, int, int, int] = (30, 100, 200, 255),
) -> bytes:
    """Return an encoded square image of ``size`` in ``format_``."""
    dimensions = (size, size) if isinstance(size, int) else size
    image = Image.new("RGBA", dimensions, color=color)
    if format_ == "JPEG":
        image = image.convert("RGB")
    buffer = BytesIO()
    image.save(buffer, format=format_)
    return buffer.getvalue()


def logo_upload(
    *,
    size: int | tuple[int, int] = 1024,
    format_: str = "PNG",
    color: tuple[int, int, int, int] = (30, 100, 200, 255),
    name: str = "logo",
) -> SimpleUploadedFile:
    """Return a valid logo upload for the given format and dimensions."""
    return SimpleUploadedFile(
        f"{name}.{_EXTENSIONS[format_]}",
        logo_bytes(size=size, format_=format_, color=color),
        content_type=_CONTENT_TYPES[format_],
    )


def transparent_logo_upload(*, size: int = 1024) -> SimpleUploadedFile:
    """Return a fully transparent PNG upload, which the server must reject."""
    return logo_upload(size=size, color=(0, 0, 0, 0), name="transparent")


def animated_webp_upload(*, size: int = 1024) -> SimpleUploadedFile:
    """Return a two-frame animated WebP upload."""
    frames = [
        Image.new("RGBA", (size, size), color=(255, 0, 0, 255)),
        Image.new("RGBA", (size, size), color=(0, 255, 0, 255)),
    ]
    buffer = BytesIO()
    frames[0].save(
        buffer,
        format="WEBP",
        save_all=True,
        append_images=frames[1:],
        duration=100,
        loop=0,
    )
    return SimpleUploadedFile(
        "animated.webp",
        buffer.getvalue(),
        content_type="image/webp",
    )
