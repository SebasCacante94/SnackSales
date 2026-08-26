"""Tests for the accounts User model."""

import pytest
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError

User = get_user_model()


class TestUserModel:
    """Tests for the custom User model (no DB required)."""

    def test_username_field_is_email(self) -> None:
        """USERNAME_FIELD should be 'email'."""
        assert User.USERNAME_FIELD == "email"

    def test_required_fields_include_first_and_last_name(self) -> None:
        """REQUIRED_FIELDS should include first_name and last_name."""
        assert "first_name" in User.REQUIRED_FIELDS
        assert "last_name" in User.REQUIRED_FIELDS

    def test_user_clean_without_names_fails_validation(self) -> None:
        """A user without first_name or last_name should fail clean()."""
        user = User(
            email="test@example.com",
            first_name="",
            last_name="",
        )
        with pytest.raises(ValidationError):
            user.full_clean(validate_unique=False, validate_constraints=False)

    def test_user_clean_with_names_passes_validation(self) -> None:
        """A user with both names should pass clean()."""
        user = User(
            email="test@example.com",
            first_name="Carlos",
            last_name="Pérez",
        )
        # clean() should not raise for our custom validation
        user.clean()

    @pytest.mark.django_db
    def test_create_user_with_database(self) -> None:
        """Creating a user with valid data should succeed (requires DB)."""
        user = User.objects.create_user(
            email="vendor@example.com",
            password="testpass123",
            first_name="Carlos",
            last_name="Pérez",
        )
        assert user.email == "vendor@example.com"
        assert user.first_name == "Carlos"
        assert user.last_name == "Pérez"
        assert str(user.id) != ""
