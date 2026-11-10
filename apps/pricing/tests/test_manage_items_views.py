"""Tests for the price grid of a PriceList (pricing:manage_items).

This is the deep screen of the Price lists module (ADR 0009, ticket 05): the
only place where ``PriceListItem`` rows are created, edited and removed. The
grid is driven entirely by the query string (``q``, ``include_inactive``,
``page``) and every row is a fixed Product holding a single price, so the POST
handler answers with just that row's ``<tr>`` and never re-renders the page.

These tests assert over the HTTP seam, i.e. what the browser receives: the
shell placement and the ``price_lists.manage_items`` gate on both verbs, the product
filters and the local "Sin precio en esta lista" notice (no fallback
resolution is ever shown), the single-form-per-row contract, the create /
update / remove paths routed through the domain services with their audit
rows, the inline rejection of fractional and below-minimum prices with the
submitted value preserved, the no-op of an empty submission, the idempotent
removal, the ``400`` / ``404`` endpoint contract and the ``data-confirm-*``
contract of the removal trigger. No JavaScript is executed here.

``PriceListItemFactory`` and ``ProductFactory`` are imported from the app that
owns each model (AGENTS.md section 11); the ``price_lists.view`` holder is
built on the fly with ``http_auth._admin_with`` because the gate is under
test here, which the shared ``administrador`` role fixture cannot express.
"""

import re
from uuid import uuid4

import pytest
from django.test import Client as DjangoTestClient
from django.urls import reverse

from apps.accounts.models import User
from apps.audit.models import AuditLog
from apps.pricing.models import MIN_PRICE, PriceList, PriceListItem
from apps.pricing.services import add_pricelist_item
from apps.pricing.tests.factories import PriceListFactory, PriceListItemFactory
from apps.pricing.tests.http_auth import _admin_with, _login
from apps.products.models import Product
from apps.products.tests.factories import ProductFactory

pytestmark = pytest.mark.django_db

NO_PRICE_NOTICE = "Sin precio en esta lista"
SAVED_FLASH = "✓ Precio actualizado"
CREATED_FLASH = "✓ Precio asignado"
REMOVED_FLASH = "✓ Precio eliminado"
PAGE_TITLE = "Gestionar precios"
REMOVE_FIELD = 'data-confirm-field-action="remove_price"'


def _grid_url(price_list: PriceList) -> str:
    return reverse("pricing:manage_items", args=[price_list.pk])


def _grid(*codenames: str) -> str:
    """Return the page content for a holder of exactly ``codenames``."""
    return _grid_page(PriceListFactory(), *codenames)


def _grid_page(price_list: PriceList, *codenames: str, **query: str) -> str:
    """Return the page content of one list's grid for a holder of ``codenames``."""
    params = "&".join(f"{key}={value}" for key, value in query.items())
    url = _grid_url(price_list)
    response = _login(_admin_with(*codenames)).get(f"{url}?{params}" if params else url)
    assert response.status_code == 200
    return response.content.decode()


def _post_row(
    http: DjangoTestClient,
    price_list: PriceList,
    *,
    product: Product | None = None,
    action: str | None = "save",
    price: str | None = None,
    product_id: str | None = None,
    raw: str | None = None,
):
    """POST one grid row and return the response.

    ``action`` and ``price`` are omitted from the body when ``None`` so a test
    can exercise a submission that genuinely lacks them; ``raw`` bypasses the
    helper entirely for the one test that needs a malformed identifier.
    """
    body: dict[str, str] = {}
    if action is not None:
        body["action"] = action
    if price is not None:
        body["price"] = price
    if product_id is not None:
        body["product_id"] = product_id
    elif product is not None:
        body["product_id"] = str(product.pk)
    else:
        body["product_id"] = str(ProductFactory().pk)
    if raw is not None:
        return http.post(_grid_url(price_list), raw)
    return http.post(_grid_url(price_list), body)


def _admin_http() -> DjangoTestClient:
    """Return an HTTP client for a holder of ``price_lists.manage_items``."""
    return _login(_admin_with("price_lists.manage_items"))


_ROW_ID_RE = re.compile(r'id="(price-list-item-row-[0-9a-f-]+)"')


def _row_ids(content: str) -> list[str]:
    """Return the ``id`` of every product row present in ``content``, in order."""
    return _ROW_ID_RE.findall(content)


def _row_markup(content: str, product: Product) -> str:
    """Return the rendered ``<tr>`` of one product, isolated from the page.

    Row-level rules (the local notice, the inline error, the preserved value,
    the removal trigger) must be asserted per row: the grid is a table whose
    rows are independent, and the submitted price of one row must never be
    observable in another.
    """
    marker = f'id="price-list-item-row-{product.pk}"'
    start = content.rindex("<tr", 0, content.index(marker))
    end = content.find("<tr", start + 1)
    if end == -1:
        end = content.index("</tbody>", start)
    return content[start:end]


