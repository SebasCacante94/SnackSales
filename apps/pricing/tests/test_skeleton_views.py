"""HTTP-seam tests for the price-list management route skeleton (ticket 01).

Ticket 01 is the module's guardian, not its functionality: it lands the
agreed names, paths, catalog gates, ``active_nav`` and Application Shell
placement that every later pricing ticket (list, detail, create/update, price
grid, state/default) inherits instead of re-deriving. Each screen replaced its
placeholder in its own ticket, so what is asserted here is the *contract* the
guardian fixed, not behavior:

- the seven ``pricing:*`` routes exist at the documented Spanish paths;
- every page view renders inside the Application Shell with
  ``active_nav = "pricing:admin_list"`` and a page title (that exactly one
  sidebar item ends up highlighted for this ``active_nav`` is asserted once,
  for the list screen, in ``apps/accounts/tests/test_shell_templates.py``);
- each view is gated by the catalog codename of its own route
  (``price_lists.view`` / ``create`` / ``update`` / ``manage_items`` /
  ``set_default`` / ``deactivate``) after ``login_required``, with no new
  codename;
- the two POST endpoints reject any other method, and a POST without their
  codename is refused;
- the Administrator sidebar item points at ``pricing:admin_list`` while the
  dashboard module card still points at the Django Admin changelist
  (navigation assertions live in ``apps/accounts/tests/test_navigation.py``).

Screens stop being placeholders one ticket at a time: ``admin_list`` in ticket
02, ``detail`` in ticket 03, ``create``/``update`` in ticket 04, ``manage_items``
in ticket 05 and the two state endpoints in ticket 06 replaced
``pricing/stub.html`` and the 501 stubs with real content, so their own test
modules now own their behavior (transitions, idempotency, the domain
rejections and the PRG). This module keeps asserting only the contract ticket 01
fixed for all seven routes (paths, gates, shell placement, ``active_nav``) -
which is exactly why every pk-scoped route, those endpoints included, now needs
a real ``PriceList`` here instead of any UUID.
"""

import re
from typing import NamedTuple
from uuid import uuid4

import pytest
from django.test import Client as DjangoTestClient
from django.urls import reverse

from apps.accounts.models import User
from apps.pricing.tests.factories import PriceListFactory
from apps.pricing.tests.http_auth import _admin_with, _login

pytestmark = pytest.mark.django_db

_ACTIVE_NAV = "pricing:admin_list"


class _Route(NamedTuple):
    """A skeleton route: its url name, its catalog gate and whether it needs a pk."""

    name: str
    codename: str
    needs_pk: bool


_PAGE_VIEWS = (
    _Route("admin_list", "price_lists.view", needs_pk=False),
    _Route("detail", "price_lists.view", needs_pk=True),
    _Route("create", "price_lists.create", needs_pk=False),
    _Route("update", "price_lists.update", needs_pk=True),
    _Route("manage_items", "price_lists.manage_items", needs_pk=True),
)
_POST_ENDPOINTS = (
    _Route("toggle_status", "price_lists.deactivate", needs_pk=True),
    _Route("set_default", "price_lists.set_default", needs_pk=True),
)

# Routes that have left the skeleton and now resolve their pk (an unknown UUID
# is a 404, which those tickets assert with their own coverage).
_RESOLVED_PK_ROUTES = frozenset(
    {"detail", "update", "manage_items", "toggle_status", "set_default"}
)

_ACTIVE_NAV_RE = re.compile(r'<main id="main-content"[^>]*\sdata-active-nav="([^"]*)"')
_PAGE_TITLE_RE = re.compile(r'<main id="main-content"[^>]*\sdata-page-title="([^"]*)"')

# The section title each screen must announce in the shell header. The value is
# what the view hands the shell as ``page_title``; ``base.html`` writes it into
# ``data-page-title`` and Alpine syncs ``#page-title`` from it, so a view that
# forgets it does not fail visibly - the header silently reads "SnackSales".
# Asserting the exact value per screen is what turns that into a red test.
_EXPECTED_PAGE_TITLES: dict[str, str] = {
    "admin_list": "Gestión de listas de precios",
    "detail": "Detalle de lista de precios",
    "create": "Crear lista de precios",
    "update": "Editar lista de precios",
    "manage_items": "Gestionar precios",
}

_ROUTES_BY_NAME = {route.name: route for route in _PAGE_VIEWS + _POST_ENDPOINTS}


def _url(route: _Route | str) -> str:
    """Return the URL of a route, with a real pk once the route resolves it.

    Every route that has left the skeleton loads its PriceList, so it needs one
    that exists; the seeded default list from migration ``0005`` is never
    touched. Reversing a pk route with any uuid was only meaningful while the
    placeholder screens ignored the pk.
    """
    if isinstance(route, str):
        route = _ROUTES_BY_NAME[route]
    if route.needs_pk:
        pk = PriceListFactory().pk if route.name in _RESOLVED_PK_ROUTES else uuid4()
        return reverse(f"pricing:{route.name}", args=[pk])
    return reverse(f"pricing:{route.name}")


