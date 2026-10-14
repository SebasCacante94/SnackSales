"""Tests for the read-only AuditLog Django Admin.

Covers the two requirements that matter: the audit log is browseable only
from the superuser-only Admin console (ADR 0014; the ``audit.view`` catalog
gate survives at the ``ModelAdmin`` level but is unreachable over HTTP once
the site is superuser-only), and no add/change/delete surface exists for it
(ADR 0002 / NFR-006).
"""

import pytest
from django.contrib.auth import get_user_model
from django.test import Client
from django.urls import reverse

from apps.accounts.tests.factories import AdminFactory, VendorFactory
from apps.audit.models import AuditLog
from apps.audit.tests.factories import AuditLogFactory

User = get_user_model()

ADMIN_EMAIL = "audit-admin@example.com"
ADMIN_PASSWORD = "password123"


def _make_audit_rows() -> None:
    """Seed a couple of audit rows so the list view has content to show."""
    AuditLogFactory(action=AuditLog.Action.PRICE_CHANGED, field="price")
    AuditLogFactory(
        action=AuditLog.Action.USER_DEACTIVATED,
        entity_type="accounts.user",
        entity_id="123e4567-e89b-12d3-a456-426614174001",
        field="is_active",
        old_value="true",
        new_value="false",
    )


def _changelist_url() -> str:
    """Return the admin changelist URL for the audit log."""
    return reverse("admin:audit_auditlog_changelist")


@pytest.mark.django_db
class TestAuditLogAdminPermissions:
    """The audit admin is reachable only from the superuser-only console."""

    def test_anonymous_user_should_be_redirected_to_login(self) -> None:
        """Anonymous users cannot view the audit log."""
        response = Client().get(_changelist_url())
        assert response.status_code == 302
        assert "login" in response["Location"]

    def test_non_superuser_should_be_redirected_to_login(self) -> None:
        """A non-superuser is bounced from the Admin console (ADR 0014)."""
        vendor = VendorFactory(email="vendor-no-perm@example.com", is_staff=True)
        vendor.set_password(ADMIN_PASSWORD)
        vendor.save()
        client = Client()
        assert client.login(email=vendor.email, password=ADMIN_PASSWORD)
        response = client.get(_changelist_url())
        assert response.status_code == 302
        assert "login" in response["Location"]

    def test_changelist_should_render_audit_rows(self) -> None:
        """The read-only changelist renders the seeded audit rows."""
        _make_audit_rows()
        admin = AdminFactory(email=ADMIN_EMAIL)
        admin.set_password(ADMIN_PASSWORD)
        admin.save()
        client = Client()
        assert client.login(email=ADMIN_EMAIL, password=ADMIN_PASSWORD)
        response = client.get(_changelist_url())
        assert response.status_code == 200
        assert "PRICE_CHANGED" in response.content.decode()

    def test_superuser_should_view_changelist(self) -> None:
        """Superusers bypass the explicit permission."""
        _make_audit_rows()
        admin = AdminFactory(email=ADMIN_EMAIL, is_superuser=True)
        admin.set_password(ADMIN_PASSWORD)
        admin.save()
        client = Client()
        assert client.login(email=ADMIN_EMAIL, password=ADMIN_PASSWORD)
        response = client.get(_changelist_url())
        assert response.status_code == 200

    def test_no_mutation_surface_should_exist(self) -> None:
        """The audit log cannot be added, edited, or deleted via Admin."""
        _make_audit_rows()
        admin = AdminFactory(email=ADMIN_EMAIL, is_superuser=True)
        admin.set_password(ADMIN_PASSWORD)
        admin.save()
        client = Client()
        assert client.login(email=ADMIN_EMAIL, password=ADMIN_PASSWORD)

        assert client.get(reverse("admin:audit_auditlog_add")).status_code == 403
        log = AuditLog.objects.first()
        assert log is not None
        change_url = reverse("admin:audit_auditlog_change", args=[log.pk])
        assert client.post(change_url, {}).status_code == 403
        delete_url = reverse("admin:audit_auditlog_delete", args=[log.pk])
        assert client.get(delete_url).status_code == 403
        assert client.post(delete_url, {"post": "yes"}).status_code == 403

    def test_change_page_should_deny_non_superusers(self) -> None:
        """A non-superuser cannot reach an AuditLog change page (ADR 0014)."""
        _make_audit_rows()
        log = AuditLog.objects.first()
        assert log is not None
        change_url = reverse("admin:audit_auditlog_change", args=[log.pk])
        vendor = VendorFactory(email="vendor-no-perm2@example.com", is_staff=True)
        vendor.set_password(ADMIN_PASSWORD)
        vendor.save()
        client = Client()
        assert client.login(email=vendor.email, password=ADMIN_PASSWORD)
        response = client.get(change_url)
        assert response.status_code == 302
        assert "login" in response["Location"]
