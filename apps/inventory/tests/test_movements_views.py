"""HTTP-seam tests for the read-only ledger (ticket 08; ninth kind added by
the sale-cancellation ticket 01).

Two surfaces read the same immutable ``StockMovement`` ledger. **Movimientos**
is the whole list: the nine real kinds, their Spanish labels, the signed
physical change, the resulting balance, the Sale reference, the author and the
note, filterable by product, kind and a date range defaulting to the current
month. **Historial de existencias** is the same page restricted to one Product
and ordered by that Product's own ``seq`` descending.

The suite pins the ticket's checklist over HTTP: the read-only shape and the
absence of totals, the nine labels (including the cancellation's ninth kind and
the Corrección row that stays readable after its filter option was retired), the
shared date rules and their wording, the deterministic order
(timestamp, then ``seq``, then the unique identifier) and a page boundary that
neither repeats nor skips a row, the single-product history order, the
Sale-reference link rule against the real access contract, the dashes for
absent values, ``inventory.view`` on both surfaces, and a query count that does
not grow with the ledger.
"""

from __future__ import annotations

import datetime as dt
import re
from typing import cast

import pytest
from django.db import connection
from django.test import Client
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import User
from apps.accounts.tests.factories import (
    AdminFactory,
    AdministratorFactory,
    VendorFactory,
)
from apps.audit.forms import (
    FUTURE_DATE_ERROR as AUDIT_FUTURE_DATE_ERROR,
)
from apps.audit.forms import (
    INVERTED_RANGE_ERROR as AUDIT_INVERTED_RANGE_ERROR,
)
from apps.inventory.forms import FUTURE_DATE_ERROR, INVERTED_RANGE_ERROR
from apps.inventory.models import StockMovement
from apps.inventory.tests.http_auth import _admin_with, _login
from apps.inventory.tests.movement_support import (
    MOVEMENTS_URL,
    cell_href,
    cell_text,
    history_url,
    movement_at,
    movement_notes,
    row_for_note,
    sale_with_receipt,
)
from apps.inventory.tests.stock_list_support import _controlled
from apps.products.models import Product
from apps.products.tests.factories import ProductFactory
from apps.sales.models import Sale
from tests.dates import local_instant
from tests.markup import control_opening_tag, page_body

pytestmark = pytest.mark.django_db

VIEW = "inventory.view"
ADJUST = "inventory.adjust"
CONFIGURE = "inventory.configure"
SALES_ALL = "sales.view_all"
SALES_OWN = "sales.view_own"

TODAY = timezone.localdate()


def _movements_html(user: User, params: dict[str, str] | None = None) -> str:
    """Return the Movimientos page for ``user`` with ``params``."""
    return _login(user).get(MOVEMENTS_URL, params).content.decode()


def _history_html(
    user: User, product: Product, params: dict[str, str] | None = None
) -> str:
    """Return the product history page for ``user`` with ``params``."""
    return _login(user).get(history_url(product), params).content.decode()


def _at(hour: int, minute: int = 0) -> dt.datetime:
    """Return today's local instant at ``hour:minute``."""
    return local_instant(TODAY, hour=hour, minute=minute)


