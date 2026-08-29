"""Tests for the pricing Django Admin configuration."""

import pytest
from django.contrib import admin as django_admin
from django.contrib.admin import site
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.http import HttpRequest
from django.test import RequestFactory
from django.urls import reverse

from apps.customers.models import Client
from apps.pricing.admin import (
    PriceListAdmin,
    PriceListForm,
    PriceListItemInline,
    PriceListItemInlineForm,
    mark_as_default,
)
from apps.pricing.models import PriceList
from apps.pricing.services import add_pricelist_item, create_pricelist
from apps.products.models import Product

User = get_user_model()


@pytest.mark.django_db
def test_pricelist_should_be_registered_in_admin_site() -> None:
    """PriceList should be registered with the admin site."""
    assert isinstance(site._registry.get(PriceList), PriceListAdmin)


@pytest.mark.django_db
def test_inline_should_be_configured_on_pricelist_admin() -> None:
    """PriceListAdmin should expose the PriceListItem inline for editing prices."""
    assert PriceListItemInline in PriceListAdmin.inlines


@pytest.mark.django_db
def test_admin_change_list_should_be_reachable() -> None:
    """The admin change list for price lists should render for a superuser."""
    user = User.objects.create_superuser(
        email="admin@snacksales.com",
        password="s3cret-password",
        first_name="Admin",
        last_name="Dueño",
    )
    user.is_staff = True
    user.user_permissions.add(*Permission.objects.all())
    user.save()
    request = RequestFactory().get(reverse("admin:pricing_pricelist_changelist"))
    request.user = user
    response = django_admin.site.admin_view(
        lambda req: PriceListAdmin(model=PriceList, admin_site=site).changelist_view(
            req
        )
    )(request)
    assert response.status_code == 200


@pytest.mark.django_db
def test_mark_as_default_action_should_promote_and_unset_previous() -> None:
    """The admin action unsets the previous default via the service."""
    first = create_pricelist(name="Lista A", is_default=True)
    second = create_pricelist(name="Lista B")
    queryset = PriceList.objects.filter(pk=second.pk)
    admin_instance = PriceListAdmin(model=PriceList, admin_site=site)
    mark_as_default(admin_instance, HttpRequest(), queryset)
    first.refresh_from_db()
    second.refresh_from_db()
    assert second.is_default is True
    assert first.is_default is False
    assert PriceList.objects.filter(is_default=True).count() == 1


@pytest.mark.django_db
def test_assigned_clients_should_count_clients_on_list() -> None:
    """assigned_clients should return the number of Clients on each list."""
    price_list = create_pricelist(name="Lista A")
    Client.objects.create(name="Tienda 1", price_list=price_list)
    Client.objects.create(name="Tienda 2", price_list=price_list)
    admin_instance = PriceListAdmin(model=PriceList, admin_site=site)
    assert admin_instance.assigned_clients(price_list) == 2


@pytest.mark.django_db
def test_is_default_should_be_readonly_in_form() -> None:
    """The default flag should not be editable directly from the change form."""
    admin_instance = PriceListAdmin(model=PriceList, admin_site=site)
    assert "is_default" in admin_instance.get_readonly_fields(HttpRequest(), None)


@pytest.mark.django_db
def test_duplicate_item_in_inline_form_should_raise_friendly_error() -> None:
    """The inline form rejects duplicate (price_list, product) with a domain error."""
    price_list = create_pricelist(name="Lista A")
    product = Product.objects.create(name="Papas Limón")
    add_pricelist_item(price_list, product, "1500.00")
    form = PriceListItemInlineForm(
        data={
            "price_list": str(price_list.pk),
            "product": str(product.pk),
            "price": "2000.00",
        }
    )
    assert form.is_valid() is False
    assert form.non_field_errors()


@pytest.mark.django_db
def test_save_model_when_adding_should_route_through_create_pricelist() -> None:
    """Creating via admin save_model should call the create_pricelist service."""
    admin_instance = PriceListAdmin(model=PriceList, admin_site=site)
    obj = PriceList(name="Lista Nueva")
    form = PriceListForm(data={"name": "Lista Nueva", "code": "", "is_default": False})
    admin_instance.save_model(HttpRequest(), obj, form, change=False)
    assert obj.pk is not None
    assert PriceList.objects.filter(pk=obj.pk, name="Lista Nueva").exists()
