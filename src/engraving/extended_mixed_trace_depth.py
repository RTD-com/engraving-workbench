"""Read-only geometry of one four-segment, one-arc open engraving trace."""

from fractions import Fraction
from itertools import combinations
from math import dist

from .document import WorkbenchError
from .geometry import Point, Polyline
from .line_depth_profile import MIN_SPACING_MM, _number, _xy
from .mixed_trace_depth_profile import _checked, _inspect_checked_chain, _require_simple
from .polyline_depth_profile import ExactPoint, _segments_meet, _turn
from .segments import Segment


_ERROR = "INVALID_DEPTH_PROFILE_EXTENDED_MIXED_TRACE"
_SCOPE = "offline_four_segment_mixed_trace_depth_geometry_only"
_MIN_TURN_SIN = Fraction(1, 10**9)
_CLEARANCE_SQ = Fraction(MIN_SPACING_MM)**2


def _difference(a: ExactPoint, b: ExactPoint) -> ExactPoint:
    return a[0]-b[0], a[1]-b[1]


def _dot(a: ExactPoint, b: ExactPoint) -> Fraction:
    return a[0]*b[0] + a[1]*b[1]


def _norm_sq(a: ExactPoint) -> Fraction:
    return _dot(a, a)


def _point_segment_distance_sq(point: ExactPoint, start: ExactPoint, end: ExactPoint) -> Fraction:
    leg, delta = _difference(end, start), _difference(point, start)
    length_sq = _norm_sq(leg)
    projection = _dot(leg, delta)
    if projection <= 0:
        return _norm_sq(delta)
    if projection >= length_sq:
        return _norm_sq(_difference(point, end))
    return _norm_sq(delta) - projection**2 / length_sq


def _check_extra_leg(points: list[Point], bulge: float) -> None:
    """Check the normalized line–arc–line–line without reordering the report."""
    a, b, c, d, e = [(Fraction(x), Fraction(y)) for x, y in points]
    cd_sq, de_sq = _norm_sq(_difference(d, c)), _norm_sq(_difference(e, d))
    turn = _turn(c, d, e)
    if turn**2 <= _MIN_TURN_SIN**2 * cd_sq * de_sq:
        raise WorkbenchError(_ERROR, "最后一处直段接头折回、重叠或近乎共线，无法区分。")

    if (_segments_meet(a, b, d, e)
            or min(_point_segment_distance_sq(a, d, e), _point_segment_distance_sq(b, d, e),
                   _point_segment_distance_sq(d, a, b), _point_segment_distance_sq(e, a, b)) <= _CLEARANCE_SQ):
        raise WorkbenchError(_ERROR, "新增直段与非相邻首直段相交、接触或过近。")

    q = Fraction(bulge)
    chord_x, chord_y = _difference(c, b)
    offset = (1/q-q)/4
    center = ((b[0]+c[0])/2-chord_y*offset, (b[1]+c[1])/2+chord_x*offset)
    radius_sq = _norm_sq(_difference(b, center))
    distance_sq = _point_segment_distance_sq(center, d, e)
    # Prove d_min > radius + clearance using squares only. Keeping the
    # extra leg outside the ENTIRE support disk is deliberately conservative.
    excess = distance_sq - radius_sq - _CLEARANCE_SQ
    if excess <= 0 or excess**2 <= 4*radius_sq*_CLEARANCE_SQ:
        raise WorkbenchError(_ERROR, "新增直段接近、进入或穿过圆弧的支持圆，未通过保守间隙检查。")


def _checked_extended_mixed_trace(geometry: Polyline, *, work_origin_mm: Point = (0, 0)) -> tuple[list[Point], float, tuple[Segment, ...], int]:
    if not isinstance(geometry, Polyline) or geometry.closed or len(geometry.vertices) != 5:
        raise WorkbenchError("UNSUPPORTED_DEPTH_PROFILE_GEOMETRY",
                             "需要恰五个顶点的开放直线—圆弧—直线—直线或其整链反向。")
    points = [_xy(v.xy, f"源顶点 {i}") for i, v in enumerate(geometry.vertices)]
    bulges = [_number(v.bulge, -1e9, 1e9, f"源顶点 {i} 凸度") for i, v in enumerate(geometry.vertices)]
    positions = [i for i, b in enumerate(bulges) if b != 0]
    if positions not in ([1], [2]):
        raise WorkbenchError("UNSUPPORTED_DEPTH_PROFILE_GEOMETRY",
                             "只容许索引 1 或索引 2 有一个非零凸度；末顶点的凸度必须为零。")
    if any(dist(a, b) < MIN_SPACING_MM for a, b in combinations(points, 2)):
        raise WorkbenchError(_ERROR, "源点重复、首尾实际闭合或点过近。")
    arc_index, = positions
    group_start = arc_index - 1
    # When source order is reversed its final three segments still hold a
    # line–arc–line. Reuse the original checks and segments in source order.
    _, bulge, triple = _checked(Polyline(geometry.vertices[group_start:group_start+4]))
    if arc_index == 1:
        _check_extra_leg(points, bulge)
        pieces = (*triple, Segment(points[3], points[4]))
    else:
        _check_extra_leg(points[::-1], -bulge)
        pieces = (Segment(points[0], points[1]), *triple)
    # Recheck the actual rounded work vertices: a small turn at the extra
    # leg can become an overlap even though neither segment loses length.
    ox, oy = _xy(work_origin_mm, "工件原点")
    if ox or oy:
        work = [(x-ox, y-oy) for x, y in points]
        if any(dist(a, b) < MIN_SPACING_MM for a, b in combinations(work, 2)):
            raise WorkbenchError(_ERROR, "工件坐标：点重复或过近。")
        try:
            _require_simple(work[group_start:group_start+4], bulge)
            if arc_index == 1:
                _check_extra_leg(work, bulge)
            else:
                _check_extra_leg(work[::-1], -bulge)
        except WorkbenchError as error:
            raise WorkbenchError(_ERROR, f"工件坐标：{error}") from error
    return points, bulge, pieces, arc_index


def inspect_extended_mixed_trace(geometry: Polyline, *, work_origin_mm: Point, anchors: list[dict],
                                 sample_fractions: list[float] | None = None) -> dict:
    points, bulge, pieces, arc_index = _checked_extended_mixed_trace(geometry, work_origin_mm=work_origin_mm)
    result = _inspect_checked_chain(points, pieces, scope=_SCOPE, work_origin_mm=work_origin_mm,
                                    source_arcs={"source_arc_bulge": bulge},
                                    anchors=anchors, sample_fractions=sample_fractions)
    return {**result, "source_arc_segment_index": arc_index}
