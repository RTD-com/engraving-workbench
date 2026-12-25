"""Offline square-buffer raster of an exact orthogonal L rim with one or two rectangular islands."""

from fractions import Fraction as F
from itertools import pairwise

from . import pocket, pocket_cutout_islands, pocket_l_island, pocket_linear_island_raster as raster
from . import pocket_rectangular_island as rect, pocket_slanted as exact
from .document import Entity, WorkbenchError
from .geometry import Line, Point

MODE = "orthogonal_l_perimeter_rectangular_island_pocket"
PAIR_MODE = "orthogonal_l_perimeter_two_rectangular_islands_pocket"
VERIFICATION = "analytic_2d_l_perimeter_rectangular_island_square_clearance"
PAIR_VERIFICATION = "analytic_2d_l_perimeter_two_rectangular_islands_square_clearance"
BUFFER = "orthogonal_l_perimeter_and_rectangular_island_square_buffer"
PAIR_BUFFER = "orthogonal_l_perimeter_and_two_rectangular_islands_square_buffer"


def _identify(entities, count):
    if len(entities) != count + 1 or len({item.id for item in entities}) != count + 1:
        number = "一个" if count == 1 else "两个不同的"
        raise WorkbenchError("POCKET_SELECTION", f"须明确给出一个原生正交 L 外框及{number}原生矩形岛。")
    rim, *islands = entities
    _, outer, corner = pocket.identify_corner([rim])
    for island in islands:
        pocket.identify([island])
    outer, corner = pocket_cutout_islands._box(outer), pocket_cutout_islands._box(corner)
    keepouts = tuple(map(rect._rectangle_box, islands))
    if any(min(rect._gap(outer, box), rect._separation(corner, box)) <= 0 for box in keepouts):
        raise WorkbenchError("POCKET_ISLAND_OUTSIDE", "原矩形岛须整体严格位于 L 外框内，不能进入或接触原缺角。")
    if count == 2 and rect._separation(*keepouts) <= 0:
        raise WorkbenchError("POCKET_ISLAND_CLEARANCE", "两个原矩形岛必须严格相离，不可接触、交叉或套叠。")
    return rim, tuple(islands), outer, corner, keepouts


def identify(entities: list[Entity]):
    rim, (island,), outer, corner, (box,) = _identify(entities, 1)
    return rim, island, outer, corner, box


def identify_pair(entities: list[Entity]):
    return _identify(entities, 2)


def native_rectangle_pair(entities):
    """Recognize shapes only, leaving containment and island contact to region review."""
    if len(entities) != 3:
        return False
    try:
        pocket.identify_corner([entities[0]])
        for child in entities[1:]:
            pocket.identify([child])
    except WorkbenchError:
        return False
    return True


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


def _rings(rim, islands, shift):
    original = tuple(tuple(exact._point(v.xy) for v in e.geometry.vertices) for e in (rim, *islands))
    translated = tuple(tuple(exact._delta(point, shift) for point in ring) for ring in original)
    represented = tuple(tuple(tuple(F(float(x)) for x in point) for point in ring) for ring in translated)
    return tuple(tuple(raster.edges(ring) for ring in pair) for pair in (original, translated, represented))


def _check_span(a, b, rings, radius_sq):
    rim, *islands = rings
    if (abs(b[0] - a[0]) <= raster.EPS or not all(
            exact._inside(p, rim) and not any(exact._inside(p, island) for island in islands) for p in (a, b))
            or any(exact._segment_distance_sq(a, b, c, d) <= radius_sq for ring in rings for c, d in ring)):
        raise WorkbenchError("DEGENERATE_GEOMETRY", "工件或回映的完整扫描段未严格保留原 L 外框与矩形岛的刀具净距。")


def _buffers(outer, corner, islands, inset):
    centre = rect._centre_bounds(outer, inset)
    excluded = rect._centre_bounds(corner, -inset)
    protected = tuple(rect._centre_bounds(island, -inset) for island in islands)
    for keepout in protected:
        raster.require_corridor(centre, keepout, "矩形岛")
        if rect._separation(keepout, excluded) <= raster.EPS:
            raise WorkbenchError("POCKET_ISLAND_CLEARANCE", "矩形岛与 L 外框的原缺角之间没有足够的补偿通道。")
    if len(protected) == 2 and rect._separation(*protected) <= raster.EPS:
        raise WorkbenchError("POCKET_ISLAND_CLEARANCE", "L 外框内两个矩形岛的方角补偿区须严格相离并留下正通道。")
    return centre, excluded, protected


