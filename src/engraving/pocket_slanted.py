"""Bounded slanted concave pocket preview with independent whole-segment clearance."""

from bisect import bisect_right
from fractions import Fraction
from itertools import combinations
from math import ceil, copysign, sqrt

from . import pocket, regions
from .document import Entity, WorkbenchError
from .geometry import Line, Point, Polyline, translate
from .segments import EPSILON, Segment

MODE = "slanted_pocket"
VERIFICATION = "analytic_2d_slanted_pocket_clearance"
_MAX_VERTICES = 32
_XY_LIMIT = 1_000_000
_EPS = Fraction(EPSILON)


class MultipleSlantedScanBands(WorkbenchError):
    """The sole legacy single-band topology refusal an explicit wider solver may handle."""


def _point(xy):
    return tuple(map(Fraction, xy))


def _cross(a, b, c):
    return (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])


def _dot(a, b):
    return a[0] * b[0] + a[1] * b[1]


def _delta(a, b):
    return a[0] - b[0], a[1] - b[1]


def _between(a, b, q):
    return all(min(x, y) <= z <= max(x, y) for x, y, z in zip(a, b, q, strict=True))


def _intersects(a, b, c, d):
    u, v = _cross(a, b, c), _cross(a, b, d)
    s, t = _cross(c, d, a), _cross(c, d, b)
    return ((u * v < 0 and s * t < 0)
            or (not u and _between(a, b, c)) or (not v and _between(a, b, d))
            or (not s and _between(c, d, a)) or (not t and _between(c, d, b)))


def _point_segment_sq(p, a, b):
    ab, ap = _delta(b, a), _delta(p, a)
    length_sq = _dot(ab, ab)
    if not length_sq:
        return _dot(ap, ap)
    t = _dot(ap, ab)
    if t <= 0:
        return _dot(ap, ap)
    if t >= length_sq:
        bp = _delta(p, b)
        return _dot(bp, bp)
    cross = ab[0] * ap[1] - ab[1] * ap[0]
    return cross * cross / length_sq


def _segment_distance_sq(a, b, c, d):
    if _intersects(a, b, c, d):
        return Fraction(0)
    return min(_point_segment_sq(a, c, d), _point_segment_sq(b, c, d),
               _point_segment_sq(c, a, b), _point_segment_sq(d, a, b))


def _inside(q, edges):
    _, y = q
    winding = 0
    for a, b in edges:
        if a[1] <= y < b[1] and _cross(a, b, q) > 0:
            winding += 1
        elif b[1] <= y < a[1] and _cross(a, b, q) < 0:
            winding -= 1
    return winding != 0


def identify(entities: list[Entity]):
    if len(entities) != 1 or not isinstance(entities[0].geometry, Polyline):
        raise WorkbenchError("SLANTED_POCKET_SELECTION", "请只选一个明确的直边凹外框，不接受岛。")
    border = entities[0]
    shape = border.geometry
    if len(shape.vertices) > _MAX_VERTICES:
        raise WorkbenchError("TOO_COMPLEX", f"斜边凹区最多支持 {_MAX_VERTICES} 个顶点。")
    if not shape.closed or len(shape.vertices) < 4 or any(v.bulge for v in shape.vertices):
        raise WorkbenchError("SLANTED_POCKET_REQUIRED", "需要闭合且至少四个顶点的无弧凹外框。")
    if any(abs(component) > _XY_LIMIT for v in shape.vertices for component in v.xy):
        raise WorkbenchError("TOO_COMPLEX", "斜边凹区的绝对图纸坐标不能超过一百万毫米。")
    points = tuple(_point(v.xy) for v in shape.vertices)
    edges = tuple(zip(points, points[1:] + points[:1], strict=True))
    turns = [_cross(points[i - 1], points[i], points[(i + 1) % len(points)])
             for i in range(len(points))]
    if (len(set(points)) != len(points) or any(not z for z in turns)
            or not any(z < 0 for z in turns) or not any(z > 0 for z in turns)
            or not any(a[0] != b[0] and a[1] != b[1] for a, b in edges)):
        raise WorkbenchError("SLANTED_POCKET_REQUIRED", "需要有斜边的简单凹多边形，不接受重复、共线或退化顶点。")
    nonneighbors = [(i, j) for i, j in combinations(range(len(edges)), 2)
                    if j - i not in (1, len(edges) - 1)]
    if any(_intersects(*edges[i], *edges[j]) for i, j in nonneighbors):
        raise WorkbenchError("SLANTED_POCKET_REQUIRED", "凹外框自交、相切或重叠。")
    return border, points, edges, nonneighbors


