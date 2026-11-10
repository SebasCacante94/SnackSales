"""Tests for the Administrator price-list detail (pricing:detail, ticket 03).

Read-only detail screen for a single PriceList at ``/listas-de-precios/<uuid>/``,
gated by ``price_lists.view`` and rendered inside the Application Shell with
``active_nav = "pricing:admin_list"``. It is the reading surface where an
Administrator assesses a list: its identity (name, code, "Predeterminada" and
"Activa"/"Inactiva" badges, creation date), the active-quota occupancy, an
informative price summary, and the Clients currently assigned to it - which is
information only, because reassignment belongs to the Clients module alone.

Both active and inactive lists render 200 (deactivation is logical, BR-009, and
history must stay consultable); only an unknown UUID 404s. Every entry is
authorized by its own codename: "Gestionar precios" and "Editar lista" by
``price_lists.update``, "Marcar como predeterminada" by
``price_lists.set_default``, the state toggle by ``price_lists.deactivate``.

These tests assert over the HTTP seam, i.e. what the browser receives. The state
and promotion triggers point at the endpoints of ticket 06, whose own behavior
is covered in ``test_status_toggle_views.py`` and ``test_set_default_views.py``,
and no JavaScript is executed here: what matters is that the ``data-confirm-*``
contract reaches the browser, and that no entry is ever offered without the
dialog it opens.

The test database always contains the one active default list seeded by data
migration ``0005``, so the quota and default-badge tests remove it first.
``ClientFactory`` is imported from the customers app on purpose: the assigned
Clients are a real relation from another app, and factories live in the app
that owns the model (AGENTS.md section 11).
"""

import re
from typing import cast
from uuid import uuid4

import pytest
from django.test import Client as DjangoTestClient
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import User
from apps.accounts.tests.factories import AdminFactory
from apps.customers.models import Client
from apps.customers.tests.factories import ClientFactory
from apps.pricing.models import MAX_ACTIVE_PRICELISTS, PriceList
from apps.pricing.tests.factories import PriceListFactory, PriceListItemFactory
from apps.pricing.tests.http_auth import _admin_with, _login
from apps.pricing.views import (
    TOGGLE_DEACTIVATE,
    TOGGLE_SCOPE_DETAIL,
    VALID_TOGGLE_SCOPES,
)
from apps.products.tests.factories import ProductFactory
from tests.markup import confirm_trigger_count, page_body

pytestmark = pytest.mark.django_db

DETAIL_URL = "pricing:detail"

_ACTIVE_NAV_RE = re.compile(r'<main id="main-content"[^>]*\sdata-active-nav="([^"]*)"')

# The status area is the fragment ticket 06 swaps back for ``scope=detail``.
STATUS_AREA_ID = "price-list-status-area"


def _detail_url(price_list: PriceList) -> str:
    return reverse(DETAIL_URL, args=[price_list.pk])


def _detail(*codenames: str, price_list: PriceList | None = None) -> str:
    """Return the detail page HTML for a list, as ``codenames`` holder sees it.

    The common shape of these tests is "an Administrator holding exactly this
    permission set opens the detail of this list"; building the URL, the actor
    and the request in one line keeps each test about its own assertion.
    """
    target = price_list or PriceListFactory()
    return _login(_admin_with(*codenames)).get(_detail_url(target)).content.decode()


def _text(markup: str) -> str:
    """Collapse whitespace runs to single spaces.

    The templates wrap long attributes across lines (following the
    Customers/Products style), so a label is never adjacent to its tag in the
    raw markup. Whitespace is normalized instead of deleted: the space inside
    ``Gestionar precios`` is part of the label and must survive.
    """
    return re.sub(r"\s+", " ", markup)


def _links_to(markup: str, label: str, url: str) -> bool:
    """True when one anchor carries both ``url`` and ``label`` as its text.

    Proving the pair belongs to the *same* element is what makes this an
    assertion about an entry: a label rendered somewhere and a URL rendered
    somewhere else would both pass a pair of independent substring checks.
    """
    return (
        re.search(
            rf'<a\b[^>]*href="{re.escape(url)}"[^>]*>\s*'
            rf"{re.escape(label)}\s*</a>",
            markup,
            re.DOTALL,
        )
        is not None
    )


