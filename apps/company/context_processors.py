"""Template context for the company identity surfaces.

The shell, the standalone authentication pages and the receipt all read the
single ``company`` context variable. It is composed by
:func:`apps.company.identity.company_identity` and now reads the logo
singleton once per render; there is still one composition point and one
context processor (ADR 0019).
"""

from django.http import HttpRequest

from apps.company.identity import CompanyIdentity, company_identity


def company_identity_context(_request: HttpRequest) -> dict[str, CompanyIdentity]:
    """Expose the current company identity as ``company`` to every template."""
    return {"company": company_identity()}
