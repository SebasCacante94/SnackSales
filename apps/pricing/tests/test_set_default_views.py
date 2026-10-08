"""HTTP-seam tests for the PriceList default-list endpoint (ticket 06).

``POST /listas-de-precios/<uuid>/predeterminada/`` (pricing:set_default) drives
``set_default_pricelist``, the only way the system ever changes *which* list is
the default (FR-028 / BR-013). It is gated by ``price_lists.set_default`` - its
own codename, distinct from the edit verb that edits a list - and it is the
module's one POST that does not answer a fragment: a promotion
moves the badge on two rows across the whole table, so it ends in POST ->
redirect -> GET to ``pricing:admin_list`` (PRG) through the shared confirmation
component in its native-form mode.

Covered here:

- the ``price_lists.set_default`` gate (a viewer or a state toggler is refused) and
  the redirect to login for anonymous;
- a real promotion: one atomic pair of ``PRICE_LIST_DEFAULT_CHANGED`` audit rows
  (the old default loses the flag, the promoted one gains it), the previous
  default no longer default, and the success flash;
- promotion never changes a list's state or the active quota, and never
  promotes implicitly on reactivation (the toggle's job, covered in
  ``test_status_toggle_views.py``);
- the no-op: promoting the current default writes and audits nothing and says
  so honestly;
- the domain rejection: an inactive list cannot be promoted
  (``CannotPromoteInactivePriceListError``) - a friendly error, the same PRG
  target, and no partial state;
- HTTP semantics: 404 for an unknown UUID, 405 for any other method.

The promotion *entry* rules (not offered on an inactive or already-default list)
and the native-form trigger contract belong to the list and detail modules
(tickets 02/03); what is asserted here is that the endpoint they point at
answers the way the trigger promises.

``PriceList.objects.get(is_default=True)`` is written inline in these tests
rather than wrapped in a shared helper: it is how the rest of the suite reaches
the list seeded by data migration ``0005``, and at most one default may ever
exist (partial unique index), so it is read and never built - a factory cannot
create it.
"""

from uuid import uuid4

import pytest
from django.contrib import messages
from django.contrib.messages import get_messages
from django.http import HttpResponse
from django.test import Client as DjangoTestClient
from django.urls import reverse

from apps.audit.models import AuditLog
from apps.pricing.models import PriceList
from apps.pricing.tests.factories import PriceListFactory
from apps.pricing.tests.http_auth import _admin_with, _login

pytestmark = pytest.mark.django_db


def _set_default_url(pk: object) -> str:
    return reverse("pricing:set_default", args=[pk])


def _flash(response: HttpResponse) -> str:
    """Return the single page-level message a PRG response carries.

    Read at the message seam instead of the rendered page because the copy
    quotes the list name, and Django escapes the quotes to ``&quot;`` on
    output - the sentence is the view's decision, the escaping is the
    framework's.
    """
    stored = list(get_messages(response.wsgi_request))
    assert len(stored) == 1
    return str(stored[0].message)


def _level(response: HttpResponse) -> int:
    return next(iter(get_messages(response.wsgi_request))).level


def _default_audit_rows() -> list[AuditLog]:
    return list(
        AuditLog.objects.filter(
            action=AuditLog.Action.PRICE_LIST_DEFAULT_CHANGED,
            entity_type="pricing.pricelist",
        ).order_by("created_at", "pk")
    )


class TestSetDefaultPermissions:
    """The endpoint is gated by ``price_lists.set_default``."""

    def test_promotion_without_price_lists_set_default_is_forbidden(self) -> None:
        admin = _admin_with("price_lists.view")
        price_list = PriceListFactory()

        response = _login(admin).post(_set_default_url(price_list.pk))

        assert response.status_code == 403
        price_list.refresh_from_db()
        assert price_list.is_default is False
        assert PriceList.objects.get(is_default=True).pk != price_list.pk

    def test_price_lists_deactivate_alone_cannot_promote(self) -> None:
        """``deactivate`` is the state toggle verb, never the promotion verb."""
        admin = _admin_with("price_lists.view", "price_lists.deactivate")
        price_list = PriceListFactory()

        response = _login(admin).post(_set_default_url(price_list.pk))

        assert response.status_code == 403
        price_list.refresh_from_db()
        assert price_list.is_default is False

    def test_anonymous_redirects_to_login(self) -> None:
        price_list = PriceListFactory()

        response = DjangoTestClient().post(_set_default_url(price_list.pk))

        assert response.status_code == 302
        assert "login" in response["Location"]
        price_list.refresh_from_db()
        assert price_list.is_default is False