def _button_labelled(markup: str, label: str) -> bool:
    """True when a button's text is exactly ``label``."""
    return (
        re.search(
            rf"<button\b[^>]*>\s*{re.escape(label)}\s*</button>",
            markup,
            re.DOTALL,
        )
        is not None
    )


def _trigger_count(markup: str) -> int:
    """How many confirmation triggers this screen itself renders.

    Delegated to the shared helper so the sidebar's logout trigger, which
    lives in the shell outside ``#main-content``, is not counted here.
    """
    return confirm_trigger_count(markup)


def _trigger(markup: str, title: str) -> str:
    """Return the opening tag of the trigger whose dialog ``title`` is ``title``.

    Scoping to the trigger is what lets the contract be asserted per trigger:
    ``data-confirm-field-`` is also the prefix the shared dialog's own script
    reads, so a page-wide absence check would fail on the dialog itself.
    """
    index = markup.index(f'data-confirm-title="{title}"')
    start = markup.rindex("<", 0, index)
    return markup[start : markup.index(">", index) + 1]


def _status_area(content: str) -> str:
    """Return the rendered status area, isolated from the rest of the page.

    The state badge, the state entry, the blocking reasons and the status flash
    all live in that one fragment, which is exactly what ticket 06 re-renders,
    so they must be asserted per fragment and never on the whole page.

    The end of the fragment is found by balancing ``<div>`` nesting rather than
    by cutting at the first ``</div>``: a fragment that grew a nested element
    would otherwise be silently truncated, and every per-fragment assertion over
    it would quietly stop testing anything.
    """
    start = content.index(f'<div id="{STATUS_AREA_ID}"')
    depth = 0
    for match in re.finditer(r"<div\b|</div>", content[start:]):
        depth += 1 if match.group() != "</div>" else -1
        if depth == 0:
            return content[start : start + match.end()]
    raise AssertionError(f"Unbalanced markup for the {STATUS_AREA_ID} fragment")


def _dd_value(content: str, label: str) -> str:
    """Return the rendered value of the detail row labelled ``label``."""
    match = re.search(
        rf'{re.escape(label)}</dt>\s*<dd class="col-span-2 text-sm text-gray-900">'
        r"(.*?)</dd>",
        content,
        re.DOTALL,
    )
    assert match is not None, f"Detail row for label {label!r} not found"
    return match.group(1)


def _without_seeded_default() -> None:
    """Drop the default list seeded by data migration ``0005``.

    The seed makes every test database start with one active default list, so
    any assertion about quota occupancy needs to account for it, and the
    default-badge tests need the room to create their own default list (at most
    one may exist). Deleting it is safe here: these tests exercise no service
    and assert nothing about the default-list invariant, which the domain (and
    ``0005``) guarantees elsewhere.
    """
    PriceList.objects.filter(is_default=True).delete()


def _list_with_items(price_list: PriceList, count: int) -> PriceList:
    """Attach ``count`` priced products to ``price_list`` and return it."""
    for _ in range(count):
        PriceListItemFactory(price_list=price_list)
    return price_list


def _with_clients(price_list: PriceList, count: int) -> list[Client]:
    """Assign ``count`` Clients to ``price_list`` and return them."""
    return [
        ClientFactory(price_list=price_list, business_name=f"Tienda {index}")
        for index in range(count)
    ]


def _attribute(markup: str, attribute: str) -> str | None:
    """Return the value of ``attribute`` in ``markup``, or ``None`` when absent."""
    prefix = f'{attribute}="'
    start = markup.find(prefix)
    if start == -1:
        return None
    start += len(prefix)
    return markup[start : markup.index('"', start)]


