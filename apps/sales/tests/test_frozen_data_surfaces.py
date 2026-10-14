"""Frozen Data on the three sale surfaces (ADR 0010).

The Receipt has always read the snapshots frozen on ``Sale``/``SaleItem``; the
Vendor list and both detail screens used to render the *live* relations
instead. That let a later rename or deactivation of a Client or a Product
silently rewrite history the Vendor had already billed - the exact failure
ADR 0010 exists to prevent, and the reason the Receipt and the detail could
disagree about the same sale in the same session.

Each surface gets its own tests: a single test walking all three would report
"frozen data is broken" without saying which screen broke.
"""

from __future__ import annotations

import html
from typing import cast

import pytest
from django.test import Client as HttpClient
from django.urls import reverse

from apps.accounts.models import User
from apps.accounts.tests.factories import AdministratorFactory, VendorFactory
from apps.customers.models import Client
from apps.customers.tests.factories import ClientFactory
from apps.pricing.models import PriceList
from apps.pricing.services import add_pricelist_item
from apps.products.models import Product
from apps.products.tests.factories import ProductFactory
from apps.sales.models import Sale
from apps.sales.services import register_sale
from tests.markup import page_body

pytestmark = pytest.mark.django_db

VENDOR_PASSWORD = "password123"
ADMIN_PASSWORD = "password123"


def _client_with_full_location() -> Client:
    """Return a Client carrying every field the frozen snapshot copies."""
    return cast(
        Client,
        ClientFactory(
            price_list=_default_pricelist(),
            business_name="Tienda La Esperanza",
            first_name="Ana",
            first_last_name="Restrepo",
            nit="9001234568",
            address="Calle 45 # 67-89",
            municipality="Medellín",
            department="Antioquia",
            phone="+573001234567",
        ),
    )


def _default_pricelist() -> PriceList:
    """Return the default PriceList seeded by the bootstrap migration."""
    return PriceList.objects.get(is_active=True, is_default=True)


def _register_sale(actor: User, client_obj: Client, product: Product) -> Sale:
    """Register a Sale with the frozen snapshot fields populated."""
    add_pricelist_item(client_obj.price_list, product, 1500)
    return register_sale(
        actor=actor,
        client=client_obj,
        items=[{"product": product, "quantity": 2}],
    )


def _body(response: object) -> str:
    """Return the ``#main-content`` region with HTML entities decoded."""
    content = getattr(response, "content", b"")
    return page_body(html.unescape(content.decode()))


def _rename_client(client_obj: Client) -> None:
    """Rewrite every live identifying field of ``client_obj``."""
    Client.objects.filter(pk=client_obj.pk).update(
        business_name="Supermercado La Esperanza",
        nit="8009998881",
        address="Avenida 1 # 2-3",
        municipality="Bogotá",
        department="Cundinamarca",
        phone="+573109999999",
    )


def _rename_product(product: Product) -> None:
    """Rewrite the live identifying fields of ``product``."""
    Product.objects.filter(pk=product.pk).update(
        name="Papas Limón Recongeladas",
        code="P999",
    )


def _vendor_session(vendor: User) -> HttpClient:
    """Return an HTTP client authenticated as ``vendor``."""
    http = HttpClient()
    assert http.login(email=vendor.email, password=VENDOR_PASSWORD)
    return http


def _admin_session() -> HttpClient:
    """Return an HTTP client authenticated as a persisted Administrator."""
    admin = AdministratorFactory(email="frozen-admin@example.com")
    http = HttpClient()
    assert http.login(email=admin.email, password=ADMIN_PASSWORD)
    return http


class TestMySalesListUsesFrozenClientName:
    """``/mis-ventas/`` must show the client name the sale carried."""

    def test_list_keeps_frozen_client_name_after_a_rename(self) -> None:
        """Renaming the Client does not rewrite the Vendor's own history."""
        vendor = VendorFactory()
        client_obj = _client_with_full_location()
        product = ProductFactory()
        sale = _register_sale(vendor, client_obj, product)
        _rename_client(client_obj)

        body = _body(_vendor_session(vendor).get(reverse("sales:my_sales")))

        assert "Tienda La Esperanza" in body
        assert "Supermercado La Esperanza" not in body
        assert sale.client_business_name == "Tienda La Esperanza"

    def test_list_keeps_frozen_client_name_after_deactivation(self) -> None:
        """Deactivating the Client does not hide the sale it received."""
        vendor = VendorFactory()
        client_obj = _client_with_full_location()
        product = ProductFactory()
        _register_sale(vendor, client_obj, product)
        Client.objects.filter(pk=client_obj.pk).update(is_active=False)

        body = _body(_vendor_session(vendor).get(reverse("sales:my_sales")))

        assert "Tienda La Esperanza" in body


