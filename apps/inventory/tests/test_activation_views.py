"""HTTP-seam tests for the control lifecycle, ticket 06.

Two surfaces share one service pair. ``inventory:activate`` is the page that
opens a control generation from a physical count: it explains the new
generation, the count as physical truth and - on a reactivation - the
``initial`` movement that bridges the frozen balance while the previous
history and the configured minimum stay untouched. ``inventory:deactivate`` is
the endpoint the shared confirmation dialog posts to from inside the
Configurar expansion: it freezes the balance without deleting the row, its
ledger or its minimum, and a repeated submit writes nothing and audits
nothing.

The suite pins the ticket's checklist over HTTP: both entry points and both
endpoints gated on ``inventory.configure``, the frozen balance rendered next
to the field on reactivation, the already-active explanation (including the
stale page that lost a race) instead of an error, the audit rows with their
actor, and the Existencias row's refreshed state, actions and last movement
after either operation.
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
from apps.accounts.tests.factories import (
    AdminFactory,
    VendorFactory,
)
from apps.audit.models import AuditLog
from apps.inventory.models import StockLevel, StockMovement
from apps.inventory.services import (
    activate_stock_control,
    deactivate_stock_control,
)
from apps.inventory.tests.http_auth import _admin_with, _login
from apps.inventory.tests.stock_list_support import (
    _cells,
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
from tests.markup import confirm_trigger_count, control_opening_tag, page_body

pytestmark = pytest.mark.django_db

VIEW = "inventory.view"
ADJUST = "inventory.adjust"
CONFIGURE = "inventory.configure"

#: The house style for a form error rendered next to its field.
FIELD_ERROR = 'class="mt-2 text-sm text-red-600"'

#: The exact sentence the domain uses for a non-negative whole count, so a
#: test can prove the count rule (not a generic shape complaint) refused it.
COUNT_ERROR = "El conteo debe ser un número entero de unidades mayor o igual a cero."

#: The already-active explanation the page renders instead of a form.
ALREADY_ACTIVE = "El control ya está activo"

_LAST_MOVEMENT_RE = re.compile(r"\d{2}/\d{2}/\d{4} \d{2}:\d{2}")


def _activate_url(product: Product, params: dict[str, str] | None = None) -> str:
    """The activation page of ``product``, optionally carrying the list state."""
    url = reverse("inventory:activate", args=[product.pk])
    if params:
        url = f"{url}?{urlencode(params)}"
    return url


def _deactivate_url(product: Product, params: dict[str, str] | None = None) -> str:
    """The deactivation endpoint of ``product``, with the list state."""
    url = reverse("inventory:deactivate", args=[product.pk])
    if params:
        url = f"{url}?{urlencode(params)}"
    return url


def _open_activation(
    user: User, product: Product, params: dict[str, str] | None = None
) -> str:
    """Return the rendered activation page of ``product`` for ``user``."""
    return _login(user).get(_activate_url(product, params)).content.decode()


def _submit_activation(
    user: User,
    product: Product,
    data: dict[str, str],
    params: dict[str, str] | None = None,
) -> Any:
    """POST one physical count to the activation page, as its form does."""
    return _login(user).post(_activate_url(product, params), data)


def _open_panel(
    user: User,
    product: Product,
    *,
    url_name: str = "inventory:configure",
    params: dict[str, str] | None = None,
    htmx: bool = True,
) -> str:
    """Return the rendered answer of one row expansion for ``product``."""
    url = reverse(url_name, args=[product.pk])
    if params:
        url = f"{url}?{urlencode(params)}"
    headers = {"HTTP_HX_REQUEST": "true"} if htmx else {}
    return _login(user).get(url, **headers).content.decode()


def _post_deactivation(
    user: User,
    product: Product,
    params: dict[str, str] | None = None,
    *,
    htmx: bool = True,
) -> Any:
    """POST the deactivation endpoint, as the shared dialog's form does."""
    headers = {"HTTP_HX_REQUEST": "true"} if htmx else {}
    return _login(user).post(_deactivate_url(product, params), **headers)


