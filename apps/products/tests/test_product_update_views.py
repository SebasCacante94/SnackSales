"""Tests for the Administrator product edit screen (products:update, ticket 05).

The "Editar producto" flow at ``/productos/<uuid>/editar/``, gated by
``products.update`` and rendered inside the Application Shell with
``active_nav = "products:admin_list"``. The GET preloads the Product's name,
code, and description into the form; ``is_active`` is never a field, so a
tampered POST cannot change state and inactive Products stay editable. The
photo lifecycle (ADR 0008, ticket 05) surfaces as three states: no signal
keeps the stored photo, a new file replaces it, and ``clear_photo`` removes
it - the form forces ``clear_photo`` off whenever a new file is present
(replace wins over the contradictory "replace and remove" request before it
reaches the service, which keeps its own guard). Validation is two-staged:
the form reuses ``validate_product_photo`` for early feedback, while
``update_product`` remains the authority. Success is POST -> redirect -> GET
to the detail screen with a confirmation message; domain rejections re-render
the same page with inline errors preserving the submitted values. An unknown
UUID 404s.
"""

import re
from typing import cast
from uuid import uuid4

import pytest
from django.core.files.storage import default_storage
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client as DjangoTestClient
from django.test import TestCase
from django.urls import reverse

from apps.accounts.models import User
from apps.accounts.tests.factories import AdminFactory
from apps.audit.models import AuditLog
from apps.products.exceptions import (
    PHOTO_NOT_IMAGE_MESSAGE,
    PHOTO_TOO_LARGE_MESSAGE,
)
from apps.products.models import Product
from apps.products.tests.factories import ProductFactory
from apps.products.tests.http_auth import _admin_with, _login
from apps.products.tests.photo import make_photo
from apps.products.validators import MAX_PRODUCT_PHOTO_SIZE
from tests.markup import control_opening_tag

pytestmark = pytest.mark.django_db

_ACTIVE_NAV_RE = re.compile(r'<main id="main-content"[^>]*\sdata-active-nav="([^"]*)"')

NAME_ERROR_MESSAGE = "El nombre del producto es obligatorio."
SUCCESS_MESSAGE = "Producto actualizado correctamente."


def _update_url(pk: object) -> str:
    return reverse("products:update", args=[pk])


def _detail_url(pk: object) -> str:
    return reverse("products:detail", args=[pk])


def _clear_photo_label_tag(markup: str) -> str:
    """Return the opening tag of the stored-photo removal label."""
    match = re.search(
        r'<label\b[^>]*\bx-show="hasStoredPhoto[^"]*"[^>]*>',
        markup,
        re.DOTALL,
    )
    assert match is not None, "no stored-photo removal label in the markup"
    return match.group(0)


def _update_data(**overrides: object) -> dict[str, object]:
    """Return valid update POST data, overridable per field."""
    data: dict[str, object] = {
        "name": "Papas Aurora Bolsa Grande",
        "code": "PAP-001",
        "description": "Bolsa grande de 200 g",
    }
    data.update(overrides)
    return data


class TestUpdatePermissions:
    """Access is gated by the ``products.update`` catalog permission."""

    def test_update_permission_holder_can_reach_form(self) -> None:
        admin = _admin_with("products.update")
        product = ProductFactory()

        response = _login(admin).get(_update_url(product.pk))

        assert response.status_code == 200

    def test_missing_products_update_is_forbidden(self) -> None:
        admin = _admin_with("products.view")
        product = ProductFactory()

        response = _login(admin).get(_update_url(product.pk))

        assert response.status_code == 403

    def test_user_without_any_catalog_permission_is_forbidden(self) -> None:
        admin = _admin_with()
        product = ProductFactory()

        response = _login(admin).get(_update_url(product.pk))

        assert response.status_code == 403

    def test_anonymous_redirects_to_login(self) -> None:
        product = ProductFactory()

        response = DjangoTestClient().get(_update_url(product.pk))

        assert response.status_code == 302
        assert "login" in response["Location"]

    def test_superuser_is_denied_the_business_form(self) -> None:
        """The technical superuser never reaches a business screen (ADR 0014)."""
        product = ProductFactory()

        response = _login(cast(User, AdminFactory())).get(_update_url(product.pk))

        assert response.status_code == 302
        assert response["Location"] == reverse("admin:index")


