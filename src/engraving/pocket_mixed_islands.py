"""Offline only: preserve one native rectangle and one native orthogonal L as distinct islands."""

from dataclasses import dataclass
from fractions import Fraction as F

from . import pocket, pocket_cutout_islands, pocket_l_island as l_island, pocket_l_perimeter
from . import pocket_linear_island_raster as raster, pocket_rectangular_island as rect
from .document import Entity, WorkbenchError
from .geometry import Line, Point

MODE = "mixed_rectangular_l_islands_pocket"
VERIFICATION = "analytic_2d_mixed_rectangular_l_islands_square_clearance"
BUFFER = "rectangular_and_orthogonal_l_union_square_buffer"


@dataclass(frozen=True, slots=True)
class _Mixed:
    rim: Entity
    islands: tuple[Entity, Entity]
    outer: tuple[F, ...]
    rectangle_index: int
    rectangle: tuple[F, ...]
    arms: tuple[tuple[F, ...], tuple[F, ...]]
    notch: tuple[F, ...]
    opens_left: bool
    opens_bottom: bool


def _shapes(entities):
    if len(entities) != 3 or len({entity.id for entity in entities}) != 3:
        raise WorkbenchError("POCKET_SELECTION", "须明确给出原矩形外框和两个不同的原保留岛。")
    rim, *islands = entities
    pocket.identify([rim])
    rectangles = []
    for index, island in enumerate(islands):
        try:
            pocket.identify([island])
        except WorkbenchError:
            continue
        rectangles.append(index)
    if len(rectangles) != 1:
        raise WorkbenchError("POCKET_SELECTION", "混合保留只支持一原矩形岛与一原六顶点正交 L 岛。")
    i, = rectangles
    _, l_box, notch = pocket.identify_corner([islands[1-i]])
    outer, rectangle = map(rect._rectangle_box, (rim, islands[i]))
    l_box, notch = map(pocket_cutout_islands._box, (l_box, notch))
    opens_left, opens_bottom = notch[0] == l_box[0], notch[1] == l_box[1]
    arms = l_island._arms(l_box, notch, opens_left, opens_bottom)
    return _Mixed(rim, tuple(islands), outer, i, rectangle, arms, notch, opens_left, opens_bottom)


def native_mixed_pair(entities):
    """Shapes only; do not grant clearance or accept island contact here."""
    try:
        _shapes(entities)
    except WorkbenchError:
        return False
    return True


def pair_relation(entities):
    geometry = _shapes(entities)
    # Exact status for the real L union, even when the rectangle falls
    # inside its bounding box but in the absent corner.
    gap = min(rect._separation(geometry.rectangle, arm) for arm in geometry.arms)
    return "separate" if gap > 0 else "touching" if gap == 0 else "overlap_or_nested"


def identify(entities):
    geometry = _shapes(entities)
    if any(abs(value) > pocket._NOTCHED_XY_LIMIT_MM for box in (geometry.outer, geometry.rectangle) for value in box):
        raise WorkbenchError("TOO_COMPLEX", "混合保留岛的原图坐标不得超过一百万毫米。")
    if any(rect._gap(geometry.outer, box) <= 0 for box in (geometry.rectangle, *geometry.arms)):
        raise WorkbenchError("POCKET_ISLAND_OUTSIDE", "两个原保留岛须严格位于原矩形外框内。")
    if any(rect._separation(geometry.rectangle, arm) <= 0 for arm in geometry.arms):
        raise WorkbenchError("POCKET_ISLAND_CLEARANCE", "原矩形与原 L 岛实形必须严格相离。")
    return geometry


def _buffers(outer, rectangle, arms, inset):
    centre = rect._centre_bounds(outer, inset)
    protected = rect._centre_bounds(rectangle, -inset)
    buffered_arms = tuple(rect._centre_bounds(arm, -inset) for arm in arms)
    for box in (protected, *buffered_arms):
        raster.require_corridor(centre, box, "混合岛")
    if any(rect._separation(protected, arm) <= raster.EPS for arm in buffered_arms):
        raise WorkbenchError("POCKET_ISLAND_CLEARANCE", "矩形岛与原 L 岛每条实臂的方形补偿须严格相离并留下正通道。")
    return centre, protected, buffered_arms


def _rect_section(box, y, *, strict=False):
    x0, y0, x1, y1 = box
    occupied = y0 < y < y1 if strict else y0 <= y <= y1
    return (x0, x1) if occupied else None


def _l_section(arms, y):
    sections = l_island._blocked_sections(y, arms)
    return sections[0] if sections else None


def _two_sides(left_span, right_span, frames, *, is_rectangle):
    for y, dx, rectangle, arms in frames:
        interval = _rect_section(rectangle, y, strict=True) if is_rectangle else _l_section(arms, y)
        near_left, near_right = (F(float(value) + dx) if dx is not None else F(float(value))
                                 for value in (left_span[1], right_span[0]))
        if interval is None or not near_left < interval[0] < interval[1] < near_right:
            return False
    return True


