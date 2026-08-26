import pytest
import uuid_utils
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError

User = get_user_model()


class TestUserModel:
    """Tests for the custom User model (no DB required)."""

    def test_username_field_should_be_email(self) -> None:
        """USERNAME_FIELD should be 'email'."""
        assert User.USERNAME_FIELD == "email"

    def test_required_fields_should_include_first_and_last_name(self) -> None:
        """REQUIRED_FIELDS should include first_name and last_name."""
        assert "first_name" in User.REQUIRED_FIELDS
        assert "last_name" in User.REQUIRED_FIELDS

    def test_full_clean_when_names_are_empty_should_raise_validation_error(
        self,
    ) -> None:
        """A user without first_name or last_name should fail validation."""
        user = User(
            email="test@example.com",
            first_name="",
            last_name="",
        )

        with pytest.raises(ValidationError):
            user.full_clean(
                validate_unique=False,
                validate_constraints=False,
            )

    def test_full_clean_when_names_are_present_should_not_raise(self) -> None:
        """A user with both names should pass model validation."""
        user = User(
            email="test@example.com",
            first_name="Carlos",
            last_name="Pérez",
            username="test@example.com",
            password="testpass123",
        )

        user.clean()

    def test_user_should_have_uuid_primary_key(self) -> None:
        """User primary key should be a UUID."""
        user = User(
            email="test@example.com",
            first_name="Carlos",
            last_name="Pérez",
        )

        assert isinstance(user.pk, uuid_utils.UUID)

    @pytest.mark.django_db
    def test_create_user_when_valid_data_should_succeed(self) -> None:
        """Creating a user with valid data should succeed."""
        user = User.objects.create_user(
            email="vendor@example.com",
            username="vendor@example.com",
            password="testpass123",
            first_name="Carlos",
            last_name="Pérez",
        )

        assert user.email == "vendor@example.com"
        assert user.first_name == "Carlos"
        assert user.last_name == "Pérez"
        assert isinstance(user.pk, uuid_utils.UUID)
