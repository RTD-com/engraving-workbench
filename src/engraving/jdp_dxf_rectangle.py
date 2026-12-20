"""Compare one axis-aligned, genuinely rounded four-sided contour without fitting it."""

from dataclasses import dataclass
from math import degrees, dist, isfinite
from pathlib import Path

from .document import WorkbenchError
from .geometry import ArcSpan, Bounds, Line, Point, Polyline, bulge_span
from .jdp import _Composite, _Segment, _read_selected_composite
from .jdp_dxf_compare import _arc_deviations, _read_r12_shape, _validate_args

# Recognition tolerates limited source rounding, independent of the user's
# comparison threshold. Never apply those tolerances as a geometry correction.
_RECOGNITION_MM = 0.001
_SLOPE_LIMIT = 1e-5
_ANGLE_DEG = degrees(_SLOPE_LIMIT)
_MIN_SPAN_MM = 4 * _RECOGNITION_MM
_SIDES = ("bottom", "right", "top", "left")
_CORNERS = ("bottom_right", "top_right", "top_left", "bottom_left")


@dataclass(frozen=True, slots=True)
class _Rectangle:
    lines: dict[str, Line]
    corners: dict[str, ArcSpan]
    bounds: Bounds
    max_joint_gap_mm: float


def _bad(source: str, reason: str) -> WorkbenchError:
    return WorkbenchError("COMPARE_ROUNDED_RECTANGLE", f"{source}：{reason}")


def _ccw(span: ArcSpan) -> ArcSpan:
    return (span if span.sweep > 0
            else ArcSpan(span.center, span.radius, (span.start + span.sweep) % 360, -span.sweep))


def _from_dxf(geometry: object) -> _Composite:
    if not isinstance(geometry, Polyline) or not geometry.closed or len(geometry.vertices) != 8:
        raise _bad("DXF", "须为恰有八段、标记闭合的二维 POLYLINE。")
    return _Composite(True, tuple(
        _Segment(a.xy, b.xy, a.bulge, _ccw(span) if (span := bulge_span(a, b)) is not None else None)
        for a, b in geometry.segments()
    ))


def _recognize(source: str, shape: _Composite) -> _Rectangle:
    segments = shape.segments
    if not shape.closed or len(segments) != 8:
        raise _bad(source, "须为恰有八段、标记闭合的单个轮廓。")
    good = tuple(s.arc is not None for s in segments)
    if any(here == good[i - 1] for i, here in enumerate(good)):
        raise _bad(source, "须由四条有效直边与四条真圆弧交替组成。")
    points = [point for s in segments for point in (s.start, s.end)]
    gaps = [dist(s.end, segments[(i + 1) % 8].start) for i, s in enumerate(segments)]
    if any(not isfinite(value) for p in points for value in p) or not max(gaps) <= _RECOGNITION_MM:
        raise _bad(source, "段端点不连续；不能补线或吸附。")
    xs, ys = zip(*points)
    left, right, bottom, top = min(xs), max(xs), min(ys), max(ys)
    axes = ((1, bottom), (0, right), (1, top), (0, left))
    index_to_side = {}
    lines = {}
    forward = []
    shape_points: list[Point] = list(points)

    for index, s in enumerate(segments):
        if s.arc is not None:
            continue
        if s.bulge != 0:
            raise _bad(source, "不能将退化的带凸度顶点当作直线。")
        hits = [(name, axis) for name, (axis, target) in zip(_SIDES, axes, strict=True)
                if max(abs(s.start[axis] - target), abs(s.end[axis] - target)) <= _RECOGNITION_MM
                and abs(s.start[1 - axis] - s.end[1 - axis]) > _MIN_SPAN_MM
                and abs(s.start[axis] - s.end[axis])
                <= abs(s.start[1 - axis] - s.end[1 - axis]) * _SLOPE_LIMIT]
        if len(hits) != 1 or hits[0][0] in lines:
            raise _bad(source, "四条直边必须分别沿四个坐标轴侧边且不退化。")
        side, constant_axis = hits[0]
        a, b = sorted((s.start, s.end), key=lambda p: p[1 - constant_axis])
        lines[side] = Line(a, b)
        index_to_side[index] = side
        forward.append((s.start == a) == (side in ("bottom", "right")))

    corners = {}
    for index, s in enumerate(segments):
        span = s.arc
        if span is None:
            continue
        radius = span.radius
        values = (*span.center, radius, span.start, span.sweep)
        if (not all(map(isfinite, values)) or radius <= _MIN_SPAN_MM
                or abs(span.sweep - 90) > _ANGLE_DEG or s.bulge == 0):
            raise _bad(source, "角段必须是非退化的真 90° 圆弧。")
        adjacent = {index_to_side[(index - 1) % 8], index_to_side[(index + 1) % 8]}
        match = [i for i, side in enumerate(_SIDES) if adjacent == {side, _SIDES[(i + 1) % 4]}]
        if not match or _CORNERS[match[0]] in corners:
            raise _bad(source, "每个角弧必须连接两个相邻且唯一的侧边。")
        i = match[0]
        centers = ((right - radius, bottom + radius), (right - radius, top - radius),
                   (left + radius, top - radius), (left + radius, bottom + radius))
        cx, cy = centers[i]
        tangent_pairs = (((cx, bottom), (right, cy)), ((right, cy), (cx, top)),
                         ((cx, top), (left, cy)), ((left, cy), (cx, bottom)))
        ends = (span.at(span.start), span.at(span.start + span.sweep))
        start_difference = (span.start - (i - 1) * 90 + 180) % 360 - 180
        if (max(abs(start_difference), abs(start_difference + span.sweep - 90)) > _ANGLE_DEG
                or dist(span.center, centers[i]) > _RECOGNITION_MM
                or any(dist(p, q) > _RECOGNITION_MM for p, q in zip(ends, tangent_pairs[i], strict=True))
                or any(c + radius == c or c - radius == c for c in span.center)):
            raise _bad(source, "角弧中心、凸向或与侧边的切向不符。")
        corners[_CORNERS[i]] = span
        forward.append(s.bulge > 0)
        shape_points.extend(ends)
        shape_points.extend(span.at(a) for a in (0, 90, 180, 270) if span.includes(a))

    radii = [span.radius for span in corners.values()]
    if (len(corners) != 4 or max(radii) - min(radii) > _RECOGNITION_MM
            or min(right - left, top - bottom) - 2 * max(radii) <= _MIN_SPAN_MM
            or any(value != forward[0] for value in forward)):
        raise _bad(source, "四角须同半径、同绕向且保留有效直边。")
    xs, ys = zip(*shape_points)
    bounds = Bounds(min(xs), min(ys), max(xs), max(ys))
    if not all(map(isfinite, bounds.as_dict().values())):
        raise _bad(source, "轮廓尺寸超出可表示范围。")
    return _Rectangle(lines, corners, bounds, max(gaps))


