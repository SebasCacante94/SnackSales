"""Factories for the accounts app."""

import factory
from factory.django import DjangoModelFactory

from apps.accounts.models import User


class UserFactory(DjangoModelFactory):
    """Factory for creating User instances."""

    class Meta:
        model = User

    email = factory.Sequence(lambda n: f"user{n}@example.com")
    username = factory.SelfAttribute("email")
    first_name = factory.Sequence(lambda n: f"First{n}")
    last_name = factory.Sequence(lambda n: f"Last{n}")
    password = factory.PostGenerationMethodCall("set_password", "password123")
    is_active = True
    is_staff = False
    is_superuser = False

    @factory.post_generation
    def groups(self, create, extracted, **kwargs):
        if not create:
            return
        if extracted:
            for group in extracted:
                self.groups.add(group)

    @factory.post_generation
    def user_permissions(self, create, extracted, **kwargs):
        if not create:
            return
        if extracted:
            for perm in extracted:
                self.user_permissions.add(perm)


class VendorFactory(UserFactory):
    """Factory for creating a Vendor user (Usuario general group)."""

    email = factory.Sequence(lambda n: f"vendor{n}@example.com")
    first_name = factory.Sequence(lambda n: f"Vendor{n}")
    last_name = factory.Sequence(lambda n: f"User{n}")


class AdminFactory(UserFactory):
    """Factory for creating an Administrator user."""

    email = factory.Sequence(lambda n: f"admin{n}@example.com")
    first_name = factory.Sequence(lambda n: f"Admin{n}")
    last_name = factory.Sequence(lambda n: f"User{n}")
    is_staff = True
    is_superuser = True
