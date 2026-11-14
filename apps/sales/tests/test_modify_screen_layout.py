"""Tests for the modify-sale screen layout and catalog (UIX-048).

The Administrator edits a Sale from the desktop shell, where the editor must
use the available width (catalog and order side by side), keep the catalog's
visual identity (photo, code, availability) and never leave the results
region blank when a search has no match.
"""

from typing import cast

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client as HttpClient
from django.urls import reverse

from apps.accounts.models import User
from apps.accounts.tests.factories import AdministratorFactory, VendorFactory
from apps.customers.tests.factories import ClientFactory
from apps.inventory.services import activate_stock_control
from apps.pricing.services import add_pricelist_item
from apps.pricing.tests.factories import default_price_list
from apps.products.models import Product
from apps.products.tests.factories import ProductFactory
from apps.products.tests.photo import make_photo
from apps.sales.models import Sale
from apps.sales.services import register_sale
from tests.markup import active_nav_state, page_body

pytestmark = pytest.mark.django_db

PASSWORD = "password123"


def _sale_with_addable_product(
    *,
    addable_name: str = "Papas Naturales",
    addable_code: str = "",
    addable_photo: SimpleUploadedFile | str = "",
    addable_price: int = 5000,
) -> tuple[Sale, Product]:
    """Register a one-line Sale that still offers one addable Product."""
    vendor = VendorFactory()
    client_obj = ClientFactory(price_list=default_price_list())
    in_sale = ProductFactory(name="Papas Limón")
    addable = cast(
        Product,
        ProductFactory(
            name=addable_name,
            code=addable_code,
            photo=addable_photo,
        ),
    )
    add_pricelist_item(client_obj.price_list, in_sale, 1500)
    add_pricelist_item(client_obj.price_list, addable, addable_price)
    sale = register_sale(
        actor=vendor,
        client=client_obj,
        items=[{"product": in_sale, "quantity": 2}],
    )
    return sale, addable


def _logged_in(user: User) -> HttpClient:
    """Return an authenticated HTTP client for ``user``."""
    http = HttpClient()
    assert http.login(email=user.email, password=PASSWORD)
    return http


class TestModifyLayout:
    """The editor is a catalog + sticky order composition on desktop."""

    def test_desktop_layout_should_use_two_columns_and_sticky_order(self) -> None:
        """The old ``max-w-md mx-auto`` column is replaced by a 12-col grid."""
        admin = AdministratorFactory()
        sale, _ = _sale_with_addable_product()

        content = (
            _logged_in(admin)
            .get(reverse("sales:modify", args=[sale.pk]))
            .content.decode()
        )
        body = page_body(content)

        assert "lg:grid-cols-12" in body
        assert "lg:col-span-7" in body
        assert "lg:col-span-5" in body
        assert "lg:sticky" in body
        assert "max-w-md mx-auto" not in body

    def test_search_should_target_the_inner_product_list(self) -> None:
        """The fragment swaps the list itself, not its wrapping container."""
        admin = AdministratorFactory()
        sale, _ = _sale_with_addable_product()

        body = page_body(
            _logged_in(admin)
            .get(reverse("sales:modify", args=[sale.pk]))
            .content.decode()
        )

        assert 'id="available-products-list"' in body
        assert 'hx-target="#available-products-list"' in body
        assert "search, submit" in body

    def test_admin_should_keep_the_sales_sidebar_entry_active(self) -> None:
        """The shared route must still highlight the Administrator module."""
        admin = AdministratorFactory()
        sale, _ = _sale_with_addable_product()

        content = (
            _logged_in(admin)
            .get(reverse("sales:modify", args=[sale.pk]))
            .content.decode()
        )

        assert active_nav_state(content)[0] == "sales:admin_sales_list"

    def test_admin_back_link_should_return_to_the_admin_detail(self) -> None:
        """The way back stays in the Administrator's sale surface."""
        admin = AdministratorFactory()
        sale, _ = _sale_with_addable_product()

        body = page_body(
            _logged_in(admin)
            .get(reverse("sales:modify", args=[sale.pk]))
            .content.decode()
        )

        assert f'href="{reverse("sales:admin_sale_detail", args=[sale.pk])}"' in body

    def test_admin_canonical_route_should_render_and_post_to_itself(self) -> None:
        """The Administrator edits under /ventas/ and the form stays there."""
        admin = AdministratorFactory()
        sale, _ = _sale_with_addable_product()
        admin_url = reverse("sales:admin_modify", args=[sale.pk])

        response = _logged_in(admin).get(admin_url)
        body = page_body(response.content.decode())

        assert response.status_code == 200
        assert admin_url.startswith("/ventas/")
        assert f'action="{admin_url}"' in body

    def test_vendor_should_keep_the_my_sales_sidebar_entry_active(self) -> None:
        """A Vendor's own-sales surface keeps its own active entry."""
        sale, _ = _sale_with_addable_product()

        content = (
            _logged_in(sale.vendor)
            .get(reverse("sales:modify", args=[sale.pk]))
            .content.decode()
        )

        assert active_nav_state(content)[0] == "sales:my_sales"


