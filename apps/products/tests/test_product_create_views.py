"""Tests for the Administrator product create screen (products:create, ticket 04).

The "Nuevo producto" flow at ``/productos/nuevo/``, gated by ``products.create``
and rendered inside the Application Shell with ``active_nav = "products:admin_list"``.
The form exposes a required name plus optional code, description, and photo -
the photo only through the product-specific ``_product_photo_input.html`` partial.
Validation is two-staged: the form reuses ``validate_product_photo`` for early
feedback, while ``create_product`` remains the authority (the service validates
the photo again). Products are always created active; a tampered ``is_active``
POST is ignored. Success is POST -> redirect -> GET to the detail screen with a
confirmation message; domain rejections re-render the same page with inline
errors preserving the submitted values.
"""

import re
from io import BytesIO
from typing import cast

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client as DjangoTestClient
from django.urls import reverse
from PIL import Image

from apps.accounts.models import User
from apps.accounts.tests.factories import AdminFactory, AdministratorFactory
from apps.audit.models import AuditLog
from apps.products.exceptions import (
    PHOTO_FORMAT_MESSAGE,
    PHOTO_NOT_IMAGE_MESSAGE,
    PHOTO_TOO_LARGE_MESSAGE,
)
from apps.products.models import Product
from apps.products.tests.http_auth import _admin_with, _login
from apps.products.tests.photo import make_photo
from apps.products.validators import MAX_PRODUCT_PHOTO_SIZE
from tests.markup import control_opening_tag

pytestmark = pytest.mark.django_db

_ACTIVE_NAV_RE = re.compile(r'<main id="main-content"[^>]*\sdata-active-nav="([^"]*)"')

NAME_ERROR_MESSAGE = "El nombre del producto es obligatorio."


def _create_url() -> str:
    return reverse("products:create")


def _detail_url(pk: object) -> str:
    return reverse("products:detail", args=[pk])


def _create_data(**overrides: object) -> dict[str, object]:
    """Return valid create POST data, overridable per field."""
    data: dict[str, object] = {
        "name": "Papas Aurora Bolsa Grande",
        "code": "",
        "description": "",
    }
    data.update(overrides)
    return data


class TestCreatePermissions:
    """Access is gated by the ``products.create`` catalog permission."""

    def test_create_permission_holder_can_reach_form(self) -> None:
        admin = _admin_with("products.create")

        response = _login(admin).get(_create_url())

        assert response.status_code == 200

    def test_missing_products_create_is_forbidden(self) -> None:
        admin = _admin_with("products.view")

        response = _login(admin).get(_create_url())

        assert response.status_code == 403

    def test_user_without_any_catalog_permission_is_forbidden(self) -> None:
        response = _login(_admin_with()).get(_create_url())

        assert response.status_code == 403

    def test_anonymous_redirects_to_login(self) -> None:
        response = DjangoTestClient().get(_create_url())

        assert response.status_code == 302
        assert "login" in response["Location"]

    def test_superuser_is_denied_the_business_form(self) -> None:
        """The technical superuser never reaches a business screen (ADR 0014)."""
        response = _login(cast(User, AdminFactory())).get(_create_url())

        assert response.status_code == 302
        assert response["Location"] == reverse("admin:index")


class TestCreateShell:
    """Application Shell and active_nav contract."""

    def test_renders_inside_application_shell(self) -> None:
        admin = _admin_with("products.create")

        response = _login(admin).get(_create_url())
        content = response.content.decode()

        assert 'class="shell-sidebar' in content
        assert '<main id="main-content"' in content

    def test_active_nav_is_products_admin_list(self) -> None:
        admin = _admin_with("products.create")

        content = _login(admin).get(_create_url()).content.decode()

        match = _ACTIVE_NAV_RE.search(content)
        assert match is not None
        assert match.group(1) == "products:admin_list"

    def test_page_title_is_crear_producto(self) -> None:
        admin = _admin_with("products.create")

        content = _login(admin).get(_create_url()).content.decode()

        assert 'data-page-title="Crear producto"' in content

    def test_exactly_one_sidebar_item_highlighted(self) -> None:
        admin = AdministratorFactory()

        content = _login(admin).get(_create_url()).content.decode()

        assert content.count('data-nav-name="products:admin_list"') == 1


