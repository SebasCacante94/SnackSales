"""Ownership on the shared sale surfaces.

``AdminSaleReceiptView``, ``VendorSaleReceiptView`` and
``AdminSaleDetailView`` are reachable through either scope: ``sales.view_own``
(which the ``Usuario general`` group holds) or ``sales.view_all`` (the
Administrator). Without an ownership filter any Vendor who learned or guessed
a Sale UUID could read another Vendor's receipt and detail - NIT, address,
phone and line items included - which contradicts BR-007. All three must reuse
the semantics of ``_load_sale_for_actor``: an Administrator reaches any Sale,
a Vendor only their own, and another Vendor's Sale is a 404 (never a 403,
which would confirm the UUID exists).

The same module pins two alignment fixes that ride along: the
post-confirmation screen reads "the Sale just created" and is gated on the
same ``sales.create`` as the whole selling flow - so an Administrator is
refused there - and the addable-products fragment requires ``sales.update_own``
- the permission of the modification it serves - instead of ``sales.create``.
"""

from __future__ import annotations

from typing import cast

import pytest
from django.contrib.auth.models import Group, Permission
from django.test import Client as HttpClient
from django.urls import reverse

from apps.accounts.models import User
from apps.accounts.permissions import (
    ADMINISTRATOR_GROUP_NAME,
    DEFAULT_GROUP_NAME,
)
from apps.accounts.tests.factories import UserFactory
from apps.sales.models import Sale
from apps.sales.services import modify_sale
from apps.sales.tests.factories import ReceiptFactory, SaleFactory
from apps.sales.tests.sale_setup import registered_sale_for
from tests.sessions import signed_in_as

pytestmark = pytest.mark.django_db

VENDOR_EMAIL = "vendor-owner@example.com"
OTHER_VENDOR_EMAIL = "vendor-other@example.com"
ADMIN_EMAIL = "admin-owner@example.com"


def _catalog_user(
    email: str,
    codenames: tuple[str, ...],
    *,
    group: str | None = DEFAULT_GROUP_NAME,
) -> User:
    """Return a non-superuser holding exactly ``codenames`` from the catalog.

    Not a superuser on purpose: a superuser bypasses every gate, so it proves
    nothing about the mechanism under test. ``group`` is added by name so the
    effective permissions are the real ones (``Usuario general`` also carries
    ``sales.update_own`` and ``sales.cancel_own``); pass ``None`` to model a
    User with only the listed direct grants and no group behind them.
    """
    user = cast(User, UserFactory(email=email))
    user.user_permissions.add(*Permission.objects.filter(codename__in=codenames))
    if group is not None:
        group_obj, _ = Group.objects.get_or_create(name=group)
        user.groups.add(group_obj)
    return user


def _vendor(email: str = VENDOR_EMAIL) -> User:
    """Return a base Vendor holding the ``Usuario general`` catalog set."""
    return _catalog_user(email, ("sales.create", "sales.view_own"))


def _administrator() -> User:
    """Return a non-superuser Administrator holding the ``*_all`` scope."""
    return _catalog_user(
        ADMIN_EMAIL,
        ("sales.view_all", "sales.update_all", "sales.cancel_all"),
        group=ADMINISTRATOR_GROUP_NAME,
    )


def _factory_sale_for(actor: User) -> Sale:
    """Return a persisted Sale owned by ``actor`` and its Receipt.

    Some ownership tests need a Sale whose vendor is an account that cannot
    register one through ``register_sale``: an Administrator does not hold
    ``sales.create`` (it is Vendor-only). The model factory produces that row
    directly, which is what these read-only assertions need; the service path
    is covered by ``registered_sale_for`` elsewhere.
    """
    sale = cast(Sale, SaleFactory(vendor=actor))
    ReceiptFactory(sale=sale)
    return sale


def _sale_of_other_vendor() -> Sale:
    """Return a Sale registered by a Vendor that is not the actor."""
    return registered_sale_for(_vendor(OTHER_VENDOR_EMAIL))


