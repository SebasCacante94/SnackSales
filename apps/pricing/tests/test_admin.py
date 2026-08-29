"""Tests for the pricing Django Admin configuration."""

import re
from typing import Any

import pytest
from django.contrib import admin as django_admin
from django.contrib import messages
from django.contrib.admin import site
from django.contrib.auth.models import Permission
from django.contrib.messages import get_messages
from django.contrib.messages.storage.fallback import FallbackStorage
from django.forms import IntegerField
from django.forms.models import BaseInlineFormSet, inlineformset_factory
from django.http import HttpRequest
from django.test import Client as AdminClient
from django.test import RequestFactory
from django.urls import reverse

from apps.accounts.models import User
from apps.customers.models import Client
from apps.pricing.admin import (
    PriceListAdmin,
    PriceListForm,
    PriceListItemInline,
    PriceListItemInlineForm,
    mark_as_default,
)
from apps.pricing.models import (
    DEFAULT_PRICELIST_NAME,
    MIN_PRICE,
    PriceList,
    PriceListItem,
)
from apps.pricing.services import add_pricelist_item, create_pricelist
from apps.products.models import Product


def _make_superuser() -> User:
    """Return a staff superuser able to reach admin views."""
    user = User.objects.create_superuser(
        email="admin@snacksales.com",
        password="s3cret-password",
        first_name="Admin",
        last_name="Dueño",
    )
    user.is_staff = True
    user.user_permissions.add(*Permission.objects.all())
    user.save()
    return user


def _management_fields(client: AdminClient, url: str) -> dict[str, str]:
    """Extract the inline formset management-form values from the add page."""
    response = client.get(url)
    assert response.status_code == 200
    content = response.content.decode()
    fields: dict[str, str] = {}
    total_match = re.search(r'name="([^"]*-TOTAL_FORMS)" value="([^"]*)"', content)
    assert total_match, "no inline management form found on the add page"
    prefix = total_match.group(1)[: -len("-TOTAL_FORMS")]
    for suffix in ("TOTAL_FORMS", "INITIAL_FORMS", "MIN_NUM_FORMS", "MAX_NUM_FORMS"):
        field = f"{prefix}-{suffix}"
        match = re.search(rf'name="{re.escape(field)}" value="([^"]*)"', content)
        assert match, field
        fields[field] = match.group(1)
    return fields


def _make_admin() -> PriceListAdmin:
    """Return a PriceListAdmin instance for exercising admin methods."""
    return PriceListAdmin(model=PriceList, admin_site=site)


def _make_request() -> HttpRequest:
    """Return a GET request with a fallback messages storage attached."""
    request = RequestFactory().get(reverse("admin:pricing_pricelist_changelist"))
    request.session = "session"  # type: ignore[assignment]  # test-only fake
    request._messages = FallbackStorage(request)  # type: ignore[attr-defined]
    return request


def _inline_formset_class(**kwargs: Any) -> type[BaseInlineFormSet]:  # type: ignore[type-arg]
    """Build an inline formset class matching the PriceListItemInline config."""
    defaults: dict[str, Any] = {
        "form": PriceListItemInlineForm,
        "fields": ("product", "price"),
        "extra": 2,
        "can_delete": True,
    }
    defaults.update(kwargs)
    return inlineformset_factory(PriceList, PriceListItem, **defaults)


def _formset_data(prefix: str, rows: list[dict[str, Any]]) -> dict[str, str]:
    """Build the management-form + row data dict for an inline formset."""
    initial = sum(1 for r in rows if "id" in r)
    data: dict[str, str] = {
        f"{prefix}-TOTAL_FORMS": str(len(rows)),
        f"{prefix}-INITIAL_FORMS": str(initial),
        f"{prefix}-MIN_NUM_FORMS": "0",
        f"{prefix}-MAX_NUM_FORMS": "1000",
    }
    for i, row in enumerate(rows):
        data[f"{prefix}-{i}-product"] = str(row["product"])
        data[f"{prefix}-{i}-price"] = str(row["price"])
        if "id" in row:
            data[f"{prefix}-{i}-id"] = str(row["id"])
    return data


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
def test_is_default_should_be_readonly_in_admin() -> None:
    """The default flag should not be editable directly from the change form."""
    assert "is_default" in _make_admin().get_readonly_fields(HttpRequest(), None)


