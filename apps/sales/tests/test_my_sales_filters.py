"""Date and status filters on ``/mis-ventas/``.

``VendorMySalesListView`` used to render every sale the Vendor ever made, in
one undifferentiated list. That is the wrong shape for the field: a Vendor
asking "what did I sell today?" scrolls past everything else, and a Vendor
with two years of history pays for all of it on every page load.

This module pins the query foundation the search (02) and the pagination (03)
build on:

* a canonical frozen state parsed from the query string, so a fresh GET with
  the same URL restores exactly the same list;
* two rows of GET chips - period (Hoy / Esta semana / Este mes / Todas / Otra
  fecha) and status (Todas / Activas / Modificadas / Canceladas) - that
  combine instead of overwriting each other;
* ``America/Bogota`` inclusive/exclusive day boundaries, reusing the shared
  ``core.local_day.local_day_window`` rather than a second timezone
  abstraction;
* two visually distinct empty states, because "you have never sold anything"
  and "nothing matches what you just asked for" are different situations and
  only one of them wants a call to action.

Dates are built from ``timezone.localtime().date()`` plus a ``timedelta``
offset, never from ``day - 1``: a naive day-number shift fails on the 1st of
a month and silently drifts across month boundaries.

Deliberately absent: any period total ("Hoy has vendido $X"). This screen
queries and operates; ``reports`` owns aggregation.
"""

from __future__ import annotations

import datetime
import html
import re
from typing import cast

import pytest
from django.contrib.auth.models import Permission
from django.test import Client as HttpClient
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import User
from apps.accounts.tests.factories import UserFactory, VendorFactory
from apps.customers.models import Client
from apps.customers.tests.factories import ClientFactory
from apps.pricing.models import PriceList
from apps.pricing.services import add_pricelist_item
from apps.products.tests.factories import ProductFactory
from apps.sales.models import Sale
from apps.sales.services import register_sale
from tests.sessions import screen_markup, signed_in_as

pytestmark = pytest.mark.django_db

VENDOR_EMAIL = "vendor-filters@example.com"


def _vendor() -> User:
    """Return a Vendor holding the base catalog set."""
    vendor = cast(User, VendorFactory(email=VENDOR_EMAIL))
    vendor.user_permissions.add(
        *Permission.objects.filter(codename__in=["sales.create", "sales.view_own"])
    )
    return vendor


def _client(business_name: str = "Tienda Don Jorge") -> Client:
    """Return an active Client on the default PriceList."""
    price_list = PriceList.objects.get(is_active=True, is_default=True)
    return cast(
        Client, ClientFactory(price_list=price_list, business_name=business_name)
    )


def _today() -> datetime.date:
    """Return today's date in the project's timezone."""
    return timezone.localtime().date()


def _days_ago(days: int) -> datetime.date:
    """Return the date ``days`` days before today, safely across months."""
    return _today() - datetime.timedelta(days=days)


def _this_monday() -> datetime.date:
    """Return the Monday of the current week."""
    today = _today()
    return today - datetime.timedelta(days=today.weekday())


def _sale_on(
    actor: User,
    day: datetime.date,
    hour: int = 12,
    minute: int = 0,
    *,
    client_obj: Client | None = None,
    status: str = Sale.Status.ACTIVE,
) -> Sale:
    """Register a Sale that happened on ``day`` at ``hour``:minute local time.

    ``created_at`` is stamped explicitly because the whole point of these
    tests is *when* a sale happened; a sale registered "now" cannot answer a
    question about last Tuesday. Stamping bypasses the service (which sets its
    own timestamp) through a queryset ``update``, so the write stays a single
    statement - the frozen snapshots, the items and the receipt are all
    already correct and none of them depend on the clock.
    """
    target_client = client_obj if client_obj is not None else _client()
    product = ProductFactory(name="Papas Limón")
    add_pricelist_item(target_client.price_list, product, 1500)
    sale = register_sale(
        actor=actor,
        client=target_client,
        items=[{"product": product, "quantity": 2}],
    )
    moment = timezone.make_aware(
        datetime.datetime(day.year, day.month, day.day, hour, minute)
    )
    Sale.objects.filter(pk=sale.pk).update(created_at=moment, status=status)
    return Sale.objects.get(pk=sale.pk)