class TestScreenPlacement:
    """The grid lives in the shell, on the module's own sidebar item."""

    def test_manage_items_holder_reaches_the_grid_inside_the_shell(self) -> None:
        content = _grid("price_lists.manage_items")

        assert 'class="shell-sidebar' in content
        assert 'class="shell-header' in content
        assert content.count("<main") == 1

    def test_view_only_holder_is_forbidden(self) -> None:
        http = _login(_admin_with("price_lists.view"))

        assert http.get(_grid_url(PriceListFactory())).status_code == 403

    def test_user_without_any_catalog_permission_is_forbidden(self) -> None:
        http = _login(_admin_with())

        assert http.get(_grid_url(PriceListFactory())).status_code == 403

    def test_anonymous_redirects_to_login(self) -> None:
        response = DjangoTestClient().get(_grid_url(PriceListFactory()))

        assert response.status_code == 302
        assert "/login/" in response.url

    def test_post_is_gated_by_the_same_permission(self) -> None:
        price_list = PriceListFactory()
        product = ProductFactory()

        response = _post_row(
            _login(_admin_with("price_lists.view")),
            price_list,
            product=product,
            price="2000",
        )

        assert response.status_code == 403
        assert not PriceListItem.objects.exists()

    def test_page_declares_active_nav_and_page_title(self) -> None:
        content = _grid("price_lists.manage_items")

        assert 'data-active-nav="pricing:admin_list"' in content
        assert f'data-page-title="{PAGE_TITLE}"' in content

    def test_heading_names_the_price_list(self) -> None:
        price_list = PriceListFactory(name="Lista Mayorista")
        response = _login(_admin_with("price_lists.manage_items")).get(
            _grid_url(price_list)
        )

        assert response.status_code == 200
        assert "Lista Mayorista" in response.content.decode()

    def test_unknown_price_list_is_not_found(self) -> None:
        http = _admin_http()

        assert (
            http.get(reverse("pricing:manage_items", args=[uuid4()])).status_code == 404
        )
        assert (
            http.post(
                reverse("pricing:manage_items", args=[uuid4()]),
                {"action": "save", "product_id": str(uuid4()), "price": "2000"},
            ).status_code
            == 404
        )

    def test_inactive_price_list_remains_manageable(self) -> None:
        price_list = PriceListFactory(is_active=False)
        ProductFactory(name="Papa Packaging 45 g")

        response = _login(_admin_with("price_lists.manage_items")).get(
            _grid_url(price_list)
        )

        assert response.status_code == 200
        assert "Papa Packaging 45 g" in response.content.decode()

    def test_detail_screen_links_to_the_grid(self) -> None:
        price_list = PriceListFactory()
        response = _login(_admin_with("price_lists.update", "price_lists.view")).get(
            reverse("pricing:detail", args=[price_list.pk])
        )

        assert _grid_url(price_list) in response.content.decode()


