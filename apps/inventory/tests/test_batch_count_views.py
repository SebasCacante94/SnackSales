"""HTTP-seam tests for the Conteo masivo page (``inventory:batch_count``).

Ticket 05 turns the shipped batch-counting service into a shelf walk: one page
listing every Product, one count field per Product, one operation key per
submission and one transaction per submitted Product. This suite pins the
screen's contract over HTTP - the Existencias entry point, the whole-catalog
listing, the disabled uncontrolled rows, the four BR-032 categories rendered
per row, the repeated-Product refusal, the untouched-Product silence, the
redirect-after-post that keeps a refresh clean, and the idempotent retry under
the same key.
"""

from __future__ import annotations

import re
import uuid
from typing import Any, cast
from urllib.parse import urlencode

import pytest
from django.test import Client
from django.urls import reverse
from django.utils.html import escape

from apps.accounts.models import User
from apps.accounts.tests.factories import (
    AdminFactory,
    VendorFactory,
)
from apps.inventory.models import StockLevel, StockMovement
from apps.inventory.tests.http_auth import _admin_with, _login
from apps.inventory.tests.stock_list_support import (
    _controlled,
    _controlled_product,
    _html,
    _last_movement,
    _movements,
    _sum_of_deltas,
)
from apps.products.models import Product
from apps.products.tests.factories import ProductFactory
from tests.markup import page_body

pytestmark = pytest.mark.django_db

VIEW = "inventory.view"
ADJUST = "inventory.adjust"
CONFIGURE = "inventory.configure"

#: The house style for a form error rendered next to its field.
FIELD_ERROR = 'class="mt-1 text-sm text-red-600"'

#: The exact sentence a frozen balance is refused with.
INACTIVE_ERROR = "no tiene el control de existencias activo"

#: The withhold explanation an uncontrolled row carries.
UNCONTROLLED_NOTE = "Sin control activo: actívelo primero."

_CELL_RE = re.compile(r"<td[^>]*>(.*?)</td>", re.DOTALL)
_TAG_RE = re.compile(r"<[^>]+>")
_SUMMARY_RE = re.compile(
    r'data-batch-summary-value="([^"]+)"[^>]*>\s*(\d+)\s*<', re.DOTALL
)


def _batch_url(params: dict[str, str] | None = None) -> str:
    """The Conteo masivo URL, optionally carrying the Existencias list state."""
    url = reverse("inventory:batch_count")
    if params:
        url = f"{url}?{urlencode(params)}"
    return url


def _open_page(user: User, params: dict[str, str] | None = None) -> str:
    """Return the rendered Conteo masivo page for ``user``."""
    return _login(user).get(_batch_url(params)).content.decode()


def _submit_raw(http: Client, data: Any, params: dict[str, str] | None = None) -> Any:
    """POST one shelf walk without following the redirect."""
    return http.post(_batch_url(params), data)


def _submit(user: User, data: Any, params: dict[str, str] | None = None) -> Any:
    """POST one shelf walk and follow its PRG redirect on the same session.

    A successful batch answers 302; the result table lives on the redirected
    GET, so a test that inspects the confirmation must follow it exactly as
    the browser does. A refusal answers 400 in place and is returned as is.
    """
    http = _login(user)
    response = _submit_raw(http, data, params)
    if response.status_code == 302:
        return http.get(response["Location"])
    return response


def _submit_pairs(user: User, pairs: list[tuple[str, str]]) -> Any:
    """POST a crafted, repeated-field body and follow the PRG redirect.

    A browser renders one field per Product, so a repeated Product is only
    reachable by a hand-built form body. The URL-encoded path keeps both
    values of the same key, which is exactly what this suite must prove the
    server refuses.
    """
    http = _login(user)
    response = http.post(
        _batch_url(),
        data=urlencode(pairs),
        content_type="application/x-www-form-urlencoded",
    )
    if response.status_code == 302:
        return http.get(response["Location"])
    return response


def _payload(counts: dict[Product, str], *, key: str) -> dict[str, str]:
    """Build the form payload of one batch, one typed count per Product."""
    payload = {f"count_{product.pk}": value for product, value in counts.items()}
    payload["operation_id"] = key
    return payload