@pytest.mark.django_db
def test_is_default_should_not_be_editable_form_field() -> None:
    """is_default must not be an editable field on PriceListForm."""
    form = PriceListForm()
    assert "is_default" not in form.fields


@pytest.mark.django_db
def test_mark_as_default_should_be_registered_as_admin_action() -> None:
    """The 'Marcar como lista predeterminada' action must be exposed."""
    request = _make_request()
    request.user = _make_superuser()
    assert "mark_as_default" in _make_admin().get_actions(request)


@pytest.mark.django_db
def test_admin_add_view_should_create_pricelist_with_stripped_name() -> None:
    """The real admin add view persists a valid list routing through the service."""
    client = AdminClient()
    client.force_login(_make_superuser())
    url = reverse("admin:pricing_pricelist_add")
    data = _management_fields(client, url)
    data.update({"name": "  Lista Mayorista  ", "code": ""})
    response = client.post(url, data, follow=True)
    assert response.status_code == 200
    created = PriceList.objects.get(name="Lista Mayorista")
    assert created.code == ""
    assert created.is_default is False


@pytest.mark.django_db
def test_admin_add_view_blank_name_should_show_friendly_error_and_not_persist() -> None:
    """Blank and whitespace-only names render a friendly inline error in admin."""
    client = AdminClient()
    client.force_login(_make_superuser())
    url = reverse("admin:pricing_pricelist_add")
    for name in ("", "   "):
        data = _management_fields(client, url)
        data.update({"name": name, "code": ""})
        response = client.post(url, data)
        assert response.status_code == 200
        assert b"obligatorio" in response.content
        assert not PriceList.objects.filter(name=name).exists()
    assert PriceList.objects.count() == 1


@pytest.mark.django_db
def test_mark_as_default_single_should_promote_and_unset_previous() -> None:
    """The action promotes the selected list and atomically un-sets the previous."""
    previous = PriceList.objects.get(is_default=True)
    second = create_pricelist(name="Lista B")
    request = _make_request()
    mark_as_default(_make_admin(), request, PriceList.objects.filter(pk=second.pk))
    previous.refresh_from_db()
    second.refresh_from_db()
    assert second.is_default is True
    assert previous.is_default is False
    assert PriceList.objects.filter(is_default=True).count() == 1


@pytest.mark.django_db
def test_mark_as_default_multiple_should_be_rejected_without_changes() -> None:
    """Selecting several lists must be rejected, never 'the last one wins'."""
    first = create_pricelist(name="Lista A")
    second = create_pricelist(name="Lista B")
    request = _make_request()
    mark_as_default(
        _make_admin(),
        request,
        PriceList.objects.filter(pk__in=[first.pk, second.pk]),
    )
    messages_seen = list(get_messages(request))
    assert len(messages_seen) == 1
    assert messages_seen[0].level == messages.ERROR
    assert "exactamente una" in str(messages_seen[0].message)
    assert PriceList.objects.filter(is_default=True).count() == 1
    assert PriceList.objects.get(is_default=True).name == DEFAULT_PRICELIST_NAME


@pytest.mark.django_db
def test_mark_as_default_with_no_selection_should_be_rejected() -> None:
    """Selecting zero lists must be rejected with a clear message."""
    request = _make_request()
    mark_as_default(_make_admin(), request, PriceList.objects.none())
    messages_seen = list(get_messages(request))
    assert len(messages_seen) == 1
    assert messages_seen[0].level == messages.ERROR
    assert PriceList.objects.filter(is_default=True).count() == 1


@pytest.mark.django_db
def test_mark_as_default_on_current_default_should_be_idempotent() -> None:
    """Running the action on the current default leaves exactly one default."""
    current = PriceList.objects.get(is_default=True)
    request = _make_request()
    mark_as_default(_make_admin(), request, PriceList.objects.filter(pk=current.pk))
    assert PriceList.objects.filter(is_default=True).count() == 1
    assert PriceList.objects.get(pk=current.pk).is_default is True


