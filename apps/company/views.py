"""Public, protected and administration views for the company identity.

Five surfaces, three audiences:

- the public, versioned display/small image the shell, the login page and the
  receipt render (``company:logo``). It needs no session because the anonymous
  login page shows the brand; its URL identifies the stored version, so an
  open page keeps loading after a replacement;
- the public, versioned Site icon the browser tab and the home screen consume
  (``company:site_icon``, ADR 0022). It serves only a stored PNG 32, ICO or
  Apple Touch variant; a legacy version without the derived names is the
  documented ``no-store`` 404, never a fallback, and the master is never
  exposed;
- the protected master the Empresa editor and its previews read
  (``company:logo_master``). It requires a session and ``company.manage_logo``,
  and it is never cached;
- the Empresa page itself (``company:identity``, ``/empresa/``), where an
  authorized Administrator replaces the logo, changes only its shape and opens
  the removal dialog. It is a full in-shell page, not a modal, and it is the
  only surface that loads the vendored Cropper bundle;
- the removal endpoint (``company:remove_logo``) the shared confirmation
  dialog posts to with a native form, ending in a full POST/redirect/GET.

The image routes resolve the real storage name from ``CompanyLogoVersion``
(public) or the singleton (master); a requested name is never reconstructed
into a path. The public cache lifetime is computed from the version's
``created_at`` and the 395-day retention, so a fresh version advertises one
year and an old one only the remaining time minus the safety margin. A missing
version or file, and an expired version, answer ``no-store``.

The page follows the capability's HTMX contract (ADR 0019): validation,
storage and version-conflict errors that must render feedback answer ``200``
with the fragment, authorization stays ``403``, and a successful save answers
``200`` plus ``HX-Redirect`` so the browser performs a full GET and the
sidebar and login brand are rebuilt. Without JavaScript the same form is a
native POST with ``400`` on validation/conflict and ``302`` on success.
"""

from __future__ import annotations

from typing import Any, Literal, cast

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.files.storage import default_storage
from django.db import DatabaseError
from django.http import (
    FileResponse,
    HttpRequest,
    HttpResponse,
    HttpResponseBase,
    HttpResponseForbidden,
    HttpResponseNotFound,
    HttpResponseNotModified,
)
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.http import parse_etags
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from apps.accounts.models import User
from apps.accounts.navigation import sidebar_groups_for
from apps.accounts.permissions import require_catalog_permission
from apps.company.exceptions import (
    LOGO_VERSION_CONFLICT_MESSAGE,
    CompanyLogoMasterUnavailableError,
    CompanyLogoNotSetError,
    CompanyLogoPermissionDeniedError,
    CompanyLogoStorageError,
    CompanyLogoVersionConflictError,
    InvalidCompanyLogoError,
)
from apps.company.forms import (
    COMPANY_LOGO_REQUIRED_MESSAGE,
    COMPANY_LOGO_STALE_FORM_MESSAGE,
    CompanyLogoForm,
)
from apps.company.identity import shape_preview_class
from apps.company.images import (
    MAX_COMPANY_LOGO_BYTES,
    MAX_COMPANY_LOGO_SIDE,
    MIN_COMPANY_LOGO_SIDE,
    MIN_COMPANY_LOGO_SOURCE_SIDE,
)
from apps.company.models import COMPANY_LOGO_ID, CompanyLogo, CompanyLogoVersion
from apps.company.monogram import render_monogram
from apps.company.retention import public_asset_cache_control
from apps.company.services import (
    COMPANY_LOGO_PERMISSION,
    change_company_logo_shape,
    remove_company_logo,
    set_company_logo,
)
from apps.company.shapes import (
    COMPANY_LOGO_SHAPE_LABELS,
    COMPANY_LOGO_SHAPES,
    LogoShape,
)
from apps.company.site_icon_assets import read_static_site_icon
from apps.company.site_icons import (
    SITE_ICON_CONTENT_TYPES,
    SITE_ICON_CURRENT_NAME_FIELD_BY_VARIANT,
    SITE_ICON_FALLBACK_CACHE_CONTROL,
    SITE_ICON_NAME_FIELD_BY_VARIANT,
    SITE_ICON_STABLE_CACHE_CONTROL,
    SITE_ICON_STATE_FALLBACK,
    SITE_ICON_STATE_LOGO,
    SITE_ICON_STATE_MONOGRAM,
    SiteIconState,
    SiteIconVariant,
    is_site_icon_variant,
    site_icon_etag,
)