class TestUpdateShell:
    """Application Shell and active_nav contract."""

    def test_renders_inside_application_shell(self) -> None:
        admin = _admin_with("products.update")
        product = ProductFactory()

        content = _login(admin).get(_update_url(product.pk)).content.decode()

        assert 'class="shell-sidebar' in content
        assert '<main id="main-content"' in content

    def test_active_nav_is_products_admin_list(self) -> None:
        admin = _admin_with("products.update")
        product = ProductFactory()

        content = _login(admin).get(_update_url(product.pk)).content.decode()

        match = _ACTIVE_NAV_RE.search(content)
        assert match is not None
        assert match.group(1) == "products:admin_list"

    def test_page_title_is_editar_producto(self) -> None:
        admin = _admin_with("products.update")
        product = ProductFactory()

        content = _login(admin).get(_update_url(product.pk)).content.decode()

        assert 'data-page-title="Editar producto"' in content


class TestUpdateFormRender:
    """The rendered form preloads the Product and exposes the edit contract."""

    def test_form_preloads_current_values(self) -> None:
        admin = _admin_with("products.update")
        product = ProductFactory(
            name="Papas Cítricas", code="P-099", description="sabor limón"
        )

        content = _login(admin).get(_update_url(product.pk)).content.decode()

        assert f'value="{product.name}"' in content
        assert f'value="{product.code}"' in content
        assert product.description in content

    def test_all_editable_fields_present(self) -> None:
        admin = _admin_with("products.update")
        product = ProductFactory()

        content = _login(admin).get(_update_url(product.pk)).content.decode()

        assert 'name="csrfmiddlewaretoken"' in content
        for name in ("name", "code", "description", "photo", "clear_photo"):
            assert f'name="{name}"' in content, name

    def test_status_is_not_a_form_field(self) -> None:
        admin = _admin_with("products.update")
        product = ProductFactory()

        content = _login(admin).get(_update_url(product.pk)).content.decode()

        assert 'name="status"' not in content
        assert 'name="is_active"' not in content

    def test_form_declares_post_multipart_with_csrf(self) -> None:
        admin = _admin_with("products.update")
        product = ProductFactory()

        content = _login(admin).get(_update_url(product.pk)).content.decode()

        assert 'method="post"' in content
        assert 'enctype="multipart/form-data"' in content

    def test_cancel_action_links_back_to_product_detail(self) -> None:
        admin = _admin_with("products.update")
        product = ProductFactory()

        content = _login(admin).get(_update_url(product.pk)).content.decode()

        assert "Cancelar" in content
        assert _detail_url(product.pk) in content

    def test_inactive_product_shows_inactivo_badge(self) -> None:
        admin = _admin_with("products.update")
        product = ProductFactory(is_active=False)

        content = _login(admin).get(_update_url(product.pk)).content.decode()

        assert "Inactivo" in content

    def test_product_without_photo_renders_placeholder(self) -> None:
        admin = _admin_with("products.update")
        product = ProductFactory()

        content = _login(admin).get(_update_url(product.pk)).content.decode()

        assert 'class="h-16 w-16 text-gray-300"' in content

    def test_product_with_photo_renders_stored_photo(self) -> None:
        admin = _admin_with("products.update")
        product = ProductFactory(photo=make_photo(name="guardada"))

        content = _login(admin).get(_update_url(product.pk)).content.decode()

        assert product.photo.url in content

    def test_photo_controls_should_be_cloaked_when_nothing_is_stored(self) -> None:
        """UIX-100: no first-paint flash on a Product without a photo."""
        admin = _admin_with("products.update")
        product = ProductFactory()

        content = _login(admin).get(_update_url(product.pk)).content.decode()

        cancel = control_opening_tag(content, "Cancelar selección")
        assert 'x-show="hasSelection"' in cancel
        assert "x-cloak" in cancel
        assert "x-cloak" in _clear_photo_label_tag(content)

    def test_stored_photo_should_show_the_clear_control_without_cloak(self) -> None:
        """A stored photo has a real control to show on arrival."""
        admin = _admin_with("products.update")
        product = ProductFactory(photo=make_photo(name="guardada"))

        content = _login(admin).get(_update_url(product.pk)).content.decode()
        label = _clear_photo_label_tag(content)

        assert "x-cloak" not in label
        assert 'x-show="hasStoredPhoto && !hasSelection"' in label


