"""BUG-045: the Vendor's receipt stays inside the mobile shell.

The Vendor detail used to send "Ver comprobante" to
``sales:admin_sale_receipt``: a standalone document with the Administrator's
header and a back link to ``/ventas/``, a route a Vendor cannot open. This
module pins the corrected separation:

* the Vendor's canonical receipt is ``sales:receipt``, rendered inside the
  Application Shell, so the mobile header and its hamburger survive;
* its back link returns to the Vendor's own detail, never to the
  Administrator sales list;
* printing keeps the shared browser dialog and removes the whole action row
  from paper;
* an Administrator keeps the standalone document, because that is the copy
  with the Admin chrome and the Admin back link;
* the receipt body is the one shared partial, so both wrappers show the same
  Sale number, client data and lines.
"""

from __future__ import annotations

import re
from typing import cast

import pytest
from django.urls import reverse

from apps.accounts.models import User
from apps.accounts.tests.factories import (
    AdministratorFactory,
    UserFactory,
    VendorFactory,
)
from apps.sales.models import Sale
from apps.sales.templatetags.money import format_cop
from apps.sales.tests.sale_setup import registered_sale_for
from tests.markup import anchor_with_attribute, control_opening_tag
from tests.sessions import screen_markup, signed_in_as

pytestmark = pytest.mark.django_db


def _vendor_receipt(vendor: User, sale: Sale) -> tuple[str, str]:
    """Return the Vendor receipt's full HTML and its ``#main-content`` slice."""
    response = signed_in_as(vendor).get(reverse("sales:receipt", args=[sale.pk]))
    assert response.status_code == 200
    return response.content.decode(), screen_markup(response)


class TestVendorReceiptContext:
    """The Vendor sees the mobile application, not the Admin document."""

    def test_the_receipt_should_render_inside_the_application_shell(self) -> None:
        vendor = cast(User, VendorFactory())
        sale = registered_sale_for(vendor)

        html, _ = _vendor_receipt(vendor, sale)

        assert 'id="main-content"' in html
        assert 'aria-label="Abrir menú"' in html
        assert sale.receipt.number in html
        assert 'data-active-nav="sales:my_sales"' in html
        assert 'data-page-title="Comprobante"' in html

    def test_the_back_link_should_return_to_the_vendor_sale_detail(self) -> None:
        vendor = cast(User, VendorFactory())
        sale = registered_sale_for(vendor)

        _, body = _vendor_receipt(vendor, sale)
        back_link = anchor_with_attribute(
            body, f'href="{reverse("sales:detail", args=[sale.pk])}"'
        )

        assert "Volver a la venta" in back_link
        assert f'href="{reverse("sales:admin_sales_list")}"' not in body

    def test_the_receipt_should_render_the_shared_document_body(self) -> None:
        """One Sale has one Receipt; the wrapper does not duplicate it."""
        vendor = cast(User, VendorFactory())
        sale = registered_sale_for(vendor)
        item = sale.items.first()
        assert item is not None

        _, body = _vendor_receipt(vendor, sale)

        assert "Comprobante de venta" in body
        assert sale.client_business_name in body
        assert item.product_name in body
        assert format_cop(sale.total) in body

    def test_an_active_receipt_should_not_claim_the_sale_was_just_registered(
        self,
    ) -> None:
        """The registration badge belongs to the post-confirmation screen."""
        vendor = cast(User, VendorFactory())
        sale = registered_sale_for(vendor)

        _, body = _vendor_receipt(vendor, sale)

        assert "Venta registrada" not in body


class TestVendorReceiptPrinting:
    """The print action stays available and the chrome stays off paper."""

    def test_the_print_control_should_use_the_browser_dialog(self) -> None:
        vendor = cast(User, VendorFactory())
        sale = registered_sale_for(vendor)

        _, body = _vendor_receipt(vendor, sale)
        printing = control_opening_tag(body, "Imprimir")

        assert 'onclick="window.print()"' in printing

    def test_the_action_row_should_be_hidden_from_paper(self) -> None:
        vendor = cast(User, VendorFactory())
        sale = registered_sale_for(vendor)

        _, body = _vendor_receipt(vendor, sale)
        row = re.search(r"<div[^>]*\bshell-nav-actions\b[^>]*>", body)

        assert row is not None
        assert "no-print" in row.group(0)
        assert "print-area" in body


class TestAdministratorReceiptStaysStandalone:
    """The Admin copy keeps its own chrome and its own back link."""

    def test_the_administrator_receipt_should_not_use_the_application_shell(
        self,
    ) -> None:
        admin = cast(User, AdministratorFactory())
        sale = registered_sale_for(cast(User, VendorFactory()))

        response = signed_in_as(admin).get(
            reverse("sales:admin_sale_receipt", args=[sale.pk])
        )

        assert response.status_code == 200
        html = response.content.decode()
        assert 'id="main-content"' not in html
        assert 'aria-label="Abrir menú"' not in html
        assert sale.receipt.number in html
        assert reverse("sales:admin_sale_detail", args=[sale.pk]) in html


class TestVendorReceiptPermission:
    """The canonical Vendor route is gated like every other Vendor surface."""

    def test_a_user_without_sales_view_own_should_be_forbidden(self) -> None:
        user = cast(User, UserFactory())
        sale = registered_sale_for(cast(User, VendorFactory()))

        response = signed_in_as(user).get(reverse("sales:receipt", args=[sale.pk]))

        assert response.status_code == 403