def _activation_form(markup: str) -> str:
    """Return the single form of the activation page."""
    body = page_body(markup)
    start = body.index("<form")
    end = body.index("</form>", start) + len("</form>")
    return body[start:end]


def _activated_audit_rows(product: Product) -> Any:
    """The activation audit rows recorded for ``product``."""
    return AuditLog.objects.filter(
        action=AuditLog.Action.STOCK_CONTROL_ACTIVATED, entity_id=product.pk
    )


def _deactivated_audit_rows(product: Product) -> Any:
    """The deactivation audit rows recorded for ``product``."""
    return AuditLog.objects.filter(
        action=AuditLog.Action.STOCK_CONTROL_DEACTIVATED, entity_id=product.pk
    )


class TestControlPermissions:
    """Both surfaces and both endpoints are gated on ``inventory.configure``."""

    def test_viewer_without_configure_should_be_offered_no_activation_action(
        self,
    ) -> None:
        ProductFactory(name="Yogur Natural")

        body = page_body(_html(_admin_with(VIEW)))

        assert "Activar control" not in body

    def test_configure_holder_should_be_offered_activation_on_an_uncontrolled_row(
        self,
    ) -> None:
        administrator = _admin_with(VIEW, CONFIGURE)
        product = ProductFactory(name="Yogur Natural")

        actions = _cells(_row_for(_html(administrator), "Yogur Natural"))[5]

        assert "Activar control" in actions
        assert f"/inventario/{product.pk}/activar/" in actions
        assert "Historial" in actions
        assert "Configurar" not in actions

    def test_the_activation_action_should_navigate_to_a_page(self) -> None:
        """Activar control is a page, never a row-expansion fragment."""
        administrator = _admin_with(VIEW, CONFIGURE)
        ProductFactory(name="Yogur Natural")

        row = _row_for(_html(administrator), "Yogur Natural")
        match = re.search(
            r'<a\b([^>]*)href="([^"]*)"([^>]*)>\s*Activar control\s*</a>',
            row,
            re.DOTALL,
        )

        assert match is not None
        opening_tag = f'<a{match.group(1)}href="{match.group(2)}"{match.group(3)}>'
        assert "activar/" in match.group(2)
        assert "hx-target" not in opening_tag
        assert "hx-select" not in opening_tag

    def test_adjust_only_viewer_should_get_neither_surface(self) -> None:
        """Holding the stock-write permission never grants configuration."""
        administrator = _admin_with(VIEW, ADJUST)
        uncontrolled = ProductFactory(name="Yogur Natural")
        _, controlled = _controlled_product("Papas Clásicas")

        uncontrolled_actions = _cells(_row_for(_html(administrator), "Yogur Natural"))[
            5
        ]
        controlled_actions = _cells(_row_for(_html(administrator), "Papas Clásicas"))[5]

        assert "Activar control" not in uncontrolled_actions
        assert "Configurar" not in controlled_actions
        assert _login(administrator).get(_activate_url(uncontrolled)).status_code == 403
        assert (
            _login(administrator).post(_deactivate_url(controlled)).status_code == 403
        )

    def test_activation_page_without_configure_should_be_forbidden(self) -> None:
        product = ProductFactory(name="Yogur Natural")

        response = _login(_admin_with(VIEW)).get(_activate_url(product))

        assert response.status_code == 403

    def test_activation_post_without_configure_should_write_nothing(self) -> None:
        product = ProductFactory(name="Yogur Natural")

        response = _submit_activation(_admin_with(VIEW), product, {"count": "9"})

        assert response.status_code == 403
        assert not StockLevel.objects.filter(product=product).exists()
        assert _activated_audit_rows(product).count() == 0

    def test_deactivation_without_configure_should_write_nothing(self) -> None:
        _, product = _controlled_product("Papas Clásicas", quantity=12)

        response = _post_deactivation(_admin_with(VIEW), product)

        assert response.status_code == 403
        assert StockLevel.objects.get(product=product).is_active
        assert _deactivated_audit_rows(product).count() == 0

    def test_activate_only_viewer_should_be_denied_by_the_read_gate(self) -> None:
        """The surfaces read Existencias, so ``inventory.view`` is required too."""
        administrator = _admin_with(CONFIGURE)
        product = ProductFactory(name="Yogur Natural")

        assert _login(administrator).get(_activate_url(product)).status_code == 403
        assert _login(administrator).post(_deactivate_url(product)).status_code == 403

    def test_anonymous_should_be_redirected_to_login(self) -> None:
        product = ProductFactory()

        response = Client().get(_activate_url(product))

        assert response.status_code == 302
        assert "login" in response["Location"]

    def test_technical_superuser_should_be_redirected_to_admin(self) -> None:
        """The business routes deny the technical superuser (ADR 0014)."""
        product = ProductFactory()

        response = _login(AdminFactory()).get(_activate_url(product))

        assert response.status_code == 302
        assert "/admin/" in response["Location"]

    def test_usuario_general_should_be_forbidden(self) -> None:
        product = ProductFactory()

        assert _login(VendorFactory()).get(_activate_url(product)).status_code == 403

    def test_routes_are_the_agreed_ones(self) -> None:
        product = ProductFactory()

        assert _activate_url(product) == f"/inventario/{product.pk}/activar/"
        assert _deactivate_url(product) == f"/inventario/{product.pk}/desactivar/"