class TestCreateFormRender:
    """The rendered form exposes the full creation contract."""

    def test_all_creation_fields_present(self) -> None:
        admin = _admin_with("products.create")

        content = _login(admin).get(_create_url()).content.decode()

        assert 'name="csrfmiddlewaretoken"' in content
        for name in ("name", "code", "description", "photo"):
            assert f'name="{name}"' in content, name

    def test_name_marks_required_and_optionals_do_not(self) -> None:
        admin = _admin_with("products.create")

        content = _login(admin).get(_create_url()).content.decode()

        assert 'for="id_name"' in content
        assert '<span class="text-red-600" aria-hidden="true">*</span>' in content
        assert content.count("(opcional)") >= 2

    def test_status_is_not_a_form_field(self) -> None:
        admin = _admin_with("products.create")

        content = _login(admin).get(_create_url()).content.decode()

        assert 'name="status"' not in content
        assert 'name="is_active"' not in content

    def test_form_declares_post_multipart_with_csrf(self) -> None:
        admin = _admin_with("products.create")

        content = _login(admin).get(_create_url()).content.decode()

        assert 'method="post"' in content
        assert 'enctype="multipart/form-data"' in content


class TestCreatePhotoPartial:
    """The photo field is served by the product-specific partial (ADR 0008)."""

    def test_photo_dropzone_should_make_the_whole_card_a_file_picker(self) -> None:
        admin = _admin_with("products.create")

        content = _login(admin).get(_create_url()).content.decode()

        dropzones = re.findall(r'<label\s+for="id_photo"\s+class="([^"]*)"', content)
        assert any(
            {"group", "flex", "cursor-pointer", "select-none"} <= set(classes.split())
            for classes in dropzones
        )
        assert "hover:border-blue-400" in content
        assert "focus-within:ring-2" in content
        assert content.count("cursor-pointer") >= 2

    def test_photo_input_renders_select_preview_and_remove(self) -> None:
        admin = _admin_with("products.create")

        content = _login(admin).get(_create_url()).content.decode()

        assert 'name="photo"' in content
        assert 'type="file"' in content
        assert 'accept="image/png,image/jpeg,image/webp"' in content
        assert "Quitar imagen" in content
        assert "Vista previa de la foto" in content
        assert 'class="h-16 w-16 text-gray-300"' in content

    def test_photo_input_should_use_the_shared_file_picker_style(self) -> None:
        """UIX-099: same soft-blue button and neutral status as Empresa."""
        admin = _admin_with("products.create")

        content = _login(admin).get(_create_url()).content.decode()
        input_tag = re.search(r'<input\b[^>]*\bname="photo"[^>]*>', content)
        assert input_tag is not None

        tag = input_tag.group(0)
        assert "file:cursor-pointer" in tag
        assert "group-hover:file:bg-blue-100" in tag
        assert "file:bg-blue-50" in tag
        assert "file:text-blue-700" in tag
        assert "file:border-0" in tag
        assert "file:rounded-md" in tag
        assert "file:font-semibold" in tag
        assert "hover:file:bg-blue-100" in tag
        assert "text-gray-600" in tag
        # The browser's native gray button and the blue status text are gone.
        assert "file:bg-gray-100" not in tag
        assert "file:text-gray-700" not in tag
        assert "file:border-r" not in tag
        assert " text-blue-700" not in tag

    def test_remove_button_should_be_cloaked_before_alpine_boots(self) -> None:
        """UIX-100: the remove control never paints on the create screen."""
        admin = _admin_with("products.create")

        content = _login(admin).get(_create_url()).content.decode()
        tag = control_opening_tag(content, "Quitar imagen")

        assert 'x-show="hasSelection"' in tag
        assert "x-cloak" in tag

    def test_photo_errors_should_hide_after_selecting_a_new_file(self) -> None:
        admin = _admin_with("products.create")
        invalid_photo = SimpleUploadedFile("falso.jpg", b"esto no es una imagen")

        content = (
            _login(admin)
            .post(_create_url(), _create_data(photo=invalid_photo))
            .content.decode()
        )

        assert 'x-show="!hasSelection"' in content
        assert "onFileSelected(event)" in content


