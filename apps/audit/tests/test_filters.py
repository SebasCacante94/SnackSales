"""HTTP-seam tests for the actor/module/action/values/search filters (Ticket 03).

The "Auditoría" screen narrows history through the query string: ``user``
(UUID of the actor), ``module`` (one of the six surfaces, mapped to the
stored ``entity_type`` values), ``action`` (a real ``AuditLog.Action`` value,
never an invented taxonomy), the independent ``values=1`` toggle
(``field IS NOT NULL``) and the ``q`` text search - scoped to record
identifier, actor and action/field vocabulary, and never to ``old_value``/
``new_value``. "Limpiar filtros" wipes every inherited filter and returns to
the default month; "Limpiar rango" only empties the two date bounds. Any
filter change resets to page 1 because the form never carries ``page``.
"""

from __future__ import annotations

import uuid
from typing import Any, cast

import pytest
from django.test import Client
from django.urls import reverse

from apps.accounts.models import User
from apps.accounts.tests.factories import VendorFactory
from apps.audit.forms import MODULE_ENTITY_TYPES
from apps.audit.models import AuditLog
from apps.audit.tests.factories import AuditLogFactory
from apps.audit.tests.http_auth import _login, audit_list_html
from apps.company.models import COMPANY_LOGO_ID
from tests.markup import page_body

pytestmark = pytest.mark.django_db


def _log(**overrides: Any) -> AuditLog:
    """Return a persistent AuditLog with a random, unresolvable entity_id."""
    overrides.setdefault("entity_id", uuid.uuid4())
    return cast(AuditLog, AuditLogFactory(**overrides))


def _module_rows() -> dict[str, AuditLog]:
    """Return one field-level row per stored ``entity_type``, keyed by type.

    The universe of ``entity_type`` strings is read from the module map
    (:data:`MODULE_ENTITY_TYPES`) rather than re-listed here, so a surface or
    entity_type added to the view's mapping shows up in these tests instead of
    drifting silently away from them.
    """
    signatures: dict[str, tuple[str, str]] = {
        "accounts.user": ("USER_CREATED", "user.actor@example.com"),
        "company.companylogo": (
            "COMPANY_LOGO_UPDATED",
            "company.actor@example.com",
        ),
        "customers.client": ("CLIENT_CREATED", "client.actor@example.com"),
        "products.product": ("PRODUCT_CREATED", "product.actor@example.com"),
        "pricing.pricelist": ("PRICE_LIST_CREATED", "list.actor@example.com"),
        "pricing.pricelistitem": ("PRICE_CHANGED", "item.actor@example.com"),
        "sales.sale": ("SALE_REGISTERED", "sale.actor@example.com"),
    }
    rows: dict[str, AuditLog] = {}
    for entity_types in MODULE_ENTITY_TYPES.values():
        for entity_type in entity_types:
            action, email = signatures[entity_type]
            # The company identity is a fixed-UUID singleton, so its row must
            # use the real id to resolve; every other row stays unresolvable
            # and therefore keeps showing its own UUID.
            entity_id = (
                COMPANY_LOGO_ID
                if entity_type in MODULE_ENTITY_TYPES["company"]
                else uuid.uuid4()
            )
            rows[entity_type] = _log(
                action=action,
                entity_type=entity_type,
                entity_id=entity_id,
                user=VendorFactory(email=email),
                field="name",
                old_value="antes",
                new_value="después",
            )
    return rows


