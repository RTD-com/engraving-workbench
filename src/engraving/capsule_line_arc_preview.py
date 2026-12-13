"""Clearance for a separate horizontal line and a horizontal-chord semicircle."""

from fractions import Fraction

from .cam_display import lower_bound_text
from .capsule_job_preview import _require_resolvable, plaque_clearance
from .capsule_mounting_plate import _lower_bound_mm
from .capsule_semicircle_preview import _semicircle, plaque_semicircle_clearance
from .document import WorkbenchError
from .geometry import Arc, Circle, Line, Polyline, translate
from .line_depth_profile import MAX_GEOMETRY_MM, _number, _xy


_SHAPE = "UNSUPPORTED_CAPSULE_LINE_ARC_PAIR"
_CLEARANCE = "CAPSULE_LINE_ARC_CLEARANCE_INSUFFICIENT"


def _pair_gap(line: Line, arc: Arc, cutter_width: Fraction, required: Fraction, label: str) -> dict:
    if not isinstance(line, Line):
        raise WorkbenchError(_SHAPE, f"{label}直刻线必须是独立直线。")
    a, b = _xy(line.start, "直刻线起点"), _xy(line.end, "直刻线终点")
    if a[1] != b[1]:
        raise WorkbenchError(_SHAPE, f"{label}直刻线须水平。")
    try:
        _require_resolvable(a, b)
    except WorkbenchError as error:
        raise WorkbenchError(_SHAPE, f"{label}{error}") from error

    (x, y), radius, side = _semicircle(arc)
    left, right = sorted((Fraction(a[0]), Fraction(b[0])))
    if left > x-radius or right < x+radius:
        raise WorkbenchError(_SHAPE, f"{label}直刻线必须完整覆盖半圆的横向投影。")

    line_y = Fraction(a[1])
    low, high = sorted((y, y+side*radius))
    if line_y > high:
        distance, nearest = line_y-high, "arc_extreme" if side > 0 else "chord_endpoints"
    elif line_y < low:
        distance, nearest = low-line_y, "arc_extreme" if side < 0 else "chord_endpoints"
    else:
        raise WorkbenchError(_CLEARANCE, f"{label}横直线与半圆相交或接触。")

    # The closest arc ordinate projects vertically onto the finite line
    # because the entire arc X range is covered. Two equal cutter radii
    # consume one diameter; the decision never uses a rounded report value.
    clearance = distance-cutter_width
    lower = _lower_bound_mm(clearance)
    if clearance < required:
        region = ("弧顶" if side > 0 else "弧底") if nearest == "arc_extreme" else "弧端"
        raise WorkbenchError(_CLEARANCE, f"{label}直刻线到半圆{region}的刻纹净距下界 "
                             f"{lower_bound_text(lower)} mm，小于要求的 "
                             f"{str(float(required)).removesuffix('.0')} mm。")
    return {"nearest_arc_region": nearest, "clearance_lower_bound_mm": lower}


def plaque_line_arc_clearance(
    outline: Polyline, holes: tuple[Circle,Circle], line: Line, arc: Arc,
    mark_ids: tuple[str,str], hole_ids: tuple[str,str], *, mark_diameter_mm: float,
    work_origin_mm, minimum_wall_mm: float, minimum_mark_clearance_mm: float, minimum_between_marks_mm: float,
) -> dict:
    need = _number(minimum_between_marks_mm, 0, MAX_GEOMETRY_MM, "直线到半圆要求净距")
    if need <= 0:
        raise WorkbenchError("INVALID_ARGUMENT", "两条刻纹要求净距须为正数。")
    origin = _xy(work_origin_mm, "共用工件原点")
    needed, width = Fraction(need), Fraction(mark_diameter_mm)
    drawing_gap = _pair_gap(line, arc, width, needed, "图纸坐标：")
    delta = (-origin[0], -origin[1])
    work_line, work_arc = translate(line, delta), translate(arc, delta)
    work_gap = _pair_gap(work_line, work_arc, width, needed, "工件坐标：")

    common = dict(mark_diameter_mm=mark_diameter_mm, minimum_wall_mm=minimum_wall_mm,
                  minimum_mark_clearance_mm=minimum_mark_clearance_mm)
    line_drawing = plaque_clearance(outline, holes, line, work_origin_mm=origin, **common)
    line_work = plaque_clearance(translate(outline, delta), tuple(translate(h, delta) for h in holes),
                                 work_line, work_origin_mm=(0,0), **common)
    semicircle = plaque_semicircle_clearance(outline, holes, arc, hole_ids, work_origin_mm=origin, **common)

    def minimum_gap(a, b, key):
        return min(a[key], b[key])

    return {
        "scope": "planar_design_only", "units": "mm", "minimum_mark_clearance_mm": minimum_mark_clearance_mm,
        "minimum_between_marks_mm": need,
        "comparison": "exact_vertical_extremum_with_full_finite_line_coverage",
        "mounting_wall_check": line_drawing["mounting_wall_check"],
        "work_mounting_wall_check": line_work["mounting_wall_check"],
        "line": {
            "entity_id": mark_ids[0],
            "outer_clearance_lower_bound_mm": minimum_gap(line_drawing, line_work, "outer_clearance_lower_bound_mm"),
            "hole_clearances": [{"entity_id": e, "clearance_lower_bound_mm": minimum_gap(a,b,"clearance_lower_bound_mm")}
                                for e,a,b in zip(hole_ids, line_drawing["hole_clearances"],
                                                 line_work["hole_clearances"], strict=True)],
        },
        "semicircle": {"entity_id": mark_ids[1], **semicircle},
        "between_marks": {"entity_ids": list(mark_ids), "drawing": drawing_gap, "work": work_gap,
                          "clearance_lower_bound_mm": minimum_gap(drawing_gap,work_gap,"clearance_lower_bound_mm")},
    }
