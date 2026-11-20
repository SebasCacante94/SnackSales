"""The dashboard's top-5 rankings over HTTP (seam S1).

The rankings are the one part of the dashboard that leaves the screen: a
vendor row opens the Administrator's sales list, already filtered by that
vendor and by the window being looked at. That makes the rendered link part
of the screen's contract - it has to work when it is clicked - which is why
a deactivated vendor is shown without one, why the dates never run past
today, and why the product rows point at the catalog instead of at a sales
list filtered by a product filter the system does not have.

Every assertion here is scoped to the section it talks about: the module
grid links to the same destinations, so a whole-page check could not tell a
missing ranking link from a missing module card.
"""

import re
from datetime import date, timedelta
from unittest import mock

import pytest
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import User
from apps.accounts.tests.factories import VendorFactory
from apps.products.tests.factories import ProductFactory
from apps.sales.models import Sale
from apps.sales.tests.factories import SaleFactory, SaleItemFactory
from tests.dates import local_instant
from tests.permissions import revoke_permission
from tests.sessions import dashboard_response, screen_markup, signed_in_as

pytestmark = pytest.mark.django_db

#: The copy each section owns, written out rather than imported: a renamed or
#: reworded label must fail here, not pass because both sides moved together.
VENDOR_RANKING_HEADING = "Top 5 de vendedores por importe de ventas vigentes"
PRODUCT_RANKING_HEADING = "Top 5 de productos por unidades en ventas vigentes"
VENDOR_EMPTY_STATE = (
    "No hay ventas vigentes en este período, así que no hay vendedores en el ranking."
)
PRODUCT_EMPTY_STATE = (
    "No hay ventas vigentes en este período, así que no hay productos en el ranking."
)
DEACTIVATED_NOTE = "Inactivo"


def _section(markup: str, section_id: str) -> str:
    """Return the markup of one ranking section.

    Scoped to the section on purpose: the module grid carries links to the
    same destinations, so a whole-page check could not tell a ranking link
    from a module card.
    """
    marker = f'id="{section_id}"'
    assert marker in markup, f"no {section_id} on the screen"
    start = markup.index(marker)
    return markup[start : markup.index("</section>", start)]


def _units_cell(markup: str) -> str:
    """Return the units cell of the product ranking's first row."""
    match = re.search(r"<td[^>]*>\s*(\d+)\s*</td>", markup)
    assert match is not None, "no units cell in the product ranking"
    return match.group(1)


def _linked_date(markup: str, parameter: str) -> date:
    """Return the date the link carries in ``parameter``."""
    match = re.search(rf"{parameter}=(\d{{4}}-\d{{2}}-\d{{2}})", markup)
    assert match is not None, f"the link carries no {parameter}"
    return date.fromisoformat(match.group(1))


def _vendor_link(markup: str, vendor: User) -> str:
    """Return the href of the ranking row that links to ``vendor``.

    The markup carries the query string HTML-escaped (``&amp;``), so it is
    unescaped here: the link is followed, not read.
    """
    match = re.search(rf'href="([^"]*vendor={vendor.pk}[^"]*)"', markup)
    assert match is not None, f"no link to the vendor {vendor.pk}"
    return match.group(1).replace("&amp;", "&")


def _list_totals(markup: str) -> tuple[int, str]:
    """Return the (count, amount) the sales list's totals block shows.

    Read from the totals block rather than from the whole page: the table
    repeats the amounts of the rows it shows, and the filter's own vendor
    ``<select>`` lists every active user - so a page-wide substring search
    could not tell a filtered list from an unfiltered one.
    """
    match = re.search(
        r"Ventas: <span[^>]*>(\d+)</span>.*?Total: <span[^>]*>([^<]+)</span>",
        markup,
        re.DOTALL,
    )
    assert match is not None, "the sales list shows no totals"
    return int(match.group(1)), match.group(2)


