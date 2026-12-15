"""Offline square-buffer raster of an exact orthogonal L rim with one rectangular island."""

from fractions import Fraction as F

from . import pocket, pocket_cutout_islands, pocket_l_island, pocket_linear_island_raster as raster
from . import pocket_rectangular_island as rect, pocket_slanted as exact
from .document import Entity, WorkbenchError
from .geometry import Line, Point

MODE = "orthogonal_l_perimeter_rectangular_island_pocket"
VERIFICATION = "analytic_2d_l_perimeter_rectangular_island_square_clearance"
BUFFER = "orthogonal_l_perimeter_and_rectangular_island_square_buffer"


def identify(entities: list[Entity]):
    if len(entities) != 2 or entities[0].id == entities[1].id:
        raise WorkbenchError("POCKET_SELECTION", "须明确给出一个原生正交 L 外框及一个原生矩形岛。")
    rim, island = entities
    _, outer, corner = pocket.identify_corner([rim])
    pocket.identify([island])
    outer, corner = pocket_cutout_islands._box(outer), pocket_cutout_islands._box(corner)
    island_box = rect._rectangle_box(island)
    if min(rect._gap(outer, island_box), rect._separation(corner, island_box)) <= 0:
        raise WorkbenchError("POCKET_ISLAND_OUTSIDE", "原矩形岛须整体严格位于 L 外框内，不能进入或接触原缺角。")
    return rim, island, outer, corner, island_box


def _cover(a, b):
    return tuple(fn(x, y) for fn, x, y in zip((min, min, max, max), a, b, strict=True))


def _positive(box):
    return min(box[2] - box[0], box[3] - box[1]) > raster.EPS


def _arm_interiors(outer, corner, opens_left, opens_bottom, inset):
    vertical, horizontal = pocket_l_island._arms(outer, corner, opens_left, opens_bottom)
    # The two witness boxes are in distinct extensions, not in the shared elbow:
    # the long vertical arm at the missing corner's Y, the horizontal arm at its X.
    vertical_end = (vertical[0], corner[1], vertical[2], corner[3])
    horizontal_end = (corner[0], horizontal[1], corner[2], horizontal[3])
    arms = tuple(rect._centre_bounds(box, inset) for box in (vertical_end, horizontal_end))
    if not all(map(_positive, arms)):
        raise WorkbenchError("POCKET_CLEARANCE", "L 外框两条独有臂区必须都留下可表示的刀具净距。")
    return arms


def _contains_cut(a, b, box):
    left, bottom, right, top = box
    lo, hi = sorted((a[0], b[0]))
    return bottom < a[1] < top and min(hi, right) - max(lo, left) > raster.EPS


def _rings(rim, island, shift):
    original = tuple(tuple(exact._point(v.xy) for v in e.geometry.vertices) for e in (rim, island))
    translated = tuple(tuple(exact._delta(point, shift) for point in ring) for ring in original)
    represented = tuple(tuple(tuple(F(float(x)) for x in point) for point in ring) for ring in translated)
    return tuple(tuple(raster.edges(ring) for ring in pair) for pair in (original, translated, represented))


def _check_span(a, b, rings, radius_sq):
    rim, island = rings
    if (abs(b[0] - a[0]) <= raster.EPS or not all(exact._inside(p, rim) and not exact._inside(p, island)
                                                for p in (a, b))
            or any(exact._segment_distance_sq(a, b, c, d) <= radius_sq for c, d in (*rim, *island))):
        raise WorkbenchError("DEGENERATE_GEOMETRY", "工件或回映的完整扫描段未严格保留原 L 外框与矩形岛的刀具净距。")


def _buffers(outer, corner, island, inset):
    centre = rect._centre_bounds(outer, inset)
    protected, excluded = (rect._centre_bounds(box, -inset) for box in (island, corner))
    raster.require_corridor(centre, protected, "矩形岛")
    if rect._separation(protected, excluded) <= raster.EPS:
        raise WorkbenchError("POCKET_ISLAND_CLEARANCE", "矩形岛与 L 外框的原缺角之间没有足够的补偿通道。")
    return centre, excluded, protected


