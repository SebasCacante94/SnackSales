"""Domain exception hierarchy for SnackSales.

All business-logic errors should inherit from SnackSalesException
so views can catch a single base type or specific subtypes.
"""


class SnackSalesException(Exception):  # noqa: N818
    """Base exception for all SnackSales domain errors."""


class UnresolvablePriceError(SnackSalesException):
    """Raised when a product has no price for a given client.

    This covers both: the client's price list has no entry for the
    product AND the default price list also has no entry.
    """

    def __init__(self, product_name: str, client_name: str) -> None:
        """Initialize with product and client names for error context."""
        self.product_name = product_name
        self.client_name = client_name
        msg = (
            f"No se encontró precio para '{product_name}' "
            f"en la lista del cliente '{client_name}'."
        )
        super().__init__(msg)


class SaleNotOwnedByVendorError(SnackSalesException):
    """Raised when a vendor tries to modify/cancel another vendor's sale."""

    def __init__(self, sale_id: str, vendor_name: str) -> None:
        """Initialize with sale ID and vendor name for error context."""
        self.sale_id = sale_id
        self.vendor_name = vendor_name
        msg = (
            f"El vendedor '{vendor_name}' no puede modificar la venta '{sale_id}' "
            "porque no es el vendedor registrador."
        )
        super().__init__(msg)


class InactiveClientError(SnackSalesException):
    """Raised when an operation targets a deactivated client."""

    def __init__(self, client_name: str) -> None:
        """Initialize with client name for error context."""
        self.client_name = client_name
        msg = (
            f"El cliente '{client_name}' está inactivo "
            "y no puede participar en esta operación."
        )
        super().__init__(msg)
