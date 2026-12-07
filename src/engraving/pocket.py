"""Conservative raster cutter-centre candidates for a rectangular pocket with an optional round island."""
from decimal import Decimal, ROUND_CEILING
from math import sqrt

from .document import Entity, WorkbenchError
from .geometry import Circle, Line, Point, Polyline, bounds_of
from .segments import EPSILON

MAX_SCAN_ROWS = 250
_CLEARANCE_MM = 0.000001


def identify(entities: list[Entity]) -> tuple[Entity, Entity | None]:
    if len(entities) not in (1, 2) or len({x.id for x in entities}) != len(entities):
        raise WorkbenchError("POCKET_SELECTION", "请选择一个轴对齐矩形外框，或另选一个圆形岛。")
    island = next((e for e in entities if isinstance(e.geometry, Circle)), None)
    boundary = next((e for e in entities if isinstance(e.geometry, Polyline)), None)
    if boundary is None or (len(entities) == 2 and island is None):
        raise WorkbenchError("POCKET_SELECTION", "本版口袋只支持轴对齐矩形和可选的单个圆形岛。")
    geometry = boundary.geometry
    if not geometry.closed or len(geometry.vertices) != 4 or any(v.bulge != 0 for v in geometry.vertices):
        raise WorkbenchError("POCKET_RECTANGLE_REQUIRED", "口袋外框必须是闭合无圆弧的四顶点矩形。")
    box = bounds_of(geometry)
    corners = {(x, y) for x in (box.min_x, box.max_x) for y in (box.min_y, box.max_y)}
    if (len(corners) != 4 or {v.xy for v in geometry.vertices} != corners or
            any((a.x == b.x) == (a.y == b.y) for a, b in geometry.segments())):
        raise WorkbenchError("POCKET_RECTANGLE_REQUIRED", "矩形需要轴对齐，且四边不得交叉。")
    if island is None:
        return boundary, None
    circle = island.geometry
    x, y = circle.center
    if (circle.radius <= EPSILON
            or not (box.min_x < x - circle.radius < x + circle.radius < box.max_x
                    and box.min_y < y - circle.radius < y + circle.radius < box.max_y)):
        raise WorkbenchError("POCKET_ISLAND_OUTSIDE", "圆岛必须严格位于矩形内部，不可接触外框。")
    return boundary, island


def raster_lines(entities: list[Entity], tool_radius: float, stepover: float,
                 origin: Point) -> tuple[Entity, Entity | None, list[tuple[int, Line]]]:
    boundary, island = identify(entities)
    box = bounds_of(boundary.geometry)
    ox, oy = origin
    inset = tool_radius + _CLEARANCE_MM
    left, right = box.min_x - ox + inset, box.max_x - ox - inset
    bottom, top = box.min_y - oy + inset, box.max_y - oy - inset
    if right - left <= EPSILON or top - bottom <= EPSILON:
        raise WorkbenchError("POCKET_CLEARANCE", "刀具补偿后矩形内没有足够余量。")
    protected = None
    if island is not None:
        circle = island.geometry
        radius = circle.radius + inset
        center_x, center_y = circle.center[0] - ox, circle.center[1] - oy
        if not (left + EPSILON < center_x - radius < center_x + radius < right - EPSILON and
                bottom + EPSILON < center_y - radius < center_y + radius < top - EPSILON):
            raise WorkbenchError("POCKET_CLEARANCE", "刀具补偿后岛与外框间没有连续余量。")
        protected = (center_x, center_y, radius)
    span = Decimal(str(top)) - Decimal(str(bottom))
    intervals = max(1, int((span / Decimal(str(stepover))).to_integral_value(rounding=ROUND_CEILING)))
    if intervals + 1 > MAX_SCAN_ROWS:
        raise WorkbenchError("TOO_COMPLEX", f"口袋预览最多生成 {MAX_SCAN_ROWS} 行。")

    runs = []
    for row in range(intervals + 1):
        y = top if row == intervals else bottom + (top - bottom) * row / intervals
        slices = [(left, right)]
        if protected is not None:
            center_x, center_y, radius = protected
            delta_y = abs(y - center_y)
            if delta_y < radius:
                delta_x = sqrt((radius - delta_y) * (radius + delta_y))
                slices = [(left, center_x - delta_x), (center_x + delta_x, right)]
        if row % 2:
            slices = [(b, a) for a, b in reversed(slices)]
        for x1, x2 in slices:
            if abs(x2 - x1) > EPSILON:
                runs.append((row, Line((x1, y), (x2, y))))
    return boundary, island, runs
