"""The Empresa page and its raster editor (company identity ticket 03).

The page is the only in-shell surface that writes the global logo. These tests
exercise what an Administrator reads and receives at the HTTP boundary: the
page state, the permission and navigation rules, the HTMX versus no-JavaScript
answers, and the persisted singleton, version and audit rows. The Cropper
interaction itself is a manual browser seam (ADR 0019); the markup and script
contract that makes that seam possible is pinned here without introducing a
JavaScript test harness.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import cast
from unittest.mock import patch

import pytest
from django.conf import settings
from django.contrib.auth.models import Permission
from django.core.files.uploadedfile import SimpleUploadedFile
from django.http import HttpResponse
from django.test import Client, override_settings
from django.urls import reverse
from django.utils.html import escape

from apps.accounts.models import User, UserPermissionOverride
from apps.accounts.tests.factories import AdminFactory
from apps.audit.models import AuditLog
from apps.company.models import COMPANY_LOGO_ID, CompanyLogo, CompanyLogoVersion
from apps.company.services import set_company_logo
from apps.company.tests.images import logo_upload, transparent_logo_upload
from apps.company.tests.support import administrator, vendor
from tests.markup import (
    anchor_with_nav_name,
    input_opening_tag,
    page_body,
    page_head,
    sidebar_markup,
)
from tests.sessions import signed_in_as

pytestmark = pytest.mark.django_db

COMPANY_NAME = "Snacho's"
ESCAPED_COMPANY_NAME = escape(COMPANY_NAME)

IDENTITY_TEMPLATE = Path(settings.BASE_DIR) / "templates" / "company" / "identity.html"


def _url() -> str:
    """Return the Empresa page URL."""
    return reverse("company:identity")


def _html(response: HttpResponse) -> str:
    """Decode a rendered response."""
    return response.content.decode()


def _body(response: HttpResponse) -> str:
    """Return the screen region of a full shell response."""
    return page_body(_html(response))


def _logo() -> CompanyLogo:
    """Return the current logo singleton."""
    return CompanyLogo.objects.get(pk=COMPANY_LOGO_ID)


def _revoke_logo_permission(user: User) -> None:
    """Record a standing revoke of the one logo codename."""
    UserPermissionOverride.objects.create(
        user=user,
        permission=Permission.objects.get(codename="company.manage_logo"),
    )


def _stored_logo(actor: User) -> CompanyLogo:
    """Store one valid logo for the current identity."""
    return set_company_logo(actor=actor, image=logo_upload(size=1024))


class TestAccess:
    """The page exists only for an authorized business Administrator."""

    def test_when_anonymous_should_redirect_to_login(self) -> None:
        response = Client().get(_url())

        assert response.status_code == 302
        assert "login" in response["Location"]

    def test_when_vendor_should_forbid(self) -> None:
        response = signed_in_as(vendor()).get(_url())

        assert response.status_code == 403

    def test_when_administrator_should_render(self) -> None:
        response = signed_in_as(administrator()).get(_url())

        assert response.status_code == 200

    def test_when_administrator_lost_the_permission_should_forbid(self) -> None:
        admin = administrator()
        _revoke_logo_permission(admin)

        response = signed_in_as(admin).get(_url())

        assert response.status_code == 403

    def test_when_technical_superuser_should_be_sent_to_admin(self) -> None:
        """The business route boundary denies the technical superuser (ADR 0014)."""
        superuser = cast(User, AdminFactory())

        response = signed_in_as(superuser).get(_url())

        assert response.status_code == 302
        assert response["Location"] == reverse("admin:index")

    def test_when_vendor_posts_should_forbid_and_write_nothing(self) -> None:
        response = signed_in_as(vendor()).post(
            _url(), {"image": logo_upload()}, HTTP_HX_REQUEST="true"
        )

        assert response.status_code == 403
        assert _logo().version == 0
        assert not CompanyLogoVersion.objects.exists()

    def test_when_administrator_lost_the_permission_should_forbid_the_post(
        self,
    ) -> None:
        admin = administrator()
        _revoke_logo_permission(admin)

        response = signed_in_as(admin).post(
            _url(), {"image": logo_upload()}, HTTP_HX_REQUEST="true"
        )

        assert response.status_code == 403
        assert _logo().version == 0
        assert not CompanyLogoVersion.objects.exists()


class TestPage:
    """The page states the ticket requires: read-only name, current logo or none."""

    def test_when_rendered_should_declare_the_shell_context(self) -> None:
        admin = administrator()

        with override_settings(COMPANY_NAME=COMPANY_NAME):
            response = signed_in_as(admin).get(_url())

        html = _html(response)
        assert response.status_code == 200
        assert (
            f"<title>Identidad de la empresa - {ESCAPED_COMPANY_NAME}</title>" in html
        )
        assert 'data-active-nav="company:identity"' in html
        assert "Identidad de la empresa" in _body(response)

    def test_when_rendered_should_show_the_name_read_only(self) -> None:
        admin = administrator()

        with override_settings(COMPANY_NAME=COMPANY_NAME):
            response = signed_in_as(admin).get(_url())

        body = _body(response)
        assert 'id="company-name"' in body
        assert "readonly" in input_opening_tag(body, "company-name")
        assert f'value="{ESCAPED_COMPANY_NAME}"' in body
        assert "Se configura en el despliegue y no se edita desde aquí." in body

    def test_when_no_logo_should_show_the_initial_state(self) -> None:
        response = signed_in_as(administrator()).get(_url())

        body = _body(response)
        assert "Sin logo" in body
        assert "Se muestra la inicial «S»" in body
        assert "/empresa/logo/maestro/" not in body

    def test_when_logo_exists_should_show_the_current_master_and_display(self) -> None:
        admin = administrator()
        logo = _stored_logo(admin)

        response = signed_in_as(admin).get(_url())

        body = _body(response)
        assert f"/empresa/logo/{logo.version}/display/" in body
        assert "/empresa/logo/maestro/" in body
        assert f"Versión {logo.version}" in body
        assert "Forma Circular" in body
        assert "Logo actual" in body

    def test_when_logo_has_another_shape_should_show_its_real_label(self) -> None:
        """The page reads the identity's shape, not the default constant."""
        admin = administrator()
        set_company_logo(actor=admin, image=logo_upload(size=1024), shape="rounded")

        response = signed_in_as(admin).get(_url())

        assert "Forma Redondeada" in _body(response)

    def test_when_rendered_should_use_the_shared_back_link(self) -> None:
        response = signed_in_as(administrator()).get(_url())

        body = _body(response)
        assert f'href="{reverse("accounts:dashboard")}"' in body
        assert "Volver al panel" in body

    def test_when_rendered_should_explain_the_no_javascript_fallback(self) -> None:
        response = signed_in_as(administrator()).get(_url())

        body = _body(response)
        assert "<noscript>" in body
        assert "requiere JavaScript" in body
        assert "cuadrado de 512 a 1024 px" in body

    def test_when_rendered_should_be_a_full_page_not_a_modal(self) -> None:
        response = signed_in_as(administrator()).get(_url())

        body = _body(response)
        assert 'role="dialog"' not in body
        assert "Guardar logo" in body

    def test_when_rendered_should_offer_the_empresa_sidebar_entry(self) -> None:
        response = signed_in_as(administrator()).get(_url())

        sidebar = sidebar_markup(_html(response))
        anchor = anchor_with_nav_name(sidebar, "company:identity")
        assert 'href="/empresa/"' in anchor
        assert 'hx-boost="false"' in anchor
        assert "Empresa" in anchor

    def test_when_vendor_opens_the_home_should_not_see_the_entry(self) -> None:
        response = signed_in_as(vendor()).get(reverse("accounts:dashboard"))

        sidebar = sidebar_markup(_html(response))
        assert "/empresa/" not in sidebar
        assert "Empresa" not in sidebar


