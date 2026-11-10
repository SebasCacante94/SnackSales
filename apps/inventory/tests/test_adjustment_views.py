"""HTTP-seam tests for the Entrada, Merma and Corrección expansions (ticket 03).

The second family of row expansions reuses the contract ticket 02 established
(seam S3 of ``docs/ui-specs/inventory-admin.md``): the row's ``<tr>`` becomes a
pair through the results region, exactly one row is open, the filters/search/
page survive, a domain rejection stays inline with nothing written, a success
collapses the row and announces the resulting balance and state, and a plain
POST falls back to a redirect.

The operations themselves are shipped domain services; this suite proves the
screen calls the right one with the right sign and that the rendered row and
header counters follow the server's new classification. The balance/ledger
invariant is asserted at this seam too, because the ticket's last promise is
that these three forms cannot desynchronize it.
"""

from __future__ import annotations

import re
from typing import Any
from urllib.parse import urlencode

import pytest
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import User
from apps.accounts.tests.factories import AdminFactory, VendorFactory
from apps.inventory.models import StockLevel, StockMovement
from apps.inventory.services import deactivate_stock_control
from apps.inventory.tests.http_auth import _admin_with, _login
from apps.inventory.tests.stock_list_support import (
    _CHIP_NAV_RE,
    _cells,
    _chip_counts,
    _controlled,
    _controlled_product,
    _detail_for,
    _html,
    _last_movement,
    _movements,
    _row_for,
    _sum_of_deltas,
)
from apps.products.models import Product
from apps.products.tests.factories import ProductFactory

pytestmark = pytest.mark.django_db

VIEW = "inventory.view"
ADJUST = "inventory.adjust"

#: The house style for a form error rendered next to its field.
FIELD_ERROR = 'class="mt-1 text-sm text-red-600"'

#: The current-page marker of the paginator, used to prove a save keeps its page.
_CURRENT_PAGE_RE = re.compile(r'<span aria-current="page"[^>]*>\s*(\d+)\s*</span>')

#: The exact domain sentence ``InvalidStockQuantityError`` carries, so a test
#: can prove the quantity rule - not a generic form complaint - refused it.
QUANTITY_ERROR = "La cantidad debe ser un número entero de unidades mayor que cero."

#: The three expansion endpoints, keyed by the operation name the tests use.
OPERATIONS = ("entry", "loss", "correction")


def _panel_url(
    operation: str, product: Product, params: dict[str, str] | None = None
) -> str:
    """The adjustment endpoint of ``product``, optionally carrying list state."""
    url = reverse(f"inventory:{operation}", args=[product.pk])
    if params:
        url = f"{url}?{urlencode(params)}"
    return url


def _open_panel(
    user: User,
    product: Product,
    operation: str,
    params: dict[str, str] | None = None,
    *,
    htmx: bool = True,
) -> str:
    """Return the rendered answer of one adjustment endpoint for ``product``."""
    headers = {"HTTP_HX_REQUEST": "true"} if htmx else {}
    return (
        _login(user)
        .get(_panel_url(operation, product, params), **headers)
        .content.decode()
    )


def _submit(
    user: User,
    product: Product,
    operation: str,
    data: dict[str, str],
    params: dict[str, str] | None = None,
    *,
    htmx: bool = True,
) -> Any:
    """POST one adjustment through the endpoint, as the panel's form does."""
    headers = {"HTTP_HX_REQUEST": "true"} if htmx else {}
    return _login(user).post(_panel_url(operation, product, params), data, **headers)


