"""Tests that Django Admin modules gate on the SnackSales catalog permissions.

The Administrador Group holds every Ticket 12 catalog codename, but the
Admin modules (Usuarios, Clientes, Productos, Listas de precios) were gated
on Django's auto-generated per-model permissions, so a non-superuser
Administrator could never open them (issue 13 hardening). Every module now
maps its four permission hooks onto catalog codenames via
``CatalogPermissionAdminMixin``; these tests prove the full effective-
permission semantics: revoke-wins overrides, direct grants, role-less
staff, non-staff denial, superuser bypass, and anonymous denial.
"""

from typing import Any, cast

import pytest
from django.contrib.admin.sites import site
from django.contrib.auth.models import AnonymousUser, Permission
from django.http import HttpRequest
from django.test import Client as HttpClient
from django.urls import reverse

from apps.accounts.admin import UserAdmin
from apps.accounts.models import User, UserPermissionOverride
from apps.accounts.permissions import has_permission
from apps.accounts.tests.factories import AdminFactory
from apps.customers.admin import ClientAdmin
from apps.customers.models import Client
from apps.pricing.admin import PriceListAdmin
from apps.pricing.models import PriceList
from apps.products.admin import ProductAdmin
from apps.products.models import Product

PASSWORD = "password123"

SIX_MODULE_URL_NAMES = (
    "admin:accounts_user_changelist",
    "admin:customers_client_changelist",
    "admin:products_product_changelist",
    "admin:pricing_pricelist_changelist",
    "sales:admin_sales_list",
    "admin:audit_auditlog_changelist",
)

pytestmark = pytest.mark.django_db


def _request_for(user: Any) -> HttpRequest:
    """Return a bare HttpRequest bound to ``user`` for exercising hooks."""
    request = HttpRequest()
    request.user = user
    return request


def _assert_module_not_served(response: Any) -> None:
    """Assert an Admin module is unreachable (redirect to admin login or 403)."""
    assert response.status_code in (302, 403)


def _module_status(http: HttpClient, url_name: str) -> int:
    """GET an admin module URL and return its status code."""
    return http.get(reverse(url_name)).status_code


class TestAdminModuleAccess:
    """End-to-end: the six modules serve exactly those who hold the catalog."""

    def test_administrador_can_open_all_six_modules(self, administrador: User) -> None:
        http = HttpClient()
        assert http.login(email=administrador.email, password=PASSWORD)

        for name in SIX_MODULE_URL_NAMES:
            response = http.get(reverse(name))
            assert response.status_code == 200, (
                f"{name} returned {response.status_code}"
            )

    def test_superuser_can_open_all_six_modules(self) -> None:
        admin = AdminFactory()
        http = HttpClient()
        assert http.login(email=admin.email, password=PASSWORD)

        for name in SIX_MODULE_URL_NAMES:
            response = http.get(reverse(name))
            assert response.status_code == 200, (
                f"{name} returned {response.status_code}"
            )

    def test_revoked_catalog_permission_blocks_the_module(
        self, administrador: User
    ) -> None:
        """Revoking the module's codenames wins over the Group grants (BR-010)."""
        for codename in (
            "price_lists.view",
            "price_lists.create",
            "price_lists.update",
            "price_lists.deactivate",
        ):
            UserPermissionOverride.objects.create(
                user=administrador,
                permission=Permission.objects.get(codename=codename),
            )
        assert has_permission(administrador, "price_lists.view") is False

        http = HttpClient()
        assert http.login(email=administrador.email, password=PASSWORD)

        assert _module_status(http, "admin:pricing_pricelist_changelist") in (302, 403)
        assert _module_status(http, "admin:accounts_user_changelist") == 200

    def test_regrant_clears_revoke_and_restores_module_access(
        self, administrador: User
    ) -> None:
        """Removing the revoke override restores the inherited Group grant.

        The write-path services only manage General Users, so the restore is
        expressed directly against ``UserPermissionOverride`` - the group
        already grants ``price_lists.view``, so once the revoke is gone the
        module opens again.
        """
        UserPermissionOverride.objects.create(
            user=administrador,
            permission=Permission.objects.get(codename="price_lists.view"),
        )
        assert has_permission(administrador, "price_lists.view") is False
        UserPermissionOverride.objects.filter(
            user=administrador, permission__codename="price_lists.view"
        ).delete()
        assert has_permission(administrador, "price_lists.view") is True

        http = HttpClient()
        assert http.login(email=administrador.email, password=PASSWORD)
        assert _module_status(http, "admin:pricing_pricelist_changelist") == 200

    def test_single_direct_grant_opens_only_the_granted_module(self) -> None:
        admin = cast(User, AdminFactory(is_superuser=False))
        admin.user_permissions.add(
            *Permission.objects.filter(codename="customers.view")
        )

        http = HttpClient()
        assert http.login(email=admin.email, password=PASSWORD)

        assert _module_status(http, "admin:customers_client_changelist") == 200
        assert _module_status(http, "admin:products_product_changelist") == 403

    def test_usuario_general_denied_admin_modules(self, usuario_general: User) -> None:
        http = HttpClient()
        assert http.login(email=usuario_general.email, password=PASSWORD)

        _assert_module_not_served(
            http.get(reverse("admin:customers_client_changelist"))
        )
        _assert_module_not_served(http.get(reverse("admin:accounts_user_changelist")))


