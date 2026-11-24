"""HTTP tests for the "Mi perfil" identity screen (My Profile ticket 05).

The self-service profile screen is a capability of every active account, not
a catalog permission: any authenticated User reaches it, including one who
effectively holds nothing. These tests assert over the HTTP seam - access
(anonymous, authenticated, permission-less), the read-only identity block
(Nombre, Apellido, Correo, Rol), the role label for the four account states,
the email help text, the inline error on an invalid submission, the PRG with
its success message, the write-free no-op, the tamper-proof target (always the
User in session) and the per-field audit trail.

The password card is covered in ``test_my_profile_password.py``; this module
owns the identity card, whose POSTs carry the shared ``form=identity``
discriminator (a missing one is a 400, exercised in the password module).
"""

from typing import cast

import pytest
from django.test import Client
from django.urls import reverse

from apps.accounts.models import User
from apps.accounts.tests.factories import AdminFactory, UserFactory, VendorFactory
from apps.audit.models import AuditLog
from tests.sessions import screen_markup, signed_in_as

pytestmark = pytest.mark.django_db

SUCCESS_MESSAGE = "Datos personales actualizados correctamente."
UNCHANGED_MESSAGE = "No hubo cambios en tus datos personales."


def _url() -> str:
    return reverse("accounts:my_profile")


class TestMyProfileAccess:
    """Authentication is the only barrier; catalogue permissions are not."""

    def test_get_when_anonymous_should_redirect_to_login(self) -> None:
        response = Client().get(_url())

        assert response.status_code == 302
        assert reverse("accounts:login") in response["Location"]
        assert _url() in response["Location"]

    def test_get_when_vendor_should_return_200(self) -> None:
        vendor = cast(User, VendorFactory())

        response = signed_in_as(vendor).get(_url())

        assert response.status_code == 200

    def test_get_when_administrator_should_return_200(
        self, administrador: User
    ) -> None:
        response = signed_in_as(administrador).get(_url())

        assert response.status_code == 200

    def test_get_when_user_holds_no_permission_should_return_200(self) -> None:
        """The screen is not gated by the permission catalogue."""
        user = cast(User, UserFactory())

        response = signed_in_as(user).get(_url())

        assert response.status_code == 200


class TestMyProfileReadOnlyBlock:
    """The read-only block shows Nombre, Apellido, Correo and Rol."""

    def test_get_should_render_the_four_identity_labels(self) -> None:
        vendor = cast(User, VendorFactory())

        markup = screen_markup(signed_in_as(vendor).get(_url()))

        for label in ("Nombre", "Apellido", "Correo", "Rol"):
            assert label in markup

    def test_get_should_show_the_actor_values(self) -> None:
        user = cast(
            User, VendorFactory(first_name="Ana María", last_name="Gómez Pérez")
        )

        markup = screen_markup(signed_in_as(user).get(_url()))

        assert "Ana María" in markup
        assert "Gómez Pérez" in markup
        assert user.email in markup

    def test_get_when_superuser_should_redirect_to_admin(self) -> None:
        """The technical superuser never reaches a business screen (ADR 0014)."""
        user = cast(User, AdminFactory())

        response = signed_in_as(user).get(_url())

        assert response.status_code == 302
        assert response["Location"] == reverse("admin:index")

    def test_get_when_administrador_should_show_administrador_role(
        self, administrador: User
    ) -> None:
        markup = screen_markup(signed_in_as(administrador).get(_url()))

        assert "Administrador" in markup

    def test_get_when_usuario_general_should_show_usuario_general_role(self) -> None:
        user = cast(User, VendorFactory())

        markup = screen_markup(signed_in_as(user).get(_url()))

        assert "Usuario general" in markup

    def test_get_when_user_has_no_role_should_show_sin_rol_asignado(self) -> None:
        user = cast(User, UserFactory())

        markup = screen_markup(signed_in_as(user).get(_url()))

        assert "Sin rol asignado" in markup

    def test_get_when_usuario_general_should_show_admin_email_help(self) -> None:
        user = cast(User, VendorFactory())

        markup = screen_markup(signed_in_as(user).get(_url()))

        assert "contacta a tu Administrador" in markup

    def test_get_when_administrador_should_show_superuser_email_help(
        self, administrador: User
    ) -> None:
        markup = screen_markup(signed_in_as(administrador).get(_url()))

        assert "contacta a un superusuario" in markup

    def test_get_should_not_show_dates(self) -> None:
        """The profile never exposes date_joined or last_login."""
        user = cast(User, VendorFactory())

        markup = screen_markup(signed_in_as(user).get(_url()))

        assert "Último acceso" not in markup
        assert "Fecha de creación" not in markup

    def test_get_should_not_render_an_email_input(self) -> None:
        """Correo is read-only: there is no flow to change it."""
        user = cast(User, VendorFactory())

        markup = screen_markup(signed_in_as(user).get(_url()))

        assert 'name="email"' not in markup


