"""Tests for the split liveness and database-readiness endpoints.

The two probes answer different questions and must not be collapsed:

* ``/health/`` is the Docker healthcheck target and never touches the database,
  so a transient PostgreSQL outage cannot restart the application container.
* ``/health/db/`` reports PostgreSQL reachability and answers ``503`` when the
  database is unavailable.

Both are anonymous infrastructure surfaces, are not cached, and expose only a
status word.
"""

from __future__ import annotations

from typing import Any
from unittest import mock

import pytest
from django.db import DatabaseError
from django.test import Client
from django.urls import reverse

pytestmark = [pytest.mark.integration, pytest.mark.django_db]


class TestLivenessEndpoint:
    """``/health/`` answers from the process alone."""

    def test_get_should_answer_ok_without_a_query(
        self, client: Client, django_assert_num_queries: Any
    ) -> None:
        with django_assert_num_queries(0):
            response = client.get(reverse("health"))

        assert response.status_code == 200
        assert response.json() == {"status": "ok"}
        assert response["Cache-Control"] == "no-store"

    def test_post_should_be_rejected(self, client: Client) -> None:
        assert client.post(reverse("health")).status_code == 405

    def test_post_with_csrf_enforcement_should_still_answer_405(self) -> None:
        strict = Client(enforce_csrf_checks=True)
        assert strict.post(reverse("health")).status_code == 405


class TestDatabaseReadinessEndpoint:
    """``/health/db/`` probes PostgreSQL and reports its state."""

    def test_get_when_database_is_up_should_answer_ok(self, client: Client) -> None:
        response = client.get(reverse("health_db"))

        assert response.status_code == 200
        assert response.json() == {"status": "ok", "database": "ok"}
        assert response["Cache-Control"] == "no-store"

    def test_get_when_database_is_down_should_answer_503(self, client: Client) -> None:
        failing = mock.MagicMock()
        failing.cursor.side_effect = DatabaseError("unavailable")

        with mock.patch("config.health.connection", failing):
            response = client.get(reverse("health_db"))

        assert response.status_code == 503
        assert response.json() == {
            "status": "unavailable",
            "database": "unavailable",
        }
        assert response["Cache-Control"] == "no-store"

    def test_post_should_be_rejected(self, client: Client) -> None:
        assert client.post(reverse("health_db")).status_code == 405

    def test_post_with_csrf_enforcement_should_still_answer_405(self) -> None:
        strict = Client(enforce_csrf_checks=True)
        assert strict.post(reverse("health_db")).status_code == 405