#: The two public variants the versioned URL serves. The master is a separate
#: protected route and never appears in this vocabulary.
PublicVariant = Literal["display", "small"]

_PUBLIC_VARIANTS: frozenset[str] = frozenset({"display", "small"})


def _not_found() -> HttpResponse:
    """Return the asset 404, explicitly uncacheable.

    A missing version or file must not be cached: a later save reuses the same
    version number after a rolled-back attempt, and a browser that cached the
    404 would keep the recovered logo from ever appearing.
    """
    response = HttpResponseNotFound()
    response["Cache-Control"] = "no-store"
    return response


def _serve_stored_file(name: str, *, cache_control: str) -> HttpResponseBase:
    """Stream a stored logo file with the requested cache policy.

    Args:
        name: The real storage name captured at write time.
        cache_control: The full ``Cache-Control`` header value.

    Returns:
        The image response, or the uncacheable 404 when the file is gone.
    """
    try:
        stored_file = default_storage.open(name, "rb")
    except OSError:
        # A missing file is the documented 404; a backend-specific read error
        # is treated the same way for this public asset so a storage outage
        # never turns a logo request into a 500 or a cacheable error page.
        return _not_found()
    response: HttpResponseBase = FileResponse(stored_file, content_type="image/png")
    response["Cache-Control"] = cache_control
    response["X-Content-Type-Options"] = "nosniff"
    return response


@require_GET
def public_logo(
    _request: HttpRequest,
    version: int,
    variant: str,
) -> HttpResponseBase:
    """Serve one stored display/small variant, versioned and public.

    Args:
        _request: Unused; the route is anonymous by design.
        version: The stored version number from the URL.
        variant: ``display`` or ``small``.

    Returns:
        The image with its retention-bounded cache policy, or a ``no-store``
        404 when the version, the name or the file does not exist.
    """
    if variant not in _PUBLIC_VARIANTS:
        return _not_found()
    stored_version = (
        CompanyLogoVersion.objects.filter(version=version)
        .only("display_name", "small_name", "created_at")
        .first()
    )
    if stored_version is None:
        return _not_found()
    public_variant = cast(PublicVariant, variant)
    name = (
        stored_version.display_name
        if public_variant == "display"
        else stored_version.small_name
    )
    if not name:
        return _not_found()

    cache_control = public_asset_cache_control(
        stored_version.created_at,
        now=timezone.now(),
    )
    return _serve_stored_file(name, cache_control=cache_control)


def _read_stored_file(name: str) -> bytes | None:
    """Read one stored asset, translating a missing file or read error to ``None``.

    The Site icon responses are tiny, so they are read once to compute the
    content ETag; an absent name, a missing file and a backend read error are
    all the documented ``no-store`` 404, never a 500 or a cacheable error.
    """
    if not name:
        return None
    try:
        with default_storage.open(name, "rb") as stored:
            return cast(bytes, stored.read())
    except Exception:
        # Storage backends signal failures with their own exception types
        # (OSError locally, provider exceptions elsewhere). For a public
        # asset every one of them is the documented no-store 404, never a 500.
        return None


def _etag_matches(if_none_match: str | None, etag: str) -> bool:
    """Return whether an ``If-None-Match`` header names ``etag``.

    ``If-None-Match`` uses the weak comparison, so a client that sends the
    strong tag or its ``W/`` variant is answered the same. ``*`` matches any
    current representation, as the HTTP contract states.
    """
    candidates = parse_etags(if_none_match or "")
    if "*" in candidates:
        return True
    return any(candidate.removeprefix("W/") == etag for candidate in candidates)