def _status(http: HttpClient, url_name: str, sale: Sale) -> int:
    """Return the status code ``url_name`` answers for ``sale``."""
    return http.get(reverse(url_name, args=[sale.pk])).status_code


class TestAdminSaleReceiptOwnership:
    """The receipt of another Vendor's Sale must not be readable."""

    def test_administrator_reads_own_sale_receipt(self) -> None:
        """FR-021: an Administrator reads any receipt."""
        admin = _administrator()
        sale = _factory_sale_for(admin)

        assert _status(signed_in_as(admin), "sales:admin_sale_receipt", sale) == 200

    def test_administrator_reads_another_vendors_sale_receipt(self) -> None:
        """FR-021 holds for a Sale registered by someone else."""
        admin = _administrator()
        sale = _sale_of_other_vendor()

        assert _status(signed_in_as(admin), "sales:admin_sale_receipt", sale) == 200

    def test_vendor_is_redirected_to_the_in_shell_receipt(self) -> None:
        """BUG-045: the Admin URL never renders Admin chrome for a Vendor.

        The ownership check still runs first, so this redirect only happens for
        a Sale the Vendor may read; the canonical destination keeps the mobile
        header and returns to the Vendor's own detail.
        """
        vendor = _vendor()
        sale = registered_sale_for(vendor)

        response = signed_in_as(vendor).get(
            reverse("sales:admin_sale_receipt", args=[sale.pk])
        )

        assert response.status_code == 302
        assert response["Location"] == reverse("sales:receipt", args=[sale.pk])

    def test_vendor_receipt_of_another_vendors_sale_is_404(self) -> None:
        """A guessed UUID must not reveal another Vendor's customer data."""
        vendor = _vendor()
        sale = _sale_of_other_vendor()

        assert _status(signed_in_as(vendor), "sales:admin_sale_receipt", sale) == 404

    def test_vendor_with_sales_view_cannot_evade_ownership(self) -> None:
        """Ownership is enforced by the endpoint, not by a hidden link.

        The Vendor holds ``sales.view_own`` - the exact permission that gates
        this view - so the only thing standing between them and another
        Vendor's NIT, address and phone is the ownership check itself.
        """
        vendor = _vendor()
        sale = _sale_of_other_vendor()

        response = signed_in_as(vendor).get(
            reverse("sales:admin_sale_receipt", args=[sale.pk])
        )

        assert response.status_code == 404
        assert "900" not in response.content.decode()


class TestVendorSaleReceiptOwnership:
    """The Vendor's canonical in-shell receipt has the same ownership rule."""

    def test_vendor_reads_own_sale_receipt(self) -> None:
        """The Vendor still shows their customer the receipt they issued."""
        vendor = _vendor()
        sale = registered_sale_for(vendor)

        assert _status(signed_in_as(vendor), "sales:receipt", sale) == 200

    def test_vendor_receipt_of_another_vendors_sale_is_404(self) -> None:
        """A guessed UUID must not reveal another Vendor's customer data."""
        vendor = _vendor()
        sale = _sale_of_other_vendor()

        assert _status(signed_in_as(vendor), "sales:receipt", sale) == 404

    def test_vendor_with_sales_view_cannot_evade_ownership(self) -> None:
        """Same endpoint-level enforcement on the Vendor's route.

        The route is gated by ``sales.view_own`` and then scoped by the shared
        ownership loader; a guessed UUID must not answer with someone else's
        NIT, address or phone.
        """
        vendor = _vendor()
        sale = _sale_of_other_vendor()

        response = signed_in_as(vendor).get(reverse("sales:receipt", args=[sale.pk]))

        assert response.status_code == 404
        assert "900" not in response.content.decode()


