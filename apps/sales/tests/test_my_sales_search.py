"""Client search over the frozen snapshots on ``/mis-ventas/``.

Two years of history in one list is only manageable if the Vendor can narrow
it. This module pins the search field on ``VendorMySalesListView``: an
``icontains`` over ``client_business_name`` **and** ``client_full_name``, the
frozen copies of ADR 0010.

The load-bearing assertions are not the substring matches but the ones about
a *renamed* Client: the screen displays ``client_business_name`` (ticket 04),
so searching the live ``Sale.client`` relation would make a sale visible on
screen but unsearchable by the very name printed on it, and findable under a
name that is not on it at all. Two sources of truth for "what is this client
called" is not an option, so the negative cases are pinned with the same
weight as the positive ones.

Deliberately absent: accent normalization and multi-term AND. The products
module already searches this way, and a Vendor who needs more gets one
consistent implementation rather than two with different rules.

The markup assertions cover the contract, not browser behavior: the project
does not claim JS-tested HTMX behavior anywhere (ADR 0009), so these pin the
attributes the swap depends on.
"""

from __future__ import annotations

import datetime
import re
from typing import cast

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
from tests.sessions import screen_markup, signed_in_as

pytestmark = pytest.mark.django_db


def _vendor(email: str = "vendor-search@example.com") -> User:
    """Return a Vendor holding the base catalog set."""
    vendor = cast(User, VendorFactory(email=email))
    vendor.user_permissions.add(
        *Permission.objects.filter(codename__in=["sales.create", "sales.view"])
    )
    return vendor


def _client(business_name: str, first_name: str = "", last_name: str = "") -> Client:
    """Return an active Client on the default PriceList.

    ``full_name`` is a read-only property assembled from the name parts, so
    the contact is set through those fields rather than through a keyword.
    """
    price_list = PriceList.objects.get(is_active=True, is_default=True)
    return cast(
        Client,
        ClientFactory(
            price_list=price_list,
            business_name=business_name,
            first_name=first_name,
            first_last_name=last_name,
        ),
    )


def _sale(
    actor: User,
    client_obj: Client,
    *,
    days_ago: int = 0,
    status: str = Sale.Status.ACTIVE,
) -> Sale:
    """Register a Sale for ``client_obj``, ``days_ago`` days in the past.

    ``created_at`` is stamped afterwards because the period filters are part
    of the contract here: a sale registered "now" cannot answer a question
    about last Tuesday. The update is a single statement on purpose - the
    frozen snapshots, the items and the receipt are already correct, and none
    of them depend on the clock.
    """
    product = ProductFactory(name="Papas Limón")
    add_pricelist_item(client_obj.price_list, product, 1500)
    sale = register_sale(
        actor=actor, client=client_obj, items=[{"product": product, "quantity": 2}]
    )
    day = timezone.localdate() - datetime.timedelta(days=days_ago)
    moment = timezone.make_aware(datetime.datetime(day.year, day.month, day.day, 12))
    Sale.objects.filter(pk=sale.pk).update(created_at=moment, status=status)
    return Sale.objects.get(pk=sale.pk)


def _search(client: HttpClient, term: str, **params: str):
    """GET ``/mis-ventas/`` with ``term`` as the search term."""
    return client.get(reverse("sales:my_sales"), {"q": term, **params})


def _shown(body: str) -> set[str]:
    """Return the UUIDs linked from the rendered results."""
    return set(re.findall(r"/([0-9a-f-]{36})/", body))


def _search_form(body: str) -> str:
    """Return the markup of the search form."""
    start = body.rindex("<form", 0, body.index('role="search"'))
    return body[start : body.index("</form>", start) + len("</form>")]


def _results_region(body: str) -> str:
    """Return the markup of the results region, the search's swap target."""
    start = body.index('id="my-sales-results"')
    return body[start : body.index("</section>", start)]


