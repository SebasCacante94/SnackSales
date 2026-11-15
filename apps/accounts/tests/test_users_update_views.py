"""Integration tests for the Usuarios edit screen (accounts:users_update).

The "Editar usuario" screen is the ticket-06 surface: it edits only Nombre,
Apellido and Correo of a manageable General User, never password, group,
permissions or state. These tests assert over the HTTP seam - permission
gating, target-guard 404s, preload, the per-field update, the editable and
unique email, the amber note, the ignored tampered POST, the PRG to the
detail screen and the per-field audit trail.
"""

from typing import cast
from uuid import uuid4

import pytest
from django.urls import reverse

from apps.accounts.models import User
from apps.accounts.tests.factories import AdminFactory, VendorFactory
from apps.accounts.tests.http_auth import _admin_with, _login
from apps.audit.models import AuditLog

AMBER_NOTE = (
    "Si cambias el correo, los enlaces de activación que ya hayas "
    "copiado dejarán de funcionar."
)

pytestmark = pytest.mark.django_db


def _update_url(vendor: User) -> str:
    return reverse("accounts:users_update", args=[vendor.pk])


class TestUpdatePermissions:
    def test_get_when_actor_lacks_update_permission_should_return_403(self) -> None:
        vendor = cast(User, VendorFactory())
        admin = _admin_with("users.view")

        response = _login(admin).get(_update_url(vendor))

        assert response.status_code == 403

    def test_post_when_actor_lacks_update_permission_should_return_403(self) -> None:
        vendor = cast(User, VendorFactory())
        admin = _admin_with("users.view")

        response = _login(admin).post(_update_url(vendor), data={})

        assert response.status_code == 403

    def test_get_when_actor_is_superuser_should_redirect_to_admin(self) -> None:
        """The technical superuser is denied every business route (ADR 0014)."""
        vendor = cast(User, VendorFactory())
        admin = _admin_with()
        admin.is_superuser = True
        admin.save(update_fields=["is_superuser"])

        response = _login(admin).get(_update_url(vendor))

        assert response.status_code == 302
        assert response["Location"] == reverse("admin:index")


class TestUpdateTargetGuard:
    """The shared guard 404s for anything that is not a manageable General User."""

    def test_get_when_target_is_administrator_should_return_404(self) -> None:
        target = cast(User, AdminFactory(is_superuser=False))
        admin = _admin_with("users.update")

        response = _login(admin).get(_update_url(target))

        assert response.status_code == 404

    def test_get_when_target_is_superuser_should_return_404(self) -> None:
        target = cast(User, AdminFactory())
        admin = _admin_with("users.update")

        response = _login(admin).get(_update_url(target))

        assert response.status_code == 404

    def test_get_when_target_is_the_actor_should_return_404(self) -> None:
        actor = _admin_with("users.update")

        response = _login(actor).get(_update_url(actor))

        assert response.status_code == 404

    def test_get_when_target_does_not_exist_should_return_404(self) -> None:
        admin = _admin_with("users.update")

        response = _login(admin).get(reverse("accounts:users_update", args=[uuid4()]))

        assert response.status_code == 404


class TestUpdateGetPreloads:
    def test_get_should_preload_identity_fields(self) -> None:
        vendor = cast(User, VendorFactory(first_name="Ana María", last_name="Gómez"))
        admin = _admin_with("users.update")

        content = _login(admin).get(_update_url(vendor)).content.decode()

        assert 'name="first_name" value="Ana María"' in content
        assert 'name="last_name" value="Gómez"' in content
        assert f'name="email" value="{vendor.email}"' in content

    def test_get_should_render_only_identity_fields(self) -> None:
        """No password, group, permission or state input is ever rendered."""
        vendor = cast(User, VendorFactory())
        admin = _admin_with("users.update")
        content = _login(admin).get(_update_url(vendor)).content.decode()

        for forbidden in (
            'name="password"',
            'name="is_active"',
            'name="is_staff"',
            'name="is_superuser"',
            'name="groups"',
            'name="user_permissions"',
        ):
            assert forbidden not in content, f"rendered forbidden input {forbidden}"
        assert 'name="first_name"' in content
        assert 'name="last_name"' in content
        assert 'name="email"' in content

    def test_get_should_render_amber_note_next_to_email(self) -> None:
        vendor = cast(User, VendorFactory())
        admin = _admin_with("users.update")

        content = _login(admin).get(_update_url(vendor)).content.decode()

        assert AMBER_NOTE in content


