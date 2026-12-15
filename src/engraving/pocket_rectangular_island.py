"""Bounded offline raster clips around one exact, explicitly assigned rectangular island."""

from fractions import Fraction
from itertools import pairwise
from math import ceil, ulp

from . import pocket, pocket_cutout_islands
from .document import Entity, WorkbenchError
from .geometry import Line, Point, bounds_of
from .segments import EPSILON

MODE = "rectangular_island_pocket"
VERIFICATION = "analytic_2d_rectangular_island_conservative_square_keepout"
_XY_LIMIT_MM = 1_000_000
_EPS = Fraction(EPSILON)


def _gap(outer, island):
    left, bottom, right, top = outer
    a, b, c, d = island
    return min(a - left, b - bottom, right - c, top - d)


def identify(entities: list[Entity]):
    # Callers must preserve the explicit pocket→island role order.
    if len(entities) != 2 or entities[0].id == entities[1].id:
        raise WorkbenchError("POCKET_SELECTION", "仅接受一个明确矩形外框和一个明确矩形保留岛。")
    for entity in entities:
        pocket.identify([entity])  # Exactly four true closed axis-aligned sides; not a bounding-box approximation.
    border, island = entities
    outer_box, island_box = (pocket_cutout_islands._box(bounds_of(entity.geometry)) for entity in entities)
    if any(abs(c) > _XY_LIMIT_MM for c in (*outer_box, *island_box)):
        raise WorkbenchError("TOO_COMPLEX", "矩形保留岛试算的原图坐标不得超过一百万毫米。")
    if _gap(outer_box, island_box) <= 0:
        raise WorkbenchError("POCKET_ISLAND_OUTSIDE", "矩形保留岛必须完整位于外框内，不能接触外框。")
    return border, island, outer_box, island_box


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


def _check_span(x1, x2, y, outer, island, radius):
    lo, hi = sorted((x1, x2))
    left, bottom, right, top = outer
    if hi - lo <= _EPS or min(lo - left, right - hi, y - bottom, top - y) < radius:
        raise WorkbenchError("DEGENERATE_GEOMETRY", "整个扫描段无法保留矩形外框的刀具净距。")
    if pocket_cutout_islands._distance_sq(lo, hi, y, island) < radius ** 2:
        raise WorkbenchError("DEGENERATE_GEOMETRY", "整个扫描段无法保留矩形岛的刀具净距。")


def raster_lines(entities: list[Entity], tool_radius: float, stepover: float, origin: Point, stock: list[float]):
    border, island, draw_outer, draw_island = identify(entities)
    radius, step = Fraction(tool_radius), Fraction(stepover)
    inset = radius + Fraction(pocket._CLEARANCE_MM)
    xo, yo = map(Fraction, origin)

    exact_outer, represented_outer = _work(draw_outer, (xo, yo))
    exact_island, represented_island = _work(draw_island, (xo, yo))
    stock = tuple(map(Fraction, stock))
    for left, bottom, right, top in (exact_outer, represented_outer):
        if not (stock[0] <= left and stock[1] <= bottom and right <= stock[2] and top <= stock[3]):
            raise WorkbenchError("OUT_OF_BOUNDS", "矩形外框超出所声明的毛坯。")
    # In the emitted work frame honor both the exact translated boundary and its nearest binary64 form.
    def conservative(a, b, lower, upper):
        return tuple(f(a[i], b[i]) for i, f in enumerate((lower, lower, upper, upper)))

    outer = conservative(exact_outer, represented_outer, max, min)
    protected = conservative(exact_island, represented_island, min, max)
    minimum_corridor = 2 * inset + _EPS
    if min(_gap(draw_outer, draw_island), _gap(outer, protected)) <= minimum_corridor:
        raise WorkbenchError("POCKET_ISLAND_CLEARANCE", "矩形岛和外框的四侧均须留出正的补偿通道。")

    xmin, ymin, xmax, ymax = _centre_bounds(outer, inset)
    # Use a conservative square-corner buffer around the *actual* rectangle.
    # This can leave more material at island corners than a circular corner buffer.
    i_left, i_bottom, i_right, i_top = _centre_bounds(protected, -inset)
    knots = (ymin, i_bottom, i_top, ymax)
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
        blocked = ((i_left, i_right),) if i_bottom < y < i_top else ()
        pieces = list(pocket_cutout_islands._allowed_intervals(xmin, xmax, blocked))
        if len(pieces) != (2 if blocked else 1):
            raise WorkbenchError("POCKET_ISLAND_CLEARANCE", "补偿后不能保留完整的矩形岛扫描区间。")
        oriented = ((b, a) for a, b in reversed(pieces)) if row % 2 else iter(pieces)
        for start, end in oriented:
            ax, bx = float(start), float(end)
            _check_span(Fraction(ax), Fraction(bx), y, outer, protected, radius)
            _check_span(Fraction(ax + origin[0]), Fraction(bx + origin[0]), draw_y,
                        draw_outer, draw_island, radius)
            runs.append((row, Line((ax, yy), (bx, yy))))

    return border, island, runs
