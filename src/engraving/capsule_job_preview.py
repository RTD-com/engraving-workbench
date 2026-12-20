"""Independent planar clearance proof for a plaque's straight engraving."""

from fractions import Fraction
from math import dist, ulp

from . import cam
from .capsule_clearance import ExactXY, _canonical_horizontal_axis, _checked_hole, _root_bounds, check_clearances
from .capsule_mounting_plate import _lower_bound_mm
from .document import WorkbenchError
from .geometry import Circle, Line, Point, Polyline, translate
from .line_depth_profile import MAX_GEOMETRY_MM, _number, _xy
from .segments import EPSILON


_CLEARANCE = "CAPSULE_MARK_CLEARANCE_INSUFFICIENT"
_INVALID_TRACE = "INVALID_CAPSULE_MARK_LINE"
_STAGE_KEYS = {"tool_diameter_mm", "depth_mm", "max_stepdown_mm"}


def capsule_preview_parameters(*, work_origin_mm, stock_bounds_mm, safety_z_mm, engraving, profile) -> tuple[dict, dict]:
    origin = _xy(work_origin_mm, "共用工件原点")
    if not isinstance(stock_bounds_mm, (list, tuple)) or len(stock_bounds_mm) != 4:
        raise WorkbenchError("INVALID_STOCK", "需提供工件坐标的四个毛坯框数值。")
    stock = [_number(v, -MAX_GEOMETRY_MM, MAX_GEOMETRY_MM, "毛坯框坐标") for v in stock_bounds_mm]
    common = dict(work_origin_mm=origin, stock_bounds_mm=stock, safety_z_mm=safety_z_mm)

    def stage(value, label, mode, compensation):
        if type(value) is not dict or value.keys() != _STAGE_KEYS:
            raise WorkbenchError("INVALID_ARGUMENT", f"{label}只接受刀径、终深和单层上限。")
        return cam.parameters({**common, **value, "mode": mode, "compensation": compensation})

    mark = stage(engraving, "浅刻线", "on_line", "none")
    cut = stage(profile, "孔和外形", "closed_profile", "auto")
    if mark["depth_mm"] >= cut["depth_mm"]:
        raise WorkbenchError("INVALID_ARGUMENT", "浅刻线终深须小于轮廓终深。")
    return mark, cut


def _squared_distance_to_segment(center: ExactXY, start: ExactXY, end: ExactXY) -> Fraction:
    dx, dy = end[0]-start[0], end[1]-start[1]
    px, py = center[0]-start[0], center[1]-start[1]
    denominator = dx*dx + dy*dy
    t = max(Fraction(0), min(Fraction(1), (px*dx + py*dy) / denominator))
    return (px-t*dx)**2 + (py-t*dy)**2


def _require_resolvable(a: Point, b: Point) -> None:
    if dist(a, b) <= max(EPSILON, 16*max(ulp(value) for value in (*a, *b))):
        raise WorkbenchError(_INVALID_TRACE, "刻线长度太短，无法在图纸或工件坐标中可靠区分两端。")


def plaque_clearance(outline: Polyline, holes: tuple[Circle, Circle], trace: Line, *,
                     mark_diameter_mm: float, work_origin_mm, minimum_wall_mm: float,
                     minimum_mark_clearance_mm: float) -> dict:
    origin = _xy(work_origin_mm, "共用工件原点")
    needed = _number(minimum_mark_clearance_mm, 0, MAX_GEOMETRY_MM, "刻线要求净距")
    if needed <= 0:
        raise WorkbenchError("INVALID_ARGUMENT", "刻线要求净距须为正数。")
    params = dict(mark_diameter_mm=mark_diameter_mm, minimum_wall_mm=minimum_wall_mm,
                  needed=needed)
    drawing = _line_proof(outline, holes, trace, **params)
    # The preview stores translated floats. Recompute from those coordinates,
    # not an exact translation of the drawing, which would hide rounding.
    delta = (-origin[0], -origin[1])
    try:
        work = _line_proof(translate(outline, delta), tuple(translate(h, delta) for h in holes),
                           translate(trace, delta), **params)
    except WorkbenchError as err:
        raise WorkbenchError(err.code, f"工件坐标：{err}") from err

    return {
        "scope": "planar_design_only", "units": "mm", "minimum_mark_clearance_mm": needed,
        "outer_clearance_lower_bound_mm": min(drawing[1], work[1]),
        "hole_clearances": [{"clearance_lower_bound_mm": min(a, b)}
                            for a, b in zip(drawing[2], work[2], strict=True)],
        "mounting_wall_check": drawing[0], "work_mounting_wall_check": work[0],
        "comparison": "exact_stored_coordinates_and_finite_segment_projection",
    }


def _line_proof(outline: Polyline, holes: tuple[Circle, Circle], trace: Line, *,
                mark_diameter_mm: float, minimum_wall_mm: float,
                needed: float) -> tuple[dict, float, list[float]]:
    axis = _canonical_horizontal_axis(outline, unsupported_code="UNSUPPORTED_CAPSULE_JOB_GEOMETRY")
    wall = check_clearances(outline, holes, minimum_wall_mm)
    for i, row in enumerate(wall["holes"], 1):
        if not row["edge_meets_minimum_wall"]:
            raise WorkbenchError("CAPSULE_WALL_INSUFFICIENT", f"第 {i} 孔到外壁的净距不足。")
    if not wall["between_holes"]["meets_minimum_wall"]:
        raise WorkbenchError("CAPSULE_WALL_INSUFFICIENT", "两孔之间的净距不足。")
    if not isinstance(trace, Line):
        raise WorkbenchError(_INVALID_TRACE, "刻线仅接受单一非零直线图元。")
    src_a, src_b = _xy(trace.start, "刻线起点"), _xy(trace.end, "刻线终点")
    _require_resolvable(src_a, src_b)
    a, b = ((Fraction(p[0]), Fraction(p[1])) for p in (src_a, src_b))
    # The call supplies a diameter already normalized by the existing CAM
    # checker. Compare exact stored float geometry; round only reported bounds.
    mark_radius = Fraction(mark_diameter_mm) / 2
    gap = Fraction(needed)

    hole_rows = []
    for index, hole in enumerate(holes, 1):
        center, radius = _checked_hole(hole, index)
        square = _squared_distance_to_segment(center, a, b)
        required = radius + mark_radius + gap
        lower_distance, _ = _root_bounds(square)
        lower = _lower_bound_mm(lower_distance - radius - mark_radius)
        if square < required**2:
            raise WorkbenchError(_CLEARANCE, f"刻线到第 {index} 孔的净距不足，下界 {lower:.9g} mm，要求 {needed!r} mm。")
        hole_rows.append(lower)

    # The eroded capsule is convex. If both segment endpoints fit inside,
    # the complete straight mark fits. The endpoint test uses the finite axis.
    allowance = axis.radius - mark_radius - gap
    outer_rows = []
    for name, p in (("起点", a), ("终点", b)):
        square = _squared_distance_to_segment(p, (axis.low, axis.across), (axis.high, axis.across))
        _, distance_upper = _root_bounds(square)
        lower = _lower_bound_mm(axis.radius - mark_radius - distance_upper)
        if allowance < 0 or square > allowance**2:
            raise WorkbenchError(_CLEARANCE, f"刻线{name}到外壁的净距不足，下界 {lower:.9g} mm，要求 {needed!r} mm。")
        outer_rows.append(lower)

    return wall, min(outer_rows), hole_rows