class TestMovementPermissions:
    """Both ledger surfaces are gated by ``inventory.view`` on the server."""

    def test_view_holder_can_reach_movements(self) -> None:
        response = _login(_admin_with(VIEW)).get(MOVEMENTS_URL)

        assert response.status_code == 200
        assert "Movimientos" in response.content.decode()
        assert '<main id="main-content"' in response.content.decode()

    def test_view_holder_can_reach_history(self) -> None:
        product = ProductFactory()

        response = _login(_admin_with(VIEW)).get(history_url(product))

        assert response.status_code == 200
        assert "Historial de existencias" in response.content.decode()

    def test_missing_view_is_forbidden_on_both(self) -> None:
        product = ProductFactory()
        user = _admin_with("users.view")

        assert _login(user).get(MOVEMENTS_URL).status_code == 403
        assert _login(user).get(history_url(product)).status_code == 403

    def test_adjust_and_configure_without_view_are_forbidden(self) -> None:
        product = ProductFactory()
        user = _admin_with(ADJUST, CONFIGURE)

        assert _login(user).get(MOVEMENTS_URL).status_code == 403
        assert _login(user).get(history_url(product)).status_code == 403

    def test_vendor_is_forbidden(self) -> None:
        product = ProductFactory()

        assert _login(VendorFactory()).get(MOVEMENTS_URL).status_code == 403
        assert _login(VendorFactory()).get(history_url(product)).status_code == 403

    def test_anonymous_is_redirected_to_login_from_both(self) -> None:
        product = ProductFactory()
        http = Client()

        movements = http.get(MOVEMENTS_URL)
        history = http.get(history_url(product))

        assert movements.status_code == 302
        assert "login" in movements["Location"]
        assert history.status_code == 302
        assert "login" in history["Location"]

    def test_technical_superuser_is_redirected_to_admin_from_both(self) -> None:
        product = ProductFactory()
        http = _login(AdminFactory())

        movements = http.get(MOVEMENTS_URL)
        history = http.get(history_url(product))

        assert movements.status_code == 302
        assert "/admin/" in movements["Location"]
        assert history.status_code == 302
        assert "/admin/" in history["Location"]

    def test_routes_are_the_agreed_ones(self) -> None:
        product = ProductFactory()

        assert MOVEMENTS_URL == "/inventario/movimientos/"
        assert history_url(product) == f"/inventario/{product.pk}/historial/"


class TestMovementRendering:
    """The ledger renders every stored fact and nothing else."""

    def test_all_nine_kinds_render_their_model_labels(self) -> None:
        user = _admin_with(VIEW)
        product = ProductFactory(name="Papas Clásicas")
        sale = sale_with_receipt(vendor=user)
        rows = (
            (StockMovement.Kind.SALE, -1, 9, sale),
            (StockMovement.Kind.SALE_MODIFICATION, 1, 10, sale),
            (StockMovement.Kind.SALE_CANCELLATION, 1, 11, sale),
            (StockMovement.Kind.SALE_RETURN, 1, 12, sale),
            (StockMovement.Kind.RECEIPT, 2, 14, sale),
            (StockMovement.Kind.LOSS, -1, 13, None),
            (StockMovement.Kind.CORRECTION, 0, 13, None),
            (StockMovement.Kind.INITIAL, 13, 13, None),
            (StockMovement.Kind.COUNT_ADJUSTMENT, 0, 13, None),
        )
        for index, (kind, delta, balance, reference) in enumerate(rows, start=1):
            movement_at(
                _at(8, index),
                product=product,
                kind=kind,
                delta=delta,
                balance_after=balance,
                seq=index,
                sale=reference,
                note=kind.label,
            )

        body = page_body(_movements_html(user))

        for kind in StockMovement.Kind:
            assert kind.label in body

    def test_the_eight_columns_render_in_order(self) -> None:
        user = _admin_with(VIEW)
        product = ProductFactory(name="Papas Clásicas", code="PAP-01")
        actor = cast(User, AdministratorFactory(first_name="Ana", last_name="Pérez"))
        movement_at(
            _at(14, 5),
            product=product,
            kind=StockMovement.Kind.CORRECTION,
            delta=2,
            balance_after=12,
            seq=1,
            actor=actor,
            note="Ajuste por conteo físico",
        )

        header = page_body(_movements_html(user)).split("</thead>", 1)[0]
        for column in (
            "Fecha y hora",
            "Producto",
            "Tipo",
            "Cambio",
            "Saldo resultante",
            "Referencia",
            "Autor",
            "Nota",
        ):
            assert column in header
        row = row_for_note(_movements_html(user), "Ajuste por conteo físico")
        assert cell_text(row[0]) == f"{TODAY:%d/%m/%Y} 14:05"
        assert cell_text(row[1]) == "Papas Clásicas PAP-01"
        assert cell_text(row[2]) == "Corrección"
        assert cell_text(row[3]) == "+2"
        assert cell_text(row[4]) == "12"
        assert cell_text(row[6]) == "Ana Pérez"

    def test_signed_change_uses_the_unit_convention(self) -> None:
        user = _admin_with(VIEW)
        product = ProductFactory(name="Papas Clásicas")
        movement_at(
            _at(9),
            product=product,
            kind=StockMovement.Kind.CORRECTION,
            delta=1250,
            balance_after=1250,
            note="Entrada grande",
        )

        row = row_for_note(_movements_html(user), "Entrada grande")

        assert cell_text(row[3]) == "+1.250"
        assert cell_text(row[4]) == "1.250"

    def test_absent_author_note_and_sale_reference_render_a_dash(self) -> None:
        user = _admin_with(VIEW)
        product = ProductFactory(name="Papas Clásicas")
        movement_at(_at(9), product=product, note="", actor=None, sale=None)

        row = row_for_note(_movements_html(user), "—")

        assert cell_text(row[5]) == "—"
        assert cell_text(row[6]) == "—"
        assert cell_text(row[7]) == "—"

    def test_an_author_note_and_sale_reference_render_when_present(self) -> None:
        user = _admin_with(VIEW, SALES_ALL)
        product = ProductFactory(name="Papas Clásicas")
        sale = sale_with_receipt(vendor=user, number="2026-00042")
        actor = cast(User, AdministratorFactory(first_name="Ana", last_name="Pérez"))
        movement_at(
            _at(9),
            product=product,
            kind=StockMovement.Kind.SALE,
            delta=-1,
            balance_after=10,
            sale=sale,
            actor=actor,
            note="Venta a la tienda",
        )

        row = row_for_note(_movements_html(user), "Venta a la tienda")

        assert cell_text(row[5]) == "2026-00042"
        assert cell_text(row[6]) == "Ana Pérez"

    def test_the_page_is_read_only_and_offers_no_totals(self) -> None:
        user = _admin_with(VIEW)
        product = ProductFactory(name="Papas Clásicas")
        movement_at(_at(9), product=product, note="Movimiento")

        body = page_body(_movements_html(user))

        assert '<form method="post"' not in body
        assert "Editar" not in body
        assert "Eliminar" not in body
        assert "Total" not in body
        assert "Acciones" not in body

    def test_history_keeps_the_same_columns(self) -> None:
        user = _admin_with(VIEW)
        product = ProductFactory(name="Papas Clásicas")
        movement_at(_at(9), product=product, note="Movimiento")

        header = page_body(_history_html(user, product)).split("</thead>", 1)[0]

        for column in (
            "Fecha y hora",
            "Producto",
            "Tipo",
            "Cambio",
            "Saldo resultante",
            "Referencia",
            "Autor",
            "Nota",
        ):
            assert column in header


