"""One write-action decision for the sale buttons and the endpoints.

Ticket 01 (sales hardening) closes the gap where a detail screen could offer
Modify or Cancel to an actor whose effective permission would reject the
action. ``apps.sales.access.sale_action_decision`` is the single decision;
the detail views map it to ``can_update`` / ``can_cancel`` and the services
map the same answer to the existing permission and ownership exceptions.
``can_view_sale`` stays the separate read-scope predicate.

These tests exercise the public seams only: the decision function itself
(``all`` / ``own`` / ``not_owner`` / ``not_permitted``), the rendered screens,
the HTTP endpoints and the services. The permission sources - Group
inheritance, direct grants and explicit revokes - are exercised through the
real effective-permission engine, not stubbed.
"""

from __future__ import annotations

from typing import cast
from unittest.mock import patch

import pytest
from django.contrib.auth.models import Permission
from django.urls import reverse

from apps.accounts.models import User
from apps.accounts.permissions import has_permission
from apps.accounts.tests.factories import (
    AdministratorFactory,
    UserFactory,
    VendorFactory,
)
from apps.audit.models import AuditLog
from apps.customers.tests.factories import ClientFactory
from apps.pricing.services import add_pricelist_item
from apps.pricing.tests.factories import default_price_list
from apps.products.tests.factories import ProductFactory
from apps.sales.access import sale_action_decision
from apps.sales.exceptions import (
    SaleNotOwnedByVendorError,
    SaleOperationNotPermittedError,
)
from apps.sales.models import Sale, SaleConfirmationAttempt
from apps.sales.services import cancel_sale, modify_sale, register_sale
from apps.sales.tests.armed_cart import arm_sale_cart
from apps.sales.tests.factories import SaleFactory
from apps.sales.tests.sale_setup import modify_payload, registered_sale_for
from apps.sales.views import SESSION_CART_KEY
from tests.permissions import revoke_permission
from tests.sessions import screen_markup, signed_in_as

pytestmark = pytest.mark.django_db

CANCEL_REASON = Sale.CancellationReason.VENTA_DUPLICADA


def _grant(user: User, *codenames: str) -> User:
    """Add the named catalog permissions as direct grants on ``user``."""
    user.user_permissions.add(*Permission.objects.filter(codename__in=codenames))
    return user


def _cancel_payload() -> dict[str, str]:
    """Return a valid cancellation form submission."""
    return {"reason": CANCEL_REASON}


class TestSaleActionDecision:
    """The pure decision matrix, independent of any screen."""

    def test_decision_when_all_scope_should_allow_any_sale(self) -> None:
        """``sales.update_all`` allows any Sale, even one owned by another."""
        actor = cast(User, AdministratorFactory())
        sale = SaleFactory(vendor=cast(User, VendorFactory()))

        assert sale_action_decision(actor, sale, "update") == "all"

    def test_decision_when_own_scope_and_owner_should_allow(self) -> None:
        """``sales.update_own`` plus ownership is the Vendor's normal path."""
        actor = cast(User, VendorFactory())
        sale = SaleFactory(vendor=actor)

        assert sale_action_decision(actor, sale, "update") == "own"

    def test_decision_when_own_scope_and_foreign_sale_should_report_not_owner(
        self,
    ) -> None:
        """Owning the codename is not owning the Sale."""
        actor = cast(User, VendorFactory())
        sale = SaleFactory(vendor=cast(User, VendorFactory()))

        assert sale_action_decision(actor, sale, "update") == "not_owner"

    def test_decision_when_scope_missing_should_report_not_permitted(self) -> None:
        """No matching codename means no action, ownership notwithstanding."""
        actor = cast(User, UserFactory())
        sale = SaleFactory(vendor=actor)

        assert sale_action_decision(actor, sale, "update") == "not_permitted"

    def test_decision_when_user_inactive_should_report_not_permitted(self) -> None:
        """An inactive account holds no permission even through its Group."""
        actor = cast(User, VendorFactory(is_active=False))
        sale = SaleFactory(vendor=actor)

        assert sale_action_decision(actor, sale, "update") == "not_permitted"

    def test_decision_when_only_update_all_should_not_grant_cancel(self) -> None:
        """Holding only ``sales.update_all`` does not grant cancellation."""
        actor = cast(User, UserFactory())
        _grant(actor, "sales.update_all")
        sale = SaleFactory(vendor=cast(User, VendorFactory()))

        assert sale_action_decision(actor, sale, "update") == "all"
        assert sale_action_decision(actor, sale, "cancel") == "not_permitted"


