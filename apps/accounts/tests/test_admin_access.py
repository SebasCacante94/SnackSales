"""Tests for the superuser-only Django Admin boundary (ADR 0014).

Django Admin is an operational console reserved for the technical superuser:
access requires ``is_active`` **and** ``is_superuser``, never ``is_staff``
alone. These tests pin the two seams that encode that boundary - the site's
``has_permission`` hook and the Admin login form - and prove it end to end by
walking every Admin module URL as a superuser, a non-superuser Administrator,
a Vendor, and an inactive superuser. The SnackSales catalog permissions play
no part in the Admin gate: the retired ``CatalogPermissionAdminMixin`` no
longer maps the ``ModelAdmin`` hooks, which now fall back to Django's default
model permissions (checked in the last class below).
"""

from typing import Any, cast

import pytest
from django.contrib.admin.sites import site
from django.contrib.auth.models import AnonymousUser, Permission
from django.test import Client as HttpClient
from django.test import RequestFactory
from django.urls import reverse

from apps.accounts.admin import UserAdmin
from apps.accounts.admin_site import SnackSalesAdminSite
from apps.accounts.models import User
from apps.accounts.tests.factories import AdminFactory
from apps.accounts.tests.hook_requests import request_for
from apps.audit.models import AuditLog
from apps.customers.admin import ClientAdmin
from apps.customers.models import Client
from apps.pricing.admin import PriceListAdmin, PriceListItemInline
from apps.pricing.models import PriceList
from apps.products.admin import ProductAdmin
from apps.products.models import Product
from apps.sales.models import Receipt, Sale, SaleItem

PASSWORD = "password123"

ADMIN_MODULE_URL_NAMES = (
    "admin:accounts_user_changelist",
    "admin:customers_client_changelist",
    "admin:products_product_changelist",
    "admin:pricing_pricelist_changelist",
    "admin:audit_auditlog_changelist",
)

pytestmark = pytest.mark.django_db


class TestAdminSiteIntegrity:
    """The boundary keeps the site identity and the existing registrations.

    Swapping ``django.contrib.admin`` for ``SnackSalesAdminConfig`` must not
    rename the site, change the ``admin`` namespace, drop a registration, or
    add a ``Sale``/``SaleItem``/``Receipt`` admin (ADR 0014).
    """

    def test_site_name_when_config_installed_should_stay_admin(self) -> None:
        assert site.name == "admin"

    def test_admin_url_when_config_installed_should_stay_namespaced(self) -> None:
        assert reverse("admin:index").startswith("/admin/")

    def test_catalog_models_when_admin_populates_should_be_registered(self) -> None:
        for model in (User, Client, Product, PriceList, AuditLog):
            assert model in site._registry

    def test_price_list_admin_when_registered_should_keep_item_inline(self) -> None:
        admin = cast(PriceListAdmin, site._registry[PriceList])
        assert PriceListItemInline in admin.inlines

    def test_sales_models_when_admin_populates_should_not_be_registered(self) -> None:
        for model in (Sale, SaleItem, Receipt):
            assert model not in site._registry

    def test_admin_site_url_when_configured_should_not_point_to_business_root(
        self,
    ) -> None:
        """The Admin chrome offers no "Ver sitio" link into the business shell.

        Django's built-in "View site" link targets ``site_url``, which
        defaults to ``/`` - the business site root the superuser is denied.
        The console suppresses it so no visible Admin link leaves the
        technical plane.
        """
        assert site.site_url is None


class TestSiteHasPermission:
    """``SnackSalesAdminSite.has_permission`` keys on is_active + is_superuser.

    ``is_staff`` is deliberately irrelevant: it is a Django flag, not the
    business/technical distinction, so it is never the gate.
    """

    def test_has_permission_when_active_superuser_should_be_allowed(self) -> None:
        request = RequestFactory().get("/admin/")
        request.user = cast(User, AdminFactory())
        assert SnackSalesAdminSite().has_permission(request) is True

    def test_has_permission_when_staff_non_superuser_should_be_denied(self) -> None:
        request = RequestFactory().get("/admin/")
        request.user = cast(User, AdminFactory(is_superuser=False, is_staff=True))
        assert SnackSalesAdminSite().has_permission(request) is False

    def test_has_permission_when_non_staff_non_superuser_should_be_denied(self) -> None:
        request = RequestFactory().get("/admin/")
        request.user = cast(User, AdminFactory(is_superuser=False, is_staff=False))
        assert SnackSalesAdminSite().has_permission(request) is False

    def test_has_permission_when_inactive_superuser_should_be_denied(self) -> None:
        request = RequestFactory().get("/admin/")
        request.user = cast(User, AdminFactory(is_active=False))
        assert SnackSalesAdminSite().has_permission(request) is False

    def test_has_permission_when_anonymous_should_be_denied(self) -> None:
        request = RequestFactory().get("/admin/")
        request.user = AnonymousUser()
        assert SnackSalesAdminSite().has_permission(request) is False