class TestMovementFilters:
    """Product, kind and the shared date range narrow the same ledger."""

    def test_bare_url_defaults_to_the_current_month(self) -> None:
        user = _admin_with(VIEW)
        product = ProductFactory(name="Papas Clásicas")
        previous_month = TODAY.replace(day=1) - dt.timedelta(days=1)
        movement_at(
            local_instant(previous_month, hour=12),
            product=product,
            note="viejo",
        )
        movement_at(_at(12), product=product, note="hoy")

        assert movement_notes(_movements_html(user)) == ["hoy"]

    def test_clearing_the_range_shows_the_whole_history(self) -> None:
        user = _admin_with(VIEW)
        product = ProductFactory(name="Papas Clásicas")
        previous_month = TODAY.replace(day=1) - dt.timedelta(days=1)
        movement_at(
            local_instant(previous_month, hour=12),
            product=product,
            note="viejo",
        )
        movement_at(_at(12), product=product, note="hoy")

        html = _movements_html(user, {"date_from": "", "date_to": ""})

        assert movement_notes(html) == ["hoy", "viejo"]

    def test_product_search_matches_name_case_insensitively(self) -> None:
        user = _admin_with(VIEW)
        papas = ProductFactory(name="Papas Rojas")
        galletas = ProductFactory(name="Galletas Saladas")
        movement_at(_at(9), product=papas, note="papas")
        movement_at(_at(10), product=galletas, note="galletas")

        assert movement_notes(_movements_html(user, {"q": "PAPAS"})) == ["papas"]

    def test_product_search_matches_code_case_insensitively(self) -> None:
        user = _admin_with(VIEW)
        papas = ProductFactory(name="Papas Rojas", code="PAP-01")
        galletas = ProductFactory(name="Galletas Saladas", code="GAL-01")
        movement_at(_at(9), product=papas, note="papas")
        movement_at(_at(10), product=galletas, note="galletas")

        assert movement_notes(_movements_html(user, {"q": "gal-01"})) == ["galletas"]

    def test_kind_filter_shows_only_that_kind(self) -> None:
        user = _admin_with(VIEW)
        product = ProductFactory(name="Papas Clásicas")
        movement_at(
            _at(9),
            product=product,
            kind=StockMovement.Kind.LOSS,
            delta=-1,
            balance_after=10,
            note="merma",
        )
        movement_at(
            _at(10),
            product=product,
            kind=StockMovement.Kind.CORRECTION,
            delta=1,
            balance_after=11,
            note="correccion",
        )

        assert movement_notes(_movements_html(user, {"kind": "loss"})) == ["merma"]

    def test_kind_selector_offers_the_cancellation_kind(self) -> None:
        """The ninth kind is filterable; the option comes from the vocabulary."""
        user = _admin_with(VIEW)
        product = ProductFactory(name="Papas Clásicas")
        sale = sale_with_receipt(vendor=user)
        movement_at(
            _at(9),
            product=product,
            kind=StockMovement.Kind.SALE_CANCELLATION,
            delta=1,
            balance_after=11,
            sale=sale,
            note="anulacion",
        )
        movement_at(
            _at(10),
            product=product,
            kind=StockMovement.Kind.LOSS,
            delta=-1,
            balance_after=10,
            note="merma",
        )

        body = page_body(_movements_html(user))
        selector = re.search(
            r'<select[^>]*id="id_kind"[^>]*>.*?</select>', body, re.DOTALL
        )

        assert selector is not None
        assert 'value="sale_cancellation"' in selector.group(0)
        assert "Anulación de venta" in selector.group(0)
        assert movement_notes(_movements_html(user, {"kind": "sale_cancellation"})) == [
            "anulacion"
        ]

    def test_kind_selector_should_not_offer_correction_but_old_rows_stay_readable(
        self,
    ) -> None:
        """UIX-073 removed the filter option, never the historical movement."""
        user = _admin_with(VIEW)
        product = ProductFactory(name="Papas Clásicas")
        movement_at(
            _at(9),
            product=product,
            kind=StockMovement.Kind.CORRECTION,
            delta=1,
            balance_after=11,
            note="ajuste histórico",
        )

        body = page_body(_movements_html(user))
        selector = re.search(
            r'<select[^>]*id="id_kind"[^>]*>.*?</select>', body, re.DOTALL
        )

        assert selector is not None
        assert 'value="correction"' not in selector.group(0)
        assert "Corrección" in body
        assert "ajuste histórico" in body

    def test_a_legacy_correction_filter_should_degrade_to_the_unfiltered_list(
        self,
    ) -> None:
        user = _admin_with(VIEW)
        product = ProductFactory(name="Papas Clásicas")
        movement_at(
            _at(9),
            product=product,
            kind=StockMovement.Kind.CORRECTION,
            delta=1,
            balance_after=11,
            note="ajuste histórico",
        )

        body = page_body(_movements_html(user, {"kind": "correction"}))

        assert "ajuste histórico" in body
        assert "Select a valid choice" not in body

    def test_date_bounds_are_inclusive_by_local_day(self) -> None:
        user = _admin_with(VIEW)
        product = ProductFactory(name="Papas Clásicas")
        movement_at(local_instant(TODAY), product=product, note="inicio")
        movement_at(
            local_instant(TODAY, hour=23, minute=59), product=product, note="fin"
        )
        movement_at(
            local_instant(TODAY + dt.timedelta(days=1)),
            product=product,
            note="siguiente",
        )

        html = _movements_html(
            user,
            {"date_from": TODAY.isoformat(), "date_to": TODAY.isoformat()},
        )

        assert movement_notes(html) == ["fin", "inicio"]

    def test_future_date_is_rejected_with_the_shared_wording(self) -> None:
        user = _admin_with(VIEW)
        tomorrow = TODAY + dt.timedelta(days=1)

        response = _login(user).get(MOVEMENTS_URL, {"date_from": tomorrow.isoformat()})

        assert response.status_code == 200
        assert FUTURE_DATE_ERROR in response.content.decode()

    def test_inverted_range_is_rejected_with_the_shared_wording(self) -> None:
        user = _admin_with(VIEW)
        yesterday = TODAY - dt.timedelta(days=1)

        response = _login(user).get(
            MOVEMENTS_URL,
            {"date_from": TODAY.isoformat(), "date_to": yesterday.isoformat()},
        )

        assert response.status_code == 200
        assert INVERTED_RANGE_ERROR in response.content.decode()

    def test_date_wording_is_the_same_as_the_audit_screen(self) -> None:
        assert INVERTED_RANGE_ERROR == AUDIT_INVERTED_RANGE_ERROR
        assert FUTURE_DATE_ERROR == AUDIT_FUTURE_DATE_ERROR

    def test_both_pickers_are_bounded_and_the_end_follows_the_start(self) -> None:
        user = _admin_with(VIEW)

        body = page_body(_movements_html(user))

        assert body.count(f'max="{TODAY.isoformat()}"') == 2
        assert ':min="dateFrom"' in body

    def test_pickers_show_the_default_current_month(self) -> None:
        user = _admin_with(VIEW)

        body = page_body(_movements_html(user))

        assert f'value="{TODAY.replace(day=1).isoformat()}"' in body
        assert f'value="{TODAY.isoformat()}"' in body

    def test_unknown_kind_degrades_to_no_kind_filter(self) -> None:
        user = _admin_with(VIEW)
        product = ProductFactory(name="Papas Clásicas")
        movement_at(_at(9), product=product, note="movimiento")

        response = _login(user).get(MOVEMENTS_URL, {"kind": "not-a-kind"})

        assert response.status_code == 200
        assert movement_notes(response.content.decode()) == ["movimiento"]


