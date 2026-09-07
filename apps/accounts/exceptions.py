"""Domain exceptions for the accounts application."""

from core.exceptions import SnackSalesError


class UserNameRequiredError(SnackSalesError):
    """Raised when a User is created/updated without a required name field."""

    def __init__(self) -> None:
        """Initialize with a user-facing message."""
        super().__init__("El nombre y apellido del usuario son obligatorios.")