def _table(markup: str) -> str:
    """Return the ``<tbody>`` slice of the batch table."""
    body = page_body(markup)
    start = body.index("<tbody>")
    end = body.index("</tbody>", start)
    return body[start:end]


def _row_for(markup: str, name: str) -> str:
    """Return the single table row whose Producto cell holds ``name``."""
    rows = [row for row in _table(markup).split("<tr") if name in row]
    assert len(rows) == 1, f"expected exactly one row for {name!r}, got {len(rows)}"
    return rows[0]


def _cells(row: str) -> list[str]:
    """Return the inner HTML of each cell of one batch row, in column order."""
    cells = [cell.strip() for cell in _CELL_RE.findall(row)]
    assert len(cells) == 4, f"expected 4 columns, got {len(cells)}"
    return cells


def _input_tag(row: str, product: Product) -> str:
    """Return the count input of ``product`` as rendered inside ``row``."""
    match = re.search(rf'<input[^>]*name="count_{product.pk}"[^>]*>', row)
    assert match is not None, f"no count field for {product.name!r} in its row"
    return match.group(0)


def _summary_counts(markup: str) -> dict[str, int]:
    """Return the four summary counters rendered as cards."""
    return {key: int(count) for key, count in _SUMMARY_RE.findall(markup)}


def _visible_text(markup: str) -> str:
    """Return the visible text of a cell, ignoring attributes such as title."""
    return re.sub(r"\s+", " ", _TAG_RE.sub(" ", markup)).strip()


class TestBatchCountPermissions:
    """``inventory.adjust`` gates the entry point, the page and the save."""

    def test_existencias_header_should_offer_the_shelf_walk_to_an_adjust_holder(
        self,
    ) -> None:
        administrator = _admin_with(VIEW, ADJUST)
        ProductFactory(name="Papas Clásicas")

        body = _html(administrator)

        assert f'href="{_batch_url()}"' in body
        assert "Conteo masivo" in body

    def test_view_only_holder_should_not_be_offered_the_shelf_walk(self) -> None:
        administrator = _admin_with(VIEW)
        ProductFactory(name="Papas Clásicas")

        body = _html(administrator)

        assert f'href="{_batch_url()}"' not in body
        assert "Conteo masivo" not in body

    def test_page_without_adjust_should_be_forbidden(self) -> None:
        response = _login(_admin_with(VIEW)).get(_batch_url())

        assert response.status_code == 403

    def test_adjust_only_viewer_should_be_forbidden(self) -> None:
        """The page reads every balance and both exits return to Existencias."""
        response = _login(_admin_with(ADJUST)).get(_batch_url())

        assert response.status_code == 403

    def test_save_without_adjust_should_be_forbidden_and_write_nothing(self) -> None:
        _, product = _controlled_product(quantity=10)

        response = _submit(
            _admin_with(VIEW),
            _payload({product: "8"}, key=str(uuid.uuid4())),
        )

        assert response.status_code == 403
        assert StockLevel.objects.get(product=product).quantity == 10
        assert len(_movements(product)) == 1

    def test_usuario_general_should_be_forbidden(self) -> None:
        response = _login(VendorFactory()).get(_batch_url())

        assert response.status_code == 403

    def test_anonymous_should_be_redirected_to_login(self) -> None:
        response = Client().get(_batch_url())

        assert response.status_code == 302
        assert "login" in response["Location"]

    def test_technical_superuser_should_be_redirected_to_admin(self) -> None:
        response = _login(AdminFactory()).get(_batch_url())

        assert response.status_code == 302
        assert "/admin/" in response["Location"]

    def test_route_is_the_agreed_one(self) -> None:
        assert _batch_url() == "/inventario/conteo-masivo/"


