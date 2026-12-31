"""Analytic planar constructions used by desktop tools and the MCP bridge."""

from collections.abc import Callable
from dataclasses import replace
from math import asin, degrees, dist, fsum, hypot, radians, sqrt, tan, ulp

from .geometry import (
    Arc, ArcSpan, Circle, Geometry, Line, Point, Polyline, Vertex, arc_span, bounds_of, bulge_span, number, point, positive_radius,
)
from .drawing_curves import spline_shape
from .segments import (
    EPSILON, Segment, angle_at, arc_through, cross, dot, intersections, polyline_from_segments, segments_of, subtract,
)

type ReferenceGeometry = Line | Arc | Circle
type ReferenceLookup = Callable[[object], ReferenceGeometry]


def add(a: Point, b: Point) -> Point:
    return (a[0] + b[0], a[1] + b[1])


def scale(vector: Point, amount: float) -> Point:
    return (vector[0] * amount, vector[1] * amount)


def normal(vector: Point) -> Point:
    return (-vector[1], vector[0])


def unit(vector: Point) -> Point:
    length = hypot(*vector)
    if not length:
        raise ValueError("几何方向需要两个不同的点。")
    return (vector[0] / length, vector[1] / length)


def direction(angle: float) -> Point:
    return ArcSpan((0.0, 0.0), 1.0, 0.0, 360.0).at(angle)


def finite_line(start: Point, end: Point) -> Line:
    start, end = point(start), point(end)
    if start == end:
        raise ValueError("直线长度必须大于零。")
    return Line(start, end)


def rounded_rectangle(lower_left_mm, width_mm, height_mm, radius_mm) -> Polyline:
    """Counterclockwise outline; each quarter-circle is an analytic bulge."""
    x, y = point(lower_left_mm)
    width, height, r = number(width_mm), number(height_mm), positive_radius(radius_mm)
    if r >= min(width, height) / 2:
        raise ValueError("圆角半径须小于矩形短边的一半。")
    right, top = point((x + width, y + height))
    x0, x1 = x + r, right - r
    y0, y1 = y + r, top - r
    # The eight joins must remain distinct in the recorded coordinates.
    if min(x0 - x, x1 - x0, right - x1, y0 - y, y1 - y0, top - y1) <= EPSILON:
        raise ValueError("圆角或边太短，无法在当前坐标下保留有效线段。")
    # Distinct vertices can still be rounded to different X and Y corner offsets.
    offsets = (x0 - x, right - x1, y0 - y, top - y1)
    if (abs(right - x - width) > EPSILON or abs(top - y - height) > EPSILON
            or any(abs(offset - r) > EPSILON for offset in offsets)):
        raise ValueError("当前坐标精度不足以保留矩形尺寸或圆角半径。")
    arc = tan(radians(90) / 4)
    outline = Polyline((
        Vertex(x0, y), Vertex(x1, y, arc),
        Vertex(right, y0), Vertex(right, y1, arc),
        Vertex(x1, top), Vertex(x0, top, arc),
        Vertex(x, y1), Vertex(x, y0, arc),
    ), True)
    centers = ((x1, y0), (x1, y1), (x0, y1), (x0, y0))
    corners = ((a, b) for a, b in outline.segments() if a.bulge)
    for (a, b), center in zip(corners, centers, strict=True):
        span = bulge_span(a, b)
        if span is None or not (dist(span.center, center) <= EPSILON and abs(span.radius - r) <= EPSILON):
            raise ValueError("当前坐标精度不足以保留相切圆角。")
    return outline


_CAPSULE_COORD_LIMIT_MM = 1_000_000
_CAPSULE_MIN_FEATURE_MM = 1e-6