class TestDetailPlacement:
    """The screen lives in the shell, on the module's own sidebar item."""

    def test_view_holder_reaches_the_detail_inside_the_shell(self) -> None:
        response = _login(_admin_with("price_lists.view")).get(
            _detail_url(PriceListFactory(name="Lista Mayorista"))
        )

        assert response.status_code == 200
        content = response.content.decode()
        assert 'class="shell-sidebar' in content
        assert 'class="shell-header' in content
        assert content.count("<main") == 1

    def test_page_declares_active_nav_and_page_title(self) -> None:
        content = _detail("price_lists.view")

        assert _ACTIVE_NAV_RE.search(content) is not None
        assert 'data-active-nav="pricing:admin_list"' in content
        assert 'data-page-title="Detalle de lista de precios"' in content

    def test_sidebar_item_for_the_module_is_highlighted(
        self, administrador: User
    ) -> None:
        content = (
            _login(administrador).get(_detail_url(PriceListFactory())).content.decode()
        )

        assert 'data-nav-name="pricing:admin_list"' in content
        assert 'data-active-nav="pricing:admin_list"' in content

    def test_back_link_returns_to_the_module_list(self) -> None:
        content = _detail("price_lists.view")

        assert f'href="{reverse("pricing:admin_list")}"' in content
        assert "Volver a Gestión de listas de precios" in content

    def test_missing_price_lists_view_is_forbidden(self) -> None:
        response = _login(_admin_with("price_lists.create")).get(
            _detail_url(PriceListFactory())
        )

        assert response.status_code == 403

    def test_user_without_any_catalog_permission_is_forbidden(self) -> None:
        response = _login(_admin_with()).get(_detail_url(PriceListFactory()))

        assert response.status_code == 403

    def test_anonymous_redirects_to_login(self) -> None:
        response = DjangoTestClient().get(_detail_url(PriceListFactory()))

        assert response.status_code == 302
        assert "login" in response["Location"]

    def test_superuser_is_denied_the_business_detail(self) -> None:
        """The technical superuser never reaches a business screen (ADR 0014)."""
        response = _login(cast(User, AdminFactory())).get(
            _detail_url(PriceListFactory())
        )

        assert response.status_code == 302
        assert response["Location"] == reverse("admin:index")


class TestDetailResolution:
    """Object resolution: active/inactive 200, missing 404."""

    def test_active_list_returns_200(self) -> None:
        response = _login(_admin_with("price_lists.view")).get(
            _detail_url(PriceListFactory(is_active=True))
        )

        assert response.status_code == 200

    def test_inactive_list_returns_200(self) -> None:
        """A deactivated list stays consultable: deactivation is logical (BR-009)."""
        response = _login(_admin_with("price_lists.view")).get(
            _detail_url(PriceListFactory(is_active=False))
        )

        assert response.status_code == 200

    def test_nonexistent_uuid_returns_404(self) -> None:
        response = _login(_admin_with("price_lists.view")).get(
            reverse(DETAIL_URL, args=[uuid4()])
        )

        assert response.status_code == 404

    def test_unknown_uuid_is_404_even_for_a_permitted_administrator(self) -> None:
        response = _login(
            _admin_with("price_lists.view", "price_lists.deactivate")
        ).get(reverse(DETAIL_URL, args=[uuid4()]))

        assert response.status_code == 404


class TestGeneralInformation:
    """Name, code, badges and creation date: the stable reading surface."""

    def test_name_is_rendered(self) -> None:
        content = _detail(
            "price_lists.view",
            price_list=PriceListFactory(name="Lista Mayorista Papel"),
        )

        assert "Lista Mayorista Papel" in content
        assert _dd_value(content, "Nombre") == "Lista Mayorista Papel"

    def test_code_is_rendered(self) -> None:
        content = _detail(
            "price_lists.view", price_list=PriceListFactory(code="MAY-01")
        )

        assert _dd_value(content, "Código") == "MAY-01"

    def test_empty_code_states_it_is_undefined(self) -> None:
        content = _detail("price_lists.view", price_list=PriceListFactory(code=""))

        assert _dd_value(content, "Código") == "—"
        assert ">None<" not in content

    def test_creation_date_is_readable(self) -> None:
        price_list = PriceListFactory()

        content = _detail("price_lists.view", price_list=price_list)

        localized = timezone.localtime(price_list.created_at)
        assert f"Creado el {localized.strftime('%d/%m/%Y')}" in content

    def test_default_list_shows_the_default_badge(self) -> None:
        _without_seeded_default()

        content = _detail(
            "price_lists.view", price_list=PriceListFactory(is_default=True)
        )

        assert "Predeterminada" in content

    def test_non_default_list_shows_no_default_badge(self) -> None:
        content = _detail("price_lists.view", price_list=PriceListFactory())

        assert "Predeterminada" not in content

    def test_state_badge_is_visible_text_for_an_active_list(self) -> None:
        content = _detail(
            "price_lists.view", price_list=PriceListFactory(is_active=True)
        )

        assert ">Activa<" in _text(_status_area(content))
        assert "Inactiva" not in _status_area(content)

    def test_state_badge_is_visible_text_for_an_inactive_list(self) -> None:
        content = _detail(
            "price_lists.view", price_list=PriceListFactory(is_active=False)
        )

        assert ">Inactiva<" in _text(_status_area(content))
        assert ">Activa<" not in _text(_status_area(content))

    def test_no_price_is_ever_rendered_on_the_detail(self) -> None:
        """The summary counts prices; it never renders one.

        A rendered price would read as a commitment, and a per-Product price
        here is exactly the view the price grid owns. The count is what the
        screen owes the Administrator, so it must still be there.
        """
        item = PriceListItemFactory(price=4321)

        content = _detail("price_lists.view", price_list=item.price_list)
        # Scoped to the screen itself: the shell legitimately contains "$"
        # inside the dialog's Alpine code, so a whole-page scan would no
        # longer say anything about prices.
        screen = page_body(content)

        assert "1 producto con precio" in screen
        assert "4321" not in screen
        # Neither a peso amount nor any thousands separator: the value must not
        # reach the page in any formatting, not just as its bare digits.
        assert "4.321" not in screen
        assert "$" not in screen


