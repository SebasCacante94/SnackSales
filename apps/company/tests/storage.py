"""Storage backends used by the company identity tests.

The production write path captures whatever name ``storage.save()`` returns
rather than assuming the requested ``master.png``/``display.png``/
``small.png``. A backend that resolves a name collision is the realistic case
that proves this: :class:`SuffixedStorage` writes a suffixed real name and the
public view must still serve the image from the version row.

:class:`FailingVariantStorage` fails deterministically on the second variant,
which is the partial-write case the service must clean up before raising.
"""

from __future__ import annotations

from typing import IO, Any

from django.core.files.storage import FileSystemStorage


class SuffixedStorage(FileSystemStorage):
    """A filesystem backend that returns a suffixed real name on save."""

    def save(
        self,
        name: str | None,
        content: IO[Any],
        max_length: int | None = None,
    ) -> str:
        """Save the content under a suffixed name and return that real name."""
        assert name is not None
        directory, separator, filename = name.rpartition("/")
        stem, dot, extension = filename.rpartition(".")
        real_name = f"{stem}_real{dot}{extension}"
        if separator:
            real_name = f"{directory}/{real_name}"
        return super().save(real_name, content, max_length)


class FailingVariantStorage(FileSystemStorage):
    """A filesystem backend whose ``display.png`` write always fails."""

    def save(
        self,
        name: str | None,
        content: IO[Any],
        max_length: int | None = None,
    ) -> str:
        """Fail on the display variant, write every other requested name."""
        assert name is not None
        if name.endswith("/display.png"):
            raise OSError("the storage backend is unavailable")
        return super().save(name, content, max_length)


class FailingSiteIconStorage(FileSystemStorage):
    """A filesystem backend whose Apple Touch write always fails.

    The five files written before it must be removed too, so a partial attempt
    cannot leave a half-stored version when the failure lands on a derived
    Site icon instead of a core logo variant.
    """

    def save(
        self,
        name: str | None,
        content: IO[Any],
        max_length: int | None = None,
    ) -> str:
        """Fail on the Apple Touch icon, write every other requested name."""
        assert name is not None
        if name.endswith("/apple_touch_icon.png"):
            raise OSError("the storage backend is unavailable")
        return super().save(name, content, max_length)
