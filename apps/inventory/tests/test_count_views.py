"""HTTP-seam tests for the individual count page (``inventory:count``), ticket 04.

The count is the one inventory operation that entirely rewrites the balance, so
it lives on its own page rather than inside the Existencias row expansion
(``docs/ui-specs/inventory-admin.md``). This suite pins the page's contract over
HTTP: the row entry point, the system balance read at page open, the applied
result reported against the balance the server really had (there is no
expected-quantity guard), the inactive-control refusal, the BR-032 conflict
meaning, and the server-observable half of the per-user count draft - its key,
the data it may store, the definitive responses that clear it and the discard
control.

The draft itself is browser state (``sessionStorage``), so the deepest rules
pinned here are the markup and script contract around it; the key-reuse
guarantee is proven end to end through the service's ``(operation_id,
product)`` idempotency.
"""

from __future__ import annotations

import re
import uuid
from typing import Any
from urllib.parse import urlencode

import pytest
from django.test import Client
from django.urls import reverse
from django.utils.html import escape

from apps.accounts.models import User
from apps.accounts.tests.factories import (
    AdminFactory,
    AdministratorFactory,
    VendorFactory,
)
from apps.audit.models import AuditLog
from apps.inventory.models import EntryOrigin, StockLevel, StockMovement
from apps.inventory.services import deactivate_stock_control, register_entry
from apps.inventory.tests.http_auth import _admin_with, _login
from apps.inventory.tests.stock_list_support import (
    _cells,
    _controlled,
    _controlled_product,
    _html,
    _last_movement,
    _movements,
    _row_for,
    _sum_of_deltas,
)
from apps.products.models import Product
from apps.products.tests.factories import ProductFactory
from tests.markup import page_body

pytestmark = pytest.mark.django_db

VIEW = "inventory.view"
ADJUST = "inventory.adjust"

#: The house style for a form error rendered next to its field.
FIELD_ERROR = 'class="mt-1 text-sm text-red-600"'

#: The exact sentence the domain uses for a non-negative whole count, so a test
#: can prove the count rule (not a generic form complaint) refused it.
COUNT_ERROR = "El conteo debe ser un número entero de unidades mayor o igual a cero."

#: The exact sentence a frozen balance renders - never a crash, never a write.
INACTIVE_ERROR = "no tiene el control de existencias activo"

#: The one documented meaning of a conflict (BR-032): the same operation key
#: was already recorded for that product with different content. It is
#: deliberately *not* a wording about a concurrent balance change.
CONFLICT_MESSAGE = (
    "La operación ya registró un conteo para '{name}' con valores distintos a "
    "los enviados. Revisa el conteo ya registrado antes de reintentar; el "
    "saldo no fue modificado."
)

_INLINE_SCRIPT_RE = re.compile(r"<script>(.*?)</script>", re.DOTALL)


def _page_url(product: Product, params: dict[str, str] | None = None) -> str:
    """The count page of ``product``, optionally carrying the list state."""
    url = reverse("inventory:count", args=[product.pk])
    if params:
        url = f"{url}?{urlencode(params)}"
    return url


def _text(markup: str) -> str:
    """The page's visible text with runs of whitespace collapsed.

    The server-rendered result sentences wrap across template lines; a copy
    assertion is about the words the operator reads, not about the indentation
    between them or the ``<strong>`` markup around a figure.
    """
    body = re.sub(r"<script\b.*?</script>", " ", page_body(markup), flags=re.DOTALL)
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", body)).strip()


def _open_page(
    user: User, product: Product, params: dict[str, str] | None = None
) -> str:
    """Return the rendered count page of ``product`` for ``user``."""
    return _login(user).get(_page_url(product, params)).content.decode()


def _submit(
    user: User,
    product: Product,
    data: dict[str, str],
    params: dict[str, str] | None = None,
) -> Any:
    """POST one count to the page, as its form does.

    Every rendered form carries an operation key, so the helper supplies one
    unless the test is exercising a specific key (or the absence of one,
    through a direct ``Client.post``).
    """
    payload = {"operation_id": str(uuid.uuid4()), **data}
    return _login(user).post(_page_url(product, params), payload)


def _submit_and_follow(
    user: User,
    product: Product,
    data: dict[str, str],
    params: dict[str, str] | None = None,
) -> tuple[Any, Any]:
    """POST one count and, when it redirects, fetch the page it lands on.

    The count page follows the redirect-after-post of every accepted
    submission, so the result lives on a GET page and a test must follow it
    the way the browser does. A refused submission answers in place.
    """
    response = _submit(user, product, data, params)
    if response.status_code == 302:
        return response, _login(user).get(response["Location"])
    return response, response


def _draft_script(markup: str) -> str:
    """Return the inline script that defines the count draft component."""
    blocks: list[str] = _INLINE_SCRIPT_RE.findall(markup)
    for block in blocks:
        if "function countDraft" in block:
            return block
    raise AssertionError("the count page must ship its countDraft component")


def _draft_key(user: User, product: Product) -> str:
    """The sessionStorage key the screen must scope the draft with."""
    return f"inventory.count.draft.{user.pk}.individual:{product.pk}"