class TestUpdateSuccess:
    """A valid POST persists through update_product and PRG-redirects."""

    def test_successful_update_persists_edited_fields(self) -> None:
        admin = _admin_with("products.update")
        product = ProductFactory(name="Antes")

        response = _login(admin).post(
            _update_url(product.pk),
            _update_data(name="Papas Limón", code="NEW", description="ahora"),
        )

        assert response.status_code == 302
        product.refresh_from_db()
        assert product.name == "Papas Limón"
        assert product.code == "NEW"
        assert product.description == "ahora"

    def test_redirect_points_to_edited_product_detail(self) -> None:
        admin = _admin_with("products.update")
        product = ProductFactory()

        response = _login(admin).post(_update_url(product.pk), _update_data())

        assert response.status_code == 302
        assert response["Location"].endswith(_detail_url(product.pk))

    def test_confirmation_message_appears_after_redirect(self) -> None:
        admin = _admin_with("products.update", "products.view")
        http = _login(admin)
        product = ProductFactory()

        response = http.post(_update_url(product.pk), _update_data())
        followed = http.get(response["Location"])

        assert SUCCESS_MESSAGE in followed.content.decode()

    def test_per_field_audit_rows_record_actual_changes(self) -> None:
        admin = _admin_with("products.update")
        product = ProductFactory(name="Antes", code="OLD", description="v1")

        _login(admin).post(
            _update_url(product.pk),
            _update_data(name="Después", code="NEW", description="v2"),
        )

        rows = list(
            AuditLog.objects.filter(
                action=AuditLog.Action.PRODUCT_UPDATED, entity_id=product.pk
            ).order_by("field")
        )
        by_field = {row.field: row for row in rows}
        assert set(by_field) == {"name", "code", "description"}
        assert by_field["name"].old_value == "Antes"
        assert by_field["name"].new_value == "Después"
        assert by_field["name"].user_id == admin.pk

    def test_edited_audit_row_emitted_once_per_field(self) -> None:
        admin = _admin_with("products.update")
        product = ProductFactory(name="Antes")

        _login(admin).post(_update_url(product.pk), _update_data())

        rows = AuditLog.objects.filter(
            action=AuditLog.Action.PRODUCT_UPDATED, entity_id=product.pk
        )
        assert rows.count() == 3

    def test_tampered_is_active_parameter_is_ignored(self) -> None:
        admin = _admin_with("products.update")
        product = ProductFactory(name="Antes")

        response = _login(admin).post(
            _update_url(product.pk), _update_data(is_active=False)
        )

        assert response.status_code == 302
        product.refresh_from_db()
        assert product.is_active is True

    def test_inactive_product_edit_keeps_it_inactive(self) -> None:
        admin = _admin_with("products.update")
        product = ProductFactory(is_active=False, name="Antes")

        _login(admin).post(_update_url(product.pk), _update_data())

        product.refresh_from_db()
        assert product.is_active is False
        assert product.name == "Papas Aurora Bolsa Grande"


