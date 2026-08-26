"""Domain exceptions for the pricing domain."""

from core.exceptions import SnackSalesError


class UnresolvablePriceError(SnackSalesError):
    """Raised when a product has no price for a given client.

    Covers both cases: the client's price list has no entry for the
    product AND the default price list also has no entry.
    """

    def __init__(self, product_name: str, client_name: str) -> None:
        """Initialize with product and client names for error context."""
        self.product_name = product_name
        self.client_name = client_name
        super().__init__(
            f"No price found for product '{product_name}' for client '{client_name}'."
        )


class DuplicateDefaultPriceListError(SnackSalesError):
    """Raised when a PriceList is set as default but another already exists."""

    def __init__(self) -> None:
        """Initialize with a descriptive error message."""
        super().__init__(
            "Ya existe una lista de precios predeterminada. Solo puede haber una."
        )
