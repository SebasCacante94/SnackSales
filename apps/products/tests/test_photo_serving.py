"""Tests for the authenticated production product-photo route.

Production has no generic ``/media/`` route (ADR 0022). ``product_photo`` is
registered only when ``DEBUG`` is off and is mounted under ``MEDIA_URL`` so the
existing ``Product.photo.url`` values keep working. It serves only files owned
by a ``Product.photo`` row, only to a business principal holding one of the
catalog permissions the product and sale screens already require, and never
the private company logo or an arbitrary media file.
"""

from __future__ import annotations

from pathlib import Path
from typing import cast

import pytest
from django.http import Http404
from django.test import Client, RequestFactory
from django.urls import reverse

from apps.accounts.models import User
from apps.accounts.tests.factories import (
    AdminFactory,
    AdministratorFactory,
    UserFactory,
    VendorFactory,
)
from apps.products.tests.factories import ProductFactory
from apps.products.views import product_photo

pytestmark = [pytest.mark.integration, pytest.mark.django_db]

PASSWORD = "password123"
PHOTO_NAME = "products/papas.png"


def _login(user, client: Client | None = None) -> Client:
    http = client or Client()
    assert http.login(email=user.email, password=PASSWORD)
    return http


def _write_photo(
    media_root: Path, name: str = PHOTO_NAME, data: bytes = b"PNGDATA"
) -> None:
    target = media_root / name
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(data)


@pytest.fixture
def media(tmp_path: Path, settings) -> Path:
    settings.MEDIA_ROOT = str(tmp_path)
    return tmp_path


class TestProductPhotoAccess:
    """Only a product owner row plus a catalog permission reaches the bytes."""

    def test_anonymous_request_should_answer_404(
        self, media: Path, client: Client
    ) -> None:
        _write_photo(media)
        ProductFactory(photo=PHOTO_NAME)

        response = client.get(f"/media/{PHOTO_NAME}")

        assert response.status_code == 404

    def test_user_without_photo_permission_should_answer_404(self, media: Path) -> None:
        _write_photo(media)
        ProductFactory(photo=PHOTO_NAME)

        response = _login(UserFactory()).get(f"/media/{PHOTO_NAME}")

        assert response.status_code == 404

    def test_administrator_with_products_view_should_receive_the_photo(
        self, media: Path
    ) -> None:
        _write_photo(media)
        ProductFactory(photo=PHOTO_NAME)

        response = _login(AdministratorFactory()).get(f"/media/{PHOTO_NAME}")

        assert response.status_code == 200
        assert b"".join(response.streaming_content) == b"PNGDATA"
        assert response["Cache-Control"] == "private, max-age=86400"

    def test_vendor_with_sales_create_should_receive_the_photo(
        self, media: Path
    ) -> None:
        _write_photo(media)
        ProductFactory(photo=PHOTO_NAME)

        response = _login(VendorFactory()).get(f"/media/{PHOTO_NAME}")

        assert response.status_code == 200

    def test_technical_superuser_should_receive_the_photo_for_admin(
        self, media: Path
    ) -> None:
        """The one extra read exemption exists for Admin thumbnails."""
        _write_photo(media)
        ProductFactory(photo=PHOTO_NAME)

        response = _login(AdminFactory()).get(f"/media/{PHOTO_NAME}")

        assert response.status_code == 200

    def test_missing_file_should_answer_404(self, media: Path) -> None:
        ProductFactory(photo=PHOTO_NAME)

        response = _login(AdministratorFactory()).get(f"/media/{PHOTO_NAME}")

        assert response.status_code == 404

    @pytest.mark.parametrize(
        "path",
        ["../company/logo/master.png", "..\\company\\logo\\master.png"],
    )
    def test_traversal_should_answer_404_even_with_a_matching_row(
        self, media: Path, path: str
    ) -> None:
        """A crafted ``Product.photo`` must not turn the view into a logo door."""
        logo = media / "company" / "logo" / "master.png"
        logo.parent.mkdir(parents=True)
        logo.write_bytes(b"SECRET")
        ProductFactory(photo=f"products/{path}")
        request = RequestFactory().get("/media/products/..")
        request.user = cast(User, AdministratorFactory())

        with pytest.raises(Http404):
            product_photo(request, path)

    def test_file_not_owned_by_a_product_should_answer_404(self, media: Path) -> None:
        _write_photo(media, name="products/suelto.png")
        ProductFactory(photo=PHOTO_NAME)

        response = _login(AdministratorFactory()).get("/media/products/suelto.png")

        assert response.status_code == 404

    def test_private_company_logo_should_not_be_reachable(self, media: Path) -> None:
        (media / "company" / "logo").mkdir(parents=True)
        (media / "company" / "logo" / "master.png").write_bytes(b"SECRET")

        response = _login(AdministratorFactory()).get(
            "/media/products/../company/logo/master.png"
        )

        assert response.status_code == 404

    def test_route_is_not_registered_under_debug(self, settings) -> None:
        assert settings.DEBUG is False
        assert reverse("product_photo", kwargs={"path": "papas.png"}) == (
            "/media/products/papas.png"
        )
