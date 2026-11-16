"""Domain exceptions for the company identity capability (ADR 0019).

The messages are user-facing Spanish and live here so the service, a future
form and the tests share one canonical wording. The service raises these
typed errors instead of Django's ``ValidationError``: the Empresa page is a
presentation layer that will translate them into inline feedback, while a
caller that skips the form layer (a test, a command) gets the same rejection.
"""

from __future__ import annotations

from core.exceptions import SnackSalesError

LOGO_PERMISSION_DENIED_MESSAGE = (
    "No tienes permiso para gestionar el logo de la empresa."
)
LOGO_NOT_IMAGE_MESSAGE = "El archivo no es una imagen válida."
LOGO_TOO_LARGE_MESSAGE = "El logo no puede superar los 5 MB."
LOGO_FORMAT_MESSAGE = "El logo debe estar en formato PNG, JPEG o WebP."
LOGO_NOT_SQUARE_MESSAGE = "El logo debe ser cuadrado, entre 512 y 1024 píxeles."
LOGO_ANIMATED_MESSAGE = "El logo no puede ser una imagen animada."
LOGO_TRANSPARENT_MESSAGE = "El logo no puede ser totalmente transparente."
LOGO_TOO_MANY_PIXELS_MESSAGE = "La imagen del logo es demasiado grande."
LOGO_INVALID_SHAPE_MESSAGE = "La forma del logo no es válida."
LOGO_STORAGE_MESSAGE = "No se pudo guardar el logo. Inténtalo de nuevo."
LOGO_NOT_SET_MESSAGE = "Sube un logo antes de elegir una forma."
LOGO_VERSION_CONFLICT_MESSAGE = (
    "El logo cambió en otra sesión. Recarga la identidad vigente antes de "
    "volver a intentarlo."
)
LOGO_MASTER_UNAVAILABLE_MESSAGE = (
    "No se pudo leer el logo actual. Vuelve a subir una imagen."
)
LOGO_LISTING_UNAVAILABLE_MESSAGE = (
    "El almacenamiento del logo no permite listar sus archivos; no se eliminó nada."
)
LOGO_REFERENCES_UNVERIFIABLE_MESSAGE = (
    "No se pudieron verificar las referencias de las versiones del logo; "
    "no se eliminó nada."
)


class CompanyLogoPermissionDeniedError(SnackSalesError):
    """Raised when an actor cannot manage the company logo.

    ``company.manage_logo`` is checked in the service layer, so a caller that
    reaches the write path directly is denied exactly as the screen is. A
    ``None`` actor is never authorized: managing the global brand is a human
    act and every change must be attributable.
    """

    def __init__(self) -> None:
        """Initialize with the canonical permission message."""
        super().__init__(LOGO_PERMISSION_DENIED_MESSAGE)


class InvalidCompanyLogoError(SnackSalesError):
    """Raised when the uploaded raster violates the logo contract.

    The server accepts only a square PNG, JPEG or WebP between 512 and 1024
    pixels, at most 5 MB, non-animated and not fully transparent. The message
    is the one the presentation layer shows inline.
    """


class InvalidCompanyLogoShapeError(SnackSalesError):
    """Raised when the requested shape is outside the closed vocabulary."""

    def __init__(self) -> None:
        """Initialize with the canonical shape message."""
        super().__init__(LOGO_INVALID_SHAPE_MESSAGE)


class CompanyLogoStorageError(SnackSalesError):
    """Raised when writing one of the three variants to storage fails.

    The service deletes the variants it already wrote before raising, so the
    existing logo stays intact and no version row or audit row is created. The
    original storage exception is preserved as the cause for the logs.
    """

    def __init__(self) -> None:
        """Initialize with the canonical storage message."""
        super().__init__(LOGO_STORAGE_MESSAGE)


class CompanyLogoNotSetError(SnackSalesError):
    """Raised when a shape change is requested without a stored logo.

    The shape is applied to generated display/small variants, so there is no
    master to regenerate while the identity has no logo. The page disables the
    selector in that state; the service still rejects a direct call instead of
    pretending the shape changed.
    """

    def __init__(self) -> None:
        """Initialize with the canonical no-logo message."""
        super().__init__(LOGO_NOT_SET_MESSAGE)


class CompanyLogoVersionConflictError(SnackSalesError):
    """Raised when a shape change was built against an outdated version.

    ``expected_version`` is compared after the singleton row is locked, so a
    page opened before another Administrator's change cannot re-apply the old
    shape (or resurrect the old files). The page answers with the current
    identity and a reload action; nothing is written.
    """

    def __init__(self) -> None:
        """Initialize with the canonical conflict message."""
        super().__init__(LOGO_VERSION_CONFLICT_MESSAGE)


class CompanyLogoMasterUnavailableError(SnackSalesError):
    """Raised when the stored master cannot be read for a shape change.

    The master is the source of a shape-only regeneration. A missing or
    corrupt file is a storage-state failure, not an upload validation error,
    so the Administrator is told to upload a new image rather than to fix a
    file they did not submit. Nothing is written.
    """

    def __init__(self) -> None:
        """Initialize with the canonical master message."""
        super().__init__(LOGO_MASTER_UNAVAILABLE_MESSAGE)


class CompanyLogoOrphanCleanupError(SnackSalesError):
    """Raised when orphan cleanup cannot prove that deleting is safe.

    The command only deletes token directories the version table does not
    reference. Before touching storage it must be able to list the logo root
    and to verify that every stored version - and the current singleton - point
    inside their own token directory. When either check cannot be completed,
    this error aborts the run with nothing deleted instead of guessing.
    """
