"""HTMX parity of filters, search and pagination on "Auditoría" (Ticket 07).

The screen already paginates, filters and searches server-side (Tickets
02-06). This ticket adds the interaction: the filter form, the search field
and the pagination links swap a single results container by fragment, while a
full-page navigation keeps using the Application Shell's ``#main-content``
pattern (ADR 0006).

Two properties are easy to lose and are pinned here:

* **The shell and the filter form are never replaced.** The swap target is the
  results container alone, so typing in the search box or paging cannot wipe
  the filters the user just set or the surrounding chrome.
* **Both modes are one code path.** The view renders the full page for a
  boosted navigation and for an ``HX-Request`` alike; HTMX selects the
  fragment client-side (``hx-select``). That is what guarantees the same
  validation, filters, ordering and pagination in both modes - and it is why a
  bare fragment is never returned for a page-level navigation.

The gate is re-checked on every request because it lives on the view's
``dispatch``: an ``HX-Request`` without ``audit.view`` is a 403, never a
fragment leaking rows.
"""

from __future__ import annotations

import uuid
from datetime import timedelta

import pytest
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import User
from apps.accounts.tests.factories import VendorFactory
from apps.audit.forms import FUTURE_DATE_ERROR
from apps.audit.models import AuditLog
from apps.audit.tests.http_auth import (
    _admin_with,
    _login,
    audit_list_html,
    audit_list_response,
)
from apps.audit.tests.list_helpers import row_ids, seed_many
from apps.audit.tests.time_helpers import log_at
from apps.audit.views import AUDIT_LIST_PAGE_SIZE
from tests.markup import page_body

pytestmark = pytest.mark.django_db

#: The stable id of the one region filters, search and pagination swap.
RESULTS_ID = "audit-results"

#: The filter form's own id - it must sit outside the swapped region.
FILTER_FORM_ID = "audit-filter-form"

HTMX = {"HTTP_HX_REQUEST": "true"}


def _before_results(markup: str) -> str:
    """Return the screen between the filter form and the results container.

    The filter form's opening tag carries ``x-data`` with a ``>`` in it, so
    tag-level parsing is unreliable; slicing between the two stable ids keeps
    the assertions pointed at the form's own region instead of the whole page.
    """
    start = markup.index(f'id="{FILTER_FORM_ID}"')
    end = markup.index(f'id="{RESULTS_ID}"', start)
    return markup[start:end]


def _results(markup: str) -> str:
    """Return the results container's own markup (start to the section close)."""
    start = markup.index(f'id="{RESULTS_ID}"')
    end = markup.index("</section>", start)
    return markup[start:end]


class TestResultsFragment:
    """Filters, search and pagination swap one stable results container."""

    def test_results_container_has_a_stable_id(self, administrador: User) -> None:
        body = page_body(
            _login(administrador).get(reverse("audit:list")).content.decode()
        )

        assert f'id="{RESULTS_ID}"' in body

    def test_filter_form_swaps_only_the_results_container(
        self, administrador: User
    ) -> None:
        body = page_body(
            _login(administrador).get(reverse("audit:list")).content.decode()
        )

        form_region = _before_results(body)
        assert f'hx-target="#{RESULTS_ID}"' in form_region
        assert f'hx-select="#{RESULTS_ID}"' in form_region
        assert 'hx-swap="outerHTML"' in form_region
        assert 'hx-push-url="true"' in form_region

    def test_search_field_debounces_into_the_results_container(
        self, administrador: User
    ) -> None:
        body = page_body(
            _login(administrador).get(reverse("audit:list")).content.decode()
        )

        form_region = _before_results(body)
        assert 'hx-trigger="input changed delay:300ms"' in form_region
        assert 'hx-include="closest form"' in form_region

    def test_pagination_links_swap_the_results_container(
        self, administrador: User
    ) -> None:
        seed_many(AUDIT_LIST_PAGE_SIZE + 5)

        body = page_body(
            _login(administrador).get(reverse("audit:list")).content.decode()
        )

        results = _results(body)
        assert f'hx-target="#{RESULTS_ID}"' in results
        assert f'hx-select="#{RESULTS_ID}"' in results

    def test_swapped_region_excludes_the_filter_form(self, administrador: User) -> None:
        body = page_body(
            _login(administrador).get(reverse("audit:list")).content.decode()
        )

        assert FILTER_FORM_ID not in _results(body)

    def test_full_page_keeps_the_shell_boost_target(self, administrador: User) -> None:
        html = _login(administrador).get(reverse("audit:list")).content.decode()

        assert 'hx-select="#main-content"' in html
        assert f'id="{RESULTS_ID}"' in html


class TestClearLinksStayInShell:
    """The clear links are page-level and must not inherit the form's target."""

    def test_clear_links_target_main_content_not_the_results_fragment(
        self, administrador: User
    ) -> None:
        body = page_body(audit_list_html(administrador))
        form_region = _before_results(body)

        assert form_region.count('hx-target="#main-content"') == 2
        assert form_region.count('hx-select="#main-content"') == 2
        assert f'hx-target="#{RESULTS_ID}"' in form_region

    def test_clear_range_link_is_an_absolute_url_with_both_date_keys(
        self, administrador: User
    ) -> None:
        response = _login(administrador).get(reverse("audit:list"))
        body = page_body(response.content.decode())

        assert response.context["clear_range_url"].startswith(
            f"{reverse('audit:list')}?"
        )
        assert f'href="{reverse("audit:list")}?' in body