def _list(client: HttpClient, **params: str):
    """GET ``/mis-ventas/`` with ``params``."""
    return client.get(reverse("sales:my_sales"), params)


def _visible(body: str, sale: Sale) -> bool:
    """Return whether ``sale`` is linked from the rendered list."""
    return f"/{sale.pk}/" in body


def _shown_sales(body: str) -> set[str]:
    """Return the UUIDs linked from the rendered list."""
    return set(re.findall(r"/([0-9a-f-]{36})/", body))


def _hrefs(body: str) -> list[str]:
    """Return every ``href`` on the screen, unescaped."""
    return [html.unescape(href) for href in re.findall(r'href="([^"]*)"', body)]


def _chip_hrefs(body: str, label: str) -> list[str]:
    """Return the ``href`` of the chip carrying ``label``.

    The status chips are labelled with the *singular* ``Sale.Status`` labels
    ("Cancelada"), because the chip says the same thing as the badge on the
    row below it; tests therefore address them by the constant, never by a
    plural typed from memory.
    """
    pattern = rf'href="([^"]*)"[^>]*>\s*{label}\s*</a>'
    return [html.unescape(href) for href in re.findall(pattern, body)]


def _other_date_input(body: str) -> str:
    """Return the raw tag of the "Otra fecha" date input."""
    match = re.search(r'<input\b[^>]*\bname="date"[^>]*>', body)
    assert match is not None, "the Otra fecha input is not rendered"
    return match.group(0)


class TestPeriodChips:
    """Each date chip narrows to the right set."""

    def test_today_keeps_only_todays_sales(self) -> None:
        vendor = _vendor()
        todays = _sale_on(vendor, _today(), 9)
        _sale_on(vendor, _days_ago(1), 9)

        body = screen_markup(_list(signed_in_as(vendor), period="today"))

        assert _shown_sales(body) == {str(todays.pk)}

    def test_week_runs_monday_to_sunday(self) -> None:
        """The field week starts on Monday, not on "seven days ago".

        A Sunday 23:00 sale is inside the week; the following Monday is not.
        Both ends are checked because a "last 7 days" window happens to agree
        with Monday-to-Sunday on the middle of the week and only diverges at
        the edges.
        """
        vendor = _vendor()
        monday = _this_monday()
        sunday_late = _sale_on(vendor, monday + datetime.timedelta(days=6), 23)
        _sale_on(vendor, monday + datetime.timedelta(days=7), 9)

        body = screen_markup(_list(signed_in_as(vendor), period="week"))

        assert _shown_sales(body) == {str(sunday_late.pk)}

    def test_week_includes_monday_at_midnight(self) -> None:
        vendor = _vendor()
        monday = _this_monday()
        week_start = _sale_on(vendor, monday, 0, 0)

        body = screen_markup(_list(signed_in_as(vendor), period="week"))

        assert _visible(body, week_start)

    def test_week_excludes_the_day_before_monday(self) -> None:
        """Sunday 23:59 of the previous week is out of this week."""
        vendor = _vendor()
        monday = _this_monday()
        _sale_on(vendor, monday - datetime.timedelta(days=1), 23, 59)
        this_monday_sale = _sale_on(vendor, monday, 1)

        body = screen_markup(_list(signed_in_as(vendor), period="week"))

        assert _shown_sales(body) == {str(this_monday_sale.pk)}

    def test_month_keeps_only_this_calendar_month(self) -> None:
        vendor = _vendor()
        first_of_month = _today().replace(day=1)
        this_month = _sale_on(vendor, first_of_month)
        _sale_on(vendor, first_of_month - datetime.timedelta(days=1))

        body = screen_markup(_list(signed_in_as(vendor), period="month"))

        assert _shown_sales(body) == {str(this_month.pk)}

    def test_custom_date_narrows_to_that_day(self) -> None:
        """ "Otra fecha" pins an explicit calendar day."""
        vendor = _vendor()
        target = _days_ago(3)
        on_target = _sale_on(vendor, target, 10)
        _sale_on(vendor, target - datetime.timedelta(days=1), 10)

        body = screen_markup(
            _list(signed_in_as(vendor), date=target.isoformat(), period="all")
        )

        assert _shown_sales(body) == {str(on_target.pk)}

    def test_custom_date_wins_over_a_relative_period(self) -> None:
        """A date and a period are two ways of answering "when".

        Sending both is the ambiguous case; the explicit date is the more
        specific answer, so it is the one that narrows the list.
        """
        vendor = _vendor()
        target = _days_ago(40)
        on_target = _sale_on(vendor, target)
        todays = _sale_on(vendor, _today())

        body = screen_markup(
            _list(signed_in_as(vendor), date=target.isoformat(), period="today")
        )

        assert _shown_sales(body) == {str(on_target.pk)}
        assert not _visible(body, todays)

    def test_today_boundary_keeps_235959_and_drops_the_next_day(self) -> None:
        """The day boundary is inclusive/exclusive in ``America/Bogota``.

        Pinned at both ends of the day because a naive ``__date`` lookup or a
        UTC-based bound would leak the 23:59 sale into tomorrow (or lose it
        from today) without any visible error on a normal working day.
        """
        vendor = _vendor()
        last_minute = _sale_on(vendor, _today(), 23, 59)
        _sale_on(vendor, _today() + datetime.timedelta(days=1), 0, 0)

        body = screen_markup(_list(signed_in_as(vendor), period="today"))

        assert _shown_sales(body) == {str(last_minute.pk)}

    def test_midnight_lands_in_the_day_it_happened(self) -> None:
        """00:00 belongs to today, not to yesterday."""
        vendor = _vendor()
        midnight = _sale_on(vendor, _today(), 0, 0)

        body = screen_markup(_list(signed_in_as(vendor), period="today"))

        assert _visible(body, midnight)

    def test_all_is_every_sale_still_passing_other_filters(self) -> None:
        """ "Todas" removes the time axis; it is not a separate query."""
        vendor = _vendor()
        ancient = _sale_on(vendor, _days_ago(400))
        recent = _sale_on(vendor, _days_ago(3))
        cancelled = _sale_on(vendor, _days_ago(3), status=Sale.Status.CANCELLED)

        body = screen_markup(_list(signed_in_as(vendor), period="all", status="active"))

        assert _shown_sales(body) == {str(ancient.pk), str(recent.pk)}
        assert not _visible(body, cancelled)


