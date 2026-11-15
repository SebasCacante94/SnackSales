"""UIX-091: every list shares one pagination bar, hidden on a single page.

The component is asserted directly instead of through one screen at a time:
the per-module suites already pin their own page sizes, filter-preserving
links and empty states. What has to hold for every one of them is the shape
here - the Auditoría footer, the ``Mostrando registros X-Y de Z`` summary, the
elided page window, and no controls at all while the result set fits on one
page.
"""

from __future__ import annotations

from typing import Any

from django.core.paginator import Page, Paginator
from django.template.loader import render_to_string

COMPONENT = "components/pagination.html"
PAGE_SIZE = 25


def _page(count: int, page: int = 1) -> Page[int]:
    """Return a page object over ``count`` records at the standard size."""
    return Paginator(range(count), PAGE_SIZE).get_page(page)


def _links(
    count: int, current: int = 1, *, base: str = "/ventas/"
) -> list[dict[str, Any]]:
    """Build the template-ready links a view would pass for ``count`` records."""
    paginator = Paginator(range(count), PAGE_SIZE)
    links: list[dict[str, Any]] = []
    for item in paginator.get_elided_page_range(current, on_each_side=1, on_ends=1):
        if str(item) == str(paginator.ELLIPSIS):
            links.append(
                {"number": None, "href": "", "is_current": False, "is_ellipsis": True}
            )
        else:
            number = int(item)
            href = base if number == 1 else f"{base}?page={number}"
            links.append(
                {
                    "number": number,
                    "href": href,
                    "is_current": number == current,
                    "is_ellipsis": False,
                }
            )
    return links


def _render(
    count: int,
    current: int = 1,
    *,
    target: str = "",
    previous_url: str = "",
    next_url: str = "",
) -> str:
    """Render the shared bar as one of the lists would."""
    return render_to_string(
        COMPONENT,
        {
            "page_obj": _page(count, current),
            "page_links": _links(count, current),
            "previous_url": previous_url,
            "next_url": next_url,
            "pagination_target": target,
        },
    )


class TestVisibility:
    def test_one_page_should_render_nothing(self) -> None:
        html = _render(PAGE_SIZE)

        assert html.strip() == ""
        assert "Mostrando registros" not in html
        assert 'aria-label="Paginación"' not in html

    def test_an_empty_list_should_render_nothing(self) -> None:
        assert _render(0).strip() == ""

    def test_two_pages_should_render_the_summary_and_the_controls(self) -> None:
        html = _render(30)

        assert "Mostrando registros 1-25 de 30" in html
        assert 'aria-label="Paginación"' in html
        assert "Anterior" in html
        assert "Siguiente" in html

    def test_the_second_page_should_report_its_own_range(self) -> None:
        html = _render(30, 2, previous_url="/ventas/")

        assert "Mostrando registros 26-30 de 30" in html


class TestControls:
    def test_the_summary_should_sit_outside_the_landmark(self) -> None:
        html = _render(30)

        assert html.index("Mostrando registros") < html.index("<nav")

    def test_the_control_block_should_not_spread_its_children(self) -> None:
        html = _render(30)
        nav = html[html.index("<nav") : html.index("</nav>")]

        assert "justify-between" not in nav

    def test_the_current_page_should_be_marked_not_linked(self) -> None:
        html = _render(30, 2)

        assert 'aria-current="page"' in html
        assert ">2</span>" in html

    def test_disabled_ends_should_be_non_interactive(self) -> None:
        html = _render(30, next_url="/ventas/?page=2")

        assert html.count('aria-disabled="true"') == 1
        assert "Anterior" in html

    def test_a_wide_history_should_render_one_non_interactive_ellipsis(self) -> None:
        html = _render(25 * 100, 50, previous_url="/ventas/?page=49")

        assert html.count(">…</span>") == 2
        assert "…</a>" not in html


class TestHtmx:
    def test_links_should_swap_the_requested_region_when_a_target_is_given(
        self,
    ) -> None:
        html = _render(
            30,
            next_url="/ventas/?page=2",
            target="#sales-results",
        )

        assert 'hx-get="/ventas/?page=2"' in html
        assert 'hx-target="#sales-results"' in html
        assert 'hx-select="#sales-results"' in html
        assert 'hx-swap="outerHTML"' in html
        assert 'hx-push-url="true"' in html

    def test_links_should_stay_plain_without_a_target(self) -> None:
        html = _render(30, next_url="/ventas/?page=2")

        assert "hx-get=" not in html
        assert 'href="/ventas/?page=2"' in html