class TestActivationPage:
    """The page explains the generation before it asks for the count."""

    @staticmethod
    def _administrator() -> User:
        return _admin_with(VIEW, CONFIGURE)

    def test_page_should_explain_the_new_generation_before_the_field(self) -> None:
        product = ProductFactory(name="Yogur Natural")

        body = page_body(_open_activation(self._administrator(), product))

        assert "nueva generación de control" in body.lower()
        assert "verdad física" in body.lower()
        assert "movimiento inicial" in body.lower()
        assert 'name="count"' in body
        assert 'name="min_level"' in body
        assert "Activar control" in body

    def test_activation_form_should_render_numeric_fields_in_a_balanced_grid(
        self,
    ) -> None:
        product = ProductFactory(name="Yogur Natural")

        form = _activation_form(_open_activation(self._administrator(), product))

        assert "grid-cols-1" in form
        assert "md:grid-cols-2" in form
        assert 'name="count"' in form
        assert 'name="min_level"' in form

    def test_first_activation_should_not_show_a_frozen_balance(self) -> None:
        product = ProductFactory(name="Yogur Natural")

        body = page_body(_open_activation(self._administrator(), product))

        assert "Existencia congelada" not in body
        assert "historial de movimientos anterior" not in body
        assert not StockLevel.objects.filter(product=product).exists()

    def test_the_form_should_post_to_the_page_with_its_list_state(self) -> None:
        administrator = self._administrator()
        product = ProductFactory(name="Yogur Natural")

        form = _activation_form(
            _open_activation(administrator, product, {"q": "yogur"})
        )

        assert f'action="/inventario/{product.pk}/activar/?q=yogur"' in form
        assert 'hx-boost="false"' in form
        assert "csrfmiddlewaretoken" in form
        assert "Volver a Existencias" not in form

    def test_the_page_should_ride_the_application_shell(self) -> None:
        administrator = self._administrator()
        product = ProductFactory(name="Yogur Natural")

        html = _open_activation(administrator, product)
        main = re.search(r"<main\b[^>]*>", html)

        assert 'id="main-content"' in html
        assert main is not None
        assert 'data-page-title="Activar control"' in main.group(0)
        assert 'data-active-nav="inventory:stocks"' in main.group(0)

    def test_the_page_should_offer_no_confirmation_dialog(self) -> None:
        """Activation takes an input: the shared dialog is for inputless ops."""
        administrator = self._administrator()
        product = ProductFactory(name="Yogur Natural")

        html = _open_activation(administrator, product)

        assert confirm_trigger_count(html) == 0

    def test_reactivation_should_show_the_frozen_balance_next_to_the_field(
        self,
    ) -> None:
        administrator, product = _controlled_product(
            "Papas Clásicas", quantity=12, min_level=4
        )
        deactivate_stock_control(product, actor=administrator)

        html = _open_activation(administrator, product)
        form = _activation_form(html)

        assert "Existencia congelada" in form
        assert "12" in form
        assert "historial de movimientos anterior" in html
        assert "se conserva intacto" in html
        assert "El mínimo configurado" in html
        assert "4" in html

    def test_reactivation_should_state_the_initial_movement_bridges_the_balance(
        self,
    ) -> None:
        administrator, product = _controlled_product("Papas Clásicas", quantity=12)
        deactivate_stock_control(product, actor=administrator)

        body = page_body(_open_activation(administrator, product))

        assert "movimiento inicial será la diferencia" in body
        assert "igual al conteo" in body

    def test_reactivation_should_keep_the_frozen_row_and_its_history(self) -> None:
        administrator, product = _controlled_product("Papas Clásicas", quantity=12)
        deactivate_stock_control(product, actor=administrator)
        movements_before = _movements(product).count()

        _open_activation(administrator, product)

        assert StockLevel.objects.get(product=product).is_active is False
        assert _movements(product).count() == movements_before

    def test_activation_should_save_the_optional_minimum_in_the_same_submission(
        self,
    ) -> None:
        administrator = self._administrator()
        product = ProductFactory(name="Yogur Natural")

        response = _submit_activation(
            administrator, product, {"count": "9", "min_level": "3"}
        )

        assert response.status_code == 302
        assert StockLevel.objects.get(product=product).min_level == 3

    def test_negative_minimum_should_render_a_separated_error_and_write_nothing(
        self,
    ) -> None:
        administrator = self._administrator()
        product = ProductFactory(name="Yogur Natural")

        response = _submit_activation(
            administrator, product, {"count": "9", "min_level": "-1"}
        )
        body = page_body(response.content.decode())

        assert response.status_code == 400
        assert (
            "El mínimo de existencias debe ser un número entero mayor o igual "
            "a cero. Se recibió: -1."
        ) in body
        assert 'class="mt-2 text-sm text-red-600"' in body
        assert StockLevel.objects.filter(product=product).exists() is False

    def test_reactivation_should_state_that_a_zero_minimum_is_kept(self) -> None:
        """0 is a configured threshold too, not an absent value to hide."""
        administrator, product = _controlled_product("Papas Clásicas", quantity=12)
        deactivate_stock_control(product, actor=administrator)

        body = page_body(_open_activation(administrator, product))

        index = body.index("El mínimo configurado")
        assert "0" in body[index : index + 250]

    def test_already_active_product_should_render_the_explanation_without_form(
        self,
    ) -> None:
        administrator, product = _controlled_product("Papas Clásicas", quantity=12)

        response = _login(administrator).get(_activate_url(product))
        body = page_body(response.content.decode())

        assert response.status_code == 200
        assert ALREADY_ACTIVE in body
        assert 'name="count"' not in body
        assert "generación de control en curso" in body
        assert _movements(product).count() == 1

    def test_the_page_should_carry_the_list_state_to_its_exits(self) -> None:
        administrator = self._administrator()
        product = ProductFactory(name="Yogur Natural")

        body = page_body(
            _open_activation(
                administrator, product, {"q": "yogur", "state": "uncontrolled"}
            )
        )

        assert "state=uncontrolled" in body
        assert "q=yogur" in body
        assert "Volver a Existencias" in body


