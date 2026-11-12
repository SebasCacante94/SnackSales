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
from apps.customers.models import Client as Customer
from apps.customers.tests.factories import ClientFactory
from tests.markup import page_body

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

    def test_cartera_should_keep_the_sale_flow_out_of_the_directory(self) -> None:
        """The Cartera is a directory, not a second sale entry point.

        BUG-060 / UIX-060: the old Vender form posted into the sale flow's
        partial endpoint under the shell's boosted navigation, which swapped
        an empty page. Even a User who may register Sales starts one from
        Nueva venta, never from here.
        """
        customer = cast(Customer, ClientFactory(business_name="Tienda Mixta"))
        vendor = _vendor_with("customers.view")
        vendor.user_permissions.add(*Permission.objects.filter(codename="sales.create"))

        http = Client()
        assert http.login(email=vendor.email, password=PASSWORD)

        content = http.get(reverse("customers:list")).content.decode()

        select_url = reverse("sales:select_client", kwargs={"pk": customer.pk})
        assert select_url not in content
        assert ">Vender</button>" not in content

    def test_search_should_filter_reactively_without_a_search_button(self) -> None:
        """The directory uses the same live-search interaction as Nueva venta."""
        vendor = _vendor_with("customers.view")

        http = Client()
        assert http.login(email=vendor.email, password=PASSWORD)

        content = http.get(reverse("customers:list")).content.decode()

        assert f'hx-get="{reverse("customers:list")}"' in content
        assert 'hx-target="#client-results"' in content
        assert 'hx-select="#client-results"' in content
        assert 'hx-swap="outerHTML"' in content
        assert 'hx-trigger="input changed delay:300ms, search, submit"' in content
        assert 'id="client-results"' in content
        assert 'placeholder="Buscar por nombre, código o zona..."' in content
        assert ">Buscar</button>" not in content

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

    def test_search_matches_address_municipality_and_department(self) -> None:
        """The "zona" placeholder is backed by the route's location fields."""
        ClientFactory(
            business_name="Tienda Ubicada",
            address="Calle 37c #12b45",
            municipality="SANTA ROSA DE CABAL",
            department="RISARALDA",
        )
        ClientFactory(
            business_name="Tienda Lejana",
            address="Carrera 1 # 2-3",
            municipality="BOGOTÁ",
            department="CUNDINAMARCA",
        )
        vendor = _vendor_with("customers.view")

        http = Client()
        assert http.login(email=vendor.email, password=PASSWORD)

        for token in ("37c", "santa rosa", "risaralda"):
            content = http.get(reverse("customers:list"), {"q": token}).content.decode()
            assert "Tienda Ubicada" in content, token
            assert "Tienda Lejana" not in content, token

    def test_search_should_not_match_nit(self) -> None:
        """NIT stays outside the Vendor cartera search by ADR 0007."""
        ClientFactory(business_name="Tienda Fiscal", nit="9001234568")
        vendor = _vendor_with("customers.view")

        http = Client()
        assert http.login(email=vendor.email, password=PASSWORD)

        content = http.get(
            reverse("customers:list"), {"q": "9001234568"}
        ).content.decode()

        assert "Tienda Fiscal" not in content

    def test_directory_card_should_show_the_full_contact_sheet(self) -> None:
        """Cartera is the rich directory: identity, location, notes and call."""
        client_obj = cast(
            Customer,
            ClientFactory(
                business_name="Fresan",
                code="CLI-02",
                first_name="Jhon",
                second_name="Fredy",
                first_last_name="Cacante",
                second_last_name="Mora",
                address="Calle 37c #12b45",
                municipality="SANTA ROSA DE CABAL",
                department="RISARALDA",
                phone="+573147162295",
                contact_info="Tienda esquina, atender en horas de la mañana",
                nit="9001234568",
            ),
        )
        vendor = _vendor_with("customers.view")

        http = Client()
        assert http.login(email=vendor.email, password=PASSWORD)

        content = http.get(reverse("customers:list")).content.decode()

        assert f'data-client-card="{client_obj.pk}"' in content
        assert "Fresan" in content
        assert "CLI-02" in content
        assert "NIT: 900.123.456-8" in content
        assert "Jhon Fredy Cacante Mora" in content
        assert "Calle 37c #12b45 · Santa Rosa de Cabal, Risaralda" in content
        assert "Tienda esquina, atender en horas de la mañana" in content
        assert "Llamar al +57 3147162295" in content
        assert f'href="tel:{client_obj.phone}"' in content

    def test_directory_card_should_omit_every_empty_optional_field(self) -> None:
        """Missing code, NIT, location, notes and phone leave no empty shell."""
        ClientFactory(
            business_name="Tienda Minimal",
            first_name="Ana",
            first_last_name="Diaz",
            code="",
            nit="",
            address="",
            municipality="",
            department="",
            contact_info="",
            phone="",
        )
        vendor = _vendor_with("customers.view")

        http = Client()
        assert http.login(email=vendor.email, password=PASSWORD)

        body = page_body(http.get(reverse("customers:list")).content.decode())

        assert "Tienda Minimal" in body
        assert "Ana Diaz" in body
        assert "NIT" not in body
        assert "Llamar al" not in body
        assert "tel:" not in body

    def test_client_without_phone_should_render_no_call_link(self) -> None:
        """The directory action exists only when there is a number to call."""
        ClientFactory(business_name="Tienda Sin Telefono", phone="")
        vendor = _vendor_with("customers.view")

        http = Client()
        assert http.login(email=vendor.email, password=PASSWORD)

        content = http.get(reverse("customers:list")).content.decode()

        assert "Tienda Sin Telefono" in content
        assert "tel:" not in content
