"""Stable Site icon route, monogram and static fallbacks (ADR 0022, ticket 03).

The stable public route serves the representation current at request time:
the stored Site icon of the current logo, the company monogram while there is
no complete Site icon set, or the committed static asset when the database,
the logo storage or the monogram renderer fails. ``/favicon.ico`` is the same
route for the ICO variant, never a redirect.

The route is public. It never reads the master, never borrows the logo
storage for the static fallback, and uses ``no-cache`` plus a full-SHA-256
state ETag for the logo and the monogram; an error fallback is ``no-store``.
"""

from __future__ import annotations

import re
from io import BytesIO
from typing import cast
from unittest.mock import patch

import pytest
from django.core.files.base import ContentFile
from django.core.files.storage import default_storage
from django.db import DatabaseError
from django.http import HttpResponseBase
from django.test import Client
from django.urls import reverse
from PIL import Image

from apps.accounts.models import User
from apps.accounts.tests.factories import AdminFactory
from apps.company.models import COMPANY_LOGO_ID, CompanyLogo
from apps.company.monogram import MonogramUnavailableError
from apps.company.services import remove_company_logo, set_company_logo
from apps.company.site_icon_assets import read_static_site_icon
from apps.company.site_icons import (
    SITE_ICON_CONTENT_TYPES,
    SITE_ICON_CURRENT_NAME_FIELD_BY_VARIANT,
    SITE_ICON_FALLBACK_STATIC_NAMES,
    SITE_ICON_STATE_FALLBACK,
    SITE_ICON_STATE_LOGO,
    SITE_ICON_VARIANTS,
    SiteIconVariant,
    site_icon_etag,
)
from apps.company.tests.images import (
    ico_frame,
    logo_bytes,
    logo_upload,
    static_asset_bytes,
    stored_bytes,
)
from apps.company.tests.support import administrator, stored_logo
from tests.sessions import signed_in_as

pytestmark = pytest.mark.django_db

_ETAG_PATTERN = re.compile(r'^"(?:logo|monogram|fallback)-[0-9a-f]{64}"$')


def _stable_url(variant: SiteIconVariant = "32") -> str:
    """Return the stable Site icon URL of one variant."""
    return reverse("company:site_icon_current", args=[variant])


def _favicon_url() -> str:
    """Return the stable ``/favicon.ico`` URL."""
    return reverse("company:favicon_ico")


def _stored_variant(logo: CompanyLogo, variant: SiteIconVariant) -> bytes:
    """Read the stored Site icon a saved logo carries for ``variant``."""
    field = getattr(logo, SITE_ICON_CURRENT_NAME_FIELD_BY_VARIANT[variant])
    return stored_bytes(cast(str, field.name))


def _static_fallback(variant: SiteIconVariant) -> bytes:
    """Read the committed static fallback of ``variant``."""
    return static_asset_bytes(SITE_ICON_FALLBACK_STATIC_NAMES[variant])


def _assert_monogram(response: HttpResponseBase, variant: SiteIconVariant) -> None:
    """Assert the response carries the generated monogram of ``variant``."""
    image = Image.open(BytesIO(response.content))
    if variant == "32":
        assert image.format == "PNG"
        assert image.size == (32, 32)
    elif variant == "ico":
        assert image.format == "ICO"
        assert image.info["sizes"] == {(16, 16), (32, 32), (48, 48)}
    else:
        assert image.format == "PNG"
        assert image.size == (180, 180)
        assert image.mode == "RGB"
    assert response["ETag"].startswith('"monogram-')