class TestOpeningTheBatchPage:
    """Every Product is listed, with only controlled ones accepting a count."""

    def test_the_page_should_list_every_product_with_its_system_existence(
        self,
    ) -> None:
        administrator, controlled = _controlled_product(quantity=1250)
        ProductFactory(name="Yogur Natural")

        body = page_body(_open_page(administrator))

        assert "Papas Clásicas" in body
        assert "Yogur Natural" in body
        assert _cells(_row_for(_open_page(administrator), "Papas Clásicas"))[1] == (
            "1.250"
        )
        assert StockLevel.objects.filter(product=controlled).exists()

    def test_a_controlled_product_should_render_an_editable_count_field(
        self,
    ) -> None:
        administrator, product = _controlled_product()

        row = _row_for(_open_page(administrator), "Papas Clásicas")

        tag = _input_tag(row, product)
        assert 'disabled="disabled"' not in tag
        assert f'name="count_{product.pk}"' in tag
        assert 'type="number"' in tag
        assert 'min="0"' in tag
        assert 'step="1"' in tag
        assert "x-on:keydown" in tag
        assert "$event.key === &#x27;-&#x27;" in tag
        assert "$event.preventDefault()" in tag
        assert "invalid:border-red-500" in tag
        assert "invalid:bg-red-50" in tag

    def test_the_table_should_use_fixed_column_widths(self) -> None:
        administrator, _ = _controlled_product()

        body = page_body(_open_page(administrator))

        assert "table-fixed" in body
        assert "w-[35%]" in body
        assert body.count("w-[20%]") == 2
        assert "w-[25%]" in body

    def test_an_uncontrolled_product_should_render_disabled_with_the_reason(
        self,
    ) -> None:
        administrator = _admin_with(VIEW, ADJUST)
        product = cast(Product, ProductFactory(name="Yogur Natural"))

        row = _row_for(_open_page(administrator), "Yogur Natural")

        tag = _input_tag(row, product)
        assert 'disabled="disabled"' in tag
        assert "disabled:bg-gray-100" in tag
        assert "disabled:cursor-not-allowed" in tag
        assert UNCONTROLLED_NOTE in row
        assert not StockLevel.objects.filter(product=product).exists()

    def test_an_uncontrolled_product_should_show_a_dash_not_a_zero(self) -> None:
        administrator = _admin_with(VIEW, ADJUST)
        ProductFactory(name="Yogur Natural")

        cells = _cells(_row_for(_open_page(administrator), "Yogur Natural"))

        assert cells[1] == "\u2014"
        assert "0" not in cells[1]

    def test_a_commercially_inactive_product_should_keep_its_chip_and_a_field(
        self,
    ) -> None:
        administrator = _admin_with(VIEW, ADJUST, CONFIGURE)
        product = cast(Product, ProductFactory(name="Yogur Natural", is_active=False))
        _controlled(product, 8, actor=administrator)

        row = _row_for(_open_page(administrator), "Yogur Natural")

        assert "Producto inactivo" in row
        assert 'disabled="disabled"' not in _input_tag(row, product)

    def test_the_page_should_render_one_field_per_product(self) -> None:
        administrator, first = _controlled_product()
        second = cast(Product, ProductFactory(name="Galletas Dulces"))
        _controlled(second, 4, actor=administrator)

        body = page_body(_open_page(administrator))

        assert body.count(f'name="count_{first.pk}"') == 1
        assert body.count(f'name="count_{second.pk}"') == 1

    def test_the_form_should_carry_one_operation_key_for_the_whole_walk(
        self,
    ) -> None:
        administrator, _ = _controlled_product()

        body = page_body(_open_page(administrator))

        assert body.count('name="operation_id"') == 1
        assert re.search(
            r'name="operation_id"[^>]*value="[0-9a-f]{8}-[0-9a-f]{4}-'
            r'[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"',
            body,
        )
        assert 'hx-boost="false"' in body
        assert 'x-data="{}"' in body
        assert "Registrar conteos" in body

    def test_the_page_should_extend_the_application_shell(self) -> None:
        administrator, _ = _controlled_product()

        page = _open_page(administrator)

        assert 'id="main-content"' in page
        assert 'data-page-title="Conteo masivo"' in page
        assert 'class="shell-sidebar' in page

    def test_an_empty_catalog_should_say_so_instead_of_rendering_a_table(self) -> None:
        administrator = _admin_with(VIEW, ADJUST)

        body = page_body(_open_page(administrator))

        assert "Todavía no hay productos registrados." in body
        assert "<tbody>" not in body

    def test_the_page_should_carry_the_existencias_list_state(self) -> None:
        administrator, _ = _controlled_product()

        body = page_body(
            _open_page(
                administrator,
                {"state": "low", "q": "papas", "page": "2"},
            )
        )

        assert 'href="/inventario/?state=low&amp;q=papas&amp;page=2"' in body
        assert (
            'action="/inventario/conteo-masivo/'
            '?state=low&amp;q=papas&amp;page=2"' in body
        )

    def test_products_should_be_listed_in_alphabetical_order(self) -> None:
        administrator = _admin_with(VIEW, ADJUST, CONFIGURE)
        for name in ("Zeta", "Alfa", "Media"):
            _controlled(
                cast(Product, ProductFactory(name=name)), 1, actor=administrator
            )

        body = _table(_open_page(administrator))

        assert body.index("Alfa") < body.index("Media") < body.index("Zeta")


