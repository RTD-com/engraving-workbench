"""Preview-only strips around one native strictly convex straight-edge keepout."""

from fractions import Fraction as F
from itertools import product

from . import pocket, pocket_cutout_islands, pocket_linear_island_raster as raster
from . import pocket_rectangular_island as rectangular, pocket_slanted as exact
from .document import Entity, WorkbenchError
from .geometry import Line, Point, Polyline

MODE = "convex_linear_island_pocket"
VERIFICATION = "analytic_2d_convex_linear_island_square_buffer"
MAX_VERTICES = 16
_XY_LIMIT = 1_000_000


def _sign(value):
    return (value > 0) - (value < 0)


def _convex_sense(points):
    # All nonincident vertices must lie strictly on the same side of every
    # directed finite side. This excludes self-crossings and collinear corners.
    sense = _sign(exact._cross(*points[:3]))
    if sense and len(set(points)) == len(points) and all(
        sense * exact._cross(a, b, q) > 0 for a, b in raster.edges(points) for q in points if q != a and q != b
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
    if not _convex_sense(points) or not any(a[0] != b[0] and a[1] != b[1] for a, b in raster.edges(points)):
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
            or any(signs(a) != signs(b) for a, b in zip(raster.edges(converted), raster.edges(represented), strict=True))):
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


def raster_lines(entities: list[Entity], tool_radius: float, stepover: float, origin: Point, stock: list[float]):
    border, island, draw_outer, draw_points = identify(entities)
    radius, step = F(tool_radius), F(stepover)
    inset = radius + F(pocket._CLEARANCE_MM)
    outer = raster.working_outer(draw_outer, tuple(map(F, origin)), stock)
    exact_points, represented_points, protection = _protect(draw_points, tuple(map(F, origin)), inset)
    xmin, ymin, xmax, ymax = rectangular._centre_bounds(outer, inset)
    draw_buffer_box = rectangular._centre_bounds(_box(draw_points), -inset)
    raster.require_corridor(rectangular._centre_bounds(draw_outer, inset), draw_buffer_box, "凸岛")
    protected_box = _box(protection)
    raster.require_corridor((xmin, ymin, xmax, ymax), protected_box, "凸岛")
    # Bounds above prove four open corridors only; actual rows clip the exact
    # polygonal cross-section, never the protected polygon's bounding rectangle.
    knots = (ymin, protected_box[1], protected_box[3], ymax)
    hull_edges = raster.edges(protection)
    work_edges = (raster.edges(exact_points), raster.edges(represented_points))
    draw_edges = (raster.edges(draw_points),)
    runs = []
    for row, yy, y, draw_y in raster.scan_rows(knots, draw_outer, origin[1], step, "凸直边保留岛"):
        blocked = _section(hull_edges, y)
        allowed = list(pocket_cutout_islands._allowed_intervals(xmin, xmax, blocked))
        if len(allowed) != len(blocked) + 1:
            raise WorkbenchError("POCKET_ISLAND_CLEARANCE", "无法保留凸岛补偿区两侧的完整扫描段。")
        oriented = ((b, a) for a, b in reversed(allowed)) if row % 2 else iter(allowed)
        for start, end in oriented:
            ax, bx = float(start), float(end)
            raster.check_span((F(ax), y), (F(bx), y), outer, work_edges, radius, "凸岛")
            raster.check_span((F(ax + origin[0]), draw_y), (F(bx + origin[0]), draw_y), draw_outer, draw_edges, radius, "凸岛")
            runs.append((row, Line((ax, yy), (bx, yy))))
    return border, island, runs
