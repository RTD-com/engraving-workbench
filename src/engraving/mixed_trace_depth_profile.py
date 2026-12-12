"""Read-only depth geometry of one open line–bulge arc–line polyline."""

from bisect import bisect_right
from fractions import Fraction
from itertools import combinations, pairwise
from math import dist, fsum

from .arc_depth_profile import MIN_SWEEP_DEG
from .document import WorkbenchError
from .geometry import Point, Polyline, Vertex
from .line_depth_profile import MAX_GEOMETRY_MM, MIN_SPACING_MM, _check_spacing, _depth_at, _number, _profile_inputs, _xy
from .polyline_depth_profile import _segments_meet, _turn
from .segments import Segment, segments_of


_ERROR = "INVALID_DEPTH_PROFILE_MIXED_TRACE"


def _require_simple(points: list[Point], bulge: float) -> None:
    """Prove topology on the represented coordinates; no sampling or angle rounding."""
    a, b, c, d = [(Fraction(x), Fraction(y)) for x, y in points]
    if _segments_meet(a, b, c, d):
        raise WorkbenchError(_ERROR, "两条非相邻直段相交、接触或重叠。")

    # Exact form of bulge_span's supporting circle. The known common
    # endpoint J is one root of |J + t(D-J) - O|² = |J-O|².
    # Cancelling t gives the other root without subtracting nearly equal
    # radii or trying to classify the shared join as a second intersection.
    q = Fraction(bulge)
    bx, by = c[0] - b[0], c[1] - b[1]
    offset = (1 / q - q) / 4
    ox, oy = (b[0] + c[0]) / 2 - by * offset, (b[1] + c[1]) / 2 + bx * offset
    chord_sq = bx**2 + by**2
    gap_sq = Fraction(MIN_SPACING_MM)**2
    for joint, outer in ((b, a), (c, d)):
        jx, jy = joint
        dx, dy = outer[0] - jx, outer[1] - jy
        leg_sq = dx**2 + dy**2
        root = -2 * ((jx - ox) * dx + (jy - oy) * dy) / leg_sq
        if root**2 * leg_sq <= gap_sq:
            raise WorkbenchError(_ERROR, "直弧接头相切，或额外圆交点太靠近接头。")
        if root < 0 or (root > 1 and (root - 1)**2 * leg_sq > gap_sq):
            continue
        # For either a minor or major arc, the chosen side of its chord
        # is opposite the bulge sign. The chord's endpoints are ambiguous
        # at this margin; conservatively reject a second root near either.
        candidate = (jx + root * dx, jy + root * dy)
        side = _turn(b, c, candidate)
        if side * q > 0 and side**2 > gap_sq * chord_sq:
            continue
        raise WorkbenchError(_ERROR, "直段与选定圆弧存在额外相交，或交点边界不确定。")


def _validate_arc_segment(segment: Segment, endpoints: list[Point], *, error_code: str = _ERROR) -> None:
    span = segment.arc
    if (span is None or not MIN_SWEEP_DEG <= abs(span.sweep) <= 360 - MIN_SWEEP_DEG
            or not MIN_SPACING_MM <= span.radius <= MAX_GEOMETRY_MM or segment.length < MIN_SPACING_MM):
        raise WorkbenchError(error_code, "圆弧扫角、半径或真实弧长超出可复核范围。")
    _xy(span.center, "圆弧中心")
    ends = (span.at(span.start), span.at(span.start + span.sweep))
    if any(dist(x, y) > MIN_SPACING_MM / 16 for x, y in zip(ends, endpoints, strict=True)):
        raise WorkbenchError(error_code, "真弧端点无法准确重建源接头。")
    for point in (*ends, *(span.at(deg) for deg in (0, 90, 180, 270) if span.includes(deg))):
        _xy(point, "圆弧范围")


