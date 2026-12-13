"""Conservative cutter-centre raster previews for rectangular and circular pockets."""
from collections.abc import Iterable
from decimal import Decimal, ROUND_CEILING
from math import fsum, hypot, isfinite, sqrt

from .document import Entity, WorkbenchError
from .geometry import Bounds, Circle, Line, Point, Polyline, bounds_of, translate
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


def _drawing_delta(value: float, origin: float, reference: float) -> float:
    # Compare the represented work coordinate with the original drawing coordinate.
    try:
        return fsum((value, origin, -reference))
    except (OverflowError, ValueError) as exc:
        raise WorkbenchError("DEGENERATE_GEOMETRY", "口袋工件坐标超出可表示范围。") from exc


def _validate_scan_rows(runs: Iterable[tuple[int, Line]], box: Bounds, circles: list[Circle],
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
        for circle in circles:
            closest_dx = max(_drawing_delta(lo, ox, circle.center[0]),
                             -_drawing_delta(hi, ox, circle.center[0]), 0.0)
            if hypot(closest_dx, _drawing_delta(y, oy, circle.center[1])) < circle.radius + tool_radius:
                raise WorkbenchError("DEGENERATE_GEOMETRY", "坐标精度不足以保留圆岛的刀具余量。")


def raster_lines(entities: list[Entity], tool_radius: float, stepover: float,
                 origin: Point) -> tuple[Entity, list[Entity], list[tuple[int, Line]]]:
    boundary, islands = identify(entities)
    box = bounds_of(boundary.geometry)
    circles = [island.geometry for island in islands]
    ox, oy = origin
    inset = tool_radius + _CLEARANCE_MM
    left, right = box.min_x - ox + inset, box.max_x - ox - inset
    bottom, top = box.min_y - oy + inset, box.max_y - oy - inset
    if not all(isfinite(value) for value in (left, right, bottom, top)):
        raise WorkbenchError("DEGENERATE_GEOMETRY", "口袋工件坐标超出可表示范围。")
    if not circles:
        if min(box.width, box.height) <= 2 * inset + EPSILON:
            raise WorkbenchError("POCKET_CLEARANCE", "刀具补偿后矩形内没有足够余量。")
        if right - left <= EPSILON or top - bottom <= EPSILON:
            raise WorkbenchError("DEGENERATE_GEOMETRY", "工件坐标精度不足以表示口袋的有效范围。")
    protected: list[tuple[float, float, float]] = []
    for index, circle in enumerate(circles):
        radius = circle.radius + inset
        center_x, center_y = circle.center[0] - ox, circle.center[1] - oy
        if not all(isfinite(value) for value in (center_x, center_y, radius)):
            raise WorkbenchError("DEGENERATE_GEOMETRY", "口袋工件坐标超出可表示范围。")
        if not (left + EPSILON < center_x - radius < center_x + radius < right - EPSILON and
                bottom + EPSILON < center_y - radius < center_y + radius < top - EPSILON):
            raise WorkbenchError("POCKET_CLEARANCE", "刀具补偿后岛与外框间没有连续余量。")
        for other, (other_x, other_y, other_radius) in zip(circles[:index], protected, strict=True):
            # Translation to a distant work origin can round the centers farther apart.
            drawing_distance = hypot(circle.center[0] - other.center[0], circle.center[1] - other.center[1])
            work_distance = hypot(center_x - other_x, center_y - other_y)
            if min(drawing_distance, work_distance) <= radius + other_radius + EPSILON:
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

    _validate_scan_rows(runs, box, circles, tool_radius, stepover, origin)
    if ox or oy:
        # The desktop overlay translates the same line segments back to drawing coordinates.
        try:
            drawing_runs = ((row, translate(line, origin)) for row, line in runs)
            _validate_scan_rows(drawing_runs, box, circles, tool_radius, stepover, (0, 0))
        except (OverflowError, ValueError) as exc:
            raise WorkbenchError("DEGENERATE_GEOMETRY", "口袋回到图纸后的坐标超出可表示范围。") from exc
    return boundary, islands, runs


def identify_round(entities: list[Entity]) -> Entity:
    if len(entities) != 1 or not isinstance(entities[0].geometry, Circle):
        raise WorkbenchError("ROUND_POCKET_SELECTION", "圆形口袋仅接受单个无岛的圆形外框。")
    return entities[0]


def _validate_chords(rows: list[tuple[int, Line]], center: Point, limit: float, stepover: float,
                     offset: Point = (0, 0), *, protection: float = 0.0) -> None:
    # Reproduce the desktop's actual addition, including rounding back to the drawing.
    previous_y = previous_row = None
    for row, line in rows:
        x1, x2 = line.start[0] + offset[0], line.end[0] + offset[0]
        y = line.start[1] + offset[1]
        if previous_y is not None and previous_row != row and not 0 < y - previous_y <= stepover * (1 + 1e-12):
            raise WorkbenchError("DEGENERATE_GEOMETRY", "坐标精度不足以保证圆形口袋的扫描步距。")
        previous_y, previous_row = y, row
        if protection:
            nearest = min(max(center[0], min(x1, x2)), max(x1, x2))
            if not hypot(nearest - center[0], y - center[1]) > protection:
                raise WorkbenchError("DEGENERATE_GEOMETRY", "坐标精度不足以保留圆岛余量。")
        # A horizontal chord is farthest from the center at one of its endpoints.
        dx = max(abs(x1 - center[0]), abs(x2 - center[0]))
        if abs(x2 - x1) <= EPSILON or not hypot(dx, y - center[1]) < limit:
            raise WorkbenchError("DEGENERATE_GEOMETRY", "坐标精度不足以保留圆形口袋的有效弦线与刀具余量。")


def identify_annular(entities: list[Entity]) -> tuple[Entity, Entity]:
    if len(entities) != 2 or any(not isinstance(e.geometry, Circle) for e in entities):
        raise WorkbenchError("ANNULAR_POCKET_SELECTION", "圆环口袋需要恰好两个同心圆。")
    island, boundary = sorted(entities, key=lambda e: e.geometry.radius)
    if island.geometry.center != boundary.geometry.center:
        raise WorkbenchError("ANNULAR_POCKET_NONCONCENTRIC", "圆环口袋的内外圆中心必须相同。")
    if boundary.geometry.radius - island.geometry.radius <= EPSILON:
        raise WorkbenchError("ANNULAR_POCKET_SELECTION", "圆环口袋的内外半径必须不同。")
    return boundary, island


def round_raster_lines(boundary: Entity, tool_radius: float, stepover: float,
                       origin: Point, *, island: Entity | None = None) -> tuple[Circle, list[tuple[int, Line]]]:
    circle = boundary.geometry
    limit = circle.radius - tool_radius
    radius = limit - _CLEARANCE_MM
    protection = island.geometry.radius + tool_radius if island is not None else 0.0
    inner_radius = protection + _CLEARANCE_MM if island is not None else 0.0
    if radius - inner_radius <= EPSILON:
        raise WorkbenchError("POCKET_CLEARANCE", "刀具补偿后圆形口袋没有足够余量。")
    count = int((2 * Decimal(str(radius)) / Decimal(str(stepover))).to_integral_value(rounding=ROUND_CEILING))
    if count > MAX_SCAN_ROWS:
        raise WorkbenchError("TOO_COMPLEX", f"圆形口袋预览最多生成 {MAX_SCAN_ROWS} 行。")
    cx, cy = circle.center[0] - origin[0], circle.center[1] - origin[1]
    if not isfinite(cx) or not isfinite(cy) or hypot(
            _drawing_delta(cx, origin[0], circle.center[0]),
            _drawing_delta(cy, origin[1], circle.center[1])) > EPSILON:
        raise WorkbenchError("DEGENERATE_GEOMETRY", "工件坐标无法准确表示圆形口袋的圆心。")
    rows = []
    # Uniform lane centres avoid zero-length chords at exact tangencies.
    for row in range(count):
        dy = radius * ((2 * row + 1) / count - 1)
        dx = sqrt((radius - abs(dy)) * (radius + abs(dy)))
        y = cy + dy
        spans = [(cx - dx, cx + dx)]
        if abs(dy) < inner_radius:
            gap = sqrt((inner_radius - abs(dy)) * (inner_radius + abs(dy)))
            spans = [(cx - dx, cx - gap), (cx + gap, cx + dx)]
        if row % 2:
            spans = [(right, left) for left, right in reversed(spans)]
        for x1, x2 in spans:
            rows.append((row, Line((x1, y), (x2, y))))
    _validate_chords(rows, (cx, cy), limit, stepover, protection=protection)
    if origin != (0, 0):
        _validate_chords(rows, circle.center, limit, stepover, origin, protection=protection)
    return Circle((cx, cy), circle.radius), rows
