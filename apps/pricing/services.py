"""Business logic for the pricing domain.

Services in this module handle price list management, price resolution,
and the assignment of price lists to clients. They enforce the business
rules defined in docs/PRD.md Section 8.
"""

from django.core.exceptions import ValidationError

from apps.pricing.models import PriceList


def validate_single_default(price_list: PriceList) -> None:
    """Validate that at most one PriceList is marked as default.

    Args:
        price_list: The PriceList instance to validate.

    Raises:
        ValidationError: If another PriceList is already the default.
    """
    if not price_list.is_default:
        return
    existing = PriceList.objects.filter(is_default=True)
    if price_list.pk:
        existing = existing.exclude(pk=price_list.pk)
    if existing.exists():
        raise ValidationError(
            {
                "is_default": (
                    "Ya existe una lista de precios predeterminada. "
                    "Solo puede haber una."
                )
            }
        )
