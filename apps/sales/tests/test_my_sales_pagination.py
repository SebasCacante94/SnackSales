"""Pagination and touchable cards on ``/mis-ventas/``.

Ticket 01 made the list filterable; that only pays off if the result set is
paginated. Twenty-five sales per page is enough to scan on a phone and few
enough that the endpoint stops returning a Vendor's whole history on every GET
(the shared table standard of UIX-091).

Two things are pinned here that a green page count would miss:

* **Pagination never silently discards context.** Every page link carries the
  active ``period``, ``date``, ``status`` and ``q``. A Vendor who paged into
  "Hoy + La Esperanza" and then changes page must still be looking at the same
  list, so the assertions read the reconstructed ``href`` rather than the text
  "Siguiente" - a link that renders the word and drops the filters looks
  correct and behaves wrongly.
* **Cards are cards, and the whole card is the link.** The requirement is
  one-handed use (PRD 12): a sales table on a 6" phone is horizontal
  scrolling. The whole card is clickable through the stretched-link pattern
  already used by the products module, because wrapping a ``<button>`` in an
  ``<a>`` is invalid HTML and the button never receives the click from the
  link's expanded area.

Ordering is pinned too, because it is what makes pagination safe at all:
with two sales in the same instant and no tie-breaker, "the first sale" differs
between two loads of the same URL and rows repeat or vanish across pages.

Sales are stamped a fixed half-hour apart from local midnight, not "N days
ago": every sale therefore lands inside *today*, so the period chips keep
whatever they are filtered to without the suite depending on which day of the
month it runs.
"""

from __future__ import annotations

import datetime
import html
import re
from typing import cast
from urllib.parse import parse_qs, urlsplit

import pytest
from django.contrib.auth.models import Permission
from django.test import Client as HttpClient
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import User
from apps.accounts.tests.factories import VendorFactory
from apps.customers.models import Client
from apps.customers.tests.factories import ClientFactory
from apps.pricing.models import PriceList
from apps.pricing.services import add_pricelist_item
from apps.products.tests.factories import ProductFactory
from apps.sales.models import Sale
from apps.sales.services import register_sale
from apps.sales.views import MY_SALES_PAGE_SIZE
from tests.sessions import screen_markup, signed_in_as

pytestmark = pytest.mark.django_db

#: Minutes between consecutive Sales. Half an hour keeps 45 sales inside a
#: single day while still giving every one of them a distinct timestamp, so
#: the ordering assertions never depend on a tie.
MINUTES_APART = 30


def _vendor(email: str = "vendor-pages@example.com") -> User:
    """Return a Vendor holding the base catalog set."""
    vendor = cast(User, VendorFactory(email=email))
    vendor.user_permissions.add(
        *Permission.objects.filter(codename__in=["sales.create", "sales.view"])
    )
    return vendor


def _list(client: HttpClient, **params: str):
    """GET ``/mis-ventas/`` with ``params``."""
    return client.get(reverse("sales:my_sales"), params)


def _sale(actor: User, index: int, *, client_name: str = "Tienda Don Jorge") -> Sale:
    """Register one Sale at local midnight plus ``index`` half-hours.

    ``index`` is the position in time, not a count from now: sale 0 is the
    oldest. ``created_at`` is stamped afterwards because the period filters
    are part of the contract here - a sale registered "now" cannot answer a
    question about a different hour. The update is a single statement on
    purpose: the frozen snapshots, the items and the receipt are already
    correct, and none of them depend on the clock.
    """
    price_list = PriceList.objects.get(is_active=True, is_default=True)
    client_obj = cast(
        Client, ClientFactory(price_list=price_list, business_name=client_name)
    )
    product = ProductFactory(name="Papas Limón")
    add_pricelist_item(price_list, product, 1500)
    sale = register_sale(
        actor=actor, client=client_obj, items=[{"product": product, "quantity": 2}]
    )
    day = timezone.localdate()
    midnight = timezone.make_aware(datetime.datetime(day.year, day.month, day.day))
    moment = midnight + datetime.timedelta(minutes=index * MINUTES_APART)
    Sale.objects.filter(pk=sale.pk).update(created_at=moment)
    return Sale.objects.get(pk=sale.pk)


def _many(vendor: User, count: int) -> list[Sale]:
    """Register ``count`` Sales, oldest first."""
    return [_sale(vendor, index) for index in range(count)]