def capsule_outline(lower_left_mm, width_mm, height_mm) -> Polyline:
    """A CCW closed axis-aligned outline with two diameter-defined semicircles."""
    x, y = point(lower_left_mm)
    w, h = number(width_mm), number(height_mm)
    if w <= 0 or h <= 0:
        raise ValueError("长圆的宽度和高度必须大于零。")
    if w == h:
        raise ValueError("等宽高不是长圆；圆形请用圆命令。")
    limit = _CAPSULE_COORD_LIMIT_MM
    if max(abs(x), abs(y), w, h) > limit:
        raise ValueError("长圆的坐标和尺寸超出可核对的 ±1,000,000 mm 范围。")
    right, top = x + w, y + h
    if max(abs(right), abs(top)) > limit:
        raise ValueError("长圆的包围盒超出可核对的 ±1,000,000 mm 范围。")
    r = min(w, h) / 2
    straight = abs(w - h)
    tol = 8 * max(ulp(v) for v in (x, y, right, top, w, h))
    if min(r, straight) <= max(_CAPSULE_MIN_FEATURE_MM, 16 * tol):
        raise ValueError("长圆的端弧或中间直段太短，无法可靠表示。")
    if w > h:
        left_center_x, right_center_x = x + r, fsum((x, w, -r))
        data = ((left_center_x, y, 0), (right_center_x, y, 1),
                (right_center_x, top, 0), (left_center_x, top, 1))
        inside = x < left_center_x < right_center_x < right and y < top
    else:
        bottom_center_y, top_center_y = y + r, fsum((y, h, -r))
        data = ((x, bottom_center_y, 1), (right, bottom_center_y, 0),
                (right, top_center_y, 1), (x, top_center_y, 0))
        inside = y < bottom_center_y < top_center_y < top and x < right
    if not inside:
        raise ValueError("当前坐标不能保留长圆的四个不同接点。")
    outline = Polyline(tuple(Vertex(*row) for row in data), closed=True)
    pieces = segments_of(outline)
    box = bounds_of(outline)
    # The shared axis coordinates make the joins tangent. Verify that the
    # actual stored arc and bound calculations preserve the requested sizes.
    if (len(pieces) != 4 or sum(e.arc is not None for e in pieces) != 2 or
            max(abs(a-b) for a,b in zip((box.min_x, box.min_y, box.max_x, box.max_y, box.width, box.height),
                                       (x, y, right, top, w, h), strict=True)) > tol):
        raise ValueError("当前数值精度不能保留长圆的外框。")
    for edge in pieces:
        arc = edge.arc
        if arc is None:
            if abs(edge.length - straight) > tol:
                raise ValueError("当前数值精度不能保留长圆的直段长度。")
        elif (arc.sweep != 180 or abs(arc.radius-r) > tol
              or dist(arc.at(arc.start), edge.start) > tol or dist(arc.at(arc.start+180), edge.end) > tol):
            raise ValueError("当前数值精度不能保留相切的长圆半圆。")
    return outline


def _line_ref(geometry: ReferenceGeometry) -> Line:
    if not isinstance(geometry, Line) or geometry.start == geometry.end:
        raise ValueError("请选择有效直线参照。")
    return geometry


def _circle_ref(geometry: ReferenceGeometry) -> tuple[Point, float]:
    if not isinstance(geometry, (Circle, Arc)):
        raise ValueError("请选择圆或圆弧参照。")
    return geometry.center, geometry.radius


def reference_hint(ref: object) -> Point | None:
    if isinstance(ref, dict) and "pick_mm" in ref:
        return point(ref["pick_mm"])
    return None


def construction_spec(spec: object) -> tuple[dict, str]:
    if not isinstance(spec, dict) or not isinstance(spec.get("mode"), str):
        raise ValueError("需要包含绘制模式的参数。")
    return spec, spec["mode"]


def reference_part(geometry: Geometry, index: object = None) -> ReferenceGeometry:
    """Use vertex-pair indices from the original polyline, including its closing pair."""
    if isinstance(geometry, Polyline):
        if type(index) is not int or index < 0:
            raise ValueError("多段线参照需要有效的段序号。")
        pairs = tuple(geometry.segments())
        if index >= len(pairs):
            raise ValueError("段序号超出多段线范围。")
        first, second = pairs[index]
        if first.xy == second.xy:
            raise ValueError("此段的起止点重合。")
        return Segment(first.xy, second.xy, bulge_span(first, second)).as_geometry()
    if index is not None:
        raise ValueError("段序号只用于多段线参照。")
    if not isinstance(geometry, (Line, Circle, Arc)):
        raise ValueError("参照必须为直线、圆或圆弧。")
    return geometry