class TestStableSiteIcon:
    """The current logo wins; without a complete set the monogram answers."""

    @pytest.mark.parametrize("variant", SITE_ICON_VARIANTS)
    def test_when_logo_exists_should_serve_the_stored_variant(
        self, variant: SiteIconVariant
    ) -> None:
        logo = stored_logo()

        response = Client().get(_stable_url(variant))

        assert response.status_code == 200
        assert response.content == _stored_variant(logo, variant)
        assert response["Content-Type"] == SITE_ICON_CONTENT_TYPES[variant]
        assert response["Cache-Control"] == "no-cache"
        assert response["X-Content-Type-Options"] == "nosniff"
        assert response["ETag"] == site_icon_etag(
            SITE_ICON_STATE_LOGO,
            _stored_variant(logo, variant),
        )

    def test_when_logo_is_replaced_should_serve_the_current_version(self) -> None:
        first = stored_logo()
        first_bytes = _stored_variant(first, "32")
        admin = administrator()
        second = set_company_logo(
            actor=admin,
            image=logo_upload(size=512, color=(120, 30, 200, 255)),
        )

        response = Client().get(_stable_url())

        assert response.status_code == 200
        assert response.content == _stored_variant(second, "32")
        assert response.content != first_bytes

    def test_when_no_logo_should_serve_the_monogram(self) -> None:
        response = Client().get(_stable_url())

        assert response.status_code == 200
        assert response["Cache-Control"] == "no-cache"
        _assert_monogram(response, "32")

    def test_when_no_logo_should_serve_the_monogram_for_every_variant(self) -> None:
        for variant in SITE_ICON_VARIANTS:
            response = Client().get(_stable_url(variant))

            assert response.status_code == 200
            assert response["Content-Type"] == SITE_ICON_CONTENT_TYPES[variant]
            _assert_monogram(response, variant)

    def test_when_singleton_row_is_missing_should_serve_the_monogram(self) -> None:
        CompanyLogo.objects.filter(pk=COMPANY_LOGO_ID).delete()

        response = Client().get(_stable_url())

        assert response.status_code == 200
        _assert_monogram(response, "32")

    def test_when_logo_predates_site_icons_should_serve_the_monogram(self) -> None:
        """A legacy logo keeps the tab alive until the backfill (ticket 04)."""
        stored_logo()
        CompanyLogo.objects.filter(pk=COMPANY_LOGO_ID).update(
            site_icon_32="",
            site_icon_ico="",
            apple_touch_icon="",
        )

        response = Client().get(_stable_url())

        assert response.status_code == 200
        _assert_monogram(response, "32")

    def test_when_logo_is_removed_should_serve_the_monogram(self) -> None:
        stored_logo()
        remove_company_logo(actor=administrator())

        response = Client().get(_stable_url())

        assert response.status_code == 200
        _assert_monogram(response, "32")

    def test_when_served_should_never_serve_the_master(self) -> None:
        logo = stored_logo()

        response = Client().get(_stable_url())

        assert response.content != stored_bytes(logo.master.name)

    @pytest.mark.parametrize("variant", ["master", "192", "display", "apple-touch"])
    def test_when_variant_is_outside_the_vocabulary_should_answer_404(
        self, variant: str
    ) -> None:
        stored_logo()

        response = Client().get(reverse("company:site_icon_current", args=[variant]))

        assert response.status_code == 404
        assert response["Cache-Control"] == "no-store"

    def test_when_superuser_requests_should_receive_the_asset(self) -> None:
        """The stable route is a public brand asset (ADR 0014, ADR 0022)."""
        stored_logo()
        superuser = cast(User, AdminFactory())

        response = signed_in_as(superuser).get(_stable_url())

        assert response.status_code == 200
        assert response["Content-Type"] == "image/png"


class TestStableSiteIconFailure:
    """A database, storage or renderer failure degrades to the static asset."""

    def test_when_database_is_unavailable_should_serve_the_static_fallback(
        self,
    ) -> None:
        with patch(
            "apps.company.site_icon_serving._current_logo_row",
            side_effect=DatabaseError("database is unavailable"),
        ):
            response = Client().get(_stable_url())

        assert response.status_code == 200
        assert response.content == _static_fallback("32")
        assert response["Cache-Control"] == "no-store"
        assert response["ETag"] == site_icon_etag(
            SITE_ICON_STATE_FALLBACK,
            _static_fallback("32"),
        )

    def test_when_the_stored_file_is_missing_should_serve_the_static_fallback(
        self,
    ) -> None:
        logo = stored_logo()
        default_storage.delete(logo.site_icon_32.name)

        response = Client().get(_stable_url())

        assert response.status_code == 200
        assert response.content == _static_fallback("32")
        assert response["Cache-Control"] == "no-store"

    def test_when_storage_read_fails_should_serve_the_static_fallback(self) -> None:
        stored_logo()

        with patch(
            "apps.company.site_icon_serving.default_storage.open",
            side_effect=OSError("storage is unavailable"),
        ):
            response = Client().get(_stable_url())

        assert response.status_code == 200
        assert response.content == _static_fallback("32")
        assert response["Cache-Control"] == "no-store"

    def test_when_monogram_generation_fails_should_serve_the_static_fallback(
        self,
    ) -> None:
        with patch(
            "apps.company.site_icon_serving.render_monogram",
            side_effect=MonogramUnavailableError("FreeType is unavailable"),
        ):
            response = Client().get(_stable_url())

        assert response.status_code == 200
        assert response.content == _static_fallback("32")
        assert response["Cache-Control"] == "no-store"

    def test_when_the_static_fallback_is_missing_should_answer_404_no_store(
        self,
    ) -> None:
        with (
            patch(
                "apps.company.site_icon_serving.read_static_site_icon",
                return_value=None,
            ),
            patch(
                "apps.company.site_icon_serving.render_monogram",
                side_effect=MonogramUnavailableError("FreeType is unavailable"),
            ),
        ):
            response = Client().get(_stable_url())

        assert response.status_code == 404
        assert response["Cache-Control"] == "no-store"

    def test_when_the_failure_is_resolved_should_serve_the_logo_again(self) -> None:
        logo = stored_logo()

        with patch(
            "apps.company.site_icon_serving._current_logo_row",
            side_effect=DatabaseError("database is unavailable"),
        ):
            failed = Client().get(_stable_url())

        recovered = Client().get(_stable_url())

        assert failed["Cache-Control"] == "no-store"
        assert recovered.status_code == 200
        assert recovered.content == _stored_variant(logo, "32")
        assert recovered["Cache-Control"] == "no-cache"


