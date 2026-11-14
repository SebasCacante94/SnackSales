"""HTTP-seam tests for the Configurar expansion (``inventory:configure``), ticket 02.

The first row expansion of the Existencias list establishes the contract every
later panel reuses (seam S3 of ``docs/ui-specs/inventory-admin.md``): the row's
``<tr>`` becomes a pair through the results region the screen already swaps,
the filters/search/page survive the interaction, exactly one row is open at a
time, a domain rejection renders inline next to the field with no write, a
successful save is announced in the inline ``role="status"`` region, and a
non-HTMX submission falls back to a normal POST plus redirect.

The suite also pins the minimum's own seams over HTTP: ``inventory.configure``
on both the trigger and the endpoint, the activate-first refusal that never
creates a balance row, the no-op that writes nothing and says so, the single
audit row a real change emits - queryable from the Auditoria screen's
Productos module under its own action label - and the value surviving a
deactivation/reactivation cycle.
"""

from __future__ import annotations

import re
from typing import Any, cast
from urllib.parse import urlencode

import pytest
from django.test import Client
from django.urls import reverse

from apps.accounts.models import User
from apps.accounts.tests.factories import (
    AdminFactory,
    AdministratorFactory,
    VendorFactory,
)
from apps.audit.models import AuditLog
from apps.inventory.models import StockLevel
from apps.inventory.services import activate_stock_control, deactivate_stock_control
from apps.inventory.tests.http_auth import _admin_with, _login
from apps.inventory.tests.stock_list_support import (
    _CHIP_NAV_RE,
    _cells,
    _chip_counts,
    _controlled,
    _controlled_product,
    _detail_for,
    _html,
    _oob_badge,
    _row_for,
    _screen,
)
from apps.products.models import Product
from apps.products.tests.factories import ProductFactory
from tests.markup import page_body

pytestmark = pytest.mark.django_db

VIEW = "inventory.view"
CONFIGURE = "inventory.configure"

_CURRENT_PAGE_RE = re.compile(r'<span aria-current="page"[^>]*>\s*(\d+)\s*</span>')

#: The exact domain sentence ``InvalidMinimumLevelError`` carries, so a test
#: can prove the *minimum* error reached the field instead of a count one.
MINIMUM_ERROR = (
    "El mínimo de existencias debe ser un número entero mayor o igual a cero."
)

#: The inline complaint the panel renders next to the field - the same
#: ``data-field-error`` marker the movement panels use.
FIELD_ERROR_MARKER = 'data-field-error="true"'


def _panel_url(product: Product, params: dict[str, str] | None = None) -> str:
    """The expansion endpoint of ``product``, optionally carrying the list state."""
    url = reverse("inventory:configure", args=[product.pk])
    if params:
        url = f"{url}?{urlencode(params)}"
    return url


def _open_panel(
    user: User,
    product: Product,
    params: dict[str, str] | None = None,
    *,
    htmx: bool = True,
) -> str:
    """Return the rendered answer of the expansion endpoint for ``product``.

    ``htmx`` mirrors the row's own trigger, which is an HTMX request and
    therefore gets the bare results fragment; a plain browser request (the
    JS-less path) gets the whole page with the same region in it.
    """
    headers = {"HTTP_HX_REQUEST": "true"} if htmx else {}
    return _login(user).get(_panel_url(product, params), **headers).content.decode()


def _save_minimum(
    user: User,
    product: Product,
    *,
    min_level: str,
    params: dict[str, str] | None = None,
    htmx: bool = True,
) -> Any:
    """POST one minimum to the expansion endpoint, as the panel's form does.

    The return is ``Any`` because django-stubs types the test client's
    response as a private class no caller names - the same reason the audit
    suite's helpers are typed the same way.
    """
    headers = {"HTTP_HX_REQUEST": "true"} if htmx else {}
    return _login(user).post(
        _panel_url(product, params), {"min_level": min_level}, **headers
    )


def _minimum_audit_rows(product: Product) -> Any:
    """The minimum-changed audit rows recorded for ``product``."""
    return AuditLog.objects.filter(
        action=AuditLog.Action.STOCK_MINIMUM_LEVEL_CHANGED, entity_id=product.pk
    )