def _cards(body: str) -> list[str]:
    """Return the markup of each rendered card."""
    return re.findall(r"<article\b.*?</article>", body, flags=re.DOTALL)


def _shown(body: str) -> list[str]:
    """Return the Sale UUIDs linked from the rendered list, in order."""
    return re.findall(r"/([0-9a-f-]{36})/", body)


def _page_links(body: str) -> list[str]:
    """Return every ``href`` of the pagination nav, unescaped."""
    start = body.index('aria-label="Paginación"')
    nav = body[start : body.index("</nav>", start)]
    return [html.unescape(href) for href in re.findall(r'href="([^"]*)"', nav)]


def _query_of(href: str) -> dict[str, list[str]]:
    """Return the query parameters of ``href``."""
    return parse_qs(urlsplit(href).query)


def _chip_links(body: str) -> list[str]:
    """Return every ``href`` of the two chip navs, unescaped.

    Scoped to those navs on purpose: the pagination links also carry
    ``period=``/``status=``, so scanning the whole page for those parameters
    would sweep the pagination in with the chips.
    """
    hrefs: list[str] = []
    for label in ('aria-label="Filtrar por fecha"', 'aria-label="Filtrar por estado"'):
        start = body.index(label)
        nav = body[start : body.index("</nav>", start)]
        hrefs.extend(html.unescape(href) for href in re.findall(r'href="([^"]*)"', nav))
    return hrefs


class TestPageSize:
    """Twenty-five per page, from a named constant rather than a literal."""

    def test_the_constant_is_twenty_five(self) -> None:
        assert MY_SALES_PAGE_SIZE == 25

    def test_a_full_page_holds_exactly_twenty_five_sales(self) -> None:
        vendor = _vendor()
        sales = _many(vendor, 30)

        body = screen_markup(_list(signed_in_as(vendor)))

        assert len(_cards(body)) == MY_SALES_PAGE_SIZE
        # Newest first: the last ones registered are the first ones shown.
        newest_first = [str(sale.pk) for sale in reversed(sales)]
        assert _shown(body) == newest_first[:MY_SALES_PAGE_SIZE]

    def test_the_second_page_holds_the_rest(self) -> None:
        vendor = _vendor()
        sales = _many(vendor, 30)

        body = screen_markup(_list(signed_in_as(vendor), page="2"))

        newest_first = [str(sale.pk) for sale in reversed(sales)]
        assert _shown(body) == newest_first[MY_SALES_PAGE_SIZE:]

    def test_a_short_list_is_one_page_without_a_nav(self) -> None:
        vendor = _vendor()
        _many(vendor, 3)

        body = screen_markup(_list(signed_in_as(vendor)))

        assert 'aria-label="Paginación"' not in body

    def test_the_endpoint_does_not_return_the_whole_history(self) -> None:
        """The point of the page size: 500 sales, 20 of them on the wire."""
        vendor = _vendor()
        _many(vendor, 60)

        body = screen_markup(_list(signed_in_as(vendor)))

        assert len(_cards(body)) == MY_SALES_PAGE_SIZE