class TestSearchMatchesTheSnapshot:
    """``q`` matches both frozen identity fields."""

    def test_finds_by_business_name(self) -> None:
        vendor = _vendor()
        wanted = _sale(vendor, _client("Tienda La Esperanza"))
        _sale(vendor, _client("Bodega El Progreso"))

        body = screen_markup(_search(signed_in_as(vendor), "Esperanza"))

        assert _shown(body) == {str(wanted.pk)}

    def test_finds_by_full_name(self) -> None:
        """The screen lists the contact, so it must be searchable too."""
        vendor = _vendor()
        wanted = _sale(vendor, _client("Tienda Don Jorge", last_name="Alvarez"))
        _sale(vendor, _client("Bodega El Progreso", last_name="Lopez"))

        body = screen_markup(_search(signed_in_as(vendor), "Alvarez"))

        assert _shown(body) == {str(wanted.pk)}

    def test_match_is_a_substring_not_a_whole_word(self) -> None:
        vendor = _vendor()
        wanted = _sale(vendor, _client("Supermercado La Esperanza del Norte"))

        body = screen_markup(_search(signed_in_as(vendor), "Esperanza"))

        assert _shown(body) == {str(wanted.pk)}

    def test_match_is_case_insensitive(self) -> None:
        vendor = _vendor()
        wanted = _sale(vendor, _client("Tienda La Esperanza"))

        body = screen_markup(_search(signed_in_as(vendor), "eSpErAnZa"))

        assert _shown(body) == {str(wanted.pk)}

    def test_search_does_not_match_the_product_name(self) -> None:
        """The field says "Buscar por cliente"; it is not a product search."""
        vendor = _vendor()
        _sale(vendor, _client("Tienda Don Jorge"))

        body = screen_markup(_search(signed_in_as(vendor), "Papas"))

        assert _shown(body) == set()


class TestSearchNeverReadsTheLiveClient:
    """ADR 0010: the frozen copy is the only source of truth."""

    def test_a_renamed_client_leaves_the_old_name_findable(self) -> None:
        """The regression that motivates searching the snapshot.

        The Client was renamed after the sale, so the live row says
        "Supermercado La Esperanza" while the sale still reads "Tienda La
        Esperanza". The Vendor remembers what the receipt said.
        """
        vendor = _vendor()
        renamed = _client("Tienda La Esperanza")
        sale = _sale(vendor, renamed)
        renamed.business_name = "Supermercado La Esperanza"
        renamed.save()

        body = screen_markup(_search(signed_in_as(vendor), "Tienda La Esperanza"))

        assert _shown(body) == {str(sale.pk)}

    def test_the_new_name_does_not_match_an_older_sale(self) -> None:
        """The converse, and the reason the live relation is not a fallback.

        If the search quietly also read ``Sale.client.business_name``, the
        Vendor would find the sale under a name that is not on the sale at
        all - and would stop finding it under the name that is.
        """
        vendor = _vendor()
        renamed = _client("Tienda La Esperanza")
        sale = _sale(vendor, renamed)
        renamed.business_name = "Supermercado La Esperanza"
        renamed.save()

        body = screen_markup(_search(signed_in_as(vendor), "Supermercado"))

        assert _shown(body) == set()
        assert str(sale.pk) not in _shown(body)

    def test_a_deactivated_client_leaves_the_sale_findable(self) -> None:
        """Deactivation never touches historical sales."""
        vendor = _vendor()
        deactivated = _client("Tienda La Esperanza")
        sale = _sale(vendor, deactivated)
        deactivated.is_active = False
        deactivated.save()

        body = screen_markup(_search(signed_in_as(vendor), "Esperanza"))

        assert _shown(body) == {str(sale.pk)}