def _serve_site_icon(
    request: HttpRequest,
    content: bytes,
    *,
    variant: SiteIconVariant,
    state: SiteIconState,
    cache_control: str,
) -> HttpResponseBase:
    """Serve one Site icon payload with its content ETag and cache policy.

    The versioned route is immutable for a stored version and the stable route
    revalidates a logo or monogram on every request, so the ETag is always the
    representation state plus the full SHA-256 of the exact bytes. A
    conditional request only receives ``304`` while that same representation
    is current; an error fallback is never handled here because it is
    ``no-store`` and must never be confirmed as fresh.
    """
    etag = site_icon_etag(state, content)
    headers = {
        "Cache-Control": cache_control,
        "ETag": etag,
        "X-Content-Type-Options": "nosniff",
    }
    if _etag_matches(request.headers.get("If-None-Match"), etag):
        return HttpResponseNotModified(headers=headers)
    return HttpResponse(
        content,
        content_type=SITE_ICON_CONTENT_TYPES[variant],
        headers=headers,
    )


@require_GET
def site_icon(
    request: HttpRequest,
    version: int,
    variant: str,
) -> HttpResponseBase:
    """Serve one stored Site icon variant of ``version``.

    This route is the versioned, normal-page source. It serves only an asset
    the version row names: an unknown variant, a missing version, a legacy row
    without the derived Site icons and a missing file all answer the same
    uncacheable 404. A fallback or monogram is the stable route's job (ticket
    03), never this one, and the master is not part of the vocabulary.

    Args:
        request: The conditional request; only ``If-None-Match`` is read.
        version: The stored version number from the URL.
        variant: ``32``, ``ico`` or ``apple``.

    Returns:
        The image with its retention-bounded cache policy and content ETag, a
        ``304`` when the client already holds this representation, or the
        ``no-store`` 404.
    """
    if not is_site_icon_variant(variant):
        return _not_found()
    name_field = SITE_ICON_NAME_FIELD_BY_VARIANT[variant]
    stored_version = (
        CompanyLogoVersion.objects.filter(version=version)
        .only(name_field, "created_at")
        .first()
    )
    if stored_version is None:
        return _not_found()
    name = cast(str, getattr(stored_version, name_field))
    content = _read_stored_file(name)
    if content is None:
        return _not_found()

    cache_control = public_asset_cache_control(
        stored_version.created_at,
        now=timezone.now(),
    )
    return _serve_site_icon(
        request,
        content,
        variant=variant,
        state=SITE_ICON_STATE_LOGO,
        cache_control=cache_control,
    )


def _current_logo_row() -> CompanyLogo | None:
    """Read the current singleton fields the stable route needs.

    The stable route reads the singleton once. The ``only`` list deliberately
    excludes the master, the version and the updated timestamp: this route can
    never expose or depend on the master, and the error pages ask only for a
    compact representation.
    """
    return (
        CompanyLogo.objects.filter(pk=COMPANY_LOGO_ID)
        .only("site_icon_32", "site_icon_ico", "apple_touch_icon")
        .first()
    )


def _serve_site_icon_fallback(variant: SiteIconVariant) -> HttpResponseBase:
    """Serve the committed static fallback with ``no-store``.

    A fallback represents a database, storage or renderer failure, so it must
    never be stored as if it were the current logo and it is never confirmed by
    a conditional request: even a matching ``If-None-Match`` is answered with
    the asset and ``no-store``. A missing asset is the documented ``404
    no-store``; the error page that links it still renders independently.
    """
    content = read_static_site_icon(variant)
    if content is None:
        return _not_found()
    return HttpResponse(
        content,
        content_type=SITE_ICON_CONTENT_TYPES[variant],
        headers={
            "Cache-Control": SITE_ICON_FALLBACK_CACHE_CONTROL,
            "ETag": site_icon_etag(SITE_ICON_STATE_FALLBACK, content),
            "X-Content-Type-Options": "nosniff",
        },
    )


def _serve_monogram(request: HttpRequest, variant: SiteIconVariant) -> HttpResponseBase:
    """Serve the configured company's monogram with ``no-cache``.

    Any renderer failure (FreeType unavailable, a font or Pillow error) is
    translated into the static fallback so a tab request never answers a 500.
    The broad catch is deliberate and confined to this generated asset.
    """
    try:
        content = render_monogram(variant)
    except Exception:
        # A favicon must never break the page that requested it; the
        # documented degradation is the committed static asset.
        return _serve_site_icon_fallback(variant)
    return _serve_site_icon(
        request,
        content,
        variant=variant,
        state=SITE_ICON_STATE_MONOGRAM,
        cache_control=SITE_ICON_STABLE_CACHE_CONTROL,
    )


