"""One certified slanted raster band with explicitly selected circular keepouts."""

from fractions import Fraction

from . import pocket, pocket_cutout_islands as cutout, pocket_slanted as slanted
from .document import Entity, WorkbenchError
from .geometry import Circle, Line, Point, Polyline
from .segments import EPSILON

MODE = "slanted_island_pocket"
VERIFICATION = "analytic_2d_slanted_circle_islands_clearance"
_EPS = Fraction(EPSILON)


def _clearance(edges, circles, inset):
    """Certify full disks against the finite rim and each other before sampling."""
    protected = []
    reserve = _EPS if inset else 0
    for x, y, radius, identifier in circles:
        center = x, y
        nearest = min(slanted._point_segment_sq(center, a, b) for a, b in edges)
        if radius <= _EPS or not slanted._inside(center, edges) or nearest <= radius ** 2:
            raise WorkbenchError("POCKET_ISLAND_OUTSIDE", f"圆岛 {identifier} 必须完整位于原凹区域内且不接触边界。")
        buffered = radius + inset
        if nearest <= (buffered + inset + reserve) ** 2:
            raise WorkbenchError("POCKET_ISLAND_CLEARANCE", f"圆岛 {identifier} 与斜凹外框之间没有足够刀具余量。")
        for px, py, pr, other in protected:
            if (x - px) ** 2 + (y - py) ** 2 <= (buffered + pr + reserve) ** 2:
                raise WorkbenchError("POCKET_ISLAND_CLEARANCE", f"圆岛 {identifier} 与 {other} 套叠、接触或间隙不足。")
        protected.append((x, y, buffered, identifier))
    return protected


def identify(entities: list[Entity]):
    borders = [e for e in entities if isinstance(e.geometry, Polyline)]
    islands = sorted((e for e in entities if isinstance(e.geometry, Circle)), key=lambda e: e.id)
    if len(islands) > pocket.MAX_ISLANDS:
        raise WorkbenchError("TOO_COMPLEX", f"斜凹区域最多接受 {pocket.MAX_ISLANDS} 个显式圆岛。")
    if (len(borders) != 1 or not islands or len(entities) != 1 + len(islands)
            or len({e.id for e in entities}) != len(entities)):
        raise WorkbenchError("POCKET_SELECTION", "请选择一个斜边凹外框及至少一个独立圆岛。")
    border, points, edges, _ = slanted.identify(borders)
    circles = tuple((*cutout._circle(e), e.id) for e in islands)
    _clearance(edges, circles, Fraction(0))
    return border, islands, points, edges, circles


def _work_geometry(points, circles, origin):
    def convert(p):
        q = tuple(Fraction(float(value) - float(base)) for value, base in zip(p, origin, strict=True))
        if any(abs(v + base - original) > _EPS for v, base, original in zip(q, origin, p, strict=True)):
            raise WorkbenchError("DEGENERATE_GEOMETRY", "工件坐标不能可靠表示斜凹外框或圆岛。")
        return q

    work_points = tuple(map(convert, points))
    if len(set(work_points)) != len(points):
        raise WorkbenchError("DEGENERATE_GEOMETRY", "工件坐标中的斜凹外框顶点重合。")
    work_edges = tuple(zip(work_points, work_points[1:] + work_points[:1], strict=True))
    work_circles = tuple((*convert((x, y)), radius, identifier) for x, y, radius, identifier in circles)
    return work_edges, work_circles


def _require_island_clearance(lo, hi, y, circles, radius):
    for cx, cy, r, identifier in circles:
        dx, dy = max(lo - cx, cx - hi, 0), y - cy
        if dx * dx + dy * dy < (r + radius) ** 2:
            raise WorkbenchError("DEGENERATE_GEOMETRY", f"无法保持整个扫描段到圆岛 {identifier} 的刀具余量。")


def raster_lines(entities: list[Entity], tool_radius: float, stepover: float,
                 origin: Point, stock: list[float]) -> tuple[Entity, list[Entity], list[tuple[int, Line]]]:
    border, islands, points, edges, circles = identify(entities)
    radius = Fraction(tool_radius)
    inset = radius + Fraction(pocket._CLEARANCE_MM)
    protected = _clearance(edges, circles, inset)
    _, base = slanted.raster_lines([border], tool_radius, stepover, origin, stock)
    if not base:
        raise WorkbenchError("POCKET_ISLAND_CLEARANCE", "没有可验证的斜凹区域基准扫描带。")
    ox, oy = map(Fraction, origin)
    work_edges, work_circles = _work_geometry(points, circles, (ox, oy))
    _clearance(work_edges, work_circles, inset)
    radius_sq = radius ** 2

    runs = []
    for row, line in base:
        ax, y = line.start
        bx = line.end[0]
        wy = Fraction(y)
        lo, hi = sorted(map(Fraction, (ax, bx)))
        forbidden = cutout._forbidden_intervals(wy + oy, ox, protected)
        pieces = list(cutout._allowed_intervals(lo, hi, forbidden))
        if not pieces:
            raise WorkbenchError("POCKET_ISLAND_CLEARANCE", "补偿后斜凹区域的某条扫描带没有可用刀心段。")
        for left, right in reversed(pieces) if bx < ax else pieces:
            if not lo <= left < right <= hi:
                raise WorkbenchError("DEGENERATE_GEOMETRY", "扣除圆岛后的区间超出已验证基准段。")
            a, b = float(left), float(right)
            fa, fb = Fraction(a), Fraction(b)
            frames = (
                (fa + ox, fb + ox, wy + oy, edges, circles),
                (fa, fb, wy, work_edges, work_circles),
                (Fraction(a + origin[0]), Fraction(b + origin[0]), Fraction(y + origin[1]), edges, circles),
            )
            for x1, x2, at_y, rim, keepouts in frames:
                slanted._require_cut(x1, x2, at_y, rim, radius_sq)
                _require_island_clearance(x1, x2, at_y, keepouts, radius)
            out = Line((b, y), (a, y)) if bx < ax else Line((a, y), (b, y))
            runs.append((row, out))
    return border, islands, runs
