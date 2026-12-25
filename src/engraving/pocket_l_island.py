"""Offline-only protection of one native orthogonal six-vertex L island."""

from fractions import Fraction as F

from . import pocket, pocket_cutout_islands, pocket_linear_island_raster as raster
from . import pocket_rectangular_island as rectangular, pocket_slanted as exact
from .document import Entity, WorkbenchError
from .geometry import Line, Point

MODE = "orthogonal_l_island_pocket"
VERIFICATION = "analytic_2d_orthogonal_l_island_square_buffer_union"
BUFFER = "orthogonal_l_rectangle_union_square_buffer"


def _arms(outer, notch, opens_left, opens_bottom):
    left, bottom, right, top = outer
    a, b, c, d = notch
    x_cut = c if opens_left else a
    y_cut = d if opens_bottom else b
    opens_at_x_edge = a == left if opens_left else c == right
    opens_at_y_edge = b == bottom if opens_bottom else d == top
    if (not opens_at_x_edge or not opens_at_y_edge
            or min(x_cut - left, right - x_cut, y_cut - bottom, top - y_cut) <= raster.EPS):
        raise WorkbenchError("DEGENERATE_GEOMETRY", "无法保持 L 岛的两条原臂和矩形缺角。")
    # A full-height vertical arm plus a full-width horizontal arm. Their
    # exact union restores the L, and neither includes the missing corner.
    vertical = (x_cut, bottom, right, top) if opens_left else (left, bottom, x_cut, top)
    horizontal = (left, y_cut, right, top) if opens_bottom else (left, bottom, right, y_cut)
    return vertical, horizontal


def identify(entities: list[Entity]):
    if len(entities) != 2 or entities[0].id == entities[1].id:
        raise WorkbenchError("POCKET_SELECTION", "须明确选择一个原生矩形外框和一个原生正交 L 岛。")
    border, island = entities
    pocket.identify([border])
    _, island_bounds, notch_bounds = pocket.identify_corner([island])
    outer = rectangular._rectangle_box(border)
    island_box = pocket_cutout_islands._box(island_bounds)
    notch = pocket_cutout_islands._box(notch_bounds)
    if any(abs(x) > pocket._NOTCHED_XY_LIMIT_MM for x in outer):
        raise WorkbenchError("TOO_COMPLEX", "原矩形外框坐标不得超过一百万毫米。")
    if rectangular._gap(outer, island_box) <= 0:
        raise WorkbenchError("POCKET_ISLAND_OUTSIDE", "原 L 岛必须严格位于原矩形外框内。")
    opens_left, opens_bottom = notch[0] == island_box[0], notch[1] == island_box[1]
    _arms(island_box, notch, opens_left, opens_bottom)
    return border, island, outer, island_box, notch, opens_left, opens_bottom


def _trim_notch(notch, inset, opens_left, opens_bottom):
    left, bottom, right, top = notch
    return (left if opens_left else left + inset,
            bottom if opens_bottom else bottom + inset,
            right - inset if opens_left else right,
            top - inset if opens_bottom else top)


def _open_notch(box):
    a, b, c, d = box
    if min(c - a, d - b) <= raster.EPS:
        raise WorkbenchError("POCKET_ISLAND_CLEARANCE", "L 岛的原凹角在方形补偿后没有可表示的开放扫描空间。")
    return box


def _blocked_sections(y, buffered_arms):
    intervals = sorted((a, c) for a, b, c, d in buffered_arms if b <= y <= d)
    if not intervals:
        return []
    lo, hi = intervals[0]
    for a, b in intervals[1:]:
        # A true L is horizontally connected. Separate fragments at the same
        # height would mean the exact/represented union was not proved to retain it.
        if a >= hi:
            raise WorkbenchError("DEGENERATE_GEOMETRY", "不能可靠保持 L 岛补偿扫描区间的重叠。")
        hi = max(hi, b)
    return [(lo, hi)]


def _enters_notch(x1, x2, y, box):
    left, low, right, high = box
    return low < y < high and min(max(x1, x2), right) - max(min(x1, x2), left) > raster.EPS


def raster_lines(entities: list[Entity], tool_radius: float, stepover: float, origin: Point, stock: list[float]):
    border, island, draw_outer, draw_island, draw_notch, opens_left, opens_bottom = identify(entities)
    radius, step = F(tool_radius), F(stepover)
    inset = radius + F(pocket._CLEARANCE_MM)
    shift = tuple(map(F, origin))
    outer = raster.working_outer(draw_outer, shift, stock)
    centre = rectangular._centre_bounds(outer, inset)
    work_islands, work_notches = rectangular._work(draw_island, shift), rectangular._work(draw_notch, shift)
    buffered_arms = []
    for island_box, notch in zip(work_islands, work_notches, strict=True):
        original_arms = _arms(island_box, notch, opens_left, opens_bottom)
        # Minkowski dilation distributes across this exact union. Do not
        # subtract an inflated bounding box or a convex hull of the L.
        buffered_arms.extend(rectangular._centre_bounds(arm, -inset) for arm in original_arms)
        raster.require_corridor(centre, rectangular._centre_bounds(island_box, -inset), "L 岛")
    raster.require_corridor(rectangular._centre_bounds(draw_outer, inset),
                            rectangular._centre_bounds(draw_island, -inset), "L 岛")
    draw_cutout = _open_notch(_trim_notch(draw_notch, inset, opens_left, opens_bottom))
    work_cutout = _open_notch(raster.intersect_boxes(
        *(_trim_notch(box, inset, opens_left, opens_bottom) for box in work_notches)
    ))
    xmin, ymin, xmax, ymax = centre
    anchors = (ymin, min(box[1] for box in buffered_arms), (work_cutout[1] + work_cutout[3]) / 2,
               max(box[3] for box in buffered_arms), ymax)
    knots = tuple(sorted(set(anchors)))
    draw_points = tuple(exact._point(v.xy) for v in island.geometry.vertices)
    exact_points = tuple(exact._delta(p, shift) for p in draw_points)
    represented_points = tuple(tuple(F(float(x)) for x in p) for p in exact_points)
    work_edges = (raster.edges(exact_points), raster.edges(represented_points))
    draw_edges = (raster.edges(draw_points),)
    runs, witnessed_cutout = [], False
    for row, yy, y, draw_y in raster.scan_rows(knots, draw_outer, origin[1], step, "正交 L 保留岛"):
        blocked = _blocked_sections(y, buffered_arms)
        allowed = list(pocket_cutout_islands._allowed_intervals(xmin, xmax, blocked))
        if len(allowed) != len(blocked) + 1:
            raise WorkbenchError("POCKET_ISLAND_CLEARANCE", "L 岛两侧不能保留完整扫描段。")
        oriented = ((b, a) for a, b in reversed(allowed)) if row % 2 else iter(allowed)
        for start, end in oriented:
            ax, bx = float(start), float(end)
            x1, x2 = F(ax), F(bx)
            dx1, dx2 = F(ax + origin[0]), F(bx + origin[0])
            raster.check_span((x1, y), (x2, y), outer, work_edges, radius, "L 岛")
            raster.check_span((dx1, draw_y), (dx2, draw_y), draw_outer, draw_edges, radius, "L 岛")
            witnessed_cutout |= (_enters_notch(x1, x2, y, work_cutout)
                                 and _enters_notch(dx1, dx2, draw_y, draw_cutout))
            runs.append((row, Line((ax, yy), (bx, yy))))
    if not witnessed_cutout:
        raise WorkbenchError("DEGENERATE_GEOMETRY", "没有在工件及回映图纸中证实进入 L 岛原凹角的有限扫描段。")
    return border, island, runs