class TestAdjustmentPermissions:
    """``inventory.adjust`` gates the triggers and every endpoint."""

    def test_viewer_without_adjust_should_be_offered_no_adjustment_action(
        self,
    ) -> None:
        _controlled_product()
        page = _html(_admin_with(VIEW))

        actions = _cells(_row_for(page, "Papas Clásicas"))[5]

        for label in ("Entrada", "Merma", "Corrección"):
            assert label not in actions

    def test_adjust_holder_should_be_offered_the_three_actions(self) -> None:
        _controlled_product()

        page = _html(_admin_with(VIEW, ADJUST))
        actions = _cells(_row_for(page, "Papas Clásicas"))[5]

        for label in ("Entrada", "Merma", "Corrección"):
            assert label in actions

    @pytest.mark.parametrize("operation", OPERATIONS)
    def test_opening_without_adjust_should_be_forbidden(self, operation: str) -> None:
        _, product = _controlled_product()

        response = _login(_admin_with(VIEW)).get(_panel_url(operation, product))

        assert response.status_code == 403

    @pytest.mark.parametrize("operation", OPERATIONS)
    def test_saving_without_adjust_should_be_forbidden_and_write_nothing(
        self, operation: str
    ) -> None:
        _, product = _controlled_product()
        before = _movements(product).count()

        response = _submit(
            _admin_with(VIEW),
            product,
            operation,
            {"quantity": "5", "delta": "5", "note": ""},
        )

        assert response.status_code == 403
        assert _movements(product).count() == before
        assert StockLevel.objects.get(product=product).quantity == 10

    def test_usuario_general_should_be_forbidden(self) -> None:
        _, product = _controlled_product()

        response = _login(VendorFactory()).get(_panel_url("entry", product))

        assert response.status_code == 403

    def test_anonymous_should_be_redirected_to_login(self) -> None:
        _, product = _controlled_product()

        response = Client().get(_panel_url("entry", product))

        assert response.status_code == 302
        assert "login" in response["Location"]

    def test_technical_superuser_should_be_redirected_to_admin(self) -> None:
        _, product = _controlled_product()

        response = _login(AdminFactory()).get(_panel_url("entry", product))

        assert response.status_code == 302
        assert "/admin/" in response["Location"]

    def test_routes_are_the_agreed_ones(self) -> None:
        product = ProductFactory()

        assert reverse("inventory:entry", args=[product.pk]) == (
            f"/inventario/{product.pk}/entrada/"
        )
        assert reverse("inventory:loss", args=[product.pk]) == (
            f"/inventario/{product.pk}/merma/"
        )
        assert reverse("inventory:correction", args=[product.pk]) == (
            f"/inventario/{product.pk}/correccion/"
        )


