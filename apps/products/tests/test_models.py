"""Tests for the products domain models."""

from apps.products.models import Product


class TestProductModel:
    """Tests for the Product model."""

    def test_str_should_return_product_name(self) -> None:
        """Product.__str__ should return the product name."""
        product = Product(name="Papas Fritas Limón")
        assert str(product) == "Papas Fritas Limón"

    def test_is_active_when_created_should_be_true(self) -> None:
        """A new product should be active by default."""
        product = Product(name="Chips", price="1500.00")
        assert product.is_active is True

    def test_description_when_not_provided_should_be_empty(self) -> None:
        """Description should default to empty string."""
        product = Product(name="Chips", price="1500.00")
        assert product.description == ""

    def test_photo_when_not_provided_should_be_empty(self) -> None:
        """Photo should default to empty string."""
        product = Product(name="Chips", price="1500.00")
        assert product.photo == ""