class TestVendorRanking:
    """The vendors of the period, and the way out of the row."""

    def test_should_render_the_vendors_of_the_period_with_their_amount(
        self, administrador: User
    ) -> None:
        vendor = VendorFactory(first_name="Ana", last_name="Ruiz")
        SaleFactory(
            vendor=vendor, total=1500, created_at=local_instant(timezone.localdate())
        )

        body = screen_markup(dashboard_response(administrador))

        ranking = _section(body, "vendor-ranking-section")
        assert VENDOR_RANKING_HEADING in ranking
        assert "Ana Ruiz" in ranking
        assert "$ 1.500" in ranking

    def test_should_link_each_vendor_row_to_the_filtered_sales_list(
        self, administrador: User
    ) -> None:
        today = timezone.localdate()
        vendor = VendorFactory()
        SaleFactory(vendor=vendor, total=1500, created_at=local_instant(today))

        body = screen_markup(dashboard_response(administrador))

        ranking = _section(body, "vendor-ranking-section")
        assert reverse("sales:admin_sales_list") in ranking
        assert f"vendor={vendor.pk}" in ranking

    def test_should_carry_the_window_of_the_period_into_the_link(
        self, administrador: User
    ) -> None:
        today = timezone.localdate()
        vendor = VendorFactory()
        SaleFactory(vendor=vendor, total=1500, created_at=local_instant(today))

        body = screen_markup(dashboard_response(administrador, "?periodo=7dias"))

        ranking = _section(body, "vendor-ranking-section")
        assert _linked_date(ranking, "date_from") == today - timedelta(days=6)
        assert _linked_date(ranking, "date_to") == today

    def test_should_never_offer_the_filter_a_date_after_today(
        self, administrador: User
    ) -> None:
        """The filter form refuses a future date, so the link must not carry one.

        "mes" ends at the end of the month, which is in the future for most
        of the month: the link offers the last day the business has lived.
        """
        today = timezone.localdate()
        vendor = VendorFactory()
        SaleFactory(vendor=vendor, total=1500, created_at=local_instant(today))

        body = screen_markup(dashboard_response(administrador))

        ranking = _section(body, "vendor-ranking-section")
        assert _linked_date(ranking, "date_to") <= today

    def test_should_show_a_deactivated_vendor_without_a_link(
        self, administrador: User
    ) -> None:
        """The row stays - the sale happened - but the link would not filter.

        The sales list's vendor filter only accepts active users, so a link
        to a deactivated vendor opens the list unfiltered: it looks like a
        filter and is not one.
        """
        vendor = VendorFactory(is_active=False)
        SaleFactory(
            vendor=vendor, total=1500, created_at=local_instant(timezone.localdate())
        )

        body = screen_markup(dashboard_response(administrador))

        ranking = _section(body, "vendor-ranking-section")
        assert vendor.get_full_name() in ranking
        assert f"vendor={vendor.pk}" not in ranking
        assert DEACTIVATED_NOTE in ranking

    def test_should_open_a_sales_list_already_filtered_by_that_vendor(
        self, administrador: User
    ) -> None:
        """The link is a promise: it opens the list already filtered.

        The link is followed here rather than only inspected, because the
        promise is about the screen it opens, not about the string on this
        one: a link carrying the right parameters but pointing at a filter
        that does not exist would render perfectly and filter nothing.
        """
        today = timezone.localdate()
        ana = VendorFactory(first_name="Ana", last_name="Ruiz")
        ben = VendorFactory(first_name="Ben", last_name="Soto")
        SaleFactory(vendor=ana, total=1500, created_at=local_instant(today))
        SaleFactory(vendor=ben, total=2400, created_at=local_instant(today))

        http = signed_in_as(administrador)
        body = screen_markup(http.get(reverse("accounts:dashboard")))
        href = _vendor_link(_section(body, "vendor-ranking-section"), ana)

        listed = screen_markup(http.get(href))

        count, total = _list_totals(listed)
        assert count == 1
        assert total == "$ 1.500"


class TestProductRanking:
    """The products of the period, and the only way out of the row."""

    def test_should_render_the_products_of_the_period_with_units_and_amount(
        self, administrador: User
    ) -> None:
        product = ProductFactory(name="Gaseosa")
        vendor = VendorFactory()
        sale = SaleFactory(
            vendor=vendor, total=3000, created_at=local_instant(timezone.localdate())
        )
        SaleItemFactory(sale=sale, product=product, quantity=3, unit_price=1000)

        body = screen_markup(dashboard_response(administrador))

        ranking = _section(body, "product-ranking-section")
        assert PRODUCT_RANKING_HEADING in ranking
        assert "Gaseosa" in ranking
        assert _units_cell(ranking) == "3"
        assert "$ 3.000" in ranking

    def test_should_never_offer_a_sales_list_filtered_by_product(
        self, administrador: User
    ) -> None:
        """No product filter exists, so no link may pretend one does."""
        product = ProductFactory(name="Gaseosa")
        vendor = VendorFactory()
        sale = SaleFactory(
            vendor=vendor, total=3000, created_at=local_instant(timezone.localdate())
        )
        SaleItemFactory(sale=sale, product=product, quantity=3, unit_price=1000)

        body = screen_markup(dashboard_response(administrador))

        ranking = _section(body, "product-ranking-section")
        assert reverse("sales:admin_sales_list") not in ranking

    def test_should_offer_the_catalog_to_an_administrator_with_products_view(
        self, administrador: User
    ) -> None:
        product = ProductFactory(name="Gaseosa")
        vendor = VendorFactory()
        sale = SaleFactory(
            vendor=vendor, total=3000, created_at=local_instant(timezone.localdate())
        )
        SaleItemFactory(sale=sale, product=product, quantity=3, unit_price=1000)

        body = screen_markup(dashboard_response(administrador))

        ranking = _section(body, "product-ranking-section")
        assert reverse("products:admin_list") in ranking

    def test_should_keep_the_ranking_but_drop_the_catalog_link_without_products_view(
        self, administrador: User
    ) -> None:
        """The ranking is a sales figure; the way out of it is another right.

        Losing ``products.view`` must not take the ranking down with it - it
        would leave the Administrator without the units and the amount of
        what sold, over a permission that has nothing to do with them.
        """
        revoke_permission(administrador, "products.view")
        product = ProductFactory(name="Gaseosa")
        vendor = VendorFactory()
        sale = SaleFactory(
            vendor=vendor, total=3000, created_at=local_instant(timezone.localdate())
        )
        SaleItemFactory(sale=sale, product=product, quantity=3, unit_price=1000)

        body = screen_markup(dashboard_response(administrador))

        ranking = _section(body, "product-ranking-section")
        assert "Gaseosa" in ranking
        assert _units_cell(ranking) == "3"
        assert reverse("products:admin_list") not in ranking