class TestConfigureEndpointPermissions:
    """The trigger and the endpoint are both gated on ``inventory.configure``."""

    def test_viewer_without_configure_should_be_offered_no_row_action(self) -> None:
        ProductFactory(name="Papas Clásicas")

        body = page_body(_html(_admin_with(VIEW)))

        assert "Configurar" not in body

    def test_configure_holder_should_be_offered_the_row_action(self) -> None:
        _, product = _controlled_product()

        actions = _cells(_row_for(_html(_admin_with(VIEW, CONFIGURE)), product.name))[5]

        assert "Configurar" in actions
        assert "Historial" in actions
        assert "Activar control" not in actions

    def test_configure_holder_should_not_be_offered_it_on_an_uncontrolled_row(
        self,
    ) -> None:
        ProductFactory(name="Yogur Natural")

        actions = _cells(
            _row_for(_html(_admin_with(VIEW, CONFIGURE)), "Yogur Natural")
        )[5]

        assert "Activar control" in actions
        assert "Historial" in actions
        assert "Configurar" not in actions

    def test_panel_without_configure_should_be_forbidden(self) -> None:
        _, product = _controlled_product()

        response = _login(_admin_with(VIEW)).get(_panel_url(product))

        assert response.status_code == 403

    def test_save_without_configure_should_be_forbidden_and_write_nothing(
        self,
    ) -> None:
        _, product = _controlled_product()

        response = _save_minimum(_admin_with(VIEW), product, min_level="5")

        assert response.status_code == 403
        assert StockLevel.objects.get(product=product).min_level == 0
        assert _minimum_audit_rows(product).count() == 0

    def test_anonymous_should_be_redirected_to_login(self) -> None:
        response = Client().get(_panel_url(ProductFactory()))

        assert response.status_code == 302
        assert "login" in response["Location"]

    def test_technical_superuser_should_be_redirected_to_admin(self) -> None:
        """The business routes deny the technical superuser (ADR 0014)."""
        response = _login(AdminFactory()).get(_panel_url(ProductFactory()))

        assert response.status_code == 302
        assert "/admin/" in response["Location"]

    def test_usuario_general_should_be_forbidden(self) -> None:
        response = _login(VendorFactory()).get(_panel_url(ProductFactory()))

        assert response.status_code == 403

    def test_route_is_the_agreed_one(self) -> None:
        product = ProductFactory()

        assert _panel_url(product) == f"/inventario/{product.pk}/configurar/"