class TestTemplateContract:
    """The editor contract the ticket pins, without a JavaScript test harness."""

    @pytest.fixture
    def template(self) -> str:
        return IDENTITY_TEMPLATE.read_text(encoding="utf-8")

    def test_when_page_renders_should_load_cropper_locally(self) -> None:
        response = signed_in_as(administrator()).get(_url())

        head = page_head(_html(response))
        assert 'src="/static/vendor/cropperjs/2.3.1/cropper.min.js"' in head
        assert "unpkg.com/cropperjs" not in head
        assert "cdn.jsdelivr.net/npm/cropper" not in head

    def test_when_other_pages_render_should_not_load_cropper(self) -> None:
        admin = administrator()

        html = signed_in_as(admin).get(reverse("accounts:dashboard")).content.decode()

        assert "cropperjs" not in html

    def test_when_cropper_is_configured_should_use_a_fixed_square_selection(
        self, template: str
    ) -> None:
        selection = re.search(r"<cropper-selection\b[^>]*>", template)
        assert selection is not None
        tag = selection.group(0)
        assert 'initial-coverage="1"' in tag
        assert 'aspect-ratio="1"' in tag
        assert "movable" not in tag
        assert "resizable" not in tag
        assert "keyboard" not in tag
        assert 'theme-color="#2563eb"' in tag
        assert "cropper-image translatable scalable" in template

    def test_when_exporting_should_use_the_selection_canvas_not_the_canvas(
        self, template: str
    ) -> None:
        assert "selection.$toCanvas({ width: 1024, height: 1024 })" in template
        assert "canvas.$toCanvas" not in template

    def test_when_editing_should_move_and_zoom_the_image(self, template: str) -> None:
        assert "cropper.getCropperImage()" in template
        assert ".$move(" in template
        assert ".$zoom(" in template
        assert ".$resetTransform()" in template
        assert '.$center("contain")' in template
        assert ".$ready()" in template

    def test_when_tearing_down_should_restore_and_release_the_editor(
        self, template: str
    ) -> None:
        assert "removeChild(canvas)" in template
        assert "source.style.display = ''" in template
        assert "removeEventListener('keydown'" in template
        assert "removeEventListener('htmx:beforeSwap'" in template
        assert "removeEventListener('pagehide'" in template
        assert "URL.revokeObjectURL" in template
        assert "input.value = ''" in template

    def test_when_rendered_should_have_the_raster_quality_copy(
        self, template: str
    ) -> None:
        assert "MIN_ALLOWED_SIDE = 128" in template
        assert "MIN_RECOMMENDED_SIDE = 256" in template
        assert "La imagen es demasiado pequeña" in template
        assert "La imagen se verá borrosa al imprimir" in template
        assert "Resolución adecuada para imprimir" in template
        assert "no verifica la resolución original" in template

    def test_when_saving_should_state_the_saving_and_unload_contract(
        self, template: str
    ) -> None:
        assert "Guardando…" in template
        assert "beforeunload" in template

    def test_when_page_renders_should_accept_only_raster_formats(self) -> None:
        response = signed_in_as(administrator()).get(_url())

        body = _body(response)
        assert 'accept="image/png,image/jpeg,image/webp"' in body
        assert "SVG" not in body