class TestProductFilters:
    """The grid is a Product query, not a PriceListItem query."""

    def test_active_products_are_listed(self) -> None:
        ProductFactory(name="Papa Packaging 45 g")
        ProductFactory(name="Papa Packaging 90 g", is_active=False)

        content = _grid("price_lists.manage_items")

        assert "Papa Packaging 45 g" in content
        assert "Papa Packaging 90 g" not in content

    def test_include_inactive_reveals_deactivated_products(self) -> None:
        ProductFactory(name="Papa Packaging 90 g", is_active=False)
        price_list = PriceListFactory()

        response = _login(_admin_with("price_lists.manage_items")).get(
            f"{_grid_url(price_list)}?include_inactive=1"
        )

        assert response.status_code == 200
        assert "Papa Packaging 90 g" in response.content.decode()

    def test_inactive_product_is_marked_in_its_row(self) -> None:
        product = ProductFactory(name="Papa Packaging 90 g", is_active=False)
        price_list = PriceListFactory()
        response = _login(_admin_with("price_lists.manage_items")).get(
            f"{_grid_url(price_list)}?include_inactive=1"
        )

        row = _row_markup(response.content.decode(), product)

        assert "Inactivo" in row
        assert 'name="price"' in row
        assert 'value=""' in row
        assert NO_PRICE_NOTICE in row

    def test_products_are_ordered_by_name(self) -> None:
        for name in ("Papa Teens", "Papa BBQ", "Papa Premium"):
            ProductFactory(name=name)

        content = _grid("price_lists.manage_items")

        assert content.index("Papa BBQ") < content.index("Papa Premium")
        assert content.index("Papa Premium") < content.index("Papa Teens")

    def test_search_matches_name_or_code(self) -> None:
        ProductFactory(name="Papa Packaging 45 g", code="PP-045")
        ProductFactory(name="TostadoresClassic", code="TC-100")
        price_list = PriceListFactory()

        response = _login(_admin_with("price_lists.manage_items")).get(
            f"{_grid_url(price_list)}?q=pp-045"
        )

        content = response.content.decode()
        assert "Papa Packaging 45 g" in content
        assert "TostadoresClassic" not in content

    def test_search_tokens_are_combined_with_and(self) -> None:
        ProductFactory(name="Papa Packaging 45 g", code="PP-045")
        ProductFactory(name="Papa Packaging 90 g", code="PP-090")
        price_list = PriceListFactory()

        response = _login(_admin_with("price_lists.manage_items")).get(
            f"{_grid_url(price_list)}?q=papa+90"
        )

        content = response.content.decode()
        assert "Papa Packaging 90 g" in content
        assert "Papa Packaging 45 g" not in content

    def test_search_is_case_insensitive(self) -> None:
        ProductFactory(name="Papa Packaging 45 g", code="PP-045")
        ProductFactory(name="TostadoresClassic", code="TC-100")
        price_list = PriceListFactory()

        response = _login(_admin_with("price_lists.manage_items")).get(
            f"{_grid_url(price_list)}?q=TOSTADORES"
        )

        content = response.content.decode()
        assert "TostadoresClassic" in content
        assert "Papa Packaging 45 g" not in content

    def test_search_input_carries_the_typed_text(self) -> None:
        price_list = PriceListFactory()
        response = _login(_admin_with("price_lists.manage_items")).get(
            f"{_grid_url(price_list)}?q=papa"
        )

        assert 'value="papa"' in response.content.decode()

    def test_grid_paginates_at_ten_rows(self) -> None:
        for index in range(12):
            ProductFactory(name=f"Papa {index:02d}")
        price_list = PriceListFactory()

        response = _login(_admin_with("price_lists.manage_items")).get(
            f"{_grid_url(price_list)}?include_inactive=1"
        )

        content = response.content.decode()
        assert content.count('id="price-list-item-row-') == 10
        assert "page=2" in content

    def test_second_page_holds_the_remaining_rows(self) -> None:
        for index in range(12):
            ProductFactory(name=f"Papa {index:02d}")
        price_list = PriceListFactory()

        response = _login(_admin_with("price_lists.manage_items")).get(
            f"{_grid_url(price_list)}?page=2"
        )

        content = response.content.decode()
        assert content.count('id="price-list-item-row-') == 2
        assert "Papa 11" in content
        assert "Papa 00" not in content

    def test_pagination_links_preserve_filters(self) -> None:
        for index in range(12):
            ProductFactory(name=f"Papa {index:02d}")
        price_list = PriceListFactory()

        response = _login(_admin_with("price_lists.manage_items")).get(
            f"{_grid_url(price_list)}?q=papa&include_inactive=1"
        )

        content = response.content.decode()
        assert "q=papa" in content
        assert "include_inactive=1" in content

    def test_out_of_range_page_falls_back_to_the_last_page(self) -> None:
        for index in range(12):
            ProductFactory(name=f"Papa {index:02d}")
        price_list = PriceListFactory()

        response = _login(_admin_with("price_lists.manage_items")).get(
            f"{_grid_url(price_list)}?page=99"
        )

        assert response.status_code == 200
        assert "Papa 11" in response.content.decode()

    def test_live_search_swaps_only_the_grid_body(self) -> None:
        price_list = PriceListFactory()

        content = _grid_page(price_list, "price_lists.manage_items")

        assert f'hx-get="{_grid_url(price_list)}"' in content
        assert 'hx-select="#price-list-item-rows"' in content
        assert 'hx-target="#price-list-item-rows"' in content
        assert "changed delay:300ms" in content

    def test_live_search_carries_the_toggle_and_leaves_the_page_behind(
        self,
    ) -> None:
        """A keystroke re-filters from the first page, keeping the toggle.

        The search form mirrors the toggle in a hidden field and never carries a
        page, so a search cannot land the Administrator on page 7 of a narrowed
        result with nothing to show.
        """
        price_list = PriceListFactory()

        content = _grid_page(
            price_list,
            "price_lists.manage_items",
            q="papa",
            include_inactive="1",
            page="3",
        )

        assert '<input type="hidden" name="include_inactive" value="1">' in content
        assert 'name="page"' not in content

    def test_filter_controls_should_share_center_alignment_and_action_group(
        self,
    ) -> None:
        price_list = PriceListFactory()

        content = _grid_page(price_list, "price_lists.manage_items")

        assert 'class="flex flex-wrap items-center gap-3"' in content
        assert (
            '<label class="flex items-center gap-2 text-sm font-medium text-gray-700">'
            in content
        )
        assert '<div class="ml-auto flex items-center gap-2">' in content

    def test_empty_catalog_reports_no_products(self) -> None:
        content = _grid("price_lists.manage_items")

        assert "Aún no hay productos en el catálogo" in content
        assert 'id="price-list-item-row-' not in content

    def test_search_without_matches_reports_no_results(self) -> None:
        ProductFactory(name="Papa Packaging 45 g")
        price_list = PriceListFactory()

        response = _login(_admin_with("price_lists.manage_items")).get(
            f"{_grid_url(price_list)}?q=zzz"
        )

        content = response.content.decode()
        assert "No hay productos que coincidan" in content
        assert "Papa Packaging 45 g" not in content

    def test_empty_grid_offers_the_toggle_that_hides_the_only_product(
        self,
    ) -> None:
        """Clearing the filters alone cannot reveal a deactivated product."""
        ProductFactory(name="Papa Packaging 45 g", is_active=False)
        price_list = PriceListFactory()

        response = _login(_admin_with("price_lists.manage_items")).get(
            _grid_url(price_list)
        )

        content = response.content.decode()
        assert "No hay productos que coincidan" in content
        assert f'href="{_grid_url(price_list)}?include_inactive=1"' in content

    def test_empty_grid_does_not_offer_the_toggle_when_it_is_already_on(
        self,
    ) -> None:
        ProductFactory(name="Papa Packaging 45 g")
        price_list = PriceListFactory()

        content = _grid_page(
            price_list, "price_lists.manage_items", q="zzz", include_inactive="1"
        )

        assert "No hay productos que coincidan" in content
        assert "Ver productos inactivos" not in content

    def test_columns_are_fixed_and_not_sortable(self) -> None:
        ProductFactory()
        content = _grid("price_lists.manage_items")

        for column in ("Producto", "Código", "Estado", "Precio (COP)", "Acciones"):
            assert column in content
        assert "hx-sort" not in content
        assert "aria-sort" not in content

    def test_grid_does_not_offer_bulk_or_multi_product_input(self) -> None:
        product = ProductFactory()
        price_list = PriceListFactory()
        PriceListItemFactory(price_list=price_list, product=product)
        response = _login(_admin_with("price_lists.manage_items")).get(
            _grid_url(price_list)
        )

        content = response.content.decode()
        assert "<select" not in content
        assert 'name="product_ids"' not in content

    def test_grid_does_not_show_the_active_quota(self) -> None:
        """The quota is a creation rule (ticket 06), not a property of a list."""
        content = _grid("price_lists.manage_items")

        assert "listas de precios activas" not in content
        assert "de 5" not in content