def reference_segment_at(geometry: Geometry, picked: Point, kind: str, tolerance: float) -> int | None:
    def compatible(part: ReferenceGeometry) -> bool:
        return (kind == "any" and isinstance(part, (Line, Circle, Arc))) or (kind == "line" and isinstance(part, Line)) or (
            kind == "curve" and isinstance(part, (Circle, Arc))
        )

    if not isinstance(geometry, Polyline):
        if not compatible(geometry):
            raise ValueError("拾取的对象与所需参照类型不符。")
        return None
    candidates = []
    for index, (first, second) in enumerate(geometry.segments()):
        if first.xy == second.xy:
            continue
        edge = Segment(first.xy, second.xy, bulge_span(first, second))
        if not compatible(edge.as_geometry()):
            continue
        separation = dist(picked, edge.at(edge.closest_parameter(picked)))
        if separation <= tolerance:
            candidates.append((separation, index))
    if not candidates:
        raise ValueError("拾取位置附近没有所需类型的多段线子段。")
    return min(candidates)[1]


def _parallel_distance(line: Line, distance: float) -> Line:
    offset = scale(normal(unit(subtract(line.end, line.start))), distance)
    return finite_line(add(line.start, offset), add(line.end, offset))


def _quadrant(origin: Point, axis: Point, hint: Point | None) -> Point:
    return scale(axis, -1) if hint is not None and dot(subtract(hint, origin), axis) < 0 else axis


def _angle_bisectors(first: Line, second: Line, length: float,
                     first_pick: Point | None, second_pick: Point | None) -> list[Line]:
    crossings = intersections(Segment(first.start, first.end), Segment(second.start, second.end),
                              extend_first=True, extend_second=True)
    if not crossings:
        raise ValueError("平行或重合的参照直线没有唯一角平分起点。")
    vertex, = crossings
    a = _quadrant(vertex, unit(subtract(first.end, first.start)), first_pick)
    b = _quadrant(vertex, unit(subtract(second.end, second.start)), second_pick)
    inner_axis, outer_axis = unit(add(a, b)), unit(subtract(a, b))
    directions = (inner_axis, outer_axis, scale(inner_axis, -1), scale(outer_axis, -1))
    return [finite_line(vertex, add(vertex, scale(axis, length))) for axis in directions]


def _common_tangents(first: ReferenceGeometry, second: ReferenceGeometry,
                     first_pick: Point | None, second_pick: Point | None) -> list[Line]:
    a, ra = _circle_ref(first)
    b, rb = _circle_ref(second)
    offset = subtract(b, a)
    separation = hypot(*offset)
    if not separation:
        raise ValueError("同心圆弧没有可确定的共切线段。")
    axis = unit(offset)
    perpendicular = normal(axis)
    lines = []
    for sign in (1, -1):
        component = (ra - sign * rb) / separation
        if abs(component) >= 1:
            continue
        side = sqrt((1 - component) * (1 + component))
        for oriented_side in (side, -side):
            radial = add(scale(axis, component), scale(perpendicular, oriented_side))
            start, end = add(a, scale(radial, ra)), add(b, scale(radial, sign * rb))
            if start != end:
                lines.append(finite_line(start, end))
    if first_pick is not None or second_pick is not None:
        lines.sort(key=lambda line: (dist(line.start, first_pick) if first_pick is not None else 0.0)
                   + (dist(line.end, second_pick) if second_pick is not None else 0.0))
    return [Line(line.end, line.start) for line in lines]


def _arc_parallel_and_perpendicular(line: Line, curve: ReferenceGeometry, picked: Point | None,
                                    *, perpendicular: bool) -> list[Line]:
    center, radius = _circle_ref(curve)
    axis = unit(subtract(line.end, line.start))
    lateral = normal(axis)
    radial = axis if perpendicular else lateral
    touches = [add(center, scale(radial, sign * radius)) for sign in (1, -1)]
    if picked is not None:
        touches.sort(key=lambda touch: dist(touch, picked))
    results = []
    for touch in touches:
        signed_distance = dot(subtract(touch, line.start), lateral)
        if perpendicular:
            if signed_distance != 0:
                foot = subtract(touch, scale(lateral, signed_distance))
                if foot != touch:
                    results.append(finite_line(touch, foot))
        else:
            results.append(_parallel_distance(line, signed_distance))
    return results


