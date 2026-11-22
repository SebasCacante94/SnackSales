"""HTTP-seam tests for the activation screen and link (ticket 08).

``accounts:users_activation`` hands the Administrator a single-use activation
link for a General User in ``pending_invitation`` state, minted exclusively
from Django's standard reset machinery (``default_token_generator`` +
``password_reset_confirm``), made absolute with ``request.build_absolute_uri``
- no ``SITE_URL``/``BASE_URL`` and no parallel token flow. It is gated by
``users.view`` and 404s for non-manageable targets. A target who already has
a usable password or is inactive is redirected back to the detail screen with
an informative message instead of receiving a link.

The other half of the ticket is the public confirmation view: inactive
accounts are treated as an invalid link (``get_user -> None``), while the
standard token validity, expiry, password form and single-use behavior are
preserved. A successful save records exactly one ``USER_UPDATED`` audit row
for the ``password`` field with no old/new value and never the hash;
opening the page or failing validation records nothing.
"""

import re
from typing import cast

import pytest
from django.contrib.auth.tokens import default_token_generator
from django.test import Client
from django.test.utils import override_settings
from django.urls import reverse
from django.utils.encoding import force_bytes
from django.utils.http import urlsafe_base64_encode

from apps.accounts.models import User
from apps.accounts.tests.factories import AdminFactory, VendorFactory
from apps.accounts.tests.http_auth import _admin_with, _login
from apps.audit.models import AuditLog

pytestmark = pytest.mark.django_db


def _pending_invitation_user() -> User:
    """Return an active General User whose password is not usable."""
    vendor = cast(User, VendorFactory())
    vendor.set_unusable_password()
    vendor.save(update_fields=["password"])
    return vendor


def _activation_url(user: User) -> str:
    uidb64 = urlsafe_base64_encode(force_bytes(user.pk))
    token = default_token_generator.make_token(user)
    return reverse(
        "accounts:password_reset_confirm", kwargs={"uidb64": uidb64, "token": token}
    )


def _extract_link(markup: str) -> str:
    """Return the activation link rendered in the readonly input."""
    match = re.search(
        r'id="activation-link"\s+x-ref="activationLink"\s+type="text"\s+readonly\s+value="([^"]+)"',
        markup,
    )
    assert match is not None, "no activation-link input found"
    return match.group(1)


class TestActivationScreenPermission:
    """The route inherits the ``users.view`` gate and the target guard."""

    def test_without_users_view_is_forbidden(self) -> None:
        admin = _admin_with("users.create")
        vendor = _pending_invitation_user()

        response = _login(admin).get(
            reverse("accounts:users_activation", args=[vendor.pk])
        )

        assert response.status_code == 403

    def test_404s_for_administrator_target(self) -> None:
        target = cast(User, AdminFactory(is_superuser=False))
        admin = _admin_with("users.view")

        response = _login(admin).get(
            reverse("accounts:users_activation", args=[target.pk])
        )

        assert response.status_code == 404

    def test_404s_for_actor_target(self) -> None:
        admin = _admin_with("users.view")

        response = _login(admin).get(
            reverse("accounts:users_activation", args=[admin.pk])
        )

        assert response.status_code == 404

    def test_anonymous_redirects_to_login(self) -> None:
        vendor = _pending_invitation_user()

        response = Client().get(reverse("accounts:users_activation", args=[vendor.pk]))

        assert response.status_code == 302
        assert "login" in response["Location"]