class TestCountPermissions:
    """``inventory.adjust`` gates the row entry point, the page and the save."""

    def test_viewer_without_adjust_should_be_offered_no_count_action(self) -> None:
        administrator = _admin_with(VIEW)
        _controlled_product(quantity=10)

        actions = _cells(_row_for(_html(administrator), "Papas Clásicas"))[5]

        assert "Conteo" not in actions

    def test_adjust_holder_should_be_offered_the_count_action(self) -> None:
        administrator, product = _controlled_product()

        actions = _cells(_row_for(_html(administrator), "Papas Clásicas"))[5]

        assert "Conteo" in actions
        assert f"/inventario/{product.pk}/conteo/" in actions

    def test_the_count_action_should_navigate_to_a_page_not_open_a_fragment(
        self,
    ) -> None:
        """Conteo is a page (its own reading space), not a row expansion."""
        administrator, _ = _controlled_product()

        row = _row_for(_html(administrator), "Papas Clásicas")
        match = re.search(
            r'<a\b([^>]*)href="([^"]*)"([^>]*)>\s*Conteo\b', row, re.DOTALL
        )

        assert match is not None
        opening_tag = f'<a{match.group(1)}href="{match.group(2)}"{match.group(3)}>'
        assert "conteo/" in match.group(2)
        assert "hx-target" not in opening_tag
        assert "hx-select" not in opening_tag

    def test_uncontrolled_row_should_not_offer_the_count_action(self) -> None:
        ProductFactory(name="Yogur Natural")
        administrator = _admin_with(VIEW, ADJUST)

        actions = _cells(_row_for(_html(administrator), "Yogur Natural"))[5]

        assert "Conteo" not in actions

    def test_commercially_inactive_row_should_keep_the_count_action(self) -> None:
        """Commercial inactivity is not physical reality: counting stays open."""
        product = ProductFactory(name="Yogur Natural", is_active=False)
        _controlled(product, 8, actor=AdministratorFactory())
        administrator = _admin_with(VIEW, ADJUST)

        actions = _cells(_row_for(_html(administrator), "Yogur Natural"))[5]

        assert "Conteo" in actions

    def test_page_without_adjust_should_be_forbidden(self) -> None:
        _, product = _controlled_product()

        response = _login(_admin_with(VIEW)).get(_page_url(product))

        assert response.status_code == 403

    def test_save_without_adjust_should_be_forbidden_and_write_nothing(self) -> None:
        _, product = _controlled_product()
        before = _movements(product).count()

        response = _submit(_admin_with(VIEW), product, {"count": "5"})

        assert response.status_code == 403
        assert _movements(product).count() == before
        assert StockLevel.objects.get(product=product).quantity == 10

    def test_adjust_only_viewer_should_be_forbidden(self) -> None:
        """The page also requires the list's read gate, like the panels.

        It reads the Product's balance and sends the viewer back to
        Existencias, so an adjust-only account must not reach it - otherwise
        both of its exits would answer 403.
        """
        product = ProductFactory(name="Papas Clásicas")
        _controlled(product, 10, actor=AdministratorFactory())

        response = _login(_admin_with(ADJUST)).get(_page_url(product))

        assert response.status_code == 403

    def test_view_and_adjust_holder_should_reach_the_page(self) -> None:
        product = ProductFactory(name="Papas Clásicas")
        _controlled(product, 10, actor=AdministratorFactory())

        response = _login(_admin_with(VIEW, ADJUST)).get(_page_url(product))

        assert response.status_code == 200
        assert "Existencia actual registrada" in response.content.decode()

    def test_usuario_general_should_be_forbidden(self) -> None:
        _, product = _controlled_product()

        response = _login(VendorFactory()).get(_page_url(product))

        assert response.status_code == 403

    def test_anonymous_should_be_redirected_to_login(self) -> None:
        response = Client().get(_page_url(ProductFactory()))

        assert response.status_code == 302
        assert "login" in response["Location"]

    def test_technical_superuser_should_be_redirected_to_admin(self) -> None:
        response = _login(AdminFactory()).get(_page_url(ProductFactory()))

        assert response.status_code == 302
        assert "/admin/" in response["Location"]

    def test_route_is_the_agreed_one(self) -> None:
        product = ProductFactory()

        assert _page_url(product) == f"/inventario/{product.pk}/conteo/"


