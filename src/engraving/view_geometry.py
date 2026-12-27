"""Representable 2D view coordinates, independent of CAD geometry and the editing history."""

from dataclasses import dataclass
from math import isfinite, ulp

MIN_SCALE = 1e-5
MAX_SCALE = 1e4
# Qt's scroll bars have integer ranges. Keep their transformed domain well inside int32.
SCROLL_RADIUS_PX = 100_000_000
ANCHOR_ERROR_PX = 1.5


@dataclass(frozen=True, slots=True)
class ViewState:
    # Scene coordinates are (world X, -world Y) in millimetres.
    center: tuple[float, float]
    scale: float  # logical viewport pixels / mm


def fit_state(bounds, viewport):
    left, top, right, bottom = bounds
    width, height = viewport
    if (not all(map(isfinite, (*bounds, width, height))) or left >= right or top >= bottom
            or width <= 8 or height <= 8):
        return None
    scale = min((width - 8) / (right - left), (height - 8) / (bottom - top), MAX_SCALE)
    center = (left / 2 + right / 2, top / 2 + bottom / 2)
    return ViewState(center, scale) if valid_state(ViewState(center, scale), viewport) else None


def valid_state(state, viewport):
    width, height = viewport
    if not (0 < width < SCROLL_RADIUS_PX and 0 < height < SCROLL_RADIUS_PX):
        return False
    if not isfinite(state.scale) or not MIN_SCALE <= state.scale <= MAX_SCALE:
        return False
    # Do not silently claim to resolve detail below the precision of the absolute scene
    # position or the translated affine mapping. No restriction is placed on model storage.
    for center in state.center:
        scaled = center * state.scale
        if not (isfinite(center) and isfinite(scaled) and ulp(center) * state.scale <= 0.125
                and ulp(scaled) <= 0.125):
            return False
    return True


def scroll_bounds(state, viewport, extents):
    """Finite navigation envelope around the view, encompassing nearby extents when possible."""
    scale = state.scale
    result = []
    for center, pixels, lo, hi in zip(state.center, viewport, extents[:2], extents[2:], strict=True):
        margin = max(2 * pixels / scale, 100.0)
        cap = SCROLL_RADIUS_PX / scale
        lower, upper = center - margin, center + margin
        if isfinite(lo):
            lower = min(lower, lo)
        if isfinite(hi):
            upper = max(upper, hi)
        result.append((max(center - cap, lower), min(center + cap, upper)))
    return (result[0][0], result[1][0], result[0][1], result[1][1])


def anchored_zoom(state, new_scale, anchor, scene_at_anchor, viewport):
    # Compute desired center from the observed pre-transform point, not rounded scroll bars.
    return ViewState((scene_at_anchor[0] + (viewport[0] / 2 - anchor[0]) / new_scale,
                      scene_at_anchor[1] + (viewport[1] / 2 - anchor[1]) / new_scale), new_scale)


def coordinate_text(value: float, logical_scale: float):
    if not isfinite(value):
        return "—"
    # Keep conventional 2 decimals; increase resolution for highly magnified details.
    # Formatting is display-only, never an input to geometry.
    from math import ceil, log10
    digits = min(8, max(2, ceil(log10(logical_scale)) + 1)) if logical_scale > 0 and isfinite(logical_scale) else 2
    if abs(value) >= 1e13:
        return f"{value:.12g}"
    rounded = round(value, digits)
    return f"{0.0 if rounded == 0 else rounded:.{digits}f}"
