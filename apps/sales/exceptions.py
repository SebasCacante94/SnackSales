"""Domain exceptions for the sales domain."""

from apps.sales.models import MAX_ITEM_QUANTITY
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


class CannotModifyCancelledSaleError(SnackSalesError):
    """Raised when a sale that is already cancelled is modified.

    A cancelled Sale is read-only everywhere a Vendor sees it (ticket 09):
    no modification action should be reachable once cancelled. The service
    is the final guard - it rejects the write even if a stale screen somehow
    submits it. The message is user-facing so it is written in Spanish.
    """

    def __init__(self) -> None:
        """Initialize with a descriptive, user-facing message."""
        super().__init__(
            "Una venta cancelada es de solo lectura y no puede modificarse."
        )


class QuantityAboveMaximumError(SnackSalesError):
    """Raised when a line item quantity exceeds the per-line maximum.

    A single line is capped at ``MAX_ITEM_QUANTITY`` units. Unlike the floor
    of 1, which is a data-integrity invariant backed by a database
    ``CheckConstraint``, the ceiling is a business rule and is owned by the
    service alone. The message is user-facing so it is written in Spanish.
    """

    def __init__(self, quantity: int) -> None:
        """Initialize with the offending quantity and the allowed maximum."""
        self.quantity = quantity
        self.maximum = MAX_ITEM_QUANTITY
        super().__init__(
            f"La cantidad de un producto en la venta no puede superar "
            f"{MAX_ITEM_QUANTITY} unidades. Se recibió: {quantity}."
        )


class SaleVersionConflictError(SnackSalesError):
    """Raised when a modification is submitted against a stale version.

    ``modify_sale`` receives the ``Sale.version`` the editing screen read. If
    the stored version has moved on, someone else already changed the sale
    and this submission is based on data that no longer exists. The write is
    rejected rather than merged, because a silent overwrite would destroy
    their change. This is a different problem from the ``SELECT ... FOR
    UPDATE`` row lock: the lock serializes concurrent writers, the version
    detects a stale screen.
    """

    def __init__(self, expected: int, current: int) -> None:
        """Initialize with the submitted and the stored version."""
        self.expected = expected
        self.current = current
        super().__init__(
            "Esta venta fue modificada por otra persona; recarga para ver los "
            "cambios antes de volver a editarla."
        )


class SaleOperationNotPermittedError(SnackSalesError):
    """Raised when an actor lacks the catalog permission for a sale write.

    Views already gate each screen on the permission catalog
    (``require_catalog_permission``), but the service is the authority: a
    caller reaching ``modify_sale`` or ``cancel_sale`` without the catalog
    codename is denied at the call, not merely because the UI happened to
    omit the button (AGENTS.md, Section 10/15). The message is user-facing so
    it is written in Spanish.
    """

    def __init__(self, codename: str) -> None:
        """Initialize with the catalog codename the actor is missing."""
        self.codename = codename
        super().__init__("No tiene permiso para realizar esta operación.")


class InvalidCancellationReasonError(SnackSalesError):
    """Raised when a cancellation reason is missing or inconsistent.

    A cancellation that cannot be explained is not auditable, so a reason
    from the closed vocabulary is mandatory, and ``otro`` additionally
    requires a note explaining it. ``cancel_sale`` is the final authority for
    this rule regardless of what the form validated. The message is
    user-facing so it is written in Spanish.
    """

    def __init__(self) -> None:
        """Initialize with a descriptive, user-facing message."""
        super().__init__(
            "Debe indicar un motivo de anulación y, si es «otro», una nota "
            "que lo explique."
        )


class InactiveProductForSaleError(SnackSalesError):
    """Raised when a sale modification adds a deactivated product.

    Only currently active Products may be newly added to a Sale (ticket 09);
    a deactivated Product that is already in the Sale remains as historical
    content but cannot be re-added. The service rejects the new line before
    any write. The message is user-facing so it is written in Spanish.
    """

    def __init__(self, product_name: str) -> None:
        """Initialize with the product name for error context."""
        self.product_name = product_name
        super().__init__(
            f"El producto '{product_name}' está inactivo y no puede agregarse "
            "a la venta."
        )


class ProductAlreadyInSaleError(SnackSalesError):
    """Raised when a sale modification adds a product already on the sale.

    A Product may appear at most once per Sale (unique ``(sale, product)``
    constraint). The modify flow builds additions client-side, so a crafted
    request could submit a product already present; the service surfaces the
    conflict as a domain error instead of letting the database raise
    ``IntegrityError``. The message is user-facing so it is written in
    Spanish.
    """

    def __init__(self, product_name: str) -> None:
        """Initialize with the product name for error context."""
        self.product_name = product_name
        super().__init__(
            f"El producto '{product_name}' ya está en la venta y no puede "
            "agregarse dos veces."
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