class TestMovementOrderingAndPagination:
    """The ledger order is deterministic, so paging never repeats or skips."""

    def test_same_timestamp_is_broken_by_seq_descending(self) -> None:
        user = _admin_with(VIEW)
        product = ProductFactory(name="Papas Clásicas")
        for seq, note in ((1, "uno"), (2, "dos"), (3, "tres")):
            movement_at(_at(9), product=product, seq=seq, note=note)

        assert movement_notes(_movements_html(user)) == ["tres", "dos", "uno"]

    def test_cross_product_tie_is_closed_by_the_identifier(self) -> None:
        user = _admin_with(VIEW)
        first = ProductFactory(name="Papas Clásicas")
        second = ProductFactory(name="Galletas Saladas")
        movement_at(_at(9), product=first, seq=1, note="primero")
        movement_at(_at(9), product=second, seq=1, note="segundo")

        expected = list(
            StockMovement.objects.order_by("-created_at", "-seq", "-id").values_list(
                "note", flat=True
            )
        )

        assert movement_notes(_movements_html(user)) == expected

    def test_page_boundary_neither_repeats_nor_skips_a_movement(self) -> None:
        user = _admin_with(VIEW)
        product = ProductFactory(name="Papas Clásicas")
        for index in range(30):
            movement_at(
                local_instant(TODAY, hour=0, minute=index),
                product=product,
                seq=index + 1,
                note=f"mov-{index:02d}",
            )

        first_page = movement_notes(_movements_html(user))
        second_page = movement_notes(_movements_html(user, {"page": "2"}))

        assert first_page == [f"mov-{index:02d}" for index in range(29, 4, -1)]
        assert second_page == [f"mov-{index:02d}" for index in range(4, -1, -1)]
        assert len(first_page) + len(second_page) == 30
        assert not set(first_page) & set(second_page)

    def test_page_links_preserve_every_active_filter(self) -> None:
        user = _admin_with(VIEW)
        product = ProductFactory(name="Papas Clásicas")
        for index in range(30):
            movement_at(
                local_instant(TODAY, hour=0, minute=index),
                product=product,
                kind=StockMovement.Kind.LOSS,
                delta=-1,
                balance_after=index,
                seq=index + 1,
                note=f"mov-{index:02d}",
            )
        params = {
            "q": "papas",
            "kind": "loss",
            "date_from": TODAY.isoformat(),
            "date_to": TODAY.isoformat(),
        }

        body = page_body(_movements_html(user, params))
        next_tag = control_opening_tag(body, "Siguiente")

        assert "q=papas" in next_tag
        assert "kind=loss" in next_tag
        assert f"date_from={TODAY.isoformat()}" in next_tag
        assert f"date_to={TODAY.isoformat()}" in next_tag
        assert "page=2" in next_tag
        assert 'hx-target="#movement-results"' in next_tag
        assert 'hx-select="#movement-results"' in next_tag
        assert 'hx-push-url="true"' in next_tag


