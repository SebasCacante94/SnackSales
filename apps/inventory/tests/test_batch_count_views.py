"""HTTP-seam tests for the Conteo masivo page (``inventory:batch_count``).

Ticket 05 turns the shipped batch-counting service into a shelf walk: one page
listing every Product, one count field per Product, one operation key per
submission and one transaction per submitted Product. This suite pins the
screen's contract over HTTP - the Existencias entry point, the whole-catalog
listing, the disabled uncontrolled rows, the four BR-032 categories rendered
per row, the repeated-Product refusal, the untouched-Product silence, the
idempotent retry under the same key and the server-observable half of the
per-user batch draft.

The draft itself is browser state (``sessionStorage``), so the deepest rules
pinned here are the markup and script contract around it; the key-reuse
guarantee is proven end to end through the service's ``(operation_id,
product)`` idempotency.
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
    AdministratorFactory,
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
_INLINE_SCRIPT_RE = re.compile(r"<script>(.*?)</script>", re.DOTALL)


def _batch_url(params: dict[str, str] | None = None) -> str:
    """The Conteo masivo URL, optionally carrying the Existencias list state."""
    url = reverse("inventory:batch_count")
    if params:
        url = f"{url}?{urlencode(params)}"
    return url


def _open_page(user: User, params: dict[str, str] | None = None) -> str:
    """Return the rendered Conteo masivo page for ``user``."""
    return _login(user).get(_batch_url(params)).content.decode()


def _submit(user: User, data: Any, params: dict[str, str] | None = None) -> Any:
    """POST one shelf walk to the page, as its form does."""
    return _login(user).post(_batch_url(params), data)


def _submit_pairs(user: User, pairs: list[tuple[str, str]]) -> Any:
    """POST a crafted, repeated-field body the multipart encoder cannot carry.

    A browser renders one field per Product, so a repeated Product is only
    reachable by a hand-built form body. The URL-encoded path keeps both
    values of the same key, which is exactly what this suite must prove the
    server refuses.
    """
    return _login(user).post(
        _batch_url(),
        data=urlencode(pairs),
        content_type="application/x-www-form-urlencoded",
    )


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


def _batch_draft_script(markup: str) -> str:
    """Return the inline script that defines the batch draft component."""
    for block in _INLINE_SCRIPT_RE.findall(markup):
        if "function batchCountDraft" in block:
            return cast(str, block)
    raise AssertionError("the batch page must ship its batchCountDraft component")


def _draft_key(user: User) -> str:
    """The sessionStorage key the screen must scope a batch draft with."""
    return f"inventory.count.draft.{user.pk}.batch"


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
        assert "disabled" not in tag
        assert f'data-batch-count="{product.pk}"' in tag

    def test_an_uncontrolled_product_should_render_disabled_with_the_reason(
        self,
    ) -> None:
        administrator = _admin_with(VIEW, ADJUST)
        product = cast(Product, ProductFactory(name="Yogur Natural"))

        row = _row_for(_open_page(administrator), "Yogur Natural")

        assert "disabled" in _input_tag(row, product)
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
        assert "disabled" not in _input_tag(row, product)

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

        assert 'data-batch-outcome="applied"' in row
        assert "Aplicado" in _cells(row)[3]
        assert "Conteo: 10" in _cells(row)[3]
        assert "Existencia resultante: 10" in _cells(row)[3]
        assert "disabled" in _input_tag(row, product)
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
        assert 'data-batch-outcome="error"' in error_row
        assert "Error" in _cells(error_row)[3]
        assert "El conteo debe ser un número entero" in _cells(error_row)[3]
        assert 'value="-1"' in _input_tag(error_row, second)
        assert "disabled" not in _input_tag(error_row, second)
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

        assert "Aplicados: 1." in summary
        assert "Ya aplicados: 0." in summary
        assert "Conflictos: 0." in summary
        assert "Errores: 1." in summary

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

        assert "Conflictos: 1." in summary
        assert "Conflictos: 2." not in summary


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

        assert response.status_code == 200
        assert 'data-batch-outcome="already_applied"' in row
        assert "Ya aplicado" in _cells(row)[3]
        assert "no se agregó otro" in _cells(row)[3]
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
        assert "Conflicto" in _cells(row)[3]
        assert "valores distintos a los enviados" in _cells(row)[3]
        assert 'value="9"' in _input_tag(row, product)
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


class TestBatchCountDraftContract:
    """The draft is scoped, minimal, pruned by result and cleared only when done."""

    def test_the_draft_should_be_keyed_per_user_and_to_the_whole_batch(self) -> None:
        administrator, _ = _controlled_product()

        page = _open_page(administrator)

        assert _draft_key(administrator) in page

    def test_the_batch_and_individual_drafts_should_never_share_a_key(self) -> None:
        administrator, product = _controlled_product()

        assert _draft_key(administrator) != (
            f"inventory.count.draft.{administrator.pk}.individual:{product.pk}"
        )

    def test_the_draft_should_store_only_the_quantities_and_the_operation_key(
        self,
    ) -> None:
        administrator, _ = _controlled_product()

        script = _batch_draft_script(_open_page(administrator))

        assert "quantities" in script
        assert "operationId" in script
        assert "savedAt" in script
        assert (
            'quantities[input.getAttribute("data-batch-count")] = parseInt(raw, 10);'
            in (script)
        )
        # The system balance is re-read on every render and never stored.
        assert "balance" not in script.lower()
        assert "existencia" not in script.lower()

    def test_a_restored_draft_should_announce_itself_before_the_form(self) -> None:
        administrator, _ = _controlled_product()

        body = page_body(_open_page(administrator))
        marker = body.index("data-batch-draft-banner")
        banner = body[body.rindex("<div", 0, marker) : body.index("<form")]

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

    def test_a_submission_answer_should_not_restore_over_the_bound_values(
        self,
    ) -> None:
        administrator, product = _controlled_product(quantity=12)

        response = _submit(
            administrator,
            _payload({product: "10"}, key=str(uuid.uuid4())),
        )
        markup = response.content.decode()
        body = page_body(markup)
        script = _batch_draft_script(markup)

        assert re.search(r"submitted:\s*true", body)
        assert re.search(r"submitted:\s*false", body) is None
        assert "if (this.submitted) {" in script, (
            "the answer to a submission never overwrites its bound values"
        )
        assert "this.prune(draft);" in script

    def test_the_key_should_be_minted_once_and_reused_on_restore_and_retry(
        self,
    ) -> None:
        administrator, _ = _controlled_product()

        script = _batch_draft_script(_open_page(administrator))

        assert (
            "if (!this.operationId) this.operationId = this.newOperationId();" in script
        )
        assert "this.operationId = draft.operationId;" in script

    def test_applied_rows_should_be_pruned_and_the_draft_cleared_when_empty(
        self,
    ) -> None:
        administrator, _ = _controlled_product()

        script = _batch_draft_script(_open_page(administrator))

        assert "var resolved = { applied: true, already_applied: true };" in script
        assert (
            'delete draft.quantities[row.getAttribute("data-batch-product")];' in script
        )
        assert "if (Object.keys(draft.quantities).length === 0) {" in script
        assert "window.sessionStorage.removeItem(this.storageKey);" in script

    def test_conflict_and_error_rows_should_stay_in_the_draft(self) -> None:
        administrator, _ = _controlled_product()

        script = _batch_draft_script(_open_page(administrator))

        # Only applied and already-applied rows are deleted; every other
        # category falls through the guard and keeps its typed quantity.
        assert 'if (!resolved[row.getAttribute("data-batch-outcome")]) return;' in (
            script
        )
        assert "conflict: true" not in script
        assert "error: true" not in script

    def test_a_completed_batch_should_mint_a_new_key_for_the_next_draft(self) -> None:
        """A cleared draft is a new operation, never the completed key."""
        administrator, _ = _controlled_product()

        script = _batch_draft_script(_open_page(administrator))
        prune_block = script[
            script.index("prune: function (draft) {") : script.index(
                "discardDraft: function () {"
            )
        ]

        assert "if (Object.keys(draft.quantities).length === 0) {" in prune_block
        assert "this.operationId = this.newOperationId();" in prune_block

    def test_an_emptied_form_should_mint_a_new_key_for_the_next_draft(self) -> None:
        administrator, _ = _controlled_product()

        script = _batch_draft_script(_open_page(administrator))
        persist_block = script[
            script.index("persist: function () {") : script.index(
                "prune: function (draft) {"
            )
        ]

        assert "if (Object.keys(quantities).length === 0) {" in persist_block
        assert "this.operationId = this.newOperationId();" in persist_block

    def test_a_malformed_operation_key_should_never_reach_the_js_literal(
        self,
    ) -> None:
        """The key is bound input, never interpolated into Alpine's config."""
        administrator, product = _controlled_product(quantity=10)
        malformed = "x'); window.alert(1); //"

        response = _submit(
            administrator,
            {
                f"count_{product.pk}": "8",
                "operation_id": malformed,
            },
        )
        html = response.content.decode()
        config = re.search(r'x-data="batchCountDraft\(\{(.*?)\}\)"', html, re.DOTALL)

        assert response.status_code == 400
        assert config is not None
        assert "alert" not in config.group(1)
        assert "operationId" not in config.group(1)

    def test_the_result_rows_should_carry_the_marks_the_draft_reads(self) -> None:
        administrator, first = _controlled_product(quantity=10)
        second = cast(Product, ProductFactory(name="Galletas Dulces"))
        _controlled(second, 4, actor=administrator)

        response = _submit(
            administrator,
            _payload({first: "8", second: "-1"}, key=str(uuid.uuid4())),
        )

        assert f'data-batch-product="{first.pk}"' in response.content.decode()
        assert f'data-batch-product="{second.pk}"' in response.content.decode()
        assert 'data-batch-outcome="applied"' in response.content.decode()
        assert 'data-batch-outcome="error"' in response.content.decode()

    def test_the_discard_control_should_remove_the_draft_without_sending(self) -> None:
        administrator, _ = _controlled_product()

        body = page_body(_open_page(administrator))
        script = _batch_draft_script(_open_page(administrator))

        assert "Descartar borrador" in body
        assert "discardDraft" in body
        assert "window.sessionStorage.removeItem(this.storageKey);" in script
        assert "this.operationId = this.newOperationId();" in script
        assert 'input.value = "";' in script

    def test_a_connection_error_should_keep_the_draft_and_its_key(self) -> None:
        """The form persists before navigating; nothing clears on a failure."""
        administrator, _ = _controlled_product()

        body = page_body(_open_page(administrator))

        assert 'x-on:submit="persist()"' in body
        assert 'x-on:input.debounce.300ms="persist()"' in body
        script = _batch_draft_script(_open_page(administrator))
        assert "this.readDraft()" in script
        assert "window.sessionStorage.setItem(this.storageKey" in script

    def test_the_draft_should_never_be_written_for_a_different_users_batch(
        self,
    ) -> None:
        administrator, _ = _controlled_product()
        other = AdministratorFactory()

        assert _draft_key(administrator) != _draft_key(other)