class TestQuotaIndicator:
    """Occupancy is a domain fact, legible wherever a list is assessed."""

    def test_indicator_reports_active_count_against_the_domain_ceiling(self) -> None:
        viewed = PriceListFactory(name="Vista")
        for index in range(2):
            PriceListFactory(name=f"Ocupada {index}")
        PriceListFactory(name="Libre", is_active=False)
        _without_seeded_default()

        content = _detail("price_lists.view", price_list=viewed)

        assert f"3 de {MAX_ACTIVE_PRICELISTS} listas activas" in content

    def test_indicator_reports_a_full_quota(self) -> None:
        _without_seeded_default()
        viewed = PriceListFactory(name="Vista")
        for index in range(MAX_ACTIVE_PRICELISTS - 1):
            PriceListFactory(name=f"Activa {index}")

        content = _detail("price_lists.view", price_list=viewed)

        assert (
            f"{MAX_ACTIVE_PRICELISTS} de {MAX_ACTIVE_PRICELISTS} listas activas"
            in content
        )

    def test_indicator_counts_the_viewed_list_itself(self) -> None:
        _without_seeded_default()
        price_list = PriceListFactory(name="Vista")

        content = _detail("price_lists.view", price_list=price_list)

        assert f"1 de {MAX_ACTIVE_PRICELISTS} listas activas" in content

    def test_indicator_does_not_depend_on_the_viewer(self) -> None:
        """Occupancy is a domain fact, not a property of who is looking."""
        _without_seeded_default()
        price_list = PriceListFactory(name="Compartida")

        reader = _detail("price_lists.view", price_list=price_list)
        toggler = _detail(
            "price_lists.view", "price_lists.deactivate", price_list=price_list
        )

        assert f"1 de {MAX_ACTIVE_PRICELISTS} listas activas" in reader
        assert f"1 de {MAX_ACTIVE_PRICELISTS} listas activas" in toggler


class TestPriceSummary:
    """An informative summary of the list's price coverage, not an editor."""

    def test_item_count_of_an_empty_list(self) -> None:
        content = _detail(
            "price_lists.view", price_list=PriceListFactory(name="Sin precios")
        )

        assert "0 productos con precio" in content

    def test_item_count_is_reported(self) -> None:
        price_list = _list_with_items(PriceListFactory(name="Con precios"), 3)

        content = _detail("price_lists.view", price_list=price_list)

        assert "3 productos con precio" in content

    def test_single_priced_product_uses_the_singular(self) -> None:
        price_list = _list_with_items(PriceListFactory(), 1)

        content = _detail("price_lists.view", price_list=price_list)

        assert "1 producto con precio" in content
        assert "1 productos con precio" not in content

    def test_coverage_is_reported_against_the_active_catalog(self) -> None:
        price_list = _list_with_items(PriceListFactory(), 2)
        ProductFactory(is_active=True)
        ProductFactory(is_active=False)
        _without_seeded_default()

        content = _detail("price_lists.view", price_list=price_list)

        # Three active products in the catalog; two of them priced in this list.
        assert (
            "2 de 3 productos activos tienen precio definido en esta lista" in content
        )

    def test_coverage_excludes_inactive_products_from_both_sides(self) -> None:
        """An inactive Product is neither part of the catalog nor its coverage.

        The counts are local to this list and to the active catalog, never a
        per-Product resolution - that is ``resolve_price``'s territory.
        """
        price_list = PriceListFactory()
        PriceListItemFactory(
            price_list=price_list, product=ProductFactory(is_active=False)
        )
        ProductFactory(is_active=True)

        content = _detail("price_lists.view", price_list=price_list)

        assert "0 de 1 producto activo tiene precio definido en esta lista" in content
        # The price still exists in the list; it just does not count as coverage.
        assert "1 producto con precio" in content

    def test_summary_links_to_the_price_grid(self) -> None:
        price_list = _list_with_items(PriceListFactory(), 1)
        url = reverse("pricing:manage_items", args=[price_list.pk])

        content = _detail(
            "price_lists.view", "price_lists.update", price_list=price_list
        )

        assert _links_to(content, "Gestionar precios", url)