class TestActivating:
    """A valid count opens the generation; a stale page explains the state."""

    @staticmethod
    def _administrator() -> User:
        return _admin_with(VIEW, CONFIGURE)

    def test_activation_should_start_the_balance_from_the_count(self) -> None:
        administrator = self._administrator()
        product = ProductFactory(name="Yogur Natural")

        response = _submit_activation(administrator, product, {"count": "7"})
        assert response.status_code == 302
        html = _login(administrator).get(response["Location"]).content.decode()

        level = StockLevel.objects.get(product=product)
        assert level.is_active is True
        assert level.quantity == 7
        assert level.control_generation == 1
        assert _sum_of_deltas(product) == 7
        movement = _last_movement(product)
        assert movement.kind == StockMovement.Kind.INITIAL
        assert movement.delta == 7
        assert movement.balance_after == 7
        assert movement.seq == 1
        assert _cells(_row_for(html, "Yogur Natural"))[1] == "7"
        assert "Normal" in _cells(_row_for(html, "Yogur Natural"))[3]
        assert (
            "Control activado. Existencia: 7. Estado: Normal. "
            "Producto: Yogur Natural." in html
        )

    def test_success_notice_should_auto_dismiss_and_identify_product(self) -> None:
        administrator = self._administrator()
        product = ProductFactory(name="Papas Naturales", code="PS-001")

        response = _submit_activation(administrator, product, {"count": "6"})
        html = _login(administrator).get(response["Location"]).content.decode()

        assert "Papas Naturales (PS-001)" in html
        assert 'x-data="stockNotice()"' in html
        assert "3000" in html

    def test_activation_should_write_its_audit_row_with_the_actor(self) -> None:
        administrator = self._administrator()
        product = ProductFactory(name="Yogur Natural")

        _submit_activation(administrator, product, {"count": "7"})

        row = _activated_audit_rows(product).get()
        assert row.user_id == administrator.pk
        assert row.entity_type == "products.product"
        assert row.field == "stock_control_active"
        assert row.old_value == "false"
        assert row.new_value == "true"

    def test_reactivation_should_bridge_the_frozen_balance(self) -> None:
        administrator, product = _controlled_product(
            "Papas Clásicas", quantity=12, min_level=4
        )
        deactivate_stock_control(product, actor=administrator)

        response = _submit_activation(administrator, product, {"count": "20"})
        assert response.status_code == 302
        html = _login(administrator).get(response["Location"]).content.decode()

        level = StockLevel.objects.get(product=product)
        assert level.is_active is True
        assert level.quantity == 20
        assert level.control_generation == 2
        assert level.min_level == 4
        assert _sum_of_deltas(product) == 20
        movement = _last_movement(product)
        assert movement.kind == StockMovement.Kind.INITIAL
        assert movement.delta == 8
        assert movement.balance_after == 20
        assert _cells(_row_for(html, "Papas Clásicas"))[1] == "20"
        assert _cells(_row_for(html, "Papas Clásicas"))[2] == "4"
        assert (
            "Control activado. Existencia: 20. Estado: Normal. "
            "Producto: Papas Clásicas." in html
        )

    def test_reactivation_should_keep_the_minimum_after_the_new_count(self) -> None:
        administrator, product = _controlled_product(
            "Papas Clásicas", quantity=12, min_level=4
        )
        deactivate_stock_control(product, actor=administrator)

        _submit_activation(administrator, product, {"count": "3"})

        level = StockLevel.objects.get(product=product)
        assert level.min_level == 4
        assert level.quantity == 3

    def test_a_negative_count_should_render_the_domain_error_and_write_nothing(
        self,
    ) -> None:
        administrator = self._administrator()
        product = ProductFactory(name="Yogur Natural")

        response = _submit_activation(administrator, product, {"count": "-2"})
        body = page_body(response.content.decode())

        assert response.status_code == 400
        assert COUNT_ERROR in body
        assert 'name="count"' in body
        assert 'value="-2"' in body
        assert not StockLevel.objects.filter(product=product).exists()
        assert _activated_audit_rows(product).count() == 0

    def test_a_fractional_count_should_be_refused_as_a_field_error(self) -> None:
        administrator = self._administrator()
        product = ProductFactory(name="Yogur Natural")

        response = _submit_activation(administrator, product, {"count": "2.5"})
        body = page_body(response.content.decode())

        assert response.status_code == 400
        assert FIELD_ERROR in body
        assert COUNT_ERROR not in body
        assert 'value="2.5"' in body
        assert not StockLevel.objects.filter(product=product).exists()

    def test_an_empty_count_should_be_refused_as_a_field_error(self) -> None:
        administrator = self._administrator()
        product = ProductFactory(name="Yogur Natural")

        response = _submit_activation(administrator, product, {"count": ""})
        body = page_body(response.content.decode())

        assert response.status_code == 400
        assert FIELD_ERROR in body
        assert not StockLevel.objects.filter(product=product).exists()

    def test_a_second_submission_should_explain_the_active_state(self) -> None:
        administrator = self._administrator()
        product = ProductFactory(name="Yogur Natural")
        _submit_activation(administrator, product, {"count": "5"})

        response = _submit_activation(administrator, product, {"count": "5"})
        body = page_body(response.content.decode())

        assert response.status_code == 200
        assert ALREADY_ACTIVE in body
        assert 'name="count"' not in body
        assert StockLevel.objects.get(product=product).quantity == 5
        assert _movements(product).count() == 1
        assert _activated_audit_rows(product).count() == 1

    def test_a_page_that_lost_the_activation_race_should_not_fail(self) -> None:
        """A stale tab renders the explanation a fresh page would show."""
        administrator = self._administrator()
        product = ProductFactory(name="Yogur Natural")
        page = _open_activation(administrator, product)
        assert 'name="count"' in page
        # Someone else's activation lands while this page is still open.
        activate_stock_control(product, count=3, actor=administrator)

        response = _submit_activation(administrator, product, {"count": "9"})
        body = page_body(response.content.decode())

        assert response.status_code == 200
        assert ALREADY_ACTIVE in body
        assert 'name="count"' not in body
        assert StockLevel.objects.get(product=product).quantity == 3
        assert _movements(product).count() == 1
        assert _activated_audit_rows(product).count() == 1

    def test_a_malformed_submission_to_an_active_product_should_explain_only(
        self,
    ) -> None:
        """The state is consulted before the values the page no longer offers."""
        administrator, product = _controlled_product("Papas Clásicas", quantity=12)

        response = _submit_activation(administrator, product, {"count": ""})
        body = page_body(response.content.decode())

        assert response.status_code == 200
        assert ALREADY_ACTIVE in body
        assert FIELD_ERROR not in body
        assert 'name="count"' not in body
        assert StockLevel.objects.get(product=product).quantity == 12
        assert _movements(product).count() == 1

    def test_activation_should_refresh_the_last_movement_cell(self) -> None:
        administrator = self._administrator()
        product = ProductFactory(name="Yogur Natural")
        before = _cells(_row_for(_html(administrator), "Yogur Natural"))[4]
        assert before == "—"

        response = _submit_activation(administrator, product, {"count": "7"})
        html = _login(administrator).get(response["Location"]).content.decode()
        after = _cells(_row_for(html, "Yogur Natural"))[4]

        assert _LAST_MOVEMENT_RE.search(after) is not None

    def test_activation_should_offer_the_controlled_actions(self) -> None:
        administrator = _admin_with(VIEW, ADJUST, CONFIGURE)
        product = ProductFactory(name="Yogur Natural")

        response = _submit_activation(administrator, product, {"count": "7"})
        html = _login(administrator).get(response["Location"]).content.decode()
        actions = _cells(_row_for(html, "Yogur Natural"))[5]

        assert "Entrada" in actions
        assert "Conteo" in actions
        assert "Configurar" in actions
        assert "Activar control" not in actions

    def test_the_notice_should_be_absent_from_a_direct_list_visit(self) -> None:
        """The message travels in the signed token, never as free query text."""
        administrator = self._administrator()
        ProductFactory(name="Yogur Natural")

        html = _html(administrator)

        assert "Control activado" not in html


