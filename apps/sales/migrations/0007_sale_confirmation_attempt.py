"""Add the Sale Confirmation Attempt operational record (ADR 0017).

The attempt is the mutex and recovery handle of one confirmation: actor,
globally unique idempotency key, state, optional Sale, timestamps and the
row-level checks that make an impossible state unrepresentable. Django 6.1 has
no ``CompositeForeignKey``, so the association between a confirmed attempt and
its Sale's actor/key is declared with SQL at the end of this migration - the
one deliberate raw-SQL integrity exception the project accepts.
"""

import django.db.models.deletion
import django.utils.timezone
from django.conf import settings
from django.db import migrations, models

import core.models


class Migration(migrations.Migration):
    dependencies = [
        ("customers", "0005_alter_client_options"),
        ("sales", "0006_sale_frozen_data_concurrency_payment"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name="SaleConfirmationAttempt",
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
                    "idempotency_key",
                    models.CharField(
                        help_text="Clave del intento; única en la base de datos.",
                        max_length=64,
                        unique=True,
                        verbose_name="clave de idempotencia",
                    ),
                ),
                (
                    "status",
                    models.CharField(
                        choices=[
                            ("pending", "Pendiente"),
                            ("confirmed", "Confirmada"),
                            ("failed", "Fallida"),
                        ],
                        default="pending",
                        max_length=10,
                        verbose_name="estado",
                    ),
                ),
                (
                    "failure_code",
                    models.CharField(
                        blank=True,
                        default="",
                        max_length=64,
                        verbose_name="código de falla",
                    ),
                ),
                (
                    "created_at",
                    models.DateTimeField(
                        default=django.utils.timezone.now,
                        editable=False,
                        verbose_name="fecha de creación",
                    ),
                ),
                (
                    "claimed_at",
                    models.DateTimeField(verbose_name="fecha de reclamo"),
                ),
                (
                    "lease_expires_at",
                    models.DateTimeField(verbose_name="vencimiento del reclamo"),
                ),
                (
                    "resolved_at",
                    models.DateTimeField(
                        blank=True,
                        null=True,
                        verbose_name="fecha de resolución",
                    ),
                ),
                (
                    "presented_at",
                    models.DateTimeField(
                        blank=True,
                        null=True,
                        verbose_name="fecha de presentación",
                    ),
                ),
                (
                    "acknowledged_at",
                    models.DateTimeField(
                        blank=True,
                        null=True,
                        verbose_name="fecha de reconocimiento",
                    ),
                ),
            ],
            options={
                "verbose_name": "intento de confirmación",
                "verbose_name_plural": "intentos de confirmación",
                "ordering": ["-created_at"],
            },
        ),
        migrations.AddConstraint(
            model_name="sale",
            constraint=models.UniqueConstraint(
                fields=("id", "vendor", "idempotency_key"),
                name="unique_sale_id_vendor_idempotency_key",
            ),
        ),
        migrations.AddField(
            model_name="saleconfirmationattempt",
            name="actor",
            field=models.ForeignKey(
                on_delete=django.db.models.deletion.PROTECT,
                related_name="sale_confirmation_attempts",
                to=settings.AUTH_USER_MODEL,
                verbose_name="actor",
            ),
        ),
        migrations.AddField(
            model_name="saleconfirmationattempt",
            name="sale",
            field=models.OneToOneField(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="confirmation_attempt",
                to="sales.sale",
                verbose_name="venta",
            ),
        ),
        migrations.AddIndex(
            model_name="saleconfirmationattempt",
            index=models.Index(
                fields=["actor", "created_at"],
                name="sales_salec_actor_i_c09be5_idx",
            ),
        ),
        migrations.AddConstraint(
            model_name="saleconfirmationattempt",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    models.Q(("sale__isnull", True), ("status", "pending")),
                    models.Q(("sale__isnull", False), ("status", "confirmed")),
                    models.Q(("sale__isnull", True), ("status", "failed")),
                    _connector="OR",
                ),
                name="sale_attempt_status_sale_consistent",
            ),
        ),
        migrations.AddConstraint(
            model_name="saleconfirmationattempt",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    models.Q(("resolved_at__isnull", True), ("status", "pending")),
                    models.Q(
                        (
                            "resolved_at__isnull",
                            False,
                        ),
                        ("status__in", ["confirmed", "failed"]),
                    ),
                    _connector="OR",
                ),
                name="sale_attempt_status_resolution_consistent",
            ),
        ),
        migrations.AddConstraint(
            model_name="saleconfirmationattempt",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    ("presented_at__isnull", True),
                    models.Q(
                        ("status__in", ["confirmed", "failed"]),
                        ("resolved_at__isnull", False),
                        ("presented_at__gte", models.F("resolved_at")),
                    ),
                    _connector="OR",
                ),
                name="sale_attempt_presentation_consistent",
            ),
        ),
        migrations.AddConstraint(
            model_name="saleconfirmationattempt",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    ("acknowledged_at__isnull", True),
                    models.Q(
                        ("status", "confirmed"),
                        ("presented_at__isnull", False),
                        ("acknowledged_at__gte", models.F("presented_at")),
                    ),
                    _connector="OR",
                ),
                name="sale_attempt_acknowledgment_consistent",
            ),
        ),
        migrations.AddConstraint(
            model_name="saleconfirmationattempt",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    ("claimed_at__gte", models.F("created_at")),
                    ("lease_expires_at__gt", models.F("claimed_at")),
                    models.Q(
                        ("resolved_at__isnull", True),
                        ("resolved_at__gte", models.F("created_at")),
                        _connector="OR",
                    ),
                    models.Q(
                        ("presented_at__isnull", True),
                        ("presented_at__gte", models.F("resolved_at")),
                        _connector="OR",
                    ),
                    models.Q(
                        ("acknowledged_at__isnull", True),
                        (
                            "acknowledged_at__gte",
                            models.F("presented_at"),
                        ),
                        _connector="OR",
                    ),
                ),
                name="sale_attempt_timestamp_order",
            ),
        ),
        migrations.RunSQL(
            sql=(
                "ALTER TABLE sales_saleconfirmationattempt "
                "ADD CONSTRAINT sale_attempt_sale_actor_key_fkey "
                "FOREIGN KEY (sale_id, actor_id, idempotency_key) "
                "REFERENCES sales_sale (id, vendor_id, idempotency_key) "
                "ON DELETE NO ACTION ON UPDATE NO ACTION;"
            ),
            reverse_sql=(
                "ALTER TABLE sales_saleconfirmationattempt "
                "DROP CONSTRAINT sale_attempt_sale_actor_key_fkey;"
            ),
        ),
    ]