def compare_jdp_dxf_rounded_rectangle(
    jdp_path: Path, dxf_path: Path, *, jdp_layer: str, dxf_layer: str, tolerance_mm: float,
    dxf_source_unit: str | None = None,
    jdp_snapshot: bytes | None = None, dxf_snapshot: bytes | None = None,
) -> dict:
    """Report the maximum bound across four matched lines and four matched CCW arcs."""
    _validate_args(jdp_layer, dxf_layer, tolerance_mm, dxf_source_unit)
    jdp = _recognize("JDP", _read_selected_composite(jdp_path, jdp_layer, snapshot=jdp_snapshot))
    dxf_shape, unit_evidence = _read_r12_shape(dxf_path, dxf_layer, dxf_source_unit,
                                               allow_arc=True, allow_polyline=True, snapshot=dxf_snapshot)
    dxf = _recognize("DXF", _from_dxf(dxf_shape))
    details = []
    try:
        for side, corner in zip(_SIDES, _CORNERS, strict=True):
            a, b = jdp.lines[side], dxf.lines[side]
            ends_a, ends_b = (a.start, a.end), (b.start, b.end)
            distances = [dist(p, q) for p, q in zip(ends_a, ends_b, strict=True)]
            details.append(dict(segment=side, kind="line", deviation_bound_mm=max(distances),
                                endpoint_deviations_mm=distances,
                                jdp_endpoints_mm=list(map(list, ends_a)),
                                dxf_endpoints_mm=list(map(list, ends_b))))
            bound, curve = _arc_deviations(jdp.corners[corner], dxf.corners[corner])
            details.append(dict(segment=corner, kind="arc", deviation_bound_mm=bound, **curve))
        bound = max(row["deviation_bound_mm"] for row in details)
        if not all(isfinite(value) for row in details
                   for value in [row["deviation_bound_mm"], *row["endpoint_deviations_mm"]]):
            raise OverflowError
    except OverflowError as error:
        raise _bad("对照", "轮廓偏差超出可表示范围。") from error
    within = bound <= tolerance_mm
    return dict(status="within_tolerance" if within else "outside_tolerance", within_tolerance=within,
                scope="selected_rounded_rectangle_geometry_only", kind="rounded_rectangle", units="mm",
                tolerance_mm=float(tolerance_mm), deviation_bound_mm=bound,
                dxf_source_unit_evidence=unit_evidence, jdp_layer=jdp_layer, dxf_layer=dxf_layer,
                shape_recognition_mm=_RECOGNITION_MM, shape_recognition_deg=_ANGLE_DEG,
                jdp_bounds_mm=jdp.bounds.as_dict(), dxf_bounds_mm=dxf.bounds.as_dict(),
                jdp_max_joint_gap_mm=jdp.max_joint_gap_mm, dxf_max_joint_gap_mm=dxf.max_joint_gap_mm,
                segments=details)
