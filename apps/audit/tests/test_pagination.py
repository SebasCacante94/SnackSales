"""Pagination and empty states on "Auditoría" (Ticket 06).

The read-only list returns a Vendor's or Administrator's whole history today;
twenty-five events per page is enough to scan and few enough that the screen
stops shipping every row on each GET.

Two things are pinned here that a green page count would miss:

* **Pagination never silently discards context.** Every page link carries the
  active ``date_from``/``date_to``, ``user``, ``module``, ``action``, ``values``
  and ``q``. An Administrator who paged into "Ventas + Precio cambiado" and then
  changes page must still be looking at the same list, so the assertions read
  the reconstructed ``href`` rather than the text "Siguiente" - a link that
  renders the word and drops the filters looks correct and behaves wrongly.
* **The two empties need different replies.** "No history at all" is neutral
  (no action to offer); "no row matches the active filters" points back to the
  unfiltered list. Collapsing them either nags a fresh install about filters it
  never set, or leaves a busy one with no way out of a filter it did set. The
  empty block is scoped by ``id="audit-empty-state"`` because the filter form
  always renders its own "Limpiar filtros" button above the results.

Ordering is pinned too, because it is what makes pagination safe at all: with
two events in the same instant and no tie-breaker, "the first event" differs
between two loads of the same URL and rows repeat or vanish across pages.

UIX-030 refines the footer: an informative visible-range summary sits on the
left, every control shares one compact block on the right, and the numbered
window is bounded (two neighbours per side, one page per end) so a hundred
pages never render a hundred buttons. The window is exercised against a
synthetic ``Paginator`` for the 100-page cases and against rendered markup for
the ellipsis and the consolidated block.

The seeds are anchored to the first day of the current month, so every row
lands inside the default (current-month) range no matter which day the suite
runs on.
"""

from __future__ import annotations

import re
import uuid
from datetime import timedelta
from typing import Any
from urllib.parse import parse_qs, urlsplit

import pytest
from django.core.paginator import Paginator
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import User
from apps.accounts.tests.factories import VendorFactory
from apps.audit.models import AuditLog
from apps.audit.tests.http_auth import _login, audit_list_html
from apps.audit.tests.list_helpers import row_ids, seed_many
from apps.audit.tests.time_helpers import log_at
from apps.audit.views import AUDIT_LIST_PAGE_SIZE, AuditListState, _page_links
from tests.markup import page_body

pytestmark = pytest.mark.django_db


def _query(url: str) -> dict[str, str]:
    """Return the parsed query string of ``url`` as a flat mapping.

    Blank values are kept: an explicitly empty ``date_from``/``date_to`` is
    the very signal that means "whole history" (Ticket 02), so dropping it
    would make the range-preservation assertion vacuously pass.
    """
    return {
        key: values[0]
        for key, values in parse_qs(urlsplit(url).query, keep_blank_values=True).items()
    }


def _empty_state(body: str) -> str:
    """Return the empty-state block of the screen's ``#main-content``.

    The block is the last region of the screen and carries
    ``id="audit-empty-state"``, so slicing to the end of the body isolates it
    from the filter form's own "Limpiar filtros" button above the results.
    """
    marker = 'id="audit-empty-state"'
    start = body.index(marker)
    return body[start:]


def _pagination_nav(body: str) -> str:
    """Return the pagination landmark of a rendered audit list.

    The footer keeps the informative summary outside the ``<nav>``, so this
    slice isolates the interactive block UIX-030 asks to consolidate.
    """
    start = body.index('<nav aria-label="Paginación"')
    end = body.index("</nav>", start) + len("</nav>")
    return body[start:end]


def _links_for(page: int, *, num_pages: int = 100) -> list[dict[str, Any]]:
    """Return ``_page_links`` for a synthetic history of ``num_pages`` pages."""
    paginator = Paginator(range(num_pages * AUDIT_LIST_PAGE_SIZE), AUDIT_LIST_PAGE_SIZE)
    state = AuditListState(date_from=None, date_to=None, page=str(page))
    return _page_links(paginator, page, state)


def _window(links: list[dict[str, Any]]) -> list[int | str]:
    """Return the rendered page window, with ``…`` standing in for ellipses."""
    return ["…" if link["is_ellipsis"] else link["number"] for link in links]


