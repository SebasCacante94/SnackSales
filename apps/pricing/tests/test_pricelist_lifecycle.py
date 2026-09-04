"""Tests for the PriceList activation lifecycle.

Covers the deactivation/reactivation rules introduced for the PriceList
domain: the default list is immune to deactivation, a list assigned to
Clients cannot be deactivated (and Clients are never reassigned), and the
active/inactive transition preserves UUID, PriceListItems, and every other
field while staying fully reversible.
"""

import pytest

from apps.customers.tests.factories import ClientFactory
from apps.pricing.exceptions import (
    CannotDeactivateDefaultPriceListError,
    CannotPromoteInactivePriceListError,
    PriceListAssignedToClientsError,
)
from apps.pricing.models import (
    DEFAULT_PRICELIST_NAME,
    PriceList,
    PriceListItem,
)
from apps.pricing.services import (
    activate_pricelist,
    add_pricelist_item,
    create_pricelist,
    deactivate_pricelist,
)
from apps.products.tests.factories import ProductFactory


class TestPriceListDefaultGuarantees:
    """Tests for the immutable-default rules once is_active exists."""

    @pytest.mark.django_db
    def test_initialized_system_should_have_exactly_one_active_default(
        self,
    ) -> None:
        """After bootstrap exactly one default exists and it is active."""
        defaults = PriceList.objects.filter(is_default=True)
        assert defaults.count() == 1
        default = defaults.get()
        assert default.name == DEFAULT_PRICELIST_NAME
        assert default.is_active is True

    @pytest.mark.django_db
    def test_creating_normal_lists_should_keep_default_active(self) -> None:
        """Normal creation must not deactivate or duplicate the default."""
        create_pricelist(name="Lista A")
        create_pricelist(name="Lista B")
        default = PriceList.objects.get(is_default=True)
        assert default.is_active is True
        assert PriceList.objects.filter(is_default=True).count() == 1

    @pytest.mark.django_db
    def test_deactivating_default_should_raise_and_keep_it_active(self) -> None:
        """The default list cannot be deactivated, ever."""
        default = PriceList.objects.get(is_default=True)
        with pytest.raises(CannotDeactivateDefaultPriceListError):
            deactivate_pricelist(default)
        default.refresh_from_db()
        assert default.is_active is True
        assert default.is_default is True
        assert PriceList.objects.filter(is_default=True).count() == 1


class TestDeactivatePriceList:
    """Tests for deactivate_pricelist."""

    def _with_item(self, price_list: PriceList) -> PriceListItem:
        """Return a PriceListItem attached to the given list and a product."""
        product = ProductFactory(name="Papas Limón")
        return add_pricelist_item(price_list, product, 1500)

    @pytest.mark.django_db
    def test_deactivate_should_set_is_active_false(self) -> None:
        """A list without clients or the default flag becomes inactive."""
        price_list = create_pricelist(name="Mayoristas")
        deactivate_pricelist(price_list)
        price_list.refresh_from_db()
        assert price_list.is_active is False

    @pytest.mark.django_db
    def test_deactivate_when_already_inactive_should_be_idempotent(self) -> None:
        """Deactivating an already-inactive list must not raise or change state."""
        price_list = create_pricelist(name="Mayoristas")
        deactivate_pricelist(price_list)
        same = deactivate_pricelist(price_list)
        assert same.pk == price_list.pk
        price_list.refresh_from_db()
        assert price_list.is_active is False

    @pytest.mark.django_db
    def test_deactivate_should_preserve_uuid(self) -> None:
        """Deactivation must keep the UUID unchanged (soft delete, not delete)."""
        price_list = create_pricelist(name="Mayoristas")
        original_id = price_list.pk
        deactivate_pricelist(price_list)
        price_list.refresh_from_db()
        assert price_list.pk == original_id
        assert PriceList.objects.filter(pk=original_id).exists()

    @pytest.mark.django_db
    def test_deactivate_should_preserve_items(self) -> None:
        """Deactivation must not cascade-delete or alter PriceListItems."""
        price_list = create_pricelist(name="Mayoristas")
        item = self._with_item(price_list)
        original_price = item.price
        deactivate_pricelist(price_list)
        refreshed = PriceListItem.objects.get(pk=item.pk)
        assert refreshed.price == original_price
        assert refreshed.price_list_id == price_list.pk
        assert PriceListItem.objects.filter(price_list=price_list).count() == 1

    @pytest.mark.django_db
    def test_deactivate_should_preserve_other_fields(self) -> None:
        """Only is_active flips; name, code, and created_at stay untouched."""
        price_list = create_pricelist(name="Mayoristas", code="MAY")
        original_created = price_list.created_at
        deactivate_pricelist(price_list)
        price_list.refresh_from_db()
        assert price_list.name == "Mayoristas"
        assert price_list.code == "MAY"
        assert price_list.created_at == original_created
        assert not price_list.is_default

    @pytest.mark.django_db
    def test_deactivate_should_touch_no_sale_data(self) -> None:
        """Deactivation mutates only the list row; nothing else is written.

        Rule 4: prices are frozen onto Sale transactions at sale time, so a
        deactivation must not modify any historical data. Sales are not built
        yet, but the write path is verified to touch exactly one row: the
        list, with its items intact.
        """
        price_list = create_pricelist(name="Mayoristas")
        self._with_item(price_list)
        deactivate_pricelist(price_list)
        assert PriceListItem.objects.filter(price_list=price_list).count() == 1
        assert PriceList.objects.filter(pk=price_list.pk).count() == 1