class TestBatchCountSubmission:
    """Only typed fields are submitted, and each row is classified."""

    def test_only_products_with_a_typed_quantity_should_be_counted(self) -> None:
        administrator, first = _controlled_product(quantity=10)
        second = cast(Product, ProductFactory(name="Galletas Dulces"))
        _controlled(second, 4, actor=administrator)
        key = str(uuid.uuid4())

        response = _submit(administrator, _payload({first: "8"}, key=key))

        assert response.status_code == 200
        assert StockLevel.objects.get(product=first).quantity == 8
        assert StockLevel.objects.get(product=second).quantity == 4
        assert _last_movement(second).kind == StockMovement.Kind.INITIAL

    def test_an_applied_row_should_show_the_count_and_the_resulting_balance(
        self,
    ) -> None:
        administrator, product = _controlled_product(quantity=12)
        key = str(uuid.uuid4())

        response = _submit(administrator, _payload({product: "10"}, key=key))
        row = _row_for(response.content.decode(), "Papas Clásicas")
        result = _cells(row)[3]
        tag = _input_tag(row, product)

        assert 'data-batch-outcome="applied"' in row
        assert 'data-batch-result-badge="applied"' in result
        assert "bg-green-100" in result
        assert "Aplicado" in result
        assert "Conteo: 10" in result
        assert "Existencia resultante: 10" in result
        # A resolved row starts the next shelf walk from a clean, editable
        # field instead of a frozen value that looks like a broken form.
        assert 'disabled="disabled"' not in tag
        assert 'value="10"' not in tag
        assert StockLevel.objects.get(product=product).quantity == 10
        assert StockLevel.objects.get(product=product).quantity == _sum_of_deltas(
            product
        )

    def test_an_applied_row_should_show_grouped_units(self) -> None:
        administrator, product = _controlled_product(quantity=10)

        response = _submit(
            administrator,
            _payload({product: "1250"}, key=str(uuid.uuid4())),
        )
        result = _cells(_row_for(response.content.decode(), "Papas Clásicas"))[3]

        assert "Conteo: 1.250." in result
        assert "Existencia resultante: 1.250." in result

    def test_a_zero_count_should_be_applied_and_kept_as_evidence(self) -> None:
        administrator, product = _controlled_product(quantity=12)

        response = _submit(
            administrator,
            _payload({product: "0"}, key=str(uuid.uuid4())),
        )

        assert response.status_code == 200
        assert 'data-batch-outcome="applied"' in _row_for(
            response.content.decode(), "Papas Clásicas"
        )
        movement = _last_movement(product)
        assert movement.kind == StockMovement.Kind.COUNT_ADJUSTMENT
        assert movement.delta == -12
        assert movement.balance_after == 0

    def test_an_error_row_should_not_discard_the_rows_that_applied(self) -> None:
        administrator, first = _controlled_product(quantity=10)
        second = cast(Product, ProductFactory(name="Galletas Dulces"))
        _controlled(second, 4, actor=administrator)
        key = str(uuid.uuid4())

        response = _submit(administrator, _payload({first: "8", second: "-1"}, key=key))
        body = response.content.decode()

        assert response.status_code == 200
        assert 'data-batch-outcome="applied"' in _row_for(body, "Papas Clásicas")
        error_row = _row_for(body, "Galletas Dulces")
        result = _cells(error_row)[3]
        visible = _visible_text(result)
        tag = _input_tag(error_row, second)
        assert 'data-batch-outcome="error"' in error_row
        assert 'data-batch-result-badge="error"' in result
        assert "bg-red-100" in result
        assert "Error" in visible
        assert "Debe ser mayor o igual a 0." in visible
        assert "El conteo debe ser un número entero" not in visible
        assert "El conteo debe ser un número entero" in result, "the badge tooltip"
        assert 'value="-1"' in tag
        assert 'disabled="disabled"' not in tag
        assert " border-red-500" in tag
        assert " bg-red-50" in tag
        assert 'aria-invalid="true"' in tag
        assert StockLevel.objects.get(product=first).quantity == 8
        assert StockLevel.objects.get(product=second).quantity == 4
        assert _last_movement(second).kind == StockMovement.Kind.INITIAL

    def test_an_uncontrolled_product_post_should_be_an_error_and_create_nothing(
        self,
    ) -> None:
        administrator = _admin_with(VIEW, ADJUST)
        product = cast(Product, ProductFactory(name="Yogur Natural"))
        key = str(uuid.uuid4())

        response = _submit(administrator, _payload({product: "3"}, key=key))

        assert response.status_code == 200
        row = _row_for(response.content.decode(), "Yogur Natural")
        assert 'data-batch-outcome="error"' in row
        assert INACTIVE_ERROR in _cells(row)[3]
        assert not StockLevel.objects.filter(product=product).exists()
        assert not StockMovement.objects.filter(product=product).exists()

    def test_a_commercially_inactive_product_should_still_be_countable(self) -> None:
        administrator = _admin_with(VIEW, ADJUST, CONFIGURE)
        product = cast(Product, ProductFactory(name="Yogur Natural", is_active=False))
        _controlled(product, 8, actor=administrator)

        response = _submit(
            administrator,
            _payload({product: "5"}, key=str(uuid.uuid4())),
        )

        assert response.status_code == 200
        row = _row_for(response.content.decode(), "Yogur Natural")
        assert 'data-batch-outcome="applied"' in row
        assert "Producto inactivo" in row
        assert StockLevel.objects.get(product=product).quantity == 5

    def test_a_fractional_count_should_be_refused_with_nothing_applied(self) -> None:
        administrator, product = _controlled_product(quantity=10)

        response = _submit(
            administrator,
            _payload({product: "2.5"}, key=str(uuid.uuid4())),
        )
        body = page_body(response.content.decode())

        assert response.status_code == 400
        assert FIELD_ERROR in body
        tag = _input_tag(_row_for(response.content.decode(), "Papas Clásicas"), product)
        assert " border-red-500" in tag
        assert " bg-red-50" in tag
        assert 'aria-invalid="true"' in tag
        assert StockLevel.objects.get(product=product).quantity == 10
        assert len(_movements(product)) == 1

    def test_an_empty_submission_should_be_refused_with_nothing_applied(self) -> None:
        administrator, product = _controlled_product(quantity=10)

        response = _submit(administrator, {"operation_id": str(uuid.uuid4())})
        body = page_body(response.content.decode())

        assert response.status_code == 400
        assert "Escribe al menos un conteo para registrar." in body
        assert StockLevel.objects.get(product=product).quantity == 10
        assert len(_movements(product)) == 1

    def test_an_invalid_operation_key_should_be_refused_with_nothing_applied(
        self,
    ) -> None:
        administrator, product = _controlled_product(quantity=10)

        response = _submit(
            administrator,
            {"count_" + str(product.pk): "8", "operation_id": "not-a-uuid"},
        )
        body = page_body(response.content.decode())

        assert response.status_code == 400
        assert FIELD_ERROR in body
        assert StockLevel.objects.get(product=product).quantity == 10
        assert len(_movements(product)) == 1

    def test_a_missing_operation_key_should_be_refused_with_nothing_applied(
        self,
    ) -> None:
        administrator, product = _controlled_product(quantity=10)

        response = _submit(administrator, {"count_" + str(product.pk): "8"})
        body = page_body(response.content.decode())

        assert response.status_code == 400
        assert FIELD_ERROR in body
        assert StockLevel.objects.get(product=product).quantity == 10
        assert len(_movements(product)) == 1

    def test_the_response_should_summarise_the_four_categories(self) -> None:
        administrator, first = _controlled_product(quantity=10)
        second = cast(Product, ProductFactory(name="Galletas Dulces"))
        _controlled(second, 4, actor=administrator)

        response = _submit(
            administrator,
            _payload({first: "8", second: "-1"}, key=str(uuid.uuid4())),
        )
        summary = page_body(response.content.decode())

        assert _summary_counts(summary) == {
            "applied": 1,
            "already_applied": 0,
            "conflicts": 0,
            "errors": 1,
        }
        assert "Aplicados" in summary
        assert "Ya aplicados" in summary
        assert "Conflictos" in summary
        assert "Errores" in summary

    def test_a_duplicate_summary_should_match_the_one_row_the_screen_renders(
        self,
    ) -> None:
        """A crafted duplicate is two service rows but one rendered Product."""
        administrator, product = _controlled_product(quantity=10)
        key = str(uuid.uuid4())
        data = [
            ("operation_id", key),
            (f"count_{product.pk}", "8"),
            (f"count_{product.pk}", "9"),
        ]

        response = _submit_pairs(administrator, data)
        summary = page_body(response.content.decode())

        assert _summary_counts(summary)["conflicts"] == 1
        assert _summary_counts(summary)["applied"] == 0


