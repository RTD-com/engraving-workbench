"""Bounded offline raster clips around explicitly assigned exact rectangular islands."""

from fractions import Fraction
from itertools import pairwise
from math import ceil, ulp

from . import pocket, pocket_cutout_islands
from .document import Entity, WorkbenchError
from .geometry import Line, Point, bounds_of
from .segments import EPSILON

MODE = "rectangular_island_pocket"
PAIR_MODE = "two_rectangular_islands_pocket"
OFFLINE_MODES = (MODE, PAIR_MODE)
VERIFICATION = "analytic_2d_rectangular_island_conservative_square_keepout"
PAIR_VERIFICATION = "analytic_2d_two_rectangular_islands_conservative_square_keepouts"
_XY_LIMIT_MM = 1_000_000
_EPS = Fraction(EPSILON)


def _gap(outer, island):
    left, bottom, right, top = outer
    a, b, c, d = island
    return min(a - left, b - bottom, right - c, top - d)


def _rectangle_box(entity):
    return pocket_cutout_islands._box(bounds_of(entity.geometry))


def _separation(a, b):
    # Positive iff the closed rectangles are strictly separated on an axis.
    return max(a[0] - b[2], b[0] - a[2], a[1] - b[3], b[1] - a[3])


def native_rectangle_pair(entities):
    """Shape-only gate: separate from a successful containment or clearance review."""
    if len(entities) != 3:
        return False
    try:
        for entity in entities:
            pocket.identify([entity])
    except WorkbenchError:
        return False
    return True


def pair_relation(islands):
    gap = _separation(*map(_rectangle_box, islands))
    return "separate" if gap > 0 else "touching" if gap == 0 else "overlap_or_nested"


def _drawing_boxes(entities):
    for entity in entities:
        pocket.identify([entity])  # Four true closed axis-aligned sides, not a bounding-box approximation.
    boxes = tuple(map(_rectangle_box, entities))
    if any(abs(value) > _XY_LIMIT_MM for box in boxes for value in box):
        raise WorkbenchError("TOO_COMPLEX", "矩形保留岛试算的原图坐标不得超过一百万毫米。")
    outer, *islands = boxes
    if any(_gap(outer, island) <= 0 for island in islands):
        raise WorkbenchError("POCKET_ISLAND_OUTSIDE", "矩形保留岛必须完整位于外框内，不能接触外框。")
    return outer, tuple(islands)


def identify(entities: list[Entity]):
    # Callers must preserve explicit pocket→island role order.
    if len(entities) != 2 or entities[0].id == entities[1].id:
        raise WorkbenchError("POCKET_SELECTION", "仅接受一个明确矩形外框和一个明确矩形保留岛。")
    outer, (island,) = _drawing_boxes(entities)
    return entities[0], entities[1], outer, island


def identify_pair(entities: list[Entity]):
    if len(entities) != 3 or len({entity.id for entity in entities}) != 3:
        raise WorkbenchError("POCKET_SELECTION", "仅接受一个明确矩形外框和两个不同的矩形保留岛。")
    outer, islands = _drawing_boxes(entities)
    if _separation(*islands) <= 0:
        raise WorkbenchError("POCKET_ISLAND_CLEARANCE", "两个原矩形岛必须严格相离，不可接触、相交或套叠。")
    return entities[0], tuple(entities[1:]), outer, islands


def _work(box, origin):
    exact = tuple(c - shift for c, shift in zip(box, (*origin, *origin), strict=True))
    if any(abs(c) > _XY_LIMIT_MM for c in exact):
        raise WorkbenchError("TOO_COMPLEX", "矩形保留岛试算的工件坐标不得超过一百万毫米。")
    represented = tuple(Fraction(float(c)) for c in exact)
    if not represented[0] < represented[2] or not represented[1] < represented[3]:
        raise WorkbenchError("DEGENERATE_GEOMETRY", "矩形补偿前在实际工件坐标中已无法保持宽高。")
    return exact, represented


def _centre_bounds(box, inset):
    left, bottom, right, top = box
    return left + inset, bottom + inset, right - inset, top - inset


def _check_span(x1, x2, y, outer, islands, radius, *, strict):
    def ample(value, limit):
        return value > limit if strict else value >= limit

    lo, hi = sorted((x1, x2))
    left, bottom, right, top = outer
    if hi - lo <= _EPS or not ample(min(lo - left, right - hi, y - bottom, top - y), radius):
        raise WorkbenchError("DEGENERATE_GEOMETRY", "整个扫描段无法保留矩形外框的刀具净距。")
    for island in islands:
        if not ample(pocket_cutout_islands._distance_sq(lo, hi, y, island), radius ** 2):
            raise WorkbenchError("DEGENERATE_GEOMETRY", "整个扫描段无法保留矩形岛的刀具净距。")