def construct_lines(raw: object, lookup: ReferenceLookup) -> list[Line]:
    spec, mode = construction_spec(raw)
    match mode:
        case "angle":
            start = point(spec["start_mm"])
            axis = direction(number(spec["angle_deg"]))
            return [finite_line(start, add(start, scale(axis, number(spec["length_mm"]))))]
        case "parallel_distance" | "parallel_point":
            line = _line_ref(lookup(spec["line"]))
            if mode == "parallel_distance":
                distance = number(spec["distance_mm"])
            else:
                axis = unit(subtract(line.end, line.start))
                distance = dot(subtract(point(spec["point_mm"]), line.start), normal(axis))
            return [_parallel_distance(line, distance)]
        case "bisector":
            first, second = spec["first"], spec["second"]
            return _angle_bisectors(_line_ref(lookup(first)), _line_ref(lookup(second)),
                                    positive_radius(spec["length_mm"]), reference_hint(first), reference_hint(second))
        case "common_tangent":
            first, second = spec["first"], spec["second"]
            return _common_tangents(lookup(first), lookup(second), reference_hint(first), reference_hint(second))
        case "arc_perpendicular" | "parallel_arc":
            curve = spec["curve"]
            return _arc_parallel_and_perpendicular(_line_ref(lookup(spec["line"])), lookup(curve), reference_hint(curve),
                                                   perpendicular=mode == "arc_perpendicular")
        case _:
            raise ValueError(f"未支持的直线绘制模式 {mode}。")


def _arc_segment(start: Point, center: Point, radius: float, sweep: object, end: Point | None = None) -> Segment:
    sweep = number(sweep)
    if not 0 < abs(sweep) < 360:
        raise ValueError("弧段扫角的绝对值必须介于 0° 与 360°。")
    span = ArcSpan(center, radius, angle_at(center, start), sweep)
    target = point(span.at(span.start + span.sweep)) if end is None else end
    if start == target:
        raise ValueError("圆弧端点重合。")
    return Segment(start, target, span)


def _chord_sweep(start: Point, end: Point, sweep: object) -> Segment:
    sweep = number(sweep)
    if not 0 < abs(sweep) < 360:
        raise ValueError("弧段扫角的绝对值必须介于 0° 与 360°。")
    # The same chord/angle representation used by DXF avoids fitting sampled points.
    span = bulge_span(Vertex(*start, tan(radians(sweep) / 4)), Vertex(*end))
    if span is None:
        raise ValueError("端点重合或扫角太小。")
    return _arc_segment(start, point(span.center), positive_radius(span.radius), sweep, end)


def chord_radius_segment(start: Point, end: Point, radius: object, sense: str, major: bool) -> Segment:
    radius = positive_radius(radius)
    half_chord = dist(start, end) / 2
    if not half_chord or half_chord > radius:
        raise ValueError("弧段需要不同的端点，半径至少为弦长的一半。")
    if sense not in ("clockwise", "counterclockwise") or type(major) is not bool:
        raise ValueError("请选择圆弧方向和长弧／短弧。")
    angle = degrees(2 * asin(half_chord / radius))
    sweep = 360 - angle if major else angle
    if sense == "clockwise":
        sweep = -sweep
    return _chord_sweep(start, end, sweep)


def construct_segment(start: Point, raw: object) -> Segment:
    spec, mode = construction_spec(raw)
    if mode == "center_sweep":
        center = point(spec["center_mm"])
        return _arc_segment(start, center, positive_radius(dist(center, start)), spec["sweep_deg"])
    end = point(spec["end_mm"])
    if mode == "line":
        shape = finite_line(start, end)
        return Segment(shape.start, shape.end)
    if mode == "three_point":
        through = point(spec["through_mm"])
        shape = arc_through(start, through, end)
        span = arc_span(shape)
        a, b = unit(subtract(through, start)), unit(subtract(end, start))
        sweep = span.sweep if cross(a, b) > 0 else -span.sweep
        return _arc_segment(start, span.center, span.radius, sweep, end)
    if mode == "chord_sweep":
        return _chord_sweep(start, end, spec["sweep_deg"])
    if mode == "chord_radius":
        return chord_radius_segment(start, end, spec["radius_mm"], spec.get("direction", "counterclockwise"),
                                    spec.get("major", False))
    raise ValueError(f"未支持的多段线段型 {mode}。")


