"""Domain exceptions for the inventory domain."""

from core.exceptions import SnackSalesError


class InventoryPermissionDeniedError(SnackSalesError):
    """Raised when a manual inventory operation lacks its catalog permission.

    Every manual stock write is gated in the service layer - not by hiding
    anything in a presentation that does not exist yet - on the matching
    ``inventory.*`` catalog codename (ADR 0016, BR-033): an actor who is
    not an Administrator holding the permission is refused here, by direct
    service invocation, exactly as a screen-less caller would reach it.
    A ``None`` actor is never authorized: a manual stock change is a
    human act, always attributable.
    """

    def __init__(self, codename: str) -> None:
        """Initialize with the denied catalog codename for error context.

        Args:
            codename: The inventory codename the actor failed to hold.
        """
        self.codename = codename
        super().__init__(
            "No tienes permiso para realizar operaciones manuales de inventario."
        )


class StockControlAlreadyActiveError(SnackSalesError):
    """Raised when activating stock control that is already active.

    Activation is not idempotent by design: it opens a control generation
    with a physical count, so activating an already-controlled Product
    would silently replace a live balance instead of recounting it. A
    recount belongs to the counting operations; reactivation is only
    reachable after an explicit deactivation.
    """

    def __init__(self, product_name: str) -> None:
        """Initialize with the product name for error context.

        Args:
            product_name: Name of the Product whose control is active.
        """
        self.product_name = product_name
        super().__init__(
            f"El producto '{product_name}' ya tiene el control de existencias "
            "activo. Desactívalo primero para abrir una nueva generación."
        )


class InvalidStockCountError(SnackSalesError):
    """Raised when a physical count is not a whole, non-negative number of units.

    A count reflects physical reality in whole units (FR-036): a negative
    count is meaningless and a fractional one would have to be rounded or
    truncated, which must never happen silently. ``bool`` is rejected even
    though it is an ``int`` subclass, matching the sale-quantity rule.
    """

    def __init__(self, count: object) -> None:
        """Initialize with the offending count for error context.

        Args:
            count: The rejected value, rendered into the message.
        """
        super().__init__(
            "El conteo debe ser un número entero de unidades mayor o igual "
            f"a cero. Se recibió: {count}."
        )