class TestEmptyStates:
    """Each ranking says in its own words that the period holds no sales."""

    def test_should_render_its_own_empty_state_in_each_ranking(
        self, administrador: User
    ) -> None:
        body = screen_markup(dashboard_response(administrador))

        assert VENDOR_EMPTY_STATE in _section(body, "vendor-ranking-section")
        assert PRODUCT_EMPTY_STATE in _section(body, "product-ranking-section")

    def test_when_a_sale_is_cancelled_should_not_rank_its_vendor_or_its_product(
        self, administrador: User
    ) -> None:
        """The exclusion is by current status, on the rendered screen too."""
        vendor = VendorFactory(first_name="Ana", last_name="Ruiz")
        product = ProductFactory(name="Gaseosa")
        sale = SaleFactory(
            vendor=vendor,
            total=3000,
            status=Sale.Status.CANCELLED,
            created_at=local_instant(timezone.localdate()),
        )
        SaleItemFactory(sale=sale, product=product, quantity=3, unit_price=1000)

        body = screen_markup(dashboard_response(administrador))

        vendor_ranking = _section(body, "vendor-ranking-section")
        product_ranking = _section(body, "product-ranking-section")
        assert "Ana Ruiz" not in vendor_ranking
        assert "Gaseosa" not in product_ranking
        assert VENDOR_EMPTY_STATE in vendor_ranking
        assert PRODUCT_EMPTY_STATE in product_ranking


class TestRankingNumericAlignment:
    """UIX-107: numeric columns read as numbers, rows share soft dividers.

    The amount header used to sit left while its printed values ended
    somewhere else, and each row carried its own border. Both rankings now
    right-align every numeric header and cell with tabular figures, so the
    digits line up down the column, and separate rows with one shared
    ``divide-y`` rule.
    """

    def test_vendor_amount_header_and_cell_should_be_right_aligned(
        self, administrador: User
    ) -> None:
        vendor = VendorFactory(first_name="Ana", last_name="Ruiz")
        SaleFactory(
            vendor=vendor, total=1500, created_at=local_instant(timezone.localdate())
        )

        ranking = _section(
            screen_markup(dashboard_response(administrador)),
            "vendor-ranking-section",
        )

        header = re.search(r"<th[^>]*>\s*Importe de ventas vigentes\s*</th>", ranking)
        cell = re.search(r"<td[^>]*>\s*\$ 1\.500\s*</td>", ranking)
        assert header is not None
        assert cell is not None
        for element in (header.group(0), cell.group(0)):
            assert "text-right" in element
            assert "tabular-nums" in element
        assert '<tbody class="divide-y divide-gray-100">' in ranking
        assert '<tr class="border-b border-gray-100">' not in ranking

    def test_product_units_and_amount_should_align_with_their_headers(
        self, administrador: User
    ) -> None:
        product = ProductFactory(name="Gaseosa")
        vendor = VendorFactory()
        sale = SaleFactory(
            vendor=vendor, total=3000, created_at=local_instant(timezone.localdate())
        )
        SaleItemFactory(sale=sale, product=product, quantity=3, unit_price=1000)

        ranking = _section(
            screen_markup(dashboard_response(administrador)),
            "product-ranking-section",
        )

        for label in ("Unidades", "Importe de ventas vigentes"):
            header = re.search(rf"<th[^>]*>\s*{label}\s*</th>", ranking)
            assert header is not None, f"no {label!r} header"
            assert "text-right" in header.group(0)
            assert "tabular-nums" in header.group(0)
        for value in ("3", r"\$ 3\.000"):
            cell = re.search(rf"<td[^>]*>\s*{value}\s*</td>", ranking)
            assert cell is not None, f"no cell printing {value!r}"
            assert "text-right" in cell.group(0)
            assert "tabular-nums" in cell.group(0)
        assert '<tbody class="divide-y divide-gray-100">' in ranking
        assert '<tr class="border-b border-gray-100">' not in ranking


class TestAuthorization:
    """Without ``sales.view_all`` the rankings are never computed nor shown."""

    def test_should_not_render_the_rankings_when_sales_view_all_is_revoked(
        self, administrador: User
    ) -> None:
        revoke_permission(administrador, "sales.view_all")

        with (
            mock.patch("apps.reports.services.vendor_ranking_section") as vendors,
            mock.patch("apps.reports.services.product_ranking_section") as products,
        ):
            response = dashboard_response(administrador)

        vendors.assert_not_called()
        products.assert_not_called()
        body = screen_markup(response)
        assert "vendor-ranking-section" not in body
        assert "product-ranking-section" not in body