class TestPriceListClientsRule:
    """Tests for the cannot-deactivate-a-list-with-Clients rule."""

    def _client(self, price_list: PriceList, name: str = "Tienda Uno") -> ClientFactory:
        """Create and return a Client assigned to the given list."""
        return ClientFactory(
            business_name=name,
            first_name="Propietario",
            first_last_name="Apellido",
            price_list=price_list,
        )

    @pytest.mark.django_db
    def test_deactivate_list_without_clients_should_succeed(self) -> None:
        """A list no Client references can be deactivated."""
        price_list = create_pricelist(name="Mayoristas")
        deactivate_pricelist(price_list)
        price_list.refresh_from_db()
        assert price_list.is_active is False

    @pytest.mark.django_db
    def test_deactivate_list_with_one_client_should_raise(self) -> None:
        """A single Client blocks deactivation."""
        price_list = create_pricelist(name="Mayoristas")
        self._client(price_list)
        with pytest.raises(PriceListAssignedToClientsError):
            deactivate_pricelist(price_list)
        price_list.refresh_from_db()
        assert price_list.is_active is True

    @pytest.mark.django_db
    def test_deactivate_list_with_multiple_clients_should_raise(self) -> None:
        """Any number of assigned Clients blocks deactivation."""
        price_list = create_pricelist(name="Mayoristas")
        self._client(price_list, "Tienda Uno")
        self._client(price_list, "Tienda Dos")
        self._client(price_list, "Tienda Tres")
        with pytest.raises(PriceListAssignedToClientsError):
            deactivate_pricelist(price_list)
        price_list.refresh_from_db()
        assert price_list.is_active is True

    @pytest.mark.django_db
    def test_error_should_contain_list_name_and_client_count(self) -> None:
        """The rejection message names the list and the affected client count."""
        price_list = create_pricelist(name="MAYORISTAS")
        self._client(price_list, "Tienda Uno")
        self._client(price_list, "Tienda Dos")
        with pytest.raises(PriceListAssignedToClientsError) as excinfo:
            deactivate_pricelist(price_list)
        message = str(excinfo.value)
        assert "'MAYORISTAS'" in message
        assert "15" not in message  # placeholder safeguard
        assert "2 cliente" in message

    @pytest.mark.django_db
    def test_clients_should_not_be_reassigned_when_rejected(self) -> None:
        """A rejected deactivation must leave every Client assignment intact."""
        price_list = create_pricelist(name="Mayoristas")
        client = self._client(price_list)
        with pytest.raises(PriceListAssignedToClientsError):
            deactivate_pricelist(price_list)
        client.refresh_from_db()
        assert client.price_list_id == price_list.pk
        client_model = ClientFactory._meta.model
        assert client_model.objects.filter(price_list=price_list).count() == 1