class TestVendorDetailUsesFrozenData:
    """``/mis-ventas/<pk>/`` must show what the receipt said at sale time."""

    def test_detail_keeps_frozen_client_fields_after_a_rename(self) -> None:
        """NIT, address, location and phone on the detail are the sale's own."""
        vendor = VendorFactory()
        client_obj = _client_with_full_location()
        product = ProductFactory()
        sale = _register_sale(vendor, client_obj, product)
        _rename_client(client_obj)

        body = _body(
            _vendor_session(vendor).get(reverse("sales:detail", args=[sale.pk]))
        )

        assert "Tienda La Esperanza" in body
        assert "9001234568" in body
        assert "Calle 45 # 67-89" in body
        assert "Medellín" in body
        assert "Antioquia" in body
        assert "+573001234567" in body
        assert "Supermercado La Esperanza" not in body
        assert "8009998881" not in body
        assert "Bogotá" not in body

    def test_detail_keeps_frozen_product_name_and_code_after_a_rename(self) -> None:
        """A renamed Product does not change what the Vendor sold."""
        vendor = VendorFactory()
        client_obj = _client_with_full_location()
        product = ProductFactory(name="Papas Limón", code="P001")
        sale = _register_sale(vendor, client_obj, product)
        _rename_product(product)

        body = _body(
            _vendor_session(vendor).get(reverse("sales:detail", args=[sale.pk]))
        )

        assert "Papas Limón" in body
        assert "P001" in body
        assert "Papas Limón Recongeladas" not in body
        assert "P999" not in body

    def test_detail_unchanged_after_client_and_product_deactivation(self) -> None:
        """Deactivation is a different code path than a rename, and must also
        leave the frozen values alone.
        """
        vendor = VendorFactory()
        client_obj = _client_with_full_location()
        product = ProductFactory(name="Papas Limón")
        sale = _register_sale(vendor, client_obj, product)
        Client.objects.filter(pk=client_obj.pk).update(is_active=False)
        Product.objects.filter(pk=product.pk).update(is_active=False)

        body = _body(
            _vendor_session(vendor).get(reverse("sales:detail", args=[sale.pk]))
        )

        assert "Tienda La Esperanza" in body
        assert "Papas Limón" in body


class TestAdminDetailUsesFrozenData:
    """The Administrator detail must agree with the Vendor's detail."""

    def test_detail_keeps_frozen_client_fields_after_a_rename(self) -> None:
        """The Administrator sees the sale's client snapshot, not the live row."""
        vendor = VendorFactory()
        client_obj = _client_with_full_location()
        product = ProductFactory()
        sale = _register_sale(vendor, client_obj, product)
        _rename_client(client_obj)

        body = _body(
            _admin_session().get(reverse("sales:admin_sale_detail", args=[sale.pk]))
        )

        assert "Tienda La Esperanza" in body
        assert "Supermercado La Esperanza" not in body

    def test_detail_keeps_frozen_product_name_after_a_rename(self) -> None:
        """A renamed Product does not rewrite the Administrator's history."""
        vendor = VendorFactory()
        client_obj = _client_with_full_location()
        product = ProductFactory(name="Papas Limón")
        sale = _register_sale(vendor, client_obj, product)
        _rename_product(product)

        body = _body(
            _admin_session().get(reverse("sales:admin_sale_detail", args=[sale.pk]))
        )

        assert "Papas Limón" in body
        assert "Papas Limón Recongeladas" not in body

    def test_detail_keeps_frozen_vendor_name_after_a_rename(self) -> None:
        """The Vendor name shown is the one captured at registration."""
        vendor = VendorFactory(first_name="Jorge", last_name="Old")
        client_obj = _client_with_full_location()
        product = ProductFactory()
        sale = _register_sale(vendor, client_obj, product)
        User.objects.filter(pk=vendor.pk).update(first_name="Jorge", last_name="Nuevo")

        body = _body(
            _admin_session().get(reverse("sales:admin_sale_detail", args=[sale.pk]))
        )

        assert "Jorge Old" in body
        assert "Jorge Nuevo" not in body