class TestStableSiteIconETag:
    """The ETag is the representation state plus the full content SHA-256."""

    def test_when_logo_is_served_should_expose_the_full_content_etag(self) -> None:
        logo = stored_logo()

        response = Client().get(_stable_url())

        expected = site_icon_etag(
            SITE_ICON_STATE_LOGO,
            _stored_variant(logo, "32"),
        )
        assert response["ETag"] == expected
        assert _ETAG_PATTERN.match(response["ETag"])

    def test_when_the_client_holds_the_same_logo_should_answer_304(self) -> None:
        stored_logo()
        first = Client().get(_stable_url())

        response = Client().get(_stable_url(), HTTP_IF_NONE_MATCH=first["ETag"])

        assert response.status_code == 304
        assert response.content == b""
        assert response["ETag"] == first["ETag"]
        assert response["Cache-Control"] == "no-cache"

    def test_when_the_client_sends_a_weak_tag_should_match(self) -> None:
        stored_logo()
        first = Client().get(_stable_url())

        response = Client().get(
            _stable_url(),
            HTTP_IF_NONE_MATCH=f"W/{first['ETag']}",
        )

        assert response.status_code == 304

    def test_when_the_stored_bytes_change_should_not_answer_304(self) -> None:
        logo = stored_logo()
        first = Client().get(_stable_url())
        name = logo.site_icon_32.name
        default_storage.delete(name)
        default_storage.save(name, ContentFile(logo_bytes(size=32)))

        response = Client().get(_stable_url(), HTTP_IF_NONE_MATCH=first["ETag"])

        assert response.status_code == 200
        assert response["ETag"] != first["ETag"]
        assert _ETAG_PATTERN.match(response["ETag"])

    def test_when_the_representation_falls_back_should_not_answer_304(self) -> None:
        logo = stored_logo()
        first = Client().get(_stable_url())
        default_storage.delete(logo.site_icon_32.name)

        response = Client().get(_stable_url(), HTTP_IF_NONE_MATCH=first["ETag"])

        assert response.status_code == 200
        assert response["Cache-Control"] == "no-store"
        assert response["ETag"].startswith('"fallback-')
        assert response["ETag"] != first["ETag"]

    def test_when_the_monogram_is_current_should_answer_304_for_its_own_tag(
        self,
    ) -> None:
        first = Client().get(_stable_url())

        response = Client().get(_stable_url(), HTTP_IF_NONE_MATCH=first["ETag"])

        assert response.status_code == 304
        assert response["ETag"] == first["ETag"]
        assert response["ETag"].startswith('"monogram-')
        assert response["Cache-Control"] == "no-cache"

    def test_when_the_logo_becomes_a_monogram_should_not_answer_304(self) -> None:
        stored_logo()
        logo_response = Client().get(_stable_url())
        remove_company_logo(actor=administrator())

        response = Client().get(
            _stable_url(),
            HTTP_IF_NONE_MATCH=logo_response["ETag"],
        )

        assert response.status_code == 200
        assert response["ETag"].startswith('"monogram-')
        assert response["ETag"] != logo_response["ETag"]

    def test_when_the_error_fallback_is_served_should_never_answer_304(self) -> None:
        with patch(
            "apps.company.site_icon_serving._current_logo_row",
            side_effect=DatabaseError("database is unavailable"),
        ):
            first = Client().get(_stable_url())
            response = Client().get(_stable_url(), HTTP_IF_NONE_MATCH=first["ETag"])

        assert first["Cache-Control"] == "no-store"
        assert response.status_code == 200
        assert response.content == first.content
        assert response["Cache-Control"] == "no-store"
        assert response["ETag"] == first["ETag"]
        assert response["ETag"].startswith('"fallback-')
        assert (
            site_icon_etag(SITE_ICON_STATE_FALLBACK, response.content)
            == response["ETag"]
        )