class TestDeactivationTrigger:
    """Desactivar control lives in Configurar, behind the shared dialog."""

    @staticmethod
    def _administrator() -> User:
        return _admin_with(VIEW, CONFIGURE)

    def test_configure_panel_should_offer_deactivation_behind_the_dialog(self) -> None:
        administrator, product = _controlled_product("Papas Clásicas", quantity=12)

        html = _open_panel(administrator, product, htmx=False)
        detail = _detail_for(html, product)
        trigger = control_opening_tag(detail, "Desactivar control")

        assert "data-confirm-open" in trigger
        assert 'type="button"' in trigger
        assert 'data-confirm-tone="danger"' in trigger
        assert 'data-confirm-target="#stock-results"' in trigger
        assert f"/inventario/{product.pk}/desactivar/" in trigger
        assert confirm_trigger_count(html) == 1

    def test_the_dialog_should_state_every_consequence_of_freezing(self) -> None:
        administrator, product = _controlled_product("Papas Clásicas", quantity=12)

        detail = _detail_for(_open_panel(administrator, product, htmx=False), product)

        assert "Congela el saldo en su valor actual" in detail
        assert "detiene los descuentos por venta" in detail
        assert "Conserva el historial de movimientos y el mínimo" in detail
        assert "nuevo conteo físico" in detail

    def test_the_trigger_should_carry_the_list_state(self) -> None:
        administrator, product = _controlled_product("Papas Clásicas", quantity=12)

        detail = _detail_for(
            _open_panel(
                administrator,
                product,
                params={"q": "papas", "state": "normal"},
                htmx=False,
            ),
            product,
        )

        assert "q=papas" in detail
        assert "state=normal" in detail

    def test_the_physical_operation_panels_should_offer_no_deactivation(self) -> None:
        administrator, product = _controlled_product("Papas Clásicas", quantity=12)

        for url_name in ("inventory:entry", "inventory:loss", "inventory:correction"):
            detail = _detail_for(
                _open_panel(administrator, product, url_name=url_name), product
            )
            assert "Desactivar control" not in detail, url_name

    def test_an_uncontrolled_row_should_offer_no_deactivation(self) -> None:
        administrator = self._administrator()
        product = ProductFactory(name="Yogur Natural")

        detail = _detail_for(_open_panel(administrator, product), product)

        assert "Active el control para definir un mínimo" in detail
        assert "Desactivar control" not in detail

    def test_a_viewer_without_configure_should_never_reach_the_trigger(self) -> None:
        administrator = _admin_with(VIEW)
        _controlled_product("Papas Clásicas", quantity=12)

        html = _html(administrator)

        assert "Configurar" not in _cells(_row_for(html, "Papas Clásicas"))[5]
        assert "Desactivar control" not in page_body(html)


