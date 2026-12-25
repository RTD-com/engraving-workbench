"""Conservative cutter-centre raster previews for supported pocket profiles."""
from collections.abc import Iterable
from decimal import Decimal, ROUND_CEILING
from fractions import Fraction
from math import ceil, fsum, hypot, isfinite, sqrt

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


def _validate_scan_rows(runs: Iterable[tuple[int, Line]], box: Bounds, circles: tuple[Circle, ...],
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
    ox, oy = origin
    inset = tool_radius + _CLEARANCE_MM
    left, right = box.min_x - ox + inset, box.max_x - ox - inset
    bottom, top = box.min_y - oy + inset, box.max_y - oy - inset
    if not all(isfinite(value) for value in (left, right, bottom, top)):
        raise WorkbenchError("DEGENERATE_GEOMETRY", "口袋工件坐标超出可表示范围。")
    if not islands and min(box.width, box.height) <= 2 * inset + EPSILON:
        raise WorkbenchError("POCKET_CLEARANCE", "刀具补偿后矩形内没有足够余量。")
    if right - left <= EPSILON or top - bottom <= EPSILON:
        if not islands:
            raise WorkbenchError("DEGENERATE_GEOMETRY", "工件坐标精度不足以表示口袋的有效范围。")
        raise WorkbenchError("POCKET_CLEARANCE", "刀具补偿后岛与外框间没有连续余量。")
    protected: list[tuple[float, float, float]] = []
    for index, island in enumerate(islands):
        circle = island.geometry
        radius = circle.radius + inset
        center_x, center_y = circle.center[0] - ox, circle.center[1] - oy
        if not all(isfinite(value) for value in (center_x, center_y, radius)):
            raise WorkbenchError("DEGENERATE_GEOMETRY", "口袋工件坐标超出可表示范围。")
        if not (left + EPSILON < center_x - radius < center_x + radius < right - EPSILON and
                bottom + EPSILON < center_y - radius < center_y + radius < top - EPSILON):
            raise WorkbenchError("POCKET_CLEARANCE", "刀具补偿后岛与外框间没有连续余量。")
        for previous, (x, y, r) in zip(islands[:index], protected, strict=True):
            # A distant work origin can round both centers apart. Check the
            # protected gap in drawing coordinates too, before sampling rows.
            other = previous.geometry
            drawing_gap = hypot(circle.center[0] - other.center[0], circle.center[1] - other.center[1])
            work_gap = hypot(center_x - x, center_y - y)
            if min(drawing_gap, work_gap) <= radius + r + EPSILON:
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

    circles = tuple(island.geometry for island in islands)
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


def identify_annular(entities: list[Entity]) -> tuple[Entity, Entity]:
    if len(entities) != 2 or any(not isinstance(e.geometry, Circle) for e in entities):
        raise WorkbenchError("ANNULAR_POCKET_SELECTION", "圆环口袋需要恰好两个同心圆。")
    island, boundary = sorted(entities, key=lambda e: e.geometry.radius)
    if island.geometry.center != boundary.geometry.center:
        raise WorkbenchError("ANNULAR_POCKET_NONCONCENTRIC", "圆环口袋的内外圆中心必须相同。")
    if boundary.geometry.radius - island.geometry.radius <= EPSILON:
        raise WorkbenchError("ANNULAR_POCKET_SELECTION", "圆环口袋的内外半径必须不同。")
    return boundary, island


def identify_eccentric(entities: list[Entity]) -> tuple[Entity, Entity]:
    if len(entities) != 2 or any(not isinstance(e.geometry, Circle) for e in entities):
        raise WorkbenchError("ECCENTRIC_POCKET_SELECTION", "偏心圆岛口袋需要两个嵌套但不同心的圆。")
    island, boundary = sorted(entities, key=lambda e: e.geometry.radius)
    inner, outer = island.geometry, boundary.geometry
    separation = hypot(inner.center[0] - outer.center[0], inner.center[1] - outer.center[1])
    if separation <= EPSILON:
        raise WorkbenchError("ECCENTRIC_POCKET_SELECTION", "同心圆请选择同心圆环口袋。")
    if separation + inner.radius >= outer.radius - EPSILON:
        raise WorkbenchError("POCKET_ISLAND_OUTSIDE", "圆岛必须严格位于圆形外框内部，不可接触外框。")
    return boundary, island


def _validate_round_chords(rows: list[tuple[int, Line]], center: Point, limit: float, stepover: float,
                           offset: Point = (0, 0), *, island_center: Point | None = None,
                           protection: float = 0.0) -> None:
    # Reproduce the desktop's addition, including rounding back to the drawing.
    previous_y = previous_row = None
    for row, line in rows:
        x1, x2 = line.start[0] + offset[0], line.end[0] + offset[0]
        y = line.start[1] + offset[1]
        if previous_y is not None and previous_row != row and not 0 < y - previous_y <= stepover * (1 + 1e-12):
            raise WorkbenchError("DEGENERATE_GEOMETRY", "坐标精度不足以保证圆形口袋的扫描步距。")
        previous_y, previous_row = y, row
        if island_center is not None:
            nearest = min(max(island_center[0], min(x1, x2)), max(x1, x2))
            if not hypot(nearest - island_center[0], y - island_center[1]) > protection:
                raise WorkbenchError("DEGENERATE_GEOMETRY", "坐标精度不足以保留圆岛余量。")
        dx = max(abs(x1 - center[0]), abs(x2 - center[0]))
        if abs(x2 - x1) <= EPSILON or not hypot(dx, y - center[1]) < limit:
            raise WorkbenchError("DEGENERATE_GEOMETRY", "坐标精度不足以保留圆形口袋的有效弦线与刀具余量。")


def round_raster_lines(boundary: Entity, tool_radius: float, stepover: float,
                       origin: Point, *, island: Entity | None = None) -> tuple[Circle, list[tuple[int, Line]]]:
    circle = boundary.geometry
    limit = circle.radius - tool_radius
    radius = limit - _CLEARANCE_MM
    protection = island.geometry.radius + tool_radius if island is not None else 0.0
    inner_radius = protection + _CLEARANCE_MM if island is not None else 0.0
    cx, cy = circle.center[0] - origin[0], circle.center[1] - origin[1]
    ix, iy = (cx, cy) if island is None else (island.geometry.center[0] - origin[0],
                                              island.geometry.center[1] - origin[1])
    drawing_centers = [(cx, cy, circle.center, "圆形口袋")]
    if island is not None:
        drawing_centers.append((ix, iy, island.geometry.center, "圆岛"))
    for x, y, center, label in drawing_centers:
        if not isfinite(x) or not isfinite(y) or hypot(
                _drawing_delta(x, origin[0], center[0]), _drawing_delta(y, origin[1], center[1])) > EPSILON:
            raise WorkbenchError("DEGENERATE_GEOMETRY", f"工件坐标无法准确表示{label}的圆心。")
    if radius - inner_radius - hypot(ix - cx, iy - cy) <= EPSILON:
        raise WorkbenchError("POCKET_CLEARANCE", "刀具补偿后圆形口袋没有足够余量。")
    count = int((2 * Decimal(str(radius)) / Decimal(str(stepover))).to_integral_value(rounding=ROUND_CEILING))
    if count > MAX_SCAN_ROWS:
        raise WorkbenchError("TOO_COMPLEX", f"圆形口袋预览最多生成 {MAX_SCAN_ROWS} 行。")
    rows = []
    # Uniform lane centres avoid zero-length chords at exact tangencies.
    for row in range(count):
        dy = radius * ((2 * row + 1) / count - 1)
        dx = sqrt((radius - abs(dy)) * (radius + abs(dy)))
        y = cy + dy
        spans = [(cx - dx, cx + dx)]
        # Preserve the same-centre calculation; a displaced island uses its own scan height.
        island_dy = abs(dy if iy == cy else y - iy)
        if island_dy < inner_radius:
            gap = sqrt((inner_radius - island_dy) * (inner_radius + island_dy))
            spans = [(cx - dx, ix - gap), (ix + gap, cx + dx)]
        if row % 2:
            spans = [(right, left) for left, right in reversed(spans)]
        for x1, x2 in spans:
            if (x2 - x1) * (-1 if row % 2 else 1) <= EPSILON:
                raise WorkbenchError("DEGENERATE_GEOMETRY", "坐标精度不足以保留圆形口袋的扫描方向。")
            closest = min(max(ix, min(x1, x2)), max(x1, x2))
            if island is not None and (max(hypot(x1 - cx, y - cy), hypot(x2 - cx, y - cy)) > limit
                    or hypot(closest - ix, y - iy) < protection):
                raise WorkbenchError("POCKET_CLEARANCE", "当前坐标精度无法保留圆形口袋的刀具余量。")
            rows.append((row, Line((x1, y), (x2, y))))
    _validate_round_chords(rows, (cx, cy), limit, stepover,
                           island_center=(ix, iy) if island is not None else None, protection=protection)
    if origin != (0, 0):
        _validate_round_chords(rows, circle.center, limit, stepover, origin,
                               island_center=island.geometry.center if island is not None else None,
                               protection=protection)
    return Circle((cx, cy), circle.radius), rows


def identify_convex(entities: list[Entity]) -> tuple[Entity, list[Point], list[tuple[float, float, float]]]:
    """Return a single strictly convex straight ring in local XY and inward unit planes."""
    if len(entities) != 1 or not isinstance(entities[0].geometry, Polyline):
        raise WorkbenchError("CONVEX_POCKET_SELECTION", "凸多边形口袋只接受一条直边闭合多段线。")
    border = entities[0]
    geometry = border.geometry
    if len(geometry.vertices) > 128:
        raise WorkbenchError("TOO_COMPLEX", "凸多边形口袋最多支持 128 个顶点。")
    if not geometry.closed or len(geometry.vertices) < 3 or any(v.bulge for v in geometry.vertices):
        raise WorkbenchError("CONVEX_POCKET_SELECTION", "需要至少三个顶点的闭合无弧轮廓。")
    anchor_x, anchor_y = geometry.vertices[0].xy
    points = [(v.xy[0] - anchor_x, v.xy[1] - anchor_y) for v in geometry.vertices]
    (ax, ay), (bx, by), (cx, cy) = points[:3]
    orientation = 1 if (bx - ax) * (cy - ay) > (by - ay) * (cx - ax) else -1
    planes = []
    for i, (x, y) in enumerate(points):
        j = (i + 1) % len(points)
        dx, dy = points[j][0] - x, points[j][1] - y
        length = hypot(dx, dy)
        if not EPSILON < length < float("inf"):
            raise WorkbenchError("CONVEX_POCKET_REQUIRED", "外框含退化边。")
        nx, ny = -orientation * dy / length, orientation * dx / length
        k = nx * x + ny * y
        if any(not nx * px + ny * py - k > EPSILON
               for n, (px, py) in enumerate(points) if n not in (i, j)):
            raise WorkbenchError("CONVEX_POCKET_REQUIRED", "外框必须严格凸，并且不可自交或有共线顶点。")
        planes.append((nx, ny, k))
    return border, points, planes


def _clip_inward(points, planes, inset):
    """Clip a convex polygon against affine planes, preserving the caller's numeric type."""
    for nx, ny, k in planes:
        if not points:
            break
        clipped = []
        previous = points[-1]
        before = nx * previous[0] + ny * previous[1] - k - inset
        for current in points:
            after = nx * current[0] + ny * current[1] - k - inset
            if (before >= 0) != (after >= 0):
                t = before / (before - after)
                clipped.append((previous[0] + (current[0] - previous[0]) * t,
                                previous[1] + (current[1] - previous[1]) * t))
            if after >= 0:
                clipped.append(current)
            previous, before = current, after
        points = clipped
    return points


def _convex_scan_interval(planes, low, high, y, inset):
    """Intersect a horizontal row with the same inward half-planes."""
    for nx, ny, k in planes:
        required = k + inset - ny * y
        if nx > 0:
            low = max(low, required / nx)
        elif nx < 0:
            high = min(high, required / nx)
        elif required > 0:
            raise WorkbenchError("POCKET_CLEARANCE", "扫描线不在有效工件范围内。")
    return low, high


def convex_raster_lines(points: list[Point], planes: list[tuple[float, float, float]],
                        tool_radius: float, stepover: float, shift: Point, *,
                        origin: Point, anchor: Point) -> list[tuple[int, Line]]:
    inset = tool_radius + _CLEARANCE_MM
    clipped = _clip_inward(points, planes, inset)
    if len(clipped) < 3:
        raise WorkbenchError("POCKET_CLEARANCE", "刀具补偿后凸多边形没有足够余量。")
    bottom, top = min(p[1] for p in clipped), max(p[1] for p in clipped)
    if top - bottom <= EPSILON:
        raise WorkbenchError("POCKET_CLEARANCE", "刀具补偿后凸多边形没有足够余量。")
    count = int(((Decimal(str(top)) - Decimal(str(bottom))) / Decimal(str(stepover)))
                .to_integral_value(rounding=ROUND_CEILING))
    if count > MAX_SCAN_ROWS:
        raise WorkbenchError("TOO_COMPLEX", f"凸多边形口袋预览最多生成 {MAX_SCAN_ROWS} 行。")
    min_x, max_x = min(p[0] for p in points), max(p[0] for p in points)
    rows = []
    sx, sy = shift
    frames = (((0, 0), shift), (origin, anchor))
    previous_y = [None, None]
    for row in range(count):
        y = bottom + (top - bottom) * ((row + .5) / count)
        left, right = _convex_scan_interval(planes, min_x, max_x, y, inset)
        x1, x2, at_y = left + sx, right + sx, y + sy
        for i, (offset, base) in enumerate(frames):
            a, b = x1 + offset[0], x2 + offset[0]
            scan_y = at_y + offset[1]
            last = previous_y[i]
            if last is not None and not 0 < scan_y - last <= stepover * (1 + 1e-12):
                raise WorkbenchError("POCKET_CLEARANCE", "当前坐标精度无法保留凸多边形的扫描步距。")
            previous_y[i] = scan_y
            if (not b - a > EPSILON or
                    any(not nx * (x - base[0]) + ny * (scan_y - base[1]) - k > tool_radius
                        for x in (a, b) for nx, ny, k in planes)):
                raise WorkbenchError("POCKET_CLEARANCE", "当前坐标精度无法保留凸多边形的刀具余量。")
        if row % 2:
            x1, x2 = x2, x1
        rows.append((row, Line((x1, at_y), (x2, at_y))))
    return rows


_NOTCHED_XY_LIMIT_MM = 1_000_000


def _cycle_edges(points: tuple[Point, ...]) -> set[frozenset[Point]]:
    return {frozenset((a, b)) for a, b in zip(points, points[1:] + points[:1])}


def identify_notched(entities: list[Entity]) -> tuple[Entity, Bounds, Bounds]:
    """Recognize exactly a rectangle with one rectangular notch on one side."""
    if len(entities) != 1 or not isinstance(entities[0].geometry, Polyline):
        raise WorkbenchError("NOTCHED_POCKET_SELECTION", "凹口袋只接受一条闭合多段线，不接受岛。")
    border = entities[0]
    geometry = border.geometry
    if not geometry.closed or len(geometry.vertices) != 8 or any(v.bulge for v in geometry.vertices):
        raise WorkbenchError("NOTCHED_POCKET_REQUIRED", "凹口袋需要八个顶点的无弧闭合轮廓。")
    points = tuple(v.xy for v in geometry.vertices)
    if not all(abs(v) <= _NOTCHED_XY_LIMIT_MM for p in points for v in p):
        raise WorkbenchError("TOO_COMPLEX", "凹口袋的绝对图纸坐标不能超过一百万毫米。")

    for swap in (False, True):
        for sign in (1, -1):
            # Normalize a top/bottom/left/right notch to an opening at the top.
            ring = tuple((y, sign * x) if swap else (x, sign * y) for x, y in points)
            xs = sorted({x for x, _ in ring})
            ys = sorted({y for _, y in ring})
            if (len(xs) != 4 or len(ys) != 3
                    or any(b - a <= EPSILON for axis in (xs, ys) for a, b in zip(axis, axis[1:]))):
                continue
            left, inner_left, inner_right, right = xs
            bottom, floor, top = ys
            expected = ((left, bottom), (right, bottom), (right, top), (inner_right, top),
                        (inner_right, floor), (inner_left, floor), (inner_left, top), (left, top))

            # Check the entire cyclic adjacency, not just the vertex set.
            if _cycle_edges(ring) != _cycle_edges(expected):
                continue
            a, b = (inner_left, sign * floor), (inner_right, sign * top)
            if swap:
                a, b = a[::-1], b[::-1]
            notch = Bounds(min(a[0], b[0]), min(a[1], b[1]), max(a[0], b[0]), max(a[1], b[1]))
            return border, bounds_of(geometry), notch
    raise WorkbenchError("NOTCHED_POCKET_REQUIRED", "仅支持从外框一侧凹入的单个矩形凹口，不得自交或接触。")


def identify_corner(entities: list[Entity]) -> tuple[Entity, Bounds, Bounds]:
    """Recognize a rectangle minus exactly one rectangular corner cutout."""
    if len(entities) != 1 or not isinstance(entities[0].geometry, Polyline):
        raise WorkbenchError("CORNER_POCKET_SELECTION", "L 形口袋只接受一条闭合多段线，不接受岛。")
    border = entities[0]
    geometry = border.geometry
    if not geometry.closed or len(geometry.vertices) != 6 or any(v.bulge for v in geometry.vertices):
        raise WorkbenchError("CORNER_POCKET_REQUIRED", "L 形口袋需要六个顶点的无弧闭合轮廓。")
    points = tuple(v.xy for v in geometry.vertices)
    if not all(abs(v) <= _NOTCHED_XY_LIMIT_MM for p in points for v in p):
        raise WorkbenchError("TOO_COMPLEX", "L 形口袋的绝对图纸坐标不能超过一百万毫米。")

    for xsign, ysign in ((1, 1), (1, -1), (-1, 1), (-1, -1)):
        ring = tuple((xsign * x, ysign * y) for x, y in points)
        xs = sorted({x for x, _ in ring})
        ys = sorted({y for _, y in ring})
        if (len(xs) != 3 or len(ys) != 3
                or any(b - a <= EPSILON for axis in (xs, ys) for a, b in zip(axis, axis[1:]))):
            continue
        left, inner_x, right = xs
        bottom, inner_y, top = ys
        expected = ((left, bottom), (right, bottom), (right, inner_y),
                    (inner_x, inner_y), (inner_x, top), (left, top))
        if _cycle_edges(ring) != _cycle_edges(expected):
            continue
        nx, mx = sorted((xsign * inner_x, xsign * right))
        ny, my = sorted((ysign * inner_y, ysign * top))
        return border, bounds_of(geometry), Bounds(nx, ny, mx, my)
    raise WorkbenchError("CORNER_POCKET_REQUIRED", "仅支持轴对齐外框去掉一个矩形角，不得自交或接触。")


def cutout_raster_lines(outer: Bounds, notch: Bounds, tool_radius: float, stepover: float,
                        origin: Point, stock: list[float]) -> list[tuple[int, Line]]:
    """Raster an inset box minus a rounded cutout against one side or two adjacent sides."""
    if not all(abs(v) <= _NOTCHED_XY_LIMIT_MM for v in origin):
        raise WorkbenchError("TOO_COMPLEX", "凹口袋的绝对工件原点不能超过一百万毫米。")
    ox, oy = map(Fraction, origin)

    def work(box):
        return Fraction(box.min_x) - ox, Fraction(box.min_y) - oy, Fraction(box.max_x) - ox, Fraction(box.max_y) - oy

    lx, by, rx, ty = work(outer)
    nx, ny, mx, my = work(notch)
    sl, sb, sr, st = map(Fraction, stock)
    if not (sl <= lx < rx <= sr and sb <= by < ty <= st):
        raise WorkbenchError("OUT_OF_BOUNDS", "凹口袋外框超出毛坯检查范围。")

    radius = Fraction(tool_radius)
    inset = radius + Fraction(_CLEARANCE_MM)
    gaps = (nx - lx, ny - by, rx - mx, ty - my)
    # One zero is a side opening. Two adjacent zeros are a corner.
    # Positive gaps are the intact arms/web; each must survive the inset.
    if (not (lx <= nx < mx <= rx and by <= ny < my <= ty)
            or gaps.count(0) not in (1, 2) or not (gaps[0] or gaps[2]) or not (gaps[1] or gaps[3])):
        raise WorkbenchError("POCKET_CLEARANCE", "凹口必须接触外框的一侧或相邻两侧。")
    if any(0 < gap <= 2 * inset + EPSILON for gap in gaps):
        raise WorkbenchError("POCKET_CLEARANCE", "刀具补偿后凹口袋的两臂或连接处余量不足。")
    left, bottom, right, top = lx + inset, by + inset, rx - inset, ty - inset
    step = Fraction(stepover)
    # Keep enough room for the last binary-float roundtrip of each row.
    count = ceil((top - bottom) / (step - min(step / 100, Fraction(1e-9))))
    if count > MAX_SCAN_ROWS:
        raise WorkbenchError("TOO_COMPLEX", f"凹口袋预览最多生成 {MAX_SCAN_ROWS} 行。")

    clearance_error = "当前坐标精度无法保留整个凹口袋扫描段的余量。"
    rows = []
    previous_y = None
    for row in range(count):
        y_float = float(bottom + (top - bottom) * Fraction(2 * row + 1, 2 * count))
        y = Fraction(y_float)
        if previous_y is not None and not 0 < y - previous_y <= step:
            raise WorkbenchError("POCKET_CLEARANCE", clearance_error)
        previous_y = y
        dy = max(ny - y, y - my, 0)
        if dy < inset:
            dx = Fraction(sqrt(float((inset - dy) * (inset + dy))))
            spans = []
            if nx > lx:
                spans.append((left, min(right, nx - dx)))
            if mx < rx:
                spans.append((max(left, mx + dx), right))
        else:
            spans = [(left, right)]

        oriented = []
        for a, b in spans:
            x1, x2 = float(a), float(b)
            exact_x1, exact_x2 = Fraction(x1), Fraction(x2)
            # Continuous interval-to-rectangle minimum, including both endpoints
            # and every interior point, evaluated on the actual emitted coordinates.
            dx = max(nx - exact_x2, exact_x1 - mx, 0)
            if (exact_x2 - exact_x1 <= EPSILON
                    or min(exact_x1 - lx, rx - exact_x2, y - by, ty - y) < radius
                    or dx * dx + dy * dy < radius * radius):
                raise WorkbenchError("POCKET_CLEARANCE", clearance_error)
            oriented.append((x1, x2))
        if row % 2:
            oriented = [(x2, x1) for x1, x2 in reversed(oriented)]
        rows.extend((row, Line((x1, y_float), (x2, y_float))) for x1, x2 in oriented)
    return rows
