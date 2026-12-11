"""Domain exceptions for the products domain."""

from core.exceptions import SnackSalesError


class ProductNameRequiredError(SnackSalesError):
    """Raised when a Product is created without a non-blank name.

    The domain requires every Product to have a name (used on the Receipt
    and in the product catalog). After stripping surrounding whitespace, a
    name made only of spaces is indistinguishable from an empty one, so the
    service rejects it rather than persisting a blank display name.
    """

    def __init__(self) -> None:
        """Initialize with a descriptive, user-facing message."""
        super().__init__("El nombre del producto es obligatorio.")


PHOTO_NOT_IMAGE_MESSAGE = "El archivo no es una imagen válida."
PHOTO_TOO_LARGE_MESSAGE = "La foto no puede superar los 5 MB."
PHOTO_FORMAT_MESSAGE = "La foto debe estar en formato JPEG, PNG o WebP."
PHOTO_TOO_MANY_PIXELS_MESSAGE = (
    "La foto tiene una resolución demasiado alta. Usa una imagen más pequeña."
)
PHOTO_ANIMATED_MESSAGE = "La foto no puede ser una imagen animada."


class InvalidProductPhotoError(SnackSalesError):
    """Raised when a Product's photo violates the photo contract (ADR 0008).

    The photo contract (ADR 0008 / ticket 04) is enforced by
    ``validate_product_photo``: real content sniffing with Pillow (never the
    file extension), JPEG/PNG/WebP only, and a 5 MB ceiling. ``create_product``
    and ``update_product`` raise this instead of propagating the form-facing
    ``ValidationError`` so the view can attach the canonical message inline
    and callers that skip the form layer (e.g. Django Admin) get the same
    typed rejection.
    """


class CannotReplaceAndClearPhotoError(SnackSalesError):
    """Raised when a photo replacement and a photo removal are requested together.

    ``update_product`` takes three mutually exclusive photo signals: keep
    (``photo=None`` + ``clear_photo=False``), replace (``photo=<file>``), and
    remove (``clear_photo=True``). A request carrying both a new file and a
    ``clear_photo=True`` flag is ambiguous, so the service rejects it before
    any write. The edit form forces ``clear_photo`` off whenever a new file is
    uploaded, but the guard stays in the service so no caller (form, Admin, or
    script) can express the contradictory request.
    """

    def __init__(self) -> None:
        """Initialize with a descriptive, user-facing message."""
        super().__init__("No se puede reemplazar y quitar la foto al mismo tiempo.")
