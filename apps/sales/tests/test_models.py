"""Tests for the sales domain models."""

from apps.sales.models import Receipt, ReceiptSequence, Sale, SaleItem


class TestSaleModel:
    """Tests for the Sale model."""

    def test_str_should_start_with_venta_prefix(self) -> None:
        """Sale.__str__ should return the display representation."""
        sale = Sale()
        assert str(sale).startswith("Venta #")


class TestSaleItemModel:
    """Tests for the SaleItem model."""

    def test_str_should_end_with_quantity_suffix(self) -> None:
        """SaleItem.__str__ should show product and quantity."""
        from apps.products.models import Product

        product = Product(name="Papas Limón")
        item = SaleItem(product=product, quantity=5)
        assert str(item).endswith("x5")


class TestReceiptModel:
    """Tests for the Receipt model."""

    def test_str_should_return_receipt_number(self) -> None:
        """Receipt.__str__ should return the receipt display."""
        receipt = Receipt(number="2026-00042")
        assert str(receipt) == "Recibo #2026-00042"


class TestReceiptSequenceModel:
    """Tests for the ReceiptSequence model."""

    def test_str_should_show_year_and_number(self) -> None:
        """ReceiptSequence.__str__ should show year and last number."""
        seq = ReceiptSequence(year=2026, last_number=10)
        assert str(seq) == "Secuencia 2026: #10"