@pytest.mark.django_db
def test_assigned_clients_should_count_clients_on_list() -> None:
    """assigned_clients should return the number of Clients on each list."""
    price_list = create_pricelist(name="Lista A")
    Client.objects.create(name="Tienda 1", price_list=price_list)
    Client.objects.create(name="Tienda 2", price_list=price_list)
    admin_instance = _make_admin()
    assert admin_instance.assigned_clients(price_list) == 2


@pytest.mark.django_db
def test_save_model_when_adding_should_route_through_create_pricelist() -> None:
    """Creating via admin save_model should call the create_pricelist service."""
    admin_instance = _make_admin()
    obj = PriceList(name="Lista Nueva")
    form = PriceListForm(data={"name": "Lista Nueva", "code": ""})
    admin_instance.save_model(HttpRequest(), obj, form, change=False)
    assert obj.pk is not None
    assert PriceList.objects.filter(pk=obj.pk, name="Lista Nueva").exists()


@pytest.mark.django_db
def test_save_model_when_editing_should_route_through_update_pricelist() -> None:
    """Editing via admin save_model should update name/code through the service."""
    admin_instance = _make_admin()
    price_list = create_pricelist(name="Lista Vieja", code="OLD")
    obj = PriceList.objects.get(pk=price_list.pk)
    obj.name = "Lista Nueva"
    obj.code = "NEW"
    form = PriceListForm(
        instance=obj,
        data={"name": "Lista Nueva", "code": "NEW"},
    )
    admin_instance.save_model(HttpRequest(), obj, form, change=True)
    refreshed = PriceList.objects.get(pk=obj.pk)
    assert refreshed.name == "Lista Nueva"
    assert refreshed.code == "NEW"


@pytest.mark.django_db
def test_inline_should_assign_parent_pricelist_to_new_rows() -> None:
    """A new inline row must be attached to the PriceList being edited."""
    parent = create_pricelist(name="Lista A")
    product = Product.objects.create(name="Papas Limón")
    formset_cls = _inline_formset_class()
    formset = formset_cls(
        data=_formset_data("prices", [{"product": product.pk, "price": "1500.00"}]),
        instance=parent,
        prefix="prices",
    )
    assert formset.is_valid() is True
    formset.save()
    item = PriceListItem.objects.get(product=product)
    assert item.price_list == parent


@pytest.mark.django_db
def test_inline_should_reject_new_row_duplicating_existing_database_product() -> None:
    """A new inline row for a product already priced in this list is rejected."""
    parent = create_pricelist(name="Lista A")
    product = Product.objects.create(name="Papas Limón")
    add_pricelist_item(parent, product, "1500.00")
    formset_cls = _inline_formset_class()
    formset = formset_cls(
        data=_formset_data("prices", [{"product": product.pk, "price": "2000.00"}]),
        instance=parent,
        prefix="prices",
    )
    assert formset.is_valid() is False
    errors = formset.errors
    assert errors
    assert "__all__" in errors[0]


@pytest.mark.django_db
def test_inline_should_reject_two_new_rows_with_same_product() -> None:
    """Two new rows targeting the same product must produce a clear error."""
    parent = create_pricelist(name="Lista A")
    product = Product.objects.create(name="Papas Limón")
    formset_cls = _inline_formset_class(extra=2)
    formset = formset_cls(
        data=_formset_data(
            "prices",
            [
                {"product": product.pk, "price": "1000.00"},
                {"product": product.pk, "price": "2000.00"},
            ],
        ),
        instance=parent,
        prefix="prices",
    )
    assert formset.is_valid() is False
    assert any("__all__" in entry for entry in formset.errors)


@pytest.mark.django_db
def test_inline_should_allow_same_product_in_different_lists() -> None:
    """A product already priced in another list may be added to this one."""
    list_a = create_pricelist(name="Lista A")
    list_b = create_pricelist(name="Lista B")
    product = Product.objects.create(name="Papas Limón")
    add_pricelist_item(list_a, product, "1500.00")
    formset_cls = _inline_formset_class()
    formset = formset_cls(
        data=_formset_data("prices", [{"product": product.pk, "price": "1600.00"}]),
        instance=list_b,
        prefix="prices",
    )
    assert formset.is_valid() is True


