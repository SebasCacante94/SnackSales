"""Integration tests for the Usuarios module list (accounts:users_list).

The list is the first custom Administrator surface of the Usuarios module
inside the Application Shell. It is fully query-string driven (``q``,
``status``, ``page``), so these integration tests assert over the HTTP seam:
permission gating, inclusion/exclusion, search and filter semantics,
pagination, the two empty states, the permissions column, the state badges and
the permission-aware row actions. Client-side HTMX/Alpine behavior is not
tested.

The list must manage *exclusively* General Users (``Usuario general`` members,
excluding Administrators, superusers and the actor); the derived state and its
queryset predicates are the ticket-01 helpers, asserted here as they are used.
"""

from typing import cast

import pytest
from django.contrib.auth.models import Permission
from django.db import connection
from django.test import Client
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from apps.accounts.models import User, UserPermissionOverride
from apps.accounts.services import UserStatus
from apps.accounts.tests.factories import (
    AdminFactory,
    AdministratorFactory,
    UserFactory,
    VendorFactory,
)
from apps.accounts.tests.http_auth import _admin_with, _login
from apps.accounts.views import UserListState

pytestmark = pytest.mark.django_db

# A permission every General User may be revoked from; used as an override
# target because the Permisos column counts overrides, not their subject.
OVERRIDE_CODENAMES = ("products.view", "customers.view")


def _pending_invitation_user() -> User:
    """Return an active General User whose password is not usable."""
    vendor = cast(User, VendorFactory())
    vendor.set_unusable_password()
    vendor.save(update_fields=["password"])
    return vendor


def _revoke(vendor: User, *codenames: str) -> None:
    """Record explicit revoke overrides for ``vendor``."""
    for codename in codenames:
        UserPermissionOverride.objects.create(
            user=vendor,
            permission=Permission.objects.get(codename=codename),
        )


class TestListPermissions:
    def test_view_permission_holder_can_reach_list(self) -> None:
        admin = _admin_with("users.view")

        response = _login(admin).get(reverse("accounts:users_list"))

        assert response.status_code == 200
        content = response.content.decode()
        assert "Gestión de usuarios" in content
        assert 'class="shell-sidebar' in content
        assert '<main id="main-content"' in content

    def test_missing_users_view_is_forbidden(self) -> None:
        admin = _admin_with("users.create")

        response = _login(admin).get(reverse("accounts:users_list"))

        assert response.status_code == 403

    def test_user_without_any_catalog_permission_is_forbidden(self) -> None:
        response = _login(_admin_with()).get(reverse("accounts:users_list"))

        assert response.status_code == 403

    def test_anonymous_redirects_to_login(self) -> None:
        response = Client().get(reverse("accounts:users_list"))

        assert response.status_code == 302
        assert "login" in response["Location"]

    def test_superuser_is_denied_the_business_list(self) -> None:
        """The technical superuser never reaches a business screen (ADR 0014)."""
        response = _login(cast(User, AdminFactory())).get(
            reverse("accounts:users_list")
        )

        assert response.status_code == 302
        assert response["Location"] == reverse("admin:index")


class TestListInclusion:
    def test_shows_only_general_users(self) -> None:
        vendor = cast(User, VendorFactory())
        UserFactory(email="plain@example.com")
        admin_target = cast(User, AdminFactory(is_superuser=False))
        UserFactory(email="super@example.com", is_superuser=True)
        actor = cast(User, AdministratorFactory())

        response = _login(actor).get(reverse("accounts:users_list"))

        content = response.content.decode()
        assert vendor.email in content
        assert "plain@example.com" not in content
        assert admin_target.email not in content
        assert "super@example.com" not in content

    def test_actor_is_excluded_from_their_own_list(self) -> None:
        """A General User who can view the list never manages themselves."""
        actor = cast(User, VendorFactory(email="actor@example.com"))
        actor.user_permissions.add(Permission.objects.get(codename="users.view"))
        other = cast(User, VendorFactory(email="other@example.com"))

        response = _login(actor).get(reverse("accounts:users_list"))

        content = response.content.decode()
        assert other.email in content
        assert "actor@example.com" not in content