def _serve_current_site_icon(
    request: HttpRequest,
    variant: SiteIconVariant,
) -> HttpResponseBase:
    """Resolve the representation current at request time.

    A complete stored set wins and is served with ``no-cache``. No logo, a
    missing singleton and a legacy logo without the derived names all fall to
    the monogram; only a database read failure, a stored-file read failure or
    a monogram rendering failure falls all the way to the static asset, and
    that response is ``no-store``.
    """
    try:
        logo = _current_logo_row()
    except DatabaseError:
        return _serve_site_icon_fallback(variant)

    if logo is None or not logo.has_site_icons:
        return _serve_monogram(request, variant)

    field = getattr(logo, SITE_ICON_CURRENT_NAME_FIELD_BY_VARIANT[variant])
    name = cast(str, field.name)
    content = _read_stored_file(name)
    if content is None:
        return _serve_site_icon_fallback(variant)
    return _serve_site_icon(
        request,
        content,
        variant=variant,
        state=SITE_ICON_STATE_LOGO,
        cache_control=SITE_ICON_STABLE_CACHE_CONTROL,
    )


@require_GET
def site_icon_current(request: HttpRequest, variant: str) -> HttpResponseBase:
    """Serve the current Site icon, monogram or static fallback.

    This is the stable public route error pages and ``/favicon.ico`` consume:
    it is not versioned, so it always resolves the representation current at
    request time. It never serves the master and never borrows the logo
    storage for the fallback.

    Args:
        request: The conditional request; only ``If-None-Match`` is read.
        variant: ``32``, ``ico`` or ``apple``.

    Returns:
        The current representation, a ``304`` when a logo or monogram is
        unchanged, or the uncacheable 404 when even the static fallback is
        missing.
    """
    if not is_site_icon_variant(variant):
        return _not_found()
    return _serve_current_site_icon(request, variant)


@require_GET
def favicon_ico(request: HttpRequest) -> HttpResponseBase:
    """Serve the current ICO directly at ``/favicon.ico``.

    The browser's automatic request must not redirect: it receives the same
    representation and ETag policy as the stable ICO route, with the logo, the
    monogram or the static fallback current at request time.
    """
    return _serve_current_site_icon(request, "ico")


@login_required
@require_catalog_permission(COMPANY_LOGO_PERMISSION)
@require_GET
def master_logo(_request: HttpRequest) -> HttpResponseBase:
    """Serve the current master to an authorized Administrator.

    The master is the editor asset: it requires ``company.manage_logo`` and is
    answered ``private, no-store`` so it never lands in a shared cache. The
    singleton holds the current real name; without a logo the route answers the
    same uncacheable 404 as the public view.
    """
    logo = CompanyLogo.objects.filter(pk=COMPANY_LOGO_ID).only("master").first()
    if logo is None or not logo.master:
        return _not_found()
    master_name = logo.master.name
    if not master_name:
        return _not_found()
    return _serve_stored_file(master_name, cache_control="private, no-store")


# ── Empresa page (company:identity) ─────────────────────────────────────────

COMPANY_IDENTITY_URL_NAME = "company:identity"
COMPANY_IDENTITY_PAGE_TITLE = "Identidad de la empresa"
COMPANY_LOGO_UPDATED_MESSAGE = "Logo actualizado."
COMPANY_LOGO_UNCHANGED_MESSAGE = "No hubo cambios en el logo."
COMPANY_LOGO_REMOVED_MESSAGE = "Logo eliminado. Se muestra la inicial de la empresa."
COMPANY_LOGO_NOTHING_TO_REMOVE_MESSAGE = "La empresa no tiene logo."

#: The shell's standard transient message lifetime, shared with the other
#: screens that acknowledge an action (UIX-102). Success fades after it; the
#: component always offers the close control and errors/warnings stay.
IDENTITY_MESSAGE_AUTO_DISMISS_MS = 4000

#: The feedback fragment the HTMX form swaps in. It is the only region a
#: validation answer replaces, which is what keeps the cropper and the chosen
#: file alive on screen.
_LOGO_FEEDBACK_TEMPLATE = "company/_logo_feedback.html"