class TestAdminSaleDetailOwnership:
    """The Administrator sale detail must not leak another Vendor's Sale."""

    def test_administrator_reads_own_sale_detail(self) -> None:
        """FR-021: an Administrator reads any Sale detail."""
        admin = _administrator()
        sale = _factory_sale_for(admin)

        assert _status(signed_in_as(admin), "sales:admin_sale_detail", sale) == 200

    def test_administrator_reads_another_vendors_sale_detail(self) -> None:
        """The same leak the receipt had, closed on the detail too."""
        admin = _administrator()
        sale = _sale_of_other_vendor()

        assert _status(signed_in_as(admin), "sales:admin_sale_detail", sale) == 200

    def test_vendor_reads_own_sale_detail(self) -> None:
        """A Vendor keeps access to their own Sale through this route."""
        vendor = _vendor()
        sale = registered_sale_for(vendor)

        assert _status(signed_in_as(vendor), "sales:admin_sale_detail", sale) == 200

    def test_vendor_detail_of_another_vendors_sale_is_404(self) -> None:
        """The detail exposes more than the receipt - lines, state, history."""
        vendor = _vendor()
        sale = _sale_of_other_vendor()

        assert _status(signed_in_as(vendor), "sales:admin_sale_detail", sale) == 404

    def test_vendor_with_sales_view_cannot_evade_ownership(self) -> None:
        """Same endpoint-level enforcement as the receipt."""
        vendor = _vendor()
        sale = _sale_of_other_vendor()

        response = signed_in_as(vendor).get(
            reverse("sales:admin_sale_detail", args=[sale.pk])
        )

        assert response.status_code == 404
        assert "Papas Limón" not in response.content.decode()


class TestVendorSaleCreatedOwnership:
    """ "The Sale just created" answers ownership the same way."""

    def test_vendor_reads_own_created_sale(self) -> None:
        """The post-confirmation screen keeps working for its own Vendor."""
        vendor = _vendor()
        sale = registered_sale_for(vendor)

        assert _status(signed_in_as(vendor), "sales:created", sale) == 200

    def test_administrator_is_refused_at_the_created_screen(self) -> None:
        """An Administrator does not hold ``sales.create``.

        The post-confirmation screen is gated on the same ``sales.create`` as
        the whole selling flow, so even a Sale the Administrator registered
        cannot be reached here: the Vendor selling flow is Vendor-only.
        """
        admin = _administrator()
        sale = _factory_sale_for(admin)

        assert _status(signed_in_as(admin), "sales:created", sale) == 403

    def test_administrator_is_refused_for_another_vendors_created_sale(self) -> None:
        """The ``sales.create`` gate refuses before ownership is considered."""
        admin = _administrator()
        sale = _sale_of_other_vendor()

        assert _status(signed_in_as(admin), "sales:created", sale) == 403

    def test_vendor_created_of_another_vendors_sale_is_404(self) -> None:
        """A Vendor cannot reach the post-confirmation screen of a stranger."""
        vendor = _vendor()
        sale = _sale_of_other_vendor()

        assert _status(signed_in_as(vendor), "sales:created", sale) == 404