class TestAdministratorVisibilityAndEndpoints:
    """Mixed Administrator grants cannot produce a button the endpoint denies."""

    def test_administrator_when_update_all_missing_should_hide_modify_and_forbid(
        self,
    ) -> None:
        """``sales.view_all`` alone is read access, not write access."""
        admin = cast(User, AdministratorFactory())
        revoke_permission(admin, "sales.update_all")
        assert has_permission(admin, "sales.view_all")
        assert not has_permission(admin, "sales.update_all")
        sale = registered_sale_for(cast(User, VendorFactory()))

        body = screen_markup(
            signed_in_as(admin).get(reverse("sales:admin_sale_detail", args=[sale.pk]))
        )
        assert reverse("sales:admin_modify", args=[sale.pk]) not in body

        response = signed_in_as(admin).post(
            reverse("sales:modify", args=[sale.pk]), modify_payload(sale)
        )
        assert response.status_code == 403

        with pytest.raises(SaleOperationNotPermittedError):
            modify_sale(
                sale=sale,
                actor=admin,
                items=[{"item": sale.items.get(), "product": None, "quantity": 3}],
            )

    def test_administrator_when_cancel_own_only_should_hide_cancel_on_foreign_sale(
        self,
    ) -> None:
        """The own scope never stands in for the all scope on another's Sale."""
        admin = cast(User, AdministratorFactory())
        revoke_permission(admin, "sales.cancel_all")
        _grant(admin, "sales.cancel_own")
        assert has_permission(admin, "sales.cancel_own")
        assert not has_permission(admin, "sales.cancel_all")
        sale = registered_sale_for(cast(User, VendorFactory()))

        response = signed_in_as(admin).get(
            reverse("sales:admin_sale_detail", args=[sale.pk])
        )
        body = screen_markup(response)
        assert reverse("sales:admin_cancel", args=[sale.pk]) not in body

        cancel = signed_in_as(admin).post(
            reverse("sales:admin_cancel", args=[sale.pk]), _cancel_payload()
        )
        assert cancel.status_code == 404

        with pytest.raises(SaleNotOwnedByVendorError):
            cancel_sale(sale=sale, actor=admin, reason=CANCEL_REASON)

    def test_administrator_when_update_own_only_should_hide_modify_on_foreign_sale(
        self,
    ) -> None:
        """``sales.update_own`` is checked against the Sale's ownership too."""
        actor = cast(User, UserFactory())
        _grant(actor, "sales.view_all", "sales.update_own")
        sale = registered_sale_for(cast(User, VendorFactory()))

        body = screen_markup(
            signed_in_as(actor).get(reverse("sales:admin_sale_detail", args=[sale.pk]))
        )
        assert reverse("sales:admin_modify", args=[sale.pk]) not in body

        response = signed_in_as(actor).post(
            reverse("sales:modify", args=[sale.pk]), modify_payload(sale)
        )
        assert response.status_code == 404

        with pytest.raises(SaleNotOwnedByVendorError):
            modify_sale(
                sale=sale,
                actor=actor,
                items=[{"item": sale.items.get(), "product": None, "quantity": 3}],
            )

    def test_administrator_when_full_grants_should_show_both_actions(self) -> None:
        """The normal Administrator grant keeps Modify and Cancel available."""
        admin = cast(User, AdministratorFactory())
        sale = registered_sale_for(cast(User, VendorFactory()))

        body = screen_markup(
            signed_in_as(admin).get(reverse("sales:admin_sale_detail", args=[sale.pk]))
        )

        assert reverse("sales:admin_modify", args=[sale.pk]) in body
        assert reverse("sales:admin_cancel", args=[sale.pk]) in body


