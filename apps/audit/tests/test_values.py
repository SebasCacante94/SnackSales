"""Tests for the "Cambio" values and their rendering (Ticket 05).

A field-level event shows ``antes → después``, both values escaped as text and
truncated to a preview with an inline expand/collapse control; an entity-level
event (no ``field``) shows "No aplica". A missing side renders a neutral dash,
never the string "None". No secret is ever surfaced: a password change is
stored with null values and therefore shows only the neutral dashes.

The composition helper is a pure function (``TestBuildChange``); the rendering
over the HTTP seam is ``TestChangeRendering``.
"""

from __future__ import annotations

import pytest

from apps.accounts.models import User
from apps.audit.models import AuditLog
from apps.audit.presentation import VALUE_PREVIEW_LENGTH, build_change
from apps.audit.tests.factories import AuditLogFactory
from apps.audit.tests.http_auth import audit_list_html


class TestBuildChange:
    """The before/after display is composed from the stored text, unmodified."""

    def test_change_when_without_field_should_be_none(self) -> None:
        log = AuditLog(field=None, old_value=None, new_value=None)

        assert build_change(log) is None

    def test_change_when_short_values_should_not_be_truncated(self) -> None:
        log = AuditLog(field="price", old_value="1000", new_value="1500")

        change = build_change(log)

        assert change is not None
        assert change.full == "1000 → 1500"
        assert change.preview == "1000 → 1500"
        assert change.truncated is False

    def test_change_when_missing_side_should_render_neutral_dash(self) -> None:
        log = AuditLog(field="cancel_reason", old_value=None, new_value="Dañado")

        change = build_change(log)

        assert change is not None
        assert change.full == "- → Dañado"

    def test_change_when_long_value_should_be_truncated_with_ellipsis(self) -> None:
        long_value = "x" * (VALUE_PREVIEW_LENGTH + 40)
        log = AuditLog(field="description", old_value="", new_value=long_value)

        change = build_change(log)

        assert change is not None
        assert change.truncated is True
        assert len(change.preview) == VALUE_PREVIEW_LENGTH + 1
        assert change.preview.endswith("…")
        assert change.full.endswith(long_value)
        assert change.full != change.preview


class TestChangeRendering:
    """The HTTP seam renders escaped text, "No aplica" and the expand control."""

    @pytest.mark.django_db
    def test_change_render_when_field_event_should_show_before_after(
        self, administrador: User
    ) -> None:
        AuditLogFactory(
            action=AuditLog.Action.PRICE_CHANGED,
            field="price",
            old_value="1000",
            new_value="1500",
        )

        html = audit_list_html(administrador)

        assert "1000 → 1500" in html

    @pytest.mark.django_db
    def test_change_render_when_entity_level_event_should_show_no_aplica(
        self, administrador: User
    ) -> None:
        AuditLogFactory(
            action=AuditLog.Action.SALE_REGISTERED,
            entity_type="sales.sale",
            field=None,
            old_value=None,
            new_value=None,
        )

        html = audit_list_html(administrador)

        assert "No aplica" in html

    @pytest.mark.django_db
    def test_change_render_when_value_contains_markup_should_escape_it(
        self, administrador: User
    ) -> None:
        AuditLogFactory(
            action=AuditLog.Action.CLIENT_UPDATED,
            entity_type="customers.client",
            field="business_name",
            old_value="<script>alert(1)</script>",
            new_value="Tienda",
        )

        html = audit_list_html(administrador)

        assert "&lt;script&gt;alert(1)&lt;/script&gt;" in html
        assert "<script>alert(1)</script>" not in html

    @pytest.mark.django_db
    def test_change_render_when_truncated_should_offer_inline_expand(
        self, administrador: User
    ) -> None:
        AuditLogFactory(
            action=AuditLog.Action.PRODUCT_UPDATED,
            field="description",
            old_value="",
            new_value="y" * (VALUE_PREVIEW_LENGTH + 40),
        )

        html = audit_list_html(administrador)

        assert "Ver más" in html

    @pytest.mark.django_db
    def test_change_render_when_short_should_offer_no_expand(
        self, administrador: User
    ) -> None:
        AuditLogFactory(
            action=AuditLog.Action.PRICE_CHANGED,
            field="price",
            old_value="1000",
            new_value="1500",
        )

        html = audit_list_html(administrador)

        assert "Ver más" not in html

    @pytest.mark.django_db
    def test_change_render_when_password_change_should_never_show_a_secret(
        self, administrador: User
    ) -> None:
        AuditLogFactory(
            action=AuditLog.Action.USER_UPDATED,
            entity_type="accounts.user",
            field="password",
            old_value=None,
            new_value=None,
        )

        html = audit_list_html(administrador)

        assert "Contraseña" in html
        assert "- → -" in html