def _tangent(edge: Segment, *, at_end: bool) -> Point:
    if edge.arc is None:
        return unit(subtract(edge.end, edge.start))
    angle = edge.arc.start + (edge.arc.sweep if at_end else 0)
    axis = normal(direction(angle))
    return axis if edge.arc.sweep > 0 else scale(axis, -1)


def _smooth_segment(edge: Segment, tangent: Point) -> Segment:
    if dot(_tangent(edge, at_end=False), tangent) > 1 - 1e-12:
        return edge
    if edge.arc is None:
        end = finite_line(edge.start, add(edge.start, scale(tangent, edge.length))).end
        return Segment(edge.start, end)
    return _tangent_arc(edge.start, edge.end, tangent)


def _tangent_arc(start: Point, end: Point, tangent: Point) -> Segment:
    chord = subtract(end, start)
    axis = normal(tangent)
    relative_distance = 2 * dot(unit(chord), axis)
    if not relative_distance:
        raise ValueError("给定末点与上一段的切线共线，无法平滑接成有限半径的圆弧。")
    center_offset = dist(start, end) / relative_distance
    center = point(add(start, scale(axis, center_offset)))
    sign = 1 if center_offset > 0 else -1
    first, last = angle_at(center, start), angle_at(center, end)
    sweep = sign * ((sign * (last - first)) % 360)
    return _arc_segment(start, center, abs(center_offset), sweep, end)


def _draft_step(start: Point, spec: object, tangent: Point | None) -> tuple[Segment, ...]:
    spec, mode = construction_spec(spec)
    if mode == "spline":
        supplied = spec["points_mm"]
        if not isinstance(supplied, (list, tuple)) or not supplied:
            raise ValueError("样条段需要起点以后的通过点。")
        points = [start, *(point(xy) for xy in supplied)]
        end_direction = None if tangent is None else unit(subtract(points[-1], points[-2]))
        return segments_of(spline_shape(points, start_tangent_mm=tangent, end_tangent_mm=end_direction))
    if mode == "chord_radius" and tangent is not None and "radius_mm" not in spec:
        if "direction" in spec or "major" in spec:
            raise ValueError("只给末点的平滑圆弧由上一段切向决定方向和扫角，请移除方向与长短弧参数。")
        return (_tangent_arc(start, point(spec["end_mm"]), tangent),)
    edge = construct_segment(start, spec)
    return (edge if tangent is None else _smooth_segment(edge, tangent),)


def build_polyline(start: object, segments: object, closed: bool = False, *,
                   smooth: bool = False,
                   connect: Callable[[Point, bool], tuple[Segment, ...]] | None = None) -> Polyline:
    if not isinstance(segments, (list, tuple)) or not segments:
        raise ValueError("多义线需要至少一个有效段。")
    if type(closed) is not bool or type(smooth) is not bool:
        raise ValueError("闭合和平滑连接需要布尔值。")
    origin = current = point(start)
    built = list(connect(current, True)) if connect is not None else []
    if built:
        origin = built[0].start
        built[-1] = replace(built[-1], end=current)
    for index, spec in enumerate(segments, 1):
        try:
            tangent = _tangent(built[-1], at_end=True) if built and smooth else None
            edges = _draft_step(current, spec, tangent)
        except (KeyError, TypeError, ValueError, OverflowError) as error:
            raise ValueError(f"第 {index} 段。{error}") from error
        built.extend(edges)
        current = edges[-1].end
        if connect is not None:
            joined = connect(current, False)
            if joined:
                built.extend((replace(joined[0], start=current), *joined[1:]))
                current = built[-1].end
    if closed and current != origin:
        built.append(Segment(current, origin))
    return polyline_from_segments(built, closed=closed)
