"""Custom User model for SnackSales.

Extends AbstractUser with UUIDv7 primary key and uses email as the
login identifier. first_name and last_name are required fields
because they appear on vendor receipts (FR-019).
"""

from typing import ClassVar

import uuid_utils
from django.contrib.auth.models import AbstractUser
from django.core.exceptions import ValidationError
from django.db import models

from core.models import UUIDModel


class User(UUIDModel, AbstractUser):
    """Custom user model with email login and UUIDv7 PK.

    Attributes:
        email: Used as the login identifier (USERNAME_FIELD).
        first_name: Required for all users (displayed on receipts).
        last_name: Required for all users (displayed on receipts).
    """

    id = models.UUIDField(
        primary_key=True,
        default=uuid_utils.uuid7,
        editable=False,
    )
    email = models.EmailField(
        "correo electrónico",
        unique=True,
        error_messages={
            "unique": "Ya existe un usuario con este correo electrónico.",
        },
    )

    USERNAME_FIELD = "email"
    REQUIRED_FIELDS: ClassVar[list[str]] = ["first_name", "last_name"]

    class Meta:
        """Metadata for the User model."""

        verbose_name = "usuario"
        verbose_name_plural = "usuarios"

    def clean(self) -> None:
        """Validate that first_name and last_name are provided."""
        super().clean()
        if not self.first_name:
            raise ValidationError(
                {"first_name": "El nombre es obligatorio para todos los usuarios."}
            )
        if not self.last_name:
            raise ValidationError(
                {"last_name": "El apellido es obligatorio para todos los usuarios."}
            )
