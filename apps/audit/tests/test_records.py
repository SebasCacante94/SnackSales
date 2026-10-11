"""Tests for the "Registro afectado" column (Ticket 04).

The column resolves every row's stored ``(entity_type, entity_id)`` pair to a
readable name with one query per ``entity_type`` for the whole page - never one
per row - and offers a link to the module's detail screen only when that screen
exists and the querying actor effectively holds the module's view permission.
An unresolvable or deleted record shows its UUID and the row is never hidden.

The batch resolver is exercised directly as a pure function (its query cost is
the seam the ticket cares about) and through the HTTP seam (name and link per
row). ``audit.view`` grants no indirect access to any other screen, so a holder
of only that codename sees names with no links.
"""

from __future__ import annotations

import uuid

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from apps.accounts.models import User
from apps.accounts.tests.factories import AdminFactory, VendorFactory
from apps.audit.models import AuditLog
from apps.audit.presentation import resolve_records
from apps.audit.tests.factories import AuditLogFactory
from apps.audit.tests.http_auth import _admin_with, audit_list_html
from apps.customers.tests.factories import ClientFactory
from apps.pricing.tests.factories import PriceListFactory, PriceListItemFactory
from apps.products.tests.factories import ProductFactory
from apps.sales.tests.factories import ReceiptFactory, SaleFactory

pytestmark = pytest.mark.django_db


class TestReadableNames:
    """Each ``entity_type`` resolves to the name a human would recognize."""

    def test_client_row_shows_business_name(self, administrador: User) -> None:
        client = ClientFactory(business_name="Tienda La Esquina")
        AuditLogFactory(
            action=AuditLog.Action.CLIENT_UPDATED,
            entity_type="customers.client",
            entity_id=client.pk,
        )

        html = audit_list_html(administrador)

        assert "Tienda La Esquina" in html

    def test_product_row_shows_product_name(self, administrador: User) -> None:
        product = ProductFactory(name="Papas de Limón")
        AuditLogFactory(entity_type="products.product", entity_id=product.pk)

        html = audit_list_html(administrador)

        assert "Papas de Limón" in html

    def test_user_row_shows_full_name(self, administrador: User) -> None:
        actor = VendorFactory(first_name="Ana", last_name="Gómez")
        AuditLogFactory(entity_type="accounts.user", entity_id=actor.pk)

        html = audit_list_html(administrador)

        assert "Ana Gómez" in html

    def test_price_list_row_shows_list_name(self, administrador: User) -> None:
        price_list = PriceListFactory(name="Mayoristas")
        AuditLogFactory(entity_type="pricing.pricelist", entity_id=price_list.pk)

        html = audit_list_html(administrador)

        assert "Mayoristas" in html

    def test_sale_row_shows_receipt_number(self, administrador: User) -> None:
        sale = SaleFactory()
        ReceiptFactory(sale=sale, number="2026-00042")
        AuditLogFactory(
            action=AuditLog.Action.SALE_REGISTERED,
            entity_type="sales.sale",
            entity_id=sale.pk,
        )

        html = audit_list_html(administrador)

        assert "2026-00042" in html

    def test_price_list_item_row_shows_product_name(self, administrador: User) -> None:
        product = ProductFactory(name="Chicharrón")
        item = PriceListItemFactory(product=product)
        AuditLogFactory(
            action=AuditLog.Action.PRICE_CHANGED,
            entity_type="pricing.pricelistitem",
            entity_id=item.pk,
        )

        html = audit_list_html(administrador)

        assert "Chicharrón" in html


class TestBatchResolution:
    """The resolver costs one query per type, not one per row."""

    def test_resolve_records_name_by_type(self, administrador: User) -> None:
        product = ProductFactory(name="Papas Unit")
        client = ClientFactory(business_name="Tienda Unit")
        logs = [
            AuditLogFactory(entity_type="products.product", entity_id=product.pk),
            AuditLogFactory(entity_type="customers.client", entity_id=client.pk),
        ]

        resolved = resolve_records(logs, administrador)

        assert resolved[product.pk].name == "Papas Unit"
        assert resolved[client.pk].name == "Tienda Unit"

    def test_more_rows_do_not_add_queries(self, administrador: User) -> None:
        few = [
            AuditLogFactory(
                entity_type="products.product", entity_id=ProductFactory().pk
            )
            for _ in range(2)
        ]
        many = [
            AuditLogFactory(
                entity_type="products.product", entity_id=ProductFactory().pk
            )
            for _ in range(12)
        ]

        with CaptureQueriesContext(connection) as small:
            resolve_records(few, administrador)
        with CaptureQueriesContext(connection) as large:
            resolve_records(many, administrador)

        assert len(large) == len(small)


