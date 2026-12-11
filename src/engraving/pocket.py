"""Conservative raster cutter-centre candidates for a rectangle with an optional round island."""
from collections.abc import Iterable
from decimal import Decimal, ROUND_CEILING
from math import fsum, hypot, isfinite, sqrt

from .document import Entity, WorkbenchError
from .geometry import Bounds, Circle, Line, Point, Polyline, bounds_of, translate
from .segments import EPSILON

MAX_SCAN_ROWS = 250
_CLEARANCE_MM = 0.000001


def identify(entities: list[Entity]) -> tuple[Entity, Entity | None]:
    if len(entities) not in (1, 2) or len({x.id for x in entities}) != len(entities):
        raise WorkbenchError("POCKET_SELECTION", "请选择一个轴对齐矩形外框，可另选一个圆形岛。")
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


def _drawing_delta(value: float, origin: float, reference: float) -> float:
    # Compare the represented work coordinate with the original drawing coordinate.
    try:
        return fsum((value, origin, -reference))
    except (OverflowError, ValueError) as exc:
        raise WorkbenchError("DEGENERATE_GEOMETRY", "口袋工件坐标超出可表示范围。") from exc


def _validate_scan_rows(runs: Iterable[tuple[int, Line]], box: Bounds, circle: Circle | None,
                        tool_radius: float, stepover: float, origin: Point) -> None:
    ox, oy = origin
    # The rounding allowance is relative to the requested stepover, including for tiny pockets.
    spacing_limit = stepover * (1 + 1e-12)
    previous_row = None
    previous_y = None
    for row, line in runs:
        lo, hi = sorted((line.start[0], line.end[0]))
        y = line.start[1]
        if hi - lo <= EPSILON:
            raise WorkbenchError("DEGENERATE_GEOMETRY", "坐标精度不足以表示有效的口袋扫描段。")
        if row != previous_row:
            if previous_y is not None and not 0 < y - previous_y <= spacing_limit:
                raise WorkbenchError("DEGENERATE_GEOMETRY", "坐标精度不足以保证口袋最大步距。")
            previous_row, previous_y = row, y
        wall_clearance = min(_drawing_delta(lo, ox, box.min_x), -_drawing_delta(hi, ox, box.max_x),
                             _drawing_delta(y, oy, box.min_y), -_drawing_delta(y, oy, box.max_y))
        if wall_clearance < tool_radius:
            raise WorkbenchError("DEGENERATE_GEOMETRY", "坐标精度不足以保留口袋外框的刀具余量。")
        if circle is None:
            continue
        closest_dx = max(_drawing_delta(lo, ox, circle.center[0]),
                         -_drawing_delta(hi, ox, circle.center[0]), 0.0)
        if hypot(closest_dx, _drawing_delta(y, oy, circle.center[1])) < circle.radius + tool_radius:
            raise WorkbenchError("DEGENERATE_GEOMETRY", "坐标精度不足以保留圆岛的刀具余量。")


def raster_lines(entities: list[Entity], tool_radius: float, stepover: float,
                 origin: Point) -> tuple[Entity, Entity | None, list[tuple[int, Line]]]:
    boundary, island = identify(entities)
    box = bounds_of(boundary.geometry)
    circle = island.geometry if island is not None else None
    ox, oy = origin
    inset = tool_radius + _CLEARANCE_MM
    left, right = box.min_x - ox + inset, box.max_x - ox - inset
    bottom, top = box.min_y - oy + inset, box.max_y - oy - inset
    if not all(isfinite(value) for value in (left, right, bottom, top)):
        raise WorkbenchError("DEGENERATE_GEOMETRY", "口袋工件坐标超出可表示范围。")
    protected = None
    if circle is None:
        if min(box.width, box.height) <= 2 * inset + EPSILON:
            raise WorkbenchError("POCKET_CLEARANCE", "刀具补偿后矩形内没有足够余量。")
        if right - left <= EPSILON or top - bottom <= EPSILON:
            raise WorkbenchError("DEGENERATE_GEOMETRY", "工件坐标精度不足以表示口袋的有效范围。")
    else:
        radius = circle.radius + inset
        center_x, center_y = circle.center[0] - ox, circle.center[1] - oy
        if not all(isfinite(value) for value in (center_x, center_y, radius)):
            raise WorkbenchError("DEGENERATE_GEOMETRY", "口袋工件坐标超出可表示范围。")
        if not (left + EPSILON < center_x - radius < center_x + radius < right - EPSILON and
                bottom + EPSILON < center_y - radius < center_y + radius < top - EPSILON):
            raise WorkbenchError("POCKET_CLEARANCE", "刀具补偿后岛与外框间没有连续余量。")
        protected = center_x, center_y, radius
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

    _validate_scan_rows(runs, box, circle, tool_radius, stepover, origin)
    if ox or oy:
        # The desktop overlay translates the same line segments back to drawing coordinates.
        try:
            drawing_runs = ((row, translate(line, origin)) for row, line in runs)
            _validate_scan_rows(drawing_runs, box, circle, tool_radius, stepover, (0, 0))
        except (OverflowError, ValueError) as exc:
            raise WorkbenchError("DEGENERATE_GEOMETRY", "口袋回到图纸后的坐标超出可表示范围。") from exc
    return boundary, island, runs