@pytest.mark.django_db
def test_inline_editing_row_without_changing_product_should_not_false_positive() -> (
    None
):
    """Saving an existing row with its own product must not be seen as a duplicate."""
    parent = create_pricelist(name="Lista A")
    product = Product.objects.create(name="Papas Limón")
    item = add_pricelist_item(parent, product, "1500.00")
    formset_cls = _inline_formset_class()
    formset = formset_cls(
        data=_formset_data(
            "prices",
            [{"id": item.pk, "product": product.pk, "price": "1500.00"}],
        ),
        instance=parent,
        prefix="prices",
    )
    assert formset.is_valid() is True


@pytest.mark.django_db
def test_inline_editing_price_should_update_in_place_without_second_row() -> None:
    """Changing an item's price edits the row in place; no duplicate is created."""
    parent = create_pricelist(name="Lista A")
    product = Product.objects.create(name="Papas Limón")
    item = add_pricelist_item(parent, product, "1500.00")
    formset_cls = _inline_formset_class()
    formset = formset_cls(
        data=_formset_data(
            "prices",
            [{"id": item.pk, "product": product.pk, "price": "1750.00"}],
        ),
        instance=parent,
        prefix="prices",
    )
    assert formset.is_valid() is True
    formset.save()
    assert PriceListItem.objects.filter(price_list=parent).count() == 1
    refreshed = PriceListItem.objects.get(pk=item.pk)
    assert refreshed.price == 1750
    assert isinstance(refreshed.price, int)


@pytest.mark.django_db
def test_inline_form_price_field_min_value_should_be_min_price() -> None:
    """The inline price field enforces the domain minimum (MIN_PRICE)."""
    form = PriceListItemInlineForm()
    price_field = form.fields["price"]
    assert isinstance(price_field, IntegerField)
    assert price_field.min_value == MIN_PRICE


def _price_form(product: Product, price: str) -> PriceListItemInlineForm:
    """Build a single inline row form for price validation."""
    return PriceListItemInlineForm(data={"product": str(product.pk), "price": price})


@pytest.mark.django_db
def test_inline_form_price_below_minimum_should_be_rejected() -> None:
    """Integer prices below MIN_PRICE must be rejected with a friendly message."""
    product = Product.objects.create(name="Papas Limón")
    for price in ["49", "0", "-5"]:
        form = _price_form(product, price)
        assert form.is_valid() is False, price
        errors = form.errors.get("price") or form.non_field_errors()
        assert any("al menos" in str(e) for e in errors)


@pytest.mark.django_db
def test_inline_form_fractional_price_should_be_rejected() -> None:
    """Prices with real cents must be rejected, never rounded or truncated."""
    product = Product.objects.create(name="Papas Limón")
    for price in ["50.50", "1250.99", "1250.50", "50.123"]:
        form = _price_form(product, price)
        assert form.is_valid() is False, price
        errors = form.errors.get("price") or form.non_field_errors()
        assert any("número entero" in str(e) for e in errors)


@pytest.mark.django_db
def test_inline_form_whole_value_with_zero_cents_should_be_accepted() -> None:
    """``1250.00`` is a whole-peso value and should be accepted as 1250."""
    product = Product.objects.create(name="Papas Limón")
    form = _price_form(product, "1250.00")
    assert form.is_valid() is True
    assert form.cleaned_data["price"] == 1250


@pytest.mark.django_db
def test_inline_form_price_at_and_above_minimum_should_be_accepted() -> None:
    """Integer prices equal to or above MIN_PRICE pass the inline form."""
    product = Product.objects.create(name="Papas Limón")
    for price in ["50", "1250"]:
        form = _price_form(product, price)
        assert form.is_valid() is True, price
        assert form.cleaned_data["price"] >= MIN_PRICE
        assert isinstance(form.cleaned_data["price"], int)