class TestMyProfileIdentityForm:
    """The editable form carries only Nombre and Apellido, preloaded."""

    def test_get_should_preload_the_editable_names(self) -> None:
        user = cast(User, VendorFactory(first_name="Ana", last_name="Gómez"))

        markup = screen_markup(signed_in_as(user).get(_url()))

        assert 'name="first_name" value="Ana"' in markup
        assert 'name="last_name" value="Gómez"' in markup

    def test_get_should_render_only_the_name_inputs(self) -> None:
        user = cast(User, VendorFactory())

        markup = screen_markup(signed_in_as(user).get(_url()))

        for forbidden in (
            'name="email"',
            'name="is_active"',
            'name="is_staff"',
            'name="is_superuser"',
            'name="groups"',
            'name="user_permissions"',
        ):
            assert forbidden not in markup, f"rendered forbidden input {forbidden}"


class TestMyProfilePostValid:
    """A valid submission persists, PRGs and confirms; edits only the actor."""

    def test_post_when_valid_should_persist_and_prg_with_message(self) -> None:
        user = cast(User, VendorFactory(first_name="Antes", last_name="Usuario"))
        http = signed_in_as(user)

        response = http.post(
            _url(),
            data={
                "form": "identity",
                "first_name": "Ana María",
                "last_name": "Gómez Pérez",
            },
        )

        user.refresh_from_db()
        assert user.first_name == "Ana María"
        assert user.last_name == "Gómez Pérez"
        assert response.status_code == 302
        assert response["Location"] == _url()
        assert SUCCESS_MESSAGE.encode() in http.get(_url()).content

    def test_post_when_valid_should_use_the_transient_banner(self) -> None:
        """UIX-124: the acknowledgement gains the shared close control."""
        user = cast(User, VendorFactory(first_name="Antes", last_name="Usuario"))
        http = signed_in_as(user)

        http.post(
            _url(),
            data={
                "form": "identity",
                "first_name": "Ana María",
                "last_name": "Gómez Pérez",
            },
        )
        markup = screen_markup(http.get(_url()))

        assert SUCCESS_MESSAGE in markup
        assert 'data-auto-dismiss="4000"' in markup
        assert 'aria-label="Cerrar aviso"' in markup
        assert (
            'class="mb-3 flex items-center gap-3 rounded border px-4 py-3 text-sm'
            in markup
        )

    def test_post_without_real_change_should_confirm_without_writing(self) -> None:
        user = cast(User, VendorFactory(first_name="Ana", last_name="Gómez"))
        http = signed_in_as(user)

        response = http.post(
            _url(),
            data={"form": "identity", "first_name": "Ana", "last_name": "Gómez"},
        )
        user.refresh_from_db()
        markup = screen_markup(http.get(_url()))

        assert response.status_code == 302
        assert user.first_name == "Ana"
        assert user.last_name == "Gómez"
        assert UNCHANGED_MESSAGE in markup
        assert SUCCESS_MESSAGE not in markup
        assert 'aria-label="Cerrar aviso"' in markup
        # UIX-127: the blue information banner follows the same transient
        # lifecycle as the green success banner.
        assert 'data-auto-dismiss="4000"' in markup
        assert 'x-init="start()"' in markup
        assert not AuditLog.objects.filter(
            action=AuditLog.Action.USER_UPDATED, entity_id=user.pk
        ).exists()

    def test_post_when_tampered_should_ignore_unauthorized_fields(self) -> None:
        user = cast(User, VendorFactory())
        http = signed_in_as(user)
        group_names_before = set(user.groups.values_list("name", flat=True))
        permission_codenames_before = set(
            user.user_permissions.values_list("codename", flat=True)
        )

        response = http.post(
            _url(),
            data={
                "form": "identity",
                "first_name": "Ana",
                "last_name": "Gómez",
                "email": "otro@example.com",
                "is_active": "false",
                "is_staff": "true",
                "is_superuser": "true",
                "groups": ["1"],
                "user_permissions": ["1", "2"],
            },
        )

        user.refresh_from_db()
        assert response.status_code == 302
        assert user.email != "otro@example.com"
        assert user.is_active is True
        assert user.is_staff is False
        assert user.is_superuser is False
        assert set(user.groups.values_list("name", flat=True)) == group_names_before
        assert (
            set(user.user_permissions.values_list("codename", flat=True))
            == permission_codenames_before
        )

    def test_post_with_another_user_pk_should_edit_only_the_actor(self) -> None:
        """The edit target is always the User in session, never a submitted pk."""
        actor = cast(User, VendorFactory(first_name="Actor", last_name="Original"))
        other = cast(User, VendorFactory(first_name="Otro", last_name="Usuario"))
        http = signed_in_as(actor)

        response = http.post(
            _url(),
            data={
                "form": "identity",
                "pk": str(other.pk),
                "id": str(other.pk),
                "first_name": "Actor",
                "last_name": "Actualizado",
            },
        )

        actor.refresh_from_db()
        other.refresh_from_db()
        assert response.status_code == 302
        assert actor.last_name == "Actualizado"
        assert other.first_name == "Otro"
        assert other.last_name == "Usuario"

    def test_post_when_names_change_should_audit_each_field_with_actor(self) -> None:
        user = cast(User, VendorFactory())

        signed_in_as(user).post(
            _url(),
            data={"form": "identity", "first_name": "Ana", "last_name": "Gómez"},
        )

        rows = AuditLog.objects.filter(
            action=AuditLog.Action.USER_UPDATED,
            entity_type="accounts.user",
            entity_id=user.pk,
        )
        assert {row.field for row in rows} == {"first_name", "last_name"}
        assert all(row.user_id == user.pk for row in rows)


