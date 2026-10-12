"""Tests for the readable "Evento" labels (Ticket 05).

The action label comes from the authoritative ``AuditLog.Action.choices``, so
the screen can never drift from the catalog the writers emit. The field label
comes from one small presentation map for the bare field names the services
already store, plus light formatting for the three structured patterns
(``item.<product_id>.<attribute>``, ``permission.<codename>``,
``group.<name>``), falling back to the raw token when nothing is recognized.

The helpers are pure functions: they read a stored string and return a label,
never touching the database, the schema or a stored value.
"""

from __future__ import annotations

import pytest

from apps.audit.models import AuditLog
from apps.audit.presentation import action_label, field_label

pytestmark = pytest.mark.unit


class TestActionLabel:
    """The label is the catalog's Spanish label; unknown tokens pass through."""

    def test_action_label_when_known_should_return_catalog_label(self) -> None:
        assert action_label("PRICE_CHANGED") == "Precio cambiado"

    def test_action_label_when_catalog_value_should_return_its_label(self) -> None:
        for value, label in AuditLog.Action.choices:
            assert action_label(value) == label, value

    def test_action_label_when_unknown_should_fall_back_to_raw_token(self) -> None:
        assert action_label("FUTURE_ACTION") == "FUTURE_ACTION"


class TestFieldLabel:
    """Known bare fields and the three structured patterns get a label."""

    @pytest.mark.parametrize(
        ("field", "expected"),
        [
            ("is_active", "Activo"),
            ("is_staff", "Acceso a administración"),
            ("is_superuser", "Superusuario"),
            ("price", "Precio"),
            ("name", "Nombre"),
            ("is_default", "Predeterminada"),
            ("status", "Estado"),
            ("password", "Contraseña"),
            ("business_name", "Nombre comercial"),
        ],
    )
    def test_field_label_when_known_bare_field_should_use_mapping(
        self, field: str, expected: str
    ) -> None:
        assert field_label(field) == expected

    def test_field_label_when_item_pattern_should_use_attribute_label(self) -> None:
        uuid = "123e4567-e89b-12d3-a456-426614174000"

        assert field_label(f"item.{uuid}.quantity") == "Cantidad"
        assert field_label(f"item.{uuid}.unit_price") == "Precio unitario"
        assert field_label(f"item.{uuid}.removed") == "Producto eliminado"

    def test_field_label_when_permission_pattern_should_use_catalog_name(
        self,
    ) -> None:
        assert field_label("permission.sales.create") == "Registrar ventas"

    def test_field_label_when_permission_codename_unknown_should_use_codename(
        self,
    ) -> None:
        assert field_label("permission.future.codename") == "future.codename"

    def test_field_label_when_group_pattern_should_prefix_group_name(self) -> None:
        assert field_label("group.Administrador") == "Grupo Administrador"
        assert field_label("group.Usuario general") == "Grupo Usuario general"

    def test_field_label_when_unknown_should_fall_back_to_raw_token(self) -> None:
        assert field_label("mystery_field") == "mystery_field"

    def test_field_label_when_malformed_item_should_fall_back_to_raw_token(
        self,
    ) -> None:
        assert field_label("item.only-two") == "item.only-two"
