"""Tests for the products Django Admin configuration."""

import pytest
from django.contrib import admin as django_admin
from django.contrib.admin import site
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.http import HttpRequest
from django.test import RequestFactory
from django.urls import reverse

from apps.products.admin import ProductAdmin, activate_selected, deactivate_selected
from apps.products.models import Product
from apps.products.services import activate_product, create_product, deactivate_product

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


@pytest.mark.django_db
def test_actions_should_expose_deactivate_and_hide_delete_selected() -> None:
    """The bulk deactivation action replaces the physical delete action."""
    user = User.objects.create_superuser(
        email="admin@snacksales.com",
        password="s3cret-password",
        first_name="Admin",
        last_name="Dueño",
    )
    user.user_permissions.add(*Permission.objects.all())
    admin_instance = ProductAdmin(model=Product, admin_site=site)
    request = HttpRequest()
    request.user = user
    actions = admin_instance.get_actions(request)
    assert "deactivate_selected" in actions
    assert "activate_selected" in actions
    assert "delete_selected" not in actions


@pytest.mark.django_db
def test_deactivate_selected_action_should_deactivate_all_selected() -> None:
    """The bulk action deactivates every selected product, not deletes them."""
    product_a = create_product(name="Papas A")
    product_b = create_product(name="Papas B")
    queryset = Product.objects.filter(pk__in=[product_a.pk, product_b.pk])
    admin_instance = ProductAdmin(model=Product, admin_site=site)
    deactivate_selected(admin_instance, HttpRequest(), queryset)
    product_a.refresh_from_db()
    product_b.refresh_from_db()
    assert product_a.is_active is False
    assert product_b.is_active is False
    assert Product.objects.filter(pk__in=[product_a.pk, product_b.pk]).count() == 2


@pytest.mark.django_db
def test_delete_queryset_should_deactivate_all_without_physical_delete() -> None:
    """The bulk delete route deactivates all products and preserves rows/UUIDs."""
    product_a = create_product(name="Papas A")
    product_b = create_product(name="Papas B")
    original_ids = {product_a.pk, product_b.pk}
    admin_instance = ProductAdmin(model=Product, admin_site=site)
    admin_instance.delete_queryset(
        HttpRequest(), Product.objects.filter(pk__in=original_ids)
    )
    product_a.refresh_from_db()
    product_b.refresh_from_db()
    assert product_a.is_active is False
    assert product_b.is_active is False
    persisted_ids = set(
        Product.objects.filter(pk__in=original_ids).values_list("id", flat=True)
    )
    assert persisted_ids == original_ids


@pytest.mark.django_db
def test_delete_model_should_preserve_uuid() -> None:
    """Individual admin delete must keep the product's UUID intact."""
    product = create_product(name="Papas Clásicas")
    original_id = product.pk
    admin_instance = ProductAdmin(model=Product, admin_site=site)
    admin_instance.delete_model(HttpRequest(), product)
    product.refresh_from_db()
    assert product.pk == original_id


@pytest.mark.django_db
def test_deactivated_product_can_be_reactivated() -> None:
    """Deactivation is reversible via the activate_product service."""
    product = create_product(name="Papas Clásicas")
    deactivate_product(product)
    product.refresh_from_db()
    assert product.is_active is False
    activate_product(product)
    product.refresh_from_db()
    assert product.is_active is True


@pytest.mark.django_db
def test_activate_selected_action_should_reactivate_all_selected() -> None:
    """The bulk activate action reactivates every selected inactive product."""
    product_a = create_product(name="Papas A")
    product_b = create_product(name="Papas B")
    deactivate_product(product_a)
    deactivate_product(product_b)
    queryset = Product.objects.filter(pk__in=[product_a.pk, product_b.pk])
    admin_instance = ProductAdmin(model=Product, admin_site=site)
    activate_selected(admin_instance, HttpRequest(), queryset)
    product_a.refresh_from_db()
    product_b.refresh_from_db()
    assert product_a.is_active is True
    assert product_b.is_active is True
    assert Product.objects.filter(pk__in=[product_a.pk, product_b.pk]).count() == 2