def raster_lines(entities: list[Entity], tool_radius: float, stepover: float, origin: Point, stock: list[float]):
    rim, island, draw_outer, draw_corner, draw_island = identify(entities)
    if any(abs(value) > pocket._NOTCHED_XY_LIMIT_MM for value in origin):
        raise WorkbenchError("TOO_COMPLEX", "L 外框试算的绝对工件原点不得超过一百万毫米。")
    shift = tuple(map(F, origin))
    radius, step = F(tool_radius), F(stepover)
    inset, radius_sq = radius + F(pocket._CLEARANCE_MM), radius ** 2
    opens_left, opens_bottom = draw_corner[0] == draw_outer[0], draw_corner[1] == draw_outer[1]
    draw_arms = _arm_interiors(draw_outer, draw_corner, opens_left, opens_bottom, inset)
    _buffers(draw_outer, draw_corner, draw_island, inset)

    outer = raster.working_outer(draw_outer, shift, stock)
    corner = _cover(*rect._work(draw_corner, shift))
    work_island = _cover(*rect._work(draw_island, shift))
    exact_outer, represented_outer = rect._work(draw_outer, shift)
    exact_corner, represented_corner = rect._work(draw_corner, shift)
    work_arms = tuple(raster.intersect_boxes(a, b) for a, b in zip(
        _arm_interiors(exact_outer, exact_corner, opens_left, opens_bottom, inset),
        _arm_interiors(represented_outer, represented_corner, opens_left, opens_bottom, inset), strict=True,
    ))
    if not all(map(_positive, work_arms)):
        raise WorkbenchError("DEGENERATE_GEOMETRY", "工件的两种坐标表示不能同时保留原 L 外框的两条臂。")
    centre, excluded, protected = _buffers(outer, corner, work_island, inset)

    xmin, ymin, xmax, ymax = centre
    knots = sorted({ymin, ymax, protected[1], protected[3],
                    *((b + d) / 2 for _, b, _, d in work_arms)})
    draw_rings, exact_rings, represented_rings = _rings(rim, island, shift)
    runs, witnessed = [], [False, False]
    # A square exclusion is conservative around the true reentrant corner; it
    # is not a cut through the missing box, nor a union of independently cut arms.
    for row, yy, y, drawing_y in raster.scan_rows(knots, draw_outer, origin[1], step, "正交 L 外框和矩形岛"):
        if excluded[1] <= y <= excluded[3]:
            span = (max(xmin, excluded[2]), xmax) if opens_left else (xmin, min(xmax, excluded[0]))
        else:
            span = (xmin, xmax)
        blocked = [(protected[0], protected[2])] if protected[1] <= y <= protected[3] else []
        allowed = list(pocket_cutout_islands._allowed_intervals(*span, blocked))
        if len(allowed) != len(blocked) + 1:
            raise WorkbenchError("POCKET_ISLAND_CLEARANCE", "任一 L 外框扫描行在补偿后均不得丢失或合并原岛两侧的切段。")
        oriented = ((b, a) for a, b in reversed(allowed)) if row % 2 else iter(allowed)
        for start, end in oriented:
            ax, bx = float(start), float(end)
            a, b = (F(ax), y), (F(bx), y)
            draw_a, draw_b = (F(ax + origin[0]), drawing_y), (F(bx + origin[0]), drawing_y)
            for rings in (exact_rings, represented_rings):
                _check_span(a, b, rings, radius_sq)
            _check_span(draw_a, draw_b, draw_rings, radius_sq)
            for index, (work_arm, draw_arm) in enumerate(zip(work_arms, draw_arms, strict=True)):
                witnessed[index] |= _contains_cut(a, b, work_arm) and _contains_cut(draw_a, draw_b, draw_arm)
            runs.append((row, Line((ax, yy), (bx, yy))))
    if not all(witnessed):
        raise WorkbenchError("POCKET_CLEARANCE", "没有在工件和回映图纸中分别证实两条原臂延伸区的切削段。")
    return rim, island, runs