class TestSearchCombinesWithTheOtherFilters:
    """Two axes compose; neither wins over the other."""

    def test_search_narrows_a_period(self) -> None:
        vendor = _vendor()
        wanted = _sale(vendor, _client("Tienda La Esperanza"), days_ago=0)
        _sale(vendor, _client("Tienda La Esperanza"), days_ago=30)

        body = screen_markup(_search(signed_in_as(vendor), "Esperanza", period="today"))

        assert _shown(body) == {str(wanted.pk)}

    def test_period_does_not_smuggle_out_of_period_sales(self) -> None:
        """Same term, same client, different period, different result."""
        vendor = _vendor()
        _sale(vendor, _client("Tienda La Esperanza"), days_ago=30)
        today = _sale(vendor, _client("Tienda La Esperanza"), days_ago=0)

        body = screen_markup(_search(signed_in_as(vendor), "Esperanza", period="today"))

        assert _shown(body) == {str(today.pk)}

    def test_search_narrows_the_status(self) -> None:
        vendor = _vendor()
        wanted = _sale(
            vendor, _client("Tienda La Esperanza"), status=Sale.Status.ACTIVE
        )
        _sale(vendor, _client("Tienda La Esperanza"), status=Sale.Status.CANCELLED)

        body = screen_markup(
            _search(signed_in_as(vendor), "Esperanza", status="active")
        )

        assert _shown(body) == {str(wanted.pk)}

    def test_all_three_axes_at_once(self) -> None:
        """Hoy + Activas + un cliente: the realistic field query.

        Four sales to the same Client, one of each way of being the wrong
        answer - wrong period, wrong status, or both - plus the one that
        survives all three.
        """
        vendor = _vendor()
        wanted = _sale(vendor, _client("Tienda La Esperanza"), days_ago=0)
        _sale(
            vendor,
            _client("Tienda La Esperanza"),
            days_ago=0,
            status=Sale.Status.CANCELLED,
        )
        _sale(
            vendor,
            _client("Tienda La Esperanza"),
            days_ago=0,
            status=Sale.Status.MODIFIED,
        )
        _sale(vendor, _client("Tienda La Esperanza"), days_ago=40)
        _sale(vendor, _client("Bodega El Progreso"), days_ago=0)

        body = screen_markup(
            _search(signed_in_as(vendor), "Esperanza", period="today", status="active")
        )

        assert _shown(body) == {str(wanted.pk)}

    def test_an_explicit_date_still_applies(self) -> None:
        vendor = _vendor()
        target = timezone.localdate() - datetime.timedelta(days=3)
        wanted = _sale(vendor, _client("Tienda La Esperanza"), days_ago=3)
        _sale(vendor, _client("Tienda La Esperanza"), days_ago=0)

        body = screen_markup(
            _search(
                signed_in_as(vendor), "Esperanza", date=target.isoformat(), period="all"
            )
        )

        assert _shown(body) == {str(wanted.pk)}


class TestEmptyAndAbsentTerms:
    """An empty term is not a search for the empty string."""

    def test_empty_term_does_not_filter(self) -> None:
        vendor = _vendor()
        first = _sale(vendor, _client("Tienda Don Jorge"))
        second = _sale(vendor, _client("Bodega El Progreso"))

        body = screen_markup(_search(signed_in_as(vendor), ""))

        assert _shown(body) == {str(first.pk), str(second.pk)}

    def test_whitespace_only_term_does_not_filter(self) -> None:
        vendor = _vendor()
        sale = _sale(vendor, _client("Tienda Don Jorge"))

        body = screen_markup(_search(signed_in_as(vendor), "   "))

        assert _shown(body) == {str(sale.pk)}

    def test_a_term_with_no_match_is_a_search_empty(self) -> None:
        vendor = _vendor()
        _sale(vendor, _client("Tienda Don Jorge"))

        body = screen_markup(_search(signed_in_as(vendor), "cliente-inexistente"))

        assert "No tienes ventas que coincidan con estos filtros." in body

    def test_a_term_with_no_match_is_not_the_no_sales_empty(self) -> None:
        """The Vendor has sales; the search found none. Different situation."""
        vendor = _vendor()
        _sale(vendor, _client("Tienda Don Jorge"))

        body = screen_markup(_search(signed_in_as(vendor), "cliente-inexistente"))

        assert "Aún no has registrado ventas." not in body
        assert "Registrar una venta" not in body


class TestSearchIsUrlDriven:
    """The URL carries the search, so the state is shareable."""

    def test_the_term_is_shown_back_in_the_field(self) -> None:
        body = screen_markup(_search(signed_in_as(_vendor()), "Esperanza"))

        assert 'value="Esperanza"' in body

    def test_the_same_url_restores_the_same_list(self) -> None:
        vendor = _vendor()
        wanted = _sale(vendor, _client("Tienda La Esperanza"))
        _sale(vendor, _client("Bodega El Progreso"))
        client = signed_in_as(vendor)

        first = screen_markup(_search(client, "Esperanza"))
        second = screen_markup(_search(client, "Esperanza"))

        assert first == second
        assert _shown(first) == {str(wanted.pk)}

    def test_the_search_is_scoped_to_the_vendor(self) -> None:
        vendor = _vendor()
        other = _vendor("other-search@example.com")
        mine = _sale(vendor, _client("Tienda La Esperanza"))
        theirs = _sale(other, _client("Tienda La Esperanza"))

        body = screen_markup(_search(signed_in_as(vendor), "Esperanza"))

        assert _shown(body) == {str(mine.pk)}
        assert str(theirs.pk) not in _shown(body)