class TestOpeningTheCountPage:
    """The page shows the product and the balance the server read at open."""

    def test_the_page_should_show_the_product_and_the_system_existence(self) -> None:
        administrator, product = _controlled_product(quantity=1250)

        body = page_body(_open_page(administrator, product))
        text = _text(_open_page(administrator, product))

        assert "Papas Clásicas" in body
        assert "Existencia actual registrada 1.250 unidades" in text, (
            "the current balance must render grouped and with its unit label"
        )
        assert (
            "Saldo al abrir esta pantalla; el conteo que registres lo reemplazará."
            in text
        )
        assert "servidor" not in text.lower(), (
            "the screen speaks of inventory, never of backend architecture"
        )

    def test_the_page_should_use_the_administrative_grid_and_a_top_back_link(
        self,
    ) -> None:
        """UIX-083: the page stops floating as a narrow mobile column."""
        administrator, product = _controlled_product()

        body = page_body(_open_page(administrator, product))

        assert "max-w-3xl w-full space-y-5" in body
        assert "max-w-2xl" not in body
        assert re.search(
            r'<a\b[^>]*href="[^"]*"[^>]*>\s*&larr; Volver a Existencias', body
        ), "the page opens with the same explicit return link as the other pages"
        assert body.index("&larr; Volver a Existencias") < body.index(
            "Registra la cantidad contada físicamente"
        )

    def test_the_product_card_should_show_balance_minimum_and_current_state(
        self,
    ) -> None:
        """UIX-083: the summary carries the facts the projection is read with."""
        administrator, product = _controlled_product(quantity=5, min_level=5)

        body = page_body(_open_page(administrator, product))
        text = _text(_open_page(administrator, product))

        assert "Existencia actual registrada 5 unidades" in text
        assert "Mínimo configurado 5 unidades" in text
        assert "Estado actual" in text
        assert 'data-stock-state="low"' in body
        assert ">Existencia baja</span>" in body

    def test_the_product_card_should_show_agotado_at_a_zero_balance(self) -> None:
        administrator, product = _controlled_product(quantity=0, min_level=5)

        body = page_body(_open_page(administrator, product))

        assert 'data-stock-state="out_of_stock"' in body
        assert ">Agotado</span>" in body

    def test_an_uncontrolled_product_card_should_show_sin_control(self) -> None:
        product = ProductFactory(name="Yogur Natural")
        administrator = _admin_with(VIEW, ADJUST)

        body = page_body(_open_page(administrator, product))
        text = _text(_open_page(administrator, product))

        assert "Existencia actual registrada —" in text
        assert "Mínimo configurado Sin control" in text
        assert 'data-stock-state="uncontrolled"' in body
        assert ">Sin control</span>" in body

    def test_the_page_should_have_no_expected_quantity_field(self) -> None:
        """The count is authoritative at registration: no optimistic guard."""
        administrator, product = _controlled_product()

        body = page_body(_open_page(administrator, product)).lower()

        assert "expected" not in body
        assert "esperad" not in body

    def test_the_form_should_preview_the_resulting_existence_and_state(self) -> None:
        """UIX-073 / UIX-075: the typed count previews its balance and state."""
        administrator, product = _controlled_product(quantity=12, min_level=5)

        body = page_body(_open_page(administrator, product))

        assert "minimum: 5" in body
        assert 'x-model="value"' in body
        assert "Cantidad física contada" in body
        assert "Reemplaza la existencia registrada." in body
        assert 'id="cantidad-feedback"' in body
        assert "Existencia:" in body
        assert 'aria-hidden="true">→</span>' in body
        assert 'x-text="projectedLabel"' in body
        assert "flex flex-wrap items-center gap-5 sm:gap-12" in body
        assert (
            "inline-flex flex-wrap items-center gap-2 rounded-md border "
            "border-gray-200 bg-white px-3 py-1.5 text-sm shadow-sm" in body
        )
        assert "mt-1 text-xs text-gray-500" in body
        assert "Estado resultante" not in body
        for state in ("out_of_stock", "low", "normal", "uncontrolled"):
            assert f'data-projected-state="{state}"' in body
        assert "bg-green-100 px-2 py-0.5 text-xs font-medium text-green-800" in body
        assert "bg-amber-100 px-2 py-0.5 text-xs font-medium text-amber-800" in body
        assert "bg-red-100 px-2 py-0.5 text-xs font-medium text-red-800" in body
        assert "bg-gray-100 px-2 py-0.5 text-xs font-medium text-gray-700" in body

    def test_the_count_input_should_use_the_shared_invalid_palette(self) -> None:
        """UIX-075: the count input mirrors the movement forms' states."""
        administrator, product = _controlled_product(quantity=12)

        body = page_body(_open_page(administrator, product))

        assert 'min="0"' in body
        assert ':aria-invalid="invalid"' in body
        assert "invalid:border-red-500" in body
        assert "invalid:bg-red-50/40" in body
        assert "focus:outline-none focus:ring-2" in body
        assert "focus:border-blue-500" in body
        assert "focus:ring-blue-500/20" in body
        assert "invalid:focus:border-red-500" in body
        assert "invalid:focus:ring-red-500/25" in body
        assert 'aria-describedby="cantidad-feedback"' in body
        count_input = body.split('name="count"', 1)[1].split(">", 1)[0]
        assert "required" not in count_input, (
            "the untouched empty field must stay neutral, not natively invalid"
        )

    def test_the_form_should_post_to_the_page_with_its_list_state(self) -> None:
        administrator, product = _controlled_product()

        body = page_body(
            _open_page(administrator, product, {"q": "papas", "state": "low"})
        )

        action = f'action="/inventario/{product.pk}/conteo/?state=low&amp;q=papas"'
        assert action in body
        # A page-level form: it must not be rewritten by the shell's boost, so
        # the normal POST and its redirect stay the path the browser follows.
        assert 'hx-boost="false"' in body
        assert 'name="count"' in body
        assert 'name="operation_id"' in body
        # Every rendered form carries a key, so even a JavaScript-free double
        # submission replays the same operation.
        assert re.search(
            r'name="operation_id"[^>]*value="[0-9a-f]{8}-[0-9a-f]{4}-'
            r'[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"',
            body,
        )
        assert "csrfmiddlewaretoken" in body
        assert "Guardar conteo" in body

    def test_the_submit_should_be_disabled_until_the_count_is_valid(self) -> None:
        """BUG-074: an empty, fractional or negative count cannot be submitted."""
        administrator, product = _controlled_product(quantity=12)

        body = page_body(_open_page(administrator, product))

        assert ':disabled="blocked"' in body
        assert "disabled:cursor-not-allowed" in body
        assert "disabled:opacity-50" in body
        assert "Debe ser un número entero mayor o igual a cero." in body
        assert "x-on:keydown" in body
        assert "preventDefault" in body
        assert "if (blocked)" in body

    def test_the_page_should_extend_the_application_shell(self) -> None:
        administrator, product = _controlled_product()

        page = _open_page(administrator, product)

        assert 'id="main-content"' in page
        assert 'data-page-title="Conteo"' in page
        assert 'class="shell-sidebar' in page

    def test_an_uncontrolled_product_should_explain_and_offer_no_field(self) -> None:
        product = ProductFactory(name="Yogur Natural")
        administrator = _admin_with(VIEW, ADJUST)

        body = page_body(_open_page(administrator, product))

        assert "Sin control activo: actívelo primero." in body
        assert 'name="count"' not in body
        assert not StockLevel.objects.filter(product=product).exists()

    def test_an_uncontrolled_product_should_refuse_the_save_and_create_no_row(
        self,
    ) -> None:
        product = ProductFactory(name="Yogur Natural")
        administrator = _admin_with(VIEW, ADJUST)

        response, page = _submit_and_follow(administrator, product, {"count": "5"})
        body = page_body(page.content.decode())

        assert response.status_code == 400
        assert INACTIVE_ERROR in body
        assert not StockLevel.objects.filter(product=product).exists()
        assert not StockMovement.objects.filter(product=product).exists()


