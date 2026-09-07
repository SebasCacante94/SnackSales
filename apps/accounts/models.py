"""Custom User model for SnackSales.

Extends AbstractUser with UUIDv7 primary key and uses email as the
login identifier. first_name and last_name are required fields
because they appear on vendor receipts (FR-019).
"""

from typing import ClassVar

from django.contrib.auth.models import AbstractUser
from django.db import models

from apps.accounts.managers import UserManager
from core.models import UUIDModel


class User(UUIDModel, AbstractUser):
    """Custom user model with email login and UUIDv7 PK.

    Attributes:
        email: Used as the login identifier (USERNAME_FIELD).
        first_name: Required for all users (displayed on receipts).
        last_name: Required for all users (displayed on receipts).
    """

    email = models.EmailField(
        "correo electrónico",
        unique=True,
        error_messages={
            "unique": "Ya existe un usuario con este correo electrónico.",
        },
    )

    # Redefine the fields solely to ensure that `blank=False` is explicitly set
    first_name = models.CharField("nombre", max_length=150, blank=False)
    last_name = models.CharField("apellido", max_length=150, blank=False)

    USERNAME_FIELD = "email"
    REQUIRED_FIELDS: ClassVar[list[str]] = ["first_name", "last_name"]

    objects: ClassVar[UserManager] = UserManager()

    class Meta:
        """Metadata for the User model."""

        verbose_name = "usuario"
        verbose_name_plural = "usuarios"
        constraints = [
            # Ensures at the PostgreSQL level that no empty strings
            models.CheckConstraint(
                condition=~models.Q(first_name__exact="")
                & ~models.Q(last_name__exact=""),
                name="user_first_and_last_name_not_empty",
            ),
        ]


class UserPermissionOverride(UUIDModel):
    """Explicit revoke override for a permission a User would otherwise hold.

    Django's built-in permission storage only models positive grants
    (Group memberships and ``user.user_permissions``); the effective vector
    is a plain union. This row models the complementary, explicitly negative
    override that revokes a permission the target would otherwise inherit
    from one of their Groups (BR-010). Presence of a row means ``revoke``
    and always wins on read: effective = (group OR direct) AND NOT revoked.

    Attributes:
        user: The User whose effective permission is overridden.
        permission: The catalog Permission being revoked (FK to
            ``auth.Permission``, not a new permission entity - per spec-mvp,
            Django's native Permission model is the storage).
        created_at: When the override was recorded.
    """

    user = models.ForeignKey(
        "accounts.User",
        on_delete=models.CASCADE,
        related_name="permission_overrides",
        verbose_name="usuario",
    )
    permission = models.ForeignKey(
        "auth.Permission",
        on_delete=models.CASCADE,
        related_name="user_overrides",
        verbose_name="permiso",
    )
    created_at = models.DateTimeField(
        "fecha de creación",
        auto_now_add=True,
    )

    class Meta:
        """Metadata for the override model."""

        verbose_name = "anulación de permiso"
        verbose_name_plural = "anulaciones de permiso"
        constraints = [
            models.UniqueConstraint(
                fields=["user", "permission"],
                name="unique_user_permission_override",
            ),
        ]

    def __str__(self) -> str:
        """Describe the override in user-facing terms."""
        return f"{self.user} - revoca {self.permission.codename}"
