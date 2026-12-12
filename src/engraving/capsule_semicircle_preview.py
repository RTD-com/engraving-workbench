"""Analytic planar clearance for a horizontal-chord plaque engraving."""

from fractions import Fraction

from .capsule_clearance import ExactXY, _canonical_horizontal_axis, _checked_hole, _root_bounds, check_clearances
from .capsule_job_preview import _require_resolvable
from .capsule_mounting_plate import _lower_bound_mm
from .document import WorkbenchError
from .geometry import Arc, Circle, Polyline, arc_span, translate
from .line_depth_profile import MAX_GEOMETRY_MM, _number, _xy


_UNSUPPORTED = "UNSUPPORTED_CAPSULE_MARK_SEMICIRCLE"
_CLEARANCE = "CAPSULE_MARK_CLEARANCE_INSUFFICIENT"


def _semicircle(arc: Arc) -> tuple[ExactXY, Fraction, int]:
    if not isinstance(arc, Arc) or (arc.start_angle, arc.end_angle) not in ((0, 180), (180, 360)):
        raise WorkbenchError(_UNSUPPORTED, "仅接受横弦真半圆：0→180 或 180→360。")
    x, y = _xy(arc.center, "刻纹弧心")
    radius = _number(arc.radius, 0, MAX_GEOMETRY_MM, "刻纹半径")
    side = 1 if arc.start_angle == 0 else -1
    span = arc_span(arc)
    a, b, crest = (span.at(angle) for angle in (span.start, span.start+180, span.start+90))
    x_exact, y_exact, exact_radius = Fraction(x), Fraction(y), Fraction(radius)
    try:
        _require_resolvable(a, b)
        _require_resolvable(a, crest)
        _require_resolvable(b, crest)
        # Compare each represented cardinal offset to the requested radius.
        # Nonzero but coarsely rounded offsets are not adequate either.
        offsets = (abs(Fraction(a[0])-x_exact), abs(Fraction(b[0])-x_exact),
                   abs(Fraction(crest[1])-y_exact))
        if any(abs(offset-exact_radius) * 10**6 > exact_radius for offset in offsets):
            raise WorkbenchError(_UNSUPPORTED, "半圆端点或弧顶的半径表示误差超过百万分之一。")
    except WorkbenchError as error:
        raise WorkbenchError(_UNSUPPORTED, f"半圆在图纸或工件坐标中无法可靠表示：{error}") from error
    return (x_exact, y_exact), exact_radius, side


def _hole_gap(center: ExactXY, radius: Fraction, side: int, hole: ExactXY,
              consumed: Fraction, gap: Fraction) -> tuple[bool, Fraction]:
    """Compare exact squares. Only the reported distance uses a rounded lower bound."""
    dx, dy = hole[0]-center[0], hole[1]-center[1]
    required = consumed + gap
    if side * dy < 0:
        # Projection onto the full circle would be on the excluded half.
        square = (abs(dx)-radius)**2 + dy*dy
        lower, _ = _root_bounds(square)
        return square >= required**2, lower - consumed
    square = dx*dx + dy*dy
    lower, upper = _root_bounds(square)
    if square >= radius**2:
        return square >= (radius+required)**2, max(Fraction(0), lower-radius)-consumed
    # Do not square a negative allowance: a center inside the circle
    # cannot be farther than R from this arc. This also covers concentric holes.
    allowance = radius-required
    return allowance >= 0 and square <= allowance**2, max(Fraction(0), radius-upper)-consumed


