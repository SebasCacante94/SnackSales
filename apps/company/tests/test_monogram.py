"""Monogram rendering for the Site icon (ADR 0022, ticket 03).

The monogram is the no-logo representation of the Company identity: the
company initial in white over the blue circle, rendered on demand. It is a
favicon fallback, not a second logo, and it must not touch the database. The
static assets and the HTTP route that use it have their own suite in
``test_site_icon_stable.py``.
"""

from __future__ import annotations

from io import BytesIO
from typing import Any
from unittest.mock import patch

import pytest
from django.test import override_settings
from PIL import Image

from apps.company.monogram import (
    MONOGRAM_BACKGROUND_RGB,
    MONOGRAM_FOREGROUND_RGB,
    MonogramUnavailableError,
    render_monogram,
)
from apps.company.site_icons import ICO_FRAME_SIZES
from apps.company.tests.images import alpha_at, ico_frame

pytestmark = pytest.mark.django_db


def _image(data: bytes) -> Image.Image:
    """Open an encoded monogram and load its pixels."""
    image = Image.open(BytesIO(data))
    image.load()
    return image


def _colors(image: Image.Image) -> set[tuple[int, ...]]:
    """Return every exact colour present in ``image``."""
    colors = image.getcolors(maxcolors=1_000_000)
    assert colors is not None
    return {pixel for _, pixel in colors}


class TestMonogramVariants:
    """Each variant keeps its target format, size and palette."""

    def test_when_32_is_rendered_should_be_a_circular_transparent_png(self) -> None:
        image = _image(render_monogram("32"))

        assert image.format == "PNG"
        assert image.size == (32, 32)
        assert image.mode == "RGBA"
        assert alpha_at(image, (0, 0)) == 0
        assert (*MONOGRAM_BACKGROUND_RGB, 255) in _colors(image)
        assert (*MONOGRAM_FOREGROUND_RGB, 255) in _colors(image)

    def test_when_ico_is_rendered_should_carry_three_masked_frames(self) -> None:
        data = render_monogram("ico")

        ico = Image.open(BytesIO(data))
        assert ico.format == "ICO"
        assert ico.info["sizes"] == {(size, size) for size in ICO_FRAME_SIZES}
        for size in ICO_FRAME_SIZES:
            frame = ico_frame(data, size)
            assert frame.size == (size, size)
            assert alpha_at(frame, (0, 0)) == 0
            assert (*MONOGRAM_BACKGROUND_RGB, 255) in _colors(frame)

    def test_when_apple_is_rendered_should_be_180_opaque(self) -> None:
        image = _image(render_monogram("apple"))

        assert image.format == "PNG"
        assert image.size == (180, 180)
        assert image.mode == "RGB"
        assert image.getpixel((0, 0)) == MONOGRAM_FOREGROUND_RGB
        assert MONOGRAM_BACKGROUND_RGB in _colors(image)

    def test_when_same_name_is_rendered_twice_should_be_identical(self) -> None:
        with override_settings(COMPANY_NAME="Snacho's"):
            first = render_monogram("32")
            second = render_monogram("32")

        assert first == second

    def test_when_company_name_changes_should_change_the_monogram(self) -> None:
        with override_settings(COMPANY_NAME="Alfa"):
            first = render_monogram("32")
        with override_settings(COMPANY_NAME="Beta"):
            second = render_monogram("32")

        assert first != second


class TestMonogramDependencies:
    """The monogram reads configuration only; Pillow is its only renderer."""

    def test_when_rendered_should_not_query_the_database(
        self, django_assert_num_queries: Any
    ) -> None:
        with django_assert_num_queries(0):
            render_monogram("32")

    def test_when_freetype_is_unavailable_should_raise(self) -> None:
        with (
            patch(
                "apps.company.monogram.ImageFont.load_default",
                return_value=object(),
            ),
            pytest.raises(MonogramUnavailableError),
        ):
            render_monogram("32")

    def test_when_the_font_loader_raises_should_translate_the_error(self) -> None:
        with (
            patch(
                "apps.company.monogram.ImageFont.load_default",
                side_effect=ImportError("FreeType is unavailable"),
            ),
            pytest.raises(MonogramUnavailableError),
        ):
            render_monogram("32")

    def test_when_the_drawing_stack_fails_should_translate_the_error(self) -> None:
        with (
            patch(
                "apps.company.monogram._frame",
                side_effect=RuntimeError("Pillow could not draw the frame"),
            ),
            pytest.raises(MonogramUnavailableError),
        ):
            render_monogram("32")
