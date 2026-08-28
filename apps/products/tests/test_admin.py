"""Tests for the products Django Admin configuration."""

import pytest
from django.contrib import admin as django_admin
from django.contrib.admin import site
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.http import HttpRequest
from django.test import RequestFactory
from django.urls import reverse

from apps.products.admin import ProductAdmin
from apps.products.models import Product
from apps.products.services import create_product

User = get_user_model()


@pytest.mark.django_db
def test_product_should_be_registered_in_admin_site() -> None:
    """Product should be registered with the admin site."""
    assert isinstance(site._registry.get(Product), ProductAdmin)


@pytest.mark.django_db
def test_delete_model_should_deactivate_not_delete() -> None:
    """Deleting via admin should soft-deactivate the product, not delete it."""
    product = create_product(name="Papas Clásicas")
    admin_instance = ProductAdmin(model=Product, admin_site=site)
    admin_instance.delete_model(HttpRequest(), product)
    product.refresh_from_db()
    assert product.is_active is False
    assert Product.objects.filter(pk=product.pk).exists()


@pytest.mark.django_db
def test_admin_change_list_should_be_reachable() -> None:
    """The admin change list for products should render for a superuser."""
    user = User.objects.create_superuser(
        email="admin@snacksales.com",
        password="s3cret-password",
        first_name="Admin",
        last_name="Dueño",
    )
    user.is_staff = True
    user.user_permissions.add(*Permission.objects.all())
    user.save()
    request = RequestFactory().get(reverse("admin:products_product_changelist"))
    request.user = user
    response = django_admin.site.admin_view(
        lambda req: ProductAdmin(model=Product, admin_site=site).changelist_view(req)
    )(request)
    assert response.status_code == 200