class TestModifyCatalogCard:
    """Each addable Product is a media object with price and stock."""

    def test_card_should_render_the_photo_code_and_availability(self) -> None:
        """The catalog row matches the rest of the app's product identity."""
        admin = AdministratorFactory()
        sale, addable = _sale_with_addable_product(
            addable_code="PN-001",
            addable_photo=make_photo(name="naturales"),
        )
        activate_stock_control(addable, count=7, actor=admin)

        body = page_body(
            _logged_in(admin)
            .get(reverse("sales:modify", args=[sale.pk]))
            .content.decode()
        )

        assert f'src="{addable.photo.url}"' in body
        assert 'alt="Papas Naturales"' in body
        assert "Código: PN-001" in body
        assert "Disponible: 7" in body
        assert "object-cover" in body

    def test_card_should_render_the_placeholder_when_photo_is_absent(self) -> None:
        """A Product without a photo keeps the shared inline SVG placeholder."""
        admin = AdministratorFactory()
        sale, _ = _sale_with_addable_product(addable_photo="")

        body = page_body(
            _logged_in(admin)
            .get(reverse("sales:modify", args=[sale.pk]))
            .content.decode()
        )

        assert 'class="h-16 w-16 text-gray-300"' in body
        assert 'aria-hidden="true"' in body

    def test_card_should_disable_adding_when_stock_is_zero(self) -> None:
        """An out-of-stock Product reads "Agotado" and cannot be added."""
        admin = AdministratorFactory()
        sale, addable = _sale_with_addable_product()
        activate_stock_control(addable, count=0, actor=admin)

        fragment = _logged_in(admin).get(
            reverse("sales:modify_products", args=[sale.pk]),
            {"search": ""},
            HTTP_HX_REQUEST="true",
        )

        content = fragment.content.decode()
        assert "Agotado" in content
        assert "disabled" in content


class TestModifyProductSearch:
    """The reactive search filters rows and explains an empty result."""

    def test_lowercase_substring_should_keep_the_matching_product(self) -> None:
        """Typing "natu" must keep Papas Naturales in the catalog."""
        admin = AdministratorFactory()
        sale, _ = _sale_with_addable_product()

        response = _logged_in(admin).get(
            reverse("sales:modify_products", args=[sale.pk]),
            {"search": "natu"},
            HTTP_HX_REQUEST="true",
        )

        content = response.content.decode()
        assert response.status_code == 200
        assert "Papas Naturales" in content
        assert "+ Agregar" in content

    def test_unmatched_search_should_render_an_explicit_empty_state(self) -> None:
        """The results region never goes blank without an explanation."""
        admin = AdministratorFactory()
        sale, _ = _sale_with_addable_product()

        response = _logged_in(admin).get(
            reverse("sales:modify_products", args=[sale.pk]),
            {"search": "zzz"},
            HTTP_HX_REQUEST="true",
        )

        content = response.content.decode()
        assert response.status_code == 200
        assert 'No se encontraron productos que coincidan con "zzz".' in content
        assert 'role="status"' in content
