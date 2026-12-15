"""Preview-only strips around one native strictly convex straight-edge keepout."""

from fractions import Fraction as F
from itertools import pairwise, product
from math import ceil, ulp

from . import pocket, pocket_cutout_islands, pocket_rectangular_island as rectangular, pocket_slanted as exact
from .document import Entity, WorkbenchError
from .geometry import Line, Point, Polyline
from .segments import EPSILON

MODE = "convex_linear_island_pocket"
VERIFICATION = "analytic_2d_convex_linear_island_square_buffer"
MAX_VERTICES = 16
_XY_LIMIT = 1_000_000
_EPS = F(EPSILON)


def _edges(points):
    return tuple(zip(points, points[1:] + points[:1], strict=True))


def _sign(value):
    return (value > 0) - (value < 0)


def _convex_sense(points):
    # All nonincident vertices must lie strictly on the same side of every
    # directed finite side. This excludes self-crossings and collinear corners.
    sense = _sign(exact._cross(*points[:3]))
    if sense and len(set(points)) == len(points) and all(
        sense * exact._cross(a, b, q) > 0 for a, b in _edges(points) for q in points if q != a and q != b
    ):
        return sense
    return 0


def _box(points):
    x, y = zip(*points)
    return min(x), min(y), max(x), max(y)


def identify(entities: list[Entity]):
    if len(entities) != 2 or entities[0].id == entities[1].id:
        raise WorkbenchError("POCKET_SELECTION", "须明确选择一个原生矩形外框和一个原生斜边凸多边形岛。")
    border, island = entities
    pocket.identify([border])
    shape = island.geometry
    if not isinstance(shape, Polyline) or not shape.closed or any(v.bulge for v in shape.vertices):
        raise WorkbenchError("POCKET_CONVEX_ISLAND_REQUIRED", "保留岛必须是原生闭合、不含圆弧的严格凸多边形。")
    if not 3 <= len(shape.vertices) <= MAX_VERTICES:
        raise WorkbenchError("POCKET_CONVEX_ISLAND_REQUIRED", f"保留岛必须有 3 至 {MAX_VERTICES} 个原顶点。")
    outer = rectangular._rectangle_box(border)
    points = tuple(exact._point(v.xy) for v in shape.vertices)
    if any(abs(value) > _XY_LIMIT for p in points for value in p) or any(abs(value) > _XY_LIMIT for value in outer):
        raise WorkbenchError("TOO_COMPLEX", "凸直边保留岛的图纸坐标不得超过一百万毫米。")
    if not _convex_sense(points) or not any(a[0] != b[0] and a[1] != b[1] for a, b in _edges(points)):
        raise WorkbenchError("POCKET_CONVEX_ISLAND_REQUIRED", "保留岛须严格凸且有斜边；不接受共线、重复或自交顶点。")
    left, bottom, right, top = outer
    if any(not (left < x < right and bottom < y < top) for x, y in points):
        raise WorkbenchError("POCKET_ISLAND_OUTSIDE", "原保留岛必须严格位于原矩形外框内。")
    return border, island, outer, points


def _hull(points):
    ordered = sorted(set(points))

    def half(chain):
        result = []
        for p in chain:
            while len(result) >= 2 and exact._cross(result[-2], result[-1], p) <= 0:
                result.pop()
            result.append(p)
        return result[:-1]

    return tuple(half(ordered) + half(reversed(ordered)))


def _buffer(points, inset):
    # Convex hull of vertex sums is the exact Minkowski sum with this square.
    # A square contains the radius-inset disk; the hull retains oblique sides.
    return _hull((x + dx, y + dy) for x, y in points for dx, dy in product((-inset, inset), repeat=2))


def _protect(draw_points, origin, inset):
    converted = tuple(exact._delta(p, origin) for p in draw_points)
    if any(abs(value) > _XY_LIMIT for p in converted for value in p):
        raise WorkbenchError("TOO_COMPLEX", "凸直边保留岛的工件坐标不得超过一百万毫米。")
    represented = tuple(tuple(F(float(x)) for x in p) for p in converted)

    def signs(edge):
        return tuple(_sign(d) for d in exact._delta(*edge))

    if (_convex_sense(represented) != _convex_sense(converted)
            or any(signs(a) != signs(b) for a, b in zip(_edges(converted), _edges(represented), strict=True))):
        raise WorkbenchError("DEGENERATE_GEOMETRY", "实际工件坐标无法保留原保留岛的顶点与边方向。")
    return converted, represented, _buffer((*converted, *represented), inset)


def _section(edges, y):
    crossings = []
    for (x1, y1), (x2, y2) in edges:
        if min(y1, y2) <= y <= max(y1, y2):
            if y1 == y2:
                crossings.extend((x1, x2))
            else:
                crossings.append(x1 + (x2 - x1) * (y - y1) / (y2 - y1))
    return [(min(crossings), max(crossings))] if crossings else []


