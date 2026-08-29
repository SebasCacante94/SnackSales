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
    """Raised when a second default PriceList would be produced.

    Once the system is initialized a default always exists: the bootstrap
    migration creates it, and the *only* way to change WHICH list is
    default is ``set_default_pricelist``, which atomically un-sets the
    previous one. ``create_pricelist`` never creates or promotes a default
    anymore, so this exception surfaces only when the "exactly one default"
    invariant (FR-014) is about to be violated - e.g. a concurrent
    ``set_default_pricelist`` that trips the partial unique index, or a
    defensive call to ``create_pricelist(is_default=True)`` while a default
    already exists. It guarantees the invariant at "at most one" regardless
    of code path.
    """

    def __init__(self) -> None:
        """Initialize with a descriptive error message."""
        super().__init__(
            "Ya existe una lista de precios predeterminada. Solo puede haber una."
        )


class PriceListNameRequiredError(SnackSalesError):
    """Raised when a PriceList is created without a non-blank name.

    The domain requires every PriceList to have a name so administrators
    can identify it when assigning lists to Clients and when resolving
    prices. After stripping surrounding whitespace, a name made only of
    spaces is indistinguishable from an empty one, so the service rejects
    it rather than persisting a blank display name.
    """

    def __init__(self) -> None:
        """Initialize with a descriptive, user-facing message."""
        super().__init__("El nombre de la lista de precios es obligatorio.")


class DuplicatePriceListItemError(SnackSalesError):
    """Raised when a Product is added twice to the same PriceList.

    The domain allows a Product to appear at most once per list
    (CONTEXT.md - PriceListItem), so price resolution is unambiguous. The
    database enforces this via the unique ``(price_list, product)``
    constraint; this service-level exception gives the Presentation layer
    a friendly, actionable error instead of an unhandled IntegrityError.
    Also raised when the database constraint trips during a concurrent
    insert that slipped past the service pre-check.
    """

    def __init__(self, product_name: str, price_list_name: str) -> None:
        """Initialize with product and list names for error context."""
        super().__init__(
            f"El producto '{product_name}' ya tiene un precio en la lista "
            f"'{price_list_name}'. Cada producto solo puede aparecer una vez por lista."
        )


class PriceBelowMinimumError(SnackSalesError):
    """Raised when a PriceListItem price is below the domain minimum.

    The business rule (Colombian context) states a product price must be
    at least 50 Colombian pesos; a lower or zero value has no economic
    meaning and would corrupt reports/totals. Prices are whole pesos, so
    the minimum is the integer 50. Not specified in the PRD - it is a
    project design decision enforced both in the service and by a DB
    ``CheckConstraint``.
    """

    def __init__(self, price: object, minimum: object) -> None:
        """Initialize with the offending and minimum values for context."""
        super().__init__(
            f"El precio debe ser de al menos {minimum} pesos (COP) enteros. "
            f"Se recibió: {price}."
        )


class NonIntegerPriceError(SnackSalesError):
    """Raised when a PriceListItem price is not a whole number of pesos.

    The COP domain expresses prices only in integer pesos (never fractions),
    so a fractional value such as ``"50.50"`` has no meaning and must be
    rejected rather than silently rounded or truncated. The rejection
    happens up front at the service layer (``normalize_price``) and in the
    admin inline form, and the model column is an integer, so a fractional
    value can never be persisted.
    """

    def __init__(self, price: object) -> None:
        """Initialize with the offending value for context."""
        super().__init__(
            f"El precio debe ser un número entero de pesos (COP). Se recibió: {price}."
        )
