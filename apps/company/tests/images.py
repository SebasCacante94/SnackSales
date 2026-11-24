"""Pillow-backed image helpers for the company identity tests.

One builder replaces the hand-rolled upload setup that would otherwise be
copied across the service and view suites. Tests choose the format, side and
transparency explicitly; the default is the normal 1024 square PNG the Empresa
editor exports. The stored-file readers, the alpha probe, the ICO frame reader
and the static-asset reader live here too, so the service, Site icon and
pruning suites share one definition instead of copying the same helpers.
"""

from __future__ import annotations

from io import BytesIO
from pathlib import Path
from typing import cast

from django.contrib.staticfiles import finders
from django.core.files.storage import default_storage
from django.core.files.uploadedfile import SimpleUploadedFile
from PIL import Image

_EXTENSIONS = {"PNG": "png", "JPEG": "jpg", "WEBP": "webp"}
_CONTENT_TYPES = {
    "PNG": "image/png",
    "JPEG": "image/jpeg",
    "WEBP": "image/webp",
}


def stored_bytes(name: str) -> bytes:
    """Read one stored file."""
    with default_storage.open(name, "rb") as stored:
        return cast(bytes, stored.read())


def stored_image(name: str) -> Image.Image:
    """Open one stored image and return its loaded pixels."""
    image = Image.open(BytesIO(stored_bytes(name)))
    image.load()
    return image


def ico_frame(data: bytes, size: int) -> Image.Image:
    """Load one exact-size ICO frame as RGBA.

    Pillow exposes every ICO frame only through the ``sizes``/``size``
    selection, so the caller names the frame it wants instead of relying on
    the container's current frame.
    """
    image = Image.open(BytesIO(data))
    image.size = (size, size)
    image.load()
    return image.convert("RGBA")


def static_asset_bytes(name: str) -> bytes:
    """Read one static asset through Django's configured static finders.

    The Site icon static fallbacks are read by the stable route outside the
    logo storage; the test reads the same source file so an assertion compares
    the served bytes with the committed asset, not with a second render.
    """
    found = finders.find(name)
    assert found is not None, f"static asset {name!r} is not findable"
    return Path(found).read_bytes()


def alpha_at(image: Image.Image, position: tuple[int, int]) -> int:
    """Return the alpha byte at ``position`` of an RGBA image."""
    pixel = image.getpixel(position)
    assert isinstance(pixel, tuple)
    return int(pixel[-1])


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
