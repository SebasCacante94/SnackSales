"""Remove the confirmation acknowledgment state (UIX-070).

A confirmed Sale is final: the attempt keeps its recovery role but no longer
records presentation or acknowledgment. The timestamp-order check is recreated
without those columns, and their two dedicated checks are removed.
"""

from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("sales", "0007_sale_confirmation_attempt"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.RemoveConstraint(
            model_name="saleconfirmationattempt",
            name="sale_attempt_presentation_consistent",
        ),
        migrations.RemoveConstraint(
            model_name="saleconfirmationattempt",
            name="sale_attempt_acknowledgment_consistent",
        ),
        migrations.RemoveConstraint(
            model_name="saleconfirmationattempt",
            name="sale_attempt_timestamp_order",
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
                ),
                name="sale_attempt_timestamp_order",
            ),
        ),
        migrations.RemoveField(
            model_name="saleconfirmationattempt",
            name="acknowledged_at",
        ),
        migrations.RemoveField(
            model_name="saleconfirmationattempt",
            name="presented_at",
        ),
    ]
