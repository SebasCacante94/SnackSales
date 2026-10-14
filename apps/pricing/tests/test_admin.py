"""Tests for the pricing Django Admin configuration."""

import re
from itertools import count
from typing import Any, cast
from unittest import mock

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
from apps.accounts.tests.factories import AdminFactory
from apps.audit.models import AuditLog
from apps.customers.models import Client
from apps.pricing.admin import (
    PriceListAdmin,
    PriceListForm,
    PriceListItemInline,
    PriceListItemInlineForm,
    activate_selected,
    deactivate_selected,
    mark_as_default,
)
from apps.pricing.exceptions import (
    CannotDeactivateDefaultPriceListError,
    DuplicatePriceListItemError,
    PriceListMaxActiveError,
)
from apps.pricing.models import (
    DEFAULT_PRICELIST_NAME,
    MAX_ACTIVE_PRICELISTS,
    MIN_PRICE,
    PriceList,
    PriceListItem,
)
from apps.pricing.services import (
    add_pricelist_item,
    create_pricelist,
    deactivate_pricelist,
    remove_pricelist_item,
    update_pricelist_item,
)
from apps.products.models import Product

_SUPERUSER_SERIAL = count()


def _make_superuser() -> User:
    """Return a staff superuser able to reach admin views.

    Each call returns a distinct user (a unique email) so tests exercising
    several requests in one transaction do not collide on the username
    unique constraint.
    """
    user = User.objects.create_superuser(
        email=f"admin{next(_SUPERUSER_SERIAL)}@snacksales.com",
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


def _fill_up_to_quota() -> None:
    """Create normal lists until exactly five lists are active."""
    for i in range(1, 5):
        create_pricelist(name=f"Lista {i}")


def _make_request() -> HttpRequest:
    """Return a GET request with a fallback messages storage attached."""
    request = RequestFactory().get(reverse("admin:pricing_pricelist_changelist"))
    request.session = "session"  # type: ignore[assignment]  # test-only fake
    request._messages = FallbackStorage(request)
    request.user = _make_superuser()
    return request


def _admin_request() -> HttpRequest:
    """Return a bare HttpRequest bound to a fresh superuser (the audit actor)."""
    request = HttpRequest()
    request.user = _make_superuser()
    return request


def _inline_formset_class(**kwargs: Any) -> type[BaseInlineFormSet]:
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
def test_admin_add_view_when_service_rejects_after_form_validation_should_rollback_all(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Simulating the concurrent quota race in the add view persists nothing.

    The admin pre-checks the active quota in ``PriceListForm.clean``, but a
    concurrent creation can win the last slot between that check and
    ``create_pricelist``. In that narrow window ``save_model`` catches the
    domain error, shows a user-visible message, and sets
    ``_parent_save_failed`` so ``save_formset`` skips the inline rows
    entirely. The outer ``transaction.atomic`` from ``changeform_view``
    rolls back, so NO row persists: no orphan PriceListItems and no partial
    PriceList. Unlike the pre-fix behavior (HTTP 500), the view now
    re-renders with HTTP 200 because no exception escapes to the handler.

    This test pins both the integrity guarantee (nothing persists) and the
    UX improvement (no 500) by mocking the service to reject after
    validation.
    """
    product = Product.objects.create(name="Papas Limón")
    client = AdminClient()
    client.force_login(_make_superuser())
    url = reverse("admin:pricing_pricelist_add")
    data = _management_fields(client, url)
    data.update({"name": "Carrera Perdida", "code": ""})
    inline_prefix = next(
        key for key in data if key.endswith("-TOTAL_FORMS")
    ).removesuffix("-TOTAL_FORMS")
    data[f"{inline_prefix}-0-product"] = str(product.pk)
    data[f"{inline_prefix}-0-price"] = "1500"

    def reject_after_validation(
        *, name: str, code: str, instance: PriceList, actor: object
    ) -> PriceList:
        """Simulate the last quota slot being taken after the form validated."""
        del name, code, instance, actor
        raise PriceListMaxActiveError(MAX_ACTIVE_PRICELISTS, MAX_ACTIVE_PRICELISTS)

    monkeypatch.setattr(
        "apps.pricing.admin.create_pricelist",
        reject_after_validation,
    )

    response = client.post(url, data)

    assert response.status_code == 200
    assert not PriceList.objects.filter(name="Carrera Perdida").exists()
    assert PriceListItem.objects.count() == 0
    assert b"No se pueden tener m\xc3\xa1s de" in response.content
    assert b"Carrera Perdida" in response.content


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
    Client.objects.create(
        business_name="Tienda 1",
        first_name="Propietario",
        first_last_name="Uno",
        price_list=price_list,
    )
    Client.objects.create(
        business_name="Tienda 2",
        first_name="Propietario",
        first_last_name="Dos",
        price_list=price_list,
    )
    admin_instance = _make_admin()
    assert admin_instance.assigned_clients(price_list) == 2


@pytest.mark.django_db
def test_save_model_when_adding_should_route_through_create_pricelist() -> None:
    """Creating via admin save_model should call the create_pricelist service."""
    admin_instance = _make_admin()
    obj = PriceList(name="Lista Nueva")
    form = PriceListForm(data={"name": "Lista Nueva", "code": ""})
    admin_instance.save_model(_admin_request(), obj, form, change=False)
    assert obj.pk is not None
    persisted = PriceList.objects.get(pk=obj.pk)
    assert persisted.name == "Lista Nueva"
    assert persisted.is_active is True
    assert persisted.is_default is False


@pytest.mark.django_db
def test_save_model_when_editing_should_route_through_update_pricelist() -> None:
    """Editing via admin save_model should update name/code through the service.

    The audit assertion is the regression for the form-bound-instance bug:
    the submitted ``obj`` already carried the new values, so passing it
    straight to ``update_pricelist`` diffed each field against itself and
    emitted zero ``PRICE_LIST_UPDATED`` rows. The admin must re-fetch the
    persisted row so the service sees the change.
    """
    admin_instance = _make_admin()
    price_list = create_pricelist(name="Lista Vieja", code="OLD")
    obj = PriceList.objects.get(pk=price_list.pk)
    obj.name = "Lista Nueva"
    obj.code = "NEW"
    form = PriceListForm(
        instance=obj,
        data={"name": "Lista Nueva", "code": "NEW"},
    )
    admin_instance.save_model(_admin_request(), obj, form, change=True)
    refreshed = PriceList.objects.get(pk=obj.pk)
    assert refreshed.name == "Lista Nueva"
    assert refreshed.code == "NEW"
    rows = AuditLog.objects.filter(
        action=AuditLog.Action.PRICE_LIST_UPDATED, entity_id=price_list.pk
    )
    by_field = {row.field: row for row in rows}
    assert set(by_field) == {"name", "code"}
    assert by_field["name"].old_value == "Lista Vieja"
    assert by_field["name"].new_value == "Lista Nueva"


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
def test_inline_post_data_cannot_reassign_parent_pricelist() -> None:
    """A forged ``price_list`` value in the inline POST data is rejected.

    Django adds the parent FK to every inline form and validates the posted
    value against the formset's instance, so submitting a ``price_list``
    naming a different list makes the row invalid ("does not match the parent
    instance") and persists nothing - a PriceListItem can never attach to a
    different PriceList through the inline. The bad row is rejected before
    any write, so no row appears against either list.
    """
    parent = create_pricelist(name="Lista A")
    other = create_pricelist(name="Lista B")
    product = Product.objects.create(name="Papas Limón")
    formset_cls = _inline_formset_class()
    data = _formset_data("prices", [{"product": product.pk, "price": "1500.00"}])
    data["prices-0-price_list"] = str(other.pk)
    formset = formset_cls(data=data, instance=parent, prefix="prices")
    assert formset.is_valid() is False
    assert "padre" in str(formset.errors[0])
    assert not PriceListItem.objects.filter(product=product).exists()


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


class TestPriceListLifecycleAdmin:
    """Tests for the activation lifecycle exposed through the admin."""

    def _deactivated_capable_list(self) -> PriceList:
        """Return a persisted, Client-less, non-default list."""
        return create_pricelist(name="Lista B")

    @pytest.mark.django_db
    def test_is_active_should_be_readonly_in_admin(self) -> None:
        """Activation state must not be editable directly from the change form."""
        assert "is_active" in _make_admin().get_readonly_fields(HttpRequest(), None)

    @pytest.mark.django_db
    def test_is_active_should_not_be_editable_form_field(self) -> None:
        """is_active must not be an editable field on PriceListForm."""
        form = PriceListForm()
        assert "is_active" not in form.fields

    @pytest.mark.django_db
    def test_deactivate_and_activate_should_be_registered_actions(self) -> None:
        """The Desactivar/Reactivar actions must be exposed in the changelist."""
        request = _make_request()
        request.user = _make_superuser()
        actions = _make_admin().get_actions(request)
        assert "deactivate_selected" in actions
        assert "activate_selected" in actions

    @pytest.mark.django_db
    def test_delete_selected_should_not_be_registered_action(self) -> None:
        """No bulk delete is offered; state changes flow via the actions."""
        request = _make_request()
        request.user = _make_superuser()
        assert "delete_selected" not in _make_admin().get_actions(request)

    @pytest.mark.django_db
    def test_has_delete_permission_when_superuser_should_be_allowed(self) -> None:
        """Delete is not hard-disabled in the superuser-only Admin (ADR 0014).

        The former catalog-codename mapping was retired with the inert
        ``CatalogPermissionAdminMixin``; Django's default model permission
        now governs. The superuser - the only principal that reaches the
        Admin - passes the hook.
        """
        request = HttpRequest()
        request.user = cast(User, AdminFactory())

        assert _make_admin().has_delete_permission(request) is True

    @pytest.mark.django_db
    def test_has_delete_permission_when_catalog_holder_should_stay_denied(
        self,
    ) -> None:
        """A catalog codename does not grant the Admin delete hook (ADR 0014).

        Holding ``price_lists.deactivate`` is what the retired mixin mapped;
        the default hook consults Django's ``pricing.delete_pricelist``
        instead, so the catalog grant opens nothing here.
        """
        staff = cast(User, AdminFactory(is_superuser=False))
        staff.user_permissions.add(
            *Permission.objects.filter(codename="price_lists.deactivate")
        )
        request = HttpRequest()
        request.user = staff

        assert _make_admin().has_delete_permission(request) is False

    @pytest.mark.django_db
    def test_delete_view_should_soft_deactivate_and_redirect(self) -> None:
        """POSTing the delete view deactivates a valid list, not removes it."""
        price_list = self._deactivated_capable_list()
        client = AdminClient()
        client.force_login(_make_superuser())
        url = reverse("admin:pricing_pricelist_delete", args=[str(price_list.pk)])

        response = client.post(url, {"post": "yes"}, follow=True)

        assert response.status_code == 200
        price_list.refresh_from_db()
        assert price_list.is_active is False
        assert PriceList.objects.filter(pk=price_list.pk).exists()
        messages_seen = list(get_messages(response.wsgi_request))
        assert any("fue desactivada" in str(m.message) for m in messages_seen)

    @pytest.mark.django_db
    def test_delete_view_on_default_should_redirect_with_error(self) -> None:
        """Deleting the default list from the view is rejected, not a 500."""
        default = PriceList.objects.get(is_default=True)
        client = AdminClient(raise_request_exception=False)
        client.force_login(_make_superuser())
        url = reverse("admin:pricing_pricelist_delete", args=[str(default.pk)])

        response = client.post(url, {"post": "yes"}, follow=True)

        assert response.status_code == 200
        default.refresh_from_db()
        assert default.is_active is True
        assert default.is_default is True
        messages_seen = list(get_messages(response.wsgi_request))
        assert any(m.level == messages.ERROR for m in messages_seen)

    @pytest.mark.django_db
    def test_delete_view_on_client_assigned_should_not_delete(self) -> None:
        """Deleting a Client-assigned list is blocked by Django's PROTECT.

        ``Client.price_list`` uses ``on_delete=PROTECT``, so Django Admin
        classifies the PriceList as protected and renders the "Cannot
        delete" page without ever reaching ``delete_model`` - the list and
        its Clients survive untouched and no error message is needed (the
        GUI already explains the protection via "protected").
        """
        price_list = self._deactivated_capable_list()
        client = Client.objects.create(
            business_name="Tienda 1",
            first_name="Propietario",
            first_last_name="Uno",
            price_list=price_list,
        )
        client_http = AdminClient(raise_request_exception=False)
        client_http.force_login(_make_superuser())
        url = reverse("admin:pricing_pricelist_delete", args=[str(price_list.pk)])

        response = client_http.post(url, {"post": "yes"}, follow=True)

        assert response.status_code == 200
        price_list.refresh_from_db()
        assert price_list.is_active is True
        client.refresh_from_db()
        assert client.price_list_id == price_list.pk
        assert (
            "No se puede eliminar" in response.content.decode()
            or "protected" in response.content.decode()
        )

    @pytest.mark.django_db
    def test_deactivate_selected_should_soft_deactivate_list(self) -> None:
        """The action deactivates a selected Client-less, non-default list."""
        price_list = self._deactivated_capable_list()
        request = _make_request()
        deactivate_selected(
            _make_admin(), request, PriceList.objects.filter(pk=price_list.pk)
        )
        price_list.refresh_from_db()
        assert price_list.is_active is False
        assert PriceList.objects.filter(pk=price_list.pk).exists()
        messages_seen = list(get_messages(request))
        assert any(m.level == messages.SUCCESS for m in messages_seen)

    @pytest.mark.django_db
    def test_deactivate_selected_on_default_should_message_error(self) -> None:
        """Deactivating the default is rejected with a clear message."""
        default = PriceList.objects.get(is_default=True)
        request = _make_request()
        deactivate_selected(
            _make_admin(), request, PriceList.objects.filter(pk=default.pk)
        )
        default.refresh_from_db()
        assert default.is_active is True
        assert default.is_default is True
        messages_seen = list(get_messages(request))
        assert any(
            m.level == messages.ERROR and "predeterminada" in str(m.message)
            for m in messages_seen
        )

    @pytest.mark.django_db
    def test_deactivate_selected_on_list_with_clients_should_message(self) -> None:
        """Deactivating a Client-assigned list is rejected; Clients untouched."""
        price_list = self._deactivated_capable_list()
        client = Client.objects.create(
            business_name="Tienda 1",
            first_name="Propietario",
            first_last_name="Uno",
            price_list=price_list,
        )
        request = _make_request()
        deactivate_selected(
            _make_admin(), request, PriceList.objects.filter(pk=price_list.pk)
        )
        price_list.refresh_from_db()
        assert price_list.is_active is True
        client.refresh_from_db()
        assert client.price_list_id == price_list.pk
        messages_seen = list(get_messages(request))
        assert any(m.level == messages.ERROR for m in messages_seen)

    @pytest.mark.django_db
    def test_deactivate_selected_on_mix_should_partially_succeed(self) -> None:
        """Allowed lists are deactivated while blocked ones are reported."""
        free = self._deactivated_capable_list()
        default = PriceList.objects.get(is_default=True)
        request = _make_request()
        deactivate_selected(
            _make_admin(),
            request,
            PriceList.objects.filter(pk__in=[free.pk, default.pk]),
        )
        free.refresh_from_db()
        default.refresh_from_db()
        assert free.is_active is False
        assert default.is_active is True
        messages_seen = list(get_messages(request))
        assert any(m.level == messages.SUCCESS for m in messages_seen)
        assert any(m.level == messages.ERROR for m in messages_seen)

    @pytest.mark.django_db
    def test_activate_selected_should_reactivate_list(self) -> None:
        """The action reactivates a deactivated list through the service."""
        price_list = self._deactivated_capable_list()
        deactivate_pricelist(price_list)
        request = _make_request()
        activate_selected(
            _make_admin(), request, PriceList.objects.filter(pk=price_list.pk)
        )
        price_list.refresh_from_db()
        assert price_list.is_active is True
        assert price_list.is_default is False
        assert PriceList.objects.filter(is_default=True).count() == 1

    @pytest.mark.django_db
    def test_activate_selected_when_quota_full_should_message(self) -> None:
        """Reactivation at the quota edge is rejected with the quota message."""
        price_list = self._deactivated_capable_list()
        deactivate_pricelist(price_list)
        _fill_up_to_quota()
        assert PriceList.objects.filter(is_active=True).count() == 5
        request = _make_request()
        activate_selected(
            _make_admin(), request, PriceList.objects.filter(pk=price_list.pk)
        )
        price_list.refresh_from_db()
        assert price_list.is_active is False
        messages_seen = list(get_messages(request))
        assert any(
            m.level == messages.ERROR and "5" in str(m.message) for m in messages_seen
        )

    @pytest.mark.django_db
    def test_delete_model_should_soft_deactivate_not_delete(self) -> None:
        """Any stray delete_model call routes to guarded deactivation."""
        price_list = self._deactivated_capable_list()
        original_id = price_list.pk
        _make_admin().delete_model(_admin_request(), price_list)
        assert PriceList.objects.filter(pk=original_id).exists()
        assert PriceList.objects.get(pk=original_id).is_active is False

    @pytest.mark.django_db
    def test_delete_model_on_default_should_raise(self) -> None:
        """delete_model proxies the domain rule: the default cannot be deleted."""
        default = PriceList.objects.get(is_default=True)
        with pytest.raises(CannotDeactivateDefaultPriceListError):
            _make_admin().delete_model(_admin_request(), default)
        default.refresh_from_db()
        assert default.is_active is True

    @pytest.mark.django_db
    def test_delete_queryset_should_soft_deactivate_each_row(self) -> None:
        """Any stray delete_queryset call routes to per-row guarded deactivation."""
        first = self._deactivated_capable_list()
        second = create_pricelist(name="Lista C")
        _make_admin().delete_queryset(
            _admin_request(), PriceList.objects.filter(pk__in=[first.pk, second.pk])
        )
        first.refresh_from_db()
        second.refresh_from_db()
        assert first.is_active is False
        assert second.is_active is False

    @pytest.mark.django_db
    def test_quota_reached_form_should_show_inline_error(self) -> None:
        """The add form rejects the sixth list with a friendly inline error."""
        _fill_up_to_quota()
        form = PriceListForm(data={"name": "Sobrante", "code": ""})
        assert form.is_valid() is False
        non_field = " ".join(str(e) for e in form.non_field_errors())
        assert "5" in non_field
        assert "Desactiva una lista" in non_field

    @pytest.mark.django_db
    def test_admin_add_view_when_quota_reached_should_not_persist(self) -> None:
        """Posting at the quota ceiling renders the error, persists nothing."""
        _fill_up_to_quota()
        client = AdminClient()
        client.force_login(_make_superuser())
        url = reverse("admin:pricing_pricelist_add")
        data = _management_fields(client, url)
        data.update({"name": "Sobrante", "code": ""})
        response = client.post(url, data)
        assert response.status_code == 200
        assert b"activas" in response.content
        assert not PriceList.objects.filter(name="Sobrante").exists()
        assert PriceList.objects.all().count() == 5


class TestPriceListItemAdminSaveFormset:
    """Tests that PriceListItem inline writes flow through the services.

    The inline formset's default save path (``formset.save()`` ->
    ``instance.save()`` on the ORM) is replaced by
    ``PriceListAdmin.save_formset``, which delegates new/edited/deleted rows
    to ``add_pricelist_item`` / ``update_pricelist_item`` /
    ``remove_pricelist_item`` (AGENTS.md section 3). These tests pin that
    routing through the real admin add/change views and confirm the services
    are the only write path.
    """

    @pytest.mark.django_db
    def test_add_view_new_inline_should_route_through_add_pricelist_item(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A new inline row on the add page is created via the service, not ORM."""
        product = Product.objects.create(name="Papas Limón")
        client = AdminClient()
        client.force_login(_make_superuser())
        url = reverse("admin:pricing_pricelist_add")
        data = _management_fields(client, url)
        data.update({"name": "Lista A", "code": ""})
        inline_prefix = next(
            key for key in data if key.endswith("-TOTAL_FORMS")
        ).removesuffix("-TOTAL_FORMS")
        data[f"{inline_prefix}-0-product"] = str(product.pk)
        data[f"{inline_prefix}-0-price"] = "1500"

        add_spy = mock.Mock(wraps=add_pricelist_item)
        monkeypatch.setattr("apps.pricing.admin.add_pricelist_item", add_spy)

        response = client.post(url, data, follow=True)
        assert response.status_code == 200
        assert add_spy.called
        assert PriceListItem.objects.filter(
            price_list__name="Lista A", product=product
        ).exists()

    @pytest.mark.django_db
    def test_change_view_edit_inline_should_route_through_update_pricelist_item(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Editing an inline price on the change page goes through the service."""
        price_list = create_pricelist(name="Lista A")
        product = Product.objects.create(name="Papas Limón")
        item = add_pricelist_item(price_list, product, 1500)
        client = AdminClient()
        client.force_login(_make_superuser())
        url = reverse("admin:pricing_pricelist_change", args=[str(price_list.pk)])
        data = _management_fields(client, url)
        inline_prefix = next(
            key for key in data if key.endswith("-TOTAL_FORMS")
        ).removesuffix("-TOTAL_FORMS")
        data.update({"name": "Lista A", "code": ""})
        data[f"{inline_prefix}-0-id"] = str(item.pk)
        data[f"{inline_prefix}-0-product"] = str(product.pk)
        data[f"{inline_prefix}-0-price"] = "1750"

        update_spy = mock.Mock(wraps=update_pricelist_item)
        monkeypatch.setattr("apps.pricing.admin.update_pricelist_item", update_spy)

        response = client.post(url, data, follow=True)
        assert response.status_code == 200
        assert update_spy.called
        refreshed = PriceListItem.objects.get(pk=item.pk)
        assert refreshed.price == 1750
        assert PriceListItem.objects.filter(price_list=price_list).count() == 1

    @pytest.mark.django_db
    def test_change_view_delete_inline_should_route_through_remove_pricelist_item(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Deleting an inline row goes through remove_pricelist_item."""
        price_list = create_pricelist(name="Lista A")
        product = Product.objects.create(name="Papas Limón")
        item = add_pricelist_item(price_list, product, 1500)
        client = AdminClient()
        client.force_login(_make_superuser())
        url = reverse("admin:pricing_pricelist_change", args=[str(price_list.pk)])
        data = _management_fields(client, url)
        inline_prefix = next(
            key for key in data if key.endswith("-TOTAL_FORMS")
        ).removesuffix("-TOTAL_FORMS")
        data.update({"name": "Lista A", "code": ""})
        data[f"{inline_prefix}-0-id"] = str(item.pk)
        data[f"{inline_prefix}-0-product"] = str(product.pk)
        data[f"{inline_prefix}-0-price"] = "1500"
        data[f"{inline_prefix}-0-DELETE"] = "on"

        remove_spy = mock.Mock(wraps=remove_pricelist_item)
        monkeypatch.setattr("apps.pricing.admin.remove_pricelist_item", remove_spy)

        response = client.post(url, data, follow=True)
        assert response.status_code == 200
        assert remove_spy.called
        assert not PriceListItem.objects.filter(pk=item.pk).exists()


class TestPriceListItemFormsetAtomicity:
    """Verify a multi-row PriceListItem inline save is fully atomic.

    The atomicity guarantee does not live inside ``save_formset`` itself:
    ``add/update/remove_pricelist_item`` each open their own
    ``transaction.atomic`` (savepoint), so a later failure would only undo
    that single operation. The real guarantee comes from
    ``ModelAdmin.changeform_view``, which wraps the WHOLE POST save
    (``save_model`` + ``save_formset``) in an outer ``transaction.atomic``.
    If any PriceListItem service raises a domain exception part-way through
    a multi-row formset, that outer transaction rolls back every earlier
    write in the same request - deletes, edits, and creates alike - leaving
    the PriceList and its PriceListItems exactly as they were before.

    These tests therefore exercise the REAL admin change/add views (so the
    outer atomic is active) rather than calling ``save_formset`` directly,
    and pin both full rollback on a later failure and correct persistence
    on the happy path. A domain exception escaping ``save_formset`` is not
    caught as a ``ValidationError``, so it surfaces as an HTTP 500 after the
    rollback - the accepted current behavior documented in ``save_formset``
    (data consistency is guaranteed; only the status code is not friendly).
    """

    def _change_data(
        self,
        client: AdminClient,
        url: str,
        price_list: PriceList,
        rows: list[dict[str, Any]],
    ) -> dict[str, str]:
        """Build change-view POST data for a set of inline rows.

        ``rows`` is a list of dicts with ``product``, ``price`` and optional
        ``id`` (existing row) / ``DELETE`` (mark for removal).
        """
        data = _management_fields(client, url)
        prefix = next(key for key in data if key.endswith("-TOTAL_FORMS")).removesuffix(
            "-TOTAL_FORMS"
        )
        data.update({"name": price_list.name, "code": price_list.code})
        data[f"{prefix}-TOTAL_FORMS"] = str(len(rows))
        data[f"{prefix}-INITIAL_FORMS"] = str(sum(1 for r in rows if r.get("id")))
        for i, row in enumerate(rows):
            data[f"{prefix}-{i}-product"] = str(row["product"])
            data[f"{prefix}-{i}-price"] = str(row["price"])
            if row.get("id"):
                data[f"{prefix}-{i}-id"] = str(row["id"])
            if row.get("DELETE"):
                data[f"{prefix}-{i}-DELETE"] = "on"
        return data

    def _change_url(self, price_list: PriceList) -> str:
        """Return the URL of the price list change view."""
        return reverse("admin:pricing_pricelist_change", args=[str(price_list.pk)])

    def _price_by_product(self, price_list: PriceList, product: Product) -> int | None:
        """Return the price for ``product`` in ``price_list``, or None if absent."""
        try:
            item = PriceListItem.objects.get(price_list=price_list, product=product)
        except PriceListItem.DoesNotExist:
            return None
        return item.price

    @pytest.mark.django_db
    def test_change_product_a_to_b_when_b_absent_should_persist(self) -> None:
        """Switching an item's product to one not yet in the list persists."""
        price_list = create_pricelist(name="Lista A")
        papa = Product.objects.create(name="Papas Limón")
        bbq = Product.objects.create(name="Papas BBQ")
        item_papa = add_pricelist_item(price_list, papa, 1500)
        client = AdminClient()
        client.force_login(_make_superuser())
        url = self._change_url(price_list)
        data = self._change_data(
            client,
            url,
            price_list,
            [{"id": item_papa.pk, "product": bbq.pk, "price": "1750"}],
        )
        response = client.post(url, data, follow=True)
        assert response.status_code == 200
        assert self._price_by_product(price_list, bbq) == 1750
        assert self._price_by_product(price_list, papa) is None
        assert PriceListItem.objects.filter(price_list=price_list).count() == 1

    @pytest.mark.django_db
    def test_change_product_a_to_b_when_b_exists_should_reject_and_preserve_a(
        self,
    ) -> None:
        """A→B where B is already priced in the same list is rejected; A kept."""
        price_list = create_pricelist(name="Lista A")
        papa = Product.objects.create(name="Papas Limón")
        bbq = Product.objects.create(name="Papas BBQ")
        item_papa = add_pricelist_item(price_list, papa, 1500)
        item_bbq = add_pricelist_item(price_list, bbq, 1800)
        client = AdminClient()
        client.force_login(_make_superuser())
        url = self._change_url(price_list)
        data = self._change_data(
            client,
            url,
            price_list,
            [
                {"id": item_papa.pk, "product": bbq.pk, "price": "1750"},
                {"id": item_bbq.pk, "product": bbq.pk, "price": "1800"},
            ],
        )
        data["name"] = price_list.name
        # The duplicate is caught by inline form validation before any write.
        response = client.post(url, data)
        assert response.status_code == 200
        item_papa.refresh_from_db()
        item_bbq.refresh_from_db()
        assert item_papa.product_id == papa.pk
        assert item_papa.price == 1500
        assert item_bbq.product_id == bbq.pk
        assert item_bbq.price == 1800
        assert PriceListItem.objects.filter(price_list=price_list).count() == 2

    @pytest.mark.django_db
    def test_edit_multiple_then_later_failure_should_rollback_all_edits(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A later edit failure rolls back an earlier successful edit.

        Simulates the documented race where a product duplicate slips past
        the form's unique pre-check and is only caught by the service while
        saving a later row.
        """
        price_list = create_pricelist(name="Lista A")
        papa = Product.objects.create(name="Papas Limón")
        bbq = Product.objects.create(name="Papas BBQ")
        item_papa = add_pricelist_item(price_list, papa, 1500)
        item_bbq = add_pricelist_item(price_list, bbq, 1800)
        client = AdminClient(raise_request_exception=False)
        client.force_login(_make_superuser())
        url = self._change_url(price_list)

        real_update = update_pricelist_item
        calls: dict[str, int] = {"count": 0}

        def fail_on_second(
            item: PriceListItem,
            *,
            product: Product,
            price: int | str,
        ) -> PriceListItem:
            calls["count"] += 1
            if calls["count"] == 2:
                raise DuplicatePriceListItemError(papa.name, price_list.name)
            return real_update(item, product=product, price=price)

        monkeypatch.setattr("apps.pricing.admin.update_pricelist_item", fail_on_second)

        data = self._change_data(
            client,
            url,
            price_list,
            [
                {"id": item_papa.pk, "product": papa.pk, "price": "2000"},
                {"id": item_bbq.pk, "product": bbq.pk, "price": "2200"},
            ],
        )
        response = client.post(url, data)
        assert response.status_code == 500
        item_papa.refresh_from_db()
        item_bbq.refresh_from_db()
        assert item_papa.price == 1500
        assert item_bbq.price == 1800
        assert PriceListItem.objects.filter(price_list=price_list).count() == 2

    @pytest.mark.django_db
    def test_add_view_multiple_new_then_later_failure_should_rollback_all(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A later create failure rolls back the PriceList and earlier creates."""
        papa = Product.objects.create(name="Papas Limón")
        bbq = Product.objects.create(name="Papas BBQ")
        client = AdminClient(raise_request_exception=False)
        client.force_login(_make_superuser())
        url = reverse("admin:pricing_pricelist_add")
        data = _management_fields(client, url)
        prefix = next(key for key in data if key.endswith("-TOTAL_FORMS")).removesuffix(
            "-TOTAL_FORMS"
        )
        data.update({"name": "Lista A", "code": ""})
        data[f"{prefix}-TOTAL_FORMS"] = "2"
        data[f"{prefix}-INITIAL_FORMS"] = "0"
        data[f"{prefix}-0-product"] = str(papa.pk)
        data[f"{prefix}-0-price"] = "1500"
        data[f"{prefix}-1-product"] = str(bbq.pk)
        data[f"{prefix}-1-price"] = "1800"

        real_add = add_pricelist_item
        calls: dict[str, int] = {"count": 0}

        def fail_on_second(
            price_list: PriceList,
            product: Product,
            price: int | str,
        ) -> PriceListItem:
            calls["count"] += 1
            if calls["count"] == 2:
                raise DuplicatePriceListItemError(bbq.name, price_list.name)
            return real_add(price_list, product, price)

        monkeypatch.setattr("apps.pricing.admin.add_pricelist_item", fail_on_second)

        response = client.post(url, data)
        assert response.status_code == 500
        assert not PriceList.objects.filter(name="Lista A").exists()
        assert PriceListItem.objects.count() == 0

    @pytest.mark.django_db
    def test_delete_edit_create_then_later_failure_should_rollback_all(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A mixed delete+edit+create formset rolls back completely on failure."""
        price_list = create_pricelist(name="Lista A")
        papa = Product.objects.create(name="Papas Limón")
        bbq = Product.objects.create(name="Papas BBQ")
        salsa = Product.objects.create(name="Papas Salsa")
        item_papa = add_pricelist_item(price_list, papa, 1500)
        item_bbq = add_pricelist_item(price_list, bbq, 1800)
        client = AdminClient(raise_request_exception=False)
        client.force_login(_make_superuser())
        url = self._change_url(price_list)

        # Force the NEW row's create to fail after the delete + edit ran.
        def fail_create(
            target_list: PriceList,
            product: Product,
            price: int | str,
        ) -> PriceListItem:
            del price
            raise DuplicatePriceListItemError(product.name, target_list.name)

        monkeypatch.setattr("apps.pricing.admin.add_pricelist_item", fail_create)

        data = self._change_data(
            client,
            url,
            price_list,
            [
                {
                    "id": item_papa.pk,
                    "product": papa.pk,
                    "price": "1500",
                    "DELETE": True,
                },
                {"id": item_bbq.pk, "product": bbq.pk, "price": "2000"},
                {"product": salsa.pk, "price": "1200"},
            ],
        )
        data["name"] = price_list.name
        response = client.post(url, data)
        assert response.status_code == 500
        item_papa.refresh_from_db()
        item_bbq.refresh_from_db()
        assert PriceListItem.objects.filter(pk=item_papa.pk).exists()
        assert item_papa.price == 1500
        assert item_bbq.price == 1800
        assert not PriceListItem.objects.filter(
            price_list=price_list, product=salsa
        ).exists()
        assert PriceListItem.objects.filter(price_list=price_list).count() == 2
