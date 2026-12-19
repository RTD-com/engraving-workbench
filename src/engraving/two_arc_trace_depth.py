"""Read-only depth geometry of an open arc–line–arc with clearly separated disks."""

from fractions import Fraction
from itertools import combinations
from math import dist

from .document import WorkbenchError
from .geometry import Point, Polyline, Vertex
from .line_depth_profile import MIN_SPACING_MM, _number, _xy
from .mixed_trace_depth_profile import _inspect_checked_chain, _validate_arc_segment
from .polyline_depth_profile import ExactPoint
from .segments import segments_of


_ERROR = "INVALID_DEPTH_PROFILE_TWO_ARC_TRACE"
_SCOPE = "offline_two_arc_trace_depth_geometry_only"
_GAP = Fraction(MIN_SPACING_MM)


def _support(a: ExactPoint, b: ExactPoint, bulge: float) -> tuple[ExactPoint, Fraction]:
    q = Fraction(bulge)
    offset = (1 / q - q) / 4
    dx, dy = b[0] - a[0], b[1] - a[1]
    center = ((a[0] + b[0]) / 2 - dy * offset, (a[1] + b[1]) / 2 + dx * offset)
    return center, (a[0] - center[0])**2 + (a[1] - center[1])**2


def _axis_clearance(a: tuple[ExactPoint, Fraction], b: tuple[ExactPoint, Fraction]) -> bool:
    first, r_sq = a
    second, s_sq = b
    # Prove |axis delta| > r + s + gap without rounding a square root.
    for x, y in zip(first, second, strict=True):
        free = abs(x - y) - _GAP
        if free > 0:
            residual = free**2 - r_sq - s_sq
            if residual > 0 and residual**2 > 4 * r_sq * s_sq:
                return True
    return False


def _prove_topology(points: list[Point], bulges: list[float]) -> None:
    a, b, c, d = [(Fraction(x), Fraction(y)) for x, y in points]
    first, second = _support(a, b, bulges[0]), _support(c, d, bulges[2])
    if not _axis_clearance(first, second):
        raise WorkbenchError(_ERROR, "无法证明两个支持圆盘沿 X 或 Y 有足够间隙。")
    bridge_sq = (b[0] - c[0])**2 + (b[1] - c[1])**2
    for i, (join, other, (center, _)) in enumerate(((b, c, first), (c, b, second)), 1):
        dot = sum((j-o)*(t-j) for j, t, o in zip(join, other, center, strict=True))
        # Exact squared circle distance grows along that ray if the
        # radial projection is positive at the join. Keep a gap from
        # tangency by requiring the projected radial length > gap.
        if dot <= 0 or dot**2 <= _GAP**2 * bridge_sq:
            raise WorkbenchError(_ERROR, f"第 {i} 个接头的中间直段未明确背离所属圆盘，可能相切或穿入。")


def _checked_two_arc_trace(geometry: Polyline, *, work_origin_mm: Point = (0, 0)):
    if not isinstance(geometry, Polyline) or geometry.closed or len(geometry.vertices) != 4:
        raise WorkbenchError("UNSUPPORTED_DEPTH_PROFILE_GEOMETRY", "需要恰四个顶点的开放真弧—直线—真弧。")
    points = [_xy(v.xy, f"源顶点 {i}") for i, v in enumerate(geometry.vertices)]
    bulges = [_number(v.bulge, -1e9, 1e9, f"源顶点 {i} 凸度") for i, v in enumerate(geometry.vertices)]
    if not bulges[0] or not bulges[2] or bulges[1] or bulges[3]:
        raise WorkbenchError("UNSUPPORTED_DEPTH_PROFILE_GEOMETRY",
                             "仅索引 0、2 必须有非零凸度；直段及末顶点凸度必须为零。")
    if any(dist(a, b) < MIN_SPACING_MM for a, b in combinations(points, 2)):
        raise WorkbenchError(_ERROR, "源点重复、首尾实际闭合或点过近。")
    trace = Polyline(tuple(Vertex(*p, q) for p, q in zip(points, bulges, strict=True)))
    first, bridge, second = pieces = segments_of(trace)
    if bridge.arc is not None or bridge.length < MIN_SPACING_MM:
        raise WorkbenchError(_ERROR, "中间直段退化。")
    _validate_arc_segment(first, points[:2], error_code=_ERROR)
    _validate_arc_segment(second, points[2:], error_code=_ERROR)
    _prove_topology(points, bulges)
    # The bridge and support disks must still be separated after the
    # same floating-point translation used in the depth view and audit.
    ox, oy = _xy(work_origin_mm, "工件原点")
    if ox or oy:
        work = [(x-ox, y-oy) for x, y in points]
        if any(dist(a, b) < MIN_SPACING_MM for a, b in combinations(work, 2)):
            raise WorkbenchError(_ERROR, "工件坐标：点重复或过近。")
        try:
            _prove_topology(work, bulges)
        except WorkbenchError as error:
            raise WorkbenchError(_ERROR, f"工件坐标：{error}") from error
    return points, bulges, pieces


def inspect_two_arc_trace(geometry: Polyline, *, work_origin_mm: Point, anchors: list[dict],
                          sample_fractions: list[float] | None = None) -> dict:
    points, bulges, pieces = _checked_two_arc_trace(geometry, work_origin_mm=work_origin_mm)
    return _inspect_checked_chain(
        points, pieces, scope=_SCOPE, work_origin_mm=work_origin_mm, anchors=anchors, sample_fractions=sample_fractions,
        source_arcs={"source_arc_bulges": [{"source_segment_index": i, "bulge": bulges[i]} for i in (0, 2)],
                     "topology_verification": "axis_separated_support_disks_outward_bridge"},
    )
