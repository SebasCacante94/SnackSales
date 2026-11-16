"""Public and protected views for the company logo (ADR 0019).

Two surfaces, two audiences:

- the public, versioned display/small image the shell, the login page and the
  receipt render (``company:logo``). It needs no session because the anonymous
  login page shows the brand; its URL identifies the stored version, so an
  open page keeps loading after a replacement;
- the protected master the future Empresa editor will read
  (``company:logo_master``). It requires a session and
  ``company.manage_logo``, and it is never cached.

Both resolve the real storage name from ``CompanyLogoVersion`` (public) or the
singleton (master); a requested name is never reconstructed into a path. The
public cache lifetime is computed from the version's ``created_at`` and the
395-day retention, so a fresh version advertises one year and an old one only
the remaining time minus the safety margin. A missing version or file, and an
expired version, answer ``no-store``.
"""

from __future__ import annotations

from typing import Literal, cast

from django.contrib.auth.decorators import login_required
from django.core.files.storage import default_storage
from django.http import (
    FileResponse,
    HttpRequest,
    HttpResponse,
    HttpResponseBase,
    HttpResponseNotFound,
)
from django.utils import timezone
from django.views.decorators.http import require_GET

from apps.accounts.permissions import require_catalog_permission
from apps.company.models import COMPANY_LOGO_ID, CompanyLogo, CompanyLogoVersion
from apps.company.retention import public_logo_max_age
from apps.company.services import COMPANY_LOGO_PERMISSION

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
