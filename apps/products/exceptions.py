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