class TestActivationScreenLink:
    """The screen shows a valid, absolute, single-source token link."""

    def test_pending_user_gets_valid_absolute_link_with_uid_and_token(self) -> None:
        vendor = _pending_invitation_user()
        admin = _admin_with("users.view")

        response = _login(admin).get(
            reverse("accounts:users_activation", args=[vendor.pk])
        )
        content = response.content.decode()

        assert response.status_code == 200
        assert vendor.get_full_name() in content
        assert vendor.email in content
        assert "Copiar enlace" in content

        link = _extract_link(content)
        assert link.startswith("http://testserver/")
        uidb64 = urlsafe_base64_encode(force_bytes(vendor.pk))
        token = default_token_generator.make_token(vendor)
        assert link.endswith(f"/{uidb64}/{token}/")
        assert default_token_generator.check_token(vendor, token)

    def test_link_is_read_only_input(self) -> None:
        vendor = _pending_invitation_user()

        content = (
            _login(_admin_with("users.view"))
            .get(reverse("accounts:users_activation", args=[vendor.pk]))
            .content.decode()
        )

        assert 'type="text"' in content
        assert "readonly" in content
        assert 'name="password"' not in content

    def test_expiration_derived_from_default_timeout(self) -> None:
        vendor = _pending_invitation_user()

        content = (
            _login(_admin_with("users.view"))
            .get(reverse("accounts:users_activation", args=[vendor.pk]))
            .content.decode()
        )

        # Django's PASSWORD_RESET_TIMEOUT default is three days; the value is
        # rendered inside its own span, so assert the sentence and the value.
        assert "expira en" in content
        assert "3 días" in content

    @override_settings(PASSWORD_RESET_TIMEOUT=3600)
    def test_expiration_reflects_overridden_timeout(self) -> None:
        vendor = _pending_invitation_user()

        content = (
            _login(_admin_with("users.view"))
            .get(reverse("accounts:users_activation", args=[vendor.pk]))
            .content.decode()
        )

        assert "expira en" in content
        assert "1 hora" in content


class TestActivationScreenRedirects:
    """A target that cannot be activated is sent back with a message."""

    def test_user_with_usable_password_redirects_to_detail(self) -> None:
        vendor = cast(User, VendorFactory())
        admin = _admin_with("users.view")
        http = _login(admin)
        detail = reverse("accounts:users_detail", args=[vendor.pk])

        response = http.get(reverse("accounts:users_activation", args=[vendor.pk]))

        assert response.status_code == 302
        assert response["Location"].endswith(detail)
        followed = http.get(response["Location"])
        assert "ya tiene una contraseña activa" in followed.content.decode()

    def test_inactive_user_redirects_to_detail(self) -> None:
        vendor = cast(User, VendorFactory(is_active=False))
        admin = _admin_with("users.view")
        http = _login(admin)
        detail = reverse("accounts:users_detail", args=[vendor.pk])

        response = http.get(reverse("accounts:users_activation", args=[vendor.pk]))

        assert response.status_code == 302
        assert response["Location"].endswith(detail)
        followed = http.get(response["Location"])
        assert "está inactivo" in followed.content.decode()


class TestConfirmRejectsInactive:
    """An inactive account never completes activation or a reset."""

    def test_get_with_valid_token_renders_invalid_link(self) -> None:
        vendor = cast(User, VendorFactory(is_active=False))

        response = Client().get(_activation_url(vendor))

        assert response.status_code == 200
        content = response.content.decode()
        assert "no es válido o ha expirado" in content
        assert 'name="new_password1"' not in content

    def test_post_with_valid_token_does_not_change_password(self) -> None:
        vendor = cast(User, VendorFactory(is_active=False))
        http = Client()

        response = http.post(
            _activation_url(vendor),
            {
                "new_password1": "NuevaClaveSegura2026!",
                "new_password2": "NuevaClaveSegura2026!",
            },
        )

        assert response.status_code == 200
        assert "no es válido o ha expirado" in response.content.decode()
        vendor.refresh_from_db()
        assert vendor.check_password("password123")
        assert (
            AuditLog.objects.filter(
                action=AuditLog.Action.USER_UPDATED, entity_type="accounts.user"
            ).count()
            == 0
        )


