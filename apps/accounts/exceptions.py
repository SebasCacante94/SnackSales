"""Domain exceptions for the accounts application."""

from core.exceptions import SnackSalesError


class UserNameRequiredError(SnackSalesError):
    """Raised when a User is created/updated without a required name field."""

    def __init__(self) -> None:
        """Initialize with a user-facing message."""
        super().__init__("El nombre y apellido del usuario son obligatorios.")


class PrivilegeChangeNotAllowedError(SnackSalesError):
    """Raised when a non-superuser actor tries to change an administrative flag.

    ``is_staff`` and ``is_superuser`` decide who rules the system, so only a
    superuser may change them. The guard lives in ``update_user`` (the real
    boundary) and fires only on a real change: resubmitting the current value
    is a no-op and passes, which is what lets the General-User edit services
    force both flags to ``False`` without tripping it.
    """

    def __init__(self) -> None:
        """Initialize with a user-facing message."""
        super().__init__(
            "Solo un superusuario puede modificar el acceso al panel de "
            "administración o los privilegios de superusuario."
        )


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


class PermissionNotEligibleForGroupError(SnackSalesError):
    """Raised when a codename is not eligible for the User being managed.

    The permission services only manage ``Usuario general`` Users, whose
    legitimate codenames are exactly their group composition
    (``GENERAL_USER_ELIGIBLE_PERMISSIONS``). Granting any other catalog
    codename (e.g. ``customers.create``) would silently escalate the target
    into a second role, so the write is rejected.
    """

    def __init__(self, codename: str) -> None:
        """Initialize with a user-facing message naming the codename."""
        super().__init__(
            f"El permiso '{codename}' no puede asignarse a un usuario general."
        )