class TestBatchCountIdempotency:
    """One operation key guards one count per Product, across retries."""

    def test_resending_the_same_batch_should_report_already_applied_and_write_nothing(
        self,
    ) -> None:
        administrator, product = _controlled_product(quantity=12)
        key = str(uuid.uuid4())
        _submit(administrator, _payload({product: "10"}, key=key))
        before = len(_movements(product))

        response = _submit(administrator, _payload({product: "10"}, key=key))
        row = _row_for(response.content.decode(), "Papas Clásicas")
        tag = _input_tag(row, product)

        assert response.status_code == 200
        assert 'data-batch-outcome="already_applied"' in row
        assert 'data-batch-result-badge="already_applied"' in _cells(row)[3]
        assert "Ya aplicado" in _cells(row)[3]
        assert "no se agregó otro" in _cells(row)[3]
        assert 'disabled="disabled"' not in tag
        assert 'value="10"' not in tag
        assert len(_movements(product)) == before
        assert StockLevel.objects.get(product=product).quantity == 10
        assert _movements(product).filter(operation_id=uuid.UUID(key)).count() == 1

    def test_retrying_an_interrupted_batch_should_apply_only_the_remaining_rows(
        self,
    ) -> None:
        administrator, first = _controlled_product(quantity=10)
        second = cast(Product, ProductFactory(name="Galletas Dulces"))
        _controlled(second, 4, actor=administrator)
        key = str(uuid.uuid4())
        _submit(administrator, _payload({first: "8", second: "-1"}, key=key))
        first_movements = len(_movements(first))

        response = _submit(administrator, _payload({first: "8", second: "3"}, key=key))
        body = response.content.decode()

        assert response.status_code == 200
        assert 'data-batch-outcome="already_applied"' in _row_for(
            body, "Papas Clásicas"
        )
        assert 'data-batch-outcome="applied"' in _row_for(body, "Galletas Dulces")
        assert len(_movements(first)) == first_movements
        assert StockLevel.objects.get(product=first).quantity == 8
        assert StockLevel.objects.get(product=second).quantity == 3

    def test_the_same_key_with_different_content_should_be_a_conflict_and_write_nothing(
        self,
    ) -> None:
        administrator, product = _controlled_product(quantity=12)
        key = str(uuid.uuid4())
        _submit(administrator, _payload({product: "10"}, key=key))
        before = len(_movements(product))

        response = _submit(administrator, _payload({product: "9"}, key=key))
        row = _row_for(response.content.decode(), "Papas Clásicas")

        assert response.status_code == 200
        assert 'data-batch-outcome="conflict"' in row
        assert 'data-batch-result-badge="conflict"' in _cells(row)[3]
        assert "bg-amber-100" in _cells(row)[3]
        assert "Conflicto" in _cells(row)[3]
        assert "valores distintos a los enviados" in _cells(row)[3]
        assert 'value="9"' in _input_tag(row, product)
        assert " border-red-500" not in _input_tag(row, product)
        assert 'aria-invalid="true"' not in _input_tag(row, product)
        assert len(_movements(product)) == before
        assert StockLevel.objects.get(product=product).quantity == 10

    def test_a_product_repeated_in_one_submission_should_be_a_conflict(
        self,
    ) -> None:
        administrator, product = _controlled_product(quantity=10)
        key = str(uuid.uuid4())
        data = [
            ("operation_id", key),
            (f"count_{product.pk}", "8"),
            (f"count_{product.pk}", "9"),
        ]

        response = _submit_pairs(administrator, data)
        row = _row_for(response.content.decode(), "Papas Clásicas")

        assert response.status_code == 200
        assert 'data-batch-outcome="conflict"' in row
        assert "aparece más de una vez" in _cells(row)[3]
        assert len(_movements(product)) == 1
        assert StockLevel.objects.get(product=product).quantity == 10

    def test_a_repeated_product_message_should_name_the_product(self) -> None:
        administrator, product = _controlled_product(quantity=10)
        key = str(uuid.uuid4())
        data = [
            ("operation_id", key),
            (f"count_{product.pk}", "8"),
            (f"count_{product.pk}", "9"),
        ]

        response = _submit_pairs(administrator, data)

        assert escape("El producto 'Papas Clásicas' aparece más de una vez") in (
            response.content.decode()
        )


