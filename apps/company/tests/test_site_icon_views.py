"""HTTP contract of the versioned Site icon route (ADR 0022, ticket 02).

The route is public and versioned. It serves only the stored 32 PNG, ICO and
Apple Touch variants of the requested version: an unknown variant, a missing
version, a legacy row without the derived names and a missing file all answer
the same uncacheable 404, never a monogram, a static fallback or the master.

The cache is bounded by the version's remaining retention and the ETag is the
representation state plus the full SHA-256 of the exact bytes. A 304 is only
possible while the client holds that same representation.
"""

from __future__ import annotations

import hashlib
import re
from datetime import timedelta
from io import BytesIO
from typing import cast
from unittest.mock import patch

import pytest
from django.core.files.base import ContentFile
from django.core.files.storage import default_storage
from django.http import HttpResponseBase
from django.test import Client
from django.urls import reverse
from django.utils import timezone
from PIL import Image

from apps.accounts.models import User
from apps.accounts.tests.factories import AdminFactory
from apps.company.models import CompanyLogoVersion
from apps.company.services import remove_company_logo, set_company_logo
from apps.company.site_icons import (
    SITE_ICON_STATE_FALLBACK,
    SITE_ICON_STATE_LOGO,
    SITE_ICON_STATE_MONOGRAM,
    site_icon_etag,
)
from apps.company.tests.images import logo_upload, stored_bytes
from apps.company.tests.support import administrator, stored_logo
from tests.sessions import signed_in_as

pytestmark = pytest.mark.django_db

_ETAG_PATTERN = re.compile(r'^"logo-[0-9a-f]{64}"$')


def _stored_version() -> CompanyLogoVersion:
    """Store one valid logo and return its version row."""
    logo = stored_logo()
    return CompanyLogoVersion.objects.get(version=logo.version)


def _url(variant: str = "32", version: int = 1) -> str:
    """Return the versioned Site icon URL."""
    return reverse("company:site_icon", args=[version, variant])


def _max_age(response: HttpResponseBase) -> int:
    """Return the integer ``max-age`` of a cacheable response."""
    header = response["Cache-Control"]
    assert header.startswith("public, max-age=")
    return int(header.split("max-age=", 1)[1].split(",", 1)[0])