class TestOpeningAnAdjustmentPanel:
    """One panel opens at a time, shows its snapshot, and keeps the list state."""

    @pytest.mark.parametrize(
        ("operation", "field", "button", "help_text"),
        [
            ("entry", "quantity", "Registrar entrada", "Unidades que ingresan"),
            ("loss", "quantity", "Registrar merma", "Unidades que salen"),
            (
                "correction",
                "delta",
                "Registrar corrección",
                "Positivo para entrada",
            ),
        ],
    )
    def test_each_operation_should_open_its_panel_with_the_opening_balance(
        self, operation: str, field: str, button: str, help_text: str
    ) -> None:
        administrator, product = _controlled_product(quantity=12)

        detail = _detail_for(_open_panel(administrator, product, operation), product)

        assert detail != ""
        assert "Existencia actual" in detail
        assert "12" in detail
        assert f'name="{field}"' in detail
        assert 'name="note"' in detail
        assert button in detail
        assert help_text in detail
        assert "en vivo" not in detail.lower()
        assert "tiempo real" not in detail.lower()

    def test_action_links_should_toggle_with_active_state_and_contextual_help(
        self,
    ) -> None:
        administrator, product = _controlled_product(quantity=12)

        html = _open_panel(administrator, product, "loss")
        actions = _cells(_row_for(html, product.name))[5]

        assert 'aria-expanded="true"' in actions
        assert 'aria-controls="stock-detail-' in actions
        assert "Merma: registrar salida por daño, vencimiento o pérdida" in actions
        assert "x-on:click" in actions
        assert "flex items-center" in actions
        assert 'data-inline-toggle="close"' in actions
        active_action = actions.split("<button", 1)[1].split("</button>", 1)[0]
        assert 'x-show="open"' in active_action
        assert 'data-inline-toggle="close"' in active_action
        assert 'hx-target="#stock-results"' not in active_action
        assert 'x-data="{ open: true }"' in actions
        assert 'x-show="!open"' in actions

    def test_adjustment_panel_should_preview_projected_balance(self) -> None:
        administrator, product = _controlled_product(quantity=12, min_level=5)

        detail = _detail_for(_open_panel(administrator, product, "loss"), product)

        assert 'x-data="stockProjection' in detail
        assert 'x-model="value"' in detail
        assert "Existencia proyectada" in detail
        assert 'data-stock-state="projected"' in detail
        assert "Saldo no válido" in detail

    def test_invalid_field_error_should_be_marked_for_dismissal_on_retry(self) -> None:
        administrator, product = _controlled_product(quantity=12)

        response = _submit(
            administrator,
            product,
            "loss",
            {"quantity": "99", "note": ""},
        )
        detail = _detail_for(response.content.decode(), product)

        assert 'data-field-error="true"' in detail
        assert "x-on:input" in detail

    def test_the_panel_form_should_post_to_its_endpoint_with_list_state(
        self,
    ) -> None:
        administrator, product = _controlled_product()

        detail = _detail_for(
            _open_panel(administrator, product, "entry", {"q": "papas"}),
            product,
        )

        assert f'action="/inventario/{product.pk}/entrada/?q=papas"' in detail
        assert f'hx-post="/inventario/{product.pk}/entrada/?q=papas"' in detail
        assert 'hx-target="#stock-results"' in detail
        assert 'hx-select="unset"' in detail
        assert 'hx-swap="outerHTML"' in detail
        assert 'hx-push-url="false"' in detail
        assert 'hx-select="#stock-results"' in detail, "Cancelar goes to the list"
        assert "csrfmiddlewaretoken" in detail

    def test_opening_another_panel_should_close_the_previous_one(self) -> None:
        administrator, first = _controlled_product("Papas Clásicas", quantity=12)
        second = ProductFactory(name="Galletas Dulces")
        _controlled(second, 8, actor=administrator)
        assert _detail_for(_open_panel(administrator, first, "entry"), first) != ""

        html = _open_panel(administrator, second, "loss")

        assert _detail_for(html, second) != ""
        assert _detail_for(html, first) == ""
        assert html.count('id="stock-detail-') == 1

    def test_opening_an_adjustment_should_close_an_open_configure_row(self) -> None:
        administrator, product = _controlled_product()
        configure_html = _open_panel(administrator, product, "configure")
        assert _detail_for(configure_html, product) != ""

        html = _open_panel(administrator, product, "entry")

        detail = _detail_for(html, product)
        assert detail != ""
        assert 'name="quantity"' in detail
        assert 'name="min_level"' not in detail

    def test_uncontrolled_row_should_not_offer_adjustment_actions(self) -> None:
        ProductFactory(name="Yogur Natural")
        administrator = _admin_with(VIEW, ADJUST)

        actions = _cells(_row_for(_html(administrator), "Yogur Natural"))[5]

        for label in ("Entrada", "Merma", "Corrección"):
            assert label not in actions

    def test_opening_an_uncontrolled_row_should_explain_without_a_form(self) -> None:
        product = ProductFactory(name="Yogur Natural")
        administrator = _admin_with(VIEW, ADJUST)

        detail = _detail_for(_open_panel(administrator, product, "entry"), product)

        assert detail != ""
        assert "Sin control activo" in detail
        assert 'name="quantity"' not in detail
        assert not StockLevel.objects.filter(product=product).exists()

    def test_a_commercially_inactive_row_should_keep_its_physical_actions(
        self,
    ) -> None:
        administrator, product = _controlled_product()
        Product.objects.filter(pk=product.pk).update(is_active=False)
        product.refresh_from_db()

        actions = _cells(_row_for(_html(administrator), "Papas Clásicas"))[5]
        response = _submit(
            administrator, product, "entry", {"quantity": "2", "note": ""}
        )

        for label in ("Entrada", "Merma", "Corrección"):
            assert label in actions
        assert response.status_code == 200
        assert StockLevel.objects.get(product=product).quantity == 12
        assert "Producto inactivo" in response.content.decode()


