"""UIX-093: the Administrator prints the receipt from the sale detail.

Before this ticket, ``Imprimir comprobante`` opened the standalone
``sales:admin_sale_receipt`` document in a new tab and asked for a second
click there, and the Receipt number was a second link to the same detour.
The Administrator now prints in place: one button calls the browser dialog,
the administrative layout is hidden from paper and a print-only copy of the
shared receipt body is the only thing that reaches it. The number stays as
plain data.

The scope is deliberately the Administrator detail. The Vendor's mobile flow
(``mis-ventas`` → ``Ver comprobante`` → the in-shell receipt) is untouched,
because that clean screen is the field's digital slip and its sharing base.
"""

from __future__ import annotations

import re
from typing import cast

import pytest
from django.urls import reverse

from apps.accounts.models import User
from apps.accounts.tests.factories import AdministratorFactory, VendorFactory
from apps.sales.models import Sale
from apps.sales.templatetags.money import format_cop
from apps.sales.tests.sale_setup import (
    change_first_line_quantity,
    registered_sale_for,
)
from tests.markup import page_body
from tests.sessions import signed_in_as

pytestmark = pytest.mark.django_db


def _admin_sale() -> tuple[User, Sale]:
    """Build an Administrator over a Sale registered by a Vendor."""
    admin = cast(User, AdministratorFactory())
    sale = registered_sale_for(cast(User, VendorFactory()))
    return admin, sale


def _detail_body(admin: User, sale: Sale) -> str:
    """Return the ``#main-content`` of the Administrator sale detail."""
    response = signed_in_as(admin).get(
        reverse("sales:admin_sale_detail", args=[sale.pk])
    )
    assert response.status_code == 200
    return page_body(response.content.decode())


def _opening_tag(body: str, marker: str) -> str:
    """Return the opening ``<div>`` tag carrying ``marker``."""
    found = re.search(rf"<div\b[^>]*\b{re.escape(marker)}\b[^>]*>", body)
    assert found is not None, f"no element carries {marker!r}"
    return found.group(0)


def _print_region(body: str) -> str:
    """Return the print-only receipt, from its opening tag to the end.

    The block is the last element of the screen, so the tail of
    ``#main-content`` is exactly the paper copy plus its closing ``</div>``.
    """
    marker = "data-sale-detail-print"
    assert marker in body, "the detail renders no print-only receipt"
    return body[body.index(marker) :]


class TestTheDetailPrintsInPlace:
    """One click on the screen, no intermediate tab, no second print button."""

    def test_print_action_when_rendered_should_call_the_browser(self) -> None:
        admin, sale = _admin_sale()

        body = _detail_body(admin, sale)
        button = re.search(
            r'<button\b[^>]*\bonclick="window\.print\(\)"[^>]*>',
            body,
        )

        assert button is not None
        assert 'type="button"' in button.group(0)
        assert "Imprimir comprobante" in body

    def test_detail_when_rendered_should_not_link_to_the_receipt_tab(self) -> None:
        """The old detour is not offered from the detail anymore."""
        admin, sale = _admin_sale()

        body = _detail_body(admin, sale)

        assert reverse("sales:admin_sale_receipt", args=[sale.pk]) not in body

    def test_receipt_number_when_rendered_should_be_plain_data(self) -> None:
        """The number identifies the document; it is not a second way to it."""
        admin, sale = _admin_sale()

        body = _detail_body(admin, sale)
        row = re.search(
            r"<dt[^>]*>\s*Recibo\s*</dt>\s*<dd[^>]*>(.*?)</dd>",
            body,
            re.DOTALL,
        )

        assert row is not None, "the detail renders no Recibo row"
        assert sale.receipt.number in row.group(1)
        assert "<a" not in row.group(1)


class TestWhatReachesThePaper:
    """The printed copy is the receipt alone, built from the frozen Sale."""

    def test_the_administrative_layout_when_printed_should_be_hidden(self) -> None:
        admin, sale = _admin_sale()

        body = _detail_body(admin, sale)
        screen = _opening_tag(body, "data-sale-detail-screen")
        receipt = _opening_tag(body, "data-sale-detail-print")

        assert "print:hidden" in screen
        assert re.search(r'class="[^"]*\bhidden\b[^"]*"', receipt)
        assert "print:block" in receipt

    def test_the_print_block_should_carry_the_full_receipt(self) -> None:
        admin, sale = _admin_sale()
        item = sale.items.first()
        assert item is not None

        printed = _print_region(_detail_body(admin, sale))

        assert "Comprobante de venta" in printed
        assert sale.receipt.number in printed
        assert sale.client_business_name in printed
        assert sale.vendor_full_name in printed
        assert item.product_name in printed
        assert format_cop(item.unit_price) in printed
        assert format_cop(sale.total) in printed

    def test_a_modified_sale_when_printed_should_keep_its_history(self) -> None:
        """The print clone is the same receipt body, trail included."""
        admin, sale = _admin_sale()
        modified = change_first_line_quantity(admin, sale, 4)

        printed = _print_region(_detail_body(admin, modified))

        assert "Venta modificada" in printed
        assert "Modificada:" in printed
        assert admin.get_full_name() in printed


class TestTheVendorFlowStaysOutsideTheScope:
    """The field receipt is a different surface and keeps its own route."""

    def test_vendor_detail_when_rendered_should_keep_the_mobile_receipt(
        self,
    ) -> None:
        vendor = cast(User, VendorFactory())
        sale = registered_sale_for(vendor)

        body = page_body(
            signed_in_as(vendor)
            .get(reverse("sales:detail", args=[sale.pk]))
            .content.decode()
        )

        assert reverse("sales:receipt", args=[sale.pk]) in body
        assert reverse("sales:admin_sale_receipt", args=[sale.pk]) not in body
