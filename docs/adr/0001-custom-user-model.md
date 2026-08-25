# 0001 — Custom User Model from Day One

Use a custom User model extending `AbstractUser` from the start, with `email` as `USERNAME_FIELD`.

Django makes it extremely painful to swap the User model after project setup — it requires data migrations, changes to every foreign key pointing to `auth.User`, and breaks admin, permissions, and third-party packages. Deferring this decision creates technical debt that compounds with every model that references User.

Considered options: extending `AbstractUser` vs using Django's default `auth.User` with a profile. The profile approach fragments user data across two tables and forces joins for basic operations like checking if a user is active or resolving their permissions.

Consequences: every `ForeignKey(User)` in the project references our custom model. The `AUTH_USER_MODEL` setting is set once and cannot change after first migration.