def _both_sides_in_original_row(left, right, y, drawing_y, origin_x, drawn, work_boxes):
    # Adjacent ends of the two actual emitted spans, not projected obstacle
    # centers. The entire spans have already passed original-boundary checks.
    x1, x2 = float(left[1]), float(right[0])
    frames = ((F(x1 + origin_x), F(x2 + origin_x), drawing_y, drawn), *(
        (F(x1), F(x2), y, box) for box in work_boxes))
    return all(x1 < a and c < x2 and b < row_y < d for x1, x2, row_y, (a, b, c, d) in frames)


def raster_lines(entities: list[Entity], tool_radius: float, stepover: float, origin: Point, stock: list[float]):
    rim, island, outer, corner, box = identify(entities)
    return rim, island, _raster(rim, (island,), outer, corner, (box,), tool_radius, stepover, origin, stock)


def raster_pair_lines(entities: list[Entity], tool_radius: float, stepover: float, origin: Point, stock: list[float]):
    rim, islands, outer, corner, boxes = identify_pair(entities)
    return rim, islands, _raster(rim, islands, outer, corner, boxes, tool_radius, stepover, origin, stock)


def _raster(rim, islands, draw_outer, draw_corner, draw_islands, tool_radius, stepover, origin, stock):
    if any(abs(value) > pocket._NOTCHED_XY_LIMIT_MM for value in origin):
        raise WorkbenchError("TOO_COMPLEX", "L 外框试算的绝对工件原点不得超过一百万毫米。")
    shift = tuple(map(F, origin))
    radius, step = F(tool_radius), F(stepover)
    inset, radius_sq = radius + F(pocket._CLEARANCE_MM), radius ** 2
    opens_left, opens_bottom = draw_corner[0] == draw_outer[0], draw_corner[1] == draw_outer[1]
    draw_arms = _arm_interiors(draw_outer, draw_corner, opens_left, opens_bottom, inset)
    _buffers(draw_outer, draw_corner, draw_islands, inset)

    outer = raster.working_outer(draw_outer, shift, stock)
    corner = _cover(*rect._work(draw_corner, shift))
    work_islands = tuple(rect._work(box, shift) for box in draw_islands)
    exact_outer, represented_outer = rect._work(draw_outer, shift)
    exact_corner, represented_corner = rect._work(draw_corner, shift)
    work_arms = tuple(raster.intersect_boxes(a, b) for a, b in zip(
        _arm_interiors(exact_outer, exact_corner, opens_left, opens_bottom, inset),
        _arm_interiors(represented_outer, represented_corner, opens_left, opens_bottom, inset), strict=True,
    ))
    if not all(map(_positive, work_arms)):
        raise WorkbenchError("DEGENERATE_GEOMETRY", "工件的两种坐标表示不能同时保留原 L 外框的两条臂。")
    centre, excluded, protected = _buffers(outer, corner, tuple(_cover(*pair) for pair in work_islands), inset)

    xmin, ymin, xmax, ymax = centre
    two = len(islands) == 2
    knots = {ymin, ymax, *(y for box in protected for y in (box[1], box[3])),
             *((b + d) / 2 for _, b, _, d in work_arms)}
    if two:
        for pair in work_islands:
            _, b, _, d = raster.intersect_boxes(*pair)
            if d - b <= raster.EPS:
                raise WorkbenchError("DEGENERATE_GEOMETRY", "工件坐标不能保留两个原矩形岛的内部见证行。")
            knots.add((b + d) / 2)
    draw_rings, exact_rings, represented_rings = _rings(rim, islands, shift)
    runs, witnessed, witnessed_islands = [], [False, False], [False, False]
    # A square exclusion is conservative around the true reentrant corner; it
    # is not a cut through the missing box, nor a union of independently cut arms.
    for row, yy, y, drawing_y in raster.scan_rows(sorted(knots), draw_outer, origin[1], step, "正交 L 外框和矩形岛"):
        if excluded[1] <= y <= excluded[3]:
            span = (max(xmin, excluded[2]), xmax) if opens_left else (xmin, min(xmax, excluded[0]))
        else:
            span = (xmin, xmax)
        blocked = sorted((a, c, index) for index, (a, b, c, d) in enumerate(protected) if b <= y <= d)
        allowed = list(pocket_cutout_islands._allowed_intervals(*span, ((a, c) for a, c, _ in blocked)))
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
        if two:
            for (_, _, index), (left, right) in zip(blocked, pairwise(allowed), strict=True):
                witnessed_islands[index] |= _both_sides_in_original_row(
                    left, right, y, drawing_y, origin[0], draw_islands[index], work_islands[index],
                )
    if not all(witnessed):
        raise WorkbenchError("POCKET_CLEARANCE", "没有在工件和回映图纸中分别证实两条原臂延伸区的切削段。")
    if two and not all(witnessed_islands):
        raise WorkbenchError("POCKET_ISLAND_CLEARANCE", "没有在两个原矩形岛各自的内部高度都验证其两侧切削段。")
    return runs