def raster_lines(entities: list[Entity], tool_radius: float, stepover: float, origin: Point, stock: list[float]):
    geometry = identify(entities)
    if any(abs(value) > pocket._NOTCHED_XY_LIMIT_MM for value in origin):
        raise WorkbenchError("TOO_COMPLEX", "混合保留岛的绝对工件原点不得超过一百万毫米。")
    radius, step = F(tool_radius), F(stepover)
    inset, shift = radius + F(pocket._CLEARANCE_MM), tuple(map(F, origin))
    _buffers(geometry.outer, geometry.rectangle, geometry.arms, inset)
    draw_cutout = l_island._open_notch(l_island._trim_notch(
        geometry.notch, inset, geometry.opens_left, geometry.opens_bottom,
    ))

    outer = raster.working_outer(geometry.outer, shift, stock)
    work_rectangles = rect._work(geometry.rectangle, shift)
    work_arms = tuple(rect._work(arm, shift) for arm in geometry.arms)
    # Enclose each true rectangular piece in both work representations
    # independently, not the absent L corner or a hull of the two islands.
    centre, buffer_rectangle, buffer_arms = _buffers(
        outer, pocket_l_perimeter._cover(*work_rectangles),
        tuple(pocket_l_perimeter._cover(*arm) for arm in work_arms), inset,
    )
    work_cutout = l_island._open_notch(raster.intersect_boxes(*(
        l_island._trim_notch(box, inset, geometry.opens_left, geometry.opens_bottom)
        for box in rect._work(geometry.notch, shift)
    )))
    draw_rings, exact_rings, represented_rings = pocket_l_perimeter._rings(geometry.rim, geometry.islands, shift)
    work_edges = (*exact_rings[1:], *represented_rings[1:])
    xmin, ymin, xmax, ymax = centre
    knots = {ymin, ymax, (work_cutout[1]+work_cutout[3])/2}
    for box in (buffer_rectangle, *buffer_arms):
        knots.update((box[1], (box[1]+box[3])/2, box[3]))

    runs, witness_sides, witnessed_notch = [], set(), False
    for row, yy, y, draw_y in raster.scan_rows(tuple(sorted(knots)), geometry.outer, origin[1], step, "混合保留岛"):
        blocked = [(*interval, index) for index, interval in (
            (geometry.rectangle_index, _rect_section(buffer_rectangle, y)),
            (1-geometry.rectangle_index, _l_section(buffer_arms, y)),
        ) if interval is not None]
        blocked.sort()
        allowed = list(pocket_cutout_islands._allowed_intervals(xmin, xmax, [(a, b) for a, b, _ in blocked]))
        if len(allowed) != len(blocked) + 1:
            raise WorkbenchError("POCKET_ISLAND_CLEARANCE", "同一实际扫描行的两岛不能合并，也不能丢弃中间切段。")
        oriented = ((b, a) for a, b in reversed(allowed)) if row % 2 else iter(allowed)
        for start, end in oriented:
            ax, bx = float(start), float(end)
            x1, x2 = F(ax), F(bx)
            dx1, dx2 = F(ax + origin[0]), F(bx + origin[0])
            raster.check_span((x1, y), (x2, y), outer, work_edges, radius, "矩形岛与 L 岛")
            raster.check_span((dx1, draw_y), (dx2, draw_y), geometry.outer, draw_rings[1:], radius, "矩形岛与 L 岛")
            witnessed_notch |= (l_island._enters_notch(x1, x2, y, work_cutout)
                                 and l_island._enters_notch(dx1, dx2, draw_y, draw_cutout))
            runs.append((row, Line((ax, yy), (bx, yy))))

        frames = ((draw_y, origin[0], geometry.rectangle, geometry.arms), *(
            (y, None, box, arms) for box, arms in zip(work_rectangles, zip(*work_arms, strict=True), strict=True)
        ))
        for i, (_, _, island_index) in enumerate(blocked):
            if _two_sides(allowed[i], allowed[i+1], frames, is_rectangle=island_index == geometry.rectangle_index):
                witness_sides.add(island_index)

    if not witnessed_notch or witness_sides != {0, 1}:
        raise WorkbenchError("DEGENERATE_GEOMETRY", "须在原图与工件证实两岛各有实际两侧切段，并至少一段进入原 L 凹角。")
    return geometry, runs


def _three_spans(spans, frames):
    """The same three actual cuts surround two distinct native sections in every frame."""
    if len(spans) != 3:
        return False
    for y, dx, rectangle, arms in frames:
        rectangular = _rect_section(rectangle, y, strict=True)
        orthogonal_l = _l_section(arms, y)
        if rectangular is None or orthogonal_l is None or not any(b < y < d for _, b, _, d in arms):
            return False
        first, second = sorted((rectangular, orthogonal_l))
        if first[1] >= second[0]:
            return False
        left, middle, right = ((tuple(F(float(x) + dx) for x in pair) if dx is not None else pair)
                               for pair in spans)
        if not (left[0] < left[1] < first[0] <= first[1] < middle[0] < middle[1]
                < second[0] <= second[1] < right[0] < right[1]):
            return False
    return True


