"""Public, protected and administration views for the company identity.

Three surfaces, three audiences:

- the public, versioned display/small image the shell, the login page and the
  receipt render (``company:logo``). It needs no session because the anonymous
  login page shows the brand; its URL identifies the stored version, so an
  open page keeps loading after a replacement;
- the protected master the Empresa editor reads (``company:logo_master``). It
  requires a session and ``company.manage_logo``, and it is never cached;
- the Empresa page itself (``company:identity``, ``/empresa/``), where an
  authorized Administrator replaces the logo through the cropper editor. It is
  a full in-shell page, not a modal, and it is the only surface that loads the
  vendored Cropper bundle.

The image routes resolve the real storage name from ``CompanyLogoVersion``
(public) or the singleton (master); a requested name is never reconstructed
into a path. The public cache lifetime is computed from the version's
``created_at`` and the 395-day retention, so a fresh version advertises one
year and an old one only the remaining time minus the safety margin. A missing
version or file, and an expired version, answer ``no-store``.

The page follows the capability's HTMX contract (ADR 0019): validation and
storage errors that must render feedback answer ``200`` with the fragment,
authorization stays ``403``, and a successful save answers ``200`` plus
``HX-Redirect`` so the browser performs a full GET and the sidebar and login
brand are rebuilt. Without JavaScript the same form is a native POST with
``400`` on validation and ``302`` on success.
"""

from __future__ import annotations

from typing import Any, Literal, cast

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.files.storage import default_storage
from django.http import (
    FileResponse,
    HttpRequest,
    HttpResponse,
    HttpResponseBase,
    HttpResponseForbidden,
    HttpResponseNotFound,
)
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_GET, require_http_methods

from apps.accounts.models import User
from apps.accounts.navigation import sidebar_groups_for
from apps.accounts.permissions import require_catalog_permission
from apps.company.exceptions import (
    CompanyLogoPermissionDeniedError,
    CompanyLogoStorageError,
    InvalidCompanyLogoError,
)
from apps.company.forms import CompanyLogoForm
from apps.company.images import (
    MASTER_SIZE,
    MAX_COMPANY_LOGO_BYTES,
    MAX_COMPANY_LOGO_SIDE,
    MIN_COMPANY_LOGO_SIDE,
)
from apps.company.models import COMPANY_LOGO_ID, CompanyLogo, CompanyLogoVersion
from apps.company.retention import public_logo_max_age
from apps.company.services import COMPANY_LOGO_PERMISSION, set_company_logo
from apps.company.shapes import DEFAULT_LOGO_SHAPE, LogoShape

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

    max_age = public_logo_max_age(stored_version.created_at, now=timezone.now())
    cache_control = (
        f"public, max-age={max_age}, immutable" if max_age > 0 else "no-store"
    )
    return _serve_stored_file(name, cache_control=cache_control)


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


def _identity_context(request: HttpRequest, form: CompanyLogoForm) -> dict[str, Any]:
    """Build the page context shared by the GET and the no-JS rejection.

    The company identity itself comes from the context processor, the single
    composition point (ADR 0019). This helper only adds what the screen owns:
    the form, the copy's numbers read from the image contract and the shell's
    navigation. It deliberately does not read the logo a second time.
    """
    user = cast(User, request.user)
    return {
        "form": form,
        "sidebar_nav": sidebar_groups_for(user),
        "active_nav": COMPANY_IDENTITY_URL_NAME,
        "page_title": COMPANY_IDENTITY_PAGE_TITLE,
        "back_url": reverse("accounts:dashboard"),
        "logo_max_mb": MAX_COMPANY_LOGO_BYTES // (1024 * 1024),
        "logo_master_size": MASTER_SIZE,
        "logo_min_side": MIN_COMPANY_LOGO_SIDE,
        "logo_max_side": MAX_COMPANY_LOGO_SIDE,
    }


def _render_identity(
    request: HttpRequest,
    *,
    form: CompanyLogoForm,
    status: int = 200,
) -> HttpResponse:
    """Render the full Empresa page, with or without form errors."""
    return render(
        request,
        _IDENTITY_TEMPLATE,
        _identity_context(request, form),
        status=status,
    )


def _reject_logo_form(
    request: HttpRequest,
    *,
    form: CompanyLogoForm,
) -> HttpResponse:
    """Answer a rejected save in the shape its caller can consume.

    An HTMX caller gets ``200`` with the feedback fragment (ADR 0019's HTMX
    contract; the cropper and the file stay because nothing else is swapped).
    A native form gets ``400`` with the full page and its errors inline. The
    file itself is never re-rendered: browsers cannot repopulate a file input,
    which is why the no-JS error path is documented as not preserving it.
    """
    if _is_htmx(request):
        return render(request, _LOGO_FEEDBACK_TEMPLATE, {"form": form}, status=200)
    return _render_identity(request, form=form, status=400)


@login_required(login_url="accounts:login")
@require_catalog_permission(COMPANY_LOGO_PERMISSION)
@require_http_methods(["GET", "POST"])
def identity(request: HttpRequest) -> HttpResponse:
    """Open the Empresa page or replace the logo from its editor.

    The permission is enforced twice on purpose: the decorator protects the
    screen, and :func:`set_company_logo` checks it again after the form has
    been read, so a permission revoked between the two steps is still denied
    with ``403`` and nothing is written.
    """
    if request.method == "GET":
        return _render_identity(request, form=CompanyLogoForm())

    form = CompanyLogoForm(request.POST, request.FILES)
    if not form.is_valid():
        return _reject_logo_form(request, form=form)

    actor = cast(User, request.user)
    # The page has no shape selector yet (ticket 04), so it never invents a
    # shape: without a logo it uses the documented circular default, and with
    # one it preserves the shape the stored logo already carries. Replacing an
    # image must not silently re-mask a rounded or square logo.
    stored_shape = (
        CompanyLogo.objects.filter(pk=COMPANY_LOGO_ID)
        .only("shape")
        .values_list("shape", flat=True)
        .first()
    )
    shape = (
        cast(LogoShape, stored_shape)
        if stored_shape is not None
        else DEFAULT_LOGO_SHAPE
    )
    try:
        set_company_logo(
            actor=actor,
            image=cast(Any, form.cleaned_data["image"]),
            shape=shape,
        )
    except CompanyLogoPermissionDeniedError as exc:
        return HttpResponseForbidden(str(exc))
    except InvalidCompanyLogoError as exc:
        form.add_error("image", str(exc))
        return _reject_logo_form(request, form=form)
    except CompanyLogoStorageError as exc:
        form.add_error(None, str(exc))
        return _reject_logo_form(request, form=form)

    messages.success(request, COMPANY_LOGO_UPDATED_MESSAGE)
    destination = reverse(COMPANY_IDENTITY_URL_NAME)
    if _is_htmx(request):
        response = HttpResponse(status=200)
        response["HX-Redirect"] = destination
        return response
    return redirect(COMPANY_IDENTITY_URL_NAME)