class TestLinksWithPermission:
    """A detail link appears only for a permitted actor and a compatible screen."""

    def test_authorized_actor_gets_detail_links(self, administrador: User) -> None:
        client = ClientFactory()
        product = ProductFactory()
        price_list = PriceListFactory()
        sale = SaleFactory()
        general = VendorFactory()
        for entity_type, entity_id in (
            ("customers.client", client.pk),
            ("products.product", product.pk),
            ("pricing.pricelist", price_list.pk),
            ("sales.sale", sale.pk),
            ("accounts.user", general.pk),
        ):
            AuditLogFactory(entity_type=entity_type, entity_id=entity_id)

        html = audit_list_html(administrador)

        assert reverse("customers:detail", args=[client.pk]) in html
        assert reverse("products:detail", args=[product.pk]) in html
        assert reverse("pricing:detail", args=[price_list.pk]) in html
        assert reverse("sales:admin_sale_detail", args=[sale.pk]) in html
        assert reverse("accounts:users_detail", args=[general.pk]) in html

    def test_actor_without_module_permission_gets_no_links(self) -> None:
        actor = _admin_with("audit.view")
        product = ProductFactory(name="Papas Sin Enlace")
        AuditLogFactory(entity_type="products.product", entity_id=product.pk)

        html = audit_list_html(actor)

        assert "Papas Sin Enlace" in html
        assert reverse("products:detail", args=[product.pk]) not in html

    def test_user_row_links_only_for_general_users(self, administrador: User) -> None:
        general = VendorFactory(first_name="Gene", last_name="General")
        administrator = AdminFactory(
            is_superuser=False, first_name="Ada", last_name="Admin"
        )
        AuditLogFactory(entity_type="accounts.user", entity_id=general.pk)
        AuditLogFactory(entity_type="accounts.user", entity_id=administrator.pk)

        html = audit_list_html(administrador)

        assert reverse("accounts:users_detail", args=[general.pk]) in html
        assert reverse("accounts:users_detail", args=[administrator.pk]) not in html

    def test_user_row_for_the_actor_is_not_linked(self, administrador: User) -> None:
        AuditLogFactory(entity_type="accounts.user", entity_id=administrador.pk)

        html = audit_list_html(administrador)

        assert reverse("accounts:users_detail", args=[administrador.pk]) not in html

    def test_price_list_item_never_links(self, administrador: User) -> None:
        item = PriceListItemFactory(product=ProductFactory(name="Papas Item"))

        AuditLogFactory(entity_type="pricing.pricelistitem", entity_id=item.pk)

        html = audit_list_html(administrador)

        assert ">Papas Item</a>" not in html


class TestUnresolvableRecords:
    """A missing record shows its UUID; the row is never hidden."""

    def test_deleted_record_shows_uuid_without_link(self, administrador: User) -> None:
        orphan = uuid.uuid4()
        AuditLogFactory(
            action=AuditLog.Action.CLIENT_UPDATED,
            entity_type="customers.client",
            entity_id=orphan,
        )

        html = audit_list_html(administrador)

        assert str(orphan) in html
        assert f">{orphan}</a>" not in html

    def test_entity_level_event_stays_visible(self, administrador: User) -> None:
        AuditLogFactory(
            action=AuditLog.Action.SALE_CANCELLED,
            entity_type="sales.sale",
            entity_id=None,
            field=None,
            old_value=None,
            new_value=None,
        )

        html = audit_list_html(administrador)

        assert "sales.sale" in html

    def test_unknown_entity_type_shows_uuid(self, administrador: User) -> None:
        unknown = uuid.uuid4()
        AuditLogFactory(entity_type="core.system", entity_id=unknown)

        html = audit_list_html(administrador)

        assert str(unknown) in html
        assert f">{unknown}</a>" not in html