class TestActorFilter:
    """``user`` (UUID) narrows to that actor; "Todos" is the neutral choice."""

    def test_user_param_filters_rows_to_that_actor(self, administrador: User) -> None:
        actor = VendorFactory(email="trace.actor@example.com")
        other = VendorFactory(email="other.actor@example.com")
        mine = _log(user=actor)
        theirs = _log(user=other)

        html = audit_list_html(administrador, {"user": str(actor.pk)})

        assert str(mine.entity_id) in html
        assert str(theirs.entity_id) not in html

    def test_neutral_option_shows_every_actor(self, administrador: User) -> None:
        mine = _log(user=VendorFactory(email="a.actor@example.com"))
        theirs = _log(user=VendorFactory(email="b.actor@example.com"))

        html = audit_list_html(administrador, {"user": ""})

        assert str(mine.entity_id) in html
        assert str(theirs.entity_id) in html

    def test_deep_link_preselects_the_actor_in_the_control(
        self, administrador: User
    ) -> None:
        actor = VendorFactory(email="deeplink.actor@example.com")
        _log(user=actor)

        html = audit_list_html(administrador, {"user": str(actor.pk)})

        assert f'value="{actor.pk}" selected' in html

    def test_deep_link_still_filters(self, administrador: User) -> None:
        actor = VendorFactory(email="deeplink2.actor@example.com")
        mine = _log(user=actor)
        theirs = _log(user=VendorFactory(email="nope.actor@example.com"))

        html = audit_list_html(administrador, {"user": str(actor.pk)})

        assert str(mine.entity_id) in html
        assert str(theirs.entity_id) not in html


class TestModuleFilter:
    """An unknown module is impossible: six surfaces map to stored types."""

    def test_users_module_matches_accounts_user(self, administrador: User) -> None:
        rows = _module_rows()

        html = audit_list_html(administrador, {"module": "users"})

        assert str(rows["accounts.user"].entity_id) in html
        for entity_type, row in rows.items():
            if entity_type not in MODULE_ENTITY_TYPES["users"]:
                assert str(row.entity_id) not in html

    def test_company_module_matches_company_logo(self, administrador: User) -> None:
        rows = _module_rows()
        company_row = rows["company.companylogo"]
        assert company_row.user is not None

        html = audit_list_html(administrador, {"module": "company"})

        assert "Identidad de la empresa" in html
        assert company_row.user.email in html
        for entity_type, row in rows.items():
            if entity_type not in MODULE_ENTITY_TYPES["company"]:
                assert str(row.entity_id) not in html

    def test_clients_module_matches_customers_client(self, administrador: User) -> None:
        rows = _module_rows()

        html = audit_list_html(administrador, {"module": "clients"})

        assert str(rows["customers.client"].entity_id) in html
        for entity_type, row in rows.items():
            if entity_type not in MODULE_ENTITY_TYPES["clients"]:
                assert str(row.entity_id) not in html

    def test_products_module_matches_products_product(
        self, administrador: User
    ) -> None:
        rows = _module_rows()

        html = audit_list_html(administrador, {"module": "products"})

        assert str(rows["products.product"].entity_id) in html
        for entity_type, row in rows.items():
            if entity_type not in MODULE_ENTITY_TYPES["products"]:
                assert str(row.entity_id) not in html

    def test_price_lists_module_matches_both_pricing_entity_types(
        self, administrador: User
    ) -> None:
        rows = _module_rows()

        html = audit_list_html(administrador, {"module": "price_lists"})

        assert str(rows["pricing.pricelist"].entity_id) in html
        assert str(rows["pricing.pricelistitem"].entity_id) in html
        for entity_type, row in rows.items():
            if entity_type not in MODULE_ENTITY_TYPES["price_lists"]:
                assert str(row.entity_id) not in html

    def test_sales_module_matches_sales_sale(self, administrador: User) -> None:
        rows = _module_rows()

        html = audit_list_html(administrador, {"module": "sales"})

        assert str(rows["sales.sale"].entity_id) in html
        for entity_type, row in rows.items():
            if entity_type not in MODULE_ENTITY_TYPES["sales"]:
                assert str(row.entity_id) not in html

    def test_neutral_module_shows_every_surface(self, administrador: User) -> None:
        rows = _module_rows()

        html = audit_list_html(administrador, {"module": ""})

        for entity_type, row in rows.items():
            if entity_type in MODULE_ENTITY_TYPES["company"]:
                assert "Identidad de la empresa" in html
            else:
                assert str(row.entity_id) in html