class TestCountNote:
    """UIX-083: the optional note is the same field Entrada and Merma use."""

    def test_the_form_should_render_the_optional_note_with_its_ceiling(self) -> None:
        administrator, product = _controlled_product()

        body = page_body(_open_page(administrator, product))

        assert 'name="note"' in body
        assert "Nota (opcional)" in body
        assert 'placeholder="Motivo o detalle del conteo"' in body
        assert 'maxlength="500"' in body
        assert 'data-char-counter="500"' in body
        note_field = body.split('name="note"', 1)[1].split(">", 1)[0]
        assert "required" not in note_field, "the note is optional"

    def test_a_count_should_store_the_submitted_note(self) -> None:
        administrator, product = _controlled_product(quantity=12)

        response, _ = _submit_and_follow(
            administrator,
            product,
            {"count": "10", "note": "Conteo de cierre de bodega"},
        )

        assert response.status_code == 302
        movement = _last_movement(product)
        assert movement.note == "Conteo de cierre de bodega"
        assert movement.kind == StockMovement.Kind.COUNT_ADJUSTMENT

    def test_an_overlong_note_should_be_refused_and_write_nothing(self) -> None:
        administrator, product = _controlled_product(quantity=12)

        response = _submit(administrator, product, {"count": "10", "note": "x" * 501})
        body = page_body(response.content.decode())

        assert response.status_code == 400
        assert "La nota no puede superar los 500 caracteres" in body
        assert StockLevel.objects.get(product=product).quantity == 12
        assert len(_movements(product)) == 1, "only the activation movement"


