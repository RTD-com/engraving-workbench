"""A continuous, simple straight-segment plaque engraving in stored order."""

from fractions import Fraction
from itertools import pairwise

from .capsule_job_preview import _require_resolvable, plaque_clearance
from .capsule_multiline_preview import _orientation, _segment_square
from .document import WorkbenchError
from .geometry import Circle, Line, Point, Polyline
from .line_depth_profile import _xy


_GEOMETRY = "UNSUPPORTED_CAPSULE_MARK_POLYLINE"
_TOPOLOGY = "CAPSULE_MARK_POLYLINE_NOT_SIMPLE"
MAX_MARK_EDGES = 6


def _check_topology(points: list[Point], label: str) -> None:
    exact = [(Fraction(x), Fraction(y)) for x,y in points]
    edges = list(pairwise(exact))
    for i, ((a,b), (_,d)) in enumerate(pairwise(edges),1):
        dot = (a[0]-b[0])*(d[0]-b[0]) + (a[1]-b[1])*(d[1]-b[1])
        if _orientation(a,b,d) == 0 and dot > 0:
            raise WorkbenchError(_TOPOLOGY, f"{label}第 {i}、{i+1} 段回折或重叠。")
    for i,(a,b) in enumerate(edges):
        for j in range(i+2,len(edges)):
            if _segment_square(a,b,*edges[j]) == 0:
                raise WorkbenchError(_TOPOLOGY, f"{label}第 {i+1}、{j+1} 段相交、接触或重叠。")


def _open_segments(trace: Polyline, origin: Point) -> tuple[list[Point], list[Point]]:
    if (not isinstance(trace, Polyline) or trace.closed or not 3 <= len(trace.vertices) <= MAX_MARK_EDGES+1
            or any(v.bulge != 0 for v in trace.vertices)):
        raise WorkbenchError(_GEOMETRY, "仅接受 2 至 6 段、无弧、开放的直段折线。")
    points = [_xy(vertex.xy, f"刻纹顶点 {i}") for i,vertex in enumerate(trace.vertices,1)]
    work = [(x-origin[0], y-origin[1]) for x,y in points]
    for i, ((a,b),(c,d)) in enumerate(zip(pairwise(points),pairwise(work),strict=True),1):
        try:
            _require_resolvable(a,b)
            _require_resolvable(c,d)
        except WorkbenchError as error:
            raise WorkbenchError(_GEOMETRY, f"第 {i} 段：{error}") from error
    _check_topology(points,"图纸坐标")
    _check_topology(work,"工件坐标")
    return points,work


def plaque_polyline_clearance(
    outline: Polyline, holes: tuple[Circle,Circle], trace: Polyline, hole_ids: tuple[str,str],
    *, mark_diameter_mm: float, work_origin_mm, minimum_wall_mm: float, minimum_mark_clearance_mm: float,
) -> dict:
    origin = _xy(work_origin_mm,"共用工件原点")
    points,work = _open_segments(trace,origin)
    evidence = []
    wall = work_wall = None
    for i,(a,b) in enumerate(pairwise(points),1):
        try:
            proof = plaque_clearance(
                outline, holes, Line(a,b), mark_diameter_mm=mark_diameter_mm, work_origin_mm=origin,
                minimum_wall_mm=minimum_wall_mm, minimum_mark_clearance_mm=minimum_mark_clearance_mm,
            )
        except WorkbenchError as error:
            raise WorkbenchError(error.code, f"刻纹第 {i} 段：{error}") from error
        wall = proof["mounting_wall_check"]
        work_wall = proof["work_mounting_wall_check"]
        evidence.append({
            "segment_index": i, "outer_clearance_lower_bound_mm": proof["outer_clearance_lower_bound_mm"],
            "hole_clearances": [{"entity_id": h, **r} for h,r in zip(hole_ids,proof["hole_clearances"],strict=True)],
        })
    return {
        "scope": "planar_design_only", "units": "mm", "minimum_mark_clearance_mm": minimum_mark_clearance_mm,
        "mounting_wall_check": wall, "segments": evidence, "source_order": "stored_vertices",
        "drawing_vertices_mm": [list(p) for p in points], "work_vertices_mm": [list(p) for p in work],
        "work_mounting_wall_check": work_wall, "comparison": "exact_stored_coordinates_and_finite_segments",
    }