class TestModifyProductListGate:
    """The addable-products fragment is part of a modification, not a creation."""

    def test_loads_the_fragment_with_sales_update(self) -> None:
        """A Vendor holding ``sales.update_own`` gets the product list."""
        vendor = _catalog_user(
            "vendor-update@example.com",
            ("sales.create", "sales.view_own", "sales.update_own"),
            group=None,
        )
        sale = registered_sale_for(vendor)

        response = signed_in_as(vendor).get(
            reverse("sales:modify_products", args=[sale.pk]),
            {"search": ""},
            HTTP_HX_REQUEST="true",
        )

        assert response.status_code == 200

    def test_denies_a_vendor_without_sales_update(self) -> None:
        """``sales.view_own`` plus ``sales.create`` does not open the fragment.

        Built without any group so ``sales.update_own`` is genuinely absent -
        the ``Usuario general`` base set includes it, which would mask the gate.
        ``sales.create`` is present because the Sale has to be registered by
        this same owner first; it must not stand in for the update scope.
        """
        vendor = _catalog_user(
            "vendor-view-only@example.com",
            ("sales.create", "sales.view_own"),
            group=None,
        )
        sale = registered_sale_for(vendor)

        response = signed_in_as(vendor).get(
            reverse("sales:modify_products", args=[sale.pk]),
            {"search": ""},
            HTTP_HX_REQUEST="true",
        )

        assert response.status_code == 403

    def test_sales_create_does_not_enable_the_fragment(self) -> None:
        """``sales.create`` must not stand in for the permission it replaced.

        Pinned so nobody "fixes" a 403 by granting the wrong catalog codename:
        the operation is a modification, so its permission is ``sales.update_own``.
        """
        vendor = _catalog_user(
            "vendor-create-only@example.com",
            ("sales.view_own", "sales.create"),
            group=None,
        )
        sale = registered_sale_for(vendor)

        response = signed_in_as(vendor).get(
            reverse("sales:modify_products", args=[sale.pk]),
            {"search": ""},
            HTTP_HX_REQUEST="true",
        )

        assert response.status_code == 403

    def test_fragment_of_another_vendors_sale_is_404(self) -> None:
        """The fragment's ownership rule is the same 404 as the parent view."""
        sale = _sale_of_other_vendor()
        actor = _catalog_user(
            "vendor-update-other@example.com",
            ("sales.view_own", "sales.update_own"),
            group=None,
        )

        response = signed_in_as(actor).get(
            reverse("sales:modify_products", args=[sale.pk]),
            {"search": ""},
            HTTP_HX_REQUEST="true",
        )

        assert response.status_code == 404

    def test_administrator_keeps_access_to_any_sale(self) -> None:
        """FR-021: an Administrator may modify any Sale, fragment included."""
        admin = _administrator()
        sale = _sale_of_other_vendor()

        response = signed_in_as(admin).get(
            reverse("sales:modify_products", args=[sale.pk]),
            {"search": ""},
            HTTP_HX_REQUEST="true",
        )

        assert response.status_code == 200

    def test_full_modification_still_respects_ownership(self) -> None:
        """The parent operation is unchanged by the fragment's new gate."""
        owner = _vendor(OTHER_VENDOR_EMAIL)
        sale = registered_sale_for(owner)
        item = sale.items.get()
        actor = _catalog_user(
            "vendor-update-stranger@example.com",
            ("sales.view_own", "sales.update_own"),
            group=None,
        )

        response = signed_in_as(actor).post(
            reverse("sales:modify", args=[sale.pk]),
            {
                "version": str(sale.version),
                f"item_qty_{item.pk}": "5",
            },
        )

        assert response.status_code == 404
        sale.refresh_from_db()
        assert sale.status == Sale.Status.ACTIVE

    def test_modification_of_own_sale_succeeds_with_sales_update(self) -> None:
        """The owner holding ``sales.update_own`` can still modify.

        ``sales.create`` is also granted because this account registers its own
        Sale in setup; the assertion is about the update scope.
        """
        vendor = _catalog_user(
            "vendor-update-own@example.com",
            ("sales.create", "sales.view_own", "sales.update_own"),
            group=None,
        )
        sale = registered_sale_for(vendor)
        item = sale.items.get()

        response = signed_in_as(vendor).post(
            reverse("sales:modify", args=[sale.pk]),
            {
                "version": str(sale.version),
                f"item_qty_{item.pk}": "5",
            },
        )

        assert response.status_code == 302
        sale.refresh_from_db()
        assert sale.status == Sale.Status.MODIFIED

    def test_administrator_modifies_another_vendors_sale_through_the_service(
        self,
    ) -> None:
        """FR-021 keeps working at the service boundary too."""
        owner = _vendor(OTHER_VENDOR_EMAIL)
        sale = registered_sale_for(owner)
        admin = _administrator()
        item = sale.items.get()

        modify_sale(
            sale=sale,
            actor=admin,
            items=[{"item": item, "product": None, "quantity": 3}],
        )

        sale.refresh_from_db()
        assert sale.status == Sale.Status.MODIFIED