class TestAssignedClients:
    """Read-only information: reassignment belongs to the Clients module."""

    def test_assigned_clients_are_listed_with_a_link_to_their_detail(self) -> None:
        price_list = PriceListFactory(name="Lista Compartida")
        clients = _with_clients(price_list, 2)

        content = _detail("price_lists.view", price_list=price_list)

        assert "Clientes con esta lista" in content
        for client in clients:
            assert f'href="{reverse("customers:detail", args=[client.pk])}"' in content
            assert client.display_name in content

    def test_clients_are_listed_in_a_deterministic_order(self) -> None:
        price_list = PriceListFactory()
        zeta = ClientFactory(price_list=price_list, business_name="Zeta Tienda")
        alfa = ClientFactory(price_list=price_list, business_name="Alfa Tienda")

        content = _detail("price_lists.view", price_list=price_list)

        assert content.index(alfa.display_name) < content.index(zeta.display_name)

    def test_list_without_clients_states_it_plainly(self) -> None:
        content = _detail(
            "price_lists.view", price_list=PriceListFactory(name="Lista Libre")
        )

        assert "Sin clientes asignados" in content

    def test_section_never_offers_a_reassignment_entry(self) -> None:
        price_list = PriceListFactory()
        _with_clients(price_list, 1)

        content = _detail(
            "price_lists.view", "price_lists.update", price_list=price_list
        )

        assert "Reasignar" not in content
        assert "Asignar lista" not in content
        # The one place that changes a Client's list is its own screen.
        assert reverse(
            "customers:update", args=[price_list.clients.first().pk]
        ) not in (content)


class TestEntriesByPermission:
    """Every entry is authorized by its own codename, never by module access."""

    def test_manage_prices_entry_requires_price_lists_update(self) -> None:
        price_list = _list_with_items(PriceListFactory(), 1)
        url = reverse("pricing:manage_items", args=[price_list.pk])

        without = _detail("price_lists.view", price_list=price_list)

        assert "Gestionar precios" not in without
        assert url not in without

        with_permission = _detail(
            "price_lists.view", "price_lists.update", price_list=price_list
        )

        assert _links_to(with_permission, "Gestionar precios", url)

    def test_edit_entry_requires_price_lists_update(self) -> None:
        price_list = PriceListFactory()
        url = reverse("pricing:update", args=[price_list.pk])

        without = _detail("price_lists.view", price_list=price_list)

        assert "Editar lista" not in without
        assert url not in without

        with_permission = _detail(
            "price_lists.view", "price_lists.update", price_list=price_list
        )

        assert _links_to(with_permission, "Editar lista", url)

    def test_state_entry_requires_price_lists_deactivate(self) -> None:
        price_list = PriceListFactory(name="Lista Libre")
        url = reverse("pricing:toggle_status", args=[price_list.pk])

        without = _detail(
            "price_lists.view", "price_lists.update", price_list=price_list
        )

        # Scoped to the status area: this holder legitimately sees the promotion
        # trigger, which also carries ``data-confirm-open``, so the assertion
        # targets the *state* entry specifically rather than counting triggers.
        # (The promotion entry lives in this area too, so it is re-rendered by
        # the same ``scope=detail`` swap that changes the state.)
        assert not _button_labelled(_status_area(without), "Desactivar")
        assert not _button_labelled(_status_area(without), "Activar")
        assert url not in without

        with_permission = _detail(
            "price_lists.view", "price_lists.deactivate", price_list=price_list
        )

        area = _status_area(with_permission)
        assert _button_labelled(area, "Desactivar")
        assert url in area

    def test_promotion_entry_requires_price_lists_set_default(self) -> None:
        price_list = PriceListFactory(name="Lista Corriente")

        without = _detail(
            "price_lists.view", "price_lists.deactivate", price_list=price_list
        )

        assert "Marcar como predeterminada" not in without

        with_permission = _detail(
            "price_lists.view", "price_lists.set_default", price_list=price_list
        )

        assert "Marcar como predeterminada" in with_permission

    def test_read_only_reader_sees_no_mutation_entry_at_all(self) -> None:
        price_list = PriceListFactory(name="Lista Visible")

        content = _detail("price_lists.view", price_list=price_list)

        for label in (
            "Editar lista",
            "Gestionar precios",
            "Marcar como predeterminada",
            "Desactivar",
            "Activar",
        ):
            assert label not in content, label