class TestPromotion:
    """A real promotion moves the flag atomically and reports it."""

    def test_promotion_redirects_to_the_list_through_prg(self) -> None:
        admin = _admin_with("price_lists.set_default")
        price_list = PriceListFactory()

        response = _login(admin).post(_set_default_url(price_list.pk))

        assert response.status_code == 302
        assert response["Location"] == reverse("pricing:admin_list")

    def test_promotion_makes_the_list_the_only_default(self) -> None:
        admin = _admin_with("price_lists.set_default")
        previous_default = PriceList.objects.get(is_default=True)
        price_list = PriceListFactory()

        _login(admin).post(_set_default_url(price_list.pk))

        price_list.refresh_from_db()
        previous_default.refresh_from_db()
        assert price_list.is_default is True
        assert previous_default.is_default is False
        assert PriceList.objects.filter(is_default=True).count() == 1

    def test_promotion_emits_two_audit_rows_with_the_actor(self) -> None:
        admin = _admin_with("price_lists.set_default")
        previous_default = PriceList.objects.get(is_default=True)
        price_list = PriceListFactory(name="Lista Tienda")

        _login(admin).post(_set_default_url(price_list.pk))

        rows = _default_audit_rows()
        assert len(rows) == 2
        assert {row.user_id for row in rows} == {admin.pk}
        by_entity = {row.entity_id: row for row in rows}
        assert by_entity[price_list.pk].old_value == "false"
        assert by_entity[price_list.pk].new_value == "true"
        assert by_entity[previous_default.pk].old_value == "true"
        assert by_entity[previous_default.pk].new_value == "false"
        assert all(row.field == "is_default" for row in rows)

    def test_promotion_reports_the_new_default(self) -> None:
        admin = _admin_with("price_lists.view", "price_lists.set_default")
        price_list = PriceListFactory(name="Lista Mayorista")

        response = _login(admin).post(_set_default_url(price_list.pk))

        assert _flash(response) == (
            'La lista "Lista Mayorista" ahora es la predeterminada.'
        )
        assert _level(response) == messages.SUCCESS

    def test_promotion_is_reflected_in_the_list_badges(self) -> None:
        """The PRG lands on the list, so the badges the Admin sees are correct."""
        admin = _admin_with(
            "price_lists.view", "price_lists.set_default", "price_lists.deactivate"
        )
        http = _login(admin)
        previous_default = PriceList.objects.get(is_default=True)
        price_list = PriceListFactory(name="Lista Norte")

        http.post(_set_default_url(price_list.pk))
        content = http.get(reverse("pricing:admin_list")).content.decode()

        promoted_row = _row_of(content, price_list.pk)
        previous_row = _row_of(content, previous_default.pk)
        # The promoted row wears the badge and can no longer be deactivated.
        assert "Predeterminada" in promoted_row
        assert "Marcar como predeterminada" not in promoted_row
        assert "La lista predeterminada no puede desactivarse" in promoted_row
        # The demoted row is a normal list again: badge gone, both entries back.
        assert "Predeterminada" not in previous_row
        assert "Marcar como predeterminada" in previous_row
        assert 'data-confirm-title="Desactivar lista de precios"' in previous_row

    def test_promotion_never_changes_the_state_or_the_quota(self) -> None:
        admin = _admin_with("price_lists.set_default")
        price_list = PriceListFactory()
        active_before = PriceList.objects.filter(is_active=True).count()

        _login(admin).post(_set_default_url(price_list.pk))

        price_list.refresh_from_db()
        assert price_list.is_active is True
        assert PriceList.objects.filter(is_active=True).count() == active_before

    def test_the_previous_default_becomes_a_normal_activatable_list(self) -> None:
        """Losing the flag is what reopens the demoted list's own options.

        The demoted list is an ordinary active list again: it offers no longer
        the "untouchable default" reason, and the state toggle accepts it (the
        default list is the only one that can never be deactivated, BR-013).
        """
        admin = _admin_with("price_lists.set_default", "price_lists.deactivate")
        http = _login(admin)
        previous_default = PriceList.objects.get(is_default=True)
        price_list = PriceListFactory()
        http.post(_set_default_url(price_list.pk))

        response = http.post(
            reverse("pricing:toggle_status", args=[previous_default.pk]),
            {"action": "deactivate", "scope": "list"},
        )

        assert response.status_code == 200
        previous_default.refresh_from_db()
        assert previous_default.is_active is False