class TestUnknownParameters:
    """A value outside the vocabulary falls back; it never errors."""

    def test_unknown_period_falls_back_to_no_period_filter(self) -> None:
        vendor = _vendor()
        ancient = _sale_on(vendor, _days_ago(400))

        body = screen_markup(_list(signed_in_as(vendor), period="century"))

        assert _shown_sales(body) == {str(ancient.pk)}

    def test_unknown_status_falls_back_to_no_status_filter(self) -> None:
        vendor = _vendor()
        today_sale = _sale_on(vendor, _today())
        cancelled = _sale_on(vendor, _today(), status=Sale.Status.CANCELLED)

        body = screen_markup(_list(signed_in_as(vendor), status="refunded"))

        assert _shown_sales(body) == {str(today_sale.pk), str(cancelled.pk)}

    def test_unparseable_date_falls_back_rather_than_400(self) -> None:
        vendor = _vendor()
        today_sale = _sale_on(vendor, _today())

        response = _list(signed_in_as(vendor), date="not-a-date")

        assert response.status_code == 200
        assert _visible(screen_markup(response), today_sale)

    def test_non_numeric_page_falls_back_to_the_first(self) -> None:
        vendor = _vendor()
        sale = _sale_on(vendor, _today())

        response = _list(signed_in_as(vendor), page="not-a-page")

        assert response.status_code == 200
        assert _visible(screen_markup(response), sale)