class TestStateEntryRules:
    """A state that cannot change shows why, never a dead button."""

    def test_free_active_list_offers_deactivate(self) -> None:
        content = _detail(
            "price_lists.view", "price_lists.deactivate", price_list=PriceListFactory()
        )

        area = _status_area(content)
        assert _button_labelled(area, "Desactivar")
        assert "no puede desactivarse" not in area
        assert "En uso por" not in area

    def test_inactive_list_offers_activate(self) -> None:
        content = _detail(
            "price_lists.view",
            "price_lists.deactivate",
            price_list=PriceListFactory(is_active=False),
        )

        area = _status_area(content)
        assert _button_labelled(area, "Activar")
        assert not _button_labelled(area, "Desactivar")

    def test_default_list_shows_the_reason_and_no_deactivate(self) -> None:
        _without_seeded_default()

        content = _detail(
            "price_lists.view",
            "price_lists.deactivate",
            price_list=PriceListFactory(is_default=True),
        )

        area = _status_area(content)
        assert "La lista predeterminada no puede desactivarse" in area
        assert not _button_labelled(area, "Desactivar")

    def test_assigned_list_keeps_deactivate_unavailable_without_redundant_reason(
        self,
    ) -> None:
        price_list = PriceListFactory()
        _with_clients(price_list, 2)

        content = _detail(
            "price_lists.view", "price_lists.deactivate", price_list=price_list
        )

        area = _status_area(content)
        assert "En uso por 2 clientes" not in area
        assert not _button_labelled(area, "Desactivar")

    def test_single_assigned_client_does_not_repeat_usage_in_actions(self) -> None:
        price_list = PriceListFactory()
        _with_clients(price_list, 1)

        content = _detail(
            "price_lists.view", "price_lists.deactivate", price_list=price_list
        )

        assert "En uso por 1 cliente<" not in _status_area(content)
        assert "En uso por 1 clientes" not in content

    def test_default_and_assigned_list_shows_both_reasons(self) -> None:
        _without_seeded_default()
        price_list = PriceListFactory(is_default=True)
        _with_clients(price_list, 2)

        content = _detail(
            "price_lists.view", "price_lists.deactivate", price_list=price_list
        )

        area = _status_area(content)
        assert "La lista predeterminada no puede desactivarse" in area
        assert "En uso por 2 clientes" not in area
        assert not _button_labelled(area, "Desactivar")

    def test_an_inactive_list_keeps_its_full_administration(self) -> None:
        """An inactive list is never read-only: it is data being prepared."""
        price_list = PriceListFactory(is_active=False)

        content = _detail(
            "price_lists.view",
            "price_lists.update",
            "price_lists.deactivate",
            price_list=price_list,
        )

        prices_url = reverse("pricing:manage_items", args=[price_list.pk])
        edit_url = reverse("pricing:update", args=[price_list.pk])

        assert _links_to(content, "Gestionar precios", prices_url)
        assert _links_to(content, "Editar lista", edit_url)
        assert _button_labelled(_status_area(content), "Activar")

    def test_reasons_are_visible_text_without_tooltips(self) -> None:
        _without_seeded_default()

        content = _detail(
            "price_lists.view",
            "price_lists.deactivate",
            price_list=PriceListFactory(is_default=True),
        )

        area = _status_area(content)
        # A native ``title`` attribute is the tooltip mechanism being avoided;
        # ``data-confirm-title`` (part of the dialog contract) is not one.
        assert ' title="' not in area
        assert "aria-describedby" not in area


