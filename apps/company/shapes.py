"""Closed vocabulary for the company logo shape.

The shape is a property of the logo (ADR 0019): square, rounded or circular,
applied by the server when the display and small variants are generated. This
module is a leaf - it imports nothing from Django - so the model, the image
processor, the identity composition and the templates' presentation metadata
share one definition instead of repeating the three literals.

Without a logo the identity always reports :data:`DEFAULT_LOGO_SHAPE`
(circular); the logo tickets keep that default.
"""

from __future__ import annotations

from typing import Literal, TypeGuard

#: The shape applied to the company logo.
LogoShape = Literal["square", "rounded", "circle"]

#: Every accepted shape, in catalog order for selectors and tests.
COMPANY_LOGO_SHAPES: tuple[LogoShape, ...] = ("square", "rounded", "circle")

#: The shape the identity reports while no logo exists (ADR 0019).
DEFAULT_LOGO_SHAPE: LogoShape = "circle"

#: The radius of the rounded variant as a fraction of the side. One constant
#: feeds the server mask and the screen fallback so they cannot disagree.
ROUNDED_LOGO_RADIUS_RATIO = 0.22

#: Spanish labels stored in the audit trail and shown to the user.
COMPANY_LOGO_SHAPE_LABELS: dict[LogoShape, str] = {
    "square": "Cuadrada",
    "rounded": "Redondeada",
    "circle": "Circular",
}

#: ``choices`` for ``CompanyLogo.shape`` and the presentation selectors.
COMPANY_LOGO_SHAPE_CHOICES: tuple[tuple[str, str], ...] = tuple(
    (shape, COMPANY_LOGO_SHAPE_LABELS[shape]) for shape in COMPANY_LOGO_SHAPES
)


def is_logo_shape(value: object) -> TypeGuard[LogoShape]:
    """Return whether ``value`` is one of the three accepted logo shapes.

    The service accepts a shape from its caller, not from a model field, so it
    validates the value before processing an image. ``TypeGuard`` keeps the
    narrowed type usable without a cast at the call site.

    Args:
        value: The candidate shape.

    Returns:
        ``True`` when ``value`` is a shape the server can render.
    """
    return value in COMPANY_LOGO_SHAPES
