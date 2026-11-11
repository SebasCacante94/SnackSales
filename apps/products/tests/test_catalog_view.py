"""Tests for the Vendor Product catalog view (products:list).

A read-only, active-only catalog handed to any User who holds the
``products.view`` catalog permission. Vendors get a lightweight reference
list; price resolution for a Client remains exclusively a pricing+sales
concern (BR-006), so no price is rendered here.

UIX-034 (2026-11) turns each row into a compact media object: the Product
photo (or the shared inline SVG placeholder), then name, optional code and
optional description. The photo also belongs to the queryset's ``only``
projection, so rendering it costs no extra query per Product.
"""

from typing import cast

import pytest
from django.db import connection
from django.test import Client
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from apps.accounts.models import User
from apps.accounts.tests.factories import UserFactory, VendorFactory
from apps.products.tests.factories import ProductFactory
from apps.products.tests.http_auth import _login
from apps.products.tests.photo import make_photo
from tests.markup import page_body

PASSWORD = "password123"

pytestmark = pytest.mark.django_db


def _vendor_with_products_view() -> User:
    return cast(User, VendorFactory())


class TestProductCatalogView:
    def test_vendor_with_products_view_can_list_active_products(self) -> None:
        ProductFactory(name="Papas Originales")
        ProductFactory(name="Papas Inactivas", is_active=False)
        vendor = _vendor_with_products_view()

        http = Client()
        assert http.login(email=vendor.email, password=PASSWORD)

        response = http.get(reverse("products:list"))

        assert response.status_code == 200
        content = response.content.decode()
        assert "Papas Originales" in content
        assert "Papas Inactivas" not in content

    def test_vendor_without_products_view_is_forbidden(self) -> None:
        # A plain User, not a VendorFactory one: the base group grants
        # products.view, so the Vendor factory can no longer express "a user
        # who may not read the Products".
        vendor = UserFactory()

        http = Client()
        assert http.login(email=vendor.email, password=PASSWORD)

        response = http.get(reverse("products:list"))

        assert response.status_code == 403

    def test_anonymous_redirects_to_login(self) -> None:
        response = Client().get(reverse("products:list"))

        assert response.status_code == 302
        assert "login" in response["Location"]


class TestProductCatalogCard:
    """UIX-034: each Product is a compact media-object row."""

    def test_card_should_render_the_photo_as_a_thumbnail(self) -> None:
        product = ProductFactory(
            name="Papas Limón",
            photo=make_photo(name="limon"),
        )
        vendor = _vendor_with_products_view()

        content = _login(vendor).get(reverse("products:list")).content.decode()
        screen = page_body(content)

        assert f'src="{product.photo.url}"' in screen
        assert 'alt="Papas Limón"' in screen
        assert "w-16 h-16 shrink-0" in screen
        assert "object-cover" in screen

    def test_card_should_render_the_placeholder_when_photo_is_absent(self) -> None:
        ProductFactory(name="Papas Naturales", photo="")
        vendor = _vendor_with_products_view()

        content = _login(vendor).get(reverse("products:list")).content.decode()
        screen = page_body(content)

        assert "<img" not in screen
        assert 'class="h-16 w-16 text-gray-300"' in screen
        assert 'aria-hidden="true"' in screen

    def test_card_should_use_a_compact_media_object_layout(self) -> None:
        ProductFactory(
            name="Papas Limón",
            code="PS-001",
            description="Papas con mucho limón.",
        )
        vendor = _vendor_with_products_view()

        content = _login(vendor).get(reverse("products:list")).content.decode()
        screen = page_body(content)

        assert "flex items-center gap-4" in screen
        assert "flex-1 min-w-0" in screen
        assert "truncate" in screen
        assert "line-clamp-2" in screen
        assert "Código: PS-001" in screen
        assert "Papas con mucho limón." in screen

    def test_card_should_omit_the_code_line_when_the_product_has_no_code(self) -> None:
        ProductFactory(name="Papas Naturales", code="")
        vendor = _vendor_with_products_view()

        content = _login(vendor).get(reverse("products:list")).content.decode()

        assert "Código:" not in page_body(content)


class TestProductCatalogQueryBudget:
    """The photo is part of the row projection, never a per-Product read."""

    def test_rendering_the_catalog_should_not_grow_with_the_product_count(
        self,
    ) -> None:
        vendor = _vendor_with_products_view()
        http = _login(vendor)
        ProductFactory(photo=make_photo(name="uno"))
        ProductFactory(photo=make_photo(name="dos"))

        with CaptureQueriesContext(connection) as small:
            assert http.get(reverse("products:list")).status_code == 200

        ProductFactory(photo=make_photo(name="tres"))
        ProductFactory(photo=make_photo(name="cuatro"))

        with CaptureQueriesContext(connection) as large:
            assert http.get(reverse("products:list")).status_code == 200

        assert len(small) == len(large)