class TestHistory:
    """The per-product page is the ledger restricted to one Product."""

    def test_history_restricts_to_one_product_and_orders_by_seq(self) -> None:
        user = _admin_with(VIEW, CONFIGURE)
        product = ProductFactory(name="Papas Rojas", code="PAP-01")
        other = ProductFactory(name="Galletas Saladas")
        _controlled(product, 3, min_level=5, actor=user)
        movement_at(
            _at(2),
            product=product,
            kind=StockMovement.Kind.CORRECTION,
            delta=1,
            balance_after=4,
            seq=2,
            note="segundo",
        )
        movement_at(
            _at(1),
            product=product,
            kind=StockMovement.Kind.LOSS,
            delta=-1,
            balance_after=3,
            seq=3,
            note="tercero",
        )
        movement_at(_at(3), product=other, note="otro producto")

        html = _history_html(user, product)

        assert movement_notes(html) == ["tercero", "segundo", "—"]
        assert "otro producto" not in html

    def test_history_header_names_the_product_and_its_current_state(self) -> None:
        user = _admin_with(VIEW, CONFIGURE)
        product = ProductFactory(name="Papas Rojas", code="PAP-01")
        _controlled(product, 3, min_level=5, actor=user)

        body = page_body(_history_html(user, product))

        assert "Papas Rojas" in body
        assert "PAP-01" in body
        assert "Existencia actual:" in body
        assert re.search(r"Existencia actual:.*?>3</span>", body, re.DOTALL)
        assert "Estado: Existencia baja" in body

    def test_uncontrolled_history_shows_no_balance(self) -> None:
        user = _admin_with(VIEW)
        product = ProductFactory(name="Yogur Natural")

        body = page_body(_history_html(user, product))

        assert "Sin control" in body
        assert "Existencia actual:" not in body

    def test_empty_history_renders_the_microcopy(self) -> None:
        user = _admin_with(VIEW)
        product = ProductFactory(name="Yogur Natural")

        body = page_body(_history_html(user, product))

        assert "Este producto no tiene movimientos." in body

    def test_history_has_no_product_selector(self) -> None:
        user = _admin_with(VIEW)
        product = ProductFactory(name="Papas Rojas")
        movement_at(_at(9), product=product, note="movimiento")

        body = page_body(_history_html(user, product))

        assert 'id="id_q"' not in body
        assert 'id="id_kind"' in body
        assert 'id="id_date_from"' in body


