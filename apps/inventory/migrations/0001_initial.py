"""Create the inventory models (StockLevel, StockMovement).

Central per-product stock control (ADR 0016): a one-to-one balance per
controlled Product and its append-only movement ledger, with the database
constraints that make the discipline a guarantee rather than a convention -
non-negative balance and chain fields, dictated signs per kind, a ``sale``
reference only on compatible kinds, and the ``(operation_id, product)``
uniqueness that backs batch idempotency.
"""

import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models

import core.models


class Migration(migrations.Migration):
    initial = True

    dependencies = [
        ("products", "0004_alter_product_photo"),
        ("sales", "0006_sale_frozen_data_concurrency_payment"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name="StockLevel",
            fields=[
                (
                    "id",
                    models.UUIDField(
                        default=core.models.generate_uuid7,
                        editable=False,
                        primary_key=True,
                        serialize=False,
                    ),
                ),
                (
                    "quantity",
                    models.IntegerField(
                        default=0,
                        help_text="Saldo físico en unidades enteras; siempre igual a la suma de los deltas.",
                        verbose_name="saldo",
                    ),
                ),
                (
                    "min_level",
                    models.IntegerField(
                        default=0,
                        help_text="Nivel mínimo deseado; informativo por ahora, sin reglas asociadas.",
                        verbose_name="nivel mínimo",
                    ),
                ),
                (
                    "control_generation",
                    models.PositiveIntegerField(
                        default=1,
                        help_text="Cuenta las activaciones del control; comienza en 1.",
                        verbose_name="generación de control",
                    ),
                ),
                (
                    "is_active",
                    models.BooleanField(
                        default=True,
                        help_text="Al desactivarse el saldo queda congelado; la fila nunca se borra.",
                        verbose_name="control activo",
                    ),
                ),
                (
                    "product",
                    models.OneToOneField(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="stock_level",
                        to="products.product",
                        verbose_name="producto",
                    ),
                ),
            ],
            options={
                "verbose_name": "saldo de existencias",
                "verbose_name_plural": "saldos de existencias",
                "constraints": [
                    models.CheckConstraint(
                        condition=models.Q(("quantity__gte", 0)),
                        name="stock_level_quantity_non_negative",
                    ),
                    models.CheckConstraint(
                        condition=models.Q(("min_level__gte", 0)),
                        name="stock_level_min_level_non_negative",
                    ),
                    models.CheckConstraint(
                        condition=models.Q(("control_generation__gte", 1)),
                        name="stock_level_control_generation_positive",
                    ),
                ],
            },
        ),
        migrations.CreateModel(
            name="StockMovement",
            fields=[
                (
                    "id",
                    models.UUIDField(
                        default=core.models.generate_uuid7,
                        editable=False,
                        primary_key=True,
                        serialize=False,
                    ),
                ),
                (
                    "kind",
                    models.CharField(
                        choices=[
                            ("sale", "Venta"),
                            ("sale_modification", "Modificación de venta"),
                            ("sale_return", "Devolución de venta"),
                            ("receipt", "Entrada física"),
                            ("loss", "Merma"),
                            ("correction", "Corrección"),
                            ("initial", "Conteo inicial"),
                            ("count_adjustment", "Ajuste por conteo"),
                        ],
                        max_length=30,
                        verbose_name="tipo",
                    ),
                ),
                (
                    "delta",
                    models.IntegerField(
                        help_text="Cambio físico con su signo: positivo = entrada, negativo = salida.",
                        verbose_name="delta",
                    ),
                ),
                (
                    "balance_after",
                    models.IntegerField(
                        help_text="Saldo del producto después de este movimiento.",
                        verbose_name="saldo resultante",
                    ),
                ),
                (
                    "seq",
                    models.PositiveIntegerField(
                        help_text="Secuencia monotónica por producto, desde 1.",
                        verbose_name="secuencia",
                    ),
                ),
                (
                    "control_generation",
                    models.PositiveIntegerField(
                        help_text="Generación de control a la que pertenece el movimiento.",
                        verbose_name="generación de control",
                    ),
                ),
                (
                    "operation_id",
                    models.UUIDField(
                        blank=True,
                        help_text="Marca de idempotencia de lote; única por producto.",
                        null=True,
                        verbose_name="ID de operación",
                    ),
                ),
                ("note", models.TextField(blank=True, default="", verbose_name="nota")),
                (
                    "created_at",
                    models.DateTimeField(
                        auto_now_add=True, verbose_name="fecha de creación"
                    ),
                ),
                (
                    "actor",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.SET_NULL,
                        related_name="stock_movements",
                        to=settings.AUTH_USER_MODEL,
                        verbose_name="autor",
                    ),
                ),
                (
                    "product",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="stock_movements",
                        to="products.product",
                        verbose_name="producto",
                    ),
                ),
                (
                    "sale",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="stock_movements",
                        to="sales.sale",
                        verbose_name="venta",
                    ),
                ),
            ],
            options={
                "verbose_name": "movimiento de existencias",
                "verbose_name_plural": "movimientos de existencias",
                "ordering": ["created_at"],
                "indexes": [
                    models.Index(
                        fields=["product", "seq"], name="inventory_s_product_08e29a_idx"
                    )
                ],
                "constraints": [
                    models.UniqueConstraint(
                        fields=("operation_id", "product"),
                        name="unique_stock_movement_operation_product",
                    ),
                    models.CheckConstraint(
                        condition=models.Q(
                            models.Q(
                                ("kind__in", frozenset(["loss", "sale"])), _negated=True
                            ),
                            ("delta__lt", 0),
                            _connector="OR",
                        ),
                        name="stock_movement_negative_kind_delta",
                    ),
                    models.CheckConstraint(
                        condition=models.Q(
                            models.Q(
                                ("kind__in", frozenset(["receipt", "sale_return"])),
                                _negated=True,
                            ),
                            ("delta__gt", 0),
                            _connector="OR",
                        ),
                        name="stock_movement_positive_kind_delta",
                    ),
                    models.CheckConstraint(
                        condition=models.Q(
                            ("sale__isnull", True),
                            (
                                "kind__in",
                                frozenset(
                                    [
                                        "receipt",
                                        "sale",
                                        "sale_modification",
                                        "sale_return",
                                    ]
                                ),
                            ),
                            _connector="OR",
                        ),
                        name="stock_movement_sale_reference_kind",
                    ),
                    models.CheckConstraint(
                        condition=models.Q(("balance_after__gte", 0)),
                        name="stock_movement_balance_after_non_negative",
                    ),
                    models.CheckConstraint(
                        condition=models.Q(("seq__gte", 1)),
                        name="stock_movement_seq_positive",
                    ),
                    models.CheckConstraint(
                        condition=models.Q(("control_generation__gte", 1)),
                        name="stock_movement_control_generation_positive",
                    ),
                ],
            },
        ),
    ]