class TestUpdatePhotoStates:
    """The three photo states map to the service's photo/clear_photo seam."""

    def test_no_photo_signal_keeps_stored_photo(self) -> None:
        admin = _admin_with("products.update")
        product = ProductFactory(photo=make_photo(name="vieja"))
        stored_before = product.photo.name
        assert stored_before

        _login(admin).post(
            _update_url(product.pk),
            _update_data(),
        )

        product.refresh_from_db()
        assert product.photo.name == stored_before
        assert default_storage.exists(stored_before)

    def test_new_file_replaces_photo_and_old_file_removed_on_commit(self) -> None:
        admin = _admin_with("products.update")
        product = ProductFactory(photo=make_photo(name="vieja"))
        old_name = product.photo.name
        assert old_name

        with TestCase.captureOnCommitCallbacks(execute=True):
            _login(admin).post(
                _update_url(product.pk),
                _update_data(photo=make_photo(name="nueva")),
            )

        product.refresh_from_db()
        new_name = product.photo.name
        assert new_name
        assert new_name != old_name
        assert not default_storage.exists(old_name)

    def test_clear_photo_removes_photo_and_file(self) -> None:
        admin = _admin_with("products.update")
        product = ProductFactory(photo=make_photo(name="vieja"))
        old_name = product.photo.name
        assert old_name

        with TestCase.captureOnCommitCallbacks(execute=True):
            response = _login(admin).post(
                _update_url(product.pk),
                _update_data(clear_photo=True),
            )

        assert response.status_code == 302
        product.refresh_from_db()
        assert not product.photo
        assert not default_storage.exists(old_name)

    def test_replace_wins_over_contradictory_remove_request(self) -> None:
        """A new file plus ``clear_photo`` is normalized to a plain replace."""
        admin = _admin_with("products.update")
        product = ProductFactory(photo=make_photo(name="vieja"))
        old_name = product.photo.name
        assert old_name

        with TestCase.captureOnCommitCallbacks(execute=False) as callbacks:
            response = _login(admin).post(
                _update_url(product.pk),
                _update_data(photo=make_photo(name="nueva"), clear_photo=True),
            )
        for callback in callbacks:
            callback()

        assert response.status_code == 302
        product.refresh_from_db()
        new_name = product.photo.name
        assert new_name
        assert new_name != old_name
        assert not default_storage.exists(old_name)


class TestUpdateRejection:
    """Rejected saves re-render inline, preserving the submitted values."""

    def test_blank_name_shows_service_error_inline_and_changes_nothing(self) -> None:
        admin = _admin_with("products.update")
        product = ProductFactory(name="Antes", code="OLD")

        response = _login(admin).post(_update_url(product.pk), _update_data(name=""))
        content = response.content.decode()

        assert response.status_code == 200
        assert NAME_ERROR_MESSAGE in content
        assert "Traceback" not in content
        product.refresh_from_db()
        assert product.name == "Antes"
        assert product.code == "OLD"

    def test_entered_data_preserved_after_name_rejection(self) -> None:
        admin = _admin_with("products.update")
        product = ProductFactory(name="Antes")

        response = _login(admin).post(
            _update_url(product.pk), _update_data(name="", code="PAP-777")
        )
        content = response.content.decode()

        assert response.status_code == 200
        assert 'value="PAP-777"' in content
        assert NAME_ERROR_MESSAGE in content

    def test_invalid_photo_rejected_inline_and_keeps_original(self) -> None:
        admin = _admin_with("products.update")
        product = ProductFactory(photo=make_photo(name="vieja"))
        stored_before = product.photo.name
        assert stored_before
        fake = SimpleUploadedFile("falso.jpg", b"esto no es una imagen")

        response = _login(admin).post(_update_url(product.pk), _update_data(photo=fake))
        content = response.content.decode()

        assert response.status_code == 200
        assert PHOTO_NOT_IMAGE_MESSAGE in content
        assert "Traceback" not in content
        product.refresh_from_db()
        assert product.photo.name == stored_before

    def test_oversized_photo_rejected_inline(self) -> None:
        admin = _admin_with("products.update")
        product = ProductFactory()
        oversized = SimpleUploadedFile(
            "grande.jpg",
            b"\x00" * (MAX_PRODUCT_PHOTO_SIZE + 1),
            content_type="image/jpeg",
        )

        response = _login(admin).post(
            _update_url(product.pk), _update_data(photo=oversized)
        )
        content = response.content.decode()

        assert response.status_code == 200
        assert PHOTO_TOO_LARGE_MESSAGE in content
        assert product.photo == Product.objects.get(pk=product.pk).photo


class TestUpdateHttpBehavior:
    """HTTP semantics: unknown UUID 404s, GET never mutates."""

    def test_get_does_not_change_the_product(self) -> None:
        admin = _admin_with("products.update")
        product = ProductFactory(name="Antes")

        _login(admin).get(_update_url(product.pk))

        product.refresh_from_db()
        assert product.name == "Antes"

    def test_unknown_uuid_returns_404(self) -> None:
        admin = _admin_with("products.update")

        response = _login(admin).get(_update_url(uuid4()))

        assert response.status_code == 404

    def test_unknown_uuid_post_returns_404(self) -> None:
        admin = _admin_with("products.update")

        response = _login(admin).post(_update_url(uuid4()), _update_data())

        assert response.status_code == 404