class TestPromotionEntryRules:
    """Promotion is offered only where the domain would accept it."""

    def test_active_non_default_list_offers_promotion(self) -> None:
        content = _detail(
            "price_lists.view", "price_lists.set_default", price_list=PriceListFactory()
        )

        assert "Marcar como predeterminada" in content

    def test_assigned_non_default_list_can_still_be_promoted(self) -> None:
        """Promotion does not touch Clients, so it stays available."""
        price_list = PriceListFactory()
        _with_clients(price_list, 3)

        content = _detail(
            "price_lists.view", "price_lists.set_default", price_list=price_list
        )

        assert "Marcar como predeterminada" in content

    def test_default_list_offers_no_promotion(self) -> None:
        _without_seeded_default()

        content = _detail(
            "price_lists.view",
            "price_lists.set_default",
            price_list=PriceListFactory(is_default=True),
        )

        assert "Marcar como predeterminada" not in content

    def test_inactive_list_offers_no_promotion(self) -> None:
        content = _detail(
            "price_lists.view",
            "price_lists.set_default",
            price_list=PriceListFactory(is_active=False),
        )

        assert "Marcar como predeterminada" not in content


class TestTriggerContract:
    """The triggers carry the shared component's ``data-confirm-*`` contract."""

    def test_deactivate_trigger_carries_the_detail_scope_swap(self) -> None:
        price_list = PriceListFactory(name="Lista Libre")

        area = _status_area(
            _detail("price_lists.view", "price_lists.deactivate", price_list=price_list)
        )

        assert "data-confirm-open" in area
        assert 'data-confirm-title="Desactivar lista de precios"' in area
        assert f'data-confirm-entity="{price_list.name}"' in area
        assert 'data-confirm-label="Desactivar"' in area
        assert 'data-confirm-tone="danger"' in area
        url = reverse("pricing:toggle_status", args=[price_list.pk])
        assert f'data-confirm-url="{url}"' in area
        assert f'data-confirm-target="#{STATUS_AREA_ID}"' in area
        assert 'data-confirm-field-action="deactivate"' in area
        assert 'data-confirm-field-scope="detail"' in area

    def test_activate_trigger_carries_the_activate_action(self) -> None:
        price_list = PriceListFactory(name="Lista Apagada", is_active=False)

        area = _status_area(
            _detail("price_lists.view", "price_lists.deactivate", price_list=price_list)
        )

        assert 'data-confirm-title="Activar lista de precios"' in area
        assert 'data-confirm-label="Activar"' in area
        assert 'data-confirm-field-action="activate"' in area
        assert 'data-confirm-field-scope="detail"' in area
        # Reactivating is not destructive: the confirm stays non-destructive.
        assert 'data-confirm-tone="danger"' not in area

    def test_deactivate_body_never_repeats_the_entity_name(self) -> None:
        price_list = PriceListFactory(name="Lista Libre")

        area = _status_area(
            _detail("price_lists.view", "price_lists.deactivate", price_list=price_list)
        )

        body = _attribute(area, "data-confirm-body")
        assert body
        assert price_list.name not in body

    def test_deactivate_body_states_the_real_consequence(self) -> None:
        """The body must not claim deactivation changes what new sales pay.

        A list with Clients can never be deactivated (BR-014) and a client-less
        list is never consulted by ``resolve_price``, so the real consequences
        are availability and quota, not prices. The copy was corrected in ticket
        03 and the old wording ("...dejarán de usar sus precios") is pinned
        here as absent so it cannot come back unnoticed.
        """
        price_list = PriceListFactory(name="Lista Libre")

        area = _status_area(
            _detail("price_lists.view", "price_lists.deactivate", price_list=price_list)
        )

        body = _attribute(area, "data-confirm-body")
        assert body
        assert "no podrá asignarse a nuevos clientes" in body
        assert "Sus precios se conservan" in body
        assert "dejarán de usar" not in body

    def test_promotion_trigger_uses_the_native_post_path(self) -> None:
        price_list = PriceListFactory(name="Lista Corriente")
        url = reverse("pricing:set_default", args=[price_list.pk])

        content = _detail(
            "price_lists.view", "price_lists.set_default", price_list=price_list
        )

        trigger = _trigger(content, "¿Deseas marcar esta lista como predeterminada?")

        assert f'data-confirm-entity="{price_list.name}"' in trigger
        assert 'data-confirm-label="Sí, marcar como predeterminada"' in trigger
        assert 'data-confirm-mode="form"' in trigger
        assert f'data-confirm-url="{url}"' in trigger
        # A native POST ends in a redirect, so it must not ask for a swap target.
        assert "data-confirm-target" not in trigger
        assert "data-confirm-field-" not in trigger

    def test_promotion_body_states_the_consequence_of_the_previous_default(
        self,
    ) -> None:
        content = _detail("price_lists.view", "price_lists.set_default")

        trigger = _trigger(content, "¿Deseas marcar esta lista como predeterminada?")

        assert "dejará de ser predeterminada" in trigger
        assert "no se modificarán" in trigger

    def test_rendered_scope_is_a_value_the_endpoint_accepts(self) -> None:
        """The status area's scope must be one the toggle endpoint whitelists.

        The scope is handed to the fragment by the view (its own
        ``toggle_scope``), not spelled out in the template, so the value the
        trigger posts is the same constant ``VALID_TOGGLE_SCOPES`` is built
        from. Extracting it from the markup and posting it back is what proves
        the two ends agree: a literal that drifted from the whitelist would
        answer 400 here instead of silently 400-ing in the browser.
        """
        price_list = PriceListFactory(name="Lista Libre")
        admin = _admin_with("price_lists.view", "price_lists.deactivate")

        area = _status_area(
            _detail("price_lists.view", "price_lists.deactivate", price_list=price_list)
        )
        scope = _attribute(area, "data-confirm-field-scope")

        assert scope is not None
        assert scope == TOGGLE_SCOPE_DETAIL
        assert scope in VALID_TOGGLE_SCOPES
        response = _login(admin).post(
            reverse("pricing:toggle_status", args=[price_list.pk]),
            {"action": TOGGLE_DEACTIVATE, "scope": scope},
        )
        assert response.status_code == 200