class TestRequiredNameValidation:
    """Blank/whitespace names fail inline with the service's message."""

    def test_blank_name_shows_service_error_inline_and_creates_nothing(self) -> None:
        admin = _admin_with("products.create")

        response = _login(admin).post(_create_url(), _create_data(name=""))
        content = response.content.decode()

        assert response.status_code == 200
        assert NAME_ERROR_MESSAGE in content
        assert "Traceback" not in content
        assert not Product.objects.exists()

    def test_whitespace_only_name_shows_service_error_inline(self) -> None:
        admin = _admin_with("products.create")

        response = _login(admin).post(_create_url(), _create_data(name="   "))
        content = response.content.decode()

        assert response.status_code == 200
        assert NAME_ERROR_MESSAGE in content
        assert not Product.objects.exists()


class TestCreateSuccess:
    """A valid POST persists through create_product and PRG-redirects."""

    def test_successful_create_persists_an_active_product(self) -> None:
        admin = _admin_with("products.create")

        response = _login(admin).post(_create_url(), _create_data())

        assert response.status_code == 302
        product = Product.objects.get()
        assert product.name == "Papas Aurora Bolsa Grande"
        assert product.is_active is True

    def test_optional_code_and_description_persist(self) -> None:
        admin = _admin_with("products.create")

        response = _login(admin).post(
            _create_url(),
            _create_data(code="PAP-001", description="Bolsa grande de 200 g"),
        )

        assert response.status_code == 302
        product = Product.objects.get()
        assert product.code == "PAP-001"
        assert product.description == "Bolsa grande de 200 g"

    def test_optional_fields_absent_store_empty_defaults(self) -> None:
        admin = _admin_with("products.create")

        response = _login(admin).post(_create_url(), _create_data())

        assert response.status_code == 302
        product = Product.objects.get()
        assert product.code == ""
        assert product.description == ""
        assert not product.photo

    def test_tampered_is_active_parameter_is_ignored(self) -> None:
        admin = _admin_with("products.create")

        response = _login(admin).post(_create_url(), _create_data(is_active=False))

        assert response.status_code == 302
        assert Product.objects.get().is_active is True

    def test_redirect_points_to_new_product_detail(self) -> None:
        admin = _admin_with("products.create")

        response = _login(admin).post(_create_url(), _create_data())

        assert response.status_code == 302
        created = Product.objects.get()
        assert response["Location"].endswith(_detail_url(created.pk))

    def test_confirmation_message_appears_after_redirect(self) -> None:
        admin = _admin_with("products.create", "products.view")
        http = _login(admin)

        response = http.post(_create_url(), _create_data())
        followed = http.get(response["Location"])

        assert "Producto creado correctamente" in followed.content.decode()

    def test_product_created_audit_row_emitted_exactly_once(self) -> None:
        admin = _admin_with("products.create")

        response = _login(admin).post(_create_url(), _create_data())

        assert response.status_code == 302
        created = Product.objects.get()
        rows = AuditLog.objects.filter(
            action=AuditLog.Action.PRODUCT_CREATED,
            entity_type="products.product",
            entity_id=created.pk,
        )
        assert rows.count() == 1
        assert rows.get().user_id == admin.pk

    def test_successful_post_does_not_render_the_form_again(self) -> None:
        admin = _admin_with("products.create")

        response = _login(admin).post(_create_url(), _create_data())

        assert response.status_code == 302


