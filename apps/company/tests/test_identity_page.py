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
from django.core.files.storage import default_storage
from django.core.files.uploadedfile import SimpleUploadedFile
from django.http import HttpResponse
from django.test import Client, override_settings
from django.urls import reverse
from django.utils.html import escape

from apps.accounts.models import User, UserPermissionOverride
from apps.accounts.tests.factories import AdminFactory
from apps.audit.models import AuditLog
from apps.company.models import COMPANY_LOGO_ID, CompanyLogo, CompanyLogoVersion
from apps.company.services import (
    change_company_logo_shape,
    set_company_logo,
)
from apps.company.tests.images import logo_upload, transparent_logo_upload
from apps.company.tests.support import administrator, stored_logo, vendor
from tests.markup import (
    anchor_with_nav_name,
    confirm_trigger_count,
    control_opening_tag,
    input_opening_tag,
    page_body,
    page_head,
    sidebar_markup,
    submit_button_opening_tag,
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


def _company_name_section(body: str) -> str:
    """Return the rendered commercial-name card (UIX-096/097)."""
    marker = (
        '<h3 class="text-xs font-medium uppercase tracking-wider '
        'text-gray-500">Nombre comercial</h3>'
    )
    start = body.index(marker)
    end = body.index("</section>", start)
    return body[start:end]


def _shape_options_tag(body: str) -> str:
    """Return the opening tag of the shape options grid (UIX-096/097)."""
    match = re.search(
        r'<div\b[^>]*\bid="company-logo-shape-options"[^>]*>', body, re.DOTALL
    )
    assert match is not None, "no company-logo-shape-options grid in the markup"
    return match.group(0)


def _shape_options_block(body: str) -> str:
    """Return the shape options grid and its three labels (UIX-097)."""
    marker = 'id="company-logo-shape-options"'
    start = body.index(marker)
    end = body.index("</div>", start)
    return body[start:end]


def _shape_label_tag(body: str, value: str) -> str:
    """Return the opening tag of one shape option label (UIX-097)."""
    match = re.search(
        rf'<label\b[^>]*\bfor="logo-shape-{re.escape(value)}"[^>]*>',
        body,
        re.DOTALL,
    )
    assert match is not None, f"no label for shape {value!r} in the markup"
    return match.group(0)


def _logo() -> CompanyLogo:
    """Return the current logo singleton."""
    return CompanyLogo.objects.get(pk=COMPANY_LOGO_ID)


def _site_icon_preview_tags(markup: str) -> list[str]:
    """Return the 16 and 32 px Site icon preview image tags (ticket 05)."""
    return re.findall(
        r"<img\b[^>]*\bdata-site-icon-preview(?=[\s>])[^>]*>",
        markup,
        re.DOTALL,
    )


@pytest.fixture
def template() -> str:
    """Return the Empresa page source the script-contract assertions read."""
    return IDENTITY_TEMPLATE.read_text(encoding="utf-8")


def _revoke_logo_permission(user: User) -> None:
    """Record a standing revoke of the one logo codename."""
    UserPermissionOverride.objects.create(
        user=user,
        permission=Permission.objects.get(codename="company.manage_logo"),
    )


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

    def test_when_rendered_should_show_the_name_as_read_only_data(self) -> None:
        """UIX-095/097: no editable affordance and a clear type hierarchy."""
        admin = administrator()

        with override_settings(COMPANY_NAME=COMPANY_NAME):
            response = signed_in_as(admin).get(_url())

        body = _body(response)
        assert not re.search(r'<input\b[^>]*\bid="company-name"', body)
        section = _company_name_section(body)
        assert "<dt" not in section
        assert "NOMBRE" not in section
        assert (
            f'<p id="company-name" class="mt-2 mb-2.5 text-xl font-bold '
            f'text-gray-900">{ESCAPED_COMPANY_NAME}</p>'
        ) in section
        assert (
            '<p id="company-name-help" class="mt-2 text-xs text-gray-500">' in section
        )
        assert "Se configura en el despliegue y no se edita desde aquí." in section

    def test_when_rendered_should_separate_the_image_label_from_the_input(
        self,
    ) -> None:
        """UIX-098: the file label breathes like the shape legend."""
        body = _body(signed_in_as(administrator()).get(_url()))
        label = re.search(r'<label\b[^>]*\bfor="id_image"[^>]*>', body)

        assert label is not None
        assert "mb-2" in label.group(0)

    def test_when_rendered_should_share_the_product_file_picker_style(self) -> None:
        """UIX-099: the same button, neutral status and blue hover box."""
        body = _body(signed_in_as(administrator()).get(_url()))
        tag = input_opening_tag(body, "id_image")

        assert "file:bg-blue-50" in tag
        assert "file:text-blue-700" in tag
        assert "file:border-0" in tag
        assert "file:rounded-md" in tag
        assert "file:font-semibold" in tag
        assert "hover:file:bg-blue-100" in tag
        assert "text-gray-600" in tag
        assert "hover:border-blue-400" in tag
        assert "transition-colors" in tag
        assert "cursor-pointer" in tag
        assert "file:cursor-pointer" in tag
        assert "group-hover:file:bg-blue-100" in tag

    def test_when_rendered_should_wrap_the_input_in_a_hover_group(self) -> None:
        """UIX-100: the whole box lights the pill, not only the pill itself."""
        body = _body(signed_in_as(administrator()).get(_url()))

        assert re.search(
            r'<div class="group">\s*<input\b[^>]*\bid="id_image"',
            body,
            re.DOTALL,
        )

    def test_when_rendered_should_use_one_wider_centered_column(self) -> None:
        """UIX-096: one centered column, wider on desktop and fluid on mobile."""
        body = _body(signed_in_as(administrator()).get(_url()))

        assert '<div class="mx-auto w-full max-w-4xl space-y-6">' in body
        assert '<div class="mx-auto max-w-3xl space-y-4">' not in body

    def test_when_rendered_should_start_with_the_save_disabled(self) -> None:
        """UIX-097: no empty submission before a real change exists."""
        body = _body(signed_in_as(administrator()).get(_url()))
        tag = submit_button_opening_tag(body, label="Guardar cambios")

        assert "disabled" in tag
        assert "disabled:cursor-not-allowed" in tag
        assert "disabled:opacity-50" in tag

    def test_when_rendered_should_start_with_cancel_disabled(self) -> None:
        """UIX-098: nothing to discard yet, so Cancel is inert."""
        body = _body(signed_in_as(administrator()).get(_url()))
        tag = control_opening_tag(body, "Cancelar")

        assert 'type="button"' in tag
        assert 'id="company-logo-cancel"' in tag
        assert "disabled" in tag
        assert "disabled:cursor-not-allowed" in tag
        assert "disabled:opacity-50" in tag

    def test_when_rendered_should_expose_the_reset_contract(
        self, template: str
    ) -> None:
        """UIX-098: Cancel restores the initial state and follows dirty."""
        assert "cancel.addEventListener('click', resetToInitialState)" in template
        assert "cancel.disabled = !hasChange;" in template
        assert "initialRadio.checked = true;" in template
        assert (
            "initialRadio.dispatchEvent(new Event('change', { bubbles: true }));"
            in (template)
        )
        assert "resetEditor();" in template
        assert "feedback.innerHTML = '';" in template
        assert (
            "control.dispatchEvent(new Event('input', { bubbles: true }));" in template
        )
        assert "setDirty(false);" in template

    def test_when_javascript_is_unavailable_should_keep_a_native_save(
        self,
    ) -> None:
        """The server-rendered disabled button must not close the no-JS door."""
        html = _html(signed_in_as(administrator()).get(_url()))
        body = page_body(html)

        assert (
            "#company-logo-submit, #company-logo-cancel { display: none; }"
            in page_head(html)
        )
        assert re.search(r"<noscript>\s*<button\b[^>]*type=\"submit\"", body)
        assert not re.search(r"<noscript>\s*<button\b[^>]*\bdisabled\b", body)
        assert re.search(
            rf'<noscript>\s*<a\b[^>]*href="{re.escape(reverse("accounts:dashboard"))}"'
            r"[^>]*>\s*Cancelar",
            body,
        )

    def test_when_no_logo_should_show_the_initial_state(self) -> None:
        response = signed_in_as(administrator()).get(_url())

        body = _body(response)
        assert "Sin logo" in body
        assert "Se muestra la inicial «S»" in body
        assert "/empresa/logo/maestro/" not in body

    def test_when_logo_exists_should_show_the_current_master_and_display(self) -> None:
        admin = administrator()
        logo = stored_logo()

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
        assert "Guardar cambios" in body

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
        # UIX-101: the selection stays fixed; dragging moves the image through
        # the transparent move handle inside it, never the selection itself.
        assert "movable" not in tag
        assert "resizable" not in tag
        assert "keyboard" not in tag
        assert 'theme-color="#2563eb"' in tag
        assert '<cropper-handle action="move" plain></cropper-handle>' in template
        assert (
            '<cropper-image translatable scalable initial-center-size="contain">'
            in template
        )
        assert 'initial-center-size="contain"' in template

    def test_when_the_pointer_drags_should_move_the_image_with_grab_cursors(
        self, template: str
    ) -> None:
        assert (
            '.company-cropper cropper-handle[action="move"] {\n'
            "      cursor: grab;\n"
            "    }"
        ) in template
        assert (
            '.company-cropper cropper-handle[action="move"]:active {\n'
            "      cursor: grabbing;\n"
            "    }"
        ) in template
        assert "event.target.action" not in template
        selection = re.search(r"<cropper-selection\b[^>]*>", template)
        assert selection is not None
        assert "movable" not in selection.group(0)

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

    def test_when_rendered_should_have_the_early_source_validation_copy(
        self, template: str
    ) -> None:
        """UIX-101: the picker rejects before the cropper opens."""
        assert "DEFAULT_MIN_SOURCE_SIDE = 256" in template
        assert (
            "MIN_RESOLUTION_MESSAGE = 'La imagen debe tener al menos 256 \u00d7 256 "
            "píxeles.'"
        ) in template
        assert (
            "FILE_TOO_LARGE_MESSAGE = 'El archivo supera el tamaño máximo de 5 MB.'"
            in template
        )
        assert (
            "FILE_FORMAT_MESSAGE = 'Formato no soportado. Usa PNG, JPEG, WebP o "
            "SVG sin comprimir.'"
        ) in template
        assert "naturalWidth < minSourceSide" in template
        assert "naturalHeight < minSourceSide" in template
        assert "Ajusta el encuadre cuadrado antes de guardar." in template
        assert "no verifica la resolución original" not in template

    def test_when_a_file_is_chosen_should_unlock_the_shape_options(
        self, template: str
    ) -> None:
        """UIX-097: locked without a logo, full and selectable with an image."""
        assert "syncShapeOptions" in template
        assert "hasStoredLogo || selectedFile !== null" in template
        assert "classList.toggle('opacity-50', !available)" in template
        assert "classList.toggle('pointer-events-none', !available)" in template
        assert "classList.toggle('select-none', !available)" in template
        assert "radio.disabled = !available;" in template
        assert "defaultShape.disabled = available;" in template
        assert "data-shape-option" in template
        assert "classList.toggle('border-blue-600', isSelected)" in template

    def test_when_the_editor_initializes_should_resolve_the_real_file_input(
        self, template: str
    ) -> None:
        """UIX-097: a hardcoded id skipped every state update on the page."""
        assert 'form.querySelector(\'input[type="file"][name="image"]\')' in template
        assert "getElementById('company-logo-image')" not in template

    def test_when_saving_should_state_the_saving_and_unload_contract(
        self, template: str
    ) -> None:
        assert "Guardando…" in template
        assert "beforeunload" in template

    def test_when_no_file_is_selected_should_let_the_shape_save_pass(
        self, template: str
    ) -> None:
        """The shape-only save is a normal submit, not a crop export."""
        assert "if (pendingSubmit || !selectedFile)" in template
        assert "function updateSubmitState" in template
        assert "updateSubmitState();" in template
        assert "shapeChanged()" in template
        assert "if (!hasStoredLogo && selectedFile === null)" in template
        assert (
            "submit.disabled = !(fileReady || (!selectedFile && shapeIsChanged));"
            in template
        )
        assert "cancel.disabled = !hasChange;" in template

    def test_when_page_renders_should_accept_the_four_supported_formats(self) -> None:
        response = signed_in_as(administrator()).get(_url())

        body = _body(response)
        assert 'accept="image/png,image/jpeg,image/webp,image/svg+xml"' in body
        assert 'data-max-bytes="5242880"' in body
        assert 'data-min-side="256"' in body
        assert (
            "Formatos permitidos: PNG, JPEG, WebP o SVG "
            "(mín. 256 \u00d7 256 px, máx. 5 MB)." in body
        )
        assert "Un SVG se revisa y se convierte a PNG en el navegador" not in body
        assert "el servidor solo recibe el PNG recortado" not in body


class TestEarlyFileValidation:
    """UIX-101: format, weight and resolution are rejected before the cropper."""

    def test_when_rendered_should_expose_the_inline_file_error_region(self) -> None:
        body = _body(signed_in_as(administrator()).get(_url()))

        match = re.search(
            r'<p\b[^>]*\bid="company-logo-file-error"[^>]*>', body, re.DOTALL
        )
        assert match is not None
        tag = match.group(0)
        assert 'role="alert"' in tag
        assert "hidden" in tag
        assert "text-red-600" in tag

    def test_when_choosing_a_file_should_validate_format_weight_then_source(
        self, template: str
    ) -> None:
        start = template.index("function handleFileChange()")
        end = template.index("function exportAndSubmit()")
        handler = template[start:end]

        assert handler.index("isSvgzFile(file)") < handler.index(
            "file.size > maxFileBytes"
        )
        assert handler.index("file.size > maxFileBytes") < handler.index(
            "handleRasterFile(file)"
        )
        assert "rejectFile(FILE_FORMAT_MESSAGE)" in handler
        assert "rejectFile(FILE_TOO_LARGE_MESSAGE)" in handler

    def test_when_a_svgz_is_chosen_should_reject_it_before_parsing(
        self, template: str
    ) -> None:
        assert "function isSvgzFile(file)" in template
        assert "/\\.svgz$/i.test(file.name || '')" in template
        assert "svg\\+xml-compressed" in template
        assert (
            "if (isSvgzFile(file)) {\n            rejectFile(FILE_FORMAT_MESSAGE);"
        ) in template
        assert (
            "Formato no soportado. Usa PNG, JPEG, WebP o SVG sin comprimir." in template
        )

    def test_when_a_raster_is_too_small_should_not_open_the_cropper(
        self, template: str
    ) -> None:
        start = template.index("function handleRasterFile(file)")
        end = template.index("function rejectFile(message)")
        handler = template[start:end]

        assert "probe.naturalWidth < minSourceSide" in handler
        assert "probe.naturalHeight < minSourceSide" in handler
        assert handler.index("rejectFile(MIN_RESOLUTION_MESSAGE)") < handler.index(
            "initCropper();"
        )
        assert (
            "MIN_RESOLUTION_MESSAGE = 'La imagen debe tener al menos 256 \u00d7 256 "
            "píxeles.'"
        ) in template

    def test_when_a_file_is_rejected_should_reset_the_input_and_show_the_error(
        self, template: str
    ) -> None:
        start = template.index("function rejectFile(message)")
        end = template.index("function handleFileChange()")
        reject = template[start:end]

        assert "resetEditor();" in reject
        assert "showFileError(message);" in reject
        assert "input.classList.remove('border-gray-300', 'bg-white');" in template
        assert "'border-red-500'," in template
        assert "'bg-red-50/30'," in template
        assert "'ring-red-500'" in template
        assert "input.setAttribute('aria-invalid', 'true');" in template

    def test_when_the_picker_is_clicked_again_should_clear_the_rejection(
        self, template: str
    ) -> None:
        """UIX-102: a new pick starts from a clean field state."""
        assert "input.addEventListener('click', clearFileError);" in template
        assert "input.classList.add('border-gray-300', 'bg-white');" in template

    def test_when_an_svg_fails_should_use_the_same_inline_file_slot(
        self, template: str
    ) -> None:
        """UIX-102: SVG errors stop using the quality box below the editor."""
        start = template.index("function handleSvgFile(file)")
        end = template.index("function handleRasterFile(file)")
        handler = template[start:end]

        assert "rejectFile(result.error);" in handler
        assert "rejectFile(SVG_RASTER_ERROR_MESSAGE);" in handler
        assert "setQuality('error', result.error);" not in template
        assert "setQuality('error', SVG_RASTER_ERROR_MESSAGE);" not in template
        assert "showFileError(message);" in template

    def test_when_a_file_is_rejected_should_hide_the_previous_preview(
        self, template: str
    ) -> None:
        start = template.index("function restorePreviews()")
        end = template.index("function setPreviewSource(url)")
        restore = template[start:end]

        assert "image.removeAttribute('src');" in restore
        assert "image.classList.add('hidden');" in restore
        assert (
            "fallback.classList.toggle('hidden', Boolean(currentMasterUrl));" in restore
        )

    def test_when_a_stored_logo_is_reset_should_return_to_the_empty_rest_state(
        self, template: str
    ) -> None:
        """UIX-103: reset never reopens the saved master in the cropper."""
        start = template.index("function resetEditor()")
        end = template.index("function resetToInitialState()")
        reset = template[start:end]

        assert "restoreMasterSource();" in reset
        assert "editor.classList.add('hidden');" in reset
        assert "empty.classList.remove('hidden');" in reset
        assert "controls.classList.add('hidden');" in reset
        assert "initCropper();" not in reset
        assert "restorePreviews();" in template


class TestLivePreviewsAndShape:
    """UIX-101: the crop and the shape drive the previews in near real time."""

    def test_when_the_page_renders_should_share_the_shape_classes(self) -> None:
        body = _body(signed_in_as(administrator()).get(_url()))

        assert 'id="company-logo-shape-classes"' in body
        assert '"square": "rounded-none"' in body
        assert '"rounded": "rounded-[22%]"' in body
        assert '"circle": "rounded-full"' in body

    def test_when_the_selection_changes_should_apply_the_shape_mask(
        self, template: str
    ) -> None:
        assert "function applyShapeToSelection()" in template
        assert "selection.classList.remove(name);" in template
        assert "selection.classList.add(name);" in template
        assert "shapeClasses[currentShape()]" in template
        assert "applyShapeToSelection();" in template

    def test_when_the_shape_changes_should_reapply_the_mask_live(
        self, template: str
    ) -> None:
        start = template.index("form.querySelectorAll('input[name=\"shape\"]')")
        end = template.index("document.querySelectorAll('[data-cropper-action]')")
        listeners = template[start:end]

        assert "applyShapeToSelection();" in listeners
        assert "syncShapeOptions();" in listeners
        assert "updateSubmitState();" in listeners

    def test_when_the_crop_moves_should_debounce_a_light_preview(
        self, template: str
    ) -> None:
        assert "PREVIEW_DEBOUNCE_MS = 150" in template
        assert "PREVIEW_SIZE = 128" in template
        assert "window.setTimeout(updatePreviews, PREVIEW_DEBOUNCE_MS);" in template
        assert (
            "selection.$toCanvas({ width: PREVIEW_SIZE, height: PREVIEW_SIZE })"
            in template
        )
        assert "setPreviewSource(canvas.toDataURL('image/png'));" in template
        assert "editor.addEventListener('transform', schedulePreview);" in template
        assert "editor.addEventListener('change', schedulePreview);" in template

    def test_when_saving_should_still_export_the_final_1024_square(
        self, template: str
    ) -> None:
        assert "selection.$toCanvas({ width: 1024, height: 1024 })" in template

    def test_when_the_page_has_no_logo_should_keep_a_hidden_preview_image(
        self,
    ) -> None:
        body = _body(signed_in_as(administrator()).get(_url()))

        assert len(re.findall(r"\bdata-logo-preview(?=[\s>])", body)) == 3
        assert len(re.findall(r"\bdata-logo-preview-fallback(?=[\s>])", body)) == 3
        assert "/empresa/logo/maestro/" not in body

    def test_when_a_logo_exists_should_preview_the_stored_master(self) -> None:
        admin = administrator()
        set_company_logo(actor=admin, image=logo_upload(size=1024))
        body = _body(signed_in_as(admin).get(_url()))

        assert len(re.findall(r"\bdata-logo-preview(?=[\s>])", body)) == 3
        assert not re.findall(r"\bdata-logo-preview-fallback(?=[\s>])", body)
        assert body.count(reverse("company:logo_master")) >= 3

    def test_when_a_preview_receives_a_thumbnail_should_show_the_fallback_away(
        self, template: str
    ) -> None:
        start = template.index("function setPreviewSource(url)")
        end = template.index("function cancelScheduledPreview()")
        setter = template[start:end]

        assert "image.setAttribute('src', url);" in setter
        assert "image.classList.remove('hidden');" in setter
        assert "fallback.classList.add('hidden');" in setter


class TestUix102Polish:
    """UIX-102: one file-error slot, no load flash and a standard success banner."""

    def test_when_a_new_file_is_validated_should_keep_the_current_state_visible(
        self, template: str
    ) -> None:
        """The old cropper or placeholder survives the validation probe."""
        start = template.index("function handleRasterFile(file)")
        end = template.index("function rejectFile(message)")
        handler = template[start:end]

        assert "pendingObjectURL = window.URL.createObjectURL(file);" in handler
        assert handler.index(
            "pendingObjectURL = window.URL.createObjectURL(file);"
        ) < handler.index("teardownCropper();")
        assert handler.index("probe.naturalWidth < minSourceSide") < handler.index(
            "teardownCropper();"
        )
        assert "function handleSvgFile(file)" in template
        svg_start = template.index("function handleSvgFile(file)")
        svg_end = template.index("function handleRasterFile(file)")
        svg_handler = template[svg_start:svg_end]
        assert "teardownCropper();" not in svg_handler
        assert "releaseObjectURL();" not in svg_handler
        assert "showRasterFile(" in svg_handler

    def test_when_the_svg_raster_is_ready_should_install_it_after_decoding(
        self, template: str
    ) -> None:
        start = template.index("function showRasterFile(")
        end = template.index("function handleSvgFile(file)")
        handler = template[start:end]

        assert "pendingObjectURL = window.URL.createObjectURL(raster);" in handler
        assert handler.index("ready.onload = function ()") < handler.index(
            "teardownCropper();"
        )
        assert "processingSvg = false;" in handler
        assert "initCropper();" in handler

    def test_when_the_cropper_is_created_should_reveal_after_the_image_is_ready(
        self, template: str
    ) -> None:
        start = template.index("function createCropper()")
        end = template.index("function initCropper()")
        create = template[start:end]

        assert "editor.classList.remove('hidden');" in create
        assert "empty.classList.add('hidden');" in create
        assert "canvas.classList.add('invisible');" in create
        assert "cropperImage.$ready()" in create
        assert "currentCanvas.classList.remove('invisible');" in create
        assert "source.decode()" in template
        assert "source.complete && source.naturalWidth > 0" in template

    def test_when_saving_should_clear_the_unload_guard_before_sending(
        self, template: str
    ) -> None:
        start = template.index("form.addEventListener('submit'")
        end = template.index("form.addEventListener('htmx:beforeRequest'")
        handler = template[start:end]

        assert handler.index("setDirty(false);") < handler.index(
            "if (pendingSubmit || !selectedFile)"
        )
        assert "refreshDirty();" in handler
        dispose_start = template.index("function dispose()")
        dispose_end = template.index("function resetEditor()")
        assert "setDirty(false);" in template[dispose_start:dispose_end]
        reset_start = template.index("function resetEditor()")
        reset_end = template.index("function resetToInitialState()")
        assert "refreshDirty();" in template[reset_start:reset_end]
        after_start = template.index("form.addEventListener('htmx:afterRequest'")
        after_end = template.index("input.addEventListener('change'")
        assert "refreshDirty();" in template[after_start:after_end]

    def test_when_the_identity_is_saved_should_use_the_standard_banner(self) -> None:
        admin = administrator()
        http = signed_in_as(admin)

        response = http.post(
            _url(), {"image": logo_upload(size=1024)}, HTTP_HX_REQUEST="true"
        )
        page = http.get(response["HX-Redirect"])
        html = _html(page)

        assert page.status_code == 200
        assert "Logo actualizado." in html
        assert "data-messages" in html
        assert 'data-auto-dismiss="4000"' in html
        assert "data-message" in html
        assert 'aria-label="Cerrar aviso"' in html
        assert 'x-init="start()"' in html


class TestUix103RestState:
    """UIX-103: clean rest state, spacing and removal beside the summary."""

    def test_when_logo_exists_should_start_with_the_editor_in_rest_state(
        self, template: str
    ) -> None:
        stored_logo()
        body = _body(signed_in_as(administrator()).get(_url()))

        empty = re.search(r'<p\b[^>]*\bid="company-logo-empty"[^>]*>', body, re.DOTALL)
        editor = re.search(
            r'<div\b[^>]*\bid="company-logo-editor"[^>]*>', body, re.DOTALL
        )
        controls = re.search(
            r'<div\b[^>]*\bid="company-logo-controls"[^>]*>', body, re.DOTALL
        )
        assert empty is not None
        assert editor is not None
        assert controls is not None
        assert "hidden" not in empty.group(0)
        assert "hidden" in editor.group(0)
        assert "hidden" in controls.group(0)
        assert "Logo actual" in body
        assert "Versión 1" in body
        assert "Selecciona una imagen para comenzar el recorte." in body
        assert "if (currentMasterUrl) {\n          initCropper();" not in template

    def test_when_file_feedback_renders_should_use_clean_vertical_spacing(
        self,
    ) -> None:
        body = _body(signed_in_as(administrator()).get(_url()))

        error = re.search(
            r'<p\b[^>]*\bid="company-logo-file-error"[^>]*>', body, re.DOTALL
        )
        help_text = re.search(
            r'<p\b[^>]*\bid="company-logo-image-help"[^>]*>', body, re.DOTALL
        )
        assert error is not None
        assert help_text is not None
        assert "mt-1.5" in error.group(0)
        assert "mt-2" not in error.group(0)
        assert "mt-1" in help_text.group(0)

    def test_when_logo_exists_should_place_removal_beside_the_summary(self) -> None:
        admin = administrator()
        set_company_logo(actor=admin, image=logo_upload(size=1024), shape="circle")
        html = _html(signed_in_as(admin).get(_url()))
        body = page_body(html)

        summary = body[: body.index('id="company-logo-form"')]
        trigger = control_opening_tag(body, "Quitar logo")
        assert "Logo actual" in summary
        assert "Quitar logo" in summary
        assert "data-confirm-open" in trigger
        assert body.index(trigger) < body.index('id="company-logo-form"')

    def test_when_saved_should_return_to_the_empty_rest_state(self) -> None:
        admin = administrator()
        http = signed_in_as(admin)

        response = http.post(
            _url(), {"image": logo_upload(size=1024)}, HTTP_HX_REQUEST="true"
        )
        page = http.get(response["HX-Redirect"])
        body = _body(page)

        empty = re.search(r'<p\b[^>]*\bid="company-logo-empty"[^>]*>', body, re.DOTALL)
        editor = re.search(
            r'<div\b[^>]*\bid="company-logo-editor"[^>]*>', body, re.DOTALL
        )
        controls = re.search(
            r'<div\b[^>]*\bid="company-logo-controls"[^>]*>', body, re.DOTALL
        )
        assert empty is not None
        assert editor is not None
        assert controls is not None
        assert "hidden" not in empty.group(0)
        assert "hidden" in editor.group(0)
        assert "hidden" in controls.group(0)
        assert "Logo actual" in body
        assert "Versión 1" in body
        assert "Selecciona una imagen para comenzar el recorte." in body


class TestUix104ShapeThumbnails:
    """UIX-104: the shape cards follow the live crop and restore on reset."""

    def test_when_logo_exists_should_render_the_master_in_each_shape_card(
        self,
    ) -> None:
        admin = administrator()
        set_company_logo(actor=admin, image=logo_upload(size=1024))
        body = _body(signed_in_as(admin).get(_url()))

        assert len(re.findall(r"\bdata-shape-preview-img(?=[\s>])", body)) == 3
        assert not re.findall(r"\bdata-shape-preview-placeholder(?=[\s>])", body)
        assert body.count(reverse("company:logo_master")) >= 6

    def test_when_no_logo_should_keep_hidden_images_and_gray_placeholders(
        self,
    ) -> None:
        body = _body(signed_in_as(administrator()).get(_url()))

        assert len(re.findall(r"\bdata-shape-preview-img(?=[\s>])", body)) == 3
        assert len(re.findall(r"\bdata-shape-preview-placeholder(?=[\s>])", body)) == 3
        shape_images = re.findall(
            r"<img\b[^>]*\bdata-shape-preview-img\b[^>]*>", body, re.DOTALL
        )
        assert len(shape_images) == 3
        assert all("hidden" in image for image in shape_images)
        assert "/empresa/logo/maestro/" not in body

    def test_when_the_crop_preview_arrives_should_update_the_shape_cards(
        self, template: str
    ) -> None:
        start = template.index("function setPreviewSource(url)")
        end = template.index("function cancelScheduledPreview()")
        setter = template[start:end]

        assert "shapePreviewImages().forEach" in setter
        assert "image.setAttribute('src', url);" in setter
        assert "shapePreviewPlaceholders().forEach" in setter
        assert "placeholder.classList.add('hidden');" in setter

    def test_when_canceling_should_restore_the_shape_cards(self, template: str) -> None:
        start = template.index("function restorePreviews()")
        end = template.index("function setPreviewSource(url)")
        restore = template[start:end]

        assert "shapePreviewImages().forEach" in restore
        assert "image.setAttribute('src', currentMasterUrl);" in restore
        assert "shapePreviewPlaceholders().forEach" in restore
        assert (
            "placeholder.classList.toggle('hidden', Boolean(currentMasterUrl));"
            in restore
        )


class TestSiteIconPreview:
    """ADR 0022 ticket 05: the tab icon preview at 16 and 32 px.

    The preview sits in the existing "Vistas previas" card, outside the
    existing form: it adds no second form, endpoint or permission. The 16 px
    figure uses the ICO's 16 px frame and the 32 px figure the PNG; both come
    from the current Site icon (or the stable monogram route). An unsaved crop
    replaces them through the same live dataURL the shape cards consume.
    """

    def test_when_no_logo_should_preview_the_monogram_at_both_sizes(self) -> None:
        body = _body(signed_in_as(administrator()).get(_url()))
        images = _site_icon_preview_tags(body)
        stable_ico = reverse("company:site_icon_current", args=["ico"])
        stable_png = reverse("company:site_icon_current", args=["32"])

        assert len(images) == 2
        assert 'width="16"' in images[0]
        assert 'height="16"' in images[0]
        assert 'class="h-4 w-4' in images[0]
        assert f'<img src="{stable_ico}"' in images[0]
        assert f'data-site-icon-stored-src="{stable_ico}"' in images[0]
        assert 'width="32"' in images[1]
        assert 'height="32"' in images[1]
        assert 'class="h-8 w-8' in images[1]
        assert f'<img src="{stable_png}"' in images[1]
        assert f'data-site-icon-stored-src="{stable_png}"' in images[1]
        assert "Pestaña del navegador" in body
        assert "16 px" in body
        assert "32 px" in body
        assert (
            "La forma y el recorte se aplican al guardar; "
            "estas vistas son orientativas." in body
        )

    def test_when_logo_exists_should_preview_the_versioned_site_icons(self) -> None:
        admin = administrator()
        logo = stored_logo()

        body = _body(signed_in_as(admin).get(_url()))
        images = _site_icon_preview_tags(body)
        versioned_ico = reverse("company:site_icon", args=[logo.version, "ico"])
        versioned_png = reverse("company:site_icon", args=[logo.version, "32"])

        assert len(images) == 2
        assert f'<img src="{versioned_ico}"' in images[0]
        assert f'data-site-icon-stored-src="{versioned_ico}"' in images[0]
        assert f'<img src="{versioned_png}"' in images[1]
        assert f'data-site-icon-stored-src="{versioned_png}"' in images[1]
        assert reverse("company:site_icon_current", args=["ico"]) not in body
        assert reverse("company:site_icon_current", args=["32"]) not in body
        # The summary above still describes the persisted identity.
        assert "Logo actual" in body
        assert f"Versión {logo.version}" in body
        assert f"/empresa/logo/{logo.version}/display/" in body

    def test_when_logo_predates_site_icons_should_preview_the_monogram(self) -> None:
        stored_logo()
        CompanyLogo.objects.filter(pk=COMPANY_LOGO_ID).update(
            site_icon_32="",
            site_icon_ico="",
            apple_touch_icon="",
        )

        body = _body(signed_in_as(administrator()).get(_url()))
        images = _site_icon_preview_tags(body)
        stable_ico = reverse("company:site_icon_current", args=["ico"])
        stable_png = reverse("company:site_icon_current", args=["32"])

        assert len(images) == 2
        assert f'<img src="{stable_ico}"' in images[0]
        assert f'data-site-icon-stored-src="{stable_ico}"' in images[0]
        assert f'<img src="{stable_png}"' in images[1]
        assert f'data-site-icon-stored-src="{stable_png}"' in images[1]
        assert reverse("company:site_icon", args=[1, "ico"]) not in body
        assert reverse("company:site_icon", args=[1, "32"]) not in body

    def test_when_the_crop_moves_should_update_both_tab_previews(
        self, template: str
    ) -> None:
        start = template.index("function setPreviewSource(url)")
        end = template.index("function cancelScheduledPreview()")
        setter = template[start:end]

        assert "function siteIconPreviews()" in template
        assert "document.querySelectorAll('[data-site-icon-preview]')" in template
        assert "siteIconPreviews().forEach" in setter
        assert "image.setAttribute('src', url);" in setter

    def test_when_cancel_reject_or_reset_should_restore_the_stored_source(
        self, template: str
    ) -> None:
        restore_start = template.index("function restorePreviews()")
        restore_end = template.index("function setPreviewSource(url)")
        restore = template[restore_start:restore_end]
        dispose_start = template.index("function dispose()")
        dispose_end = template.index("// UIX-103: every reset returns")
        dispose = template[dispose_start:dispose_end]
        reject_start = template.index("function rejectFile(message)")
        reject_end = template.index("function handleFileChange()")
        reject = template[reject_start:reject_end]
        cancel_start = template.index("function resetToInitialState()")
        cancel_end = template.index("function createCropper()")
        cancel = template[cancel_start:cancel_end]

        assert "siteIconPreviews().forEach" in restore
        assert "image.getAttribute(" in restore
        assert "'data-site-icon-stored-src'" in restore
        assert "image.setAttribute('src', storedSource);" in restore
        assert "restorePreviews();" in dispose
        assert "resetEditor();" in reject
        assert "resetEditor();" in cancel

    def test_when_preview_renders_should_keep_one_form_and_one_save_endpoint(
        self,
    ) -> None:
        body = _body(signed_in_as(administrator()).get(_url()))
        form_start = body.index("<form")
        form_end = body.index("</form>", form_start) + len("</form>")

        assert len(re.findall(r"<form\b", body)) == 1
        assert body.count(f'action="{reverse("company:identity")}"') == 1
        assert "data-site-icon-preview" not in body[form_start:form_end]


class TestSvgInput:
    """The browser-only SVG inspection and rasterization (ticket 07).

    There is no JavaScript test harness in this project (spec section 12), so
    the executable contract is pinned as script markup: the parser and its
    structural checks, the serialization that is rasterized instead of the
    original bytes, the proportional 1024 px raster, the honest quality copy
    and the Spanish error path. The interaction itself remains a manual browser
    seam.
    """

    def test_when_the_file_is_svg_should_parse_it_as_an_xml_image(
        self, template: str
    ) -> None:
        assert "SVG_MIME = 'image/svg+xml'" in template
        assert "new DOMParser().parseFromString(text, SVG_MIME)" in template
        assert "svgDocument.getElementsByTagName('parsererror').length > 0" in template
        assert "<!doctype|<!entity" in template
        assert "svgName(root) !== 'svg'" in template

    def test_when_inspecting_should_reject_every_active_element(
        self, template: str
    ) -> None:
        for element in (
            "'script'",
            "'foreignobject'",
            "'iframe'",
            "'object'",
            "'embed'",
            "'audio'",
            "'video'",
            "'canvas'",
            "'animate'",
            "'animatemotion'",
            "'animatetransform'",
            "'set'",
            "'discard'",
            "'handler'",
            "'listener'",
        ):
            assert element in template

    def test_when_inspecting_should_reject_event_and_external_references(
        self, template: str
    ) -> None:
        assert "name.indexOf('on') === 0" in template
        assert "name === 'href'" in template
        assert "attribute.localName || attribute.name" in template
        assert "tag === 'a'" in template
        assert "tag === 'image'" in template
        assert "target.charAt(0) === '#'" in template
        assert "isEmbeddedRasterData" in template
        assert "data:image\\/(png|jpeg|webp)" in template

    def test_when_inspecting_css_should_use_the_cssom(self, template: str) -> None:
        assert "new CSSStyleSheet()" in template
        assert "sheet.replaceSync" in template
        assert "CSSRule.IMPORT_RULE" in template
        assert "hasUnsafeCssValue" in template
        assert "lower.indexOf('image(') !== -1" in template
        assert "lower.indexOf('image-set(') !== -1" in template
        assert "expression(" in template
        assert "javascript:" in template
        assert "isSafeInlineStyle" in template

    def test_when_inspecting_should_cover_the_url_attributes_and_limits(
        self, template: str
    ) -> None:
        for attribute in (
            "'fill'",
            "'stroke'",
            "'filter'",
            "'clip-path'",
            "'mask'",
            "'marker-start'",
            "'marker-mid'",
            "'marker-end'",
            "'cursor'",
        ):
            assert attribute in template
        assert "SVG_MAX_TEXT_LENGTH = 1000000" in template
        assert "SVG_MAX_NODES = 5000" in template
        assert "SVG_MAX_SIDE = 20000" in template
        assert "tag === 'svg' && exceedsSvgDimensions(element)" in template
        assert "parseInt(form.getAttribute('data-max-bytes'), 10)" in template

    def test_when_valid_should_serialize_the_validated_dom_before_rasterizing(
        self, template: str
    ) -> None:
        assert "new XMLSerializer().serializeToString(svgDocument)" in template
        assert "new Blob([serialized], { type: SVG_MIME })" in template
        assert "image.src = safeUrl" in template
        assert "new File([blob], 'logo-svg.png'" in template
        # The final submission replaces the chosen file with a PNG crop.
        assert "new File([blob], 'logo.png', { type: 'image/png' })" in template

    def test_when_rasterizing_should_keep_the_svg_aspect_ratio(
        self, template: str
    ) -> None:
        """UIX-101: a 4:3 SVG becomes 1365 x 1024, never a stretched square."""
        assert "SVG_RASTER_SIZE = 1024" in template
        assert "SVG_RASTER_MAX_SIDE = 8192" in template
        assert (
            "var scale = SVG_RASTER_SIZE / Math.min(sourceWidth, sourceHeight);"
            in template
        )
        assert "targetWidth = Math.max(1, Math.round(sourceWidth * scale));" in template
        assert (
            "targetHeight = Math.max(1, Math.round(sourceHeight * scale));" in template
        )
        assert "canvas.width = targetWidth" in template
        assert "canvas.height = targetHeight" in template
        assert "context.drawImage(image, 0, 0, targetWidth, targetHeight)" in template
        assert "canvas.toBlob" in template
        assert "'image/png'" in template
        assert "svgIntrinsicSize(svgDocument)" in template

    def test_when_the_svg_is_an_embedded_or_square_source_should_not_stretch_it(
        self, template: str
    ) -> None:
        assert "root.getAttribute('viewBox')" in template
        assert "parts[2]" in template
        assert "parts[3]" in template
        assert "text.charAt(text.length - 1) === '%'" in template
        assert "(SVG_RASTER_SIZE - drawWidth) / 2" not in template

    def test_when_svg_is_rasterized_should_show_the_honest_quality_copy(
        self, template: str
    ) -> None:
        assert "Convirtiendo el SVG a PNG…" in template
        assert "SVG_RASTERIZED_MESSAGE = 'SVG rasterizado a 1024 px.'" in template
        assert "Se verá nítido al imprimir" not in template
        assert (
            "Contiene imágenes rasterizadas; su nitidez depende de esos recursos"
            in template
        )
        assert "svgHasEmbeddedBitmap" in template
        assert "hasEmbeddedBitmap" in template

    def test_when_the_svg_fails_should_explain_it_in_spanish_and_send_nothing(
        self, template: str
    ) -> None:
        assert "No se pudo leer el SVG. Prueba con otro archivo." in template
        assert "El SVG no es válido o no se pudo interpretar." in template
        assert "El SVG contiene elementos o referencias no permitidas." in template
        assert "El SVG es demasiado grande o complejo para procesarlo." in template
        assert (
            "No se pudo convertir el SVG en una imagen. Prueba con otro archivo."
            in template
        )
        assert (
            "Este navegador no puede revisar el SVG. Prueba con otro navegador "
            "o sube un PNG." in template
        )
        assert "El archivo supera el tamaño máximo de 5 MB." in template
        assert (
            "Formato no soportado. Usa PNG, JPEG, WebP o SVG sin comprimir." in template
        )
        assert "isSvgzFile" in template
        assert "/\\.svgz$/i.test(file.name || '')" in template

    def test_when_the_page_renders_should_keep_the_help_free_of_server_internals(
        self,
    ) -> None:
        """UIX-095: the screen teaches the task, not the validation pipeline."""
        body = _body(signed_in_as(administrator()).get(_url()))

        assert (
            "Formatos permitidos: PNG, JPEG, WebP o SVG "
            "(mín. 256 \u00d7 256 px, máx. 5 MB)." in body
        )
        assert "Ajusta el encuadre cuadrado antes de guardar." in body
        assert "no verifica la resolución original ni la inspección del SVG" not in body
        assert "la inspección del SVG ocurre en el navegador" not in body
        assert "Los archivos SVG necesitan JavaScript para convertirse a PNG" in body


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

    def test_when_svg_reaches_the_server_should_reject_and_write_nothing(
        self, media_root: Path
    ) -> None:
        """The server only ever accepts the PNG the browser rasterized."""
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
        assert not CompanyLogoVersion.objects.exists()
        assert not (media_root / "company" / "logo").exists()
        assert not AuditLog.objects.filter(
            action=AuditLog.Action.COMPANY_LOGO_UPDATED
        ).exists()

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
        logo = stored_logo()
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

    def test_when_svg_is_posted_without_javascript_should_render_400(self) -> None:
        response = signed_in_as(administrator()).post(
            _url(),
            {
                "image": SimpleUploadedFile(
                    "logo.svg",
                    b"<svg xmlns='http://www.w3.org/2000/svg'></svg>",
                    content_type="image/svg+xml",
                )
            },
        )

        body = _body(response)
        assert response.status_code == 400
        assert "El archivo no es una imagen válida." in body
        assert _logo().version == 0
        assert not CompanyLogoVersion.objects.exists()


class TestShapeSelector:
    """The shape control, its previews and the removal trigger (ticket 04)."""

    def test_when_logo_exists_should_render_three_enabled_options(self) -> None:
        admin = administrator()
        set_company_logo(
            actor=admin,
            image=logo_upload(size=1024),
            shape="rounded",
        )

        body = _body(signed_in_as(admin).get(_url()))

        for value, label in (
            ("square", "Cuadrada"),
            ("rounded", "Redondeada"),
            ("circle", "Circular"),
        ):
            tag = input_opening_tag(body, f"logo-shape-{value}")
            assert 'name="shape"' in tag
            assert f'value="{value}"' in tag
            assert "disabled" not in tag
            assert label in body
        assert "checked" in input_opening_tag(body, "logo-shape-rounded")
        assert 'value="1"' in input_opening_tag(body, "id_expected_version")
        assert "Forma Redondeada" in body
        assert "Cambiar la forma regenera las variantes" in body

    def test_when_no_logo_should_lock_the_shape_options(self) -> None:
        """UIX-097: no active-looking or selectable shape before an image."""
        body = _body(signed_in_as(administrator()).get(_url()))
        tag = _shape_options_tag(body)

        assert "transition-opacity" in tag
        assert "opacity-50" in tag
        assert "pointer-events-none" in tag
        assert "select-none" in tag
        assert "opacity-60" not in tag
        assert "border-blue-600" not in _shape_options_block(body)
        assert "Sube un logo para elegir la forma." in body

    def test_when_logo_exists_should_unlock_the_shape_options(self) -> None:
        admin = administrator()
        set_company_logo(actor=admin, image=logo_upload(size=1024))

        body = _body(signed_in_as(admin).get(_url()))
        tag = _shape_options_tag(body)

        assert "opacity-50" not in tag
        assert "pointer-events-none" not in tag
        assert "select-none" not in tag
        assert "border-blue-600" in _shape_label_tag(body, "circle")
        assert "border-gray-300" in _shape_label_tag(body, "square")

    def test_when_logo_exists_should_preview_the_three_shapes(self) -> None:
        admin = administrator()
        set_company_logo(
            actor=admin,
            image=logo_upload(size=1024),
            shape="circle",
        )

        body = _body(signed_in_as(admin).get(_url()))

        assert "Vistas previas" in body
        assert "Soportes" in body
        assert body.count("h-16 w-16 shrink-0 object-cover") == 3
        assert "rounded-none" in body
        assert "rounded-[22%]" in body
        assert "rounded-full" in body
        assert body.count(reverse("company:logo_master")) >= 3
        assert "Barra lateral" in body
        assert "Barra contraída" in body
        assert "Comprobante" in body

    def test_when_no_logo_should_disable_the_selector_and_hide_removal(self) -> None:
        html = _html(signed_in_as(administrator()).get(_url()))
        body = page_body(html)

        for value in ("square", "rounded", "circle"):
            assert "disabled" in input_opening_tag(body, f"logo-shape-{value}")
        hidden = input_opening_tag(body, "company-logo-default-shape")
        assert 'name="shape"' in hidden
        assert 'value="circle"' in hidden
        assert "disabled" not in hidden
        assert "Sube un logo para elegir la forma." in body
        assert "Sin logo" in body
        assert "Cuadrada" in body
        assert "Redondeada" in body
        assert "Circular" in body
        assert confirm_trigger_count(html) == 0

    def test_when_logo_exists_should_offer_the_shared_removal_dialog(self) -> None:
        admin = administrator()
        set_company_logo(actor=admin, image=logo_upload(size=1024))

        html = _html(signed_in_as(admin).get(_url()))
        trigger = control_opening_tag(page_body(html), "Quitar logo")

        assert confirm_trigger_count(html) == 1
        assert 'data-confirm-title="Quitar logo"' in trigger
        assert 'data-confirm-mode="form"' in trigger
        assert 'data-confirm-method="POST"' in trigger
        assert f'data-confirm-url="{reverse("company:remove_logo")}"' in trigger
        assert 'data-confirm-tone="danger"' in trigger
        assert 'data-confirm-icon="danger"' in trigger
        assert "Las versiones anteriores se conservan" in trigger
        assert "hx-confirm" not in page_body(html)
        assert "window.confirm" not in page_body(html)

    def test_when_no_logo_should_not_offer_removal_or_a_removal_endpoint(
        self,
    ) -> None:
        html = _html(signed_in_as(administrator()).get(_url()))

        assert confirm_trigger_count(html) == 0
        assert "Quitar logo" not in page_body(html)


class TestShapeSave:
    """Saving only the shape, the no-op and the version conflict."""

    def test_when_only_shape_is_posted_should_bump_version_and_audit_it(
        self,
    ) -> None:
        admin = administrator()
        set_company_logo(
            actor=admin,
            image=logo_upload(size=1024),
            shape="circle",
        )
        http = signed_in_as(admin)

        response = http.post(
            _url(),
            {"shape": "square", "expected_version": "1"},
            HTTP_HX_REQUEST="true",
        )

        assert response.status_code == 200
        assert response["HX-Redirect"] == _url()
        logo = _logo()
        assert logo.version == 2
        assert logo.shape == "square"
        assert logo.has_logo is True
        assert CompanyLogoVersion.objects.filter(version=2).exists()
        shape_rows = AuditLog.objects.filter(
            action=AuditLog.Action.COMPANY_LOGO_UPDATED,
            field="shape",
        )
        assert shape_rows.count() == 1
        assert shape_rows.get().old_value == "Circular"
        assert shape_rows.get().new_value == "Cuadrada"
        assert (
            AuditLog.objects.filter(
                action=AuditLog.Action.COMPANY_LOGO_UPDATED,
                field="logo",
            ).count()
            == 1
        )

        page = http.get(response["HX-Redirect"])
        html = _html(page)
        assert "Logo actualizado." in html
        assert "Forma Cuadrada" in _body(page)
        assert 'src="/empresa/logo/2/small/"' in sidebar_markup(html)

    def test_when_shape_is_unchanged_should_not_bump_and_should_say_so(self) -> None:
        admin = administrator()
        set_company_logo(
            actor=admin,
            image=logo_upload(size=1024),
            shape="circle",
        )
        http = signed_in_as(admin)

        response = http.post(
            _url(),
            {"shape": "circle", "expected_version": "1"},
            HTTP_HX_REQUEST="true",
        )

        assert response.status_code == 200
        assert _logo().version == 1
        assert CompanyLogoVersion.objects.count() == 1
        assert not AuditLog.objects.filter(
            action=AuditLog.Action.COMPANY_LOGO_UPDATED,
            field="shape",
        ).exists()

        page = http.get(response["HX-Redirect"])
        assert "No hubo cambios en el logo." in _html(page)

    def test_when_only_shape_is_posted_without_javascript_should_redirect(
        self,
    ) -> None:
        admin = administrator()
        set_company_logo(
            actor=admin,
            image=logo_upload(size=1024),
            shape="circle",
        )

        response = signed_in_as(admin).post(
            _url(),
            {"shape": "rounded", "expected_version": "1"},
        )

        assert response.status_code == 302
        assert response["Location"] == _url()
        assert _logo().version == 2
        assert _logo().shape == "rounded"

    def test_when_expected_version_is_stale_should_show_current_and_reload(
        self,
    ) -> None:
        admin = administrator()
        set_company_logo(
            actor=admin,
            image=logo_upload(size=1024),
            shape="circle",
        )
        change_company_logo_shape(
            actor=administrator(),
            shape="square",
            expected_version=1,
        )
        current = _logo()
        current_names = (current.master.name, current.display.name, current.small.name)

        response = signed_in_as(admin).post(
            _url(),
            {"shape": "rounded", "expected_version": "1"},
            HTTP_HX_REQUEST="true",
        )

        body = _html(response)
        assert response.status_code == 200
        assert "HX-Redirect" not in response.headers
        assert "El logo cambió en otra sesión." in body
        assert "Identidad vigente: versión 2, forma Cuadrada." in body
        assert "/empresa/logo/2/display/" in body
        assert 'href="/empresa/"' in control_opening_tag(body, "Recargar identidad")
        assert 'hx-boost="false"' in control_opening_tag(body, "Recargar identidad")

        refreshed = _logo()
        assert refreshed.version == 2
        assert refreshed.shape == "square"
        assert (
            refreshed.master.name,
            refreshed.display.name,
            refreshed.small.name,
        ) == current_names
        assert CompanyLogoVersion.objects.count() == 2
        assert (
            AuditLog.objects.filter(
                action=AuditLog.Action.COMPANY_LOGO_UPDATED,
                field="shape",
            ).count()
            == 1
        )

    def test_when_expected_version_is_stale_without_javascript_should_render_400(
        self,
    ) -> None:
        admin = administrator()
        set_company_logo(actor=admin, image=logo_upload(size=1024), shape="circle")
        change_company_logo_shape(
            actor=administrator(),
            shape="square",
            expected_version=1,
        )

        response = signed_in_as(admin).post(
            _url(),
            {"shape": "rounded", "expected_version": "1"},
        )

        body = _body(response)
        assert response.status_code == 400
        assert "El logo cambió en otra sesión." in body
        assert "Identidad vigente: versión 2, forma Cuadrada." in body
        assert "Recargar identidad" in body
        assert _logo().version == 2
        assert _logo().shape == "square"

    def test_when_shape_is_posted_without_expected_version_should_ask_to_reload(
        self,
    ) -> None:
        admin = administrator()
        set_company_logo(
            actor=admin,
            image=logo_upload(size=1024),
            shape="circle",
        )

        response = signed_in_as(admin).post(
            _url(),
            {"shape": "square"},
            HTTP_HX_REQUEST="true",
        )

        body = _html(response)
        assert response.status_code == 200
        assert "HX-Redirect" not in response.headers
        assert "La página está desactualizada. Recarga e inténtalo de nuevo." in body
        assert "El logo cambió en otra sesión." not in body
        assert 'data-field-for="id_expected_version"' in body
        assert _logo().version == 1
        assert _logo().shape == "circle"
        assert CompanyLogoVersion.objects.count() == 1
        assert not AuditLog.objects.filter(
            action=AuditLog.Action.COMPANY_LOGO_UPDATED,
            field="shape",
        ).exists()

    def test_when_no_logo_and_only_shape_is_posted_should_ask_for_an_image(
        self,
    ) -> None:
        response = signed_in_as(administrator()).post(
            _url(),
            {"shape": "circle", "expected_version": "0"},
            HTTP_HX_REQUEST="true",
        )

        assert response.status_code == 200
        assert "Selecciona una imagen para el logo." in _html(response)
        assert _logo().version == 0
        assert not CompanyLogoVersion.objects.exists()

    def test_when_image_and_shape_are_posted_should_apply_both_last_write_wins(
        self,
    ) -> None:
        admin = administrator()
        set_company_logo(
            actor=admin,
            image=logo_upload(size=1024),
            shape="circle",
        )

        response = signed_in_as(admin).post(
            _url(),
            {
                "image": logo_upload(size=512),
                "shape": "rounded",
                "expected_version": "0",
            },
            HTTP_HX_REQUEST="true",
        )

        assert response.status_code == 200
        assert response["HX-Redirect"] == _url()
        logo = _logo()
        assert logo.version == 2
        assert logo.shape == "rounded"
        shape_rows = AuditLog.objects.filter(
            action=AuditLog.Action.COMPANY_LOGO_UPDATED,
            field="shape",
        )
        assert shape_rows.count() == 1
        assert shape_rows.get().new_value == "Redondeada"
        assert (
            AuditLog.objects.filter(
                action=AuditLog.Action.COMPANY_LOGO_UPDATED,
                field="logo",
                new_value="v2",
            ).count()
            == 1
        )

    def test_when_shape_change_storage_fails_should_answer_feedback_and_keep_it(
        self,
    ) -> None:
        admin = administrator()
        set_company_logo(
            actor=admin,
            image=logo_upload(size=1024),
            shape="circle",
        )

        with patch(
            "apps.company.services.default_storage.save",
            side_effect=OSError("storage is unavailable"),
        ):
            response = signed_in_as(admin).post(
                _url(),
                {"shape": "square", "expected_version": "1"},
                HTTP_HX_REQUEST="true",
            )

        assert response.status_code == 200
        assert "No se pudo guardar el logo. Inténtalo de nuevo." in _html(response)
        assert _logo().version == 1
        assert _logo().shape == "circle"
        assert CompanyLogoVersion.objects.count() == 1

    def test_when_master_is_unavailable_should_answer_feedback_and_keep_it(
        self,
    ) -> None:
        admin = administrator()
        logo = set_company_logo(
            actor=admin,
            image=logo_upload(size=1024),
            shape="circle",
        )
        default_storage.delete(logo.master.name)

        response = signed_in_as(admin).post(
            _url(),
            {"shape": "square", "expected_version": "1"},
            HTTP_HX_REQUEST="true",
        )

        assert response.status_code == 200
        assert "No se pudo leer el logo actual" in _html(response)
        assert _logo().version == 1
        assert _logo().shape == "circle"


class TestRemoval:
    """Removing the logo: PRG, shared dialog and retained versions."""

    def test_when_removal_is_posted_should_clear_the_identity_and_retain_history(
        self,
    ) -> None:
        admin = administrator()
        logo = set_company_logo(
            actor=admin,
            image=logo_upload(size=1024),
            shape="rounded",
        )
        version = CompanyLogoVersion.objects.get(version=logo.version)
        http = signed_in_as(admin)

        response = http.post(reverse("company:remove_logo"))

        assert response.status_code == 302
        assert response["Location"] == _url()
        removed = _logo()
        assert removed.version == 2
        assert removed.has_logo is False
        assert removed.shape == "circle"
        assert removed.updated_at is None
        assert CompanyLogoVersion.objects.filter(version=1).exists()
        for name in (
            version.master_name,
            version.display_name,
            version.small_name,
            version.site_icon_32_name,
            version.site_icon_ico_name,
            version.apple_touch_icon_name,
        ):
            assert default_storage.exists(name)

        page = http.get(response["Location"])
        html = _html(page)
        body = _body(page)
        assert "Logo eliminado. Se muestra la inicial de la empresa." in html
        assert "Sin logo" in body
        assert "Se muestra la inicial «S»" in body
        assert "Sube un logo para elegir la forma." in body
        assert "Cuadrada" in body
        assert "Redondeada" in body
        assert "Circular" in body
        assert "Quitar logo" not in body
        assert confirm_trigger_count(html) == 0
        assert "/empresa/logo/" not in sidebar_markup(html)

        # The retained version still serves its versioned URL.
        old_asset = Client().get(reverse("company:logo", args=[1, "display"]))
        assert old_asset.status_code == 200

    def test_when_removal_is_posted_with_htmx_should_redirect_via_header(
        self,
    ) -> None:
        admin = administrator()
        set_company_logo(actor=admin, image=logo_upload(size=1024))

        response = signed_in_as(admin).post(
            reverse("company:remove_logo"),
            HTTP_HX_REQUEST="true",
        )

        assert response.status_code == 200
        assert response["HX-Redirect"] == _url()
        assert _logo().has_logo is False

    def test_when_removal_is_requested_with_get_should_be_rejected(self) -> None:
        admin = administrator()
        set_company_logo(actor=admin, image=logo_upload(size=1024))

        response = signed_in_as(admin).get(reverse("company:remove_logo"))

        assert response.status_code == 405
        assert _logo().has_logo is True

    def test_when_vendor_posts_removal_should_forbid_and_keep_the_logo(self) -> None:
        admin = administrator()
        set_company_logo(actor=admin, image=logo_upload(size=1024))

        response = signed_in_as(vendor()).post(reverse("company:remove_logo"))

        assert response.status_code == 403
        assert _logo().has_logo is True
        assert _logo().version == 1

    def test_when_there_is_no_logo_should_redirect_without_writing(self) -> None:
        response = signed_in_as(administrator()).post(
            reverse("company:remove_logo"),
            follow=True,
        )

        assert response.status_code == 200
        assert "La empresa no tiene logo." in _html(response)
        assert _logo().version == 0
        assert not CompanyLogoVersion.objects.exists()
        assert not AuditLog.objects.filter(
            action=AuditLog.Action.COMPANY_LOGO_UPDATED
        ).exists()