class TestVendorVisibilityAndEndpoints:
    """A Vendor sees an action only on their own Sale and only with the scope."""

    def test_vendor_when_own_sale_should_show_modify_and_cancel(self) -> None:
        """The base Vendor grant keeps both actions on their own Sale."""
        vendor = cast(User, VendorFactory())
        sale = registered_sale_for(vendor)

        body = screen_markup(
            signed_in_as(vendor).get(reverse("sales:detail", args=[sale.pk]))
        )

        assert reverse("sales:modify", args=[sale.pk]) in body
        assert reverse("sales:cancel", args=[sale.pk]) in body

    def test_vendor_when_update_own_revoked_should_hide_and_forbid(self) -> None:
        """The screen and the endpoint both honour an explicit revoke (BR-010)."""
        vendor = cast(User, VendorFactory())
        sale = registered_sale_for(vendor)
        revoke_permission(vendor, "sales.update_own")
        assert not has_permission(vendor, "sales.update_own")

        body = screen_markup(
            signed_in_as(vendor).get(reverse("sales:detail", args=[sale.pk]))
        )
        assert reverse("sales:modify", args=[sale.pk]) not in body
        assert reverse("sales:cancel", args=[sale.pk]) in body

        response = signed_in_as(vendor).post(
            reverse("sales:modify", args=[sale.pk]), modify_payload(sale)
        )
        assert response.status_code == 403

        with pytest.raises(SaleOperationNotPermittedError):
            modify_sale(
                sale=sale,
                actor=vendor,
                items=[{"item": sale.items.get(), "product": None, "quantity": 3}],
            )

    def test_vendor_when_update_own_directly_granted_should_allow(self) -> None:
        """A direct ``sales.update_own`` grant works without a Group behind it."""
        vendor = cast(User, UserFactory())
        _grant(
            vendor,
            "sales.create",
            "sales.view_own",
            "sales.update_own",
        )
        sale = registered_sale_for(vendor)
        item = sale.items.get()

        body = screen_markup(
            signed_in_as(vendor).get(reverse("sales:detail", args=[sale.pk]))
        )
        assert reverse("sales:modify", args=[sale.pk]) in body

        response = signed_in_as(vendor).post(
            reverse("sales:modify", args=[sale.pk]),
            modify_payload(sale, **{f"item_qty_{item.pk}": "3"}),
        )
        assert response.status_code == 302
        sale.refresh_from_db()
        assert sale.status == Sale.Status.MODIFIED


class TestRegisterSalePermission:
    """``sales.create`` is enforced inside the service, not only at the view gate."""

    def test_register_sale_when_create_revoked_should_raise_permission_error(
        self,
    ) -> None:
        """A revoked ``sales.create`` denies the call before any write."""
        vendor = cast(User, VendorFactory())
        revoke_permission(vendor, "sales.create")
        assert not has_permission(vendor, "sales.create")
        client_obj = ClientFactory(price_list=default_price_list())
        product = ProductFactory()
        add_pricelist_item(client_obj.price_list, product, 1500)

        with pytest.raises(SaleOperationNotPermittedError) as excinfo:
            register_sale(
                actor=vendor,
                client=client_obj,
                items=[{"product": product, "quantity": 1}],
            )

        assert excinfo.value.codename == "sales.create"
        assert not Sale.objects.exists()

    def test_confirm_view_when_service_denies_create_should_answer_403(self) -> None:
        """A revocation between the view gate and the call is a 403, not a 500.

        The view gate and the service read the same effective permissions, so
        the race is simulated by denying only the service call: the request is
        otherwise a valid armed confirmation. Nothing may be registered and the
        cart stays armed, because a transient denial must be retryable.
        """
        setup = arm_sale_cart()

        with patch("apps.sales.services.has_permission", return_value=False):
            response = setup.confirm()

        assert response.status_code == 403
        assert not Sale.objects.exists()
        assert not AuditLog.objects.filter(
            action=AuditLog.Action.SALE_REGISTERED
        ).exists()
        assert SESSION_CART_KEY in setup.session
        attempt = SaleConfirmationAttempt.objects.get()
        assert attempt.status == SaleConfirmationAttempt.Status.FAILED
        assert attempt.sale_id is None