class TestMyProfilePostInvalid:
    """An invalid submission re-renders the full page with inline errors."""

    def test_post_when_first_name_blank_should_reject_inline(self) -> None:
        user = cast(User, VendorFactory(first_name="Ana", last_name="Gómez"))
        http = signed_in_as(user)

        response = http.post(
            _url(),
            data={"form": "identity", "first_name": "   ", "last_name": "Gómez"},
        )

        user.refresh_from_db()
        assert response.status_code == 200
        # ``strip`` runs before validation, so a whitespace-only value is
        # rejected by the required check with the error beside the field.
        assert "obligatorio" in screen_markup(response)
        assert user.first_name == "Ana"

    def test_post_when_last_name_blank_should_reject_inline(self) -> None:
        user = cast(User, VendorFactory(first_name="Ana", last_name="Gómez"))
        http = signed_in_as(user)

        response = http.post(
            _url(), data={"form": "identity", "first_name": "Ana", "last_name": ""}
        )

        user.refresh_from_db()
        assert response.status_code == 200
        assert "obligatorio" in screen_markup(response)
        assert user.last_name == "Gómez"

    def test_post_when_invalid_should_not_write_or_audit(self) -> None:
        user = cast(User, VendorFactory())
        http = signed_in_as(user)

        response = http.post(
            _url(), data={"form": "identity", "first_name": "", "last_name": ""}
        )

        assert response.status_code == 200
        assert not AuditLog.objects.filter(entity_id=user.pk).exists()

    def test_post_when_invalid_should_leave_the_password_form_unbound(self) -> None:
        user = cast(User, VendorFactory())

        response = signed_in_as(user).post(
            _url(), data={"form": "identity", "first_name": "", "last_name": ""}
        )

        assert response.context["form"].is_bound is True
        assert response.context["password_form"].is_bound is False

    def test_post_when_discriminator_missing_should_return_400(self) -> None:
        user = cast(User, VendorFactory(first_name="Ana", last_name="Gómez"))

        response = signed_in_as(user).post(
            _url(), data={"first_name": "Otro", "last_name": "Nombre"}
        )

        user.refresh_from_db()
        assert response.status_code == 400
        assert user.first_name == "Ana"
