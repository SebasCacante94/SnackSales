"""HTTP contract of the public and protected company logo views (ADR 0019).

The public route is versioned, anonymous and cacheable only while the version
is inside its 395-day retention; the master requires ``company.manage_logo``
and is never cached. The technical superuser is exempt from the public route
(the anonymous login page needs it) but not from the master (ADR 0014).
"""

from __future__ import annotations

from datetime import timedelta
from io import BytesIO
from typing import cast
from unittest.mock import patch

import pytest
from django.core.files.storage import default_storage
from django.http import FileResponse, HttpResponseBase
from django.test import Client, override_settings
from django.urls import reverse
from django.utils import timezone
from PIL import Image

from apps.accounts.models import User
from apps.accounts.tests.factories import AdminFactory
from apps.company.identity import company_identity
from apps.company.models import CompanyLogoVersion
from apps.company.services import set_company_logo
from apps.company.tests.images import logo_upload
from apps.company.tests.support import administrator, vendor
from tests.sessions import signed_in_as

pytestmark = pytest.mark.django_db


def _stored_logo() -> CompanyLogoVersion:
    """Store one valid logo and return its version row."""
    set_company_logo(actor=administrator(), image=logo_upload(size=1024))
    return CompanyLogoVersion.objects.get(version=1)


def _body(response: HttpResponseBase) -> bytes:
    """Read a streaming response body."""
    assert isinstance(response, FileResponse)
    return b"".join(response.streaming_content)


def _display_url(version: int = 1) -> str:
    """Return the public display URL of ``version``."""
    return reverse("company:logo", args=[version, "display"])


def _small_url(version: int = 1) -> str:
    """Return the public small URL of ``version``."""
    return reverse("company:logo", args=[version, "small"])


def _max_age(response: HttpResponseBase) -> int:
    """Return the integer ``max-age`` of a cacheable response."""
    header = response["Cache-Control"]
    assert header.startswith("public, max-age=")
    return int(header.split("max-age=", 1)[1].split(",", 1)[0])


class TestPublicLogo:
    """Anonymous, versioned display/small with retention-bounded caching."""

    def test_when_version_is_fresh_should_serve_and_cache_for_one_year(
        self,
    ) -> None:
        _stored_logo()

        response = Client().get(_display_url())

        assert response.status_code == 200
        assert response["Content-Type"] == "image/png"
        assert response["X-Content-Type-Options"] == "nosniff"
        assert _max_age(response) == 365 * 24 * 60 * 60
        assert response["Cache-Control"].endswith(", immutable")
        image = Image.open(BytesIO(_body(response)))
        assert image.size == (512, 512)

    def test_when_small_variant_should_serve_the_128_square(self) -> None:
        _stored_logo()

        response = Client().get(_small_url())

        assert response.status_code == 200
        assert Image.open(BytesIO(_body(response))).size == (128, 128)

    def test_when_version_is_394_days_old_should_advertise_only_what_remains(
        self,
    ) -> None:
        version = _stored_logo()
        CompanyLogoVersion.objects.filter(pk=version.pk).update(
            created_at=timezone.now() - timedelta(days=394)
        )

        response = Client().get(_display_url())

        assert response.status_code == 200
        assert 0 < _max_age(response) <= 24 * 60 * 60 - 60
        assert response["Cache-Control"].endswith(", immutable")

    def test_when_version_is_395_days_old_should_answer_no_store(self) -> None:
        version = _stored_logo()
        CompanyLogoVersion.objects.filter(pk=version.pk).update(
            created_at=timezone.now() - timedelta(days=395)
        )

        response = Client().get(_display_url())

        assert response.status_code == 200
        assert response["Cache-Control"] == "no-store"

    def test_when_version_does_not_exist_should_answer_no_store_404(self) -> None:
        response = Client().get(_display_url(version=999))

        assert response.status_code == 404
        assert response["Cache-Control"] == "no-store"

    def test_when_the_stored_file_is_missing_should_answer_no_store_404(
        self,
    ) -> None:
        version = _stored_logo()
        default_storage.delete(version.display_name)

        response = Client().get(_display_url())

        assert response.status_code == 404
        assert response["Cache-Control"] == "no-store"

    def test_when_storage_read_fails_should_answer_no_store_404(self) -> None:
        _stored_logo()

        with patch(
            "apps.company.views.default_storage.open",
            side_effect=OSError("storage is unavailable"),
        ):
            response = Client().get(_display_url())

        assert response.status_code == 404
        assert response["Cache-Control"] == "no-store"

    def test_when_variant_is_not_display_or_small_should_answer_404(self) -> None:
        _stored_logo()

        response = Client().get(reverse("company:logo", args=[1, "master"]))

        assert response.status_code == 404
        assert response["Cache-Control"] == "no-store"

    def test_when_no_logo_exists_should_answer_no_store_404(self) -> None:
        response = Client().get(_display_url(version=0))

        assert response.status_code == 404
        assert response["Cache-Control"] == "no-store"


class TestMasterLogo:
    """The protected editor asset: session, codename and no shared cache."""

    def test_when_administrator_should_serve_private_no_store(self) -> None:
        _stored_logo()
        http = signed_in_as(administrator())

        response = http.get(reverse("company:logo_master"))

        assert response.status_code == 200
        assert response["Cache-Control"] == "private, no-store"
        assert response["X-Content-Type-Options"] == "nosniff"
        assert Image.open(BytesIO(_body(response))).size == (1024, 1024)

    def test_when_actor_is_a_vendor_should_forbid(self) -> None:
        _stored_logo()
        vendor_actor = vendor()

        response = signed_in_as(vendor_actor).get(reverse("company:logo_master"))

        assert response.status_code == 403

    def test_when_anonymous_should_redirect_to_login(self) -> None:
        _stored_logo()

        response = Client().get(reverse("company:logo_master"))

        assert response.status_code == 302
        assert "login" in response["Location"]

    def test_when_no_logo_exists_should_answer_no_store_404(self) -> None:
        response = signed_in_as(administrator()).get(reverse("company:logo_master"))

        assert response.status_code == 404
        assert response["Cache-Control"] == "no-store"


class TestSuperuserBoundary:
    """The public asset is exempt; the master route is not (ADR 0014)."""

    def test_when_superuser_requests_public_logo_should_receive_it(self) -> None:
        _stored_logo()
        superuser = cast(User, AdminFactory())
        http = signed_in_as(superuser)

        response = http.get(_display_url())

        assert response.status_code == 200
        assert response["Content-Type"] == "image/png"

    def test_when_superuser_requests_master_should_be_denied(self) -> None:
        _stored_logo()
        superuser = cast(User, AdminFactory())
        http = signed_in_as(superuser)

        response = http.get(reverse("company:logo_master"))

        assert response.status_code == 302
        assert response["Location"] == reverse("admin:index")


class TestIdentityUrls:
    """The identity's URLs are exactly the public versioned routes."""

    def test_when_logo_exists_should_render_the_small_url_on_login(self) -> None:
        _stored_logo()

        with override_settings(COMPANY_NAME="Snacho's"):
            html = Client().get(reverse("accounts:login")).content.decode()

        assert _small_url() in html

    def test_when_logo_exists_should_expose_display_and_small_urls(self) -> None:
        _stored_logo()

        identity = company_identity()

        assert identity.logo_url == _display_url()
        assert identity.logo_small_url == _small_url()
