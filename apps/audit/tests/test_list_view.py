"""HTTP-seam tests for the read-only "Auditoría" screen (``audit:list``).

Ticket 01 is the tracer bullet for ADR 0012: it proves route, server-side
authorization, Application Shell integration and the navigation transition
work end to end. The list renders the six agreed columns from the raw stored
``AuditLog`` fields; readable resolution, filters, pagination and HTMX parity
arrive in later tickets. ``AuditLog`` stays strictly read-only (ADR 0002).
"""

import re
from typing import cast

import pytest
from django.test import Client
from django.urls import reverse

from apps.accounts.models import User
from apps.accounts.tests.factories import VendorFactory
from apps.audit.models import AuditLog
from apps.audit.tests.factories import AuditLogFactory
from apps.audit.tests.http_auth import _admin_with, _login

pytestmark = pytest.mark.django_db

_ACTIVE_NAV_RE = re.compile(r'<main id="main-content"[^>]*\sdata-active-nav="([^"]*)"')


def _active_nav_state(html: str) -> tuple[str, int]:
    """Return ``(active_nav, matching sidebar links)`` from rendered HTML.

    The sidebar highlight is applied client-side by Alpine from the exact
    ``data-nav-name``/``data-active-nav`` pair (ADR 0007), so the
    server-rendered contract to assert is: ``<main>`` declares the active
    nav and exactly one sidebar link carries that same name.
    """
    match = _ACTIVE_NAV_RE.search(html)
    assert match is not None, "main#main-content must declare data-active-nav"
    active = match.group(1)
    return active, html.count(f'data-nav-name="{active}"')


def _seed_row() -> AuditLog:
    """Return a single field-level AuditLog row with distinctive raw values."""
    actor = VendorFactory(email="audit.actor@example.com")
    return cast(
        AuditLog,
        AuditLogFactory(
            action=AuditLog.Action.PRICE_CHANGED,
            entity_type="products.product",
            entity_id="123e4567-e89b-12d3-a456-426614174000",
            field="price",
            old_value="1000",
            new_value="1500",
            user=actor,
        ),
    )


class TestAuditListPermissions:
    """The screen is gated by ``audit.view`` on the server, every request."""

    def test_view_permission_holder_can_reach_list(self) -> None:
        response = _login(_admin_with("audit.view")).get(reverse("audit:list"))

        assert response.status_code == 200
        content = response.content.decode()
        assert "Auditoría" in content
        assert 'class="shell-sidebar' in content
        assert '<main id="main-content"' in content

    def test_missing_audit_view_is_forbidden(self) -> None:
        response = _login(_admin_with("users.view")).get(reverse("audit:list"))

        assert response.status_code == 403

    def test_user_without_any_catalog_permission_is_forbidden(self) -> None:
        response = _login(_admin_with()).get(reverse("audit:list"))

        assert response.status_code == 403

    def test_anonymous_user_is_redirected_to_login(self) -> None:
        response = Client().get(reverse("audit:list"))

        assert response.status_code == 302
        assert "login" in response["Location"]

    def test_usuario_general_is_forbidden(self) -> None:
        vendor = VendorFactory()
        response = _login(vendor).get(reverse("audit:list"))

        assert response.status_code == 403


class TestShellIntegration:
    """The screen lives in the Application Shell with its nav item active."""

    def test_declares_active_nav_and_highlights_audit_item(
        self, administrador: User
    ) -> None:
        html = _login(administrador).get(reverse("audit:list")).content.decode()

        assert _active_nav_state(html) == ("audit:list", 1)

    def test_renders_inside_application_shell(self, administrador: User) -> None:
        html = _login(administrador).get(reverse("audit:list")).content.decode()

        assert 'class="shell-sidebar' in html
        assert 'class="shell-header' in html
        assert html.count("<main") == 1

    def test_page_title_is_declared(self, administrador: User) -> None:
        html = _login(administrador).get(reverse("audit:list")).content.decode()

        assert 'data-page-title="Auditoría"' in html


class TestNavigationTransition:
    """Sidebar and dashboard now route Auditoría through ``audit:list``."""

    def test_sidebar_item_points_to_audit_list(self, administrador: User) -> None:
        html = _login(administrador).get(reverse("audit:list")).content.decode()

        assert 'data-nav-name="audit:list"' in html
        assert f'href="{reverse("audit:list")}"' in html
        assert "admin:audit_auditlog_changelist" not in html

    def test_dashboard_module_card_points_to_audit_list(
        self, administrador: User
    ) -> None:
        response = _login(administrador).get(reverse("accounts:dashboard"))

        admin_nav = {
            item.label: item.url_name for item in response.context["admin_nav"]
        }
        assert admin_nav["Auditoría"] == "audit:list"

    def test_user_detail_deep_link_points_to_audit_list(
        self, administrador: User
    ) -> None:
        target = VendorFactory()
        response = _login(administrador).get(
            reverse("accounts:users_detail", args=[target.pk])
        )

        content = response.content.decode()
        assert f"{reverse('audit:list')}?user={target.pk}" in content
        assert "admin:audit_auditlog_changelist" not in content


class TestAuditListColumns:
    """The six columns render the stored context and the legible Evento.

    The Módulo, Registro afectado and Usuario columns still read the stored
    fields directly; the Evento and Cambio columns show the readable labels
    and the before/after display (Ticket 05).
    """

    def test_renders_six_column_headers(self, administrador: User) -> None:
        _seed_row()
        html = _login(administrador).get(reverse("audit:list")).content.decode()

        for header in (
            "Fecha y hora",
            "Usuario",
            "Módulo",
            "Evento",
            "Registro afectado",
            "Cambio",
        ):
            assert f">{header}<" in html

    def test_row_when_seeded_should_render_stored_context(
        self, administrador: User
    ) -> None:
        _seed_row()
        html = _login(administrador).get(reverse("audit:list")).content.decode()

        assert "products.product" in html
        assert "123e4567-e89b-12d3-a456-426614174000" in html
        assert "audit.actor@example.com" in html

    def test_row_when_seeded_should_render_legible_event_and_change(
        self, administrador: User
    ) -> None:
        _seed_row()
        html = _login(administrador).get(reverse("audit:list")).content.decode()

        assert "Precio cambiado" in html
        assert "Precio" in html
        assert "1000 → 1500" in html

    def test_row_when_entity_level_event_should_show_no_aplica(
        self, administrador: User
    ) -> None:
        AuditLogFactory(
            action=AuditLog.Action.SALE_CANCELLED,
            entity_type="sales.sale",
            field=None,
            old_value=None,
            new_value=None,
        )
        html = _login(administrador).get(reverse("audit:list")).content.decode()

        assert "Venta cancelada" in html
        assert "sales.sale" in html
        assert "No aplica" in html

    def test_empty_history_shows_neutral_message(self, administrador: User) -> None:
        html = _login(administrador).get(reverse("audit:list")).content.decode()

        assert "Aún no se ha registrado actividad." in html