class TestSearch:
    def test_search_matches_first_last_and_email(self) -> None:
        cast(
            User,
            VendorFactory(
                first_name="Marcela", last_name="Restrepo", email="marcela@shop.com"
            ),
        )
        cast(User, VendorFactory(email="otro@shop.com"))
        admin = _admin_with("users.view")

        for token in ("Marcela", "Restrepo", "marcela@shop.com"):
            response = _login(admin).get(reverse("accounts:users_list"), {"q": token})
            content = response.content.decode()
            assert "marcela@shop.com" in content, token
            assert "otro@shop.com" not in content, token

    def test_search_is_case_insensitive(self) -> None:
        cast(User, VendorFactory(email="Marcela@Shop.com"))
        admin = _admin_with("users.view")

        for token in ("marcela", "MARCELA", "MaRcElA"):
            response = _login(admin).get(reverse("accounts:users_list"), {"q": token})
            assert "Marcela@Shop.com" in response.content.decode(), token

    def test_multi_token_search_is_and(self) -> None:
        cast(User, VendorFactory(first_name="Ana", last_name="Gomez"))
        cast(User, VendorFactory(first_name="Ana", last_name="Perez"))
        admin = _admin_with("users.view")

        response = _login(admin).get(reverse("accounts:users_list"), {"q": "Ana Gomez"})

        content = response.content.decode()
        assert "Gomez" in content
        assert "Perez" not in content

    def test_search_input_targets_results_container_for_surgical_swap(self) -> None:
        cast(User, VendorFactory())
        admin = _admin_with("users.view")

        content = _login(admin).get(reverse("accounts:users_list")).content.decode()

        assert 'hx-target="#user-list-results"' in content
        assert 'hx-select="#user-list-results"' in content
        assert 'hx-trigger="input changed delay:300ms"' in content


class TestStatusFilter:
    def test_default_filter_shows_active_including_pending(self) -> None:
        active = cast(User, VendorFactory(email="enabled@example.com"))
        pending = _pending_invitation_user()
        inactive = cast(
            User, VendorFactory(email="paused@example.com", is_active=False)
        )
        admin = _admin_with("users.view")

        content = _login(admin).get(reverse("accounts:users_list")).content.decode()

        assert active.email in content
        assert pending.email in content
        assert inactive.email not in content

    def test_inactive_filter(self) -> None:
        active = cast(User, VendorFactory(email="enabled@example.com"))
        inactive = cast(
            User, VendorFactory(email="paused@example.com", is_active=False)
        )
        admin = _admin_with("users.view")

        content = (
            _login(admin)
            .get(reverse("accounts:users_list"), {"status": "inactivos"})
            .content.decode()
        )

        assert inactive.email in content
        assert active.email not in content

    def test_pending_invitation_filter(self) -> None:
        active = cast(User, VendorFactory(email="enabled@example.com"))
        pending = _pending_invitation_user()
        admin = _admin_with("users.view")

        content = (
            _login(admin)
            .get(reverse("accounts:users_list"), {"status": "pendientes"})
            .content.decode()
        )

        assert pending.email in content
        assert active.email not in content

    def test_todos_filter_shows_every_state(self) -> None:
        active = cast(User, VendorFactory(email="enabled@example.com"))
        pending = _pending_invitation_user()
        inactive = cast(
            User, VendorFactory(email="paused@example.com", is_active=False)
        )
        admin = _admin_with("users.view")

        content = (
            _login(admin)
            .get(reverse("accounts:users_list"), {"status": "todos"})
            .content.decode()
        )

        assert active.email in content
        assert pending.email in content
        assert inactive.email in content

    def test_unknown_status_falls_back_to_default(self) -> None:
        active = cast(User, VendorFactory(email="enabled@example.com"))
        admin = _admin_with("users.view")

        response = _login(admin).get(
            reverse("accounts:users_list"), {"status": "bogus"}
        )

        assert response.context["status"] == "activos"
        assert active.email in response.content.decode()


class TestListState:
    def test_url_always_serializes_status_and_omits_default_page(self) -> None:
        state = UserListState()

        assert state.url() == f"{reverse('accounts:users_list')}?status=activos"
        assert "page=" not in state.url()

    def test_page_override_preserved_for_pagination_links(self) -> None:
        state = UserListState(q="ana", status="inactivos")

        page_two = state.url(page="2")

        assert "page=2" in page_two
        assert "q=ana" in page_two
        assert "status=inactivos" in page_two


class TestPagination:
    def test_paginates_twenty_five_per_page(self) -> None:
        for _ in range(27):
            VendorFactory()
        admin = _admin_with("users.view")

        first = _login(admin).get(reverse("accounts:users_list"))
        second = _login(admin).get(reverse("accounts:users_list"), {"page": "2"})

        assert first.context["page_obj"].paginator.num_pages == 2
        assert len(first.context["rows"]) == 25
        assert len(second.context["rows"]) == 2
        first_content = first.content.decode()
        assert 'hx-target="#user-list-results"' in first_content
        assert 'hx-select="#user-list-results"' in first_content

    def test_search_result_resets_to_first_page(self) -> None:
        for _ in range(27):
            VendorFactory()
        admin = _admin_with("users.view")

        response = _login(admin).get(reverse("accounts:users_list"), {"q": "vendor"})

        assert response.context["page_obj"].number == 1