#: The full page. A no-JavaScript rejection must render the same screen with
#: its errors inline, so both outcomes share one template.
_IDENTITY_TEMPLATE = "company/identity.html"


def _is_htmx(request: HttpRequest) -> bool:
    """Return whether the request carries the HTMX header.

    Reads the header directly rather than ``request.htmx`` because
    django-htmx's attribute is not typed under mypy strict - the same helper
    the sales, accounts, inventory and audit views use.
    """
    return request.headers.get("HX-Request") == "true"


def _identity_context(
    request: HttpRequest,
    form: CompanyLogoForm,
    *,
    conflict: bool = False,
) -> dict[str, Any]:
    """Build the page context shared by the GET and the no-JS rejection.

    The company identity itself comes from the context processor, the single
    composition point (ADR 0019). This helper only adds what the screen owns:
    the form, the shape selector's options with the preview classes derived
    from the server mask's constant, the copy's numbers read from the image
    contract and the shell's navigation. It deliberately does not read the
    logo a second time.
    """
    user = cast(User, request.user)
    return {
        "form": form,
        "conflict": conflict,
        "logo_shapes": [
            {
                "value": shape,
                "label": COMPANY_LOGO_SHAPE_LABELS[shape],
                "css_class": shape_preview_class(shape),
            }
            for shape in COMPANY_LOGO_SHAPES
        ],
        "logo_shape_classes": {
            shape: shape_preview_class(shape) for shape in COMPANY_LOGO_SHAPES
        },
        "sidebar_nav": sidebar_groups_for(user),
        "active_nav": COMPANY_IDENTITY_URL_NAME,
        "page_title": COMPANY_IDENTITY_PAGE_TITLE,
        "back_url": reverse("accounts:dashboard"),
        "logo_max_mb": MAX_COMPANY_LOGO_BYTES // (1024 * 1024),
        "logo_max_bytes": MAX_COMPANY_LOGO_BYTES,
        "logo_min_side": MIN_COMPANY_LOGO_SIDE,
        "logo_min_source_side": MIN_COMPANY_LOGO_SOURCE_SIDE,
        "logo_max_side": MAX_COMPANY_LOGO_SIDE,
        "messages_auto_dismiss_ms": IDENTITY_MESSAGE_AUTO_DISMISS_MS,
    }


def _render_identity(
    request: HttpRequest,
    *,
    form: CompanyLogoForm,
    status: int = 200,
    conflict: bool = False,
) -> HttpResponse:
    """Render the full Empresa page, with or without form errors."""
    return render(
        request,
        _IDENTITY_TEMPLATE,
        _identity_context(request, form, conflict=conflict),
        status=status,
    )


def _reject_logo_form(
    request: HttpRequest,
    *,
    form: CompanyLogoForm,
    conflict: bool = False,
) -> HttpResponse:
    """Answer a rejected save in the shape its caller can consume.

    An HTMX caller gets ``200`` with the feedback fragment (ADR 0019's HTMX
    contract; the cropper and the file stay because nothing else is swapped).
    A native form gets ``400`` with the full page and its errors inline. The
    file itself is never re-rendered: browsers cannot repopulate a file input,
    which is why the no-JS error path is documented as not preserving it.
    ``conflict`` adds the current identity and the reload action to the
    feedback; the message itself is a non-field error so both callers show it.
    """
    if _is_htmx(request):
        return render(
            request,
            _LOGO_FEEDBACK_TEMPLATE,
            {"form": form, "conflict": conflict},
            status=200,
        )
    return _render_identity(request, form=form, status=400, conflict=conflict)


def _reject_version_conflict(
    request: HttpRequest,
    *,
    form: CompanyLogoForm,
) -> HttpResponse:
    """Reject a shape change built against an outdated identity.

    Nothing was written: the service compared ``expected_version`` after
    locking the singleton and raised. The feedback names the current version
    (read fresh by the context processor) and offers a full-page reload, so
    the Administrator can see the change another session made.
    """
    form.add_error(None, LOGO_VERSION_CONFLICT_MESSAGE)
    return _reject_logo_form(request, form=form, conflict=True)