class TestDeactivating:
    """Freezing keeps the row, its ledger and its minimum; a replay is a no-op."""

    @staticmethod
    def _administrator() -> User:
        return _admin_with(VIEW, ADJUST, CONFIGURE)

    def test_deactivation_should_freeze_the_balance_without_deleting_it(self) -> None:
        administrator, product = _controlled_product(
            "Papas Clásicas", quantity=12, min_level=4
        )
        movements_before = _movements(product).count()

        response = _post_deactivation(administrator, product)
        html = response.content.decode()

        level = StockLevel.objects.get(product=product)
        assert response.status_code == 200
        assert level.is_active is False
        assert level.quantity == 12
        assert level.min_level == 4
        assert _movements(product).count() == movements_before
        assert _cells(_row_for(html, "Papas Clásicas"))[1] == "—"
        assert "Sin control" in _cells(_row_for(html, "Papas Clásicas"))[3]

    def test_deactivation_should_write_its_audit_row_with_the_actor(self) -> None:
        administrator, product = _controlled_product("Papas Clásicas", quantity=12)

        _post_deactivation(administrator, product)

        row = _deactivated_audit_rows(product).get()
        assert row.user_id == administrator.pk
        assert row.entity_type == "products.product"
        assert row.field == "stock_control_active"
        assert row.old_value == "true"
        assert row.new_value == "false"

    def test_deactivation_should_announce_the_frozen_state(self) -> None:
        administrator, product = _controlled_product("Papas Clásicas", quantity=12)

        html = _post_deactivation(administrator, product).content.decode()

        assert 'role="status"' in html
        assert "Control desactivado" in html
        assert "quedó congelada" in html

    def test_a_repeated_submit_should_write_nothing_again(self) -> None:
        administrator, product = _controlled_product("Papas Clásicas", quantity=12)
        _post_deactivation(administrator, product)
        movements_after_first = _movements(product).count()

        response = _post_deactivation(administrator, product)
        html = response.content.decode()

        assert response.status_code == 200
        assert "Control desactivado" in html
        assert _deactivated_audit_rows(product).count() == 1
        assert _movements(product).count() == movements_after_first
        assert StockLevel.objects.get(product=product).quantity == 12

    def test_deactivation_should_offer_activation_and_hide_the_operations(
        self,
    ) -> None:
        administrator, product = _controlled_product("Papas Clásicas", quantity=12)

        html = _post_deactivation(administrator, product).content.decode()
        actions = _cells(_row_for(html, "Papas Clásicas"))[5]

        assert "Activar control" in actions
        assert "Historial" in actions
        assert "Configurar" not in actions
        assert "Entrada" not in actions
        assert "Conteo" not in actions

    def test_the_last_movement_should_survive_the_freeze(self) -> None:
        administrator, product = _controlled_product("Papas Clásicas", quantity=12)
        before = _cells(_row_for(_html(administrator), "Papas Clásicas"))[4]

        html = _post_deactivation(administrator, product).content.decode()
        after = _cells(_row_for(html, "Papas Clásicas"))[4]

        assert after == before
        assert _LAST_MOVEMENT_RE.search(after) is not None

    def test_plain_post_should_redirect_and_show_the_frozen_row(self) -> None:
        administrator, product = _controlled_product("Papas Clásicas", quantity=12)

        response = _post_deactivation(administrator, product, htmx=False)
        assert response.status_code == 302
        html = _login(administrator).get(response["Location"]).content.decode()

        assert _cells(_row_for(html, "Papas Clásicas"))[1] == "—"
        assert "Control desactivado" in html
        assert StockLevel.objects.get(product=product).is_active is False

    def test_deactivation_should_be_post_only(self) -> None:
        administrator, product = _controlled_product("Papas Clásicas", quantity=12)

        response = _login(administrator).get(_deactivate_url(product))

        assert response.status_code == 405
        assert StockLevel.objects.get(product=product).is_active is True

    def test_deactivating_an_uncontrolled_product_should_write_nothing(self) -> None:
        administrator = self._administrator()
        product = ProductFactory(name="Yogur Natural")

        response = _post_deactivation(administrator, product)

        assert response.status_code == 200
        assert not StockLevel.objects.filter(product=product).exists()
        assert _deactivated_audit_rows(product).count() == 0
        assert _movements(product).count() == 0

    def test_a_deactivation_after_a_reactivation_should_freeze_the_new_balance(
        self,
    ) -> None:
        administrator, product = _controlled_product("Papas Clásicas", quantity=12)
        deactivate_stock_control(product, actor=administrator)
        activate_stock_control(product, count=20, actor=administrator)

        _post_deactivation(administrator, product)

        level = StockLevel.objects.get(product=product)
        assert level.is_active is False
        assert level.quantity == 20
        assert level.control_generation == 2
        assert _sum_of_deltas(product) == 20
        assert _last_movement(product).kind == StockMovement.Kind.INITIAL

    def test_the_frozen_balance_should_record_when_it_was_frozen(self) -> None:
        """The audit row is stamped in the operation's own transaction."""
        administrator, product = _controlled_product("Papas Clásicas", quantity=12)

        _post_deactivation(administrator, product)

        row = _deactivated_audit_rows(product).get()
        assert abs((timezone.now() - row.created_at).total_seconds()) < 60


class TestReactivatingAfterDeactivation:
    """The page and the service agree that the cycle restores configuration."""

    def test_the_page_should_offer_the_activation_form_after_deactivation(
        self,
    ) -> None:
        administrator, product = _controlled_product(
            "Papas Clásicas", quantity=12, min_level=4
        )
        deactivate_stock_control(product, actor=administrator)

        body = page_body(_open_activation(administrator, product))

        assert ALREADY_ACTIVE not in body
        assert 'name="count"' in body
        assert "Existencia congelada" in body

    def test_the_reactivated_product_should_be_back_in_the_controlled_actions(
        self,
    ) -> None:
        administrator = _admin_with(VIEW, ADJUST, CONFIGURE)
        product = ProductFactory(name="Yogur Natural")
        _submit_activation(administrator, product, {"count": "9"})

        actions = _cells(_row_for(_html(administrator), "Yogur Natural"))[5]

        assert "Activar control" not in actions
        assert "Configurar" in actions
        assert "Conteo" in actions
        assert StockLevel.objects.get(product=product).is_active is True
