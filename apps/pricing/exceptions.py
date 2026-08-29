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
    """Raised when a PriceList is created as default but another already exists.

    Creation is the strict path: a second default must never silently
    appear, and the invariant "at most one default list" (FR-014) must hold
    at every point in time. Promoting an existing list to default goes
    through ``set_default_pricelist``, which intentionally un-sets the
    previous default counterpart rather than raising.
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
    """

    def __init__(self, product_name: str, price_list_name: str) -> None:
        """Initialize with product and list names for error context."""
        super().__init__(
            f"El producto '{product_name}' ya tiene un precio en la lista "
            f"'{price_list_name}'. Cada producto solo puede aparecer una vez por lista."
        )
