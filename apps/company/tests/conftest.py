"""Shared fixtures for the company identity suites.

Every storage-touching test runs against a temporary media root, never the
repository's ``media/`` directory. Overriding only ``MEDIA_ROOT`` would not be
enough: Django caches the default storage instance, so the fixture also
overrides ``STORAGES`` (which resets the cache through Django's
``setting_changed`` receiver) and keeps the staticfiles alias available for the
shell pages that render ``{% static %}``.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest
from django.test import override_settings

_STATICFILES: dict[str, object] = {
    "BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage",
}


def _storages(backend: str, location: Path) -> dict[str, dict[str, object]]:
    """Return a complete ``STORAGES`` mapping for the given default backend."""
    return {
        "default": {
            "BACKEND": backend,
            "OPTIONS": {"location": str(location)},
        },
        "staticfiles": _STATICFILES,
    }


@pytest.fixture(autouse=True)
def isolated_media(media_root: Path) -> None:
    """Keep every company test away from the repository's ``media/`` root.

    The identity tests render the shell and the logo tests write variants; a
    test that forgot the fixture would otherwise leave files in the working
    tree. Tests that need the path (orphan and partial-write assertions) also
    request ``media_root`` and pytest hands them the same instance.
    """
    del media_root


@pytest.fixture
def media_root(tmp_path: Path) -> Iterator[Path]:
    """Point the default storage at a fresh temporary media root."""
    with override_settings(
        MEDIA_ROOT=str(tmp_path),
        STORAGES=_storages(
            "django.core.files.storage.FileSystemStorage",
            tmp_path,
        ),
    ):
        yield tmp_path


@pytest.fixture
def suffixed_storage(media_root: Path) -> Iterator[Path]:
    """Use a backend that returns a suffixed real name for every save."""
    with override_settings(
        STORAGES=_storages("apps.company.tests.storage.SuffixedStorage", media_root),
    ):
        yield media_root


@pytest.fixture
def failing_storage(media_root: Path) -> Iterator[Path]:
    """Use a backend that fails deterministically on the display variant."""
    with override_settings(
        STORAGES=_storages(
            "apps.company.tests.storage.FailingVariantStorage",
            media_root,
        ),
    ):
        yield media_root


@pytest.fixture
def failing_site_icon_storage(media_root: Path) -> Iterator[Path]:
    """Use a backend that fails on the last derived Site icon file."""
    with override_settings(
        STORAGES=_storages(
            "apps.company.tests.storage.FailingSiteIconStorage",
            media_root,
        ),
    ):
        yield media_root