class TestPageSize:
    """The list paginates at ``AUDIT_LIST_PAGE_SIZE`` rows per page."""

    def test_page_size_is_twenty_five(self) -> None:
        assert AUDIT_LIST_PAGE_SIZE == 25

    def test_first_page_renders_page_size_rows(self, administrador: User) -> None:
        seed_many(AUDIT_LIST_PAGE_SIZE + 5)

        response = _login(administrador).get(reverse("audit:list"))

        assert len(response.context["rows"]) == AUDIT_LIST_PAGE_SIZE

    def test_second_page_renders_the_remainder(self, administrador: User) -> None:
        seed_many(AUDIT_LIST_PAGE_SIZE + 5)

        response = _login(administrador).get(reverse("audit:list"), {"page": "2"})

        assert len(response.context["rows"]) == 5

    def test_no_page_size_selector_is_offered(self, administrador: User) -> None:
        seed_many(AUDIT_LIST_PAGE_SIZE + 5)

        body = page_body(audit_list_html(administrador))

        assert 'name="page_size"' not in body


class TestStableOrder:
    """Ordering is ``-created_at, -id`` - every page boundary is deterministic."""

    def test_newest_event_is_first(self, administrador: User) -> None:
        older = log_at(timezone.now() - timedelta(hours=2), entity_id=uuid.uuid4())
        newer = log_at(timezone.now() - timedelta(hours=1), entity_id=uuid.uuid4())

        response = _login(administrador).get(reverse("audit:list"))

        assert row_ids(response) == [newer.id, older.id]

    def test_same_instant_breaks_ties_by_id_descending(
        self, administrador: User
    ) -> None:
        moment = timezone.now()
        older = log_at(moment, id=uuid.UUID(int=1), entity_id=uuid.uuid4())
        newer = log_at(moment, id=uuid.UUID(int=2), entity_id=uuid.uuid4())

        response = _login(administrador).get(reverse("audit:list"))

        assert row_ids(response) == [newer.id, older.id]


class TestPaginationLinks:
    """Every page link preserves the active filters and search."""

    def test_numbered_links_render(self, administrador: User) -> None:
        seed_many(AUDIT_LIST_PAGE_SIZE + 5)

        body = page_body(audit_list_html(administrador))

        assert 'aria-label="Paginación"' in body
        assert ">2</a>" in body

    def test_next_link_preserves_module_and_action(self, administrador: User) -> None:
        seed_many(
            AUDIT_LIST_PAGE_SIZE + 5,
            action=AuditLog.Action.SALE_REGISTERED,
            entity_type="sales.sale",
        )

        response = _login(administrador).get(
            reverse("audit:list"),
            {"module": "sales", "action": "SALE_REGISTERED"},
        )

        params = _query(response.context["next_url"])
        assert params["module"] == "sales"
        assert params["action"] == "SALE_REGISTERED"
        assert params["page"] == "2"

    def test_next_link_preserves_search(self, administrador: User) -> None:
        actor = VendorFactory(email="page-search@example.com")
        seed_many(
            AUDIT_LIST_PAGE_SIZE + 5,
            action=AuditLog.Action.SALE_REGISTERED,
            entity_type="sales.sale",
            user=actor,
        )

        response = _login(administrador).get(
            reverse("audit:list"), {"q": "page-search"}
        )

        assert _query(response.context["next_url"])["q"] == "page-search"

    def test_next_link_preserves_the_explicit_range(self, administrador: User) -> None:
        seed_many(AUDIT_LIST_PAGE_SIZE + 5)

        response = _login(administrador).get(
            reverse("audit:list"), {"date_from": "", "date_to": ""}
        )

        params = _query(response.context["next_url"])
        assert "date_from" in params
        assert "date_to" in params

    def test_next_link_preserves_actor_and_values_toggle(
        self, administrador: User
    ) -> None:
        actor = VendorFactory(email="page-actor@example.com")
        seed_many(
            AUDIT_LIST_PAGE_SIZE + 5,
            action=AuditLog.Action.SALE_REGISTERED,
            entity_type="sales.sale",
            user=actor,
        )

        response = _login(administrador).get(
            reverse("audit:list"),
            {"user": str(actor.pk), "values": "1", "module": "sales"},
        )

        params = _query(response.context["next_url"])
        assert params["user"] == str(actor.pk)
        assert params["values"] == "1"
        assert params["module"] == "sales"

    def test_numbered_page_link_preserves_state(self, administrador: User) -> None:
        seed_many(
            AUDIT_LIST_PAGE_SIZE + 5,
            action=AuditLog.Action.SALE_REGISTERED,
            entity_type="sales.sale",
        )

        response = _login(administrador).get(reverse("audit:list"), {"module": "sales"})

        page_two = next(
            link for link in response.context["page_links"] if link["number"] == 2
        )
        assert _query(page_two["href"])["module"] == "sales"