class TestOpeningTheExpansion:
    """The row becomes a pair inside the results region, one row at a time."""

    @staticmethod
    def _two_products() -> tuple[User, Product, Product]:
        administrator, first = _controlled_product("Papas Clásicas", quantity=12)
        second = cast(Product, ProductFactory(name="Galletas Dulces"))
        _controlled(second, 8, actor=administrator)
        return administrator, first, second

    def test_opening_should_replace_the_row_with_a_pair(self) -> None:
        administrator, product, _ = self._two_products()

        html = _open_panel(administrator, product)

        assert _detail_for(html, product) != ""
        assert len(_cells(_row_for(html, "Papas Clásicas"))) == 6

    def test_the_trigger_should_swap_the_results_region(self) -> None:
        """The markup contract every later panel reuses (HTMX, no browser test)."""
        administrator, product, _ = self._two_products()

        row = _row_for(_html(administrator), "Papas Clásicas")

        assert f"/inventario/{product.pk}/configurar/" in row
        assert 'hx-target="#stock-results"' in row
        # The endpoint answers with the bare region, so nothing may select
        # inside it - the shell's inherited hx-select would empty the swap.
        assert 'hx-select="unset"' in row
        assert 'hx-swap="outerHTML"' in row
        # The panel URL is never pushed: a save collapses the row without a
        # redirect, and an address bar still naming the open panel would make
        # the next reload disagree with what is on screen.
        assert 'hx-push-url="false"' in row

    def test_the_panel_should_show_the_balance_at_the_moment_of_opening(self) -> None:
        administrator = cast(User, AdministratorFactory())
        product = ProductFactory(name="Papas Económicas")
        _controlled(product, 1250, actor=administrator)

        detail = _detail_for(_open_panel(administrator, product), product)

        assert "Existencia actual" in detail
        assert "1.250" in detail
        # A snapshot, never a live figure: nothing on the panel claims otherwise.
        lowered = detail.lower()
        assert "en vivo" not in lowered
        assert "tiempo real" not in lowered

    def test_the_panel_form_should_post_to_the_endpoint_with_its_list_state(
        self,
    ) -> None:
        administrator, product, _ = self._two_products()

        detail = _detail_for(
            _open_panel(administrator, product, {"q": "papas"}), product
        )

        assert f'action="/inventario/{product.pk}/configurar/?q=papas"' in detail
        assert f'hx-post="/inventario/{product.pk}/configurar/?q=papas"' in detail
        assert 'hx-target="#stock-results"' in detail
        assert 'hx-select="unset"' in detail, "the form posts to a fragment"
        # Cancelar goes back to the list, which answers with the whole page.
        assert 'hx-select="#stock-results"' in detail
        assert "csrfmiddlewaretoken" in detail
        assert 'name="min_level"' in detail
        assert "Si la existencia es igual o menor que este valor" in detail

    def test_the_minimum_field_should_guard_its_value_and_keep_the_help_gray(
        self,
    ) -> None:
        """BUG-081: the minimum shares the movement forms' integer-only guard."""
        administrator, product, _ = self._two_products()

        detail = _detail_for(_open_panel(administrator, product), product)
        input_tag = detail.split('name="min_level"', 1)[1].split(">", 1)[0]

        assert 'min="0"' in input_tag
        assert 'step="1"' in input_tag
        assert 'inputmode="numeric"' in input_tag
        assert "required" in input_tag, "an empty minimum is invalid and red"
        assert "x-on:keydown" in input_tag
        assert "x-on:paste" in input_tag
        assert "invalid:border-red-500" in input_tag
        assert "invalid:bg-red-50/40" in input_tag
        assert "focus:outline-none focus:ring-2" in input_tag
        assert "focus:border-blue-500" in input_tag
        assert "focus:ring-blue-500/20" in input_tag
        assert "invalid:focus:border-red-500" in input_tag
        assert "invalid:focus:ring-red-500/25" in input_tag
        assert "[appearance:textfield]" in input_tag
        assert "appearance-none" in input_tag
        assert 'aria-describedby="minimo-feedback"' in input_tag
        assert ':aria-invalid="invalid"' in input_tag
        assert 'x-model="value"' in input_tag
        assert 'x-data="minimumLevel()"' in detail
        assert 'x-on:submit="if (blocked) $event.preventDefault()"' in detail
        assert ':disabled="blocked"' in detail
        assert 'id="minimo-feedback"' in detail
        assert 'class="mt-1 text-xs text-gray-500"' in detail
        assert "Ingresa un número entero igual o mayor a 0." in detail

    def test_switching_to_configure_should_keep_the_minimum_help_gray(self) -> None:
        """BUG-076 regression guard for the threshold help slot."""
        administrator, product, _ = self._two_products()

        loss = _login(administrator).get(
            reverse("inventory:loss", args=[product.pk]), HTTP_HX_REQUEST="true"
        )
        detail = _detail_for(_open_panel(administrator, product), product)

        assert loss.status_code == 200
        assert 'class="mt-1 text-xs text-gray-500"' in detail
        assert "Si la existencia es igual o menor que este valor" in detail

    def test_opening_without_htmx_should_render_the_whole_page(self) -> None:
        """A plain browser request gets the same panel inside the shell."""
        administrator, product, _ = self._two_products()

        html = _open_panel(administrator, product, htmx=False)

        assert 'id="main-content"' in html
        assert 'class="shell-sidebar' in html
        assert _detail_for(html, product) != ""
        assert _cells(_row_for(html, "Papas Clásicas"))[2] == "0"

    def test_opening_should_keep_the_filters_the_search_and_the_page(self) -> None:
        administrator = cast(User, AdministratorFactory())
        products = [ProductFactory(name=f"Papas {index:02d}") for index in range(26)]
        for product in products:
            _controlled(product, 0, actor=administrator)
        target = products[25]

        html = _open_panel(
            administrator,
            target,
            {"q": "papas", "state": "out_of_stock", "page": "2"},
            htmx=False,
        )

        assert '<input type="search" name="q" value="papas"' in html
        assert '<input type="hidden" name="state" value="out_of_stock">' in html
        active_chip = re.search(
            r'<span aria-current="true"[^>]*>\s*([^<]+?)\s*</span>', html, re.DOTALL
        )
        assert active_chip is not None
        assert active_chip.group(1).startswith("Agotado")
        current_page = _CURRENT_PAGE_RE.search(html)
        assert current_page is not None
        assert current_page.group(1) == "2"
        assert _detail_for(html, target) != ""

    def test_opening_over_htmx_should_answer_with_the_results_fragment(
        self,
    ) -> None:
        """The fragment carries the open row, its page and its own links.

        The search field and the chip form live *outside* the region and are
        therefore untouched rather than re-rendered - the fragment only has to
        keep what belongs to it: the chips (whose links carry the search and
        the filter), the pagination and the open row.
        """
        administrator = cast(User, AdministratorFactory())
        products = [ProductFactory(name=f"Papas {index:02d}") for index in range(26)]
        for product in products:
            _controlled(product, 0, actor=administrator)
        target = products[25]

        html = _open_panel(
            administrator, target, {"q": "papas", "state": "out_of_stock", "page": "2"}
        )

        assert 'id="main-content"' not in html, "an HTMX interaction gets no shell"
        assert 'id="stock-results"' in html
        assert _detail_for(html, target) != ""
        current_page = _CURRENT_PAGE_RE.search(html)
        assert current_page is not None
        assert current_page.group(1) == "2"
        nav = _CHIP_NAV_RE.search(html)
        assert nav is not None
        # The active filter renders as a chip, not a link; every other chip
        # still links back to this search and to its own state.
        assert "Agotado (26)" in nav.group(0)
        hrefs = re.findall(r'<a href="([^"]+)"', nav.group(0))
        assert hrefs
        for href in hrefs:
            assert "q=papas" in href
        assert any("state=low" in href for href in hrefs)

    def test_opening_another_row_should_close_the_previous_one(self) -> None:
        administrator, first, second = self._two_products()
        assert _detail_for(_open_panel(administrator, first), first) != ""

        html = _open_panel(administrator, second)

        assert _detail_for(html, second) != ""
        assert _detail_for(html, first) == ""
        assert html.count('id="stock-detail-') == 1

    def test_directly_opening_an_uncontrolled_panel_should_show_the_activate_note(
        self,
    ) -> None:
        """The endpoint stays harmless even though the row no longer links it."""
        administrator = cast(User, AdministratorFactory())
        product = ProductFactory(name="Yogur Natural")

        detail = _detail_for(_open_panel(administrator, product), product)

        assert detail != ""
        assert "Active el control para definir un mínimo" in detail
        assert 'name="min_level"' not in detail
        assert not StockLevel.objects.filter(product=product).exists()