def _x_at(edge: Segment, y: float) -> float:
    ax, ay = edge.start
    bx, by = edge.end
    if y == ay:
        return ax
    if y == by:
        return bx
    if edge.arc is None:
        return ax + (y - ay) / (by - ay) * (bx - ax)
    cx, cy = edge.arc.center
    height = abs(y - cy)
    radius = edge.arc.radius
    side = edge.at(0.5)[0] - cx
    if radius <= height or abs(side) <= EPSILON:
        raise WorkbenchError("SLANTED_POCKET_TOPOLOGY", "无法可靠地计算补偿圆弧与扫描线的交点。")
    return cx + copysign(sqrt((radius - height) * (radius + height)), side)


def _cross_section(pair, y):
    lo, hi = sorted(_x_at(edge, y) for edge in pair)
    return lo, hi


def _exact_linear_x(edge: Segment, y: Fraction) -> Fraction:
    ax, ay = _point(edge.start)
    bx, by = _point(edge.end)
    return ax + (y - ay) * (bx - ax) / (by - ay)


def _event_section(pair, y: float):
    return sorted(_exact_linear_x(edge, Fraction(y)) if edge.arc is None else Fraction(_x_at(edge, y))
                  for edge in pair)


def _y_strips(rays):
    if any(edge.arc is not None and edge.start[1] == edge.end[1] for edge in rays):
        raise WorkbenchError("SLANTED_POCKET_TOPOLOGY", "补偿圆弧在工件 Y 方向的极值不能可靠区分。")
    edges = tuple(edge for edge in rays if edge.start[1] != edge.end[1])
    if not edges:
        raise WorkbenchError("SLANTED_POCKET_TOPOLOGY", "补偿轮廓没有可扫描的高度。")
    for edge in edges:
        arc = edge.arc
        if arc is None:
            continue
        for turn in (90, 270):
            pos = ((turn - arc.start) if arc.sweep > 0 else (arc.start - turn)) % 360
            if EPSILON < pos < abs(arc.sweep) - EPSILON:
                raise WorkbenchError("SLANTED_POCKET_TOPOLOGY", "补偿圆弧的纵向极值未可靠分割。")

    y_values = sorted({v[1] for edge in edges for v in (edge.start, edge.end)})
    strips = []
    for low, high in zip(y_values, y_values[1:]):
        # With all extrema split, membership is constant in the entire open strip.
        pair = tuple(e for e in edges if min(e.start[1], e.end[1]) <= low
                     and max(e.start[1], e.end[1]) >= high)
        if len(pair) != 2:
            error = MultipleSlantedScanBands if len(pair) >= 4 and len(pair) % 2 == 0 else WorkbenchError
            raise error("SLANTED_POCKET_TOPOLOGY", "补偿区域不能保证每个纵向区间内均为单一连续扫描带。")
        if all(edge.arc is None for edge in pair):
            # The signed width is affine throughout a two-line strip. Check
            # both exact event levels; opposite signs would certify a crossing
            # rather than a usable strip. Never coalesce two Y events.
            first, second = pair
            at_low = _exact_linear_x(first, Fraction(low)) - _exact_linear_x(second, Fraction(low))
            at_high = _exact_linear_x(first, Fraction(high)) - _exact_linear_x(second, Fraction(high))
            if at_low * at_high < 0:
                raise WorkbenchError("SLANTED_POCKET_TOPOLOGY", "补偿后的两条直边在扫描带内交叉。")
            width = abs(at_low + at_high) / 2
        else:
            if high - low <= EPSILON:
                raise WorkbenchError("SLANTED_POCKET_TOPOLOGY", "补偿圆弧的临界高度过近，无法可靠区分。")
            lo, hi = _cross_section(pair, low + (high - low) / 2)
            width = hi - lo
        if width <= EPSILON:
            raise WorkbenchError("SLANTED_POCKET_TOPOLOGY", "补偿后的扫描带过窄。")
        if strips:
            before, after = _event_section(strips[-1], low), _event_section(pair, low)
            if min(before[1], after[1]) - max(before[0], after[0]) <= EPSILON:
                raise WorkbenchError("SLANTED_POCKET_TOPOLOGY", "临界高度的相邻扫描带没有可区分的连通余量。")
        strips.append(pair)
    return y_values, strips