class TestCatalogPermissionHookMapping:
    """Direct checks that the four Admin hooks map onto catalog codenames."""

    def test_user_admin_hooks_map_to_users_codenames(self) -> None:
        viewer = cast(User, AdminFactory(is_superuser=False))
        viewer.user_permissions.add(*Permission.objects.filter(codename="users.view"))
        admin = UserAdmin(model=User, admin_site=site)
        request = _request_for(viewer)

        assert admin.has_view_permission(request) is True
        assert admin.has_add_permission(request) is False
        assert admin.has_change_permission(request) is False
        assert admin.has_delete_permission(request) is False

    def test_user_admin_delete_maps_to_users_deactivate(self) -> None:
        """users.delete does not exist; the delete hook uses users.deactivate."""
        deactivator = cast(User, AdminFactory(is_superuser=False))
        deactivator.user_permissions.add(
            *Permission.objects.filter(codename="users.deactivate")
        )
        admin = UserAdmin(model=User, admin_site=site)
        request = _request_for(deactivator)

        assert admin.has_delete_permission(request) is True
        assert admin.has_view_permission(request) is False

    def test_client_admin_hooks_map_to_customers_codenames(self) -> None:
        creator = cast(User, AdminFactory(is_superuser=False))
        creator.user_permissions.add(
            *Permission.objects.filter(codename="customers.create")
        )
        admin = ClientAdmin(model=Client, admin_site=site)
        request = _request_for(creator)

        assert admin.has_add_permission(request) is True
        assert admin.has_view_permission(request) is False

    def test_price_list_delete_requires_catalog_codename(self) -> None:
        viewer = cast(User, AdminFactory(is_superuser=False))
        viewer.user_permissions.add(
            *Permission.objects.filter(codename="price_lists.view")
        )
        admin = PriceListAdmin(model=PriceList, admin_site=site)

        assert admin.has_delete_permission(_request_for(viewer)) is False

        deleter = cast(User, AdminFactory(is_superuser=False))
        deleter.user_permissions.add(
            *Permission.objects.filter(codename="price_lists.deactivate")
        )
        assert admin.has_delete_permission(_request_for(deleter)) is True

    def test_product_admin_hooks_map_to_products_codenames(self) -> None:
        editor = cast(User, AdminFactory(is_superuser=False))
        editor.user_permissions.add(
            *Permission.objects.filter(codename="products.update")
        )
        admin = ProductAdmin(model=Product, admin_site=site)

        assert admin.has_change_permission(_request_for(editor)) is True
        assert admin.has_view_permission(_request_for(editor)) is False

    def test_superuser_bypasses_every_hook(self) -> None:
        superuser = AdminFactory()
        for modeladmin in (
            UserAdmin(model=User, admin_site=site),
            ClientAdmin(model=Client, admin_site=site),
            ProductAdmin(model=Product, admin_site=site),
            PriceListAdmin(model=PriceList, admin_site=site),
        ):
            request = _request_for(superuser)
            assert modeladmin.has_view_permission(request) is True
            assert modeladmin.has_add_permission(request) is True
            assert modeladmin.has_change_permission(request) is True
            assert modeladmin.has_delete_permission(request) is True

    def test_anonymous_user_has_no_admin_permission(self) -> None:
        anonymous = _request_for(AnonymousUser())
        for modeladmin in (
            UserAdmin(model=User, admin_site=site),
            ClientAdmin(model=Client, admin_site=site),
            ProductAdmin(model=Product, admin_site=site),
            PriceListAdmin(model=PriceList, admin_site=site),
        ):
            assert modeladmin.has_view_permission(anonymous) is False
            assert modeladmin.has_add_permission(anonymous) is False
            assert modeladmin.has_change_permission(anonymous) is False
            assert modeladmin.has_delete_permission(anonymous) is False