class TestEmptyStates:
    def test_no_general_users_shows_empty_catalog(self) -> None:
        admin = _admin_with("users.view")

        content = _login(admin).get(reverse("accounts:users_list")).content.decode()

        assert "Aún no hay usuarios registrados" in content
        assert "No se encontraron usuarios con estos filtros" not in content

    def test_filters_matching_nothing_offer_clear(self) -> None:
        cast(User, VendorFactory(email="someone@example.com"))
        admin = _admin_with("users.view")

        content = (
            _login(admin)
            .get(reverse("accounts:users_list"), {"q": "zzz-no-match"})
            .content.decode()
        )

        assert "No se encontraron usuarios con estos filtros" in content
        assert reverse("accounts:users_list") in content


class TestPermissionsColumn:
    def test_shows_revoked_count_without_technical_codes(self) -> None:
        vendor = cast(User, VendorFactory(email="locked@example.com"))
        _revoke(vendor, *OVERRIDE_CODENAMES)
        admin = _admin_with("users.view")

        content = _login(admin).get(reverse("accounts:users_list")).content.decode()

        assert "2 revocados" in content
        assert "products.view" not in content

    def test_empty_when_no_revocations(self) -> None:
        cast(User, VendorFactory(email="free@example.com"))
        admin = _admin_with("users.view")

        content = _login(admin).get(reverse("accounts:users_list")).content.decode()

        assert "revocado" not in content

    def test_row_count_does_not_grow_with_revocations(self) -> None:
        _revoke(cast(User, VendorFactory()), *OVERRIDE_CODENAMES)
        admin = _admin_with("users.view")
        http = _login(admin)
        url = reverse("accounts:users_list")

        with CaptureQueriesContext(connection) as baseline:
            http.get(url)
        for _ in range(10):
            _revoke(cast(User, VendorFactory()), *OVERRIDE_CODENAMES)
        with CaptureQueriesContext(connection) as inflated:
            http.get(url)

        assert len(inflated.captured_queries) == len(baseline.captured_queries)


class TestStateBadges:
    def test_renders_one_badge_per_derived_state(self) -> None:
        cast(User, VendorFactory(email="enabled@example.com"))
        _pending_invitation_user()
        cast(User, VendorFactory(email="paused@example.com", is_active=False))
        admin = _admin_with("users.view")

        content = (
            _login(admin)
            .get(reverse("accounts:users_list"), {"status": "todos"})
            .content.decode()
        )

        assert ">Activo<" in content
        assert "Invitación pendiente" in content
        assert ">Inactivo<" in content


class TestRowActions:
    def test_view_only_shows_detail_action(self) -> None:
        vendor = cast(User, VendorFactory())
        admin = _admin_with("users.view")

        content = _login(admin).get(reverse("accounts:users_list")).content.decode()

        assert reverse("accounts:users_detail", args=[vendor.pk]) in content
        assert "Editar" not in content
        assert "Gestionar permisos" not in content
        assert "Desactivar" not in content

    def test_update_permission_shows_edit(self) -> None:
        cast(User, VendorFactory())
        admin = _admin_with("users.view", "users.update")

        content = _login(admin).get(reverse("accounts:users_list")).content.decode()

        assert "Editar" in content

    def test_permissions_permission_shows_manage_entry(self) -> None:
        vendor = cast(User, VendorFactory())
        admin = _admin_with("users.view", "users.permissions")

        content = _login(admin).get(reverse("accounts:users_list")).content.decode()

        assert reverse("accounts:user_permissions", args=[vendor.pk]) in content
        assert "Gestionar permisos" in content

    def test_deactivate_permission_shows_state_action(self) -> None:
        vendor = cast(User, VendorFactory())
        admin = _admin_with("users.view", "users.deactivate")

        content = _login(admin).get(reverse("accounts:users_list")).content.decode()

        assert "Desactivar" in content
        assert 'data-confirm-field-action="deactivate"' in content
        assert 'data-confirm-field-scope="list"' in content
        assert reverse("accounts:users_toggle_status", args=[vendor.pk]) in content

    def test_inactive_user_offers_activate(self) -> None:
        cast(User, VendorFactory(is_active=False))
        admin = _admin_with("users.view", "users.deactivate")

        content = (
            _login(admin)
            .get(reverse("accounts:users_list"), {"status": "inactivos"})
            .content.decode()
        )

        assert "Activar" in content

    def test_pending_invitation_offers_activation_link(self) -> None:
        pending = _pending_invitation_user()
        admin = _admin_with("users.view")

        content = (
            _login(admin)
            .get(reverse("accounts:users_list"), {"status": "pendientes"})
            .content.decode()
        )

        assert reverse("accounts:users_activation", args=[pending.pk]) in content
        assert "Copiar enlace de activación" in content

    def test_activation_link_hidden_for_plain_active_user(self) -> None:
        cast(User, VendorFactory())
        admin = _admin_with("users.view")

        content = _login(admin).get(reverse("accounts:users_list")).content.decode()

        assert "Copiar enlace de activación" not in content


