"""HTTP-seam tests for the date-range filter on "Auditoría" (Ticket 02).

The screen filters ``created_at`` with timezone-aware day edges in the
business timezone and defaults to the current calendar month in
``America/Bogota`` when the URL carries no date keys. "Limpiar rango" is
the *distinct* action that empties both bounds to show the whole history;
``dates_in_url`` disambiguates the two, and ``page`` resets to 1 on any
filter change. ``AuditLog`` stays strictly read-only (ADR 0002); only the
stored instant is compared, never modified.
"""

import uuid
from datetime import timedelta

import pytest
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import User
from apps.audit.forms import FUTURE_DATE_ERROR, INVERTED_RANGE_ERROR
from apps.audit.tests.http_auth import _login
from apps.audit.tests.time_helpers import log_at
from tests.markup import page_body

pytestmark = pytest.mark.django_db


def _get(user: User, params: dict[str, str] | None = None) -> str:
    """Return the rendered "Auditoría" screen for ``user`` with ``params``."""
    return _login(user).get(reverse("audit:list"), params).content.decode()


class TestDefaultRange:
    """A bare URL starts bounded to the current calendar month."""

    def test_default_range_is_rendered_in_the_date_inputs(
        self, administrador: User
    ) -> None:
        today = timezone.localdate()
        html = _get(administrador)

        assert f'value="{today.replace(day=1).isoformat()}"' in html
        assert f'value="{today.isoformat()}"' in html

    def test_default_range_shows_this_month_and_hides_older(
        self, administrador: User
    ) -> None:
        recent = log_at(timezone.now(), entity_id=uuid.UUID(int=2))
        older = log_at(timezone.now() - timedelta(days=400), entity_id=uuid.UUID(int=1))
        html = _get(administrador)

        assert str(recent.entity_id) in html
        assert str(older.entity_id) not in html


class TestClearRange:
    """ "Limpiar rango" empties both bounds and shows the whole history."""

    def test_clear_range_url_empties_both_bounds(self, administrador: User) -> None:
        response = _login(administrador).get(reverse("audit:list"))

        assert "date_from=&date_to=" in response.context["clear_range_url"]

    def test_clear_range_shows_all_history(self, administrador: User) -> None:
        older = log_at(timezone.now() - timedelta(days=400), entity_id=uuid.UUID(int=1))
        recent = log_at(timezone.now(), entity_id=uuid.UUID(int=2))
        html = _get(administrador, {"date_from": "", "date_to": ""})

        assert str(older.entity_id) in html
        assert str(recent.entity_id) in html

    def test_clear_range_link_does_not_pin_a_page(self, administrador: User) -> None:
        response = _login(administrador).get(
            reverse("audit:list"),
            {"page": "2", "date_from": "", "date_to": ""},
        )

        assert "page=" not in response.context["clear_range_url"]


class TestDateValidation:
    """Each date rule is enforced and its complaint renders next to the field."""

    def test_future_date_from_is_rejected_inline(self, administrador: User) -> None:
        tomorrow = timezone.localdate() + timedelta(days=1)
        response = _login(administrador).get(
            reverse("audit:list"),
            {"date_from": tomorrow.isoformat(), "date_to": ""},
        )

        assert FUTURE_DATE_ERROR in response.context["form"].errors.get("date_from", [])
        assert FUTURE_DATE_ERROR in response.content.decode()

    def test_future_date_to_is_rejected_inline(self, administrador: User) -> None:
        tomorrow = timezone.localdate() + timedelta(days=1)
        response = _login(administrador).get(
            reverse("audit:list"),
            {"date_from": "", "date_to": tomorrow.isoformat()},
        )

        assert FUTURE_DATE_ERROR in response.context["form"].errors.get("date_to", [])
        assert FUTURE_DATE_ERROR in response.content.decode()

    def test_inverted_range_is_rejected_inline(self, administrador: User) -> None:
        today = timezone.localdate()
        tomorrow = today + timedelta(days=1)
        response = _login(administrador).get(
            reverse("audit:list"),
            {"date_from": tomorrow.isoformat(), "date_to": today.isoformat()},
        )

        assert INVERTED_RANGE_ERROR in response.context["form"].errors.get(
            "date_from", []
        )
        assert INVERTED_RANGE_ERROR in response.content.decode()

    def test_valid_range_is_accepted(self, administrador: User) -> None:
        today = timezone.localdate()
        response = _login(administrador).get(
            reverse("audit:list"),
            {
                "date_from": today.replace(day=1).isoformat(),
                "date_to": today.isoformat(),
            },
        )

        assert not response.context["form"].errors
        assert response.status_code == 200


class TestPageReset:
    """Any filter change lands back on page 1, never a pinned page."""

    def test_filter_form_does_not_carry_page(self, administrador: User) -> None:
        log_at(timezone.now())
        html = _get(administrador)

        start = html.index('id="audit-filter-form"')
        end = html.index("</form>", start)
        assert 'name="page"' not in html[start:end]

    def test_same_query_string_restores_same_list(self, administrador: User) -> None:
        target = log_at(timezone.now(), entity_id=uuid.UUID(int=7))
        query = {"date_from": "", "date_to": ""}

        first = _get(administrador, query)
        second = _get(administrador, query)

        assert str(target.entity_id) in first
        assert str(target.entity_id) in second
        # The shell's sign-out form mints a fresh CSRF token per request, so
        # the deterministic surfaces are compared, not the whole page.
        assert page_body(first) == page_body(second)