@login_required(login_url="accounts:login")
@require_catalog_permission(COMPANY_LOGO_PERMISSION)
@require_http_methods(["GET", "POST"])
def identity(request: HttpRequest) -> HttpResponse:
    """Open the Empresa page or save its logo image and/or shape.

    The permission is enforced twice on purpose: the decorator protects the
    screen, and every service checks it again after the form has been read, so
    a permission revoked between the two steps is still denied with ``403``
    and nothing is written.

    One form, two write paths. A submitted image is a replacement and keeps
    the last-saved-wins policy (``expected_version`` is ignored). Without an
    image, the selected shape is regenerated from the stored master and the
    page's ``expected_version`` is required, so a stale page is rejected
    before it can re-apply an old shape.
    """
    if request.method == "GET":
        return _render_identity(request, form=CompanyLogoForm())

    form = CompanyLogoForm(request.POST, request.FILES)
    if not form.is_valid():
        return _reject_logo_form(request, form=form)

    actor = cast(User, request.user)
    image = cast(Any, form.cleaned_data.get("image"))
    shape_value = form.cleaned_data.get("shape") or None
    expected_version = form.cleaned_data.get("expected_version")

    try:
        if image is not None:
            set_company_logo(
                actor=actor,
                image=image,
                shape=cast(LogoShape, shape_value) if shape_value is not None else None,
            )
            changed = True
        else:
            if shape_value is None:
                form.add_error("image", COMPANY_LOGO_REQUIRED_MESSAGE)
                return _reject_logo_form(request, form=form)
            if expected_version is None:
                form.add_error("expected_version", COMPANY_LOGO_STALE_FORM_MESSAGE)
                return _reject_logo_form(request, form=form)
            result = change_company_logo_shape(
                actor=actor,
                shape=cast(LogoShape, shape_value),
                expected_version=expected_version,
            )
            changed = result.changed
    except CompanyLogoPermissionDeniedError as exc:
        return HttpResponseForbidden(str(exc))
    except CompanyLogoVersionConflictError:
        return _reject_version_conflict(request, form=form)
    except CompanyLogoNotSetError:
        form.add_error("image", COMPANY_LOGO_REQUIRED_MESSAGE)
        return _reject_logo_form(request, form=form)
    except InvalidCompanyLogoError as exc:
        form.add_error("image", str(exc))
        return _reject_logo_form(request, form=form)
    except (CompanyLogoMasterUnavailableError, CompanyLogoStorageError) as exc:
        form.add_error(None, str(exc))
        return _reject_logo_form(request, form=form)

    if changed:
        messages.success(request, COMPANY_LOGO_UPDATED_MESSAGE)
    else:
        messages.info(request, COMPANY_LOGO_UNCHANGED_MESSAGE)
    return _answer_identity_saved(request)


@login_required(login_url="accounts:login")
@require_catalog_permission(COMPANY_LOGO_PERMISSION)
@require_POST
def remove_logo(request: HttpRequest) -> HttpResponse:
    """Remove the current logo behind the shared confirmation dialog.

    The dialog posts a native form, so the normal outcome is a POST/redirect/
    GET (``302``) that rebuilds the whole shell and its now-fallback brand. An
    HTMX caller is answered ``200`` plus ``HX-Redirect`` for the same full
    page. The service keeps every retained version and file; only the current
    fields, the version and the shape change.
    """
    actor = cast(User, request.user)
    try:
        result = remove_company_logo(actor=actor)
    except CompanyLogoPermissionDeniedError as exc:
        return HttpResponseForbidden(str(exc))
    if result.changed:
        messages.success(request, COMPANY_LOGO_REMOVED_MESSAGE)
    else:
        messages.info(request, COMPANY_LOGO_NOTHING_TO_REMOVE_MESSAGE)
    return _answer_identity_saved(request)


def _answer_identity_saved(request: HttpRequest) -> HttpResponse:
    """Return the full-navigation answer shared by save and removal."""
    destination = reverse(COMPANY_IDENTITY_URL_NAME)
    if _is_htmx(request):
        response = HttpResponse(status=200)
        response["HX-Redirect"] = destination
        return response
    return redirect(COMPANY_IDENTITY_URL_NAME)