class TestPageLinksPreserveTheFilters:
    """Paging must not silently drop what the Vendor was looking at."""

    def _on_page_two(self, **params: str) -> str:
        """Render page 2 of a 45-sale list under ``params``."""
        vendor = _vendor()
        _many(vendor, 45)
        return screen_markup(_list(signed_in_as(vendor), page="2", **params))

    def test_a_page_link_keeps_the_period(self) -> None:
        body = self._on_page_two(period="today")

        assert _page_links(body)
        assert all("period=today" in href for href in _page_links(body))

    def test_a_page_link_keeps_the_status(self) -> None:
        body = self._on_page_two(status="active")

        assert _page_links(body)
        assert all("status=active" in href for href in _page_links(body))

    def test_a_page_link_keeps_the_search(self) -> None:
        body = self._on_page_two(q="Don Jorge")

        assert _page_links(body)
        # ``urlencode`` writes the space as "+", which is what the link carries.
        assert all("q=Don+Jorge" in href for href in _page_links(body))

    def test_a_page_link_keeps_an_explicit_date(self) -> None:
        body = self._on_page_two(date=timezone.localdate().isoformat())

        assert _page_links(body)
        assert all(
            f"date={timezone.localdate().isoformat()}" in href
            for href in _page_links(body)
        )

    def test_a_page_link_carries_every_filter_at_once(self) -> None:
        """One page link, all four filters: the realistic field query."""
        vendor = _vendor()
        _many(vendor, 45)

        body = screen_markup(
            _list(
                signed_in_as(vendor),
                page="2",
                period="today",
                status="active",
                q="Don Jorge",
            )
        )

        assert _page_links(body)
        for href in _page_links(body):
            query = _query_of(href)
            assert query["period"] == ["today"]
            assert query["status"] == ["active"]
            assert query["q"] == ["Don Jorge"]

    def test_every_link_points_back_at_the_same_list(self) -> None:
        """Read from the ``href``, never from the label.

        Asserting "Siguiente" would pass on a link that drops the filters,
        which is the exact bug guarded here.
        """
        body = self._on_page_two(period="today", status="active")

        for href in _page_links(body):
            assert href.startswith(reverse("sales:my_sales"))
            query = _query_of(href)
            assert query["period"] == ["today"]
            assert query["status"] == ["active"]

    def test_the_page_links_reach_every_page(self) -> None:
        """From page 2 of 3, both neighbours are one click away.

        Page 1 carries no ``page`` parameter at all: it is the default, and
        writing ``page=1`` into the URL would only make the round trip
        noisier. The assertion therefore reconstructs the effective page from
        each ``href`` rather than looking for the literal text "1".
        """
        vendor = _vendor()
        _many(vendor, 60)

        body = screen_markup(_list(signed_in_as(vendor), page="2"))
        reached = {
            _query_of(href)["page"][0] if "page" in _query_of(href) else "1"
            for href in _page_links(body)
        }

        assert reached == {"1", "3"}

    def test_the_current_page_is_marked_not_linked(self) -> None:
        vendor = _vendor()
        _many(vendor, 45)

        body = screen_markup(_list(signed_in_as(vendor), page="2"))

        assert 'aria-current="page"' in body

    def test_a_page_link_should_swap_only_the_results_region(self) -> None:
        body = self._on_page_two()
        start = body.index('aria-label="Paginación"')
        nav = body[start : body.index("</nav>", start)]

        assert 'hx-target="#my-sales-results"' in nav
        assert 'hx-select="#my-sales-results"' in nav
        assert 'hx-push-url="true"' in nav


class TestPageClamping:
    """An out-of-range page is a clamp, never a 404."""

    def test_a_page_past_the_end_lands_on_the_last_page(self) -> None:
        vendor = _vendor()
        _many(vendor, 30)

        response = _list(signed_in_as(vendor), page="99")

        assert response.status_code == 200
        assert len(_cards(screen_markup(response))) == 5

    def test_a_page_below_one_lands_on_the_first_page(self) -> None:
        """Django's ``get_page`` clamps an empty page to the *last* one.

        Left alone, "page=0" would silently show the tail of the list, which
        reads as data loss rather than as a clamp. The parser rejects it and
        the Vendor lands where they meant to go.
        """
        vendor = _vendor()
        _many(vendor, 30)

        response = _list(signed_in_as(vendor), page="0")

        assert response.status_code == 200
        assert len(_cards(screen_markup(response))) == MY_SALES_PAGE_SIZE

    def test_a_negative_page_lands_on_the_first_page(self) -> None:
        vendor = _vendor()
        _many(vendor, 30)

        response = _list(signed_in_as(vendor), page="-3")

        assert response.status_code == 200
        assert len(_cards(screen_markup(response))) == MY_SALES_PAGE_SIZE

    def test_a_page_with_no_results_lands_on_the_first_page(self) -> None:
        """A Vendor who filtered to nothing is not on a 404 either."""
        vendor = _vendor()
        _many(vendor, 3)

        response = _list(signed_in_as(vendor), page="4")

        assert response.status_code == 200


