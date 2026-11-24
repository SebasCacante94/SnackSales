"""Generated monogram fallback for the Site icon (ADR 0022).

When the company has no logo, the browser tab still gets an identity: the
first alphanumeric character of ``COMPANY_NAME`` in white over a blue circle.
The monogram is a favicon fallback, not a second logo, and it is rendered on
demand from configuration only. This module deliberately imports no model,
storage or HTTP symbol, so it can run when the database or the logo storage is
unavailable.

The three variants mirror the stored Site icon: a 32 PNG with transparency,
a 16/32/48 ICO with each frame masked at its own size, and a 180 opaque Apple
Touch icon (the blue disc at 80% over white, like the logo's Apple Touch
composition). FreeType is required for the initial; if it is unavailable the
caller serves the committed static fallback instead (ticket 03).
"""

from __future__ import annotations

import io

from django.conf import settings
from PIL import Image, ImageDraw, ImageFont

from apps.company.naming import company_initial
from apps.company.site_icons import (
    APPLE_TOUCH_ICON_CONTENT_RATIO,
    APPLE_TOUCH_ICON_SIZE,
    ICO_FRAME_SIZES,
    SITE_ICON_32_SIZE,
    SiteIconVariant,
)

#: The brand blue (``#2563eb``) the tab monogram shares with the primary UI.
MONOGRAM_BACKGROUND_RGB: tuple[int, int, int] = (37, 99, 235)

#: The initial's colour, the same white the logo shapes use for contrast.
MONOGRAM_FOREGROUND_RGB: tuple[int, int, int] = (255, 255, 255)

#: The mask and text are drawn at this multiple and downsampled, keeping the
#: circle smooth at 16 px instead of visibly stepped.
MONOGRAM_SUPERSAMPLE = 4

#: How much of the frame the initial occupies, before the font's own metrics.
MONOGRAM_TEXT_RATIO = 0.58


class MonogramUnavailableError(Exception):
    """Raised when FreeType or the font loader cannot draw the initial.

    The caller translates this into the static fallback; it never renders a
    broken or empty icon.
    """


def render_monogram(variant: SiteIconVariant) -> bytes:
    """Render one monogram variant for the configured ``COMPANY_NAME``.

    Args:
        variant: ``32`` for the PNG, ``ico`` for the multi-size ICO and
            ``apple`` for the 180 opaque Apple Touch icon.

    Returns:
        The encoded bytes of the requested variant.

    Raises:
        MonogramUnavailableError: If FreeType is unavailable or any other
            renderer failure prevents drawing the initial. The caller serves
            the static fallback instead of answering a 500.
    """
    initial = company_initial(settings.COMPANY_NAME)
    try:
        if variant == "32":
            return _encode_png(_frame(initial, SITE_ICON_32_SIZE, opaque=False))
        if variant == "apple":
            return _encode_png(_frame(initial, APPLE_TOUCH_ICON_SIZE, opaque=True))
        frames = {size: _frame(initial, size, opaque=False) for size in ICO_FRAME_SIZES}
        return _encode_ico(frames)
    except MonogramUnavailableError:
        raise
    except Exception as exc:
        # The renderer's failure is still one failure from the caller's point
        # of view: the stable route serves the static fallback, never a 500.
        raise MonogramUnavailableError(
            "The Site icon monogram could not be rendered."
        ) from exc


def _frame(initial: str, size: int, *, opaque: bool) -> Image.Image:
    """Draw one monogram frame at ``size`` and downsample it.

    A transparent frame paints the circle over nothing; the Apple Touch frame
    paints the 80% disc over opaque white. Both carry the same white initial
    and the same ``#2563eb`` circle, so the tab and the home screen keep one
    fallback identity.
    """
    large = size * MONOGRAM_SUPERSAMPLE
    if opaque:
        canvas = Image.new(
            "RGBA",
            (large, large),
            (*MONOGRAM_FOREGROUND_RGB, 255),
        )
        inset = round(large * (1 - APPLE_TOUCH_ICON_CONTENT_RATIO) / 2)
    else:
        canvas = Image.new("RGBA", (large, large), (0, 0, 0, 0))
        inset = 0

    mask = Image.new("L", (large, large), 0)
    ImageDraw.Draw(mask).ellipse(
        (inset, inset, large - inset - 1, large - inset - 1),
        fill=255,
    )
    disc = Image.new("RGBA", (large, large), (*MONOGRAM_BACKGROUND_RGB, 255))
    canvas.paste(disc, (0, 0), mask)

    font = _load_font(round(large * MONOGRAM_TEXT_RATIO))
    ImageDraw.Draw(canvas).text(
        (large / 2, large / 2),
        initial,
        font=font,
        fill=(*MONOGRAM_FOREGROUND_RGB, 255),
        anchor="mm",
    )

    resized = canvas.resize((size, size), Image.Resampling.LANCZOS)
    return resized.convert("RGB") if opaque else resized


def _load_font(size: int) -> ImageFont.FreeTypeFont:
    """Return the default FreeType font at ``size``.

    ``ImageFont.load_default(size=...)`` is the only font the monogram owns:
    no external font file or OS font discovery is added. Pillow returns a
    bitmap font when FreeType is unavailable, which cannot be scaled or
    anchored reliably, so that case is translated into the typed error.

    Raises:
        MonogramUnavailableError: If the default font is not a FreeType font
            or the loader raises.
    """
    try:
        font = ImageFont.load_default(size=size)
    except (ImportError, OSError) as exc:
        raise MonogramUnavailableError(
            "FreeType is not available for the Site icon monogram."
        ) from exc
    if not isinstance(font, ImageFont.FreeTypeFont):
        raise MonogramUnavailableError(
            "FreeType is not available for the Site icon monogram."
        )
    return font


def _encode_png(image: Image.Image) -> bytes:
    """Encode one monogram frame as a metadata-free PNG."""
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


def _encode_ico(frames: dict[int, Image.Image]) -> bytes:
    """Encode the already-masked frames as one multi-size ICO.

    Pillow reuses an ``append_images`` entry whose size matches a requested
    frame exactly, so every frame keeps its own mask instead of being
    resampled from the largest one - the same contract as the stored logo ICO.
    """
    sizes = sorted(frames)
    buffer = io.BytesIO()
    frames[sizes[-1]].save(
        buffer,
        format="ICO",
        sizes=[(size, size) for size in sizes],
        append_images=[frames[size] for size in sizes[:-1]],
    )
    return buffer.getvalue()
