"""Conservative preview of a supported concave cutout with explicit circular islands."""

from fractions import Fraction
from math import sqrt

from . import pocket
from .document import Entity, WorkbenchError
from .geometry import Bounds, Circle, Line, Point, Polyline
from .segments import EPSILON

MODE = "cutout_island_pocket"
VERIFICATION = "analytic_2d_cutout_circle_islands_clearance"


def _box(box: Bounds):
    return tuple(map(Fraction, (box.min_x, box.min_y, box.max_x, box.max_y)))


def _distance_sq(lo, hi, y, box):
    """Exact continuous distance from a horizontal interval to a closed rectangle."""
    left, bottom, right, top = box
    dx, dy = max(left - hi, lo - right, 0), max(bottom - y, y - top, 0)
    return dx * dx + dy * dy


def _circle(island: Entity):
    circle = island.geometry
    x, y = map(Fraction, circle.center)
    return x, y, Fraction(circle.radius)


def _protected_circles(outer, notch, islands, inset):
    """Require disjoint buffered obstacles and a positive continuous gap before any sampling."""
    left, bottom, right, top = outer
    protected = []
    precision = Fraction(EPSILON) if inset else 0
    for island in islands:
        x, y, radius = _circle(island)
        wall_distance = min(x - left, right - x, y - bottom, top - y)
        notch_distance_sq = _distance_sq(x, x, y, notch)
        if radius <= EPSILON or wall_distance <= radius or notch_distance_sq <= radius ** 2:
            raise WorkbenchError("POCKET_ISLAND_OUTSIDE", f"圆岛 {island.id} 必须完整位于原凹区域内部，且不接触边界。")
        safe_radius = radius + inset
        gap = safe_radius + inset + precision
        if wall_distance <= gap or notch_distance_sq <= gap ** 2:
            raise WorkbenchError("POCKET_ISLAND_CLEARANCE", f"圆岛 {island.id} 与外框或缺口之间没有足够刀具余量。")
        for px, py, pr, previous_id in protected:
            clearance = safe_radius + pr + precision
            if (x - px) ** 2 + (y - py) ** 2 <= clearance ** 2:
                raise WorkbenchError("POCKET_ISLAND_CLEARANCE", f"圆岛 {previous_id} 与 {island.id} 套叠、接触或间隙不足。")
        protected.append((x, y, safe_radius, island.id))
    return protected


def identify(entities: list[Entity]) -> tuple[Entity, list[Entity], Bounds, Bounds]:
    borders = [e for e in entities if isinstance(e.geometry, Polyline)]
    islands = sorted((e for e in entities if isinstance(e.geometry, Circle)), key=lambda e: e.id)
    if len(islands) > pocket.MAX_ISLANDS:
        raise WorkbenchError("TOO_COMPLEX", f"凹区域最多接受 {pocket.MAX_ISLANDS} 个圆岛。")
    if (len(borders) != 1 or not islands or len(entities) != 1 + len(islands)
            or len({e.id for e in entities}) != len(entities)):
        raise WorkbenchError("POCKET_SELECTION", "请选择一个 L 形或单凹口边界，以及至少一个独立圆岛。")
    classify = (pocket.identify_corner if len(borders[0].geometry.vertices) == 6
                else pocket.identify_notched)
    border, outer, notch = classify(borders)
    _protected_circles(_box(outer), _box(notch), islands, Fraction(0))
    return border, islands, outer, notch


def _forbidden_intervals(y, work_origin_x, protected):
    """Shared disk projection in work X, using the original drawing-coordinate centers."""
    intervals = []
    for cx, cy, radius, _ in protected:
        dy = abs(y - cy)
        if dy < radius:
            dx = Fraction(sqrt(float((radius - dy) * (radius + dy))))
            intervals.append((cx - work_origin_x - dx, cx - work_origin_x + dx))
    return sorted(intervals)


def _allowed_intervals(lo, hi, forbidden):
    """Subtract the union of the forbidden intervals, clamped to the original parent span."""
    cursor = lo
    for start, end in forbidden:  # already sorted once per row
        if start >= hi:
            break
        if end <= cursor:
            continue
        if start > cursor:
            yield cursor, start
        cursor = max(cursor, end)
        if cursor >= hi:
            return
    if cursor < hi:
        yield cursor, hi


def _check_span(x1, x2, y, outer, notch, circles, radius):
    lo, hi = sorted((x1, x2))
    left, bottom, right, top = outer
    if (hi - lo <= EPSILON or min(lo - left, right - hi, y - bottom, top - y) < radius
            or _distance_sq(lo, hi, y, notch) < radius ** 2):
        raise WorkbenchError("DEGENERATE_GEOMETRY", "当前坐标精度不能保留整个凹区域扫描段的边界余量。")
    for cx, cy, island_radius in circles:
        if _distance_sq(lo, hi, y, (cx, cy, cx, cy)) < (island_radius + radius) ** 2:
            raise WorkbenchError("DEGENERATE_GEOMETRY", "当前坐标精度不能保留整个扫描段的圆岛余量。")


def raster_lines(entities: list[Entity], tool_radius: float, stepover: float,
                 origin: Point, stock: list[float]) -> tuple[Entity, list[Entity], list[tuple[int, Line]]]:
    border, islands, outer, notch = identify(entities)
    outer_box, notch_box = _box(outer), _box(notch)
    radius = Fraction(tool_radius)
    inset = radius + Fraction(pocket._CLEARANCE_MM)
    protected = _protected_circles(outer_box, notch_box, islands, inset)
    circular_boundaries = tuple(map(_circle, islands))
    base = pocket.cutout_raster_lines(outer, notch, tool_radius, stepover, origin, stock)
    ox, oy = map(Fraction, origin)
    step = Fraction(stepover)
    last_row = None
    previous_draw_y = None
    forbidden = []
    runs = []
    for row, line in base:
        ax, y_float = line.start
        bx = line.end[0]
        y = Fraction(y_float)
        draw_y = Fraction(y_float + origin[1])
        if row != last_row:
            if previous_draw_y is not None and not 0 < draw_y - previous_draw_y <= step:
                raise WorkbenchError("DEGENERATE_GEOMETRY", "映回图纸后不能保持凹区域的最大步距。")
            last_row, previous_draw_y = row, draw_y
            forbidden = _forbidden_intervals(y + oy, ox, protected)

        lo, hi = sorted(map(Fraction, (ax, bx)))
        pieces = list(_allowed_intervals(lo, hi, forbidden))
        if not pieces:
            raise WorkbenchError("POCKET_ISLAND_CLEARANCE", "补偿后某条凹区域扫描段无法到达。")
        # Keep the original raster's row and split-piece traversal order.
        oriented = ((hi, lo) for lo, hi in reversed(pieces)) if bx < ax else iter(pieces)
        for a, b in oriented:
            x1, x2 = float(a), float(b)
            _check_span(Fraction(x1) + ox, Fraction(x2) + ox, y + oy,
                        outer_box, notch_box, circular_boundaries, radius)
            _check_span(Fraction(x1 + origin[0]), Fraction(x2 + origin[0]), draw_y,
                        outer_box, notch_box, circular_boundaries, radius)
            runs.append((row, Line((x1, y_float), (x2, y_float))))

    return border, islands, runs
