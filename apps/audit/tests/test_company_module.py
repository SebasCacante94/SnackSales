"""Tests for the «Empresa» module of the audit query (Ticket 08).

The company identity audits its logo and shape changes as
``COMPANY_LOGO_UPDATED`` rows under ``company.companylogo`` (ticket 02). This
ticket adds the sixth module surface to the read-only query, resolves the
fixed-UUID singleton to "Identidad de la empresa" with a link only for an actor
holding ``company.manage_logo``, and states a logo change semantically ("Logo
actualizado" / "Logo eliminado") instead of surfacing the stored version token,
a file name or a path. The shape change keeps its readable before/after
labels, and one row per changed field stays one row.

Most tests here seed the stored rows so the query and its rendering are
isolated. The acceptance path that performs the real writes and then reads the
screen lives in ``apps/company/tests/test_audit_module.py``, next to the
service and media fixtures it needs; ``test_logo_service.py`` continues to pin
the no-op writer behaviour.
"""

from __future__ import annotations

import uuid
from typing import cast

import pytest
from django.urls import reverse

from apps.accounts.models import User
from apps.accounts.tests.factories import VendorFactory
from apps.audit.forms import AUDIT_MODULE_CHOICES, MODULE_ENTITY_TYPES
from apps.audit.models import AuditLog
from apps.audit.presentation import build_change, resolve_records
from apps.audit.tests.factories import AuditLogFactory
from apps.audit.tests.http_auth import _admin_with, audit_list_html
from apps.company.models import COMPANY_LOGO_ID
from tests.markup import anchor_with_attribute, page_body

pytestmark = pytest.mark.django_db


def _company_row(
    field: str,
    old_value: str,
    new_value: str,
    **overrides: object,
) -> AuditLog:
    """Seed one field-level company identity audit row."""
    entity_id = overrides.pop("entity_id", COMPANY_LOGO_ID)
    return cast(
        AuditLog,
        AuditLogFactory(
            action=AuditLog.Action.COMPANY_LOGO_UPDATED,
            entity_type="company.companylogo",
            entity_id=entity_id,
            field=field,
            old_value=old_value,
            new_value=new_value,
            **overrides,
        ),
    )


class TestModuleSurface:
    """The module filter presents «Empresa» and matches its stored type."""

    def test_module_mapping_when_company_should_fold_the_identity(self) -> None:
        assert MODULE_ENTITY_TYPES["company"] == ("company.companylogo",)
        assert dict(AUDIT_MODULE_CHOICES)["company"] == "Empresa"

    def test_module_control_when_rendered_should_offer_the_empresa_option(
        self, administrador: User
    ) -> None:
        html = audit_list_html(administrador)

        assert '<option value="company">Empresa</option>' in html

    def test_empresa_module_when_selected_should_filter_company_rows(
        self, administrador: User
    ) -> None:
        _company_row(
            "logo",
            "v1",
            "v2",
            user=VendorFactory(email="company.filter@example.com"),
        )
        AuditLogFactory(
            action=AuditLog.Action.PRODUCT_UPDATED,
            entity_type="products.product",
            user=VendorFactory(email="product.filter@example.com"),
        )

        html = audit_list_html(administrador, {"module": "company"})
        body = page_body(html)

        assert "company.filter@example.com" in body
        assert "product.filter@example.com" not in body
        assert "Identidad de la empresa" in body
        assert 'value="company" selected' in body

    def test_empresa_filter_when_other_module_selected_should_not_match(
        self, administrador: User
    ) -> None:
        _company_row(
            "logo",
            "v1",
            "v2",
            user=VendorFactory(email="company.excluded@example.com"),
        )

        body = page_body(audit_list_html(administrador, {"module": "products"}))

        assert "company.excluded@example.com" not in body