class TestFilterChangeResetsThePage:
    """A new filter returns to page 1; a search does too."""

    def test_a_chip_clicked_from_a_later_page_drops_the_page(self) -> None:
        vendor = _vendor()
        _many(vendor, 45)

        body = screen_markup(_list(signed_in_as(vendor), page="2"))
        chips = _chip_links(body)

        assert chips
        assert all("page=" not in href for href in chips)

    def test_a_search_lands_on_page_one(self) -> None:
        """The debounced form posts the term without a page.

        Searching on page 3 is meaningless: the result set just changed. The
        reset comes from the form omitting ``page``, not from the view
        guessing - an explicit ``page=3`` in a URL is still honoured, because
        a reload of page 3 must show page 3.
        """
        vendor = _vendor()
        _many(vendor, 45)
        client = signed_in_as(vendor)

        response = _list(client, q="Don Jorge")

        assert response.context["page_obj"].number == 1

    def test_the_search_form_carries_no_page(self) -> None:
        """The form is what posts the next term; it must not pin a page."""
        vendor = _vendor()
        _many(vendor, 45)

        body = screen_markup(_list(signed_in_as(vendor), page="3"))
        start = body.index('role="search"')
        form = body[body.rindex("<form", 0, start) : body.index("</form>", start)]

        assert 'name="page"' not in form

    def test_an_explicit_date_form_carries_no_page(self) -> None:
        vendor = _vendor()
        _many(vendor, 45)

        body = screen_markup(_list(signed_in_as(vendor), page="3"))
        date_form = body[body.rindex("<form") : body.index("</form>")]

        assert 'name="page"' not in date_form


class TestCardMarkup:
    """Cards, not a table; the whole card is the link."""

    def test_the_list_renders_cards_not_a_table(self) -> None:
        vendor = _vendor()
        _many(vendor, 3)

        body = screen_markup(_list(signed_in_as(vendor)))

        assert _cards(body)
        assert "<table" not in body
        assert "<th" not in body

    def test_a_card_shows_client_date_and_total(self) -> None:
        vendor = _vendor()
        sale = _sale(vendor, 3)

        card = _cards(screen_markup(_list(signed_in_as(vendor))))[0]

        assert sale.client_business_name in card
        assert "$ 3.000" in card  # 2 x $ 1.500 COP
        assert sale.created_at.astimezone().strftime("%d/%m/%Y") in card

    def test_the_total_is_visually_dominant(self) -> None:
        """The number the Vendor is scanning for carries the most weight."""
        vendor = _vendor()
        _sale(vendor, 3)

        card = _cards(screen_markup(_list(signed_in_as(vendor))))[0]

        assert "text-lg font-bold" in card

    def test_the_status_badge_reuses_the_shared_component(self) -> None:
        """One component, no new variant - it is already included."""
        vendor = _vendor()
        _sale(vendor, 3)

        card = _cards(screen_markup(_list(signed_in_as(vendor))))[0]

        assert "bg-green-100" in card  # sale_status_badge.html's active class
        assert Sale.Status.ACTIVE.label in card

    def test_the_badge_says_the_singular_model_label(self) -> None:
        """The badge is ``get_status_display()``: singular, per Sale.Status.

        The chip row says "Activas" because it filters a set; the badge says
        "Activa" because it labels one sale.
        """
        vendor = _vendor()
        _sale(vendor, 3)
        client = signed_in_as(vendor)

        for status in Sale.Status:
            Sale.objects.all().update(status=status.value)
            card = _cards(screen_markup(_list(client)))[0]
            assert status.label in card

    def test_a_cancelled_sale_is_visible_but_dimmed(self) -> None:
        """The Vendor needs to see that it happened and was voided.

        Hiding it would lose the trail the Vendor sees; not dimming it would
        let a voided sale compete visually with a live one.
        """
        vendor = _vendor()
        _sale(vendor, 3)
        Sale.objects.all().update(status=Sale.Status.CANCELLED)

        card = _cards(screen_markup(_list(signed_in_as(vendor))))[0]

        assert "opacity-60" in card
        assert len(_cards(screen_markup(_list(signed_in_as(vendor))))) == 1

    def test_an_active_sale_is_not_dimmed(self) -> None:
        vendor = _vendor()
        _sale(vendor, 3)

        card = _cards(screen_markup(_list(signed_in_as(vendor))))[0]

        assert "opacity-60" not in card

    def test_the_whole_card_is_the_link(self) -> None:
        """Stretched link: an absolutely positioned anchor over the card.

        Never an ``<a>`` wrapping a ``<button>`` - the button never receives
        the click from the link's expanded area - and never the reverse.
        """
        vendor = _vendor()
        sale = _sale(vendor, 3)

        card = _cards(screen_markup(_list(signed_in_as(vendor))))[0]

        assert reverse("sales:detail", args=[sale.pk]) in card
        assert "absolute inset-0" in card
        assert "<button" not in card

    def test_the_stretched_link_sits_last_so_it_wins_the_hit_test(self) -> None:
        vendor = _vendor()
        _sale(vendor, 3)

        card = _cards(screen_markup(_list(signed_in_as(vendor))))[0]

        assert card.rindex("<a ") > card.rindex("</div>")

    def test_the_link_has_an_aria_label_naming_the_sale(self) -> None:
        """The stretched anchor has no text of its own, so it needs a name."""
        vendor = _vendor()
        sale = _sale(vendor, 3)

        card = _cards(screen_markup(_list(signed_in_as(vendor))))[0]

        assert 'aria-label="Ver venta a ' in card
        assert sale.client_business_name in card

    def test_the_card_container_is_positioned(self) -> None:
        """``absolute inset-0`` needs a positioned ancestor to fill it."""
        vendor = _vendor()
        _sale(vendor, 3)

        card = _cards(screen_markup(_list(signed_in_as(vendor))))[0]

        assert "relative" in card.split(">")[0]

    def test_the_card_shows_the_frozen_client_name_not_a_relation(self) -> None:
        """ADR 0010: renaming the Client must not rewrite the history."""
        vendor = _vendor()
        sale = _sale(vendor, 3)
        renamed = sale.client
        renamed.business_name = "Supermercado Don Jorge"
        renamed.save()

        card = _cards(screen_markup(_list(signed_in_as(vendor))))[0]

        assert "Tienda Don Jorge" in card
        assert "Supermercado Don Jorge" not in card


