"""Exact row spacing and segment guards shared by scoped straight-edge island trials."""

from fractions import Fraction as F
from itertools import pairwise
from math import ceil, ulp

from . import pocket, pocket_rectangular_island as rectangular, pocket_slanted as exact
from .document import WorkbenchError
from .segments import EPSILON

EPS = F(EPSILON)


def edges(points):
    return tuple(zip(points, points[1:] + points[:1], strict=True))


def intersect_boxes(a, b):
    return tuple(fn(x, y) for fn, x, y in zip((max, max, min, min), a, b, strict=True))


def working_outer(draw_outer, origin, stock):
    exact_outer, represented_outer = rectangular._work(draw_outer, origin)
    left, bottom, right, top = map(F, stock)
    for a, b, c, d in (exact_outer, represented_outer):
        if not (left <= a < c <= right and bottom <= b < d <= top):
            raise WorkbenchError("OUT_OF_BOUNDS", "原矩形外框超出声明毛坯。")
    # Honour both work-frame representations of the original rim.
    return intersect_boxes(exact_outer, represented_outer)


def require_corridor(centre, protected, name):
    lo, bottom, hi, top = centre
    a, b, c, d = protected
    if min(a - lo, b - bottom, hi - c, top - d) <= EPS:
        raise WorkbenchError("POCKET_ISLAND_CLEARANCE", f"{name}方形补偿区与外框之间四侧均须留有正的扫描通道。")


def check_span(a, b, outer, boundary_sets, radius, name):
    left, bottom, right, top = outer
    lo, hi = sorted((a[0], b[0]))
    y = a[1]
    if hi - lo <= EPS or min(lo - left, right - hi, y - bottom, top - y) <= radius:
        raise WorkbenchError("DEGENERATE_GEOMETRY", "整个扫描段无法严格保留原外框的刀具净距。")
    threshold = radius ** 2
    for ring in boundary_sets:
        if exact._inside(a, ring) or exact._inside(b, ring) or any(
            exact._segment_distance_sq(a, b, c, d) <= threshold for c, d in ring
        ):
            raise WorkbenchError("DEGENERATE_GEOMETRY", f"整个扫描段无法严格保留原{name}有限边的刀具净距。")


def scan_rows(knots, draw_outer, dy, step, name):
    """Emit actual horizontal rows only when both represented frames honour step."""
    ymin, ymax = knots[0], knots[-1]
    reserve = 4 * F(max(ulp(float(y)) for y in (ymin, ymax, draw_outer[1], draw_outer[3])))
    spacing = step - reserve
    if spacing <= 0:
        raise WorkbenchError("DEGENERATE_GEOMETRY", "不能可靠表示声明的最大扫描步距。")
    counts = tuple(ceil((b - a) / spacing) for a, b in pairwise(knots))
    if sum(counts) + 1 > pocket.MAX_SCAN_ROWS:
        raise WorkbenchError("TOO_COMPLEX", f"{name}最多生成 {pocket.MAX_SCAN_ROWS} 行。")
    rows = [ymin]
    for (a, b), n in zip(pairwise(knots), counts, strict=True):
        rows.extend(a + (b - a) * i / n for i in range(1, n + 1))

    prior = None
    for row, ideal_y in enumerate(rows):
        yy = float(ideal_y)
        y, draw_y = F(yy), F(yy + dy)
        if prior is not None and not all(0 < here - earlier <= step
                                         for here, earlier in zip((y, draw_y), prior, strict=True)):
            raise WorkbenchError("DEGENERATE_GEOMETRY", "实际工件或回映图纸行距无法满足声明步距。")
        prior = y, draw_y
        yield row, yy, y, draw_y