class TestStatusChips:
    """Status chips use ``Sale.Status`` values and combine with period."""

    def test_active_chip_keeps_only_active_sales(self) -> None:
        vendor = _vendor()
        active = _sale_on(vendor, _today())
        modified = _sale_on(vendor, _today(), status=Sale.Status.MODIFIED)
        cancelled = _sale_on(vendor, _today(), status=Sale.Status.CANCELLED)

        body = screen_markup(_list(signed_in_as(vendor), status="active"))

        assert _shown_sales(body) == {str(active.pk)}
        assert not _visible(body, modified)
        assert not _visible(body, cancelled)

    def test_modified_chip_keeps_only_modified_sales(self) -> None:
        vendor = _vendor()
        _sale_on(vendor, _today())
        modified = _sale_on(vendor, _today(), status=Sale.Status.MODIFIED)

        body = screen_markup(_list(signed_in_as(vendor), status="modified"))

        assert _shown_sales(body) == {str(modified.pk)}

    def test_cancelled_chip_keeps_only_cancelled_sales(self) -> None:
        vendor = _vendor()
        _sale_on(vendor, _today())
        cancelled = _sale_on(vendor, _today(), status=Sale.Status.CANCELLED)

        body = screen_markup(_list(signed_in_as(vendor), status="cancelled"))

        assert _shown_sales(body) == {str(cancelled.pk)}

    def test_chips_combine_on_both_axes(self) -> None:
        """ "Hoy + Activas" narrows by both, not just the last one applied."""
        vendor = _vendor()
        active_today = _sale_on(vendor, _today())
        _sale_on(vendor, _today(), status=Sale.Status.CANCELLED)
        _sale_on(vendor, _days_ago(30))

        body = screen_markup(
            _list(signed_in_as(vendor), period="today", status="active")
        )

        assert _shown_sales(body) == {str(active_today.pk)}

    def test_status_chip_uses_sale_status_values(self) -> None:
        """The chips speak ``Sale.Status`` values, not their labels."""
        vendor = _vendor()
        body = screen_markup(_list(signed_in_as(vendor)))

        assert "status=active" in body
        assert "status=modified" in body
        assert "status=cancelled" in body


class TestChipMarkup:
    """The chips are GET links that preserve the rest of the state."""

    def test_date_chips_preserve_the_status(self) -> None:
        body = screen_markup(_list(signed_in_as(_vendor()), status="cancelled"))

        hrefs = _chip_hrefs(body, "Hoy")

        assert hrefs
        assert all("status=cancelled" in href for href in hrefs)

    def test_date_chips_preserve_the_search(self) -> None:
        vendor = _vendor()
        _sale_on(vendor, _today(), client_obj=_client("Tienda La Esperanza"))
        body = screen_markup(_list(signed_in_as(vendor), q="esperanza"))

        hrefs = _chip_hrefs(body, "Hoy")

        assert hrefs
        assert all("q=esperanza" in href for href in hrefs)

    def test_status_chips_preserve_the_period(self) -> None:
        body = screen_markup(_list(signed_in_as(_vendor()), period="today"))

        hrefs = _chip_hrefs(body, Sale.Status.CANCELLED.label)

        assert hrefs
        assert all("period=today" in href for href in hrefs)

    def test_status_chips_preserve_the_search(self) -> None:
        vendor = _vendor()
        _sale_on(vendor, _today(), client_obj=_client("Tienda La Esperanza"))
        body = screen_markup(_list(signed_in_as(vendor), q="esperanza"))

        hrefs = _chip_hrefs(body, Sale.Status.CANCELLED.label)

        assert hrefs
        assert all("q=esperanza" in href for href in hrefs)

    def test_chips_are_links_not_a_javascript_only_control(self) -> None:
        """Full-page GET navigation, reusing the shell's boosted swap.

        The chips change the URL, so they belong to the shell's navigation.
        Giving them their own HTMX swap would need an explicit ``hx-select``
        (see ticket 02) for what is really a page navigation.
        """
        body = screen_markup(_list(signed_in_as(_vendor()), period="today"))

        assert f'href="{reverse("sales:my_sales")}?period=' in body

    def test_active_chip_is_visually_distinct(self) -> None:
        """The active chip is marked as the current one, for CSS and AT."""
        body = screen_markup(_list(signed_in_as(_vendor()), period="today"))

        assert 'aria-current="true"' in body
        assert "period=week" in body

    def test_exactly_one_chip_is_current(self) -> None:
        body = screen_markup(
            _list(signed_in_as(_vendor()), period="today", status="cancelled")
        )

        assert body.count('aria-current="true"') == 2

    def test_there_is_always_a_way_back_to_all(self) -> None:
        client = signed_in_as(_vendor())
        today_body = screen_markup(_list(client, period="today"))
        status_body = screen_markup(_list(client, status="cancelled"))

        assert "period=all" in today_body
        assert "status=" in status_body

    def test_custom_date_input_is_native_and_clears_the_period(self) -> None:
        """No JavaScript calendar: a native ``input type="date"``.

        The input lives in a GET form that submits ``date`` without
        ``period``, so choosing a day replaces the relative period rather than
        fighting it - though the view still resolves an explicit date first,
        so a hand-edited URL carrying both cannot be ambiguous either.
        """
        body = screen_markup(_list(signed_in_as(_vendor()), period="today"))

        assert 'type="date"' in body
        assert 'name="date"' in body
        form = body[body.index("<form") : body.index("</form>")]
        assert 'name="period"' not in form

    def test_the_selected_date_is_shown_back(self) -> None:
        target = _days_ago(2)
        body = screen_markup(_list(signed_in_as(_vendor()), date=target.isoformat()))

        assert f'value="{target.isoformat()}"' in body

    def test_the_other_date_control_is_visibly_labelled(self) -> None:
        """A bare date box next to the chips is unexplained.

        The label has to be visible text, not only an ``aria-label``: a sighted
        Vendor would otherwise see an anonymous calendar control where the
        ticket calls for a named "Otra fecha" affordance.
        """
        body = screen_markup(_list(signed_in_as(_vendor())))

        assert "Otra fecha" in body

    def test_the_date_input_label_points_at_the_input(self) -> None:
        """The label is bound to the control, not just placed beside it."""
        body = screen_markup(_list(signed_in_as(_vendor())))

        for attribute in ('for="sales-other-date"', 'id="sales-other-date"'):
            assert attribute in body

    def test_no_period_total_is_rendered(self) -> None:
        """This screen queries; ``reports`` owns aggregation.

        Pinned because "Hoy: $180.000" is the kind of addition that looks
        free and turns a list into a half-built dashboard.
        """
        vendor = _vendor()
        _sale_on(vendor, _today())

        body = screen_markup(_list(signed_in_as(vendor), period="today"))

        assert "vendido" not in body.lower()


