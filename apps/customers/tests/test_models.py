"""Tests for the customers domain models."""

from apps.customers.models import Client


class TestClientModel:
    """Tests for the Client model."""

    def test_str_should_return_client_name(self) -> None:
        """Client.__str__ should return the client name."""
        client = Client(name="Tienda Don Pepe")
        assert str(client) == "Tienda Don Pepe"