class TestRoutes:
    """The seven custom routes exist at the documented Spanish paths."""

    def test_admin_list_path(self) -> None:
        assert reverse("pricing:admin_list") == "/listas-de-precios/gestion/"

    def test_create_path(self) -> None:
        assert reverse("pricing:create") == "/listas-de-precios/nueva/"

    def test_detail_path(self) -> None:
        pk = uuid4()

        assert reverse("pricing:detail", args=[pk]) == f"/listas-de-precios/{pk}/"

    def test_update_path(self) -> None:
        pk = uuid4()

        assert (
            reverse("pricing:update", args=[pk]) == f"/listas-de-precios/{pk}/editar/"
        )

    def test_manage_items_path(self) -> None:
        pk = uuid4()

        assert (
            reverse("pricing:manage_items", args=[pk])
            == f"/listas-de-precios/{pk}/precios/"
        )

    def test_toggle_status_path(self) -> None:
        pk = uuid4()

        assert (
            reverse("pricing:toggle_status", args=[pk])
            == f"/listas-de-precios/{pk}/estado/"
        )

    def test_set_default_path(self) -> None:
        pk = uuid4()

        assert (
            reverse("pricing:set_default", args=[pk])
            == f"/listas-de-precios/{pk}/predeterminada/"
        )


class TestPageViewsInShell:
    """Every placeholder screen renders inside the shell, in the CATALOGO item."""

    @pytest.mark.parametrize("route", _PAGE_VIEWS)
    def test_page_renders_in_the_shell(
        self, route: _Route, administrador: User
    ) -> None:
        response = _login(administrador).get(_url(route))

        assert response.status_code == 200
        html = response.content.decode()
        assert 'class="shell-sidebar' in html
        assert 'class="shell-header' in html
        assert html.count("<main") == 1

    @pytest.mark.parametrize("route", _PAGE_VIEWS)
    def test_page_declares_active_nav_and_page_title(
        self, route: _Route, administrador: User
    ) -> None:
        response = _login(administrador).get(_url(route))

        assert response.status_code == 200
        html = response.content.decode()
        match = _ACTIVE_NAV_RE.search(html)
        assert match is not None
        assert match.group(1) == _ACTIVE_NAV
        assert "data-page-title=" in html

    @pytest.mark.parametrize("route", _PAGE_VIEWS)
    def test_page_announces_its_own_section_title(
        self, route: _Route, administrador: User
    ) -> None:
        """Each of the five screens declares its own ``data-page-title``.

        A page view supplies the value as ``page_title``; the Application Shell
        renders it on ``<main>`` and Alpine copies it into the header, so every
        screen of the module inherits the same declaration. This pins the value
        per surface rather than the attribute's mere presence, which is what
        catches a view that stops passing ``page_title`` and leaves the header
        reading the bare product name.
        """
        response = _login(administrador).get(_url(route))

        assert response.status_code == 200
        match = _PAGE_TITLE_RE.search(response.content.decode())
        assert match is not None
        assert match.group(1) == _EXPECTED_PAGE_TITLES[route.name]


class TestPageGates:
    """Each screen is gated by the catalog codename of its own route."""

    @pytest.mark.parametrize("route", _PAGE_VIEWS)
    def test_holder_of_its_own_codename_is_allowed(self, route: _Route) -> None:
        response = _login(_admin_with(route.codename)).get(_url(route))

        assert response.status_code == 200

    @pytest.mark.parametrize("route", _PAGE_VIEWS)
    def test_holder_of_another_codename_is_forbidden(self, route: _Route) -> None:
        response = _login(_admin_with("sales.view")).get(_url(route))

        assert response.status_code == 403

    @pytest.mark.parametrize("route", _PAGE_VIEWS)
    def test_anonymous_is_redirected_to_login(self, route: _Route) -> None:
        response = DjangoTestClient().get(_url(route))

        assert response.status_code == 302
        assert "login" in response["Location"]


class TestPageGatesAreRouteSpecific:
    """Reading a list is not permission to create, edit, or change its state."""

    def test_view_holder_cannot_reach_create(self) -> None:
        response = _login(_admin_with("price_lists.view")).get(_url("create"))

        assert response.status_code == 403

    def test_view_holder_cannot_reach_update(self) -> None:
        response = _login(_admin_with("price_lists.view")).get(_url("update"))

        assert response.status_code == 403

    def test_view_holder_cannot_reach_manage_items(self) -> None:
        response = _login(_admin_with("price_lists.view")).get(_url("manage_items"))

        assert response.status_code == 403

    def test_view_holder_cannot_toggle_state(self) -> None:
        response = _login(_admin_with("price_lists.view")).post(
            _url("toggle_status"), {"action": "deactivate", "scope": "list"}
        )

        assert response.status_code == 403

    def test_view_holder_cannot_set_default(self) -> None:
        response = _login(_admin_with("price_lists.view")).post(_url("set_default"))

        assert response.status_code == 403


class TestPostEndpointGates:
    """The two POST endpoints exist, are POST-only, and are gated per route.

    Their behavior is ticket 06's own coverage (``test_status_toggle_views.py``
    and ``test_set_default_views.py``); what stays here is the part of the
    contract ticket 01 fixed for every route of the module.
    """

    @pytest.mark.parametrize("route", _POST_ENDPOINTS)
    def test_post_without_codename_is_forbidden(self, route: _Route) -> None:
        response = _login(_admin_with("price_lists.view")).post(_url(route))

        assert response.status_code == 403

    @pytest.mark.parametrize("route", _POST_ENDPOINTS)
    def test_get_is_not_allowed(self, route: _Route) -> None:
        response = _login(_admin_with(route.codename)).get(_url(route))

        assert response.status_code == 405
        # Django's dispatcher adds OPTIONS to every view's allowed set.
        assert response["Allow"] == "POST, OPTIONS"

    @pytest.mark.parametrize("route", _POST_ENDPOINTS)
    def test_anonymous_post_is_redirected_to_login(self, route: _Route) -> None:
        response = DjangoTestClient().post(_url(route))

        assert response.status_code == 302
        assert "login" in response["Location"]