class TestConfirmCompleteFlow:
    """An active pending user completes the standard single-use flow."""

    def test_full_flow_resets_password_and_audits_once(self) -> None:
        vendor = _pending_invitation_user()
        http = Client()
        new_password = "NuevaClaveSegura2026!"

        confirm = http.get(_activation_url(vendor))
        assert confirm.status_code == 302
        assert confirm["Location"].endswith("set-password/")

        form_page = http.get(confirm["Location"])
        assert form_page.status_code == 200
        assert 'name="new_password1"' in form_page.content.decode()
        # Opening the page records nothing.
        assert (
            AuditLog.objects.filter(
                action=AuditLog.Action.USER_UPDATED, entity_type="accounts.user"
            ).count()
            == 0
        )

        completed = http.post(
            confirm["Location"],
            {"new_password1": new_password, "new_password2": new_password},
        )
        assert completed.status_code == 302
        assert completed["Location"].endswith(
            reverse("accounts:password_reset_complete")
        )

        vendor.refresh_from_db()
        assert vendor.check_password(new_password)

        rows = AuditLog.objects.filter(
            action=AuditLog.Action.USER_UPDATED,
            entity_type="accounts.user",
            entity_id=vendor.pk,
        )
        assert rows.count() == 1
        row = rows.get()
        assert row.field == "password"
        assert row.user_id == vendor.pk
        assert not row.old_value
        assert not row.new_value
        assert new_password not in (row.old_value or "", row.new_value or "")

    def test_audit_records_never_contain_the_hash(self) -> None:
        vendor = _pending_invitation_user()
        http = Client()
        new_password = "NuevaClaveSegura2026!"

        confirm = http.get(_activation_url(vendor))
        http.post(
            confirm["Location"],
            {"new_password1": new_password, "new_password2": new_password},
        )

        row = AuditLog.objects.get(
            action=AuditLog.Action.USER_UPDATED,
            entity_type="accounts.user",
            entity_id=vendor.pk,
        )
        vendor.refresh_from_db()
        assert "pbkdf2" not in (row.old_value or "", row.new_value or "")

    def test_invalid_post_records_no_audit(self) -> None:
        vendor = _pending_invitation_user()
        http = Client()

        confirm = http.get(_activation_url(vendor))
        response = http.post(
            confirm["Location"],
            {
                "new_password1": "NuevaClaveSegura2026!",
                "new_password2": "OtraClaveSegura2026!",
            },
        )

        assert response.status_code == 200
        vendor.refresh_from_db()
        assert not vendor.has_usable_password()
        assert (
            AuditLog.objects.filter(
                action=AuditLog.Action.USER_UPDATED, entity_type="accounts.user"
            ).count()
            == 0
        )

    def test_short_password_is_refused_before_activation(self) -> None:
        """The activation link shares the reset form and its policy."""
        vendor = _pending_invitation_user()
        http = Client()

        confirm = http.get(_activation_url(vendor))
        response = http.post(
            confirm["Location"],
            {"new_password1": "Corta1", "new_password2": "Corta1"},
        )

        assert response.status_code == 200
        assert "La contraseña debe tener al menos 15 caracteres." in (
            response.content.decode()
        )
        vendor.refresh_from_db()
        assert not vendor.has_usable_password()
        assert (
            AuditLog.objects.filter(
                action=AuditLog.Action.USER_UPDATED, entity_type="accounts.user"
            ).count()
            == 0
        )


class TestConfirmSingleUse:
    """Once used, the original link stops working."""

    def test_original_link_is_invalid_after_a_successful_reset(self) -> None:
        vendor = _pending_invitation_user()
        http = Client()
        original = _activation_url(vendor)

        confirm = http.get(original)
        http.post(
            confirm["Location"],
            {
                "new_password1": "NuevaClaveSegura2026!",
                "new_password2": "NuevaClaveSegura2026!",
            },
        )

        again = http.get(original)
        assert again.status_code == 200
        assert "no es válido o ha expirado" in again.content.decode()