class TestSavingTheCount:
    """The applied result is reported against the balance the server had."""

    def test_a_count_should_apply_and_report_previous_balance_and_difference(
        self,
    ) -> None:
        administrator, product = _controlled_product(quantity=12)
        key = uuid.uuid4()

        response, page = _submit_and_follow(
            administrator, product, {"count": "10", "operation_id": str(key)}
        )
        text = _text(page.content.decode())

        assert response.status_code == 302
        assert (
            "Conteo registrado con éxito. Nueva existencia: 10 "
            "(Anterior: 12 | Ajuste: -2 unidades)." in text
        )
        # The page re-reads the balance at the result page's own open, so the
        # header shows the balance the operation actually left behind.
        assert "Existencia actual registrada 10 unidades" in text
        level = StockLevel.objects.get(product=product)
        assert level.quantity == 10
        assert level.quantity == _sum_of_deltas(product)
        movement = _last_movement(product)
        assert movement.kind == StockMovement.Kind.COUNT_ADJUSTMENT
        assert movement.delta == -2
        assert movement.balance_after == 10
        assert movement.actor_id == administrator.pk
        assert movement.operation_id == key
        audit = AuditLog.objects.get(
            action=AuditLog.Action.STOCK_ADJUSTMENT_REGISTERED,
            entity_id=product.pk,
        )
        assert audit.user_id == administrator.pk
        assert audit.old_value == "12"
        assert audit.new_value == "10"

    def test_the_result_page_should_show_the_new_current_state(self) -> None:
        """UIX-083: the summary reclassifies the balance the count left."""
        administrator, product = _controlled_product(quantity=12, min_level=5)

        _, page = _submit_and_follow(administrator, product, {"count": "3"})
        body = page_body(page.content.decode())

        assert 'data-stock-state="low"' in body
        assert ">Existencia baja</span>" in body

    def test_a_count_that_creates_an_alert_should_refresh_the_sidebar_badge(
        self,
    ) -> None:
        """BUG-074: the count's full-page redirect rebuilds the sidebar badge."""
        administrator, product = _controlled_product(quantity=12, min_level=5)

        response, page = _submit_and_follow(administrator, product, {"count": "3"})
        markup = page.content.decode()

        assert response.status_code == 302
        assert 'id="sidebar-inventory-badge"' in markup
        assert 'data-inventory-alert-count="1"' in markup
        assert "1 producto requiere atención" in markup

    def test_a_zero_difference_should_be_reported_as_such_and_kept(self) -> None:
        administrator, product = _controlled_product(quantity=40)

        response, page = _submit_and_follow(administrator, product, {"count": "40"})
        text = _text(page.content.decode())

        assert response.status_code == 302
        assert (
            "Conteo registrado con éxito. Nueva existencia: 40 "
            "(Anterior: 40 | Sin ajuste)." in text
        )
        assert "Diferencia: 0" not in text
        movement = _last_movement(product)
        assert movement.kind == StockMovement.Kind.COUNT_ADJUSTMENT
        assert movement.delta == 0
        assert movement.balance_after == 40

    def test_a_balance_changed_after_the_page_opened_should_not_block_the_count(
        self,
    ) -> None:
        """The physical count is authoritative: there is no expected-quantity guard."""
        administrator, product = _controlled_product(quantity=12)
        opened = _text(_open_page(administrator, product))
        assert "Existencia actual registrada 12 unidades" in opened
        register_entry(
            product,
            quantity=3,
            origin=EntryOrigin.GENERAL,
            actor=administrator,
        )

        response, page = _submit_and_follow(administrator, product, {"count": "10"})
        text = _text(page.content.decode())

        assert response.status_code == 302
        assert (
            "Conteo registrado con éxito. Nueva existencia: 10 "
            "(Anterior: 15 | Ajuste: -5 unidades)." in text
        )
        assert StockLevel.objects.get(product=product).quantity == 10

    def test_a_large_negative_difference_should_render_grouped_and_signed(self) -> None:
        administrator, product = _controlled_product(quantity=2000)

        _, page = _submit_and_follow(administrator, product, {"count": "1000"})

        assert "Ajuste: -1.000 unidades" in _text(page.content.decode())

    def test_a_count_of_zero_should_be_applied_like_any_other_count(self) -> None:
        administrator, product = _controlled_product(quantity=12)

        response, page = _submit_and_follow(administrator, product, {"count": "0"})

        assert response.status_code == 302
        assert (
            "Conteo registrado con éxito. Nueva existencia: 0 "
            "(Anterior: 12 | Ajuste: -12 unidades)." in _text(page.content.decode())
        )
        assert StockLevel.objects.get(product=product).quantity == 0
        assert _last_movement(product).delta == -12

    def test_a_count_above_the_balance_should_report_a_positive_difference(
        self,
    ) -> None:
        administrator, product = _controlled_product(quantity=12)

        _, page = _submit_and_follow(administrator, product, {"count": "1012"})

        assert "Ajuste: +1.000 unidades" in _text(page.content.decode())
        assert StockLevel.objects.get(product=product).quantity == 1012

    def test_a_negative_count_should_render_the_domain_error_and_write_nothing(
        self,
    ) -> None:
        administrator, product = _controlled_product(quantity=12)

        response = _submit(administrator, product, {"count": "-3"})
        body = page_body(response.content.decode())

        assert response.status_code == 400
        assert COUNT_ERROR in body
        assert 'data-field-error="true"' in body
        assert 'name="count"' in body, "the form stays open to fix the value"
        assert StockLevel.objects.get(product=product).quantity == 12
        assert len(_movements(product)) == 1, "only the activation movement"

    def test_a_fractional_count_should_be_refused_by_the_field_shape(self) -> None:
        administrator, product = _controlled_product(quantity=12)

        response = _submit(administrator, product, {"count": "2.5"})
        body = page_body(response.content.decode())

        assert response.status_code == 400
        assert 'data-field-error="true"' in body
        assert COUNT_ERROR not in body, "the field shape refused it before the domain"
        assert StockLevel.objects.get(product=product).quantity == 12
        assert len(_movements(product)) == 1

    def test_a_count_should_store_the_submitted_operation_key(self) -> None:
        administrator, product = _controlled_product(quantity=12)
        key = uuid.uuid4()

        response, _ = _submit_and_follow(
            administrator, product, {"count": "10", "operation_id": str(key)}
        )

        assert response.status_code == 302
        movement = _last_movement(product)
        assert movement.operation_id == key

    def test_an_invalid_operation_key_should_be_refused_and_write_nothing(self) -> None:
        administrator, product = _controlled_product(quantity=12)

        response = _submit(
            administrator, product, {"count": "10", "operation_id": "not-a-uuid"}
        )
        body = page_body(response.content.decode())

        assert response.status_code == 400
        assert FIELD_ERROR in body, "the hidden field's complaint must be visible"
        assert StockLevel.objects.get(product=product).quantity == 12
        assert len(_movements(product)) == 1

    def test_a_submission_without_an_operation_key_should_be_refused(self) -> None:
        """Every rendered form carries a key; a keyless POST is not a count."""
        administrator, product = _controlled_product(quantity=12)

        response = _login(administrator).post(_page_url(product), {"count": "10"})
        body = page_body(response.content.decode())

        assert response.status_code == 400
        assert FIELD_ERROR in body
        assert StockLevel.objects.get(product=product).quantity == 12
        assert len(_movements(product)) == 1


class TestCountPostAction:
    """A definitive result leaves useful actions, never a terminal page."""

    def test_an_applied_result_should_offer_another_count_and_the_list(self) -> None:
        administrator, product = _controlled_product(quantity=12)

        _, page = _submit_and_follow(
            administrator,
            product,
            {"count": "10"},
            {"q": "papas", "state": "low"},
        )
        body = page_body(page.content.decode())

        assert f'href="/inventario/{product.pk}/conteo/?state=low&amp;q=papas"' in body
        assert "Registrar otro conteo" in body
        assert "Volver a Existencias" in body
        # The next count starts from a clean page: the result token must not
        # ride the link and re-announce the operation that already finished.
        action_row = body[body.index('id="count-actions"') :]
        assert "notice=" not in action_row

    def test_another_count_should_open_a_fresh_form_with_a_new_key(self) -> None:
        administrator, product = _controlled_product(quantity=12)
        old_key = str(uuid.uuid4())

        _submit_and_follow(
            administrator, product, {"count": "10", "operation_id": old_key}
        )

        fresh = page_body(
            _login(administrator).get(_page_url(product)).content.decode()
        )

        assert 'name="count"' in fresh
        assert old_key not in fresh, "a new form must not inherit the resolved key"

    def test_a_conflict_should_keep_the_form_and_not_offer_another_count(self) -> None:
        administrator, product = _controlled_product(quantity=12)
        key = str(uuid.uuid4())
        _submit_and_follow(administrator, product, {"count": "9", "operation_id": key})

        _, page = _submit_and_follow(
            administrator, product, {"count": "11", "operation_id": key}
        )
        body = page_body(page.content.decode())

        assert 'name="count"' in body
        assert "Registrar otro conteo" not in body

    def test_an_uncontrolled_product_should_offer_a_clear_exit(self) -> None:
        product = ProductFactory(name="Yogur Natural")
        administrator = _admin_with(VIEW, ADJUST)

        body = page_body(_open_page(administrator, product))

        assert "Volver a Existencias" in body
        assert "Registrar otro conteo" not in body