class TestBatchCountPostRedirect:
    """A successful batch answers 302 and its result lives on a clean GET."""

    def test_a_successful_batch_should_redirect_with_a_result_token(self) -> None:
        administrator, product = _controlled_product(quantity=12)
        http = _login(administrator)

        response = _submit_raw(http, _payload({product: "10"}, key=str(uuid.uuid4())))

        assert response.status_code == 302
        assert response["Location"].startswith("/inventario/conteo-masivo/?")
        assert "result=" in response["Location"]
        page = http.get(response["Location"])
        assert page.status_code == 200
        assert 'data-batch-outcome="applied"' in page.content.decode()

    def test_the_redirect_should_preserve_the_existencias_list_state(self) -> None:
        administrator, product = _controlled_product(quantity=12)
        http = _login(administrator)

        response = _submit_raw(
            http,
            _payload({product: "10"}, key=str(uuid.uuid4())),
            {"state": "low", "q": "papas", "page": "2"},
        )
        location = response["Location"]

        assert "state=low" in location
        assert "q=papas" in location
        assert "page=2" in location
        assert "result=" in location

    def test_refreshing_the_result_page_should_get_a_clean_form_without_reposting(
        self,
    ) -> None:
        administrator, product = _controlled_product(quantity=12)
        http = _login(administrator)
        response = _submit_raw(http, _payload({product: "10"}, key=str(uuid.uuid4())))
        location = response["Location"]
        http.get(location)
        movements = len(_movements(product))

        refreshed = http.get(location)
        body = page_body(refreshed.content.decode())

        assert refreshed.status_code == 200
        assert "Resultado del conteo masivo" not in body
        assert "data-batch-outcome=" not in body
        assert 'name="count_' in body
        assert len(_movements(product)) == movements, "a refresh never re-applies"
        assert StockLevel.objects.get(product=product).quantity == 10

    def test_the_result_page_should_carry_a_fresh_operation_key(self) -> None:
        administrator, product = _controlled_product(quantity=12)
        submitted_key = str(uuid.uuid4())
        http = _login(administrator)
        response = _submit_raw(http, _payload({product: "10"}, key=submitted_key))

        page = http.get(response["Location"])
        body = page_body(page.content.decode())

        assert submitted_key not in body
        assert re.search(
            r'name="operation_id"[^>]*value="[0-9a-f]{8}-[0-9a-f]{4}-'
            r'[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"',
            body,
        )

    def test_a_result_token_should_be_bound_to_the_session_that_produced_it(
        self,
    ) -> None:
        administrator, product = _controlled_product(quantity=12)
        response = _submit_raw(
            _login(administrator),
            _payload({product: "10"}, key=str(uuid.uuid4())),
        )

        other = _login(_admin_with(VIEW, ADJUST))
        page = other.get(response["Location"])
        body = page_body(page.content.decode())

        assert "data-batch-outcome=" not in body
        assert "Resultado del conteo masivo" not in body
        assert 'name="count_' in body

    def test_a_stale_or_unknown_result_token_should_render_a_clean_form(self) -> None:
        administrator, _ = _controlled_product(quantity=12)

        page = _login(administrator).get(_batch_url({"result": "unknown"}))
        body = page_body(page.content.decode())

        assert "data-batch-outcome=" not in body
        assert "Resultado del conteo masivo" not in body
        assert 'name="count_' in body


