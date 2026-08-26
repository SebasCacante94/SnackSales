"""Core abstract models shared across all domain apps."""

import uuid_utils
from django.db import models


class UUIDModel(models.Model):
    """Abstract base model with UUIDv7 primary key.

    All business entities inherit from this to get a sortable,
    globally unique identifier per FR-026.
    """

    id = models.UUIDField(
        primary_key=True,
        default=uuid_utils.uuid7,
        editable=False,
    )

    class Meta:
        """Abstract base model configuration."""

        abstract = True
