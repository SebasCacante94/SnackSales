"""Factories for the accounts app."""

import factory
from django.contrib.auth.models import Group
from factory.django import DjangoModelFactory

from apps.accounts.models import User
from apps.accounts.permissions import ADMINISTRATOR_GROUP_NAME, DEFAULT_GROUP_NAME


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
    """Factory for a Vendor, i.e. a User holding the base ``Usuario general`` group.

    The base group is what a real Vendor is given, and it is what carries the
    catalog codenames the sales services require (``sales.create``,
    ``sales.view``, ``sales.update``, ``sales.cancel``). Joining it here is
    what makes a factory-made Vendor behave like a real one; without it every
    permission-gated service call would be denied and the tests would be
    asserting an authorization failure they never set up.
    """

    email = factory.Sequence(lambda n: f"vendor{n}@example.com")
    first_name = factory.Sequence(lambda n: f"Vendor{n}")
    last_name = factory.Sequence(lambda n: f"User{n}")

    @factory.post_generation
    def _base_group(self, create, extracted, **kwargs):
        del extracted, kwargs
        if not create:
            return
        group, _ = Group.objects.get_or_create(name=DEFAULT_GROUP_NAME)
        self.groups.add(group)


class AdminFactory(UserFactory):
    """Factory for the technical superuser (the Django Admin console).

    The superuser is not a business role (ADR 0014): it reaches only Django
    Admin and is denied every business route. Business screens must be
    exercised with :class:`AdministratorFactory` instead.
    """

    email = factory.Sequence(lambda n: f"admin{n}@example.com")
    first_name = factory.Sequence(lambda n: f"Admin{n}")
    last_name = factory.Sequence(lambda n: f"User{n}")
    is_staff = True
    is_superuser = True


class AdministratorFactory(UserFactory):
    """Factory for the business Administrator, a member of ``Administrador``.

    Unlike the technical superuser, this is the non-superuser account that
    works in the Application Shell and holds the ``Administrador`` catalog
    baseline. Joining the group here is what makes a factory-made
    Administrator behave like a real one; without it every catalog-gated
    screen and service would deny it.
    """

    email = factory.Sequence(lambda n: f"administrator{n}@example.com")
    first_name = factory.Sequence(lambda n: f"Administrator{n}")
    last_name = factory.Sequence(lambda n: f"User{n}")

    @factory.post_generation
    def _administrator_group(self, create, extracted, **kwargs):
        del extracted, kwargs
        if not create:
            return
        group, _ = Group.objects.get_or_create(name=ADMINISTRATOR_GROUP_NAME)
        self.groups.add(group)