class TestDatePickerBounds:
    """The "Otra fecha" picker cannot offer a day that has not happened.

    A native date input carries its ceiling in ``max``: the browser greys out
    later days and stops month navigation once the whole next month is past
    the bound, so no JavaScript calendar needs configuring. The bound is the
    business day (``timezone.localdate``), never the host clock, matching the
    Administrator list and the export dialog.
    """

    def test_other_date_picker_stops_at_today(self) -> None:
        body = screen_markup(_list(signed_in_as(_vendor())))

        assert f'max="{_today().isoformat()}"' in _other_date_input(body)

    def test_other_date_picker_still_allows_the_whole_past(self) -> None:
        """Only the future is capped: looking up an older day is the point."""
        body = screen_markup(_list(signed_in_as(_vendor())))

        assert not re.search(r'(?<![:\w-])min="', _other_date_input(body))


class TestEmptyStates:
    """Two different empties for two different situations."""

    def test_no_sales_at_all_offers_to_register_one(self) -> None:
        body = screen_markup(_list(signed_in_as(_vendor())))

        assert "Aún no has registrado ventas." in body
        assert "Registrar una venta" in body

    def test_no_sales_at_all_does_not_suggest_clearing_filters(self) -> None:
        """There are no filters to clear yet - the CTA is to sell."""
        body = screen_markup(_list(signed_in_as(_vendor())))

        assert "No tienes ventas" not in body

    def test_filters_that_match_nothing_name_the_period(self) -> None:
        vendor = _vendor()
        _sale_on(vendor, _days_ago(400))

        body = screen_markup(_list(signed_in_as(vendor), period="today"))

        assert "No tienes ventas registradas hoy." in body
        assert "Aún no has registrado ventas." not in body

    def test_the_empty_message_names_the_week(self) -> None:
        vendor = _vendor()
        _sale_on(vendor, _days_ago(400))

        body = screen_markup(_list(signed_in_as(vendor), period="week"))

        assert "esta semana" in body

    def test_the_empty_message_names_the_month(self) -> None:
        vendor = _vendor()
        _sale_on(vendor, _days_ago(400))

        body = screen_markup(_list(signed_in_as(vendor), period="month"))

        assert "este mes" in body

    def test_search_with_no_match_is_distinguishable(self) -> None:
        vendor = _vendor()
        _sale_on(vendor, _today())

        body = screen_markup(_list(signed_in_as(vendor), q="cliente-inexistente"))

        assert "No tienes ventas que coincidan con estos filtros." in body
        assert "Aún no has registrado ventas." not in body

    def test_empty_state_offers_a_way_back(self) -> None:
        vendor = _vendor()
        _sale_on(vendor, _days_ago(400))
        client = signed_in_as(vendor)

        body = screen_markup(_list(client, period="today"))

        assert "Ver todas" in body

    def test_create_cta_needs_sales_create(self) -> None:
        """A Vendor who may not register sales is not offered the link."""
        vendor = cast(User, UserFactory(email="view-only@example.com"))
        vendor.user_permissions.add(
            *Permission.objects.filter(codename="sales.view_own")
        )

        body = screen_markup(_list(signed_in_as(vendor)))

        assert "Registrar una venta" not in body

    def test_create_cta_points_at_sales_create(self) -> None:
        body = screen_markup(_list(signed_in_as(_vendor())))

        assert f'href="{reverse("sales:create")}"' in body