def _proof(outline, holes, arc, *, cutter: Fraction, gap: Fraction, minimum_wall_mm: float, label: str):
    axis = _canonical_horizontal_axis(outline, unsupported_code="UNSUPPORTED_CAPSULE_JOB_GEOMETRY")
    wall = check_clearances(outline, holes, minimum_wall_mm)
    for i, row in enumerate(wall["holes"], 1):
        if not row["edge_meets_minimum_wall"]:
            raise WorkbenchError("CAPSULE_WALL_INSUFFICIENT", f"{label}第 {i} 孔到外壁的净距不足。")
    if not wall["between_holes"]["meets_minimum_wall"]:
        raise WorkbenchError("CAPSULE_WALL_INSUFFICIENT", f"{label}两孔之间的净距不足。")

    center, radius, side = _semicircle(arc)
    x, y = center
    if x-radius < axis.low or x+radius > axis.high:
        raise WorkbenchError(_UNSUPPORTED, f"{label}半圆的整个横向范围须在两端帽切点之间。")
    y_extreme = y + side*radius
    # Every arc point projects onto the straight axis, not onto an end cap.
    outer = axis.radius - cutter - max(abs(y-axis.across), abs(y_extreme-axis.across))
    if outer < gap:
        raise WorkbenchError(_CLEARANCE, f"{label}半圆刻纹到外壁的净距不足，"
                             f"下界 {_lower_bound_mm(outer):.9g} mm，要求 {float(gap):g} mm。")
    hole_gaps = []
    for i, hole in enumerate(holes, 1):
        h_center, h_radius = _checked_hole(hole, i)
        fits, lower = _hole_gap(center, radius, side, h_center, h_radius+cutter, gap)
        if not fits:
            raise WorkbenchError(_CLEARANCE, f"{label}半圆刻纹到第 {i} 孔的净距不足，"
                                 f"下界 {_lower_bound_mm(lower):.9g} mm，要求 {float(gap):g} mm。")
        hole_gaps.append(lower)
    return wall, outer, hole_gaps


def plaque_semicircle_clearance(
    outline: Polyline, holes: tuple[Circle, Circle], arc: Arc, hole_ids: tuple[str, str],
    *, mark_diameter_mm: float, work_origin_mm, minimum_wall_mm: float, minimum_mark_clearance_mm: float,
) -> dict:
    needed = _number(minimum_mark_clearance_mm, 0, MAX_GEOMETRY_MM, "半圆刻纹要求净距")
    if needed <= 0:
        raise WorkbenchError("INVALID_ARGUMENT", "半圆刻纹要求净距须为正数。")
    origin = _xy(work_origin_mm, "共用工件原点")
    limits = dict(cutter=Fraction(mark_diameter_mm)/2, gap=Fraction(needed), minimum_wall_mm=minimum_wall_mm)
    drawing = _proof(outline, holes, arc, **limits, label="图纸坐标：")
    # The preview uses these float translations. Re-check that space as well
    # so rounding cannot conceal a failed input or introduce a smaller gap.
    delta = (-origin[0], -origin[1])
    work_arc = translate(arc, delta)
    work = _proof(translate(outline, delta), tuple(translate(h, delta) for h in holes),
                  work_arc, **limits, label="工件坐标：")

    def arc_details(geometry):
        span = arc_span(geometry)
        return {"center_mm": list(span.center), "radius_mm": span.radius, "start_deg": span.start,
                "sweep_deg": span.sweep, "start_mm": list(span.at(span.start)),
                "end_mm": list(span.at(span.start+180)), "extreme_mm": list(span.at(span.start+90))}

    return {
        "scope": "planar_design_only", "units": "mm", "minimum_mark_clearance_mm": needed,
        "comparison": "exact_stored_semicircle_and_hole_distances_in_drawing_and_work",
        "drawing_arc": arc_details(arc), "work_arc": arc_details(work_arc),
        "outer_clearance_lower_bound_mm": _lower_bound_mm(min(drawing[1], work[1])),
        "hole_clearances": [{"entity_id": entity, "clearance_lower_bound_mm": _lower_bound_mm(min(a,b))}
                            for entity, a, b in zip(hole_ids, drawing[2], work[2], strict=True)],
        "mounting_wall_check": drawing[0], "work_mounting_wall_check": work[0],
    }