def _require_cut(x1, x2, y, edges, radius_sq):
    a, b = (x1, y), (x2, y)
    if (x2 - x1 <= _EPS or not _inside(((x1 + x2) / 2, y), edges)
            or any(_segment_distance_sq(a, b, c, d) < radius_sq for c, d in edges)):
        raise WorkbenchError("DEGENERATE_GEOMETRY", "无法在原图中保证整个斜边凹区扫描段的刀具余量。")


def raster_lines(entities: list[Entity], tool_radius: float, stepover: float, origin: Point, stock: list[float]):
    border, points, edges, pairs = identify(entities)
    if any(abs(component) > _XY_LIMIT for component in origin):
        raise WorkbenchError("TOO_COMPLEX", "斜边凹区的绝对工件原点不能超过一百万毫米。")
    ox, oy = _point(origin)
    left, bottom, right, top = map(Fraction, stock)
    if any(not (left <= x - ox <= right and bottom <= y - oy <= top) for x, y in points):
        raise WorkbenchError("OUT_OF_BOUNDS", "斜边凹区外框超出毛坯检查范围。")
    radius = Fraction(tool_radius)
    radius_sq = radius ** 2
    inset = radius + Fraction(pocket._CLEARANCE_MM)
    threshold = (2 * inset + _EPS) ** 2
    if any(_segment_distance_sq(*edges[i], *edges[j]) <= threshold for i, j in pairs):
        raise WorkbenchError("POCKET_CLEARANCE", "原图非相邻边间存在可能被刀具补偿截断的狭缝或窄颈。")

    ax, ay = border.geometry.vertices[0].xy
    try:
        local = translate(border.geometry, (-ax, -ay))
        offsets = regions.offset_contour(local, distance_mm=float(inset), side="inside", join="round")
        if len(offsets) != 1:
            raise WorkbenchError("SLANTED_POCKET_TOPOLOGY", "刀具补偿后不再是单一连续区域。")
        ring = regions._ring(offsets[0])
    except (ValueError, OverflowError) as error:
        raise WorkbenchError("SLANTED_POCKET_TOPOLOGY", "不能可靠地生成单一补偿区域。") from error
    y_values, strips = _y_strips(ring.ray_edges)
    low, high = Fraction(y_values[0]), Fraction(y_values[-1])
    step = Fraction(stepover)
    count = ceil((high - low) / (step - min(step / 100, Fraction(1e-9))))
    if not 1 <= count <= pocket.MAX_SCAN_ROWS:
        raise WorkbenchError("TOO_COMPLEX", f"斜边凹区最多生成 {pocket.MAX_SCAN_ROWS} 个扫描行。")
    sx, sy = Fraction(ax) - ox, Fraction(ay) - oy
    rows, last_y = [], (None, None)
    for row in range(count):
        y = float(low + (high - low) * Fraction(2 * row + 1, 2 * count))
        index = bisect_right(y_values, y) - 1
        if not 0 <= index < len(strips) or y == y_values[index]:
            raise WorkbenchError("SLANTED_POCKET_TOPOLOGY", "扫描行落在未能可靠区分内外的临界高度。")
        x1, x2 = _cross_section(strips[index], y)
        a, b, work_y = (float(Fraction(x1) + sx), float(Fraction(x2) + sx), float(Fraction(y) + sy))
        work_exact_y = Fraction(work_y) + oy
        drawing_y = Fraction(work_y + origin[1])
        frames = ((Fraction(a) + ox, Fraction(b) + ox, work_exact_y),
                  (Fraction(a + origin[0]), Fraction(b + origin[0]), drawing_y))
        for (lo, hi, check_y), previous in zip(frames, last_y, strict=True):
            if previous is not None and not 0 < check_y - previous <= step:
                raise WorkbenchError("DEGENERATE_GEOMETRY", "坐标转换后无法保持凹区的最大步距。")
            _require_cut(lo, hi, check_y, edges, radius_sq)
        last_y = work_exact_y, drawing_y
        rows.append((row, Line((b, work_y), (a, work_y)) if row % 2 else Line((a, work_y), (b, work_y))))
    return border, rows
