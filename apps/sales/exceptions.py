"""Domain exceptions for the sales domain."""

from core.exceptions import SnackSalesException


class SaleNotOwnedByVendorError(SnackSalesException):
    """Raised when a vendor tries to modify/cancel another vendor's sale."""

    def __init__(self, sale_id: str, vendor_name: str) -> None:
        """Initialize with sale ID and vendor name for error context."""
        self.sale_id = sale_id
        self.vendor_name = vendor_name
        super().__init__(
            f"Vendor '{vendor_name}' cannot modify sale '{sale_id}': "
            "not the registering vendor."
        )


class InactiveClientError(SnackSalesException):
    """Raised when an operation targets a deactivated client."""

    def __init__(self, client_name: str) -> None:
        """Initialize with client name for error context."""
        self.client_name = client_name
        super().__init__(
            f"Client '{client_name}' is inactive and cannot participate "
            "in this operation."
        )