class TestHtmxSave:
    """HTMX answers: 200 feedback errors, 200 + HX-Redirect on success."""

    def test_when_valid_should_redirect_and_persist_the_version(self) -> None:
        admin = administrator()
        http = signed_in_as(admin)

        response = http.post(
            _url(), {"image": logo_upload(size=1024)}, HTTP_HX_REQUEST="true"
        )

        assert response.status_code == 200
        assert response["HX-Redirect"] == _url()
        logo = _logo()
        assert logo.version == 1
        assert logo.has_logo is True
        assert logo.updated_at is not None
        assert CompanyLogoVersion.objects.filter(version=1).exists()
        audit = AuditLog.objects.filter(action=AuditLog.Action.COMPANY_LOGO_UPDATED)
        assert audit.filter(field="logo", new_value="v1").exists()
        assert not audit.filter(field="shape").exists()

    def test_when_saved_should_show_the_message_and_the_new_sidebar_logo(
        self,
    ) -> None:
        admin = administrator()
        http = signed_in_as(admin)

        response = http.post(
            _url(), {"image": logo_upload(size=1024)}, HTTP_HX_REQUEST="true"
        )
        page = http.get(response["HX-Redirect"])
        html = _html(page)

        assert page.status_code == 200
        assert "Logo actualizado." in html
        sidebar = sidebar_markup(html)
        assert 'src="/empresa/logo/1/small/"' in sidebar

    def test_when_invalid_should_answer_200_feedback_and_write_nothing(self) -> None:
        response = signed_in_as(administrator()).post(
            _url(),
            {"image": transparent_logo_upload()},
            HTTP_HX_REQUEST="true",
        )

        body = _html(response)
        assert response.status_code == 200
        assert "HX-Redirect" not in response.headers
        assert "El logo no puede ser totalmente transparente." in body
        assert 'data-field-error="true"' in body
        assert 'data-field-for="id_image"' in body
        assert _logo().version == 0
        assert not CompanyLogoVersion.objects.exists()
        assert not AuditLog.objects.filter(
            action=AuditLog.Action.COMPANY_LOGO_UPDATED
        ).exists()

    def test_when_wrong_format_should_answer_200_feedback_and_write_nothing(
        self,
    ) -> None:
        svg = b"<svg xmlns='http://www.w3.org/2000/svg'></svg>"

        response = signed_in_as(administrator()).post(
            _url(),
            {
                "image": SimpleUploadedFile(
                    "logo.svg", svg, content_type="image/svg+xml"
                )
            },
            HTTP_HX_REQUEST="true",
        )

        assert response.status_code == 200
        assert "El archivo no es una imagen válida." in _html(response)
        assert _logo().version == 0

    def test_when_missing_file_should_answer_200_feedback_and_write_nothing(
        self,
    ) -> None:
        response = signed_in_as(administrator()).post(
            _url(), {}, HTTP_HX_REQUEST="true"
        )

        assert response.status_code == 200
        assert "Selecciona una imagen para el logo." in _html(response)
        assert _logo().version == 0

    def test_when_storage_fails_should_answer_200_feedback_and_keep_the_old_logo(
        self,
        failing_storage: Path,
    ) -> None:
        del failing_storage
        response = signed_in_as(administrator()).post(
            _url(), {"image": logo_upload()}, HTTP_HX_REQUEST="true"
        )

        assert response.status_code == 200
        assert "No se pudo guardar el logo. Inténtalo de nuevo." in _html(response)
        assert _logo().version == 0
        assert not CompanyLogoVersion.objects.exists()
        assert not AuditLog.objects.filter(
            action=AuditLog.Action.COMPANY_LOGO_UPDATED
        ).exists()

    def test_when_existing_logo_has_another_shape_should_preserve_it(self) -> None:
        """Ticket 03 has no shape selector, so replacing must not re-mask it."""
        admin = administrator()
        set_company_logo(actor=admin, image=logo_upload(size=1024), shape="rounded")
        shape_rows = AuditLog.objects.filter(
            action=AuditLog.Action.COMPANY_LOGO_UPDATED, field="shape"
        ).count()

        response = signed_in_as(admin).post(
            _url(), {"image": logo_upload(size=512)}, HTTP_HX_REQUEST="true"
        )

        assert response.status_code == 200
        assert _logo().shape == "rounded"
        assert (
            AuditLog.objects.filter(
                action=AuditLog.Action.COMPANY_LOGO_UPDATED, field="shape"
            ).count()
            == shape_rows
        )

    def test_when_storage_fails_with_an_existing_logo_should_keep_its_version(
        self,
    ) -> None:
        admin = administrator()
        logo = _stored_logo(admin)
        version_rows = CompanyLogoVersion.objects.count()

        with patch(
            "apps.company.services.default_storage.save",
            side_effect=OSError("storage is unavailable"),
        ):
            response = signed_in_as(admin).post(
                _url(), {"image": logo_upload(size=512)}, HTTP_HX_REQUEST="true"
            )

        current = _logo()
        assert response.status_code == 200
        assert "No se pudo guardar el logo. Inténtalo de nuevo." in _html(response)
        assert current.version == logo.version
        assert current.master.name == logo.master.name
        assert CompanyLogoVersion.objects.count() == version_rows

    def test_when_the_service_rejects_should_swap_only_the_feedback_region(
        self,
    ) -> None:
        """The fragment is the only swapped region; it carries no page chrome."""
        response = signed_in_as(administrator()).post(
            _url(),
            {"image": transparent_logo_upload()},
            HTTP_HX_REQUEST="true",
        )

        body = _html(response)
        assert "<main" not in body
        assert "<aside" not in body


