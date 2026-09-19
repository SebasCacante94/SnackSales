"""Domain exceptions for the customers domain."""

from core.exceptions import SnackSalesError

NIT_INVALID_MESSAGE = (
    "El NIT ingresado no es válido. Verifica el dígito de verificación."
)
PHONE_INVALID_MESSAGE = "El teléfono ingresado no es un número colombiano válido."


class InvalidNitError(SnackSalesError):
    """Raised when a provided NIT fails the Colombian verification-digit check.

    The NIT is optional (BR-017), but when provided its verification digit
    must match the official modulo-11 algorithm. The message is defined once
    here and reused by the validators, forms, and this exception, so every
    surface renders the same wording.
    """

    def __init__(self) -> None:
        """Initialize with the canonical, user-facing message."""
        super().__init__(NIT_INVALID_MESSAGE)


class InvalidPhoneError(SnackSalesError):
    """Raised when a provided phone number is not a valid Colombian number.

    The phone is optional (BR-017), but when provided it must be a valid
    Colombian number (any valid number from another country is rejected).
    The message is defined once here and reused by the validators, forms,
    and this exception, so every surface renders the same wording.
    """

    def __init__(self) -> None:
        """Initialize with the canonical, user-facing message."""
        super().__init__(PHONE_INVALID_MESSAGE)


class ClientNameRequiredError(SnackSalesError):
    """Raised when a Client is created without a non-blank name.

    The domain requires every Client to have a name (used on the Receipt
    and in the client list). After stripping surrounding whitespace, a
    name made only of spaces is indistinguishable from an empty one, so the
    service rejects it rather than persisting a blank display name.
    """

    def __init__(self) -> None:
        """Initialize with a descriptive, user-facing message."""
        super().__init__("El nombre del cliente es obligatorio.")


class InactiveClientError(SnackSalesError):
    """Raised when an operation requires an active Client but the Client is inactive."""

    def __init__(self, client_name: str) -> None:
        """Initialize with the client name for context."""
        super().__init__(
            f"El cliente '{client_name}' está inactivo y no puede "
            "usarse en esta operación."
        )


class ClientHasSalesError(SnackSalesError):
    """Raised when trying to delete (hard delete) a Client that has sales.

    Hard deletion of Clients with sales is never allowed - Clients are
    soft-deactivated instead. This exception exists as a safety net for
    any code path that might attempt a hard delete.
    """

    def __init__(self, client_name: str) -> None:
        """Initialize with the client name for context."""
        super().__init__(
            f"No se puede eliminar el cliente '{client_name}' porque "
            "tiene ventas registradas. "
            "Use la desactivación en su lugar."
        )


class DefaultPriceListNotFoundError(SnackSalesError):
    """Raised when the default PriceList cannot be found.

    A Client must always have a PriceList assigned. When none is specified
    during creation, the system attempts to auto-assign the default list.
    If no default exists (e.g. the bootstrap migration has not run), this
    exception is raised to prevent creating a Client without a price list.
    """

    def __init__(self) -> None:
        """Initialize with a descriptive, user-facing message."""
        super().__init__(
            "No se encontró una lista de precios predeterminada. "
            "Cree una lista predeterminada antes de agregar clientes."
        )


class InactivePriceListError(SnackSalesError):
    """Raised when attempting to assign an inactive PriceList to a Client."""

    def __init__(self, price_list_name: str) -> None:
        """Initialize with the price list name for context."""
        super().__init__(
            f"La lista de precios '{price_list_name}' está inactiva y no "
            "puede asignarse a un cliente."
        )