class TestVersionedSiteIcon:
    """The three stored variants and their cache policy."""

    def test_when_32_variant_is_requested_should_serve_the_png(self) -> None:
        _stored_version()

        response = Client().get(_url("32"))

        assert response.status_code == 200
        assert response["Content-Type"] == "image/png"
        assert response["X-Content-Type-Options"] == "nosniff"
        image = Image.open(BytesIO(response.content))
        assert image.format == "PNG"
        assert image.size == (32, 32)

    def test_when_ico_variant_is_requested_should_serve_three_frames(self) -> None:
        _stored_version()

        response = Client().get(_url("ico"))

        assert response.status_code == 200
        assert response["Content-Type"] == "image/x-icon"
        image = Image.open(BytesIO(response.content))
        assert image.format == "ICO"
        assert image.info["sizes"] == {(16, 16), (32, 32), (48, 48)}

    def test_when_apple_variant_is_requested_should_serve_180_opaque(self) -> None:
        _stored_version()

        response = Client().get(_url("apple"))

        assert response.status_code == 200
        assert response["Content-Type"] == "image/png"
        image = Image.open(BytesIO(response.content))
        assert image.size == (180, 180)
        assert image.mode == "RGB"

    def test_when_version_is_fresh_should_cache_for_one_year(self) -> None:
        _stored_version()

        response = Client().get(_url())

        assert _max_age(response) == 365 * 24 * 60 * 60
        assert response["Cache-Control"].endswith(", immutable")

    def test_when_version_is_394_days_old_should_advertise_what_remains(
        self,
    ) -> None:
        version = _stored_version()
        CompanyLogoVersion.objects.filter(pk=version.pk).update(
            created_at=timezone.now() - timedelta(days=394)
        )

        response = Client().get(_url())

        assert response.status_code == 200
        assert 0 < _max_age(response) <= 24 * 60 * 60 - 60
        assert response["Cache-Control"].endswith(", immutable")

    def test_when_version_is_395_days_old_should_answer_no_store(self) -> None:
        version = _stored_version()
        CompanyLogoVersion.objects.filter(pk=version.pk).update(
            created_at=timezone.now() - timedelta(days=395)
        )

        response = Client().get(_url())

        assert response.status_code == 200
        assert response["Cache-Control"] == "no-store"

    def test_when_version_does_not_exist_should_answer_no_store_404(self) -> None:
        response = Client().get(_url(version=999))

        assert response.status_code == 404
        assert response["Cache-Control"] == "no-store"

    def test_when_the_stored_file_is_missing_should_answer_no_store_404(
        self,
    ) -> None:
        version = _stored_version()
        default_storage.delete(version.site_icon_32_name)

        response = Client().get(_url())

        assert response.status_code == 404
        assert response["Cache-Control"] == "no-store"

    def test_when_storage_read_fails_should_answer_no_store_404(self) -> None:
        _stored_version()

        with patch(
            "apps.company.views.default_storage.open",
            side_effect=OSError("storage is unavailable"),
        ):
            response = Client().get(_url())

        assert response.status_code == 404
        assert response["Cache-Control"] == "no-store"

    @pytest.mark.parametrize("variant", ["master", "192", "display", "apple-touch"])
    def test_when_variant_is_outside_the_vocabulary_should_answer_404(
        self, variant: str
    ) -> None:
        _stored_version()

        response = Client().get(reverse("company:site_icon", args=[1, variant]))

        assert response.status_code == 404
        assert response["Cache-Control"] == "no-store"

    def test_when_logo_predates_site_icons_should_answer_no_store_404(self) -> None:
        version = _stored_version()
        CompanyLogoVersion.objects.filter(pk=version.pk).update(
            site_icon_32_name="",
            site_icon_ico_name="",
            apple_touch_icon_name="",
        )

        response = Client().get(_url())

        assert response.status_code == 404
        assert response["Cache-Control"] == "no-store"

    def test_when_logo_is_removed_should_still_serve_the_retained_version(
        self,
    ) -> None:
        _stored_version()
        remove_company_logo(actor=administrator())

        response = Client().get(_url())

        assert response.status_code == 200
        assert Image.open(BytesIO(response.content)).size == (32, 32)

    def test_when_logo_is_replaced_should_keep_the_previous_version_url(
        self,
    ) -> None:
        admin = administrator()
        first = set_company_logo(actor=admin, image=logo_upload(size=1024))
        first_version = CompanyLogoVersion.objects.get(version=first.version)
        first_bytes = stored_bytes(first_version.site_icon_32_name)
        second = set_company_logo(actor=admin, image=logo_upload(size=512))
        second_version = CompanyLogoVersion.objects.get(version=second.version)

        old = Client().get(_url(version=1))
        new = Client().get(_url(version=2))

        assert old.status_code == 200
        assert old.content == first_bytes
        assert new.status_code == 200
        assert new.content == stored_bytes(second_version.site_icon_32_name)

    def test_when_superuser_requests_the_asset_should_receive_it(self) -> None:
        """The public brand asset is exempt from the superuser boundary."""
        _stored_version()
        superuser = cast(User, AdminFactory())

        response = signed_in_as(superuser).get(_url())

        assert response.status_code == 200
        assert response["Content-Type"] == "image/png"


class TestSiteIconETag:
    """The ETag is the state plus the full SHA-256 of the exact bytes."""

    def test_when_served_should_expose_the_full_content_etag(self) -> None:
        version = _stored_version()

        response = Client().get(_url())

        expected = site_icon_etag(
            SITE_ICON_STATE_LOGO,
            stored_bytes(version.site_icon_32_name),
        )
        assert response["ETag"] == expected
        assert _ETAG_PATTERN.match(response["ETag"])

    def test_when_the_client_holds_the_same_representation_should_answer_304(
        self,
    ) -> None:
        _stored_version()
        first = Client().get(_url())

        response = Client().get(_url(), HTTP_IF_NONE_MATCH=first["ETag"])

        assert response.status_code == 304
        assert response.content == b""
        assert response["ETag"] == first["ETag"]
        assert response["Cache-Control"] == first["Cache-Control"]

    def test_when_the_client_sends_a_weak_tag_should_match(self) -> None:
        _stored_version()
        first = Client().get(_url())

        response = Client().get(_url(), HTTP_IF_NONE_MATCH=f"W/{first['ETag']}")

        assert response.status_code == 304

    def test_when_the_bytes_change_should_not_answer_304(self) -> None:
        version = _stored_version()
        first = Client().get(_url())
        default_storage.delete(version.site_icon_32_name)
        default_storage.save(
            version.site_icon_32_name,
            ContentFile(b"a different representation"),
        )

        response = Client().get(_url(), HTTP_IF_NONE_MATCH=first["ETag"])

        assert response.status_code == 200
        assert response["ETag"] != first["ETag"]

    def test_when_state_changes_should_change_the_etag_for_the_same_bytes(
        self,
    ) -> None:
        content = b"same bytes"
        digest = hashlib.sha256(content).hexdigest()

        tags = {
            site_icon_etag(state, content)
            for state in (
                SITE_ICON_STATE_LOGO,
                SITE_ICON_STATE_MONOGRAM,
                SITE_ICON_STATE_FALLBACK,
            )
        }

        assert tags == {
            f'"logo-{digest}"',
            f'"monogram-{digest}"',
            f'"fallback-{digest}"',
        }