class TestNoJavaScript:
    """The native fallback: full page 400 on rejection, PRG 302 on success."""

    def test_when_valid_should_redirect_after_post(self) -> None:
        http = signed_in_as(administrator())

        response = http.post(_url(), {"image": logo_upload(size=1024)})

        assert response.status_code == 302
        assert response["Location"] == _url()
        assert _logo().version == 1

    def test_when_invalid_should_render_the_full_page_with_inline_errors(
        self,
    ) -> None:
        response = signed_in_as(administrator()).post(
            _url(), {"image": transparent_logo_upload()}
        )

        body = _body(response)
        assert response.status_code == 400
        assert "El logo no puede ser totalmente transparente." in body
        assert 'data-field-error="true"' in body
        assert 'data-field-for="id_image"' in body
        assert "aria-invalid" in input_opening_tag(body, "id_image")
        assert _logo().version == 0

    def test_when_invalid_should_not_preserve_the_file(self) -> None:
        response = signed_in_as(administrator()).post(
            _url(), {"image": transparent_logo_upload()}
        )

        body = _html(response)
        assert "transparent.png" not in body
        assert "Currently" not in body

    def test_when_missing_file_should_render_400(self) -> None:
        response = signed_in_as(administrator()).post(_url(), {})

        assert response.status_code == 400
        assert "Selecciona una imagen para el logo." in _body(response)