class TestCountIdempotency:
    """One operation key guards exactly one count, even across retries."""

    def test_resending_the_same_count_should_report_already_applied_and_no_second_row(
        self,
    ) -> None:
        administrator, product = _controlled_product(quantity=12)
        key = str(uuid.uuid4())
        _submit_and_follow(administrator, product, {"count": "10", "operation_id": key})
        before = len(_movements(product))

        response, page = _submit_and_follow(
            administrator, product, {"count": "10", "operation_id": key}
        )
        body = page_body(page.content.decode())

        assert response.status_code == 302
        assert (
            "Este conteo ya estaba registrado: 10. "
            "La existencia actual no se modificó." in _text(page.content.decode())
        )
        assert 'data-count-outcome="already_applied"' in body
        assert len(_movements(product)) == before
        assert StockLevel.objects.get(product=product).quantity == 10
        assert _movements(product).filter(operation_id=uuid.UUID(key)).count() == 1, (
            "the key is reused, never re-applied"
        )

    def test_the_same_key_with_different_content_should_be_a_conflict_and_write_nothing(
        self,
    ) -> None:
        administrator, product = _controlled_product(quantity=12)
        key = str(uuid.uuid4())
        _submit_and_follow(administrator, product, {"count": "9", "operation_id": key})
        before = len(_movements(product))

        response, page = _submit_and_follow(
            administrator, product, {"count": "11", "operation_id": key}
        )
        body = page_body(page.content.decode())

        assert response.status_code == 302
        assert 'data-count-outcome="conflict"' in body
        assert escape(CONFLICT_MESSAGE.format(name=product.name)) in body
        assert "Conteo enviado: 11." in body
        assert len(_movements(product)) == before
        assert StockLevel.objects.get(product=product).quantity == 9
        assert 'name="count"' in body, "the conflict page keeps the count input"
        assert 'value="11"' in body, "the submitted value is kept for inspection"

    def test_a_conflict_should_never_be_worded_as_a_concurrent_balance_change(
        self,
    ) -> None:
        """BR-032's meaning is the operation key, never a moving balance."""
        administrator, product = _controlled_product(quantity=12)
        key = str(uuid.uuid4())
        _submit_and_follow(administrator, product, {"count": "9", "operation_id": key})

        _, page = _submit_and_follow(
            administrator, product, {"count": "11", "operation_id": key}
        )
        body = page_body(page.content.decode()).lower()

        assert escape(CONFLICT_MESSAGE.format(name=product.name)).lower() in body
        assert "la existencia cambió" not in body
        assert "el saldo cambió" not in body
        assert "otro usuario" not in body