class TestUpdatePostValid:
    def test_post_when_valid_should_persist_and_prg_to_detail_with_message(
        self,
    ) -> None:
        vendor = cast(User, VendorFactory(first_name="Antes", last_name="Usuario"))
        actor = _admin_with("users.update", "users.view")
        http = _login(actor)

        response = http.post(
            _update_url(vendor),
            data={
                "first_name": "Ana María",
                "last_name": "Gómez Pérez",
                "email": "nuevo@example.com",
            },
        )

        vendor.refresh_from_db()
        assert vendor.first_name == "Ana María"
        assert vendor.last_name == "Gómez Pérez"
        assert vendor.email == "nuevo@example.com"
        assert response.status_code == 302
        detail = response["Location"]
        assert detail == reverse("accounts:users_detail", args=[vendor.pk])
        # Same client: the PRG'd success message lives in its session.
        assert b"Usuario actualizado correctamente" in http.get(detail).content

    def test_post_when_email_changes_should_persist_it(self) -> None:
        vendor = cast(User, VendorFactory())
        admin = _admin_with("users.update")

        _login(admin).post(
            _update_url(vendor),
            data={
                "first_name": vendor.first_name,
                "last_name": vendor.last_name,
                "email": "correo-nuevo@example.com",
            },
        )

        vendor.refresh_from_db()
        assert vendor.email == "correo-nuevo@example.com"

    def test_post_when_email_is_unchanged_should_not_trip_uniqueness(self) -> None:
        """The uniqueness check excludes the target's own email."""
        vendor = cast(User, VendorFactory())
        admin = _admin_with("users.update")

        response = _login(admin).post(
            _update_url(vendor),
            data={
                "first_name": "Nombre",
                "last_name": "Nuevo",
                "email": vendor.email,
            },
        )

        vendor.refresh_from_db()
        assert vendor.first_name == "Nombre"
        assert response.status_code == 302

    def test_post_when_target_is_inactive_should_keep_state_inactive(self) -> None:
        vendor = cast(User, VendorFactory(is_active=False))
        admin = _admin_with("users.update")

        _login(admin).post(
            _update_url(vendor),
            data={
                "first_name": "Ana",
                "last_name": "Gómez",
                "email": vendor.email,
            },
        )

        vendor.refresh_from_db()
        assert vendor.is_active is False
        assert vendor.first_name == "Ana"

    def test_post_when_tampered_with_privilege_fields_should_ignore_them(self) -> None:
        """An adulterated POST cannot flip state or privileges from this screen."""
        vendor = cast(User, VendorFactory())
        admin = _admin_with("users.update")
        group_names_before = set(vendor.groups.values_list("name", flat=True))
        permission_codenames_before = set(
            vendor.user_permissions.values_list("codename", flat=True)
        )

        response = _login(admin).post(
            _update_url(vendor),
            data={
                "first_name": "Ana",
                "last_name": "Gómez",
                "email": vendor.email,
                "is_active": "false",
                "is_staff": "true",
                "is_superuser": "true",
                "groups": [
                    str(pk) for pk in vendor.groups.values_list("pk", flat=True)
                ],
                "user_permissions": ["1", "2"],
            },
        )

        vendor.refresh_from_db()
        assert response.status_code == 302
        assert vendor.is_active is True
        assert vendor.is_staff is False
        assert vendor.is_superuser is False
        assert set(vendor.groups.values_list("name", flat=True)) == group_names_before
        assert (
            set(vendor.user_permissions.values_list("codename", flat=True))
            == permission_codenames_before
        )

    def test_post_when_fields_change_should_audit_each_one(self) -> None:
        vendor = cast(User, VendorFactory())
        actor = _admin_with("users.update")

        _login(actor).post(
            _update_url(vendor),
            data={
                "first_name": "Ana",
                "last_name": "Gómez",
                "email": "auditado@example.com",
            },
        )

        rows = AuditLog.objects.filter(
            action=AuditLog.Action.USER_UPDATED,
            entity_type="accounts.user",
            entity_id=vendor.pk,
        )
        assert {row.field for row in rows} == {"email", "first_name", "last_name"}
        assert all(row.user_id == actor.pk for row in rows)


class TestUpdatePostInvalid:
    def test_post_when_email_belongs_to_another_user_should_reject_inline(
        self,
    ) -> None:
        vendor = cast(User, VendorFactory())
        other = cast(User, VendorFactory())
        actor = _admin_with("users.update")
        content = (
            _login(actor)
            .post(
                _update_url(vendor),
                data={
                    "first_name": "Ana",
                    "last_name": "Gómez",
                    "email": other.email,
                },
            )
            .content.decode()
        )

        vendor.refresh_from_db()
        assert vendor.email != other.email
        assert "Ya existe un usuario registrado con este correo electrónico." in content
        # The submitted values are preserved on the re-rendered form.
        assert 'name="first_name" value="Ana"' in content

    def test_post_when_name_is_blank_should_reject_inline(self) -> None:
        vendor = cast(User, VendorFactory())
        actor = _admin_with("users.update")
        content = (
            _login(actor)
            .post(
                _update_url(vendor),
                data={"first_name": "   ", "last_name": "Gómez", "email": vendor.email},
            )
            .content.decode()
        )

        vendor.refresh_from_db()
        assert vendor.first_name != ""
        # Whitespace-only collapses to an empty value before the field is
        # cleaned, so the field-specific required error renders inline.
        assert "El nombre es obligatorio." in content
        assert "Este campo es obligatorio." not in content

    def test_post_when_all_fields_are_blank_should_name_each_required_field(
        self,
    ) -> None:
        """The edit form inherits UIX-090's field-specific messages."""
        vendor = cast(User, VendorFactory())
        actor = _admin_with("users.update")
        content = (
            _login(actor)
            .post(
                _update_url(vendor),
                data={"first_name": "", "last_name": "", "email": ""},
            )
            .content.decode()
        )

        assert "El nombre es obligatorio." in content
        assert "El apellido es obligatorio." in content
        assert "El correo electrónico es obligatorio." in content
        assert "Este campo es obligatorio." not in content

    def test_post_when_form_is_invalid_should_not_persist_and_keep_values(
        self,
    ) -> None:
        vendor = cast(User, VendorFactory())
        actor = _admin_with("users.update")
        content = (
            _login(actor)
            .post(
                _update_url(vendor),
                data={"first_name": "", "last_name": "", "email": "no-es-un-correo"},
            )
            .content.decode()
        )

        vendor.refresh_from_db()
        assert vendor.email != "no-es-un-correo"
        assert "Ingresa un correo electrónico válido." in content
        assert "Este campo es obligatorio." not in content
        assert content.count('name="first_name"') == 1
