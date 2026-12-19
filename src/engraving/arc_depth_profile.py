"""Read-only true-arc depth geometry for one native open 2D arc."""

from itertools import pairwise
from math import dist, radians

from .document import WorkbenchError
from .geometry import Arc, ArcSpan, Point, arc_span
from .line_depth_profile import MAX_GEOMETRY_MM, MIN_SPACING_MM, _depth_at, _number, _profile_inputs, _xy


MAX_RAW_ANGLE_DEG = 3600.0
MIN_SWEEP_DEG = 1e-6
_INVALID_ARC = "INVALID_DEPTH_PROFILE_ARC"


def _checked_span(arc: Arc) -> tuple[ArcSpan, list[float]]:
    if not isinstance(arc, Arc):
        raise WorkbenchError("UNSUPPORTED_DEPTH_PROFILE_GEOMETRY", "圆弧变深剖面只支持独立开放圆弧。")
    center = _xy(arc.center, "圆弧中心")
    radius = _number(arc.radius, 0, MAX_GEOMETRY_MM, "圆弧半径")
    raw = [_number(a, -MAX_RAW_ANGLE_DEG, MAX_RAW_ANGLE_DEG, "来源角度")
           for a in (arc.start_angle, arc.end_angle)]
    if radius < MIN_SPACING_MM or not 0 < abs(raw[1] - raw[0]) < 360:
        raise WorkbenchError(_INVALID_ARC, "圆弧半径太小，或来源角度为零、整周或多周。")
    span = arc_span(Arc(center, radius, *raw))
    if not MIN_SWEEP_DEG <= span.sweep <= 360 - MIN_SWEEP_DEG:
        raise WorkbenchError(_INVALID_ARC, "圆弧扫角无法辨识，或过于接近整周。")
    span = ArcSpan(span.center, radius, span.start % 360, span.sweep)
    first, last = span.at(span.start), span.at(span.start + span.sweep)
    if dist(first, last) < MIN_SPACING_MM or radius * radians(span.sweep) < MIN_SPACING_MM:
        raise WorkbenchError(_INVALID_ARC, "圆弧端点或长度不足以复核。")
    # Check the actual sweep (with extrema), not a full-circle box or just endpoints.
    extrema = (span.at(deg) for deg in (0, 90, 180, 270) if span.includes(deg))
    for point in (first, last, *extrema):
        _xy(point, "圆弧范围")
    return span, raw


def inspect_arc(arc: Arc, *, work_origin_mm: Point, anchors: list[dict],
                sample_fractions: list[float] | None = None) -> dict:
    span, raw = _checked_span(arc)
    origin = _xy(work_origin_mm, "工件原点")
    length = span.radius * radians(span.sweep)
    fractions, depths, samples = _profile_inputs(anchors, sample_fractions, length)
    work_center = [span.center[0] - origin[0], span.center[1] - origin[1]]

    def at(t: float) -> dict:
        angle = span.start + span.sweep * t
        x, y = span.at(angle)
        return {"fraction": t, "distance_mm": length * t, "work_xy_mm": [x - origin[0], y - origin[1]],
                "depth_mm": _depth_at(t, fractions, depths), "angle_unwrapped_deg": angle}

    def interval(first: float, last: float) -> dict:
        return {"center_mm": work_center, "radius_mm": span.radius, "start_deg": first,
                "end_unwrapped_deg": last, "sweep_deg": last - first}

    points = [at(t) for t in fractions]
    return {
        "scope": "offline_arc_engraving_depth_geometry_only",
        "units": "mm", "profile_interpolation": "piecewise_linear",
        "depth_reference": "nonnegative_below_surface", "direction": "counterclockwise_source_arc",
        "source_center_mm": list(span.center), "source_angles_deg": raw,
        "work_origin_mm": list(origin), "arc": interval(span.start, span.start + span.sweep),
        "total_length_mm": length, "min_depth_mm": min(depths), "max_depth_mm": max(depths),
        "anchors": points,
        "segments": [{"segment_index": i, "start": a, "end": b,
                      "arc": interval(a["angle_unwrapped_deg"], b["angle_unwrapped_deg"])}
                     for i, (a, b) in enumerate(pairwise(points))],
        "samples": [at(t) for t in samples],
        "machine_acceptance": "not_assessed",
    }