class TestRowSemantics:
    """One row per Product, holding at most one price for this list."""

    def test_row_is_a_single_form_for_one_product(self) -> None:
        product = ProductFactory()
        price_list = PriceListFactory()
        PriceListItemFactory(price_list=price_list, product=product)
        response = _login(_admin_with("price_lists.manage_items")).get(
            _grid_url(price_list)
        )

        row = _row_markup(response.content.decode(), product)
        assert row.count("<form") == 1
        assert f'value="{product.pk}"' in row
        assert f'hx-target="#price-list-item-row-{product.pk}"' in row

    def test_row_form_does_not_inherit_the_shell_select(self) -> None:
        """The row's own swap must not be filtered by the shell's ``hx-select``.

        The Application Shell boosts every request with
        ``hx-select="#main-content"`` so a navigation swaps the main region
        instead of the whole document. A row swap answers with a bare ``<tr>``,
        which contains no ``#main-content`` at all: an inherited select would
        match nothing and swap the row *away* - a vanishing row that looks like
        the save went through, whether it did or not. The row therefore states
        its own selection, the same disinheritance the shared dialog uses.
        """
        product = ProductFactory()
        price_list = PriceListFactory()

        content = _grid_page(price_list, "price_lists.manage_items")

        assert 'hx-select="unset"' in _row_markup(content, product)

    def test_row_shows_the_current_price(self) -> None:
        product = ProductFactory()
        price_list = PriceListFactory()
        PriceListItemFactory(price_list=price_list, product=product, price=2450)
        response = _login(_admin_with("price_lists.manage_items")).get(
            _grid_url(price_list)
        )

        assert 'value="2450"' in _row_markup(response.content.decode(), product)

    def test_row_without_price_is_marked_locally(self) -> None:
        product = ProductFactory()
        price_list = PriceListFactory()
        response = _login(_admin_with("price_lists.manage_items")).get(
            _grid_url(price_list)
        )

        row = _row_markup(response.content.decode(), product)
        assert NO_PRICE_NOTICE in row
        assert 'value=""' in row
        assert "COP" not in row

    def test_row_without_price_says_nothing_about_the_default_list(self) -> None:
        """The grid never resolves or explains a fallback price."""
        product = ProductFactory()
        price_list = PriceListFactory()
        default_list = PriceList.objects.get(is_default=True)
        PriceListItemFactory(price_list=default_list, product=product, price=9999)
        response = _login(_admin_with("price_lists.manage_items")).get(
            _grid_url(price_list)
        )

        content = response.content.decode()
        row = _row_markup(content, product)
        assert "9999" not in content
        assert NO_PRICE_NOTICE in row

    def test_removal_trigger_is_offered_only_for_priced_rows(self) -> None:
        priced = ProductFactory(name="Papa 45 g")
        unpriced = ProductFactory(name="Papa 90 g")
        price_list = PriceListFactory()
        PriceListItemFactory(price_list=price_list, product=priced)
        response = _login(_admin_with("price_lists.manage_items")).get(
            _grid_url(price_list)
        )

        content = response.content.decode()
        assert "Quitar precio" in _row_markup(content, priced)
        assert "Quitar precio" not in _row_markup(content, unpriced)

    def test_every_row_offers_a_save_and_an_unpriced_row_a_create(self) -> None:
        product = ProductFactory()
        other = ProductFactory()
        price_list = PriceListFactory()
        PriceListItemFactory(price_list=price_list, product=other, price=2000)
        response = _login(_admin_with("price_lists.manage_items")).get(
            _grid_url(price_list)
        )

        content = response.content.decode()
        assert "Crear" in _row_markup(content, product)
        assert "Guardar" in _row_markup(content, other)