class TestSearchMarkupContract:
    """The attributes the HTMX swap depends on, not browser-tested JS."""

    def test_the_field_is_a_search_input_with_autocomplete_off(self) -> None:
        form = _search_form(screen_markup(_search(signed_in_as(_vendor()), "")))

        assert 'type="search"' in form
        assert 'name="q"' in form
        assert 'autocomplete="off"' in form

    def test_it_debounces_typing_at_300ms(self) -> None:
        """Wait for a pause, not for every keystroke.

        Without the delay a four-letter client name costs four full queries
        and four swapped result regions on a phone connection.
        """
        form = _search_form(screen_markup(_search(signed_in_as(_vendor()), "")))

        assert "input changed delay:300ms" in form
        assert "search" in form

    def test_it_declares_an_explicit_hx_select(self) -> None:
        """The bug this project already paid for once.

        The shell's boosted navigation filters responses by
        ``#main-content``. A fragment response without its own ``hx-select``
        is filtered down to nothing, so the results region silently vanishes
        with no error anywhere.
        """
        form = _search_form(screen_markup(_search(signed_in_as(_vendor()), "")))

        assert 'hx-select="#my-sales-results"' in form
        assert 'hx-target="#my-sales-results"' in form

    def test_it_pushes_the_url(self) -> None:
        form = _search_form(
            screen_markup(_search(signed_in_as(_vendor()), "Esperanza"))
        )

        assert 'hx-push-url="true"' in form

    def test_the_swap_cannot_replace_the_input(self) -> None:
        """Focus survives because the swapped region excludes the input.

        The input sits outside ``#my-sales-results`` precisely so swapping
        that region cannot replace the element the Vendor is typing into.
        Nothing in the template restores focus afterwards; this is the whole
        mechanism.
        """
        body = screen_markup(_search(signed_in_as(_vendor()), "Esperanza"))
        results = _results_region(body)

        assert 'name="q"' not in results
        assert "<form" not in results
        assert "<input" not in results

    def test_the_active_filters_travel_with_the_search(self) -> None:
        """The Vendor does not re-apply the date filter on every keystroke."""
        form = _search_form(
            screen_markup(
                _search(
                    signed_in_as(_vendor()),
                    "Esperanza",
                    period="today",
                    status="active",
                )
            )
        )

        assert 'name="period"' in form
        assert 'name="status"' in form

    def test_the_results_region_is_announced(self) -> None:
        """A screen reader needs to hear that the result list changed."""
        body = screen_markup(_search(signed_in_as(_vendor()), ""))

        assert 'aria-live="polite"' in body

    def test_the_form_is_a_real_get_form(self) -> None:
        """Progressive enhancement: the search still works without HTMX."""
        form = _search_form(screen_markup(_search(signed_in_as(_vendor()), "")))

        assert 'method="get"' in form
        assert f'action="{reverse("sales:my_sales")}"' in form

    def test_the_chips_keep_the_term(self) -> None:
        """Filtering by date must not throw the search away."""
        vendor = _vendor()
        _sale(vendor, _client("Tienda La Esperanza"))
        body = screen_markup(_search(signed_in_as(vendor), "Esperanza"))
        carried = [href for href in body.split('href="') if "q=Esperanza" in href]

        assert carried
        assert any("period=" in href for href in carried)
        assert any("status=" in href for href in carried)

    def test_no_period_total_is_rendered(self) -> None:
        """Search narrows a list; it does not turn the screen into a report."""
        vendor = _vendor()
        _sale(vendor, _client("Tienda La Esperanza"))

        body = screen_markup(_search(signed_in_as(vendor), "Esperanza"))

        assert "vendido" not in body.lower()
