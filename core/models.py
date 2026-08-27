"""Core abstract models shared across all domain apps."""

import uuid

import uuid_utils
from django.db import models


def generate_uuid7() -> uuid.UUID:
    """Generate a UUIDv7 and return it as a standard uuid.UUID."""
    return uuid.UUID(bytes=uuid_utils.uuid7().bytes)


class UUIDModel(models.Model):
    """Abstract base model with UUIDv7 primary key.

    All business entities inherit from this to get a sortable,
    globally unique identifier per FR-026.
    """

    id = models.UUIDField(
        primary_key=True,
        default=generate_uuid7,
        editable=False,
    )

    class Meta:
        """Abstract base model configuration."""

        abstract = True