class TestAdminLoginBoundary:
    """The Admin login admits only active superusers (ADR 0014).

    Django's stock form only checks ``is_staff``; a staff non-superuser would
    authenticate. The custom form re-anchors the check on ``is_superuser``.
    """

    def _post_login(self, email: str, http: HttpClient) -> Any:
        return http.post(
            reverse("admin:login"),
            {
                "username": email,
                "password": PASSWORD,
                "next": reverse("admin:index"),
            },
        )

    def _assert_invalid_login(self, response: Any) -> None:
        """Assert the login form rejected the credentials as invalid_login."""
        codes = {
            error.code
            for errors in response.context["form"].errors.as_data().values()
            for error in errors
        }
        assert "invalid_login" in codes

    def test_login_when_active_superuser_should_succeed(self) -> None:
        superuser = AdminFactory()
        http = HttpClient()

        response = self._post_login(superuser.email, http)

        assert response.status_code == 302
        assert response["Location"] == reverse("admin:index")

    def test_login_when_staff_non_superuser_should_be_rejected(self) -> None:
        admin = cast(User, AdminFactory(is_superuser=False, is_staff=True))
        http = HttpClient()

        response = self._post_login(admin.email, http)

        assert response.status_code == 200
        self._assert_invalid_login(response)
        assert http.get(reverse("admin:index")).status_code == 302

    def test_login_when_vendor_should_be_rejected(self, usuario_general: User) -> None:
        http = HttpClient()

        response = self._post_login(usuario_general.email, http)

        assert response.status_code == 200
        self._assert_invalid_login(response)

    def test_login_when_inactive_superuser_should_be_rejected(self) -> None:
        superuser = cast(User, AdminFactory(is_active=False))
        http = HttpClient()

        response = self._post_login(superuser.email, http)

        assert response.status_code == 200
        self._assert_invalid_login(response)


class TestAdminModuleAccess:
    """End to end: the Admin modules serve exactly active superusers."""

    def test_admin_modules_when_actor_is_superuser_should_all_open(self) -> None:
        superuser = AdminFactory()
        http = HttpClient()
        assert http.login(email=superuser.email, password=PASSWORD)

        for name in ADMIN_MODULE_URL_NAMES:
            response = http.get(reverse(name))
            assert response.status_code == 200, (
                f"{name} returned {response.status_code}"
            )

    def test_admin_modules_when_actor_is_non_superuser_should_be_denied(
        self, administrador: User
    ) -> None:
        """A business Administrator never reaches the Admin console."""
        http = HttpClient()
        assert http.login(email=administrador.email, password=PASSWORD)

        for name in ADMIN_MODULE_URL_NAMES:
            response = http.get(reverse(name))
            assert response.status_code == 302
            assert reverse("admin:login") in response["Location"]

    def test_admin_modules_when_actor_is_vendor_should_be_denied(
        self, usuario_general: User
    ) -> None:
        http = HttpClient()
        assert http.login(email=usuario_general.email, password=PASSWORD)

        for name in (
            "admin:customers_client_changelist",
            "admin:accounts_user_changelist",
        ):
            response = http.get(reverse(name))
            assert response.status_code == 302

    def test_admin_modules_when_superuser_is_inactive_should_be_denied(self) -> None:
        superuser = cast(User, AdminFactory(is_active=False))
        http = HttpClient()
        http.force_login(superuser)

        for name in ADMIN_MODULE_URL_NAMES:
            response = http.get(reverse(name))
            assert response.status_code == 302

    def test_admin_modules_when_actor_holds_catalog_should_still_be_denied(
        self,
    ) -> None:
        """Holding the exact catalog codenames is irrelevant to the Admin gate."""
        admin = cast(User, AdminFactory(is_superuser=False))
        admin.user_permissions.add(
            *Permission.objects.filter(codename="customers.view")
        )
        http = HttpClient()
        assert http.login(email=admin.email, password=PASSWORD)

        response = http.get(reverse("admin:customers_client_changelist"))

        assert response.status_code == 302
        assert reverse("admin:login") in response["Location"]


class TestModelAdminDefaultPermissionHooks:
    """Django's default hooks govern the Admin modules; the catalog does not.

    The ``CatalogPermissionAdminMixin`` was retired (ADR 0014): the
    ``ModelAdmin`` hooks fell back to Django's default model permissions.
    These hooks are unreachable over HTTP by anyone but the superuser (the
    site boundary), so what matters is that a superuser passes every hook,
    an anonymous request is denied every hook, and holding a catalog
    codename does not open a module - the catalog is not the Admin gate.
    """

    MODEL_ADMINS = (
        (UserAdmin, User),
        (ClientAdmin, Client),
        (ProductAdmin, Product),
        (PriceListAdmin, PriceList),
    )

    def test_default_hooks_when_actor_is_superuser_should_all_pass(self) -> None:
        request = request_for(AdminFactory())
        for model_admin_cls, model in self.MODEL_ADMINS:
            modeladmin = model_admin_cls(model=model, admin_site=site)
            assert modeladmin.has_view_permission(request) is True
            assert modeladmin.has_add_permission(request) is True
            assert modeladmin.has_change_permission(request) is True
            assert modeladmin.has_delete_permission(request) is True

    def test_default_hooks_when_actor_is_anonymous_should_all_be_denied(
        self,
    ) -> None:
        anonymous = request_for(AnonymousUser())
        for model_admin_cls, model in self.MODEL_ADMINS:
            modeladmin = model_admin_cls(model=model, admin_site=site)
            assert modeladmin.has_view_permission(anonymous) is False
            assert modeladmin.has_add_permission(anonymous) is False
            assert modeladmin.has_change_permission(anonymous) is False
            assert modeladmin.has_delete_permission(anonymous) is False

    def test_default_hooks_when_actor_holds_catalog_permission_should_be_denied(
        self,
    ) -> None:
        """Holding a catalog codename does not grant an Admin module (ADR 0014)."""
        actor = cast(User, AdminFactory(is_superuser=False))
        actor.user_permissions.add(
            *Permission.objects.filter(codename="customers.view")
        )
        modeladmin = ClientAdmin(model=Client, admin_site=site)

        assert modeladmin.has_view_permission(request_for(actor)) is False