def raster_lines(entities: list[Entity], tool_radius: float, stepover: float, origin: Point, stock: list[float]):
    border, island, draw_outer, draw_island = identify(entities)
    return border, island, _raster(draw_outer, (draw_island,), tool_radius, stepover, origin, stock)


def raster_pair_lines(entities: list[Entity], tool_radius: float, stepover: float, origin: Point, stock: list[float]):
    border, islands, draw_outer, draw_islands = identify_pair(entities)
    return border, islands, _raster(draw_outer, draw_islands, tool_radius, stepover, origin, stock)


def _raster(draw_outer, draw_islands, tool_radius, stepover, origin, stock):
    radius, step = Fraction(tool_radius), Fraction(stepover)
    inset = radius + Fraction(pocket._CLEARANCE_MM)
    work_origin = tuple(map(Fraction, origin))
    exact_outer, represented_outer = _work(draw_outer, work_origin)
    work_islands = tuple(_work(island, work_origin) for island in draw_islands)
    stock = tuple(map(Fraction, stock))
    for left, bottom, right, top in (exact_outer, represented_outer):
        if not (stock[0] <= left and stock[1] <= bottom and right <= stock[2] and top <= stock[3]):
            raise WorkbenchError("OUT_OF_BOUNDS", "矩形外框超出所声明的毛坯。")

    # Honor both the exact translated boundary and its nearest binary64 form.
    def conservative(a, b, lower, upper):
        return tuple(f(a[i], b[i]) for i, f in enumerate((lower, lower, upper, upper)))

    outer = conservative(exact_outer, represented_outer, max, min)
    protected = tuple(conservative(*box, min, max) for box in work_islands)
    minimum_corridor = 2 * inset + _EPS
    if any(min(_gap(draw_outer, island), _gap(outer, buffered)) <= minimum_corridor
           for island, buffered in zip(draw_islands, protected, strict=True)):
        raise WorkbenchError("POCKET_ISLAND_CLEARANCE", "矩形岛和外框的四侧均须留出正的补偿通道。")
    two_islands = len(protected) == 2
    if two_islands and min(_separation(*draw_islands), _separation(*protected)) <= minimum_corridor:
        raise WorkbenchError("POCKET_ISLAND_CLEARANCE", "两个矩形岛的方角补偿区必须严格分离，且留下正的扫描通道。")

    xmin, ymin, xmax, ymax = _centre_bounds(outer, inset)
    # A conservative square-corner keepout may leave more material than a circular corner buffer.
    keepouts = tuple(_centre_bounds(box, -inset) for box in protected)
    knots = sorted({ymin, ymax, *(y for box in keepouts for y in (box[1], box[3]))})
    # Give work- and drawing-frame rounding room, but certify the actual step without an epsilon.
    reserve = 4 * Fraction(max(ulp(float(y)) for y in (ymin, ymax, draw_outer[1], draw_outer[3])))
    available_step = step - reserve
    if available_step <= 0:
        raise WorkbenchError("DEGENERATE_GEOMETRY", "不能可靠表示声明的最大扫描步距。")
    counts = tuple(ceil((b - a) / available_step) for a, b in pairwise(knots))
    if sum(counts) + 1 > pocket.MAX_SCAN_ROWS:
        raise WorkbenchError("TOO_COMPLEX", f"矩形保留岛最多生成 {pocket.MAX_SCAN_ROWS} 行。")
    rows = [ymin]
    for (a, b), n in zip(pairwise(knots), counts, strict=True):
        rows.extend(a + (b - a) * i / n for i in range(1, n + 1))

    runs = []
    prior = None
    for row, ideal_y in enumerate(rows):
        yy = float(ideal_y)
        y, draw_y = Fraction(yy), Fraction(yy + origin[1])
        if prior is not None and not all(0 < value - previous <= step
                                         for value, previous in zip((y, draw_y), prior, strict=True)):
            raise WorkbenchError("DEGENERATE_GEOMETRY", "实际工件或图纸行距未能满足声明步距。")
        prior = y, draw_y
        blocked = sorted((left, right) for left, bottom, right, top in keepouts if bottom < y < top)
        pieces = list(pocket_cutout_islands._allowed_intervals(xmin, xmax, blocked))
        # Never merge active keepouts or silently drop an intervening interval.
        if len(pieces) != len(blocked) + 1:
            raise WorkbenchError("POCKET_ISLAND_CLEARANCE", "补偿后不能保留完整的矩形岛扫描区间。")
        oriented = ((b, a) for a, b in reversed(pieces)) if row % 2 else iter(pieces)
        for start, end in oriented:
            ax, bx = float(start), float(end)
            _check_span(Fraction(ax), Fraction(bx), y, outer, protected, radius, strict=two_islands)
            _check_span(Fraction(ax + origin[0]), Fraction(bx + origin[0]), draw_y,
                        draw_outer, draw_islands, radius, strict=two_islands)
            runs.append((row, Line((ax, yy), (bx, yy))))
    return runs