class TestBatchCountNoBrowserDraft:
    """The batch page keeps no local draft; its result is the record."""

    def test_the_page_should_ship_no_draft_component_or_storage_routine(self) -> None:
        administrator, _ = _controlled_product()

        body = page_body(_open_page(administrator))

        assert "batchCountDraft" not in body
        assert "sessionStorage" not in body
        assert "Borrador de este conteo" not in body
        assert "Descartar borrador" not in body
        assert "persist()" not in body

    def test_a_submission_should_not_render_a_draft_banner(self) -> None:
        administrator, product = _controlled_product(quantity=12)
        http = _login(administrator)

        response = _submit_raw(http, _payload({product: "10"}, key=str(uuid.uuid4())))
        body = http.get(response["Location"]).content.decode()

        assert "Borrador de este conteo" not in body
        assert "Se restauró un borrador" not in body


class TestBatchCountResultPresentation:
    """The result page is scannable: cards for the summary, badges per row."""

    def test_applied_and_error_rows_should_use_distinct_badge_colors(self) -> None:
        administrator, first = _controlled_product(quantity=10)
        second = cast(Product, ProductFactory(name="Galletas Dulces"))
        _controlled(second, 4, actor=administrator)

        response = _submit(
            administrator,
            _payload({first: "8", second: "-1"}, key=str(uuid.uuid4())),
        )
        body = response.content.decode()

        assert "bg-green-100" in _cells(_row_for(body, "Papas Clásicas"))[3]
        assert "bg-red-100" in _cells(_row_for(body, "Galletas Dulces"))[3]

    def test_a_conflict_row_should_use_the_amber_badge(self) -> None:
        administrator, product = _controlled_product(quantity=12)
        key = str(uuid.uuid4())
        _submit(administrator, _payload({product: "10"}, key=key))

        response = _submit(administrator, _payload({product: "9"}, key=key))
        result = _cells(_row_for(response.content.decode(), "Papas Clásicas"))[3]

        assert "bg-amber-100" in result
        assert "Conflicto" in result

    def test_the_summary_should_render_four_coloured_counters(self) -> None:
        administrator, product = _controlled_product(quantity=12)

        response = _submit(
            administrator,
            _payload({product: "10"}, key=str(uuid.uuid4())),
        )
        body = page_body(response.content.decode())

        assert 'data-batch-summary="applied"' in body
        assert 'data-batch-summary="already_applied"' in body
        assert 'data-batch-summary="conflicts"' in body
        assert 'data-batch-summary="errors"' in body
        assert _summary_counts(body)["applied"] == 1