class TestActionFilter:
    """The action select is built from the real 31 actions plus "Todas"."""

    def test_real_action_value_filters(self, administrador: User) -> None:
        sale = _log(action=AuditLog.Action.SALE_MODIFIED, entity_type="sales.sale")
        price = _log(
            action=AuditLog.Action.PRICE_CHANGED, entity_type="products.product"
        )

        html = audit_list_html(administrador, {"action": "PRICE_CHANGED"})

        assert str(price.entity_id) in html
        assert str(sale.entity_id) not in html

    def test_neutral_action_shows_all(self, administrador: User) -> None:
        registered = _log(
            action=AuditLog.Action.SALE_REGISTERED, entity_type="sales.sale"
        )
        price = _log(
            action=AuditLog.Action.PRICE_CHANGED, entity_type="products.product"
        )

        html = audit_list_html(administrador, {"action": ""})

        assert str(registered.entity_id) in html
        assert str(price.entity_id) in html

    def test_select_lists_every_real_action_with_its_spanish_label(
        self, administrador: User
    ) -> None:
        html = audit_list_html(administrador)

        for value, label in AuditLog.Action.choices:
            assert f'value="{value}"' in html
            assert f">{label}</option>" in html


class TestValuesToggle:
    """``values=1`` keeps only rows with a ``field``, independent of action."""

    def test_values_param_keeps_only_field_rows(self, administrador: User) -> None:
        semantic = _log(
            action=AuditLog.Action.SALE_CANCELLED,
            field=None,
            old_value=None,
            new_value=None,
        )
        fielded = _log(
            action=AuditLog.Action.SALE_CANCELLED,
            field="status",
            old_value="active",
            new_value="cancelled",
        )

        html = audit_list_html(administrador, {"values": "1"})

        assert str(fielded.entity_id) in html
        assert str(semantic.entity_id) not in html

    def test_toggle_is_independent_of_the_action_filter(
        self, administrador: User
    ) -> None:
        semantic = _log(
            action=AuditLog.Action.SALE_CANCELLED,
            field=None,
            old_value=None,
            new_value=None,
        )
        fielded = _log(
            action=AuditLog.Action.SALE_CANCELLED,
            field="status",
            old_value="active",
            new_value="cancelled",
        )

        html = audit_list_html(
            administrador, {"action": "SALE_CANCELLED", "values": "1"}
        )

        assert str(fielded.entity_id) in html
        assert str(semantic.entity_id) not in html

    def test_values_checkbox_reflects_the_active_filter(
        self, administrador: User
    ) -> None:
        with_toggle = audit_list_html(administrador, {"values": "1"})
        start = with_toggle.index('name="values"')
        assert "checked" in with_toggle[start : with_toggle.index(">", start)]

        without_toggle = audit_list_html(administrador)
        start = without_toggle.index('name="values"')
        assert "checked" not in without_toggle[start : without_toggle.index(">", start)]


class TestSearch:
    """``q`` searches identifier, actor and action/field vocabulary, never values."""

    def test_search_finds_by_entity_id(self, administrador: User) -> None:
        target = _log(entity_id=uuid.UUID("11111111-2222-4333-8444-555555555555"))
        other = _log()

        html = audit_list_html(administrador, {"q": str(target.entity_id)})

        assert str(target.entity_id) in html
        assert str(other.entity_id) not in html

    def test_search_finds_by_actor_email(self, administrador: User) -> None:
        actor = VendorFactory(email="q-actor-search@example.com")
        mine = _log(user=actor)
        theirs = _log(user=VendorFactory(email="other@example.com"))

        html = audit_list_html(administrador, {"q": "q-actor-search"})

        assert str(mine.entity_id) in html
        assert str(theirs.entity_id) not in html

    def test_search_finds_by_action_value(self, administrador: User) -> None:
        sale = _log(action=AuditLog.Action.SALE_MODIFIED, entity_type="sales.sale")
        price = _log(
            action=AuditLog.Action.PRICE_CHANGED, entity_type="products.product"
        )

        html = audit_list_html(administrador, {"q": "SALE_MODIFIED"})

        assert str(sale.entity_id) in html
        assert str(price.entity_id) not in html

    def test_search_finds_by_action_label(self, administrador: User) -> None:
        sale = _log(action=AuditLog.Action.SALE_MODIFIED, entity_type="sales.sale")
        price = _log(
            action=AuditLog.Action.PRICE_CHANGED, entity_type="products.product"
        )

        html = audit_list_html(administrador, {"q": "Venta modificada"})

        assert str(sale.entity_id) in html
        assert str(price.entity_id) not in html

    def test_search_finds_by_field(self, administrador: User) -> None:
        price_row = _log(
            action=AuditLog.Action.USER_UPDATED,
            entity_type="accounts.user",
            field="price",
        )
        other = _log(
            field="name",
            action=AuditLog.Action.CLIENT_CREATED,
            entity_type="customers.client",
        )

        html = audit_list_html(administrador, {"q": "price"})

        assert str(price_row.entity_id) in html
        assert str(other.entity_id) not in html

    def test_search_never_matches_old_or_new_values(self, administrador: User) -> None:
        secret = _log(
            field="name",
            old_value="valor-secreto-inventado-12345",
            new_value="otro-valor-secreto-inventado-67890",
        )

        html = audit_list_html(administrador, {"q": "secreto-inventado"})

        assert str(secret.entity_id) not in html
        assert "No hay eventos que coincidan con los filtros." in html