class TestConsolidatedFooter:
    """UIX-030: the summary sits left and every control shares one block."""

    def test_footer_reports_the_visible_range_and_total(
        self, administrador: User
    ) -> None:
        seed_many(30)

        body = page_body(audit_list_html(administrador))

        assert "Mostrando registros 1-25 de 30" in body

    def test_second_page_reports_its_own_range(self, administrador: User) -> None:
        seed_many(30)

        body = page_body(audit_list_html(administrador, {"page": "2"}))

        assert "Mostrando registros 26-30 de 30" in body

    def test_previous_next_and_numbers_share_one_block(
        self, administrador: User
    ) -> None:
        seed_many(30)

        nav = _pagination_nav(page_body(audit_list_html(administrador)))

        assert "Anterior" in nav
        assert ">2</a>" in nav
        assert "Siguiente" in nav
        # The block itself must not spread its children: only the footer
        # wrapper separates the summary from the controls.
        assert "justify-between" not in nav

    def test_summary_sits_outside_the_pagination_landmark(
        self, administrador: User
    ) -> None:
        seed_many(30)

        body = page_body(audit_list_html(administrador))
        nav = _pagination_nav(body)

        assert body.index("Mostrando registros") < body.index(nav)

    def test_wide_history_renders_a_non_interactive_ellipsis(
        self, administrador: User, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr("apps.audit.views.AUDIT_LIST_PAGE_SIZE", 1)
        seed_many(10)

        nav = _pagination_nav(page_body(audit_list_html(administrador)))

        assert re.search(r'<span[^>]*aria-hidden="true"[^>]*>…</span>', nav)
        assert "…</a>" not in nav


class TestSlidingWindow:
    """UIX-030: a bounded window follows the current page, never all of it."""

    def test_short_history_renders_every_page_without_ellipsis(self) -> None:
        assert _window(_links_for(4, num_pages=7)) == [1, 2, 3, 4, 5, 6, 7]

    def test_first_page_keeps_the_start_and_the_last_page(self) -> None:
        assert _window(_links_for(1)) == [1, 2, 3, "…", 100]

    def test_middle_page_keeps_two_neighbours_and_both_ends(self) -> None:
        assert _window(_links_for(50)) == [1, "…", 48, 49, 50, 51, 52, "…", 100]

    def test_last_page_keeps_the_end_and_the_first_page(self) -> None:
        assert _window(_links_for(100)) == [1, "…", 98, 99, 100]

    def test_no_page_renders_more_than_nine_slots(self) -> None:
        assert max(len(_links_for(page)) for page in range(1, 101)) <= 9

    def test_ellipsis_markers_are_not_links(self) -> None:
        ellipses = [link for link in _links_for(50) if link["is_ellipsis"]]

        assert ellipses
        assert all(link["number"] is None and link["href"] == "" for link in ellipses)


class TestEmptyStates:
    """Two empties, two replies; only the filtered one offers a way out."""

    def test_no_history_shows_the_neutral_message_without_an_action(
        self, administrador: User
    ) -> None:
        block = _empty_state(page_body(audit_list_html(administrador)))

        assert "Aún no se ha registrado actividad." in block
        assert "No hay eventos que coincidan con los filtros." not in block
        assert "Limpiar filtros" not in block

    def test_no_match_shows_the_filters_message_with_a_clear_action(
        self, administrador: User
    ) -> None:
        log_at(timezone.now(), action="SALE_REGISTERED", entity_type="sales.sale")

        block = _empty_state(
            page_body(audit_list_html(administrador, {"q": "zzz-no-match"}))
        )

        assert "No hay eventos que coincidan con los filtros." in block
        assert "Aún no se ha registrado actividad." not in block
        assert f'href="{reverse("audit:list")}"' in block