class TestSaveThroughServices:
    """Saving a price is a domain decision, never a template decision."""

    def test_save_should_create_the_item_and_audit_it(
        self, administrador: User
    ) -> None:
        price_list = PriceListFactory()
        product = ProductFactory()
        response = _post_row(
            _login(administrador),
            price_list,
            product=product,
            price="2000",
        )

        assert response.status_code == 200
        item = PriceListItem.objects.get(price_list=price_list, product=product)
        assert item.price == 2000
        row = AuditLog.objects.get(
            action=AuditLog.Action.PRICE_CHANGED, entity_id=item.pk
        )
        assert row.user_id == administrador.pk
        assert row.entity_type == "pricing.pricelistitem"
        assert row.old_value is None
        assert row.new_value == "2000"

    def test_save_should_update_the_item_and_audit_it(
        self, administrador: User
    ) -> None:
        price_list = PriceListFactory()
        product = ProductFactory()
        item = add_pricelist_item(price_list, product, 2000)
        response = _post_row(
            _login(administrador),
            price_list,
            product=product,
            price="2450",
        )

        assert response.status_code == 200
        item.refresh_from_db()
        assert item.price == 2450
        rows = list(
            AuditLog.objects.filter(
                action=AuditLog.Action.PRICE_CHANGED, entity_id=item.pk
            ).order_by("created_at", "id")
        )
        assert (rows[-1].old_value, rows[-1].new_value) == ("2000", "2450")

    def test_save_should_answer_with_the_row_only(self) -> None:
        price_list = PriceListFactory()
        product = ProductFactory()
        other = ProductFactory()
        response = _post_row(_admin_http(), price_list, product=product, price="2000")

        content = response.content.decode()
        assert content.count("<tr") == 1
        assert f'id="price-list-item-row-{product.pk}"' in content
        assert str(other.pk) not in content
        assert "<table" not in content
        assert "shell-sidebar" not in content

    def test_save_should_show_the_new_price_in_the_row(self) -> None:
        price_list = PriceListFactory()
        product = ProductFactory()
        response = _post_row(_admin_http(), price_list, product=product, price="2450")

        row = response.content.decode()
        assert 'value="2450"' in row
        assert CREATED_FLASH in row

    def test_new_price_should_show_creation_feedback_distinct_from_update(self) -> None:
        price_list = PriceListFactory()
        product = ProductFactory()

        row = _post_row(
            _admin_http(), price_list, product=product, price="2450"
        ).content.decode()

        assert "Precio asignado" in row
        assert "Precio actualizado" not in row
        assert 'data-price-feedback-kind="created"' in row

    def test_updated_price_should_mark_feedback_as_update(self) -> None:
        price_list = PriceListFactory()
        product = ProductFactory()
        PriceListItemFactory(price_list=price_list, product=product, price=2000)

        row = _post_row(
            _admin_http(), price_list, product=product, price="2450"
        ).content.decode()

        assert "Precio actualizado" in row
        assert 'data-price-feedback-kind="updated"' in row

    def test_price_input_supports_visual_thousands_format_without_sending_separators(
        self,
    ) -> None:
        price_list = PriceListFactory()
        product = ProductFactory()

        row = _post_row(
            _admin_http(), price_list, product=product, price="2450"
        ).content.decode()

        assert "formattedPrice: '2450'" in row
        assert '@input="formatPrice($event.target.value)"' in row
        assert 'name="price"' in row
        assert "data-price-submit-clean" in row
        assert 'inputmode="numeric"' in row

    def test_price_grid_uses_stable_columns_and_wraps_feedback(self) -> None:
        price_list = PriceListFactory()
        ProductFactory(name="Producto de prueba")

        content = (
            _admin_http()
            .get(reverse("pricing:manage_items", args=[price_list.pk]))
            .content.decode()
        )

        assert "table-fixed" in content
        assert "<colgroup>" in content
        assert "break-words" in content

    def test_non_integer_error_does_not_echo_an_arbitrary_submitted_value(self) -> None:
        price_list = PriceListFactory()
        product = ProductFactory()
        submitted = "x" * 300

        row = _post_row(
            _admin_http(), price_list, product=product, price=submitted
        ).content.decode()

        assert "El precio debe ser un número entero de pesos (COP)." in row
        assert f"Se recibió: {submitted}" not in row

    def test_saved_row_keeps_a_removal_trigger(self) -> None:
        price_list = PriceListFactory()
        product = ProductFactory()
        response = _post_row(_admin_http(), price_list, product=product, price="2000")

        assert "Quitar precio" in response.content.decode()

    def test_empty_submission_should_be_a_no_op(self) -> None:
        price_list = PriceListFactory()
        product = ProductFactory()
        response = _post_row(_admin_http(), price_list, product=product, price="")

        assert response.status_code == 200
        assert not PriceListItem.objects.exists()
        content = response.content.decode()
        assert NO_PRICE_NOTICE in content
        assert SAVED_FLASH not in content

    def test_empty_submission_should_not_delete_an_existing_price(self) -> None:
        price_list = PriceListFactory()
        product = ProductFactory()
        PriceListItemFactory(price_list=price_list, product=product, price=2000)
        response = _post_row(_admin_http(), price_list, product=product, price="")

        assert response.status_code == 200
        assert PriceListItem.objects.get().price == 2000
        assert "2000" in response.content.decode()

    def test_missing_action_should_be_treated_as_save(self) -> None:
        price_list = PriceListFactory()
        product = ProductFactory()
        response = _post_row(
            _admin_http(), price_list, product=product, action=None, price="2000"
        )

        assert response.status_code == 200
        assert PriceListItem.objects.get().price == 2000

    def test_unchanged_price_should_not_emit_a_second_audit_row(self) -> None:
        price_list = PriceListFactory()
        product = ProductFactory()
        PriceListItemFactory(price_list=price_list, product=product, price=2000)
        response = _post_row(_admin_http(), price_list, product=product, price="2000")

        assert response.status_code == 200
        assert AuditLog.objects.count() == 0

    def test_deactivated_product_can_be_priced(self) -> None:
        """A product hidden from new sales is still a catalog row."""
        price_list = PriceListFactory()
        product = ProductFactory(is_active=False)
        response = _post_row(_admin_http(), price_list, product=product, price="2000")

        assert response.status_code == 200
        assert PriceListItem.objects.get(price_list=price_list, product=product)

    def test_product_of_another_list_is_untouched(self) -> None:
        price_list = PriceListFactory()
        product = ProductFactory()
        response = _post_row(_admin_http(), price_list, product=product, price="2000")

        assert response.status_code == 200
        assert PriceListItem.objects.filter(price_list=price_list).count() == 1


