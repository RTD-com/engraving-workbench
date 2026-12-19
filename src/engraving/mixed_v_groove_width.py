"""Ideal cone section widths on a validated mixed trace; no swept-cut simulation."""

from math import radians, tan, ulp

from .document import WorkbenchError
from .line_depth_profile import MAX_GEOMETRY_MM, MIN_SPACING_MM, _number

MIN_V_ANGLE_DEG = 10.0
MAX_V_ANGLE_DEG = 120.0
MIN_EFFECTIVE_DIAMETER_MM = MIN_SPACING_MM
LIMIT_ROUNDING_ULPS = 8


def cone_parameters(cone: dict) -> tuple[float, float, float]:
    if type(cone) is not dict or cone.keys() != {
        "tip_flat_diameter_mm", "included_angle_deg", "max_effective_diameter_mm",
    }:
        raise WorkbenchError("INVALID_V_GROOVE_CONE", "理想锥体只接受平端直径、完整夹角与有效直径上限。")
    tip = _number(cone["tip_flat_diameter_mm"], 0, MAX_GEOMETRY_MM, "平端直径")
    angle = _number(cone["included_angle_deg"], MIN_V_ANGLE_DEG, MAX_V_ANGLE_DEG, "完整夹角")
    cap = _number(cone["max_effective_diameter_mm"], MIN_EFFECTIVE_DIAMETER_MM, MAX_GEOMETRY_MM,
                  "有效直径上限")
    if tip >= cap:
        raise WorkbenchError("INVALID_V_GROOVE_CONE", "有效直径上限须大于平端直径。")
    return tip, angle, cap


def width_per_depth(angle_deg: float) -> float:
    """Slope for an already validated full included angle."""
    return 2.0 * tan(radians(angle_deg) / 2.0)


def inspect_widths(profile: dict, cone: dict) -> dict:
    tip, angle, cap = cone_parameters(cone)
    factor = width_per_depth(angle)

    def width(depth: float) -> float:
        return tip + factor * depth

    minimum, maximum = width(profile["min_depth_mm"]), width(profile["max_depth_mm"])
    tolerance = LIMIT_ROUNDING_ULPS * ulp(cap)
    # Width is affine and increasing in depth. Piecewise-linear interpolation
    # cannot exceed the deepest anchor, whether or not an extra sample is taken.
    if maximum - cap > tolerance:
        raise WorkbenchError("V_GROOVE_EFFECTIVE_DIAMETER_EXCEEDED", "某锚点的理论宽度超过理想锥体范围，未返回部分结果。")

    def with_width(row: dict) -> dict:
        depth = row["depth_mm"]
        return {**row, "theoretical_width_mm": width(depth), "positive_depth": depth > 0}

    return {
        **profile,
        "scope": "offline_mixed_trace_ideal_v_groove_width_only",
        "cone": {"tip_flat_diameter_mm": tip, "included_angle_deg": angle, "max_effective_diameter_mm": cap},
        "width_model": "ideal_conical_surface_section",
        "zero_depth_width": "tip_limit_only_no_penetration",
        "diameter_limit_status": "at_numeric_boundary" if abs(maximum - cap) <= tolerance else "below_limit",
        "diameter_numeric_tolerance_mm": tolerance,
        "min_theoretical_width_mm": minimum, "max_theoretical_width_mm": maximum,
        "has_positive_depth": profile["max_depth_mm"] > 0,
        "anchors": [with_width(r) for r in profile["anchors"]],
        "source_vertices": [with_width(r) for r in profile["source_vertices"]],
        "segments": [{**s, "start": with_width(s["start"]), "end": with_width(s["end"])}
                     for s in profile["segments"]],
        "samples": [with_width(r) for r in profile["samples"]],
    }
