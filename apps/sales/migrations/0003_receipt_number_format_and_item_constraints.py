"""Align the sales models with the ticket 07 final shape.

The Receipt carries its sequential number in YYYY-NNNNN format (a
CharField rather than the scaffold's plain integer), stores its rendered
HTML snapshot, and names its timestamp ``generated_at``. SaleItem gains
the (sale, product) uniqueness and the positive-quantity invariant.
All of this backstops the invariants the ``register_sale`` service
enforces (BR-005 frozen prices, US 36 receipt numbering).
"""

from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("sales", "0002_alter_receipt_id_alter_receiptsequence_id_and_more"),
    ]

    operations = [
        migrations.RenameField(
            model_name="receipt",
            old_name="issued_at",
            new_name="generated_at",
        ),
        migrations.AlterModelOptions(
            name="receipt",
            options={
                "ordering": ["-generated_at"],
                "verbose_name": "recibo",
                "verbose_name_plural": "recibos",
            },
        ),
        migrations.AlterField(
            model_name="receipt",
            name="generated_at",
            field=models.DateTimeField(
                auto_now_add=True,
                verbose_name="fecha de generación",
            ),
        ),
        migrations.AlterField(
            model_name="receipt",
            name="number",
            field=models.CharField(
                help_text="Formato AAAA-NNNNN (año - secuencial del año).",
                max_length=10,
                verbose_name="número",
            ),
        ),
        migrations.AddField(
            model_name="receipt",
            name="html_content",
            field=models.TextField(
                blank=True,
                default="",
                help_text="Instantánea HTML del comprobante, generada por la capa de presentación.",
                verbose_name="contenido HTML",
            ),
        ),
        migrations.AddConstraint(
            model_name="receipt",
            constraint=models.UniqueConstraint(
                fields=("number",),
                name="unique_receipt_number",
            ),
        ),
        migrations.AddConstraint(
            model_name="saleitem",
            constraint=models.UniqueConstraint(
                fields=("sale", "product"),
                name="unique_sale_product",
            ),
        ),
        migrations.AddConstraint(
            model_name="saleitem",
            constraint=models.CheckConstraint(
                condition=models.Q(("quantity__gte", 1)),
                name="sale_item_quantity_positive",
            ),
        ),
    ]