class TestSavingTheMinimum:
    """A save collapses the row, refreshes the counters and announces itself."""

    def test_saving_a_whole_minimum_should_collapse_the_row_with_the_value(
        self,
    ) -> None:
        administrator, product = _controlled_product()

        response = _save_minimum(administrator, product, min_level="5")
        html = response.content.decode()

        assert response.status_code == 200
        assert _detail_for(html, product) == ""
        assert _cells(_row_for(html, "Papas Clásicas"))[2] == "5"

    def test_saving_should_refresh_the_state_chip_and_the_header_counters(
        self,
    ) -> None:
        administrator, product = _controlled_product(quantity=3)

        html = _save_minimum(administrator, product, min_level="5").content.decode()

        assert "Existencia baja" in _cells(_row_for(html, "Papas Clásicas"))[3]
        assert _chip_counts(html) == {
            "Todos": 1,
            "Agotado": 0,
            "Existencia baja": 1,
            "Sin control": 0,
        }

    def test_saving_a_minimum_that_creates_an_alert_should_refresh_the_sidebar_badge(
        self,
    ) -> None:
        """BUG-074: the threshold change follows the sidebar without a reload."""
        administrator, product = _controlled_product(quantity=3)

        badge = _oob_badge(
            _save_minimum(administrator, product, min_level="5").content.decode()
        )

        assert badge != ""
        assert 'hx-swap-oob="outerHTML"' in badge
        assert 'data-inventory-alert-count="1"' in badge
        assert 'data-inventory-alert-label="1 producto requiere atención"' in badge

    def test_saving_a_minimum_that_resolves_an_alert_should_quiet_the_badge(
        self,
    ) -> None:
        administrator, product = _controlled_product(quantity=3, min_level=5)

        badge = _oob_badge(
            _save_minimum(administrator, product, min_level="0").content.decode()
        )

        assert badge != ""
        assert 'data-inventory-alert-count="0"' in badge
        assert "bg-red-600" not in badge, "a zero count renders no pill"

    def test_saving_should_announce_the_result_in_the_status_region(self) -> None:
        administrator, product = _controlled_product()

        html = _save_minimum(administrator, product, min_level="5").content.decode()

        assert 'role="status"' in html
        assert "Mínimo guardado." in html

    def test_saving_the_current_value_should_answer_that_it_did_not_change(
        self,
    ) -> None:
        administrator, product = _controlled_product()
        _save_minimum(administrator, product, min_level="5")

        response = _save_minimum(administrator, product, min_level="5")
        html = response.content.decode()

        assert response.status_code == 200
        assert "El mínimo no cambió." in html
        assert "Mínimo guardado." not in html
        assert _minimum_audit_rows(product).count() == 1

    def test_a_real_change_should_write_exactly_one_audit_row(self) -> None:
        administrator, product = _controlled_product()

        _save_minimum(administrator, product, min_level="5")

        row = _minimum_audit_rows(product).get()
        assert row.user_id == administrator.pk
        assert row.entity_type == "products.product"
        assert row.field == "stock_min_level"
        assert row.old_value == "0"
        assert row.new_value == "5"

    def test_a_negative_minimum_should_render_the_domain_error_on_the_field(
        self,
    ) -> None:
        administrator, product = _controlled_product()

        response = _save_minimum(administrator, product, min_level="-3")
        html = response.content.decode()
        detail = _detail_for(html, product)

        assert response.status_code == 200
        assert detail != "", "the expansion stays open with the message inline"
        assert MINIMUM_ERROR in detail
        assert 'value="-3"' in detail
        assert _cells(_row_for(html, "Papas Clásicas"))[2] == "0"
        assert StockLevel.objects.get(product=product).min_level == 0
        assert _minimum_audit_rows(product).count() == 0

    def test_a_fractional_minimum_should_render_a_field_error_and_write_nothing(
        self,
    ) -> None:
        administrator, product = _controlled_product()

        response = _save_minimum(administrator, product, min_level="2.5")
        html = response.content.decode()
        detail = _detail_for(html, product)

        assert response.status_code == 200
        assert detail != ""
        # A fraction is refused by the field's own shape rule (a whole number
        # is what an integer field is), not by the domain - the complaint
        # still lands on the field and nothing is written. The minimum-specific
        # domain error is pinned for both values at the service seam, in
        # ``TestSetMinimumLevel``.
        assert FIELD_ERROR_MARKER in detail
        assert MINIMUM_ERROR not in detail
        assert 'value="2.5"' in detail
        assert StockLevel.objects.get(product=product).min_level == 0
        assert _minimum_audit_rows(product).count() == 0

    def test_an_empty_minimum_should_be_refused_as_a_field_error(self) -> None:
        administrator, product = _controlled_product()

        response = _save_minimum(administrator, product, min_level="")
        detail = _detail_for(response.content.decode(), product)

        assert response.status_code == 200
        assert detail != ""
        assert FIELD_ERROR_MARKER in detail
        assert StockLevel.objects.get(product=product).min_level == 0

    def test_saving_without_active_control_should_refuse_and_create_no_row(
        self,
    ) -> None:
        administrator = cast(User, AdministratorFactory())
        product = ProductFactory(name="Yogur Natural")

        response = _save_minimum(administrator, product, min_level="5")
        detail = _detail_for(response.content.decode(), product)

        assert response.status_code == 200
        assert "no tiene el control de existencias activo" in detail
        assert not StockLevel.objects.filter(product=product).exists()
        assert _minimum_audit_rows(product).count() == 0

    def test_non_htmx_saving_without_active_control_should_refuse_with_400(
        self,
    ) -> None:
        administrator = cast(User, AdministratorFactory())
        product = ProductFactory(name="Yogur Natural")

        response = _save_minimum(administrator, product, min_level="5", htmx=False)
        detail = _detail_for(response.content.decode(), product)

        assert response.status_code == 400
        assert "no tiene el control de existencias activo" in detail
        assert not StockLevel.objects.filter(product=product).exists()
        assert _minimum_audit_rows(product).count() == 0

    def test_saving_should_keep_the_active_search(self) -> None:
        administrator, product = _controlled_product()

        response = _save_minimum(
            administrator, product, min_level="5", params={"q": "papas"}
        )
        html = response.content.decode()

        # The search field itself lives outside the swapped region and is
        # never re-rendered; what the answer must carry is the state that
        # belongs to it - the chip links the next interaction will follow.
        nav = _CHIP_NAV_RE.search(_screen(html))
        assert nav is not None
        hrefs = re.findall(r'<a href="([^"]+)"', nav.group(0))
        assert hrefs
        for href in hrefs:
            assert "q=papas" in href
        assert _cells(_row_for(html, "Papas Clásicas"))[2] == "5"

    def test_non_htmx_post_should_redirect_and_show_the_new_value(self) -> None:
        administrator, product = _controlled_product()

        response = _save_minimum(administrator, product, min_level="5", htmx=False)
        assert response.status_code == 302
        followed = _login(administrator).get(response["Location"])
        html = followed.content.decode()

        assert followed.status_code == 200
        assert _cells(_row_for(html, "Papas Clásicas"))[2] == "5"
        assert "Mínimo guardado." in html
        assert _detail_for(html, product) == ""

    def test_non_htmx_rejected_post_should_answer_400_with_the_error(self) -> None:
        administrator, product = _controlled_product()

        response = _save_minimum(administrator, product, min_level="-3", htmx=False)
        detail = _detail_for(response.content.decode(), product)

        assert response.status_code == 400
        assert detail != ""
        assert MINIMUM_ERROR in detail

    def test_a_rejection_whose_row_left_the_page_should_still_be_announced(
        self,
    ) -> None:
        """A complaint renders where its row used to be, never nowhere.

        The row can leave the filtered page while its form is open - a
        concurrent change, a pagination shift - and the expansion then has
        nothing to attach the message to. The status region takes it instead,
        so a rejection is announced rather than swallowed.
        """
        administrator, product = _controlled_product()

        response = _save_minimum(
            administrator, product, min_level="-3", params={"q": "sin-coincidencias"}
        )
        html = response.content.decode()

        assert response.status_code == 200
        assert _detail_for(html, product) == ""
        assert 'role="status"' in html
        assert MINIMUM_ERROR in html
        assert StockLevel.objects.get(product=product).min_level == 0
        assert _minimum_audit_rows(product).count() == 0

    def test_the_minimum_should_survive_the_control_cycle(self) -> None:
        administrator, product = _controlled_product()
        _save_minimum(administrator, product, min_level="4")
        deactivate_stock_control(product, actor=administrator)
        activate_stock_control(product, count=7, actor=administrator)

        detail = _detail_for(_open_panel(administrator, product), product)

        assert detail != ""
        assert 'value="4"' in detail


class TestAuditQueryPath:
    """The change is queryable from Auditoria's Productos module, no new filter."""

    def test_minimum_change_should_be_queryable_by_its_own_action(self) -> None:
        administrator, product = _controlled_product()
        _save_minimum(administrator, product, min_level="5")

        response = _login(administrator).get(
            reverse("audit:list"),
            {"module": "products", "action": "STOCK_MINIMUM_LEVEL_CHANGED"},
        )
        html = response.content.decode()

        assert response.status_code == 200
        assert "Papas Clásicas" in html, "the row itself must render"
        assert "Mínimo de existencias cambiado" in html
