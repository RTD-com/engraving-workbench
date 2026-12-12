"""Read-only depth profile of one simple, straight-segment open polyline."""

from bisect import bisect_right
from fractions import Fraction
from itertools import combinations, pairwise
from math import dist, fsum

from .document import WorkbenchError
from .geometry import Point, Polyline
from .line_depth_profile import MIN_SPACING_MM, _check_spacing, _depth_at, _profile_inputs, _xy


MAX_DEPTH_POLYLINE_VERTICES = 32
_GEOMETRY_ERROR = "INVALID_DEPTH_PROFILE_POLYLINE"
type ExactPoint = tuple[Fraction, Fraction]


def _turn(a: ExactPoint, b: ExactPoint, c: ExactPoint) -> Fraction:
    return (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])


def _inside_box(a: ExactPoint, b: ExactPoint, p: ExactPoint) -> bool:
    return all(min(q, r) <= t <= max(q, r) for q, r, t in zip(a, b, p, strict=True))


def _segments_meet(a: ExactPoint, b: ExactPoint, c: ExactPoint, d: ExactPoint) -> bool:
    ab_c, ab_d = _turn(a, b, c), _turn(a, b, d)
    cd_a, cd_b = _turn(c, d, a), _turn(c, d, b)
    if ab_c * ab_d < 0 and cd_a * cd_b < 0:
        return True
    return (ab_c == 0 and _inside_box(a, b, c) or ab_d == 0 and _inside_box(a, b, d)
            or cd_a == 0 and _inside_box(c, d, a) or cd_b == 0 and _inside_box(c, d, b))


def _validate_topology(points: list[Point]) -> None:
    if any(dist(a, b) < MIN_SPACING_MM for a, b in combinations(points, 2)):
        raise WorkbenchError(_GEOMETRY_ERROR, "源点重复、首尾实际闭合，或源点过近而不能分辨。")
    # Exact predicates for the represented coordinates prevent cancellation
    # on narrow turns. The size cap bounds the pairwise scan.
    exact = [(Fraction(x), Fraction(y)) for x, y in points]
    edges = list(pairwise(exact))
    for i, ((a, b), (c, d)) in enumerate(pairwise(edges)):
        ray_dot = (a[0] - b[0]) * (d[0] - c[0]) + (a[1] - b[1]) * (d[1] - c[1])
        if _turn(a, b, d) == 0 and ray_dot > 0:
            raise WorkbenchError(_GEOMETRY_ERROR, f"源直段 {i}、{i+1} 回折重叠。")
    for i, (a, b) in enumerate(edges):
        for j in range(i + 2, len(edges)):
            if _segments_meet(a, b, *edges[j]):
                raise WorkbenchError(_GEOMETRY_ERROR, f"非相邻源直段 {i}、{j} 自交、相切或重叠。")


def inspect_polyline(polyline: Polyline, *, work_origin_mm: Point, anchors: list[dict],
                     sample_fractions: list[float] | None = None) -> dict:
    if not isinstance(polyline, Polyline) or polyline.closed:
        raise WorkbenchError("UNSUPPORTED_DEPTH_PROFILE_GEOMETRY", "折线变深剖面只支持开放直段多段线。")
    if not 3 <= len(polyline.vertices) <= MAX_DEPTH_POLYLINE_VERTICES:
        raise WorkbenchError(_GEOMETRY_ERROR, f"多段线需要 3 至 {MAX_DEPTH_POLYLINE_VERTICES} 个顶点。")
    if any(v.bulge != 0 for v in polyline.vertices):
        raise WorkbenchError("UNSUPPORTED_DEPTH_PROFILE_GEOMETRY", "不近似弧段或带非零凸度的顶点。")
    points = [_xy(v.xy, f"源顶点 {i}") for i, v in enumerate(polyline.vertices)]
    origin = _xy(work_origin_mm, "工件原点")
    _validate_topology(points)
    distances = [dist(a, b) for a, b in pairwise(points)]
    prefixes = [fsum(distances[:i]) for i in range(len(points))]
    length = prefixes[-1]
    vertex_fractions = [x / length for x in prefixes]
    anchor_fractions, depths, samples = _profile_inputs(anchors, sample_fractions, length)
    vertex_index = {t: i for i, t in enumerate(vertex_fractions)}
    anchor_index = {t: i for i, t in enumerate(anchor_fractions)}
    # Collapse only exact shared locations. If a vertex or an anchor is
    # almost coincident instead, reject rather than snap or drop either.
    boundaries = sorted(vertex_index.keys() | anchor_index.keys())
    _check_spacing(vertex_fractions, length, "源顶点")
    _check_spacing(boundaries, length, "源顶点与锚点")
    work_points = [(x - origin[0], y - origin[1]) for x, y in points]

    def source_segment(t: float) -> int:
        # Used only for strict interior points and left segment boundaries.
        return bisect_right(vertex_fractions, t) - 1

    def location(t: float) -> dict:
        v = vertex_index.get(t)
        if v is not None:
            xy, distance = work_points[v], prefixes[v]
        else:
            i = source_segment(t)
            first, last = vertex_fractions[i:i+2]
            local = (t - first) / (last - first)
            a, b = work_points[i:i+2]
            xy = tuple(q + local * (r - q) for q, r in zip(a, b, strict=True))
            distance = t * length
        return {"fraction": t, "distance_mm": distance, "work_xy_mm": list(xy),
                "depth_mm": _depth_at(t, anchor_fractions, depths),
                "source_vertex_index": v, "anchor_index": anchor_index.get(t)}

    locations = {t: location(t) for t in boundaries}
    return {
        "scope": "offline_polyline_engraving_depth_geometry_only",
        "units": "mm", "profile_interpolation": "piecewise_linear",
        "depth_reference": "nonnegative_below_surface", "direction": "source_vertex_order",
        "source_vertices_mm": [list(p) for p in points], "work_origin_mm": list(origin),
        "total_length_mm": length, "min_depth_mm": min(depths), "max_depth_mm": max(depths),
        "anchors": [locations[t] for t in anchor_fractions],
        "source_vertices": [locations[t] for t in vertex_fractions],
        "segments": [{"segment_index": i, "source_segment_index": source_segment(a),
                      "start": locations[a], "end": locations[b]}
                     for i, (a, b) in enumerate(pairwise(boundaries))],
        "samples": [locations[t] if t in locations else location(t) for t in samples],
        "machine_acceptance": "not_assessed",
    }