class TestSharedConfirmationModal:
    """The shell always ships one dialog; the screen gates the triggers.

    The dialog used to be included per screen, conditionally on the viewer
    holding a mutation codename. It now lives in ``templates/base.html``,
    unconditionally, so the question this class answers changed: not "is the
    dialog here" but "does a trigger appear exactly when the permission and
    the list's state allow one".
    """

    def test_no_trigger_for_a_read_only_reader(self) -> None:
        content = _detail("price_lists.view")

        assert _trigger_count(content) == 0
        # Shipped by the shell regardless; here it has nothing to open.
        assert 'id="status-modal"' in content

    def test_modal_is_present_with_price_lists_deactivate(self) -> None:
        content = _detail("price_lists.view", "price_lists.deactivate")

        assert 'id="status-modal"' in content
        assert content.count('id="status-modal"') == 1
        assert _trigger_count(content) > 0

    def test_modal_is_present_with_price_lists_update_alone(self) -> None:
        content = _detail("price_lists.view", "price_lists.update")

        assert 'id="status-modal"' in content
        assert content.count('id="status-modal"') == 1

    def test_promotion_trigger_never_appears_without_its_dialog(self) -> None:
        """A trigger the shell's dialog cannot open would be a dead button.

        Structurally guaranteed now that the shell owns the dialog; pinned
        anyway because the two live in different templates.
        """
        content = _detail("price_lists.view", "price_lists.set_default")

        assert "Marcar como predeterminada" in content
        assert 'id="status-modal"' in content

    def test_a_default_list_renders_no_trigger(self) -> None:
        """Trigger presence follows the list's state, not the dialog.

        Whether *this* list can render a trigger also depends on the blocking
        rules, and deciding that in the view would duplicate domain rules and
        let the view and the template disagree. An unused dialog is inert; a
        trigger without a dialog is a dead button, so only this direction is
        acceptable.
        """
        _without_seeded_default()

        content = _detail(
            "price_lists.view",
            "price_lists.set_default",
            price_list=PriceListFactory(is_default=True),
        )

        # The default list can neither be promoted nor deactivated.
        assert _trigger_count(content) == 0
        assert 'id="status-modal"' in content

    def test_page_uses_no_second_confirmation_mechanism(self) -> None:
        content = _detail(
            "price_lists.view", "price_lists.update", "price_lists.deactivate"
        )

        assert 'id="status-modal"' in content
        assert content.count('id="status-modal"') == 1
        assert "hx-confirm" not in content
        assert "window.confirm" not in content
