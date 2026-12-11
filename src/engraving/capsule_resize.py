"""Resize the outer stadium about its measured lower-left anchor."""

from .capsule_clearance import _canonical_horizontal_axis
from .constructions import capsule_outline
from .document import WorkbenchError
from .geometry import Bounds, Polyline, bounds_of, number, validate_extents


def resized_capsule(outline: Polyline, width_mm: float, height_mm: float) -> tuple[Polyline, Bounds, Bounds]:
    _canonical_horizontal_axis(outline, unsupported_code="UNSUPPORTED_CAPSULE_RESIZE_GEOMETRY")
    before = bounds_of(outline)
    lower_left = before.min_x, before.min_y
    try:
        w, h = number(width_mm), number(height_mm)
        if not 0 < h < w:
            raise ValueError("水平长圆须宽大于高，且高度为正数。")
        if (w, h) == (before.width, before.height):
            return outline, before, before
        target = capsule_outline(lower_left, w, h)
        validate_extents(target)
        after = bounds_of(target)
    except (TypeError, ValueError, OverflowError) as error:
        raise WorkbenchError("INVALID_ARGUMENT", str(error)) from error
    _canonical_horizontal_axis(target, unsupported_code="UNSUPPORTED_CAPSULE_RESIZE_GEOMETRY")
    if (after.min_x, after.min_y) != lower_left:
        # This command may refuse a rounding-sensitive request; silently
        # moving the reference corner is not a supported fallback.
        raise WorkbenchError("CAPSULE_RESIZE_ANCHOR_PRECISION", "新尺寸不能精确保留实存外框左下角。")
    return target, before, after