class TestFaviconIco:
    """``/favicon.ico`` serves the current ICO directly, never a redirect."""

    def test_when_logo_exists_should_serve_the_current_ico(self) -> None:
        logo = stored_logo()

        response = Client().get(_favicon_url())

        assert response.status_code == 200
        assert "Location" not in response.headers
        assert response.content == _stored_variant(logo, "ico")
        assert response["Content-Type"] == "image/x-icon"
        assert response["Cache-Control"] == "no-cache"
        assert response["ETag"].startswith('"logo-')

    def test_when_no_logo_should_serve_the_monogram_ico(self) -> None:
        response = Client().get(_favicon_url())

        assert response.status_code == 200
        assert "Location" not in response.headers
        _assert_monogram(response, "ico")

    def test_when_database_is_unavailable_should_serve_the_static_ico(self) -> None:
        with patch(
            "apps.company.site_icon_serving._current_logo_row",
            side_effect=DatabaseError("database is unavailable"),
        ):
            response = Client().get(_favicon_url())

        assert response.status_code == 200
        assert response.content == _static_fallback("ico")
        assert response["Cache-Control"] == "no-store"

    def test_when_the_client_holds_the_current_ico_should_answer_304(self) -> None:
        stored_logo()
        first = Client().get(_favicon_url())

        response = Client().get(_favicon_url(), HTTP_IF_NONE_MATCH=first["ETag"])

        assert response.status_code == 304
        assert response["ETag"] == first["ETag"]
        assert response["Cache-Control"] == "no-cache"


class TestStaticFallbackAssets:
    """The committed assets keep the exact formats and sizes of every variant."""

    def test_when_32_fallback_is_read_should_be_a_32_png(self) -> None:
        image = Image.open(BytesIO(_static_fallback("32")))

        assert image.format == "PNG"
        assert image.size == (32, 32)
        assert image.mode == "RGBA"

    def test_when_ico_fallback_is_read_should_carry_three_frames(self) -> None:
        data = _static_fallback("ico")

        image = Image.open(BytesIO(data))

        assert image.format == "ICO"
        assert image.info["sizes"] == {(16, 16), (32, 32), (48, 48)}
        for size in (16, 32, 48):
            assert ico_frame(data, size).size == (size, size)

    def test_when_apple_fallback_is_read_should_be_180_opaque(self) -> None:
        image = Image.open(BytesIO(_static_fallback("apple")))

        assert image.format == "PNG"
        assert image.size == (180, 180)
        assert image.mode == "RGB"
        assert image.getpixel((0, 0)) == (255, 255, 255)

    def test_when_the_fallback_is_served_should_not_use_the_logo_storage(
        self,
    ) -> None:
        with (
            patch(
                "apps.company.site_icon_serving._current_logo_row",
                side_effect=DatabaseError("database is unavailable"),
            ),
            patch(
                "apps.company.site_icon_serving.default_storage.open",
                side_effect=OSError("logo storage is unavailable"),
            ),
        ):
            response = Client().get(_stable_url())

        assert response.status_code == 200
        assert response.content == _static_fallback("32")
        assert response["Cache-Control"] == "no-store"

    def test_when_static_storage_and_finders_miss_should_return_none(self) -> None:
        with (
            patch(
                "apps.company.site_icon_assets.staticfiles_storage.open",
                side_effect=OSError("static storage is unavailable"),
            ),
            patch("apps.company.site_icon_assets.finders.find", return_value=None),
        ):
            content = read_static_site_icon("32")

        assert content is None
