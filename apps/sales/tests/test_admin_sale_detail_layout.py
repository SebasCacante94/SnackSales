"""UIX-112: desktop width and hierarchy on the Administrator sale detail.

The detail is read by the Administrator on a desktop, yet its content was
pinned to ``max-w-4xl`` - one step narrower than the shell's content lists -
so the two metadata columns and the four-column product table sat in a narrow
column with large empty margins. The technical identifier under the Receipt
number also read as a cramped line, and the Total footer was only marginally
heavier than an item subtotal.

These tests pin the rendered layout contract, not pixels: the suite has no
browser, and the responsive widths are Tailwind's own contract. The desktop
ceiling is ``max-w-6xl``, the width shared by the shell's administrative
lists (Auditoría, Clientes, Usuarios, Productos, Existencias), while mobile
stays fluid through ``w-full``.
"""

from __future__ import annotations

import re
from typing import cast

import pytest

from apps.accounts.models import User
from apps.accounts.tests.factories import AdministratorFactory, VendorFactory
from apps.sales.models import Sale
from apps.sales.templatetags.money import format_cop
from apps.sales.tests.sale_setup import registered_sale_for
from tests.receipts import admin_detail_body

pytestmark = pytest.mark.django_db


def _admin_sale_detail() -> tuple[Sale, str]:
    """Return one registered Sale and its Administrator detail markup."""
    admin = cast(User, AdministratorFactory())
    sale = registered_sale_for(cast(User, VendorFactory()))
    return sale, admin_detail_body(admin, sale)


def _opening_tag(body: str, marker: str) -> str:
    """Return the opening ``<div>`` tag carrying ``marker``."""
    found = re.search(rf"<div\b[^>]*\b{re.escape(marker)}\b[^>]*>", body)
    assert found is not None, f"no element carries {marker!r}"
    return found.group(0)


class TestDesktopContainer:
    """The detail uses the same wide content ceiling as the shell's lists."""

    def test_detail_when_rendered_should_use_the_wide_shell_container(self) -> None:
        """A desktop reader gets the available width, not a phone-like column."""
        _, body = _admin_sale_detail()

        screen = _opening_tag(body, "data-sale-detail-screen")

        assert "max-w-6xl" in screen
        assert "mx-auto" in screen
        assert "w-full" in screen
        assert "max-w-4xl" not in screen


class TestIdentifierHierarchy:
    """The secondary identifier and its copy action are two readable elements."""

    def test_identifier_row_when_rendered_should_separate_id_from_copy_action(
        self,
    ) -> None:
        """The UUID keeps its top margin and gains breathing room before the button."""
        _, body = _admin_sale_detail()

        identifier = _opening_tag(body, "data-sale-detail-identifier")
        copy_button = re.search(
            r"<button\b[^>]*>\s*Copiar ID\s*</button>",
            body,
            re.DOTALL,
        )

        assert "mt-1" in identifier
        assert "gap-x-3" in identifier
        assert "gap-y-2" in identifier
        assert 'x-ref="saleId"' in body
        assert copy_button is not None, "the detail renders no Copiar ID action"
        assert "@click=" in copy_button.group(0)
        assert "shrink-0" in copy_button.group(0)
        assert "whitespace-nowrap" in copy_button.group(0)
        assert "px-2.5" in copy_button.group(0)


class TestTotalHierarchy:
    """The Total footer reads as the table's conclusion, not one more line."""

    def test_total_row_when_rendered_should_stand_apart_from_the_items(self) -> None:
        """A stronger rule and one step more weight separate it from subtotals."""
        sale, body = _admin_sale_detail()

        footer = re.search(
            r"<tfoot\b[^>]*\bdata-sale-total\b[^>]*>(.*?)</tfoot>",
            body,
            re.DOTALL,
        )

        assert footer is not None, "the product table renders no total footer"
        assert "border-t-2" in footer.group(0)
        assert "border-gray-300" in footer.group(0)
        assert "bg-gray-50" in footer.group(0)
        assert "text-base" in footer.group(1)
        assert "font-semibold" in footer.group(1)
        assert "tabular-nums" in footer.group(1)
        assert "Total" in footer.group(1)
        assert format_cop(sale.total) in footer.group(1)

    def test_product_table_when_rendered_should_not_dilute_the_total_rule(
        self,
    ) -> None:
        """The divide list is gone from the table so its 2 px footer rule holds."""
        _, body = _admin_sale_detail()

        assert '<table class="min-w-full">' in body
        assert '<thead class="border-b border-gray-200 bg-gray-50">' in body
        assert '<tbody class="divide-y divide-gray-200">' in body