class TestCountDraftContract:
    """The draft is scoped, minimal and cleared only by a definitive response."""

    def test_the_draft_should_be_keyed_per_user_and_per_product(self) -> None:
        administrator, product = _controlled_product()

        page = _open_page(administrator, product)

        assert _draft_key(administrator, product) in page

    def test_two_users_and_two_products_should_never_share_a_draft_key(self) -> None:
        administrator, product = _controlled_product()
        other_user = AdministratorFactory()
        other_product = ProductFactory(name="Galletas Dulces")
        _controlled(other_product, 5, actor=administrator)

        assert _draft_key(administrator, product) != _draft_key(other_user, product)
        assert _draft_key(administrator, product) != _draft_key(
            administrator, other_product
        )

    def test_the_draft_should_store_only_the_quantity_and_the_operation_key(
        self,
    ) -> None:
        administrator, product = _controlled_product()

        script = _draft_script(_open_page(administrator, product))

        assert "quantities" in script
        assert "operationId" in script
        assert "savedAt" in script
        assert "quantities[this.productId] = typed;" in script
        # The system balance is re-read from the server on every render; it is
        # never persisted as if it were the current one.
        assert "balance" not in script.lower()
        assert "existencia" not in script.lower()

    def test_the_key_should_be_minted_once_and_reused_on_every_retry(self) -> None:
        administrator, product = _controlled_product()

        script = _draft_script(_open_page(administrator, product))

        assert "if (!this.operationId) this.operationId = this.newOperationId();" in (
            script
        )
        # Only a fresh page adopts the draft's key; a conflict or refusal
        # answer keeps the key it was rendered with.
        assert re.search(
            r"if \(!this\.submitted\) \{\s*this\.operationId = draft\.operationId;",
            script,
        )

    def test_a_restored_draft_should_announce_itself_before_the_form(self) -> None:
        administrator, product = _controlled_product()

        body = page_body(_open_page(administrator, product))
        marker = body.index("data-count-draft-banner")
        banner = body[body.rindex("<div", 0, marker) : body.index('name="count"')]

        assert (
            "Se restauró un borrador guardado en este navegador. "
            "Revísalo antes de guardarlo." in banner
        )
        assert "Descartar borrador" in banner, (
            "the restore notice and its discard action share one banner"
        )
        assert 'x-show="restored"' in banner
        assert "x-cloak" in banner
        assert 'role="status"' in banner
        assert "Se recuperó un conteo sin enviar." not in body
        assert re.search(r"submitted:\s*false", body), "a fresh page may restore"

    def test_the_restored_banner_should_be_horizontal_with_the_action_on_the_right(
        self,
    ) -> None:
        """UIX-083: one fixed row on desktop, stacked only on narrow screens."""
        administrator, product = _controlled_product()

        body = page_body(_open_page(administrator, product))
        marker = body.index("data-count-draft-banner")
        banner = body[body.rindex("<div", 0, marker) : body.index('name="count"')]

        assert (
            "flex flex-col sm:flex-row sm:items-center sm:justify-between "
            "gap-3 rounded border border-blue-200 bg-blue-50 px-4 py-3 "
            "text-sm text-blue-800" in banner
        )
        assert 'x-show="showDraftBanner"' in banner
        assert "Descartar borrador" in banner

    def test_a_live_save_should_report_in_the_form_header_not_in_a_banner(
        self,
    ) -> None:
        """UIX-083: typing must not push the input down with a new banner."""
        administrator, product = _controlled_product()

        body = page_body(_open_page(administrator, product))
        script = _draft_script(_open_page(administrator, product))
        form_start = body.index("<form")
        form_end = body.index("</form>")
        status_start = body.index('id="draft-inline-status"')
        status_end = body.index("</div>", status_start)

        assert form_start < status_start < form_end
        assert 'x-show="showInlineStatus"' in body[status_start:status_end]
        assert "Borrador guardado" in body[status_start:status_end]
        assert "Descartar" in body[status_start:status_end]
        assert 'x-show="showDraftBanner"' not in body[status_start:status_end]
        assert "saved: false" in script
        assert "this.saved = true;" in script
        assert "this.saved = false;" in script
        assert re.search(
            r"get showDraftBanner\(\) \{.*?return this\.hasDraft && "
            r"\(this\.restored \|\| this\.submitted\);",
            script,
            re.DOTALL,
        )
        assert re.search(
            r"get showInlineStatus\(\) \{\s*return this\.hasDraft && "
            r"this\.saved && !this\.showDraftBanner;",
            script,
        )

    def test_a_refused_submission_should_not_claim_the_draft_was_never_sent(
        self,
    ) -> None:
        """The notice belongs to a restore, not to the answer to a POST."""
        administrator, product = _controlled_product(quantity=12)

        response = _submit(administrator, product, {"count": "-3"})
        markup = response.content.decode()
        body = page_body(markup)
        script = _draft_script(markup)

        assert response.status_code == 400
        assert re.search(r"submitted:\s*true", body)
        assert re.search(r"submitted:\s*false", body) is None
        assert 'value="-3"' in body, "the value that was refused is what stays"
        assert "if (!this.submitted) {" in script, (
            "a submission answer never overwrites its bound value from storage"
        )

    def test_the_discard_control_should_remove_the_draft_without_sending(self) -> None:
        administrator, product = _controlled_product()

        body = page_body(_open_page(administrator, product))
        script = _draft_script(_open_page(administrator, product))

        assert "Descartar borrador" in body
        assert "discardDraft" in body
        assert "window.sessionStorage.removeItem(this.storageKey);" in script

    def test_an_applied_result_should_mark_the_draft_for_clearing(self) -> None:
        administrator, product = _controlled_product(quantity=12)
        key = uuid.uuid4()

        _, page = _submit_and_follow(
            administrator, product, {"count": "10", "operation_id": str(key)}
        )
        body = page_body(page.content.decode())
        script = _draft_script(page.content.decode())

        assert 'data-count-outcome="applied"' in body
        assert f"operationId: '{key}'" in body, "the result carries its key"
        assert (
            'this.outcome === "applied" || this.outcome === "already_applied"' in script
        )
        # Only the draft the operation actually resolved may be cleared: an
        # older result URL reopened later never wipes a newer unsent count.
        assert re.search(
            r'if \(this\.outcome === "applied" \|\| this\.outcome === '
            r'"already_applied"\) \{\s*var resolved = this\.readDraft\(\);\s*'
            r"if \(!resolved \|\| resolved\.operationId === this\.operationId\)"
            r" \{\s*window\.sessionStorage\.removeItem\(this\.storageKey\);"
            r"\s*\}\s*return;",
            script,
        )

    def test_a_connection_error_should_keep_the_draft_until_a_definitive_answer(
        self,
    ) -> None:
        """The form persists before navigating and only a resolved row clears it.

        This is the server-observable half of the rule: the script saves on
        submit, and its only removal path is the definitive applied or
        already-applied outcome (plus the explicit discard).
        """
        administrator, product = _controlled_product()

        body = page_body(_open_page(administrator, product))

        # The draft is written before the browser leaves the page, so a
        # connection error or a lost response still leaves it (and its key)
        # available for the retry that the service answers idempotently. The
        # clearing side of the rule is pinned by the applied-result test.
        assert (
            'x-on:submit="if (blocked) { $event.preventDefault(); } '
            'else { persist(); }"' in body
        )
        assert 'x-on:input.debounce.300ms="persist()"' in body


