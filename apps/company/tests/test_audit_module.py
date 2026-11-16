"""End-to-end read of a real logo history through Auditoría (ticket 08).

The audit presentation suite seeds the stored rows in isolation. This module
performs the real writes through the company services and then reads the
"Empresa" module of the Auditoría screen as the Administrator who made them, so
the stored field values and their safe rendering cannot drift apart. It lives
under the company suite because the write path needs that app's temporary media
root, service helpers and fixture role; the query/presentation contract lives
in ``apps/audit/tests/test_company_module.py``.
"""

from __future__ import annotations

import pytest
from django.urls import reverse

from apps.accounts.models import User
from apps.company.services import (
    change_company_logo_shape,
    remove_company_logo,
    set_company_logo,
)
from apps.company.tests.images import logo_upload
from apps.company.tests.support import administrator
from tests.markup import anchor_with_attribute, page_body
from tests.sessions import signed_in_as

pytestmark = pytest.mark.django_db


def _audit_body(actor: User) -> str:
    """Return the "Empresa" module of Auditoría for ``actor``."""
    response = signed_in_as(actor).get(
        reverse("audit:list"),
        {"module": "company"},
    )
    return page_body(response.content.decode())


def test_when_real_logo_history_is_queried_should_render_safe_rows() -> None:
    actor = administrator()
    set_company_logo(actor=actor, image=logo_upload(), shape="rounded")
    change_company_logo_shape(actor=actor, shape="circle", expected_version=1)
    remove_company_logo(actor=actor)

    body = _audit_body(actor)
    anchor = anchor_with_attribute(body, f'href="{reverse("company:identity")}"')

    # One row per changed field: upload writes logo + shape, the shape-only
    # change writes shape, and removal writes logo (the shape was already
    # circular). Each change text renders twice per row: the preview and the
    # expandable full text.
    assert body.count("Identidad de la empresa") == 4
    assert body.count("Logo actualizado") == 2
    assert body.count("Logo eliminado") == 2
    assert "Circular → Redondeada" in body
    assert "Redondeada → Circular" in body
    # The author is the Administrator's rendered account, exactly as every
    # other audit row shows it.
    assert actor.email in body
    # The stored version token and any file name stay out of the screen.
    assert "v1" not in body
    assert ".png" not in body
    # The Empresa page owns a local <head> bundle, so its link is a full
    # navigation rather than a boosted #main-content swap.
    assert 'hx-boost="false"' in anchor


def test_when_shape_is_unchanged_should_not_add_a_row() -> None:
    actor = administrator()
    set_company_logo(actor=actor, image=logo_upload(), shape="rounded")
    before = _audit_body(actor)

    result = change_company_logo_shape(
        actor=actor,
        shape="rounded",
        expected_version=1,
    )

    assert result.changed is False
    after = _audit_body(actor)
    assert before.count("Identidad de la empresa") == 2
    assert after.count("Identidad de la empresa") == before.count(
        "Identidad de la empresa"
    )