def _checked(geometry: Polyline) -> tuple[list[Point], float, tuple[Segment, ...]]:
    if not isinstance(geometry, Polyline) or geometry.closed or len(geometry.vertices) != 4:
        raise WorkbenchError("UNSUPPORTED_DEPTH_PROFILE_GEOMETRY", "需要恰四个顶点的开放直线—圆弧—直线。")
    points = [_xy(v.xy, f"源顶点 {i}") for i, v in enumerate(geometry.vertices)]
    bulges = [_number(v.bulge, -1e9, 1e9, f"源顶点 {i} 凸度") for i, v in enumerate(geometry.vertices)]
    if any(bulges[i] != 0 for i in (0, 2, 3)) or bulges[1] == 0:
        raise WorkbenchError("UNSUPPORTED_DEPTH_PROFILE_GEOMETRY", "只有索引 1 可有非零凸度，末顶点凸度须为零。")
    if any(dist(a, b) < MIN_SPACING_MM for a, b in combinations(points, 2)):
        raise WorkbenchError(_ERROR, "源点重复或过近。")
    trace = Polyline(tuple(Vertex(*p, q) for p, q in zip(points, bulges, strict=True)))
    first, middle, last = pieces = segments_of(trace)
    if first.arc is not None or last.arc is not None:
        raise WorkbenchError(_ERROR, "圆弧扫角、半径或真实弧长超出可复核范围。")
    _validate_arc_segment(middle, points[1:3])
    _require_simple(points, bulges[1])
    return points, bulges[1], pieces


def inspect_mixed_trace(geometry: Polyline, *, work_origin_mm: Point, anchors: list[dict],
                        sample_fractions: list[float] | None = None) -> dict:
    points, bulge, pieces = _checked(geometry)
    return _inspect_checked_chain(points, pieces, scope="offline_mixed_trace_engraving_depth_geometry_only",
                                  source_arcs={"source_arc_bulge": bulge},
                                  work_origin_mm=work_origin_mm, anchors=anchors, sample_fractions=sample_fractions)


def _inspect_checked_chain(points: list[Point], pieces: tuple[Segment, ...], *, scope: str, source_arcs: dict,
                           work_origin_mm: Point, anchors: list[dict], sample_fractions: list[float] | None) -> dict:
    """Interpolate only geometry already checked for reliable source order and topology."""
    origin = _xy(work_origin_mm, "工件原点")
    lengths = [p.length for p in pieces]
    prefixes = [fsum(lengths[:i]) for i in range(len(points))]
    length = prefixes[-1]
    vertices = [n / length for n in prefixes]
    fractions, depths, samples = _profile_inputs(anchors, sample_fractions, length)
    vertex_idx = {t: i for i, t in enumerate(vertices)}
    anchor_idx = {t: i for i, t in enumerate(fractions)}
    boundaries = sorted(vertex_idx.keys() | anchor_idx.keys())
    _check_spacing(vertices, length, "源顶点")
    _check_spacing(boundaries, length, "源顶点与锚点")

    def work(point: Point) -> list[float]:
        return [point[0] - origin[0], point[1] - origin[1]]

    def piece_index(t: float) -> int:
        return bisect_right(vertices, t) - 1

    def local(t: float, i: int) -> float:
        return (t - vertices[i]) / (vertices[i + 1] - vertices[i])

    def location(t: float) -> dict:
        v = vertex_idx.get(t)
        if v is None:
            i = piece_index(t)
            point, distance = pieces[i].at(local(t, i)), length * t
        else:
            point, distance = points[v], prefixes[v]
        return {"fraction": t, "distance_mm": distance, "work_xy_mm": work(point),
                "depth_mm": _depth_at(t, fractions, depths),
                "source_vertex_index": v, "anchor_index": anchor_idx.get(t)}

    locations = {t: location(t) for t in boundaries}
    sections = []
    for n, (a, b) in enumerate(pairwise(boundaries)):
        i = piece_index(a)
        span = pieces[i].arc
        section = {"segment_index": n, "source_segment_index": i, "geometry_kind": "arc" if span else "line",
                   "start": locations[a], "end": locations[b]}
        if span:
            start, end = (span.start + local(t, i) * span.sweep for t in (a, b))
            section["arc"] = {"center_mm": work(span.center), "radius_mm": span.radius, "start_deg": start,
                              "end_unwrapped_deg": end, "sweep_deg": end - start}
        sections.append(section)

    return {
        "scope": scope,
        "units": "mm", "profile_interpolation": "piecewise_linear",
        "depth_reference": "nonnegative_below_surface", "direction": "source_vertex_order",
        "source_vertices_mm": [list(p) for p in points], **source_arcs,
        "work_origin_mm": list(origin), "total_length_mm": length,
        "min_depth_mm": min(depths), "max_depth_mm": max(depths),
        "anchors": [locations[t] for t in fractions], "source_vertices": [locations[t] for t in vertices],
        "segments": sections, "samples": [locations[t] if t in locations else location(t) for t in samples],
        "machine_acceptance": "not_assessed",
    }
