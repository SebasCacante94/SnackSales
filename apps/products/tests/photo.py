"""Shared test helper for building valid photo uploads (products tests).

The same solid-color image builder is needed by the validator, service, and
view test modules. A single definition prevents the copy-pasted photo helpers
that previously lived in each file - AGENTS.md section 11 rejects duplicated
hand-rolled setup helpers across test classes.
"""

from io import BytesIO

from django.core.files.uploadedfile import SimpleUploadedFile
from PIL import Image

_EXTENSIONS = {"PNG": "png", "JPEG": "jpg", "WEBP": "webp"}
_CONTENT_TYPES = {
    "PNG": "image/png",
    "JPEG": "image/jpeg",
    "WEBP": "image/webp",
}


def make_photo(
    format_: str = "PNG",
    *,
    name: str = "foto",
    size: tuple[int, int] = (8, 8),
) -> SimpleUploadedFile:
    """Return a small valid image of ``format_`` as an uploaded file."""
    buffer = BytesIO()
    Image.new("RGB", size, color="red").save(buffer, format=format_)
    buffer.seek(0)
    return SimpleUploadedFile(
        f"{name}.{_EXTENSIONS[format_]}",
        buffer.read(),
        content_type=_CONTENT_TYPES[format_],
    )
