"""Domain exceptions for the sales domain."""

from core.exceptions import SnackSalesError


class SaleNotOwnedByVendorError(SnackSalesError):
    """Raised when a vendor tries to modify/cancel another vendor's sale."""

    def __init__(self, sale_id: str, vendor_name: str) -> None:
        """Initialize with sale ID and vendor name for error context."""
        self.sale_id = sale_id
        self.vendor_name = vendor_name
        super().__init__(
            f"Vendor '{vendor_name}' cannot modify sale '{sale_id}': "
            "not the registering vendor."
        )


class InactiveClientError(SnackSalesError):
    """Raised when an operation targets a deactivated client.

    A Client is re-validated as active at sale confirmation time, not only
    at selection time: a Client deactivated between the two moments must
    block the sale with a clear error rather than succeed with stale data
    (spec-mvp user stories 37-38). The message is user-facing so it is
    written in Spanish, consistent with the pricing/customers exceptions.
    """

    def __init__(self, client_name: str) -> None:
        """Initialize with client name for error context."""
        self.client_name = client_name
        super().__init__(
            f"El cliente '{client_name}' está inactivo y no puede participar "
            "en esta operación."
        )


class EmptySaleItemsError(SnackSalesError):
    """Raised when a sale is registered without any line items.

    A Sale without items has no economic meaning: it would produce a total
    of zero and a Receipt for an empty document. Every Sale requires at
    least one Product line, so ``register_sale`` rejects an empty item list
    up front.
    """

    def __init__(self) -> None:
        """Initialize with a descriptive, user-facing message."""
        super().__init__("La venta debe incluir al menos un producto.")


class InvalidQuantityError(SnackSalesError):
    """Raised when a sale item quantity is not a positive whole number.

    A line item's quantity must be a positive integer: zero or negative
    units have no meaning in a sale and fractional units are not sold.
    The database ``CheckConstraint`` backs this invariant, and the service
    surfaces it as a friendly domain error before any write.
    """

    def __init__(self, quantity: object) -> None:
        """Initialize with the offending quantity for error context."""
        self.quantity = quantity
        super().__init__(
            f"La cantidad de un producto en la venta debe ser un entero "
            f"positivo. Se recibió: {quantity}."
        )
