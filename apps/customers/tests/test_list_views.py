"""Tests for the Vendor Cartera de clientes view (customers:list).

A read-only, active-only searchable list handed to any User who holds the
``customers.view`` catalog permission. Reuses the existing quick-sale POST
endpoint (``sales:select_client``) when the User also holds ``sales.create``,
so the cartera never reimplements the sale flow's business rules.
"""

from typing import cast

import pytest
from django.contrib.auth.models import Group, Permission
from django.test import Client
from django.urls import reverse

from apps.accounts.models import User
from apps.accounts.permissions import DEFAULT_GROUP_NAME
from apps.accounts.tests.factories import UserFactory, VendorFactory
from apps.customers.tests.factories import ClientFactory

PASSWORD = "password123"

pytestmark = pytest.mark.django_db


def _vendor_with(codename: str) -> User:
    vendor = cast(User, VendorFactory())
    vendor.user_permissions.add(*Permission.objects.filter(codename=codename))
    return vendor


class TestClientListView:
    def test_vendor_with_customers_view_can_list_active_clients(self) -> None:
        ClientFactory(business_name="Tienda La Esquina")
        ClientFactory(business_name="Tienda Inactiva", is_active=False)
        vendor = _vendor_with("customers.view")

        http = Client()
        assert http.login(email=vendor.email, password=PASSWORD)

        response = http.get(reverse("customers:list"))

        assert response.status_code == 200
        content = response.content.decode()
        assert "La Esquina" in content
        assert "Inactiva" not in content

    def test_vendor_through_usuario_general_group_can_list(self) -> None:
        ClientFactory(business_name="Tienda Del Grupo")
        vendor = VendorFactory()
        vendor.groups.add(Group.objects.get(name=DEFAULT_GROUP_NAME))

        http = Client()
        assert http.login(email=vendor.email, password=PASSWORD)

        response = http.get(reverse("customers:list"))

        assert response.status_code == 200
        assert "Tienda Del Grupo" in response.content.decode()

    def test_vendor_without_customers_view_is_forbidden(self) -> None:
        # A plain User, not a VendorFactory one: the base group grants
        # customers.view, so the Vendor factory can no longer express "a user
        # who may not read the Clients".
        vendor = UserFactory()

        http = Client()
        assert http.login(email=vendor.email, password=PASSWORD)

        response = http.get(reverse("customers:list"))

        assert response.status_code == 403

    def test_anonymous_redirects_to_login(self) -> None:
        response = Client().get(reverse("customers:list"))

        assert response.status_code == 302
        assert "login" in response["Location"]

    def test_quick_sale_button_shown_only_with_sales_create(self) -> None:
        # Granted one codename at a time on a plain User, so the two halves of
        # the permission gate are tested independently: customers.view alone
        # must not surface the quick-sale button.
        customer = ClientFactory(business_name="Tienda Mixta")
        vendor = UserFactory()
        vendor.user_permissions.add(
            *Permission.objects.filter(codename="customers.view")
        )

        http = Client()
        assert http.login(email=vendor.email, password=PASSWORD)

        response = http.get(reverse("customers:list"))
        url = reverse("sales:select_client", kwargs={"pk": customer.pk})

        assert url not in response.content.decode()

        vendor.user_permissions.add(*Permission.objects.filter(codename="sales.create"))
        response = http.get(reverse("customers:list"))

        assert response.status_code == 200
        assert url in response.content.decode()

    def test_only_active_clients_are_searchable(self) -> None:
        ClientFactory(business_name="Tienda Fiel")
        ClientFactory(business_name="Tienda Ignorada", is_active=False)
        vendor = _vendor_with("customers.view")

        http = Client()
        assert http.login(email=vendor.email, password=PASSWORD)

        response = http.get(reverse("customers:list"), {"q": "Tienda"})

        content = response.content.decode()
        assert "Tienda Fiel" in content
        assert "Ignorada" not in content

    def test_search_filters_by_business_name(self) -> None:
        ClientFactory(business_name="Minimarket El Sol")
        ClientFactory(business_name="Tienda Luna")
        vendor = _vendor_with("customers.view")

        http = Client()
        assert http.login(email=vendor.email, password=PASSWORD)

        response = http.get(reverse("customers:list"), {"q": "sol"})

        content = response.content.decode()
        assert "Minimarket El Sol" in content
        assert "Tienda Luna" not in content

    def test_search_matches_second_name_and_second_last_name(self) -> None:
        ClientFactory(
            business_name="Tienda La Familia",
            first_name="Juan",
            second_name="Carlos",
            first_last_name="Pérez",
            second_last_name="Gómez",
        )
        vendor = _vendor_with("customers.view")

        http = Client()
        assert http.login(email=vendor.email, password=PASSWORD)

        for token in ("Carlos", "Gómez"):
            response = http.get(reverse("customers:list"), {"q": token})
            assert "Tienda La Familia" in response.content.decode(), token

    def test_search_matches_full_owner_name_tokens(self) -> None:
        """Several tokens must all match (AND), each in at least one name field."""
        ClientFactory(
            business_name="Tienda Del Don",
            first_name="Juan",
            second_name="Carlos",
            first_last_name="Pérez",
            second_last_name="Gómez",
        )
        vendor = _vendor_with("customers.view")

        http = Client()
        assert http.login(email=vendor.email, password=PASSWORD)

        matching = http.get(reverse("customers:list"), {"q": "Juan Carlos"})
        assert "Tienda Del Don" in matching.content.decode()

        unrelated = http.get(reverse("customers:list"), {"q": "Juan García"})
        assert "Tienda Del Don" not in unrelated.content.decode()

    def test_search_requires_all_tokens_in_the_same_client(self) -> None:
        """Tokens combine with AND: two partial matches must not pair up."""
        ClientFactory(business_name="Tienda Uno", first_name="Juan")
        ClientFactory(
            business_name="Tienda Dos",
            first_name="Ernesto",
            first_last_name="Mora",
        )
        vendor = _vendor_with("customers.view")

        http = Client()
        assert http.login(email=vendor.email, password=PASSWORD)

        response = http.get(reverse("customers:list"), {"q": "Juan Carlos"})
        content = response.content.decode()
        assert "Tienda Uno" not in content
        assert "Tienda Dos" not in content

    def test_search_matches_code(self) -> None:
        ClientFactory(business_name="Tienda Con Codigo", code="C-0001")
        vendor = _vendor_with("customers.view")

        http = Client()
        assert http.login(email=vendor.email, password=PASSWORD)

        response = http.get(reverse("customers:list"), {"q": "c-0001"})
        assert "Tienda Con Codigo" in response.content.decode()

    def test_list_shows_address_municipality_and_contact(self) -> None:
        ClientFactory(
            business_name="Tienda La Esquina",
            address="Calle 10 # 5-30",
            municipality="Centro",
            phone="3101234567",
            contact_info="Doña Ana",
        )
        vendor = _vendor_with("customers.view")

        http = Client()
        assert http.login(email=vendor.email, password=PASSWORD)

        content = http.get(reverse("customers:list")).content.decode()
        assert "Calle 10 # 5-30" in content
        assert "Centro" in content
        assert "3101234567" in content
        assert "Doña Ana" in content