class TestPlaceholderRoutes:
    """The list links to screens that later tickets build; each has a real,
    gated route now, and the target guard 404s for non-manageable Users."""

    def test_create_requires_users_create(self) -> None:
        admin = _admin_with("users.view")

        response = _login(admin).get(reverse("accounts:users_create"))

        assert response.status_code == 403

    def test_create_holder_reaches_stub_in_shell(self) -> None:
        admin = _admin_with("users.create")

        response = _login(admin).get(reverse("accounts:users_create"))

        assert response.status_code == 200
        assert 'class="shell-sidebar' in response.content.decode()

    def test_create_form_should_render_standard_input_styles_and_placeholders(
        self,
    ) -> None:
        admin = _admin_with("users.create")

        content = _login(admin).get(reverse("accounts:users_create")).content.decode()

        standard_classes = (
            "w-full rounded border border-gray-300 px-3 py-2 text-sm",
            "focus:border-black focus:outline-none focus:ring-1 focus:ring-black",
        )
        for field_name in ("first_name", "last_name", "email"):
            field = content.split(f'name="{field_name}"', 1)[1].split(">", 1)[0]
            assert all(style in field for style in standard_classes), field_name

        assert 'placeholder="Nombre del usuario"' in content
        assert 'placeholder="Apellido del usuario"' in content
        assert 'placeholder="usuario@ejemplo.com"' in content

    def test_create_form_when_valid_should_create_user_and_redirect(self) -> None:
        admin = _admin_with("users.create")
        http = _login(admin)

        response = http.post(
            reverse("accounts:users_create"),
            data={
                "first_name": "Ana",
                "last_name": "Gómez",
                "email": "ana.gomez@example.com",
            },
        )

        assert response.status_code == 302
        created = User.objects.get(email="ana.gomez@example.com")
        assert response["Location"] == reverse(
            "accounts:users_detail", args=[created.pk]
        )

    def test_detail_renders_for_general_user(self) -> None:
        vendor = cast(User, VendorFactory())
        admin = _admin_with("users.view")

        response = _login(admin).get(reverse("accounts:users_detail", args=[vendor.pk]))

        assert response.status_code == 200

    def test_detail_404s_for_administrator_target(self) -> None:
        target = cast(User, AdminFactory(is_superuser=False))
        admin = _admin_with("users.view")

        response = _login(admin).get(reverse("accounts:users_detail", args=[target.pk]))

        assert response.status_code == 404

    def test_detail_404s_for_superuser_target(self) -> None:
        target = cast(User, AdminFactory())
        admin = _admin_with("users.view")

        response = _login(admin).get(reverse("accounts:users_detail", args=[target.pk]))

        assert response.status_code == 404

    def test_detail_403_and_404_are_not_confused(self) -> None:
        target = cast(User, AdminFactory(is_superuser=False))
        without_permission = _admin_with("users.create")

        forbidden = _login(without_permission).get(
            reverse("accounts:users_detail", args=[target.pk])
        )

        assert forbidden.status_code == 403

    def test_update_requires_users_update(self) -> None:
        vendor = cast(User, VendorFactory())
        admin = _admin_with("users.view")

        response = _login(admin).get(reverse("accounts:users_update", args=[vendor.pk]))

        assert response.status_code == 403

    def test_activation_404s_for_non_general_target(self) -> None:
        target = cast(User, AdminFactory(is_superuser=False))
        admin = _admin_with("users.view")

        response = _login(admin).get(
            reverse("accounts:users_activation", args=[target.pk])
        )

        assert response.status_code == 404

    def test_derived_status_enum_values_are_stable(self) -> None:
        """The template compares against these literals; pin them."""
        assert UserStatus.ACTIVE == "active"
        assert UserStatus.PENDING_INVITATION == "pending_invitation"
        assert UserStatus.INACTIVE == "inactive"