class TestClearFilters:
    """ "Limpiar filtros" wipes every filter; "Limpiar rango" only the dates."""

    def test_clear_filters_points_to_the_bare_url(self, administrador: User) -> None:
        response = _login(administrador).get(reverse("audit:list"), {"module": "sales"})

        assert response.context["clear_filters_url"] == reverse("audit:list")

    def test_clear_filters_drops_every_inherited_filter(
        self, administrador: User
    ) -> None:
        actor = VendorFactory(email="clear.actor@example.com")
        response = _login(administrador).get(
            reverse("audit:list"),
            {
                "user": str(actor.pk),
                "module": "sales",
                "action": "SALE_REGISTERED",
                "values": "1",
                "q": "algo",
            },
        )

        clear = response.context["clear_filters_url"]
        for key in ("user", "module", "action", "values", "q", "page", "date"):
            assert key not in clear

    def test_clear_filters_restores_the_default_month(
        self, administrador: User
    ) -> None:
        recent = _log()
        html = audit_list_html(
            administrador,
            {"module": "sales", "date_from": "", "date_to": ""},
        )
        body = page_body(html)

        assert f'href="{reverse("audit:list")}"' in body
        assert str(recent.entity_id) not in body

        default_month = _login(administrador).get(reverse("audit:list"))
        assert str(recent.entity_id) in default_month.content.decode()

    def test_clear_filters_is_distinct_from_clear_range(
        self, administrador: User
    ) -> None:
        html = audit_list_html(administrador, {"module": "sales"})

        assert "Limpiar filtros" in html
        assert "Limpiar rango" in html

    def test_clear_range_preserves_the_other_filters(self, administrador: User) -> None:
        response = _login(administrador).get(
            reverse("audit:list"),
            {"module": "sales", "action": "SALE_REGISTERED"},
        )

        clear_range = response.context["clear_range_url"]
        assert "module=sales" in clear_range
        assert "action=SALE_REGISTERED" in clear_range
        assert "date_from=&date_to=" in clear_range


class TestPageReset:
    """The form carries no ``page``, so any filter change lands on page 1."""

    def test_filter_form_never_carries_a_page_field(self, administrador: User) -> None:
        _log()
        html = audit_list_html(administrador, {"module": "sales"})

        start = html.index('id="audit-filter-form"')
        end = html.index("</form>", start)
        assert 'name="page"' not in html[start:end]

    def test_clear_urls_never_pin_a_page(self, administrador: User) -> None:
        response = _login(administrador).get(
            reverse("audit:list"), {"page": "3", "module": "sales"}
        )

        assert "page=" not in response.context["clear_range_url"]
        assert response.context["clear_filters_url"] == reverse("audit:list")

    def test_a_junk_page_degrades_to_page_one(self, administrador: User) -> None:
        response = _login(administrador).get(reverse("audit:list"), {"page": "abc"})

        assert response.status_code == 200


def test_anonymous_user_is_redirected_for_filtered_url() -> None:
    response = Client().get(reverse("audit:list"), {"module": "sales"})

    assert response.status_code == 302
    assert "login" in response["Location"]
