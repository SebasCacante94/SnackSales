"""Domain exceptions for the pricing domain."""

from core.exceptions import SnackSalesError


class UnresolvablePriceError(SnackSalesError):
    """Raised when a product has no price for a given client.

    Covers both cases: the client's price list has no entry for the
    product AND the default price list also has no entry (BR-006 / FR-015).
    The vendor-facing message is in Spanish, consistent with every other
    pricing exception.
    """

    def __init__(self, product_name: str, client_name: str) -> None:
        """Initialize with product and client names for error context."""
        self.product_name = product_name
        self.client_name = client_name
        super().__init__(
            f"No se encontró un precio para el producto '{product_name}' "
            f"para el cliente '{client_name}'."
        )


class DuplicateDefaultPriceListError(SnackSalesError):
    """Raised when a second default PriceList would be produced.

    Once the system is initialized a default always exists: the bootstrap
    migration creates it, and the *only* way to change WHICH list is
    default is ``set_default_pricelist``, which atomically un-sets the
    previous one. ``create_pricelist`` never creates or promotes a default,
    so this exception surfaces only when the "exactly one default"
    invariant (FR-014) is about to be violated - a concurrent
    ``set_default_pricelist`` that trips the partial unique index. It
    guarantees the invariant at "at most one" regardless of code path.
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


class PriceListMaxActiveError(SnackSalesError):
    """Raised when creating or reactivating a PriceList would exceed the quota.

    The business owns a hard ceiling: at most ``MAX_ACTIVE_PRICELISTS``
    lists may be active at once, and the default list counts toward that
    quota. Rejected operations callers have no way to free a slot (only
    deactivation does), so the message reports the current active count to
    explain the rejection.
    """

    def __init__(self, active_count: int, limit: int) -> None:
        """Initialize with the current and maximum active counts for context."""
        self.active_count = active_count
        self.limit = limit
        super().__init__(
            f"No se pueden tener más de {limit} listas de precios activas. "
            f"Actualmente hay {active_count}. Desactiva una lista antes de continuar."
        )


class CannotDeactivateDefaultPriceListError(SnackSalesError):
    """Raised when deactivating the default PriceList is attempted.

    The default list is the fallback used whenever a Client's assigned list
    lacks a Product price (FR-014/FR-015). Deactivating it would leave the
    system without its price-resolution backstop, so it is intouchable:
    it can only stop being default by being replaced through
    ``set_default_pricelist``, never by direct deactivation.
    """

    def __init__(self) -> None:
        """Initialize with a descriptive, user-facing message."""
        super().__init__("La lista de precios predeterminada no puede desactivarse.")


class PriceListAssignedToClientsError(SnackSalesError):
    """Raised when deactivating a PriceList that still has Clients assigned.

    A list with assigned Clients must keep existing to preserve the Clients'
    commercial conditions: reassigning Clients silently would silently change
    their prices and provoke billing errors or claims. Operators must
    reassign affected Clients explicitly first; the system never re-assigns
    them automatically.
    """

    def __init__(self, price_list_name: str, client_count: int) -> None:
        """Initialize with the list name and affected client count for context."""
        self.price_list_name = price_list_name
        self.client_count = client_count
        noun = "clientes" if client_count != 1 else "cliente"
        super().__init__(
            f"No se puede desactivar la lista '{price_list_name}' porque está "
            f"asignada a {client_count} {noun}. Reasigna a los clientes antes "
            "de continuar."
        )


class CannotPromoteInactivePriceListError(SnackSalesError):
    """Raised when an inactive PriceList is promoted to default.

    The default list must always be active: promoting an inactive list would
    make the fallback unavailable for price resolution (FR-015). Reactivation
    is the only path back; promotion must never implicitly reactivate a list,
    because that could bypass the active quota.
    """

    def __init__(self) -> None:
        """Initialize with a descriptive, user-facing message."""
        super().__init__(
            "No se puede marcar como predeterminada una lista de precios "
            "desactivada. Actívala antes de continuar."
        )
