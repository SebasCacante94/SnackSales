"""HTTP-seam tests for the price-list management route skeleton (ticket 01).

Ticket 01 is the module's guardian, not its functionality: it lands the
agreed names, paths, catalog gates, ``active_nav`` and Application Shell
placement that every later pricing ticket (list, detail, create/update, price
grid, state/default) inherits instead of re-deriving. The screens themselves
are placeholders and the two POST endpoints answer 501 until their own ticket,
so what is asserted here is the *contract*, not behavior:

- the seven ``pricing:*`` routes exist at the documented Spanish paths;
- every page view renders inside the Application Shell with
  ``active_nav = "pricing:admin_list"`` and a page title (that exactly one
  sidebar item ends up highlighted for this ``active_nav`` is asserted once,
  for the list screen, in ``apps/accounts/tests/test_shell_templates.py``);
- each view is gated by the catalog codename of its own route
  (``price_lists.view`` / ``create`` / ``update`` / ``delete``) after
  ``login_required``, with no new codename;
- the POST endpoints reject any other method and answer 501 for a permitted
  POST, without touching the domain (their 404/400 resolution order lands
  with ticket 06);
- the Administrator sidebar item points at ``pricing:admin_list`` while the
  dashboard module card still points at the Django Admin changelist
  (navigation assertions live in ``apps/accounts/tests/test_navigation.py``).

Screens stop being placeholders one ticket at a time: ``admin_list`` in ticket
02, ``detail`` in ticket 03, ``create``/``update`` in ticket 04 and
``manage_items`` in ticket 05 replaced ``pricing/stub.html`` with real content,
so their own test modules now own their behavior. This module keeps asserting
only the contract ticket 01 fixed for all seven routes (paths, gates, shell
placement, ``active_nav``) - which is exactly why the pk-scoped routes that have
landed need a real ``PriceList`` here instead of any UUID.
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
    _Route("manage_items", "price_lists.update", needs_pk=True),
)
_POST_ENDPOINTS = (
    _Route("toggle_status", "price_lists.delete", needs_pk=True),
    _Route("set_default", "price_lists.update", needs_pk=True),
)

# Page routes that have left the skeleton and now resolve their pk (an unknown
# UUID is a 404, which those tickets assert with their own coverage).
_RESOLVED_PK_PAGES = frozenset({"detail", "update", "manage_items"})

_ACTIVE_NAV_RE = re.compile(r'<main id="main-content"[^>]*\sdata-active-nav="([^"]*)"')

_ROUTES_BY_NAME = {route.name: route for route in _PAGE_VIEWS + _POST_ENDPOINTS}


def _url(route: _Route | str) -> str:
    """Return the URL of a route, with a real pk once the screen resolves it.

    The remaining placeholder screens ignore the pk entirely, so any uuid
    reverses a pk route. ``detail`` (ticket 03), ``update`` (ticket 04) and
    ``manage_items`` (ticket 05) load their PriceList, so they need one that
    exists; the seeded default list from migration ``0005`` is never touched.
    """
    if isinstance(route, str):
        route = _ROUTES_BY_NAME[route]
    if route.needs_pk:
        pk = PriceListFactory().pk if route.name in _RESOLVED_PK_PAGES else uuid4()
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


class TestPostEndpointStubs:
    """The two POST endpoints exist, are POST-only, and answer 501 for now."""

    @pytest.mark.parametrize("route", _POST_ENDPOINTS)
    def test_permitted_post_answers_501(self, route: _Route) -> None:
        response = _login(_admin_with(route.codename)).post(_url(route))

        assert response.status_code == 501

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
    def test_stub_does_not_touch_the_domain(self, route: _Route) -> None:
        """A stub answers 501 for any pk; resolution order lands in ticket 06."""
        response = _login(_admin_with(route.codename)).post(_url(route))

        assert response.status_code == 501

    @pytest.mark.parametrize("route", _POST_ENDPOINTS)
    def test_anonymous_post_is_redirected_to_login(self, route: _Route) -> None:
        response = DjangoTestClient().post(_url(route))

        assert response.status_code == 302
        assert "login" in response["Location"]