class TestActivatePriceList:
    """Tests for activate_pricelist."""

    def _deactivated_list(self) -> PriceList:
        """Return a persisted list that has been deactivated."""
        price_list = create_pricelist(name="Historica")
        deactivate_pricelist(price_list)
        return price_list

    @pytest.mark.django_db
    def test_activate_should_set_is_active_true(self) -> None:
        """Reactivation is allowed for a list with no Clients."""
        price_list = self._deactivated_list()
        activate_pricelist(price_list)
        price_list.refresh_from_db()
        assert price_list.is_active is True

    @pytest.mark.django_db
    def test_activate_when_already_active_should_be_idempotent(self) -> None:
        """Activating an already-active list must not raise or change state."""
        price_list = create_pricelist(name="Activa")
        same = activate_pricelist(price_list)
        assert same.pk == price_list.pk

    @pytest.mark.django_db
    def test_activate_should_not_make_list_default_implicitly(self) -> None:
        """Reactivation must never turn the list into the default."""
        default = PriceList.objects.get(is_default=True)
        price_list = self._deactivated_list()
        activate_pricelist(price_list)
        price_list.refresh_from_db()
        default.refresh_from_db()
        assert price_list.is_active is True
        assert price_list.is_default is False
        assert default.is_default is True
        assert PriceList.objects.filter(is_default=True).count() == 1

    @pytest.mark.django_db
    def test_activate_should_preserve_uuid(self) -> None:
        """Reactivation must keep the UUID unchanged."""
        price_list = self._deactivated_list()
        original_id = price_list.pk
        activate_pricelist(price_list)
        price_list.refresh_from_db()
        assert price_list.pk == original_id

    @pytest.mark.django_db
    def test_activate_should_preserve_items(self) -> None:
        """Reactivation must not touch the list's PriceListItems."""
        price_list = create_pricelist(name="Historica")
        product = ProductFactory(name="Papas Limón")
        item = add_pricelist_item(price_list, product, 1500)
        deactivate_pricelist(price_list)
        activate_pricelist(price_list)
        refreshed = PriceListItem.objects.get(pk=item.pk)
        assert refreshed.price == 1500
        assert refreshed.price_list_id == price_list.pk


class TestPriceListLifecycleTransitions:
    """State transitions for active/inactive without physical deletion."""

    @pytest.mark.django_db
    def test_active_to_deactivate_should_end_inactive(self) -> None:
        """Active -> deactivate -> inactive."""
        price_list = create_pricelist(name="Ciclo")
        original_id = price_list.pk
        deactivate_pricelist(price_list)
        price_list.refresh_from_db()
        assert price_list.is_active is False
        assert price_list.pk == original_id
        assert PriceList.objects.filter(pk=original_id).exists()

    @pytest.mark.django_db
    def test_inactive_to_deactivate_should_stay_inactive(self) -> None:
        """Inactive -> deactivate -> inactive (no-op)."""
        price_list = create_pricelist(name="Ciclo")
        deactivate_pricelist(price_list)
        deactivate_pricelist(price_list)
        price_list.refresh_from_db()
        assert price_list.is_active is False

    @pytest.mark.django_db
    def test_inactive_to_activate_should_end_active(self) -> None:
        """Inactive -> activate -> active."""
        price_list = create_pricelist(name="Ciclo")
        deactivate_pricelist(price_list)
        activate_pricelist(price_list)
        price_list.refresh_from_db()
        assert price_list.is_active is True

    @pytest.mark.django_db
    def test_active_to_activate_should_stay_active(self) -> None:
        """Active -> activate -> active (no-op)."""
        price_list = create_pricelist(name="Ciclo")
        activate_pricelist(price_list)
        price_list.refresh_from_db()
        assert price_list.is_active is True


class TestSetDefaultPriceListWithIsActive:
    """Compatibility of set_default_pricelist with the activation lifecycle."""

    @pytest.mark.django_db
    def test_promote_active_list_should_work_unchanged(self) -> None:
        """Promoting an active list is still the way to move the default."""
        previous = PriceList.objects.get(is_default=True)
        promoted = create_pricelist(name="Nueva Default")
        set_result = None
        from apps.pricing.services import set_default_pricelist

        set_result = set_default_pricelist(promoted)
        assert set_result.pk == promoted.pk
        previous.refresh_from_db()
        promoted.refresh_from_db()
        assert promoted.is_default is True
        assert previous.is_default is False
        assert PriceList.objects.filter(is_default=True).count() == 1
        assert promoted.is_active is True

    @pytest.mark.django_db
    def test_promoting_inactive_list_should_raise(self) -> None:
        """An inactive list cannot become default; the default must stay active."""
        previous = PriceList.objects.get(is_default=True)
        inactive = create_pricelist(name="Desactivada")
        from apps.pricing.services import deactivate_pricelist, set_default_pricelist

        deactivate_pricelist(inactive)
        with pytest.raises(CannotPromoteInactivePriceListError):
            set_default_pricelist(inactive)
        previous.refresh_from_db()
        inactive.refresh_from_db()
        assert previous.is_default is True
        assert inactive.is_default is False
        assert PriceList.objects.get(is_default=True).is_active is True
