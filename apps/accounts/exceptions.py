"""Domain exceptions for the accounts application."""

from core.exceptions import SnackSalesError


class UserNameRequiredError(SnackSalesError):
    """Raised when a User is created/updated without a required name field."""

    def __init__(self) -> None:
        """Initialize with a user-facing message."""
        super().__init__("El nombre y apellido del usuario son obligatorios.")


class PermissionNotInCatalogError(SnackSalesError):
    """Raised when a permission codename is not part of the declarative catalog.

    The catalog (``apps.accounts.permissions.PERMISSION_CATALOG``) is the
    closed set of codenames the system can grant or revoke; anything else
    is a programming error and is rejected rather than silently ignored.
    """

    def __init__(self, codename: str | None = None) -> None:
        """Initialize with a user-facing message.

        Args:
            codename: The offending codename, when known, included in the
                message for traceability.
        """
        if codename:
            super().__init__(f"El permiso '{codename}' no pertenece al catálogo.")
        else:
            super().__init__("El permiso solicitado no pertenece al catálogo.")


class PermissionManagementNotAllowedError(SnackSalesError):
    """Raised when a User without the catalog permission tries to manage permissions.

    Managing another user's permissions is itself gated on holding
    ``users.permissions``; the check lives in the service layer so it holds
    even if the UI is bypassed.
    """

    def __init__(self) -> None:
        """Initialize with a user-facing message."""
        super().__init__("No tiene permiso para gestionar permisos de usuarios.")


class CannotRevokeOwnAdminPermissionError(SnackSalesError):
    """Raised when an Administrator would strip their own permission-management power.

    A non-superuser Administrator must never be able to remove their own
    effective ``users.permissions`` capability, or the account would have no
    path back to management without another Administrator's help.
    """

    def __init__(self) -> None:
        """Initialize with a user-facing message."""
        super().__init__(
            "No puede quitarse a sí mismo la gestión de permisos. "
            "Solo otro administrador puede modificar sus permisos."
        )