def _corridor(centre, protected):
    lo, bottom, hi, top = centre
    a, b, c, d = protected
    if min(a - lo, b - bottom, hi - c, top - d) <= _EPS:
        raise WorkbenchError("POCKET_ISLAND_CLEARANCE", "凸岛方形补偿区与外框之间四侧均须留有正的扫描通道。")


def _check_span(a, b, outer, boundary_sets, radius):
    left, bottom, right, top = outer
    lo, hi = sorted((a[0], b[0]))
    y = a[1]
    if hi - lo <= _EPS or min(lo - left, right - hi, y - bottom, top - y) <= radius:
        raise WorkbenchError("DEGENERATE_GEOMETRY", "整个扫描段无法严格保留原外框的刀具净距。")
    threshold = radius ** 2
    for edges in boundary_sets:
        if exact._inside(a, edges) or exact._inside(b, edges) or any(
            exact._segment_distance_sq(a, b, c, d) <= threshold for c, d in edges
        ):
            raise WorkbenchError("DEGENERATE_GEOMETRY", "整个扫描段无法严格保留原凸岛有限边的刀具净距。")


def raster_lines(entities: list[Entity], tool_radius: float, stepover: float, origin: Point, stock: list[float]):
    border, island, draw_outer, draw_points = identify(entities)
    radius, step = F(tool_radius), F(stepover)
    inset = radius + F(pocket._CLEARANCE_MM)
    exact_outer, represented_outer = rectangular._work(draw_outer, tuple(map(F, origin)))
    left, bottom, right, top = map(F, stock)
    for a, b, c, d in (exact_outer, represented_outer):
        if not (left <= a < c <= right and bottom <= b < d <= top):
            raise WorkbenchError("OUT_OF_BOUNDS", "原矩形外框超出声明毛坯。")
    # A cut must fit inside both work-frame representations of the outer rim.
    outer = tuple(fn(a, b) for fn, a, b in zip((max, max, min, min), exact_outer, represented_outer, strict=True))
    exact_points, represented_points, protection = _protect(draw_points, tuple(map(F, origin)), inset)
    xmin, ymin, xmax, ymax = rectangular._centre_bounds(outer, inset)
    draw_buffer_box = rectangular._centre_bounds(_box(draw_points), -inset)
    _corridor(rectangular._centre_bounds(draw_outer, inset), draw_buffer_box)
    protected_box = _box(protection)
    _corridor((xmin, ymin, xmax, ymax), protected_box)
    # Bounds above prove four open corridors only; actual rows clip the exact
    # polygonal cross-section, never the protected polygon's bounding rectangle.
    knots = (ymin, protected_box[1], protected_box[3], ymax)
    reserve = 4 * F(max(ulp(float(y)) for y in (ymin, ymax, draw_outer[1], draw_outer[3])))
    spacing = step - reserve
    if spacing <= 0:
        raise WorkbenchError("DEGENERATE_GEOMETRY", "不能可靠表示声明的最大扫描步距。")
    counts = tuple(ceil((b - a) / spacing) for a, b in pairwise(knots))
    if sum(counts) + 1 > pocket.MAX_SCAN_ROWS:
        raise WorkbenchError("TOO_COMPLEX", f"凸直边保留岛最多生成 {pocket.MAX_SCAN_ROWS} 行。")
    rows = [ymin]
    for (a, b), n in zip(pairwise(knots), counts, strict=True):
        rows.extend(a + (b - a) * i / n for i in range(1, n + 1))

    hull_edges = _edges(protection)
    work_edges = (_edges(exact_points), _edges(represented_points))
    draw_edges = (_edges(draw_points),)
    runs, prior = [], None
    for row, ideal_y in enumerate(rows):
        yy = float(ideal_y)
        y, draw_y = F(yy), F(yy + origin[1])
        if prior is not None and not all(0 < here - earlier <= step
                                         for here, earlier in zip((y, draw_y), prior, strict=True)):
            raise WorkbenchError("DEGENERATE_GEOMETRY", "实际工件或回映图纸行距无法满足声明步距。")
        prior = y, draw_y
        blocked = _section(hull_edges, y)
        allowed = list(pocket_cutout_islands._allowed_intervals(xmin, xmax, blocked))
        if len(allowed) != len(blocked) + 1:
            raise WorkbenchError("POCKET_ISLAND_CLEARANCE", "无法保留凸岛补偿区两侧的完整扫描段。")
        oriented = ((b, a) for a, b in reversed(allowed)) if row % 2 else iter(allowed)
        for start, end in oriented:
            ax, bx = float(start), float(end)
            _check_span((F(ax), y), (F(bx), y), outer, work_edges, radius)
            _check_span((F(ax + origin[0]), draw_y), (F(bx + origin[0]), draw_y), draw_outer, draw_edges, radius)
            runs.append((row, Line((ax, yy), (bx, yy))))
    return border, island, runs
