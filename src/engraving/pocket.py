"""Conservative cutter-centre raster previews for rectangular and circular pockets."""
from decimal import Decimal, ROUND_CEILING
from math import hypot, sqrt

from .document import Entity, WorkbenchError
from .geometry import Circle, Line, Point, Polyline, bounds_of
from .segments import EPSILON

MAX_SCAN_ROWS = 250
MAX_ISLANDS = 8
_CLEARANCE_MM = 0.000001


def identify(entities: list[Entity]) -> tuple[Entity, list[Entity]]:
    outlines = [e for e in entities if isinstance(e.geometry, Polyline)]
    islands = sorted((e for e in entities if isinstance(e.geometry, Circle)), key=lambda e: e.id)
    if (len(outlines) != 1 or len(entities) != 1 + len(islands)
            or len({e.id for e in entities}) != len(entities)):
        raise WorkbenchError("POCKET_SELECTION", "请选择一个轴对齐矩形外框及零个或多个圆岛。")
    if len(islands) > MAX_ISLANDS:
        raise WorkbenchError("TOO_COMPLEX", f"口袋预览最多支持 {MAX_ISLANDS} 个圆岛。")
    boundary = outlines[0]
    geometry = boundary.geometry
    if not geometry.closed or len(geometry.vertices) != 4 or any(v.bulge != 0 for v in geometry.vertices):
        raise WorkbenchError("POCKET_RECTANGLE_REQUIRED", "口袋外框必须是闭合无圆弧的四顶点矩形。")
    box = bounds_of(geometry)
    corners = {(x, y) for x in (box.min_x, box.max_x) for y in (box.min_y, box.max_y)}
    if (len(corners) != 4 or {v.xy for v in geometry.vertices} != corners or
            any((a.x == b.x) == (a.y == b.y) for a, b in geometry.segments())):
        raise WorkbenchError("POCKET_RECTANGLE_REQUIRED", "矩形需要轴对齐，且四边不得交叉。")
    for island in islands:
        circle = island.geometry
        x, y = circle.center
        if (circle.radius <= EPSILON
                or not (box.min_x < x - circle.radius < x + circle.radius < box.max_x
                        and box.min_y < y - circle.radius < y + circle.radius < box.max_y)):
            raise WorkbenchError("POCKET_ISLAND_OUTSIDE", "圆岛必须严格位于矩形内部，不可接触外框。")
    return boundary, islands

def raster_lines(entities: list[Entity], tool_radius: float, stepover: float,
                 origin: Point) -> tuple[Entity, list[Entity], list[tuple[int, Line]]]:
    boundary, islands = identify(entities)
    box = bounds_of(boundary.geometry)
    ox, oy = origin
    inset = tool_radius + _CLEARANCE_MM
    left, right = box.min_x - ox + inset, box.max_x - ox - inset
    bottom, top = box.min_y - oy + inset, box.max_y - oy - inset
    if right - left <= EPSILON or top - bottom <= EPSILON:
        raise WorkbenchError("POCKET_CLEARANCE", "刀具补偿后矩形内没有足够余量。")
    protected: list[tuple[float, float, float]] = []
    for island in islands:
        circle = island.geometry
        radius = circle.radius + inset
        center_x, center_y = circle.center[0] - ox, circle.center[1] - oy
        if not (left + EPSILON < center_x - radius < center_x + radius < right - EPSILON and
                bottom + EPSILON < center_y - radius < center_y + radius < top - EPSILON):
            raise WorkbenchError("POCKET_CLEARANCE", "刀具补偿后岛与外框间没有连续余量。")
        if any(hypot(center_x - x, center_y - y) <= radius + r + EPSILON for x, y, r in protected):
            raise WorkbenchError("POCKET_ISLAND_CLEARANCE", "刀具补偿后的圆岛相切或重叠，无法预览。")
        protected.append((center_x, center_y, radius))
    span = Decimal(str(top)) - Decimal(str(bottom))
    intervals = max(1, int((span / Decimal(str(stepover))).to_integral_value(rounding=ROUND_CEILING)))
    if intervals + 1 > MAX_SCAN_ROWS:
        raise WorkbenchError("TOO_COMPLEX", f"口袋预览最多生成 {MAX_SCAN_ROWS} 行。")

    runs = []
    for row in range(intervals + 1):
        y = top if row == intervals else bottom + (top - bottom) * row / intervals
        forbidden = []
        for center_x, center_y, radius in protected:
            delta_y = abs(y - center_y)
            if delta_y < radius:
                delta_x = sqrt((radius - delta_y) * (radius + delta_y))
                forbidden.append((center_x - delta_x, center_x + delta_x))
        slices = []
        cursor = left
        for start, end in sorted(forbidden):
            if start > cursor:
                slices.append((cursor, start))
            cursor = max(cursor, end)
        if cursor < right:
            slices.append((cursor, right))
        if row % 2:
            slices = [(b, a) for a, b in reversed(slices)]
        for x1, x2 in slices:
            if abs(x2 - x1) > EPSILON:
                runs.append((row, Line((x1, y), (x2, y))))
    return boundary, islands, runs


def identify_round(entities: list[Entity]) -> Entity:
    if len(entities) != 1 or not isinstance(entities[0].geometry, Circle):
        raise WorkbenchError("ROUND_POCKET_SELECTION", "圆形口袋仅接受单个无岛的圆形外框。")
    return entities[0]


def round_raster_lines(entities: list[Entity], tool_radius: float, stepover: float,
                       origin: Point) -> tuple[Entity, Circle, list[tuple[int, Line]]]:
    boundary = identify_round(entities)
    circle = boundary.geometry
    radius = circle.radius - tool_radius - _CLEARANCE_MM
    if radius <= EPSILON:
        raise WorkbenchError("POCKET_CLEARANCE", "刀具补偿后圆形口袋没有足够余量。")
    count = int((2 * Decimal(str(radius)) / Decimal(str(stepover))).to_integral_value(rounding=ROUND_CEILING))
    if count > MAX_SCAN_ROWS:
        raise WorkbenchError("TOO_COMPLEX", f"圆形口袋预览最多生成 {MAX_SCAN_ROWS} 行。")
    cx, cy = circle.center[0] - origin[0], circle.center[1] - origin[1]
    rows = []
    # Uniform lane centres avoid zero-length chords at exact tangencies.
    for row in range(count):
        dy = radius * ((2 * row + 1) / count - 1)
        dx = sqrt((radius - abs(dy)) * (radius + abs(dy)))
        left, right = cx - dx, cx + dx
        y = cy + dy
        if (right - left <= EPSILON or
                max(hypot(left - cx, y - cy), hypot(right - cx, y - cy)) > circle.radius - tool_radius):
            raise WorkbenchError("POCKET_CLEARANCE", "当前坐标精度无法保留圆形口袋的刀具余量。")
        if row % 2:
            left, right = right, left
        rows.append((row, Line((left, y), (right, y))))
    return boundary, Circle((cx, cy), circle.radius), rows
