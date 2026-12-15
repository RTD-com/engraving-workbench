"""Exact four-original-LINE rectangle offsets; no CAD join or output."""

from dataclasses import dataclass
from fractions import Fraction as F
from math import inf, nextafter

from . import cam, toolpath_preview
from .document import WorkbenchError
from .geometry import Line, Point

SCOPE = "offline_rectangle_contour_toolpath"
VERIFICATION = "exact_axis_aligned_split_rectangle"
_XY_LIMIT = 1_000_000
_MIN_FEATURE = F(cam.EPSILON)
_ANGLE = {(1, 0): 0., (0, 1): 90., (-1, 0): 180., (0, -1): 270.}


@dataclass(frozen=True, slots=True)
class _Cut:
    start: Point
    end: Point
    edge_indices: tuple[int, ...]
    center: Point | None = None
    start_angle: float = 0.
    sweep: float = 0.


def normalize_configuration(spec, setup, intent):
    if (type(spec) is not dict or spec.get("mode") != "closed_profile"
            or spec.get("compensation") not in ("inside", "outside") or "work_origin_mm" not in spec):
        raise WorkbenchError("INVALID_ARGUMENT", "四件矩形须明确闭环、内或外补偿及图纸工件原点。")
    if "start_near_mm" in spec:
        raise WorkbenchError("INVALID_START_HINT", "由首个指定原件确定起点，不自动择近。")
    return toolpath_preview.normalize_design_setup(spec, setup, intent)


def _sub(a, b):
    return a[0] - b[0], a[1] - b[1]


def _sgn(x):
    return (x > 0) - (x < 0)


def _exact(value):
    if abs(value) > _XY_LIMIT:
        raise WorkbenchError("RECTANGLE_PROFILE_PRECISION", "原件、原点或刀心超出 ±1,000,000 mm 可核范围。")
    f = float(value)
    if F(f) != value:
        raise WorkbenchError("RECTANGLE_PROFILE_PRECISION", "原图刀心或工件坐标不能准确表示，不移动接点。")
    return f


def _work(p, origin):
    drawing = tuple(map(_exact, p))
    work = tuple(map(_exact, _sub(p, origin)))
    # Check the represented translation in both directions, not only the ideal construction.
    if (tuple(a - float(b) for a, b in zip(drawing, origin, strict=True)) != work
            or tuple(a + float(b) for a, b in zip(work, origin, strict=True)) != drawing):
        raise WorkbenchError("RECTANGLE_PROFILE_PRECISION", "原图与工件来回映射不能保留原件或刀心。")
    return work


def _box(corners):
    x, y = zip(*corners, strict=True)
    return min(x), min(y), max(x), max(y)


def _outline(entities, ordered):
    edges = []
    for entity, (_, reverse) in zip(entities, ordered, strict=True):
        if not isinstance(entity.geometry, Line):
            raise WorkbenchError("UNSUPPORTED_RECTANGLE_PROFILE", f"原对象 {entity.id} 不是原生独立 LINE。")
        a, b = (tuple(map(F, point)) for point in (entity.geometry.start, entity.geometry.end))
        edges.append((b, a) if reverse else (a, b))
    if any(a == b or b != edges[(i + 1) % 4][0] for i, (a, b) in enumerate(edges)):
        raise WorkbenchError("INVALID_RECTANGLE_PROFILE_CHAIN", "四件直线须定向后逐一严格首尾相接且非零，不补缝。")
    corners = tuple(a for a, _ in edges)
    deltas = tuple(_sub(b, a) for a, b in edges)
    directions = tuple(tuple(map(_sgn, delta)) for delta in deltas)
    lo, bottom, hi, top = _box(corners)
    turns = tuple(dx * ny - dy * nx for (dx, dy), (nx, ny) in
                  zip(directions, directions[1:] + directions[:1], strict=True))
    if (any(abs(dx) + abs(dy) != 1 for dx, dy in directions)
            or turns[0] not in (-1, 1) or any(turn != turns[0] for turn in turns)
            or set(corners) != {(lo, bottom), (lo, top), (hi, bottom), (hi, top)}):
        raise WorkbenchError("UNSUPPORTED_RECTANGLE_PROFILE", "四个原件须围成单一有四个真直角的轴向矩形。")
    if min(hi - lo, top - bottom) <= _MIN_FEATURE:
        raise WorkbenchError("RECTANGLE_PROFILE_PRECISION", "原矩形直边已不满足可核最小尺寸。")
    return corners, directions, turns[0], (lo, bottom, hi, top)


