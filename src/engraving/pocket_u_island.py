"""Offline-only raster around one native eight-vertex orthogonal U island."""

from fractions import Fraction as F

from . import pocket, pocket_cutout_islands as clip, pocket_linear_island_raster as raster
from . import pocket_rectangular_island as rect
from .document import Entity, WorkbenchError
from .geometry import Line, Point
from .toolpath_model import Motion

MODE = "orthogonal_u_island_pocket"
VERIFICATION = "analytic_2d_orthogonal_u_island_square_buffer_union"
BUFFER = "orthogonal_u_three_rectangle_union_square_buffer"


def _gaps(box, notch):
    left, low, right, high = box
    a, b, c, d = notch
    return a-left, b-low, right-c, high-d


def _solid_parts(box, notch, opening):
    """Partition the original solid into a base and two genuine legs."""
    x, y, u, v = box
    a, b, c, d = notch
    gaps = _gaps(box, notch)
    if (gaps[opening] != 0 or any(gap <= raster.EPS for i, gap in enumerate(gaps) if i != opening)
            or min(c-a, d-b) <= raster.EPS):
        raise WorkbenchError("DEGENERATE_GEOMETRY", "不能同时严格保留 U 岛的原入口、两个原臂和缺口底部。")
    if opening == 0:
        return ((c, y, u, v), (x, y, c, b), (x, d, c, v))
    if opening == 1:
        return ((x, d, u, v), (x, y, a, d), (c, y, u, d))
    if opening == 2:
        return ((x, y, a, v), (a, y, u, b), (a, d, u, v))
    return ((x, y, u, b), (x, b, a, v), (c, b, u, v))


def identify(entities: list[Entity]):
    if len(entities) != 2 or entities[0].id == entities[1].id:
        raise WorkbenchError("POCKET_SELECTION", "仅接受一个明确矩形外框和一个原生正交 U 岛。")
    rim, island = entities
    pocket.identify([rim])
    # This existing recognizer compares all eight original ring edges with one
    # side-opening rectangular notch, including the actual cyclic adjacency.
    _, bounds, notch = pocket.identify_notched([island])
    outer, box, channel = rect._rectangle_box(rim), clip._box(bounds), clip._box(notch)
    if any(abs(v) > pocket._NOTCHED_XY_LIMIT_MM for v in outer):
        raise WorkbenchError("TOO_COMPLEX", "原矩形外框的坐标不得超过一百万毫米。")
    if rect._gap(outer, box) <= 0:
        raise WorkbenchError("POCKET_ISLAND_OUTSIDE", "原生 U 岛必须严格位于原矩形外框内。")
    openings = [i for i, gap in enumerate(_gaps(box, channel)) if gap == 0]
    if len(openings) != 1:
        raise WorkbenchError("NOTCHED_POCKET_REQUIRED", "U 岛凹口只能在一条原边内部开口，不能跨角。")
    opening, = openings
    _solid_parts(box, channel, opening)
    return rim, island, outer, box, channel, opening


def _channel_interior(notch, inset, opening):
    # Only the three blocked sides of the channel need to be inset. The
    # remaining side is its real open mouth, not an additional protection wall.
    a, b, c, d = notch
    return (a + (inset if opening != 0 else 0), b + (inset if opening != 1 else 0),
            c - (inset if opening != 2 else 0), d - (inset if opening != 3 else 0))


def _require_open(channel):
    a, b, c, d = channel
    if min(c-a, d-b) <= raster.EPS:
        raise WorkbenchError("POCKET_ISLAND_CLEARANCE", "U 岛原凹道经方形补偿后须仍有严格为正且可表示的入口和深度。")


def _cover(a, b):
    # Only cover the two coordinate representations of this one solid piece,
    # not the bounding rectangle or hull of the nonconvex island.
    return tuple(fn(x, y) for fn, x, y in zip((min, min, max, max), a, b, strict=True))


def _enters(x1, x2, y, channel):
    a, b, c, d = channel
    return b < y < d and min(max(x1, x2), c) - max(min(x1, x2), a) > raster.EPS


def _channels(drawn_notch, exact_notch, actual_notch, inset, opening):
    drawn = _channel_interior(drawn_notch, inset, opening)
    work = raster.intersect_boxes(_channel_interior(exact_notch, inset, opening),
                                   _channel_interior(actual_notch, inset, opening))
    _require_open(drawn)
    _require_open(work)
    return drawn, work


def _cut_enters_both(ax, bx, yy, origin, drawn_channel, work_channel):
    return (_enters(F(ax), F(bx), F(yy), work_channel)
            and _enters(F(ax + origin[0]), F(bx + origin[0]), F(yy + origin[1]), drawn_channel))