class TestCountResultToken:
    """The redirect result is signed, user-bound and product-bound."""

    def test_a_crafted_result_should_render_nothing(self) -> None:
        administrator, product = _controlled_product()

        page = _login(administrator).get(_page_url(product, {"notice": "crafted"}))
        body = page_body(page.content.decode())

        assert "Conteo registrado con éxito" not in body
        assert "data-count-outcome=" not in body

    def test_a_tampered_result_should_render_nothing(self) -> None:
        administrator, product = _controlled_product(quantity=12)
        response, _ = _submit_and_follow(administrator, product, {"count": "10"})
        location = response["Location"]
        tampered = re.sub(r"notice=[^&]+", "notice=tampered", location)

        page = _login(administrator).get(tampered)
        body = page_body(page.content.decode())

        assert "Conteo registrado con éxito" not in body

    def test_another_users_result_should_render_nothing(self) -> None:
        administrator, product = _controlled_product(quantity=12)
        response, _ = _submit_and_follow(administrator, product, {"count": "10"})
        other = _admin_with(VIEW, ADJUST)

        page = _login(other).get(response["Location"])
        body = page_body(page.content.decode())

        assert "Conteo registrado con éxito" not in body

    def test_a_result_for_another_product_should_render_nothing(self) -> None:
        administrator, product = _controlled_product(quantity=12)
        other_product = ProductFactory(name="Galletas Dulces")
        _controlled(other_product, 5, actor=administrator)
        response, _ = _submit_and_follow(administrator, product, {"count": "10"})
        moved = response["Location"].replace(str(product.pk), str(other_product.pk))

        page = _login(administrator).get(moved)
        body = page_body(page.content.decode())

        assert "Conteo registrado con éxito" not in body


class TestCountControlCycle:
    """A frozen balance accepts no count, and the page says why."""

    def test_an_invalid_count_on_a_frozen_product_should_still_show_the_complaint(
        self,
    ) -> None:
        """The closed form still reports why the submitted value was refused."""
        administrator, product = _controlled_product(quantity=12)
        _open_page(administrator, product)
        deactivate_stock_control(product, actor=administrator)

        response, page = _submit_and_follow(administrator, product, {"count": "-3"})
        body = page_body(page.content.decode())

        assert response.status_code == 400
        assert COUNT_ERROR in body
        assert "Sin control activo: actívelo primero." in body
        assert len(_movements(product)) == 1

    def test_control_deactivated_after_the_page_opened_should_refuse_the_save(
        self,
    ) -> None:
        administrator, product = _controlled_product(quantity=12)
        assert "Existencia actual registrada" in _open_page(administrator, product)
        deactivate_stock_control(product, actor=administrator)

        response, page = _submit_and_follow(administrator, product, {"count": "10"})
        body = page_body(page.content.decode())

        assert response.status_code == 400
        assert INACTIVE_ERROR in body
        assert 'name="count"' not in body, "no field survives a frozen balance"
        assert StockLevel.objects.get(product=product).quantity == 12
        assert len(_movements(product)) == 1, "only the activation movement"

    def test_a_commercially_inactive_product_should_still_be_countable(self) -> None:
        product = ProductFactory(name="Yogur Natural", is_active=False)
        _controlled(product, 8, actor=AdministratorFactory())
        administrator = _admin_with(VIEW, ADJUST)

        response, page = _submit_and_follow(administrator, product, {"count": "5"})

        assert response.status_code == 302
        assert (
            "Conteo registrado con éxito. Nueva existencia: 5 "
            "(Anterior: 8 | Ajuste: -3 unidades)." in _text(page.content.decode())
        )
        assert StockLevel.objects.get(product=product).quantity == 5

    def test_a_conflict_after_a_freeze_should_still_show_the_submitted_count(
        self,
    ) -> None:
        """The BR-032 classification precedes the control check (ticket 04)."""
        administrator, product = _controlled_product(quantity=12)
        key = str(uuid.uuid4())
        _submit_and_follow(administrator, product, {"count": "9", "operation_id": key})

        response = _submit(administrator, product, {"count": "11", "operation_id": key})
        deactivate_stock_control(product, actor=administrator)
        page = _login(administrator).get(response["Location"])
        body = page_body(page.content.decode())

        assert "Conteo enviado: 11." in body
        assert 'name="count"' not in body, "no field survives a frozen balance"
        assert "Sin control activo: actívelo primero." in body
        assert StockLevel.objects.get(product=product).quantity == 9


class TestCountPageListState:
    """The filtered list survives going to the count and coming back."""

    def test_the_page_should_offer_a_return_to_the_same_filtered_list(self) -> None:
        administrator, product = _controlled_product()

        body = page_body(
            _open_page(
                administrator,
                product,
                {"q": "papas", "state": "low", "page": "2"},
            )
        )

        assert 'href="/inventario/?state=low&amp;q=papas&amp;page=2"' in body

    def test_a_non_htmx_save_should_redirect_to_the_page_with_its_result(self) -> None:
        administrator, product = _controlled_product(quantity=12)

        response = _submit(administrator, product, {"count": "10"})

        assert response.status_code == 302
        assert response["Location"].startswith(f"/inventario/{product.pk}/conteo/?")
        assert "notice=" in response["Location"]
        assert (
            "Conteo registrado con éxito. Nueva existencia: 10 "
            "(Anterior: 12 | Ajuste: -2 unidades)."
            in _text(_login(administrator).get(response["Location"]).content.decode())
        )