class TestPreserveStateOnRejection:
    """A rejected save keeps everything the Administrator entered."""

    def test_entered_data_preserved_after_name_rejection(self) -> None:
        admin = _admin_with("products.create")

        response = _login(admin).post(
            _create_url(),
            _create_data(name="", code="PAP-777", description="sabor limón"),
        )
        content = response.content.decode()

        assert response.status_code == 200
        assert 'value="PAP-777"' in content
        assert "sabor limón" in content
        assert NAME_ERROR_MESSAGE in content
        assert not Product.objects.exists()


class TestCreateNavigation:
    """Back and cancel affordances keep the flow inside Gestión de productos."""

    def test_back_link_points_to_admin_list(self) -> None:
        admin = _admin_with("products.create")

        content = _login(admin).get(_create_url()).content.decode()

        assert reverse("products:admin_list") in content

    def test_cancel_action_links_back_to_admin_list(self) -> None:
        admin = _admin_with("products.create")

        content = _login(admin).get(_create_url()).content.decode()

        assert "Cancelar" in content
        assert reverse("products:admin_list") in content


class TestHttpBehavior:
    """HTTP semantics: GET only presents the form, POST creates."""

    def test_get_does_not_create_a_product(self) -> None:
        admin = _admin_with("products.create")

        _login(admin).get(_create_url())

        assert not Product.objects.exists()


class TestCreatePhotoUpload:
    """Photo uploads: accepted formats persist, invalid content never does."""

    @pytest.mark.parametrize("format_", ["JPEG", "PNG", "WEBP"])
    def test_supported_photo_format_persists(self, format_: str) -> None:
        admin = _admin_with("products.create")

        response = _login(admin).post(
            _create_url(), _create_data(photo=make_photo(format_))
        )

        assert response.status_code == 302
        created = Product.objects.get()
        photo_name = created.photo.name
        assert created.photo
        assert photo_name is not None
        assert photo_name.startswith("products/")

    def test_create_without_photo_succeeds(self) -> None:
        admin = _admin_with("products.create")

        response = _login(admin).post(_create_url(), _create_data())

        assert response.status_code == 302
        assert not Product.objects.get().photo

    def test_non_image_file_rejected_inline_and_creates_nothing(self) -> None:
        admin = _admin_with("products.create")
        fake = SimpleUploadedFile("falso.jpg", b"esto no es una imagen")

        response = _login(admin).post(_create_url(), _create_data(photo=fake))
        content = response.content.decode()

        assert response.status_code == 200
        assert PHOTO_NOT_IMAGE_MESSAGE in content
        assert "Traceback" not in content
        assert not Product.objects.exists()

    def test_oversized_file_rejected_inline(self) -> None:
        admin = _admin_with("products.create")
        oversized = SimpleUploadedFile(
            "grande.jpg",
            b"\x00" * (MAX_PRODUCT_PHOTO_SIZE + 1),
            content_type="image/jpeg",
        )

        response = _login(admin).post(_create_url(), _create_data(photo=oversized))
        content = response.content.decode()

        assert response.status_code == 200
        assert PHOTO_TOO_LARGE_MESSAGE in content
        assert "Traceback" not in content
        assert not Product.objects.exists()

    def test_unsupported_format_rejected_by_content(self) -> None:
        """A valid BMP named ``.png`` must fail on format, not extension."""
        admin = _admin_with("products.create")
        buffer = BytesIO()
        Image.new("RGB", (8, 8), color="blue").save(buffer, format="BMP")
        buffer.seek(0)
        bmp = SimpleUploadedFile("bmp.png", buffer.read(), content_type="image/png")

        response = _login(admin).post(_create_url(), _create_data(photo=bmp))
        content = response.content.decode()

        assert response.status_code == 200
        assert PHOTO_FORMAT_MESSAGE in content
        assert not Product.objects.exists()

    def test_photo_error_attached_to_photo_field_inline(self) -> None:
        admin = _admin_with("products.create")
        fake = SimpleUploadedFile("falso.jpg", b"no soy una imagen")

        content = (
            _login(admin)
            .post(_create_url(), _create_data(name="", photo=fake))
            .content.decode()
        )

        assert 'for="id_photo"' in content
        assert PHOTO_NOT_IMAGE_MESSAGE in content