class TestSuccessfulAdjustments:
    """Each operation writes the shipped service's movement and reports the result."""

    def test_entry_should_record_a_receipt_with_general_origin(self) -> None:
        administrator, product = _controlled_product()
        before = _movements(product).count()

        response = _submit(
            administrator,
            product,
            "entry",
            {"quantity": "5", "note": "Pedido semanal"},
        )
        html = response.content.decode()
        movement = _last_movement(product)
        level = StockLevel.objects.get(product=product)

        assert response.status_code == 200
        assert _detail_for(html, product) == ""
        assert _movements(product).count() == before + 1
        assert movement.kind == StockMovement.Kind.RECEIPT
        assert movement.delta == 5
        assert movement.balance_after == 15
        assert movement.actor_id == administrator.pk
        assert movement.note == "Pedido semanal"
        assert movement.sale_id is None
        assert level.quantity == 15
        assert level.quantity == _sum_of_deltas(product)
        assert _cells(_row_for(html, "Papas Clásicas"))[1] == "15"

    def test_entry_should_refresh_the_state_chips_last_movement_and_counters(
        self,
    ) -> None:
        administrator, product = _controlled_product(quantity=1, min_level=5)
        before = _detail_for(_html(administrator), product)
        assert before == ""

        html = _submit(
            administrator, product, "entry", {"quantity": "5", "note": ""}
        ).content.decode()
        movement = _last_movement(product)
        row = _row_for(html, "Papas Clásicas")
        expected_moment = timezone.localtime(movement.created_at).strftime(
            "%d/%m/%Y %H:%M"
        )

        assert _cells(row)[1] == "6"
        assert "Normal" in _cells(row)[3]
        assert expected_moment in _cells(row)[4]
        assert _chip_counts(html) == {
            "Todos": 1,
            "Agotado": 0,
            "Existencia baja": 0,
            "Sin control": 0,
        }

    def test_success_should_announce_the_resulting_balance_and_state(self) -> None:
        administrator, product = _controlled_product()

        html = _submit(
            administrator, product, "entry", {"quantity": "5", "note": ""}
        ).content.decode()

        assert 'role="status"' in html
        assert "Descartar mensaje" in html
        assert "Entrada registrada. Existencia: 15. Estado: Normal." in html

    def test_loss_should_record_a_negative_loss_from_the_balance(self) -> None:
        administrator, product = _controlled_product(quantity=10)

        html = _submit(
            administrator, product, "loss", {"quantity": "4", "note": "Vencida"}
        ).content.decode()
        movement = _last_movement(product)

        assert movement.kind == StockMovement.Kind.LOSS
        assert movement.delta == -4
        assert movement.balance_after == 6
        assert movement.note == "Vencida"
        assert StockLevel.objects.get(product=product).quantity == 6
        assert StockLevel.objects.get(product=product).quantity == _sum_of_deltas(
            product
        )
        assert _cells(_row_for(html, "Papas Clásicas"))[1] == "6"
        assert "Merma registrada. Existencia: 6. Estado: Normal." in html

    def test_loss_that_empties_the_balance_should_report_agotado(self) -> None:
        administrator, product = _controlled_product(quantity=10)

        html = _submit(
            administrator, product, "loss", {"quantity": "10", "note": ""}
        ).content.decode()

        assert "Agotado" in _cells(_row_for(html, "Papas Clásicas"))[3]
        assert "Merma registrada. Existencia: 0. Estado: Agotado." in html
        assert _chip_counts(html) == {
            "Todos": 1,
            "Agotado": 1,
            "Existencia baja": 0,
            "Sin control": 0,
        }

    @pytest.mark.parametrize(
        ("delta", "balance_after", "state_label"),
        [("3", "13", "Normal"), ("-2", "8", "Existencia baja")],
    )
    def test_correction_should_record_the_signed_physical_difference(
        self, delta: str, balance_after: str, state_label: str
    ) -> None:
        administrator, product = _controlled_product(quantity=10, min_level=8)

        html = _submit(
            administrator,
            product,
            "correction",
            {"delta": delta, "note": "Conteo de pasillo"},
        ).content.decode()
        movement = _last_movement(product)

        assert movement.kind == StockMovement.Kind.CORRECTION
        assert movement.delta == int(delta)
        assert movement.balance_after == int(balance_after)
        assert movement.note == "Conteo de pasillo"
        assert StockLevel.objects.get(product=product).quantity == int(balance_after)
        assert _cells(_row_for(html, "Papas Clásicas"))[1] == balance_after
        assert state_label in _cells(_row_for(html, "Papas Clásicas"))[3]
        assert (
            f"Corrección registrada. Existencia: {balance_after}. "
            f"Estado: {state_label}." in html
        )

    def test_a_zero_correction_should_be_kept_and_reported_as_no_difference(
        self,
    ) -> None:
        administrator, product = _controlled_product(quantity=10)
        before = _movements(product).count()

        html = _submit(
            administrator, product, "correction", {"delta": "0", "note": ""}
        ).content.decode()
        movement = _last_movement(product)

        assert _movements(product).count() == before + 1
        assert movement.kind == StockMovement.Kind.CORRECTION
        assert movement.delta == 0
        assert movement.balance_after == 10
        assert StockLevel.objects.get(product=product).quantity == 10
        assert (
            "Corrección registrada: sin diferencia. Existencia: 10. "
            "Estado: Normal." in html
        )
        assert "no cambió" not in html

    def test_the_ledger_should_still_sum_to_the_balance_after_a_mixed_sequence(
        self,
    ) -> None:
        administrator, product = _controlled_product(quantity=10)

        _submit(administrator, product, "entry", {"quantity": "5", "note": ""})
        _submit(administrator, product, "loss", {"quantity": "3", "note": ""})
        _submit(administrator, product, "correction", {"delta": "-2", "note": ""})
        _submit(administrator, product, "correction", {"delta": "0", "note": ""})
        level = StockLevel.objects.get(product=product)

        assert level.quantity == 10
        assert level.quantity == _sum_of_deltas(product)

    @pytest.mark.parametrize(
        ("operation", "data", "balance"),
        [
            ("entry", {"quantity": "5", "note": ""}, "15"),
            ("loss", {"quantity": "4", "note": ""}, "6"),
            ("correction", {"delta": "-3", "note": ""}, "7"),
        ],
    )
    def test_non_htmx_post_should_redirect_and_show_the_result(
        self, operation: str, data: dict[str, str], balance: str
    ) -> None:
        administrator, product = _controlled_product()

        response = _submit(administrator, product, operation, data, htmx=False)
        followed = _login(administrator).get(response["Location"])
        html = followed.content.decode()

        assert response.status_code == 302
        assert followed.status_code == 200
        assert _cells(_row_for(html, "Papas Clásicas"))[1] == balance
        assert _detail_for(html, product) == ""
        assert "Existencia: " + balance in html
        assert "Estado: Normal." in html

    def test_saving_should_keep_the_active_search_and_chip_filter(self) -> None:
        administrator, product = _controlled_product()

        html = _submit(
            administrator,
            product,
            "entry",
            {"quantity": "5", "note": ""},
            {"q": "papas", "state": "normal"},
        ).content.decode()

        nav = _CHIP_NAV_RE.search(html)
        assert nav is not None
        hrefs = re.findall(r'<a href="([^"]+)"', nav.group(0))
        assert hrefs
        for href in hrefs:
            assert "q=papas" in href

    def test_non_htmx_save_should_carry_the_filters_into_the_redirect(self) -> None:
        administrator, product = _controlled_product()

        response = _submit(
            administrator,
            product,
            "entry",
            {"quantity": "5", "note": ""},
            {"q": "papas", "state": "normal"},
            htmx=False,
        )

        assert response.status_code == 302
        assert "q=papas" in response["Location"]
        assert "state=normal" in response["Location"]

    def test_non_htmx_save_should_carry_the_page_into_the_redirect(self) -> None:
        administrator, target = _controlled_product("Papas 00", quantity=0)
        for index in range(1, 26):
            product = ProductFactory(name=f"Papas {index:02d}")
            _controlled(product, 0, actor=administrator)

        response = _submit(
            administrator,
            target,
            "entry",
            {"quantity": "1", "note": ""},
            {"page": "2"},
            htmx=False,
        )
        followed = _login(administrator).get(response["Location"])
        current_page = _CURRENT_PAGE_RE.search(followed.content.decode())

        assert response.status_code == 302
        assert "page=2" in response["Location"]
        assert current_page is not None
        assert current_page.group(1) == "2"