def require_pair_cut_witnesses(entities, operation, stock, safety_z):
    """Prove actual mixed-layer source evidence without generating any other path.

    A pair requires a row with three real pieces across both protected
    shapes, plus a real notch entry, at each reported layer. The ordinary
    independent mixed preview need not have this stricter shared-Y witness.
    """
    from .toolpath_model import Motion

    geometry = identify(entities)
    origin = operation.frame.origin
    shift = tuple(map(F, origin))
    radius = F(operation.tool.diameter_mm) / 2
    inset = radius + F(pocket._CLEARANCE_MM)
    outer = raster.working_outer(geometry.outer, shift, stock["bounds_work_mm"])
    draw_rings, true_rings, actual_rings = pocket_l_perimeter._rings(geometry.rim, geometry.islands, shift)
    work_edges = (*true_rings[1:], *actual_rings[1:])
    draw_notch = l_island._open_notch(l_island._trim_notch(
        geometry.notch, inset, geometry.opens_left, geometry.opens_bottom))
    work_notch = l_island._open_notch(raster.intersect_boxes(*(
        l_island._trim_notch(box, inset, geometry.opens_left, geometry.opens_bottom)
        for box in rect._work(geometry.notch, shift)
    )))
    work_rectangles = rect._work(geometry.rectangle, shift)
    work_arms = tuple(zip(*(rect._work(arm, shift) for arm in geometry.arms), strict=True))
    levels = {}
    cuts, notches, depths = {}, {}, {}
    bottom = -F(stock["thickness_mm"])
    state, ref = "done", None
    for index, step in enumerate(operation.steps):
        if (not isinstance(step, Motion) or step.arc is not None or step.path_ref is None
                or step.entity_id != geometry.rim.id or step.path_closed is not False):
            raise WorkbenchError("INVALID_TOOLPATH", "混合岛成对复核只接受原外框的已验证直线动作。")
        if step.path_ref != ref:
            if state != "done":
                raise WorkbenchError("INVALID_TOOLPATH", "混合岛路径没有结束后再转到下一条有限切段。")
            ref, state = step.path_ref, "ready"
        layer = ref[0]
        levels[layer] = None
        (a, y, z), (b, y2, z2) = step.start, step.end
        motion = step.motion
        if motion == "connect" and state == "ready" and z == z2 == safety_z:
            state = "connected"
        elif motion == "approach" and state in ("ready", "connected") and z == safety_z and bottom <= F(z2) < 0:
            state = "approached"
        elif motion == "retract" and state == "cut" and z2 == safety_z:
            state = "done"
        elif motion == "cut" and state == "approached" and y == y2 and z == z2 and bottom <= F(z) < 0 and a != b:
            state = "cut"
            if depths.setdefault(layer, z) != z:
                raise WorkbenchError("INVALID_TOOLPATH", "混合岛同一层不能混用不同真实切深。")
            l, r = sorted((F(a), F(b)))
            work_y, draw_y = F(y), F(y + origin[1])
            p, q = F(a + origin[0]), F(b + origin[0])
            raster.check_span((l, work_y), (r, work_y), outer, work_edges, radius, "混合保留岛")
            raster.check_span((p, draw_y), (q, draw_y), geometry.outer, draw_rings[1:], radius, "混合保留岛")
            cuts.setdefault(layer, {}).setdefault(y, []).append((l, r, index))
            if (l_island._enters_notch(l, r, work_y, work_notch)
                    and l_island._enters_notch(p, q, draw_y, draw_notch)):
                notches.setdefault(layer, index)
        else:
            raise WorkbenchError("INVALID_TOOLPATH", "混合岛动作不符合真实单段切线和原声明虚拟安全平面。")

    if (state != "done" or not levels or tuple(levels) != tuple(range(len(levels)))
            or levels.keys() != notches.keys() or levels.keys() != depths.keys()
            or any(later >= earlier for earlier, later in zip(list(depths.values()), list(depths.values())[1:]))):
        raise WorkbenchError("INVALID_TOOLPATH", "混合岛每个真实层须完整结束，并在工件和回映图纸的原凹角有实际切线。")
    evidence = []
    for layer in levels:
        for y, spans in cuts[layer].items():
            frames = ((F(y + origin[1]), origin[0], geometry.rectangle, geometry.arms), *(
                (F(y), None, rectangle, arms) for rectangle, arms in zip(work_rectangles, work_arms, strict=True)
            ))
            ordered = sorted(spans)
            if _three_spans([(a, b) for a, b, _ in ordered], frames):
                evidence.append({"layer_index": layer, "depth_mm": depths[layer], "work_y_mm": y,
                                 "cut_action_indices": [index for _, _, index in ordered],
                                 "concavity_action_index": notches[layer]})
                break
        else:
            raise WorkbenchError("INVALID_TOOLPATH", "混合岛成对复核须在每个真实层证实同一行分隔两岛的三段切线。")
    return evidence