class TestPromotionNoop:
    """Promoting the current default changes nothing and says so."""

    def test_already_default_promotion_writes_and_audits_nothing(self) -> None:
        admin = _admin_with("price_lists.set_default")
        current = PriceList.objects.get(is_default=True)

        response = _login(admin).post(_set_default_url(current.pk))

        assert response.status_code == 302
        assert response["Location"] == reverse("pricing:admin_list")
        current.refresh_from_db()
        assert current.is_default is True
        assert PriceList.objects.filter(is_default=True).count() == 1
        assert _default_audit_rows() == []

    def test_already_default_promotion_reports_no_changes(self) -> None:
        admin = _admin_with("price_lists.view", "price_lists.set_default")
        current = PriceList.objects.get(is_default=True)

        response = _login(admin).post(_set_default_url(current.pk))

        assert _flash(response) == (
            f'La lista "{current.name}" ya era la predeterminada, no hay cambios.'
        )
        assert _level(response) == messages.INFO


class TestPromotionOfInactiveList:
    """An inactive list cannot be promoted (the fallback must be usable)."""

    def test_inactive_list_is_refused_with_a_message(self) -> None:
        admin = _admin_with("price_lists.view", "price_lists.set_default")
        price_list = PriceListFactory(is_active=False)

        response = _login(admin).post(_set_default_url(price_list.pk))

        assert response.status_code == 302
        assert response["Location"] == reverse("pricing:admin_list")
        assert _flash(response) == (
            "No se puede marcar como predeterminada una lista de precios "
            "desactivada. Actívala antes de continuar."
        )

    def test_inactive_list_rejection_leaves_the_default_untouched(self) -> None:
        admin = _admin_with("price_lists.set_default")
        previous_default = PriceList.objects.get(is_default=True)
        price_list = PriceListFactory(is_active=False)

        _login(admin).post(_set_default_url(price_list.pk))

        price_list.refresh_from_db()
        previous_default.refresh_from_db()
        assert price_list.is_default is False
        assert price_list.is_active is False
        assert previous_default.is_default is True
        assert _default_audit_rows() == []

    def test_error_flash_is_rendered_as_an_error(self) -> None:
        admin = _admin_with("price_lists.view", "price_lists.set_default")
        http = _login(admin)
        price_list = PriceListFactory(is_active=False)

        response = http.post(_set_default_url(price_list.pk))

        assert _level(response) == messages.ERROR


class TestSetDefaultHttpSemantics:
    """HTTP contract: 404 for an unknown UUID, 405 for any other method."""

    def test_unknown_uuid_returns_404(self) -> None:
        admin = _admin_with("price_lists.set_default")

        response = _login(admin).post(_set_default_url(uuid4()))

        assert response.status_code == 404

    def test_get_returns_405_and_does_not_promote(self) -> None:
        admin = _admin_with("price_lists.set_default")
        price_list = PriceListFactory()

        response = _login(admin).get(_set_default_url(price_list.pk))

        assert response.status_code == 405
        price_list.refresh_from_db()
        assert price_list.is_default is False


class TestPromotionIsNeverAFragmentSwap:
    """The trigger promises a redirect, so the endpoint never answers HTML.

    A promotion changes the badges and the blocking reasons of two rows across
    the whole table; a fragment swap could not keep the rest of the page
    truthful, which is exactly why this operation uses the dialog's native-form
    mode (ADR 0009).
    """

    def test_promotion_answers_a_redirect_and_no_fragment(self) -> None:
        admin = _admin_with("price_lists.view", "price_lists.set_default")
        price_list = PriceListFactory()

        response = _login(admin).post(_set_default_url(price_list.pk))

        assert response.status_code == 302
        assert not response.content

    def test_the_trigger_of_both_screens_points_at_this_endpoint(self) -> None:
        admin = _admin_with("price_lists.view", "price_lists.set_default")
        http = _login(admin)
        price_list = PriceListFactory()
        url = _set_default_url(price_list.pk)

        list_content = http.get(reverse("pricing:admin_list")).content.decode()
        detail_content = http.get(
            reverse("pricing:detail", args=[price_list.pk])
        ).content.decode()

        assert f'data-confirm-url="{url}"' in list_content
        assert f'data-confirm-url="{url}"' in detail_content
        assert 'data-confirm-mode="form"' in list_content
        assert 'data-confirm-mode="form"' in detail_content
        assert "hx-confirm" not in list_content
        assert "window.confirm" not in list_content


def _row_of(content: str, pk: object) -> str:
    """Return the rendered ``<tr>`` of one PriceList inside a list page."""
    start = content.index(f'id="price-list-row-{pk}"')
    return content[start : content.index("</tr>", start)]