class TestRejectedPrices:
    """Price rules belong to the service; the row presents their message."""

    def test_fractional_price_should_be_rejected_inline(self) -> None:
        price_list = PriceListFactory()
        product = ProductFactory()
        response = _post_row(
            _admin_http(), price_list, product=product, price="1250.50"
        )

        assert response.status_code == 200
        content = response.content.decode()
        assert "número entero de pesos" in content
        assert not PriceListItem.objects.exists()

    def test_below_minimum_price_should_be_rejected_inline(self) -> None:
        price_list = PriceListFactory()
        product = ProductFactory()
        response = _post_row(
            _admin_http(), price_list, product=product, price=str(MIN_PRICE - 1)
        )

        assert response.status_code == 200
        content = response.content.decode()
        assert "Precio mínimo: " in content
        assert not PriceListItem.objects.exists()

    def test_minimum_price_should_be_accepted(self) -> None:
        price_list = PriceListFactory()
        product = ProductFactory()
        response = _post_row(
            _admin_http(), price_list, product=product, price=str(MIN_PRICE)
        )

        assert response.status_code == 200
        assert PriceListItem.objects.get().price == MIN_PRICE

    def test_rejected_price_should_preserve_the_submitted_value(self) -> None:
        price_list = PriceListFactory()
        product = ProductFactory()
        response = _post_row(
            _admin_http(), price_list, product=product, price="1250.50"
        )

        content = response.content.decode()
        assert 'value="1250.50"' in content
        assert SAVED_FLASH not in content

    def test_rejected_price_should_keep_the_existing_price(self) -> None:
        price_list = PriceListFactory()
        product = ProductFactory()
        PriceListItemFactory(price_list=price_list, product=product, price=2000)
        response = _post_row(_admin_http(), price_list, product=product, price="999.99")

        assert response.status_code == 200
        assert PriceListItem.objects.get().price == 2000
        assert 'value="999.99"' in response.content.decode()

    def test_rejection_should_be_localized_to_the_row(self) -> None:
        """A price problem is row-level feedback, never a page-level error."""
        price_list = PriceListFactory()
        product = ProductFactory()
        other = ProductFactory()
        response = _post_row(_admin_http(), price_list, product=product, price="abc")

        content = response.content.decode()
        assert "<tr" in content
        assert str(other.pk) not in content
        assert "alert" not in content.split("<tr")[0]

    def test_rejected_row_survives_the_swap_on_both_paths(self) -> None:
        """Neither an accepted nor a rejected save may empty the swap.

        The two paths answer with the same shape - one ``<tr>`` - so the thing
        that decides whether the row stays on screen is not which branch ran
        but whether the fragment the browser receives is still selectable. This
        pins that: the response *is* the row, and it carries no
        ``#main-content``, which is exactly the condition under which an
        inherited ``hx-select`` would have filtered it to nothing and taken the
        row off the screen (see ``test_row_form_does_not_inherit_the_shell_select``).
        """
        price_list = PriceListFactory()
        product = ProductFactory()

        rejected = _post_row(_admin_http(), price_list, product=product, price="30")
        rejected_row = rejected.content.decode()

        assert rejected.status_code == 200
        assert f'<tr id="price-list-item-row-{product.pk}"' in rejected_row
        assert "#main-content" not in rejected_row
        assert "Sin precio en esta lista" in rejected_row
        assert 'value="30"' in rejected_row
        assert 'role="alert"' in rejected_row
        assert not PriceListItem.objects.exists()

        # Correcting the number on the very same row then succeeds, and the row
        # that comes back is still the whole fragment.
        accepted = _post_row(_admin_http(), price_list, product=product, price="50")
        accepted_row = accepted.content.decode()

        assert accepted.status_code == 200
        assert f'<tr id="price-list-item-row-{product.pk}"' in accepted_row
        assert "#main-content" not in accepted_row
        assert 'value="50"' in accepted_row
        assert "alert" not in accepted_row
        assert PriceListItem.objects.get().price == 50

    def test_duplicate_price_should_be_reported_in_the_row(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The unique-constraint race surfaces as the service's message.

        The grid decides create-vs-update from the row it rendered, so the
        duplicate rule is only reachable when a concurrent submission wins the
        race after that read. The rule itself is covered by the domain suite;
        what the view owns is presenting any domain error inline, which is what
        this asserts - with the winner simulated, so the stored price is the
        one the race left behind and the input keeps what was typed.
        """
        from apps.pricing.services import add_pricelist_item as real_add

        price_list = PriceListFactory()
        product = ProductFactory()
        http = _admin_http()

        def _racing_add(price_list, product, price, *, actor=None):
            real_add(price_list, product, 9999, actor=actor)
            return real_add(price_list, product, price, actor=actor)

        monkeypatch.setattr("apps.pricing.views.add_pricelist_item", _racing_add)
        response = _post_row(http, price_list, product=product, price="3000")

        assert response.status_code == 200
        content = response.content.decode()
        assert "ya tiene un precio en la lista" in content
        assert PriceListItem.objects.get().price == 9999
        assert 'value="3000"' in content


class TestRemovePrice:
    """Removal is confirmed through the one shared dialog, then audited."""

    def test_trigger_uses_the_shared_modal_contract(self) -> None:
        product = ProductFactory()
        price_list = PriceListFactory()
        PriceListItemFactory(price_list=price_list, product=product, price=2000)
        response = _login(_admin_with("price_lists.manage_items")).get(
            _grid_url(price_list)
        )

        row = _row_markup(response.content.decode(), product)
        assert "data-confirm-open" in row
        assert f'data-confirm-url="{_grid_url(price_list)}"' in row
        assert f'data-confirm-target="#price-list-item-row-{product.pk}"' in row
        assert 'data-confirm-mode="htmx"' in row
        assert 'data-confirm-method="POST"' in row
        assert 'data-confirm-tone="danger"' in row
        assert REMOVE_FIELD in row
        assert f'data-confirm-field-product_id="{product.pk}"' in row

    def test_trigger_uses_price_list_name_in_its_own_body(self) -> None:
        product = ProductFactory()
        price_list = PriceListFactory(name="Lista Mayorista")
        PriceListItemFactory(price_list=price_list, product=product)
        response = _login(_admin_with("price_lists.manage_items")).get(
            _grid_url(price_list)
        )

        row = _row_markup(response.content.decode(), product)
        assert 'data-confirm-title="Quitar precio"' in row
        assert 'data-confirm-entity="Papa' in row
        assert (
            'data-confirm-body="El producto quedará sin precio en esta lista."' in row
        )
        assert "Lista Mayorista" not in row.split('data-confirm-body="')[1][:200]

    def test_grid_does_not_add_a_second_confirmation(self) -> None:
        product = ProductFactory()
        price_list = PriceListFactory()
        PriceListItemFactory(price_list=price_list, product=product)
        response = _login(_admin_with("price_lists.manage_items")).get(
            _grid_url(price_list)
        )

        content = response.content.decode()
        assert "data-confirm-open" in _row_markup(content, product)
        assert content.count('id="status-modal"') == 1
        assert "hx-confirm" not in content
        assert "window.confirm" not in content

    def test_dialog_stays_available_when_the_grid_has_no_priced_row(self) -> None:
        """The include is unconditional here, and that is the safe direction.

        Unlike the list and the detail screen - where the dialog follows a
        permission - this one follows neither a permission nor a row: the screen
        is gated by ``price_lists.manage_items`` on both verbs, so every row that can
        carry a removal trigger can also open the dialog. A grid whose rows
        happen to carry none (empty catalog, or a search that matches nothing)
        therefore still ships the dialog: an unused dialog is inert, while a
        dialog gated on the current page contents would go missing the moment a
        search brought a priced row back - a dead button, the direction that is
        never acceptable.
        """
        Product.objects.all().delete()
        price_list = PriceListFactory()

        content = _grid_page(price_list, "price_lists.manage_items")

        assert NO_PRICE_NOTICE not in content
        assert content.count('id="status-modal"') == 1

    def test_every_removal_trigger_can_open_the_included_dialog(self) -> None:
        products = [ProductFactory() for _ in range(3)]
        price_list = PriceListFactory()
        for product in products:
            PriceListItemFactory(price_list=price_list, product=product)

        content = _grid_page(price_list, "price_lists.manage_items")

        assert content.count('id="status-modal"') == 1
        for product in products:
            assert "data-confirm-open" in _row_markup(content, product)

    def test_remove_should_delete_the_item_and_audit_it(
        self, administrador: User
    ) -> None:
        price_list = PriceListFactory()
        product = ProductFactory()
        item = add_pricelist_item(price_list, product, 2000)
        item_id = item.pk
        response = _post_row(
            _login(administrador),
            price_list,
            product=product,
            action="remove_price",
        )

        assert response.status_code == 200
        assert not PriceListItem.objects.exists()
        row = AuditLog.objects.get(
            action=AuditLog.Action.PRICE_CHANGED,
            entity_id=item_id,
            new_value__isnull=True,
        )
        assert row.user_id == administrador.pk
        assert row.old_value == "2000"
        assert row.new_value is None

    def test_remove_should_answer_with_the_row_only(self) -> None:
        price_list = PriceListFactory()
        product = ProductFactory()
        PriceListItemFactory(price_list=price_list, product=product)
        other = ProductFactory()
        response = _post_row(
            _admin_http(), price_list, product=product, action="remove_price"
        )

        content = response.content.decode()
        assert content.count("<tr") == 1
        assert str(other.pk) not in content
        assert "<table" not in content

    def test_remove_should_show_the_local_notice_and_a_flash(self) -> None:
        price_list = PriceListFactory()
        product = ProductFactory()
        PriceListItemFactory(price_list=price_list, product=product, price=2000)
        response = _post_row(
            _admin_http(), price_list, product=product, action="remove_price"
        )

        content = response.content.decode()
        assert NO_PRICE_NOTICE in content
        assert REMOVED_FLASH in content
        assert "Quitar precio" not in content

    def test_remove_without_a_price_should_be_a_no_op(self) -> None:
        price_list = PriceListFactory()
        product = ProductFactory()
        response = _post_row(
            _admin_http(), price_list, product=product, action="remove_price"
        )

        assert response.status_code == 200
        assert not AuditLog.objects.exists()
        assert REMOVED_FLASH not in response.content.decode()

    def test_remove_should_not_touch_other_lists(self) -> None:
        price_list = PriceListFactory()
        other = PriceListFactory()
        product = ProductFactory()
        add_pricelist_item(price_list, product, 2000)
        add_pricelist_item(other, product, 3000)
        response = _post_row(
            _admin_http(), price_list, product=product, action="remove_price"
        )

        assert response.status_code == 200
        assert PriceListItem.objects.get(price_list=other).price == 3000

    def test_remove_of_a_foreign_product_is_not_found(self) -> None:
        price_list = PriceListFactory()
        response = _post_row(
            _admin_http(),
            price_list,
            product_id=str(uuid4()),
            action="remove_price",
        )

        assert response.status_code == 404


class TestEndpointContract:
    """A malformed row submission is a 400, not a silent success."""

    def test_unknown_action_should_be_bad_request(self) -> None:
        price_list = PriceListFactory()
        product = ProductFactory()
        response = _post_row(
            _admin_http(), price_list, product=product, action="delete_all"
        )

        assert response.status_code == 400
        assert not PriceListItem.objects.exists()

    def test_missing_product_id_should_be_bad_request(self) -> None:
        price_list = PriceListFactory()
        response = _post_row(
            _admin_http(), price_list, product_id="", action="save", price="2000"
        )

        assert response.status_code == 400

    def test_malformed_product_id_should_be_bad_request(self) -> None:
        price_list = PriceListFactory()
        response = _post_row(
            _admin_http(), price_list, product_id="not-a-uuid", action="save"
        )

        assert response.status_code == 400

    def test_unknown_product_should_be_not_found(self) -> None:
        price_list = PriceListFactory()
        response = _post_row(
            _admin_http(), price_list, product_id=str(uuid4()), action="save"
        )

        assert response.status_code == 404


class TestRowIsolation:
    """One row's submission never disturbs its neighbours."""

    def test_submit_should_not_rerender_the_page(self) -> None:
        price_list = PriceListFactory()
        product = ProductFactory()
        response = _post_row(_admin_http(), price_list, product=product, price="2000")

        content = response.content.decode()
        for chrome in ("Buscar", "Incluir productos inactivos", "data-nav-name"):
            assert chrome not in content

    def test_submit_should_leave_the_other_rows_untouched(self) -> None:
        price_list = PriceListFactory()
        target = ProductFactory()
        neighbour = ProductFactory()
        add_pricelist_item(price_list, neighbour, 3000)
        response = _post_row(_admin_http(), price_list, product=target, price="2000")

        content = response.content.decode()
        assert str(neighbour.pk) not in content
        assert (
            PriceListItem.objects.get(price_list=price_list, product=neighbour).price
            == 3000
        )

    def test_page_state_survives_a_submission(self) -> None:
        for index in range(12):
            ProductFactory(name=f"Papa {index:02d}")
        price_list = PriceListFactory()
        product = Product.objects.order_by("name")[11]
        http = _admin_http()
        _post_row(http, price_list, product=product, price="2000")

        response = http.get(f"{_grid_url(price_list)}?page=2")

        assert response.status_code == 200
        content = response.content.decode()
        assert "Papa 11" in content
        assert 'value="2000"' in content

    def test_rows_are_addressable_by_product_id(self) -> None:
        products = [ProductFactory(name=f"Papa {index}") for index in range(3)]
        price_list = PriceListFactory()
        response = _login(_admin_with("price_lists.manage_items")).get(
            _grid_url(price_list)
        )

        content = response.content.decode()
        for product in products:
            assert f'id="price-list-item-row-{product.pk}"' in content
        assert _row_ids(content) == [
            f"price-list-item-row-{product.pk}" for product in products
        ]


class TestCanonicalStateRoundTrip:
    """The grid state survives a link, and nothing else leaks into the URL."""

    def test_state_round_trips_through_a_filtered_page(self) -> None:
        product = ProductFactory(name="Papa 45 g", code="PP-045")
        ProductFactory(name="Papa 90 g", code="PP-090")
        ProductFactory(name="Papa 150 g", code="PP-150", is_active=False)
        price_list = PriceListFactory()
        add_pricelist_item(price_list, product, 2000)
        http = _login(_admin_with("price_lists.manage_items"))

        content = http.get(
            f"{_grid_url(price_list)}?q=pp-045&include_inactive=1"
        ).content.decode()

        assert 'value="papa"' not in content
        assert 'value="pp-045"' in content
        assert "Papa 90 g" not in content
        assert "Papa 150 g" not in content
        assert 'value="2000"' in content

    def test_unused_state_is_not_serialized(self) -> None:
        price_list = PriceListFactory()
        response = _login(_admin_with("price_lists.manage_items")).get(
            _grid_url(price_list)
        )

        content = response.content.decode()
        assert "q=" not in content.split("<main")[1]
        assert "page=" not in content.split("<main")[1]

    def test_canonical_url_ignores_a_bogus_page(self) -> None:
        price_list = PriceListFactory()
        response = _login(_admin_with("price_lists.manage_items")).get(
            f"{_grid_url(price_list)}?page=0"
        )

        assert response.status_code == 200
        assert "page=0" not in response.content.decode().split("<main")[1]


class TestUuidIdsSurviveInTemplates:
    """UUIDv7 primary keys are rendered, never truncated or coerced."""

    def test_product_uuid_is_verbatim_in_the_row(self) -> None:
        product = ProductFactory()
        price_list = PriceListFactory()
        response = _login(_admin_with("price_lists.manage_items")).get(
            _grid_url(price_list)
        )

        content = response.content.decode()
        assert f'value="{product.pk}"' in content
        assert f'id="price-list-item-row-{product.pk}"' in content

    def test_price_list_uuid_is_verbatim_in_the_form_action(self) -> None:
        price_list = PriceListFactory()
        response = _login(_admin_with("price_lists.manage_items")).get(
            _grid_url(price_list)
        )

        assert str(price_list.pk) in response.content.decode()


class TestHtmlIsWellFormed:
    """The fragment contract, checked structurally rather than by substring."""

    def test_row_is_a_single_tr_whose_form_is_inside_one_cell(
        self, administrador: User
    ) -> None:
        product = ProductFactory()
        price_list = PriceListFactory()
        response = _post_row(
            _login(administrador),
            price_list,
            product=product,
            price="2000",
        )

        content = response.content.decode().strip()
        assert content.startswith("<tr")
        assert content.endswith("</tr>")
        assert content.count("<tr") == 1
        assert content.count("</tr>") == 1
        assert content.count("<td") == content.count("</td>")
        assert content.count("<form") == 1
        assert content.count("</form>") == 1
