"""Exact clearance between independent straight marks on a capsule plate."""

from fractions import Fraction
from itertools import combinations

from .capsule_clearance import ExactXY, _root_bounds
from .capsule_job_preview import _squared_distance_to_segment, plaque_clearance
from .capsule_mounting_plate import _lower_bound_mm
from .document import WorkbenchError
from .geometry import Circle, Line, Polyline, translate
from .line_depth_profile import MAX_GEOMETRY_MM, _number, _xy


MIN_MARKS = 2
MAX_MARKS = 4
_PAIR_ERROR = "CAPSULE_MARK_PAIR_CLEARANCE_INSUFFICIENT"


def _orientation(a: ExactXY, b: ExactXY, p: ExactXY) -> Fraction:
    return (b[0]-a[0])*(p[1]-a[1]) - (b[1]-a[1])*(p[0]-a[0])


def _on_bounded_box(a: ExactXY, b: ExactXY, p: ExactXY) -> bool:
    return all(min(x, y) <= z <= max(x, y) for x,y,z in zip(a,b,p,strict=True))


def _segment_square(a: ExactXY, b: ExactXY, c: ExactXY, d: ExactXY) -> Fraction:
    """Closed finite segment distance; intersections include overlapping lines."""
    u, v = _orientation(a,b,c), _orientation(a,b,d)
    s, t = _orientation(c,d,a), _orientation(c,d,b)
    if (u*v < 0 and s*t < 0
            or u == 0 and _on_bounded_box(a,b,c)
            or v == 0 and _on_bounded_box(a,b,d)
            or s == 0 and _on_bounded_box(c,d,a)
            or t == 0 and _on_bounded_box(c,d,b)):
        return Fraction(0)
    # Disjoint finite segments attain the minimum at an endpoint of at
    # least one segment. This includes disjoint collinear segments.
    return min(_squared_distance_to_segment(a,c,d), _squared_distance_to_segment(b,c,d),
               _squared_distance_to_segment(c,a,b), _squared_distance_to_segment(d,a,b))


def plaque_multiline_clearance(
    outline: Polyline, holes: tuple[Circle, Circle], marks: list[tuple[str, Line]], hole_ids: tuple[str,str],
    *, mark_diameter_mm: float, work_origin_mm, minimum_wall_mm: float,
    minimum_mark_clearance_mm: float, minimum_between_marks_mm: float,
) -> dict:
    need = _number(minimum_between_marks_mm, 0, MAX_GEOMETRY_MM, "两刻线要求净距")
    if need <= 0:
        raise WorkbenchError("INVALID_ARGUMENT", "两刻线要求净距须为正数。")
    # Twice the common tool radius is the diameter. Use exact squares for
    # the comparison and report only a conservative rounded lower bound.
    cutter_width = Fraction(mark_diameter_mm)
    limit_sq = (cutter_width + Fraction(need))**2

    origin = _xy(work_origin_mm, "共用工件原点")
    delta = (-origin[0], -origin[1])
    evidence, geometry, work = [], [], []
    layout = work_layout = None
    for index,(eid,line) in enumerate(marks,1):
        try:
            proof = plaque_clearance(
                outline, holes, line, mark_diameter_mm=mark_diameter_mm, work_origin_mm=work_origin_mm,
                minimum_wall_mm=minimum_wall_mm, minimum_mark_clearance_mm=minimum_mark_clearance_mm,
            )
        except WorkbenchError as err:
            raise WorkbenchError(err.code, f"刻线 {index}：{err}") from err
        layout = proof["mounting_wall_check"]
        work_layout = proof["work_mounting_wall_check"]
        evidence.append({
            "entity_id": eid, "outer_clearance_lower_bound_mm": proof["outer_clearance_lower_bound_mm"],
            "hole_clearances": [{"entity_id": h, **row} for h,row in zip(hole_ids,proof["hole_clearances"],strict=True)],
        })
        for frame, mark in ((geometry, line), (work, translate(line, delta))):
            frame.append(tuple((Fraction(x), Fraction(y)) for x, y in (mark.start, mark.end)))

    pairs = []
    for i,j in combinations(range(len(geometry)),2):
        drawing_sq = _segment_square(*geometry[i], *geometry[j])
        work_sq = _segment_square(*work[i], *work[j])
        square = min(drawing_sq, work_sq)
        lower, _ = _root_bounds(square)
        clearance = _lower_bound_mm(lower - cutter_width)
        if square < limit_sq:
            region = "中途相交或接触" if square == 0 else f"净距下界 {clearance:.9g} mm"
            label = "工件坐标：" if work_sq < drawing_sq else ""
            raise WorkbenchError(_PAIR_ERROR, f"{label}刻线 {i+1} 和刻线 {j+1}：{region}，不满足 {need!r} mm。")
        pairs.append({"entity_ids": [marks[i][0], marks[j][0]], "clearance_lower_bound_mm": clearance})
    return {
        "scope": "planar_design_only", "units": "mm", "minimum_mark_clearance_mm": minimum_mark_clearance_mm,
        "minimum_between_marks_mm": need, "mounting_wall_check": layout, "marks": evidence, "pairs": pairs,
        "work_mounting_wall_check": work_layout, "comparison": "exact_stored_coordinates_and_finite_segments",
    }