def _contour(corners, directions, sign, radius, origin, outside):
    # CCW has material on the left; winding determines outward normal, not traversal preference.
    outward = tuple((sign * dy, -sign * dx) for dx, dy in directions)

    def shift(p, normal):
        return _work((p[0] + radius * normal[0], p[1] + radius * normal[1]), origin)

    if outside:
        rails = tuple((shift(corners[i], normal), shift(corners[(i + 1) % 4], normal))
                      for i, normal in enumerate(outward))
        for i, (start, end) in enumerate(rails):
            following = (i + 1) % 4
            yield _Cut(start, end, (i,))
            # True circular offset of the original convex vertex. Its quadrant
            # has no interior X/Y critical angle, so the endpoints bound it.
            yield _Cut(end, rails[following][0], (i, following), _work(corners[following], origin),
                       _ANGLE[outward[i]], sign * 90.)
    else:
        # Intersections of adjacent parallel inset rails. A round inset corner
        # would not preserve the specified parallel clearance on both edges.
        points = tuple(shift(p, (-outward[i - 1][0] - nx, -outward[i - 1][1] - ny))
                       for i, (p, (nx, ny)) in enumerate(zip(corners, outward, strict=True)))
        for i, start in enumerate(points):
            yield _Cut(start, points[(i + 1) % 4], (i,))


def _depths(parameters):
    target = -parameters["depth_mm"]
    limit = F(parameters["max_stepdown_mm"])
    actual = 0.
    # Layer-to-layer material depth, not the whole vertical approach from the virtual plane.
    for _ in range(cam.MAX_DEPTH_LEVELS):
        exact = max(F(target), F(actual) - limit)
        following = float(exact)
        if F(following) < exact:
            following = nextafter(following, inf)
        if following >= actual:
            raise WorkbenchError("RECTANGLE_PROFILE_PRECISION", "在已声明的下切上限内不能表示下一层。")
        yield following
        if following == target:
            return
        actual = following
    raise WorkbenchError("TOO_COMPLEX", "四件矩形预览超过分层上限。")


def preview(entities, ordered, parameters):
    corners, directions, sign, drawing_bounds = _outline(entities, ordered)
    winding = "clockwise" if sign < 0 else "counterclockwise"
    if parameters.get("direction", winding) != winding:
        raise WorkbenchError("INVALID_DIRECTION", "本次顺序和原件方向与声明的顺／逆向相反，不自动改序。")
    origin = tuple(map(F, parameters["work_origin_mm"]))
    tuple(map(_exact, origin))
    for corner in corners:
        _work(corner, origin)
    radius = F(parameters["tool_diameter_mm"]) / 2
    r = _exact(radius)
    outside = parameters["compensation"] == "outside"
    lo, low, hi, high = drawing_bounds
    remaining = min(hi - lo, high - low) - 2 * radius
    if not outside and remaining <= 0:
        raise WorkbenchError("OFFSET_COLLAPSE", "内补偿后矩形净宽或净高不再为正，不输出部分轮廓。")
    if radius <= _MIN_FEATURE or (not outside and remaining <= _MIN_FEATURE):
        raise WorkbenchError("RECTANGLE_PROFILE_PRECISION", "刀具半径或内补偿后的边长低于可核尺寸。")
    cuts = tuple(_contour(corners, directions, sign, radius, origin, outside))
    work_bounds = _box(p for cut in cuts for p in (cut.start, cut.end))
    left, bottom, right, top = map(F, parameters["stock_bounds_mm"])
    x1, y1, x2, y2 = map(F, work_bounds)
    if not (left <= x1 < x2 <= right and bottom <= y1 < y2 <= top):
        raise WorkbenchError("OUT_OF_BOUNDS", "完整补偿刀心超出明确工件边界。")
    steps, sources = [], []
    safety_z = parameters["safety_z_mm"]
    for layer, z in enumerate(_depths(parameters)):
        first = cuts[0].start
        lane = {"entity_id": ordered[0][0], "path_ref": [layer, 0], "path_closed": True}
        steps.append(dict(type="line", motion="approach", start_mm=(*first, safety_z), end_mm=(*first, z), **lane))
        for cut in cuts:
            arc = cut.center is not None
            sources.append({"action_index": len(steps), "source_kind": "rounded_corner" if arc else "parallel_edge",
                            "edge_indices": list(cut.edge_indices),
                            "entity_ids": [ordered[i][0] for i in cut.edge_indices],
                            "reversals": [ordered[i][1] for i in cut.edge_indices]})
            row = dict(type="arc" if arc else "line", motion="cut",
                       start_mm=(*cut.start, z), end_mm=(*cut.end, z), **lane)
            if arc:
                row.update(center_mm=(*cut.center, z), radius_mm=r, start_angle_deg=cut.start_angle, sweep_deg=cut.sweep)
            steps.append(row)
        steps.append(dict(type="line", motion="retract", start_mm=(*first, z), end_mm=(*first, safety_z), **lane))
    evidence = {"verification": VERIFICATION, "winding": winding,
                "corner_policy": "round_quarter_arc" if outside else "exact_inset_intersection",
                "source_bounds_drawing_xy_mm": list(map(float, drawing_bounds)),
                "centerline_bounds_work_xy_mm": list(work_bounds),
                "stock_verification": "exact_cutter_center_xy_bounds_only",
                "toolpath_exportable": False, "machine_ready": False, "writes_files": False}
    return steps, sources, evidence