class TestSaleReferenceLink:
    """A Sale reference links only where the viewer could open that Sale."""

    def _sale_row(
        self, user: User, *, sale_vendor: User | None = None
    ) -> tuple[list[str], Sale]:
        """Build one sale movement and return its row plus the Sale."""
        vendor = sale_vendor or user
        sale = sale_with_receipt(vendor=vendor, number="2026-00042")
        product = ProductFactory(name="Papas Clásicas")
        movement_at(
            _at(9),
            product=product,
            kind=StockMovement.Kind.SALE,
            delta=-1,
            balance_after=10,
            sale=sale,
            note="venta",
        )
        row = row_for_note(_movements_html(user), "venta")
        return row, sale

    def test_view_all_renders_a_link_and_the_link_resolves(self) -> None:
        user = _admin_with(VIEW, SALES_ALL)
        row, sale = self._sale_row(user)

        href = cell_href(row[5])
        assert href == reverse("sales:admin_sale_detail", args=[sale.pk])
        assert _login(user).get(href).status_code == 200

    def test_own_sale_with_view_own_renders_a_link(self) -> None:
        user = _admin_with(VIEW, SALES_OWN)
        row, sale = self._sale_row(user, sale_vendor=user)

        href = cell_href(row[5])
        assert href == reverse("sales:admin_sale_detail", args=[sale.pk])
        assert _login(user).get(href).status_code == 200

    def test_another_users_sale_with_only_view_own_is_plain_text(self) -> None:
        user = _admin_with(VIEW, SALES_OWN)
        other = cast(User, AdministratorFactory())
        row, sale = self._sale_row(user, sale_vendor=other)

        assert cell_href(row[5]) is None
        assert cell_text(row[5]) == "2026-00042"
        assert cell_text(row[6]) == "—"
        assert sale.pk is not None

    def test_no_sales_permission_renders_plain_text(self) -> None:
        user = _admin_with(VIEW)
        row, _ = self._sale_row(user)

        assert cell_href(row[5]) is None
        assert cell_text(row[5]) == "2026-00042"

    def test_a_movement_without_a_sale_renders_a_dash(self) -> None:
        user = _admin_with(VIEW)
        product = ProductFactory(name="Papas Clásicas")
        movement_at(_at(9), product=product, note="sin venta")

        row = row_for_note(_movements_html(user), "sin venta")

        assert cell_text(row[5]) == "—"

    def test_a_sale_return_and_a_linked_entry_both_render_their_reference(self) -> None:
        user = _admin_with(VIEW, SALES_ALL)
        product = ProductFactory(name="Papas Clásicas")
        sale = sale_with_receipt(vendor=user, number="2026-00042")
        movement_at(
            _at(9),
            product=product,
            kind=StockMovement.Kind.SALE_RETURN,
            delta=1,
            balance_after=11,
            sale=sale,
            note="devolucion",
        )
        movement_at(
            _at(10),
            product=product,
            kind=StockMovement.Kind.RECEIPT,
            delta=1,
            balance_after=12,
            sale=sale,
            note="reingreso",
        )

        html = _movements_html(user)

        for note in ("devolucion", "reingreso"):
            row = row_for_note(html, note)
            assert cell_text(row[5]) == "2026-00042"
            assert cell_href(row[5]) == reverse(
                "sales:admin_sale_detail", args=[sale.pk]
            )


