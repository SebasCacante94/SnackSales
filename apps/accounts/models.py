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
