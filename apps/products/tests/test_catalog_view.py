"""Tests for the Vendor Product catalog view (products:list).

A read-only, active-only catalog handed to any User who holds the
``products.view`` catalog permission. Vendors get a lightweight reference
list; price resolution for a Client remains exclusively a pricing+sales
concern (BR-006), so no price is rendered here.
"""

from typing import cast

import pytest
from django.contrib.auth.models import Group
from django.test import Client
from django.urls import reverse

from apps.accounts.models import User
from apps.accounts.permissions import DEFAULT_GROUP_NAME
from apps.accounts.tests.factories import UserFactory, VendorFactory
from apps.products.tests.factories import ProductFactory

PASSWORD = "password123"

pytestmark = pytest.mark.django_db


def _vendor_with_products_view() -> User:
    vendor = cast(User, VendorFactory())
    vendor.groups.add(Group.objects.get(name=DEFAULT_GROUP_NAME))
    return vendor


class TestProductCatalogView:
    def test_vendor_with_products_view_can_list_active_products(self) -> None:
        ProductFactory(name="Papas Originales")
        ProductFactory(name="Papas Inactivas", is_active=False)
        vendor = _vendor_with_products_view()

        http = Client()
        assert http.login(email=vendor.email, password=PASSWORD)

        response = http.get(reverse("products:list"))

        assert response.status_code == 200
        content = response.content.decode()
        assert "Papas Originales" in content
        assert "Papas Inactivas" not in content

    def test_vendor_without_products_view_is_forbidden(self) -> None:
        # A plain User, not a VendorFactory one: the base group grants
        # products.view, so the Vendor factory can no longer express "a user
        # who may not read the Products".
        vendor = UserFactory()

        http = Client()
        assert http.login(email=vendor.email, password=PASSWORD)

        response = http.get(reverse("products:list"))

        assert response.status_code == 403

    def test_anonymous_redirects_to_login(self) -> None:
        response = Client().get(reverse("products:list"))

        assert response.status_code == 302
        assert "login" in response["Location"]