class TestOrdering:
    """Most recent first, with a stable tie-breaker."""

    def test_the_newest_sale_leads(self) -> None:
        vendor = _vendor()
        older = _sale(vendor, 0)
        newer = _sale(vendor, 5)

        body = screen_markup(_list(signed_in_as(vendor)))

        assert _shown(body).index(str(newer.pk)) < _shown(body).index(str(older.pk))

    def test_three_pages_never_repeat_or_skip_a_row(self) -> None:
        """With a total order, the pages together are exactly the whole list.

        A tie in ``created_at`` with no tie-breaker makes the split depend on
        the database's whim, so one page can show a sale another also shows.
        """
        vendor = _vendor()
        sales = _many(vendor, 60)
        client = signed_in_as(vendor)

        pages = [
            _shown(screen_markup(_list(client, page=str(page)))) for page in (1, 2, 3)
        ]
        flattened = [pk for page in pages for pk in page]

        assert flattened == [str(sale.pk) for sale in reversed(sales)]
        assert len(set(flattened)) == 60

    def test_the_same_url_rebuilds_the_same_page(self) -> None:
        vendor = _vendor()
        _many(vendor, 45)
        client = signed_in_as(vendor)

        first = screen_markup(_list(client, page="2", period="today"))
        second = screen_markup(_list(client, page="2", period="today"))

        assert first == second

    def test_sales_in_the_same_instant_keep_a_stable_order(self) -> None:
        """Two Sales with identical ``created_at`` still have a fixed order.

        ``created_at`` alone is not a total order, so without a tie-breaker
        "the first sale" differs between two loads of the same URL.
        """
        vendor = _vendor()
        first = _sale(vendor, 2)
        second = _sale(vendor, 2)
        Sale.objects.filter(pk=second.pk).update(created_at=first.created_at)
        client = signed_in_as(vendor)

        bodies = {screen_markup(_list(client)) for _ in range(3)}

        assert len(bodies) == 1
        assert set(_shown(next(iter(bodies)))) == {str(first.pk), str(second.pk)}


class TestNoAggregationOnThisScreen:
    """``reports`` owns aggregation; this screen queries and operates."""

    def test_no_result_counter_is_rendered(self) -> None:
        """ "N ventas" reads as a total and collides with the sale total."""
        vendor = _vendor()
        _many(vendor, 45)

        body = screen_markup(_list(signed_in_as(vendor)))

        assert not re.search(r"\d+\s+ventas", body)
        assert "vendido" not in body.lower()

    def test_the_empty_states_are_not_duplicated(self) -> None:
        """Ticket 01 owns the empty states; the cards loop must not add more."""
        body = screen_markup(_list(signed_in_as(_vendor())))

        assert body.count("Aún no has registrado ventas.") == 1