class TestLedgerShellIntegration:
    """Both ledger pages live in the shell and are reachable from Existencias."""

    def test_movements_declares_its_shell_context(self) -> None:
        html = _movements_html(cast(User, AdministratorFactory()))

        assert 'data-page-title="Movimientos"' in html
        assert 'data-active-nav="inventory:stocks"' in html
        assert html.count('data-nav-name="inventory:stocks"') == 1

    def test_history_declares_its_shell_context(self) -> None:
        product = ProductFactory()
        html = _history_html(cast(User, AdministratorFactory()), product)

        assert 'data-page-title="Historial de existencias"' in html
        assert 'data-active-nav="inventory:stocks"' in html

    def test_existencias_links_to_movements_and_row_history(self) -> None:
        user = cast(User, AdministratorFactory())
        product = ProductFactory(name="Papas Clásicas")

        body = page_body(_login(user).get(reverse("inventory:stocks")).content.decode())

        movements_link = control_opening_tag(body, "Movimientos")
        assert 'href="/inventario/movimientos/"' in movements_link
        history_link = control_opening_tag(body, "Historial")
        assert f'href="/inventario/{product.pk}/historial/"' in history_link


class TestLedgerQueryBudget:
    """One count plus one page: rendering never queries per row."""

    def test_movements_query_count_does_not_grow_with_the_ledger(self) -> None:
        user = _admin_with(VIEW)
        product = ProductFactory(name="Papas Clásicas")
        for index in range(3):
            movement_at(_at(0, index), product=product, seq=index + 1, note="x")
        http = _login(user)
        http.get(MOVEMENTS_URL)

        with CaptureQueriesContext(connection) as small:
            http.get(MOVEMENTS_URL)
        for index in range(30):
            movement_at(_at(1, index), product=product, seq=100 + index, note="y")
        with CaptureQueriesContext(connection) as large:
            http.get(MOVEMENTS_URL)

        assert len(small.captured_queries) == len(large.captured_queries)

    def test_history_query_count_does_not_grow_with_the_ledger(self) -> None:
        user = _admin_with(VIEW, CONFIGURE)
        product = ProductFactory(name="Papas Clásicas")
        _controlled(product, 10, actor=user)
        for index in range(3):
            movement_at(_at(0, index), product=product, seq=10 + index, note="x")
        http = _login(user)
        http.get(history_url(product))

        with CaptureQueriesContext(connection) as small:
            http.get(history_url(product))
        for index in range(30):
            movement_at(_at(1, index), product=product, seq=100 + index, note="y")
        with CaptureQueriesContext(connection) as large:
            http.get(history_url(product))

        assert len(small.captured_queries) == len(large.captured_queries)