def require_channel_cut_layers(entities, operation):
    """Independently bind the raster's channel predicate to actual typed cuts, not report flags."""
    rim, _, _, _, drawn_notch, opening = identify(entities)
    origin = operation.frame.origin
    exact, actual = rect._work(drawn_notch, tuple(map(F, origin)))
    inset = F(operation.tool.diameter_mm / 2) + F(pocket._CLEARANCE_MM)
    channels = _channels(drawn_notch, exact, actual, inset, opening)
    witnessed, levels = set(), set()
    for step in operation.steps:
        if (not isinstance(step, Motion) or step.entity_id != rim.id or step.arc is not None or step.path_ref is None
                or step.motion not in ("cut", "connect", "approach", "retract")):
            raise WorkbenchError("INVALID_TOOLPATH", "U 岛快照含不属于当前原外框的直线动作。")
        level = step.path_ref[0]
        levels.add(level)
        if step.motion != "cut":
            continue
        ax, y, z = step.start
        bx, by, bz = step.end
        if y != by or z != bz or z >= 0 or ax == bx or step.path_closed is not False:
            raise WorkbenchError("INVALID_TOOLPATH", "U 岛快照只接受当前外框的定深水平有限切线。")
        if level not in witnessed and _cut_enters_both(ax, bx, y, origin, *channels):
            witnessed.add(level)
    if not levels or witnessed != levels:
        raise WorkbenchError("INVALID_TOOLPATH", "U 岛实际冻结切线未在每个返回层进入工件和回映图纸的原凹道。")


def raster_lines(entities: list[Entity], tool_radius: float, stepover: float, origin: Point, stock: list[float]):
    rim, island, drawn_rim, drawn_box, drawn_notch, opening = identify(entities)
    if any(abs(value) > pocket._NOTCHED_XY_LIMIT_MM for value in origin):
        raise WorkbenchError("TOO_COMPLEX", "U 岛试算的绝对工件原点不得超过一百万毫米。")
    radius, step = F(tool_radius), F(stepover)
    inset = radius + F(pocket._CLEARANCE_MM)
    shift = tuple(map(F, origin))
    working_rim = raster.working_outer(drawn_rim, shift, stock)
    centre = rect._centre_bounds(working_rim, inset)
    exact_box, actual_box = rect._work(drawn_box, shift)
    exact_notch, actual_notch = rect._work(drawn_notch, shift)
    exact_parts = _solid_parts(exact_box, exact_notch, opening)
    actual_parts = _solid_parts(actual_box, actual_notch, opening)
    # The global box is used only to require a positive EXTERIOR corridor
    # on all four sides. Cutting exclusions below are the three actual parts.
    raster.require_corridor(rect._centre_bounds(drawn_rim, inset), rect._centre_bounds(drawn_box, -inset), "U 岛")
    raster.require_corridor(centre, rect._centre_bounds(_cover(exact_box, actual_box), -inset), "U 岛")
    drawn_channel, work_channel = _channels(drawn_notch, exact_notch, actual_notch, inset, opening)
    protected = tuple(rect._centre_bounds(_cover(a, b), -inset)
                      for a, b in zip(exact_parts, actual_parts, strict=True))
    # Minkowski square dilation distributes over the three-piece union.
    xmin, ymin, xmax, ymax = centre
    knots = sorted({ymin, ymax, (work_channel[1]+work_channel[3])/2,
                    *(y for part in protected for y in (part[1], part[3]))})
    drawing_points = tuple((F(v.x), F(v.y)) for v in island.geometry.vertices)
    work_points = tuple((x-shift[0], y-shift[1]) for x, y in drawing_points)
    actual_points = tuple((F(float(x)), F(float(y))) for x, y in work_points)
    work_edges = (raster.edges(work_points), raster.edges(actual_points))
    drawing_edges = (raster.edges(drawing_points),)
    runs, witnessed = [], False
    for row, yy, y, drawing_y in raster.scan_rows(knots, drawn_rim, origin[1], step, "正交 U 保留岛"):
        blocked = sorted((a, c) for a, b, c, d in protected if b <= y <= d)
        allowed = list(clip._allowed_intervals(xmin, xmax, blocked))
        if not allowed:
            raise WorkbenchError("POCKET_ISLAND_CLEARANCE", "U 岛补偿扫描行没有可证的切段。")
        oriented = ((b, a) for a, b in reversed(allowed)) if row % 2 else iter(allowed)
        for a, b in oriented:
            ax, bx = float(a), float(b)
            x1, x2 = F(ax), F(bx)
            px, qx = F(ax + origin[0]), F(bx + origin[0])
            raster.check_span((x1, y), (x2, y), working_rim, work_edges, radius, "U 岛")
            raster.check_span((px, drawing_y), (qx, drawing_y), drawn_rim, drawing_edges, radius, "U 岛")
            witnessed = witnessed or _cut_enters_both(ax, bx, yy, origin, drawn_channel, work_channel)
            runs.append((row, Line((ax, yy), (bx, yy))))
    if not witnessed:
        raise WorkbenchError("DEGENERATE_GEOMETRY", "实际有限切段没有在工件和回映图纸中同时进入原 U 岛凹道。")
    return rim, island, runs