class TestPermissionGateOverHtmx:
    """``audit.view`` is re-checked on every request, HTMX included."""

    def test_htmx_with_permission_returns_the_screen(self) -> None:
        response = _login(_admin_with("audit.view")).get(reverse("audit:list"), **HTMX)

        assert response.status_code == 200

    def test_htmx_without_audit_view_is_forbidden(self) -> None:
        response = _login(_admin_with("users.view")).get(reverse("audit:list"), **HTMX)

        assert response.status_code == 403

    def test_htmx_for_usuario_general_is_forbidden(self) -> None:
        response = _login(VendorFactory()).get(reverse("audit:list"), **HTMX)

        assert response.status_code == 403

    def test_htmx_without_audit_view_leaks_no_rows(self) -> None:
        log_at(timezone.now(), entity_id=uuid.uuid4())

        response = _login(_admin_with("users.view")).get(reverse("audit:list"), **HTMX)

        assert response.status_code == 403
        assert "audit-results" not in response.content.decode()


class TestFullPageNavigationStaysInShell:
    """A page-level navigation is always a full shell page, never a fragment."""

    def test_full_page_renders_inside_the_shell(self, administrador: User) -> None:
        html = _login(administrador).get(reverse("audit:list")).content.decode()

        assert 'class="shell-sidebar' in html
        assert 'id="main-content"' in html
        assert html.count("<main") == 1

    def test_htmx_page_navigation_still_returns_the_full_shell(
        self, administrador: User
    ) -> None:
        """ "No loose fragments": even an HTMX request answers with the page.

        The fragment is extracted client-side by ``hx-select``; the server
        never has to know it is serving HTMX, so the shell is what a boosted
        navigation swaps in.
        """
        html = _login(administrador).get(reverse("audit:list"), **HTMX).content.decode()

        assert 'id="main-content"' in html
        assert 'class="shell-sidebar' in html


class TestParityBetweenModes:
    """One query produces identical results with and without the HTMX header."""

    def test_same_unfiltered_query_yields_identical_rows(
        self, administrador: User
    ) -> None:
        seed_many(AUDIT_LIST_PAGE_SIZE + 5)
        client = _login(administrador)

        full = client.get(reverse("audit:list"))
        swapped = client.get(reverse("audit:list"), **HTMX)

        assert row_ids(full) == row_ids(swapped)
        assert _results(page_body(full.content.decode())) == _results(
            page_body(swapped.content.decode())
        )

    def test_same_filtered_paged_query_yields_identical_rows(
        self, administrador: User
    ) -> None:
        seed_many(
            AUDIT_LIST_PAGE_SIZE + 5,
            action=AuditLog.Action.SALE_REGISTERED,
            entity_type="sales.sale",
        )
        seed_many(3, action=AuditLog.Action.SALE_CANCELLED, entity_type="sales.sale")
        client = _login(administrador)
        params = {"module": "sales", "action": "SALE_REGISTERED", "page": "2"}

        full = client.get(reverse("audit:list"), params)
        swapped = client.get(reverse("audit:list"), params, **HTMX)

        assert row_ids(full) == row_ids(swapped)
        assert _results(page_body(full.content.decode())) == _results(
            page_body(swapped.content.decode())
        )

    def test_same_search_query_yields_identical_rows(self, administrador: User) -> None:
        actor = VendorFactory(email="parity-search@example.com")
        seed_many(
            AUDIT_LIST_PAGE_SIZE + 5,
            action=AuditLog.Action.SALE_REGISTERED,
            entity_type="sales.sale",
            user=actor,
        )
        seed_many(2, action=AuditLog.Action.SALE_CANCELLED, entity_type="sales.sale")
        client = _login(administrador)
        params = {"q": "parity-search"}

        full = client.get(reverse("audit:list"), params)
        swapped = client.get(reverse("audit:list"), params, **HTMX)

        assert row_ids(full) == row_ids(swapped)
        assert _results(page_body(full.content.decode())) == _results(
            page_body(swapped.content.decode())
        )

    def test_htmx_without_permission_is_denied_like_the_full_page(self) -> None:
        client = _login(_admin_with("users.view"))

        full = client.get(reverse("audit:list"))
        swapped = client.get(reverse("audit:list"), **HTMX)

        assert full.status_code == swapped.status_code == 403


class TestRejectedFilterRetargetsToTheShell:
    """A rejected range re-renders inline, never swaps in stale results.

    The form submits by fragment, but its validation errors render in the form
    itself - outside ``#audit-results``. Retargeting an invalid HTMX swap at the
    whole ``#main-content`` is what keeps those errors on screen (AGENTS.md
    section 9: form errors stay inline next to the field).
    """

    def test_invalid_htmx_submission_retargets_the_whole_shell(
        self, administrador: User
    ) -> None:
        tomorrow = timezone.localdate() + timedelta(days=1)
        response = audit_list_response(
            administrador,
            {"date_from": tomorrow.isoformat(), "date_to": ""},
            htmx=True,
        )

        assert response["HX-Retarget"] == "#main-content"
        assert response["HX-Reselect"] == "#main-content"
        assert FUTURE_DATE_ERROR in response.content.decode()

    def test_valid_htmx_submission_keeps_the_fragment_target(
        self, administrador: User
    ) -> None:
        response = audit_list_response(administrador, htmx=True)

        assert "HX-Retarget" not in response
        assert "HX-Reselect" not in response

    def test_invalid_full_page_submission_carries_no_retarget_header(
        self, administrador: User
    ) -> None:
        tomorrow = timezone.localdate() + timedelta(days=1)
        response = audit_list_response(
            administrador,
            {"date_from": tomorrow.isoformat(), "date_to": ""},
        )

        assert "HX-Retarget" not in response
        assert FUTURE_DATE_ERROR in response.content.decode()