class TestQueryStringRoundTrip:
    """A fresh GET with the same URL restores exactly the same list."""

    def test_same_url_restores_the_same_list(self) -> None:
        vendor = _vendor()
        wanted = _sale_on(vendor, _today())
        _sale_on(vendor, _today(), status=Sale.Status.CANCELLED)
        client = signed_in_as(vendor)

        first = screen_markup(_list(client, period="today", status="active"))
        second = screen_markup(_list(client, period="today", status="active"))

        assert first == second
        assert _shown_sales(first) == {str(wanted.pk)}

    def test_filter_change_resets_the_page(self) -> None:
        """Changing a filter returns to page 1 instead of staying on page 5.

        The chip's own href is the assertion: it is what the Vendor clicks,
        so it must already carry the reset.
        """
        client = signed_in_as(_vendor())
        body = screen_markup(_list(client, page="5"))

        hrefs = [
            href for href in _hrefs(body) if "period=" in href or "status=" in href
        ]

        assert hrefs
        assert all("page=" not in href for href in hrefs)

    def test_explicit_page_survives_a_reload(self) -> None:
        """Pagination is the one parameter that is not reset by a reload."""
        vendor = _vendor()
        for day in range(25):
            _sale_on(vendor, _days_ago(day))

        body = screen_markup(_list(signed_in_as(vendor), page="2"))

        assert 'aria-label="Paginación"' in body

    def test_whitespace_only_query_is_not_a_search(self) -> None:
        vendor = _vendor()
        sale = _sale_on(vendor, _today())

        body = screen_markup(_list(signed_in_as(vendor), q="   "))

        assert _visible(body, sale)


class TestListOrdering:
    """Most recent first, with a stable tie-breaker."""

    def test_newest_sale_is_first(self) -> None:
        vendor = _vendor()
        older = _sale_on(vendor, _today(), 8)
        newer = _sale_on(vendor, _today(), 18)

        body = screen_markup(_list(signed_in_as(vendor), period="today"))

        assert body.index(str(newer.pk)) < body.index(str(older.pk))

    def test_same_minute_orders_deterministically(self) -> None:
        """Two sales in the same instant still have a fixed order.

        ``created_at`` alone is not a total order, so a tie would make "the
        first sale" differ between two loads of the same URL - and anything
        paginated on top of it would repeat or skip rows.
        """
        vendor = _vendor()
        today = _today()
        first = _sale_on(vendor, today, 10)
        second = _sale_on(vendor, today, 10)
        client = signed_in_as(vendor)

        bodies = {screen_markup(_list(client, period="today")) for _ in range(3)}

        assert len(bodies) == 1
        assert _shown_sales(next(iter(bodies))) == {str(first.pk), str(second.pk)}

    def test_the_list_is_scoped_to_the_vendor(self) -> None:
        """Filters never widen the set beyond the Vendor's own sales."""
        vendor = _vendor()
        other = cast(User, VendorFactory(email="someone-else@example.com"))
        mine = _sale_on(vendor, _today())
        theirs = _sale_on(other, _today())

        body = screen_markup(_list(signed_in_as(vendor), period="today"))

        assert _visible(body, mine)
        assert not _visible(body, theirs)