class TestNoticeTransport:
    """The success sentence cannot be forged from a crafted URL."""

    def test_a_crafted_notice_query_should_render_no_message(self) -> None:
        administrator, _ = _controlled_product()

        html = _html(
            administrator,
            {
                "notice": "entry_registered",
                "balance": "999",
                "stock_state": "normal",
            },
        )

        assert "Entrada registrada" not in html
        assert "Existencia: 999" not in html

    def test_a_tampered_notice_token_should_render_no_message(self) -> None:
        administrator, product = _controlled_product()
        response = _submit(
            administrator,
            product,
            "entry",
            {"quantity": "5", "note": ""},
            htmx=False,
        )
        tampered = response["Location"] + "x"

        html = _login(administrator).get(tampered).content.decode()

        assert "Entrada registrada" not in html

    def test_an_expired_notice_token_should_render_no_message(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        administrator, product = _controlled_product()
        response = _submit(
            administrator,
            product,
            "entry",
            {"quantity": "5", "note": ""},
            htmx=False,
        )
        monkeypatch.setattr("apps.inventory.views._NOTICE_MAX_AGE_SECONDS", -1)

        html = _login(administrator).get(response["Location"]).content.decode()

        assert "Entrada registrada" not in html

    def test_a_notice_token_should_not_render_for_another_user(self) -> None:
        administrator, product = _controlled_product()
        response = _submit(
            administrator,
            product,
            "entry",
            {"quantity": "5", "note": ""},
            htmx=False,
        )
        other = _admin_with(VIEW)

        html = _login(other).get(response["Location"]).content.decode()

        assert "Entrada registrada" not in html


class TestRejectedAdjustments:
    """A rejected operation keeps its message inline and writes nothing."""

    @pytest.mark.parametrize("quantity", ["0", "-3"])
    def test_an_out_of_range_quantity_should_render_the_domain_error(
        self, quantity: str
    ) -> None:
        administrator, product = _controlled_product()
        before = _movements(product).count()

        response = _submit(
            administrator, product, "entry", {"quantity": quantity, "note": ""}
        )
        detail = _detail_for(response.content.decode(), product)

        assert response.status_code == 200
        assert detail != ""
        assert QUANTITY_ERROR in detail
        assert f'value="{quantity}"' in detail
        assert _movements(product).count() == before
        assert StockLevel.objects.get(product=product).quantity == 10

    def test_a_fractional_quantity_should_keep_the_field_error_and_write_nothing(
        self,
    ) -> None:
        administrator, product = _controlled_product()
        before = _movements(product).count()

        response = _submit(
            administrator, product, "entry", {"quantity": "2.5", "note": ""}
        )
        detail = _detail_for(response.content.decode(), product)

        assert response.status_code == 200
        assert detail != ""
        assert FIELD_ERROR in detail
        assert 'value="2.5"' in detail
        assert _movements(product).count() == before
        assert StockLevel.objects.get(product=product).quantity == 10

    def test_a_loss_larger_than_the_balance_should_be_refused_inline(self) -> None:
        administrator, product = _controlled_product(quantity=10)
        before = _movements(product).count()

        response = _submit(
            administrator, product, "loss", {"quantity": "11", "note": ""}
        )
        detail = _detail_for(response.content.decode(), product)

        assert response.status_code == 200
        assert detail != ""
        assert "El saldo actual es 10 unidades y el cambio solicitado es -11." in detail
        assert _movements(product).count() == before
        assert StockLevel.objects.get(product=product).quantity == 10

    def test_a_frozen_control_should_be_refused_inline_and_write_nothing(
        self,
    ) -> None:
        administrator, product = _controlled_product()
        deactivate_stock_control(product, actor=administrator)
        before = _movements(product).count()

        response = _submit(
            administrator, product, "loss", {"quantity": "1", "note": ""}
        )
        detail = _detail_for(response.content.decode(), product)

        assert response.status_code == 200
        assert detail != ""
        assert "no tiene el control de existencias activo" in detail
        assert _movements(product).count() == before
        assert StockLevel.objects.get(product=product).quantity == 10
        assert StockLevel.objects.get(product=product).is_active is False

    def test_non_htmx_rejected_post_should_answer_400_with_the_error(self) -> None:
        administrator, product = _controlled_product()

        response = _submit(
            administrator,
            product,
            "entry",
            {"quantity": "-1", "note": ""},
            htmx=False,
        )
        detail = _detail_for(response.content.decode(), product)

        assert response.status_code == 400
        assert detail != ""
        assert QUANTITY_ERROR in detail

    def test_a_rejection_whose_row_left_the_page_should_still_be_announced(
        self,
    ) -> None:
        administrator, product = _controlled_product()
        before = _movements(product).count()

        html = _submit(
            administrator,
            product,
            "entry",
            {"quantity": "0", "note": ""},
            {"q": "sin-coincidencias"},
        ).content.decode()

        assert _detail_for(html, product) == ""
        assert 'role="status"' in html
        assert QUANTITY_ERROR in html
        assert _movements(product).count() == before


class TestAdjustmentRowActionsAreNotShownForUncontrolledProducts:
    """A direct link cannot invent an operation the UI correctly withholds."""

    def test_a_direct_post_on_an_uncontrolled_row_should_refuse_and_not_create_a_row(
        self,
    ) -> None:
        product = ProductFactory(name="Yogur Natural")
        administrator = _admin_with(VIEW, ADJUST)

        response = _submit(
            administrator, product, "entry", {"quantity": "5", "note": ""}
        )

        assert response.status_code == 200
        assert "Sin control activo" in _detail_for(response.content.decode(), product)
        assert not StockLevel.objects.filter(product=product).exists()
        assert not StockMovement.objects.filter(product=product).exists()


class TestAdjustmentNoteLimit:
    """The optional note is a bounded justification with visible feedback (UIX-029)."""

    @pytest.mark.parametrize("operation", OPERATIONS)
    def test_each_panel_should_cap_the_note_and_render_its_counter(
        self, operation: str
    ) -> None:
        administrator, product = _controlled_product()

        detail = _detail_for(_open_panel(administrator, product, operation), product)

        assert 'name="note"' in detail
        assert 'maxlength="500"' in detail
        assert 'data-char-counter="500"' in detail
        assert "/ 500 caracteres" in detail
        assert "charCount: 0" in detail

    @pytest.mark.parametrize(
        ("operation", "data"),
        [
            ("entry", {"quantity": "5", "note": "a" * 501}),
            ("loss", {"quantity": "1", "note": "a" * 501}),
            ("correction", {"delta": "1", "note": "a" * 501}),
        ],
    )
    def test_a_note_over_the_limit_should_be_refused_inline_and_write_nothing(
        self, operation: str, data: dict[str, str]
    ) -> None:
        administrator, product = _controlled_product()
        before = _movements(product).count()

        response = _submit(administrator, product, operation, data)
        detail = _detail_for(response.content.decode(), product)

        assert response.status_code == 200
        assert detail != ""
        assert (
            "La nota no puede superar los 500 caracteres "
            "(actualmente tiene 501 caracteres)." in detail
        ), "the note refusal must carry the limit and the actual length"
        assert "charCount: 501" in detail
        assert _movements(product).count() == before
        assert StockLevel.objects.get(product=product).quantity == 10

    @pytest.mark.parametrize(
        ("operation", "data"),
        [
            ("entry", {"quantity": "5", "note": "n" * 500}),
            ("loss", {"quantity": "1", "note": "n" * 500}),
            ("correction", {"delta": "1", "note": "n" * 500}),
        ],
    )
    def test_a_note_at_the_limit_should_be_accepted(
        self, operation: str, data: dict[str, str]
    ) -> None:
        administrator, product = _controlled_product()

        _submit(administrator, product, operation, data)

        movement = _movements(product).last()
        assert movement is not None
        assert movement.note == "n" * 500