class TestRecordResolution:
    """The identity resolves to one constant label and a gated link."""

    def test_company_row_when_resolved_should_use_the_identity_label(
        self, administrador: User
    ) -> None:
        log = _company_row("logo", "v1", "v2")

        resolved = resolve_records([log], administrador)

        assert resolved[COMPANY_LOGO_ID].name == "Identidad de la empresa"

    def test_company_row_when_permission_held_should_link_to_the_empresa_page(
        self, administrador: User
    ) -> None:
        _company_row("logo", "v1", "v2")

        body = page_body(audit_list_html(administrador))
        anchor = anchor_with_attribute(body, f'href="{reverse("company:identity")}"')

        assert "Identidad de la empresa" in anchor
        # The Empresa page ships its Cropper bundle in <head>, so this link must
        # load a whole document instead of a boosted #main-content swap.
        assert 'hx-boost="false"' in anchor

    def test_company_row_when_entity_id_is_not_the_singleton_should_show_the_uuid(
        self, administrador: User
    ) -> None:
        foreign_id = uuid.uuid4()
        _company_row("logo", "v1", "v2", entity_id=foreign_id)

        body = page_body(audit_list_html(administrador))

        assert str(foreign_id) in body
        assert "Identidad de la empresa" not in body
        assert f">{foreign_id}</a>" not in body

    def test_company_row_when_permission_missing_should_show_the_label_unlinked(
        self,
    ) -> None:
        actor = _admin_with("audit.view")
        _company_row("logo", "v1", "v2")

        body = page_body(audit_list_html(actor))

        assert "Identidad de la empresa" in body
        assert reverse("company:identity") not in body


class TestSafeLogoRepresentation:
    """The logo change is stated, never read from the stored version token."""

    def test_build_change_when_logo_replaced_should_read_actualizado(self) -> None:
        change = build_change(_company_row("logo", "v987", "v988", user=None))

        assert change is not None
        assert change.full == "Logo actualizado"
        assert change.preview == "Logo actualizado"
        assert change.truncated is False

    def test_build_change_when_first_logo_should_read_actualizado(self) -> None:
        change = build_change(_company_row("logo", "", "v1"))

        assert change is not None
        assert change.full == "Logo actualizado"

    def test_build_change_when_logo_removed_should_read_eliminado(self) -> None:
        change = build_change(_company_row("logo", "v987", ""))

        assert change is not None
        assert change.full == "Logo eliminado"
        assert "v987" not in change.full

    def test_build_change_when_stored_value_is_a_path_should_mask_it(self) -> None:
        change = build_change(
            _company_row(
                "logo",
                "company/logo/0192token/master.png",
                "",
            )
        )

        assert change is not None
        assert change.full == "Logo eliminado"
        assert "company/logo" not in change.full
        assert "master.png" not in change.full

    def test_build_change_when_shape_changes_should_keep_readable_names(self) -> None:
        change = build_change(_company_row("shape", "Cuadrada", "Redondeada"))

        assert change is not None
        assert change.full == "Cuadrada → Redondeada"

    def test_logo_replacement_when_rendered_should_hide_version_tokens(
        self, administrador: User
    ) -> None:
        _company_row("logo", "v987", "v988")

        body = page_body(audit_list_html(administrador))

        assert "Logo actualizado" in body
        assert "v987" not in body
        assert "v988" not in body

    def test_logo_removal_when_rendered_should_hide_the_previous_token(
        self, administrador: User
    ) -> None:
        _company_row("logo", "v987", "")

        body = page_body(audit_list_html(administrador))

        assert "Logo eliminado" in body
        assert "v987" not in body

    def test_shape_change_when_rendered_should_show_readable_shape_names(
        self, administrador: User
    ) -> None:
        _company_row("shape", "Cuadrada", "Redondeada")

        body = page_body(audit_list_html(administrador))

        assert "Cuadrada → Redondeada" in body

    def test_field_labels_when_rendered_should_name_logo_and_shape(
        self, administrador: User
    ) -> None:
        _company_row("logo", "v1", "v2")
        _company_row("shape", "Circular", "Cuadrada")

        body = page_body(audit_list_html(administrador))

        assert ">Logo</span>" in body
        assert ">Forma</span>" in body

    def test_one_row_per_changed_field_when_rendered_should_stay_two_rows(
        self, administrador: User
    ) -> None:
        _company_row("logo", "v1", "v2")
        _company_row("shape", "Circular", "Cuadrada")

        body = page_body(audit_list_html(administrador, {"module": "company"}))

        assert body.count("Identidad de la empresa") == 2
        assert "Logo actualizado" in body
        assert "Circular → Cuadrada" in body
