"""Millimetre labels for offline CAM results, not decision thresholds."""

from decimal import Decimal, ROUND_FLOOR, localcontext


def lower_bound_text(value: float) -> str:
    """A displayed ≥ value must not exceed the proven binary64 bound."""
    with localcontext(prec=12, rounding=ROUND_FLOOR):
        bound = Decimal.from_float(value).normalize()
    return format(bound, "f") if bound.adjusted() >= -9 else str(bound)


def depth_text(value: float) -> str:
    """Preserve adjacent Z values while keeping integral depths compact."""
    return str(value).removesuffix(".0")
