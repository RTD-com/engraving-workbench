"""An exact, explicitly ordered four-entity stadium; no CAD join or device output."""

from dataclasses import dataclass
from fractions import Fraction as F

from . import cam, toolpath_model, toolpath_preview
from .capsule_clearance import _capsule_axis
from .constructions import _CAPSULE_COORD_LIMIT_MM, _CAPSULE_MIN_FEATURE_MM
from .document import WorkbenchError
from .geometry import Arc, Line, Polyline, Vertex, arc_span, bounds_of

SCOPE = "offline_capsule_contour_toolpath"
VERIFICATION = "exact_axis_aligned_split_capsule"
_CARDINAL = {0: (1, 0), 90: (0, 1), 180: (-1, 0), 270: (0, -1)}


@dataclass(frozen=True, slots=True)
class _HalfTurn:
    center: tuple[F, F]
    radius: F
    start: float
    sweep: float


@dataclass(frozen=True, slots=True)
class _Piece:
    start: tuple[F, F]
    end: tuple[F, F]
    arc: _HalfTurn | None = None


def order(edges):
    if (type(edges) is not list or len(edges) != 4 or any(
        type(row) is not dict or row.keys() != {"entity_id", "reverse"}
        or not isinstance(row["entity_id"], str) or not 1 <= len(row["entity_id"]) <= 128
        or type(row["reverse"]) is not bool for row in edges
    ) or len({row["entity_id"] for row in edges}) != 4):
        raise WorkbenchError("INVALID_ARGUMENT", "须按明确闭环顺序逐一声明 4 个不同的原对象 ID 与 reverse 布尔值。")
    return tuple((row["entity_id"], row["reverse"]) for row in edges)


def normalize_configuration(spec, setup, intent):
    """One actual S17 declaration contract for both live previews and archives."""
    if (type(spec) is not dict or spec.get("mode") != "closed_profile"
            or spec.get("compensation") not in ("inside", "outside") or "work_origin_mm" not in spec):
        raise WorkbenchError("INVALID_ARGUMENT", "四件长圆须明确闭环、内或外补偿及图纸工件原点。")
    if "start_near_mm" in spec:
        raise WorkbenchError("INVALID_START_HINT", "由首个指定原件确定起点，不自动择近。")
    return toolpath_preview.normalize_design_setup(spec, setup, intent)


def _fraction_xy(values):
    return tuple(map(F, values))


def _exact_float(value):
    if abs(value) > _CAPSULE_COORD_LIMIT_MM:
        raise WorkbenchError("CAPSULE_PROFILE_PRECISION", "长圆坐标或刀心超出可验证的 ±1,000,000 mm。")
    actual = float(value)
    if F(actual) != value:
        raise WorkbenchError("CAPSULE_PROFILE_PRECISION", "原图、工件或回映无法准确保留原长圆或刀心，不补缝。")
    return actual


def _work_point(drawing, origin):
    original = tuple(map(_exact_float, drawing))
    work = tuple(_exact_float(a - b) for a, b in zip(drawing, origin, strict=True))
    if tuple(a + float(b) for a, b in zip(work, origin, strict=True)) != original:
        raise WorkbenchError("CAPSULE_PROFILE_PRECISION", "返回图纸坐标时不能完整保留真圆心或刀心。")
    return work


def _circle_point(center, radius, angle):
    return tuple(v + radius * d for v, d in zip(center, _CARDINAL[angle % 360], strict=True))


def _original(item, reverse):
    shape = item.geometry
    if isinstance(shape, Line):
        a, b = (_fraction_xy(x) for x in (shape.start, shape.end))
        return _Piece(b, a) if reverse else _Piece(a, b)
    if not isinstance(shape, Arc):
        raise WorkbenchError("UNSUPPORTED_CAPSULE_PROFILE", f"原对象 {item.id} 不是独立直线或圆弧。")
    span = arc_span(shape)
    declared_start, declared_end = (F(angle) % 360 for angle in (shape.start_angle, shape.end_angle))
    if (declared_start not in _CARDINAL or (declared_end - declared_start) % 360 != 180
            or span.start != declared_start or span.sweep != 180):
        raise WorkbenchError("UNSUPPORTED_CAPSULE_PROFILE", f"原圆弧 {item.id} 不是轴向真半圆。")
    center, radius = _fraction_xy(span.center), F(span.radius)
    first, end = span.start, (span.start + 180) % 360
    if reverse:
        first, end = end, first
    start, stop = (_circle_point(center, radius, angle) for angle in (first, end))
    if (tuple(map(_exact_float, start)) != span.at(first) or tuple(map(_exact_float, stop)) != span.at(end)):
        raise WorkbenchError("CAPSULE_PROFILE_PRECISION", f"原半圆 {item.id} 的接点在图纸中失精。")
    return _Piece(start, stop, _HalfTurn(center, radius, first, -180. if reverse else 180.))


def _outline(pieces):
    if any(edge.start == edge.end or edge.end != pieces[(i+1) % 4].start for i, edge in enumerate(pieces)):
        raise WorkbenchError("INVALID_CAPSULE_PROFILE_CHAIN", "四件必须按明确方向首尾严格相接，不补缝或调换次序。")
    poly = Polyline(tuple(Vertex(*map(_exact_float, p.start), p.arc.sweep / 180 if p.arc else 0.) for p in pieces), True)
    try:
        axis = _capsule_axis(poly)
    except WorkbenchError as e:
        raise WorkbenchError("UNSUPPORTED_CAPSULE_PROFILE", "只接受轴向、两条真切线与两条朝外等径真半圆。" + str(e)) from e
    for p in pieces:
        if p.arc is not None and (p.arc.radius != axis.radius
                                  or p.arc.center != tuple((a+b)/2 for a, b in zip(p.start, p.end, strict=True))):
            raise WorkbenchError("UNSUPPORTED_CAPSULE_PROFILE", "原半圆的圆心、半径或真正切点与轴向长圆不一致。")
    return axis


def _cardinal_points(pieces, origin):
    for p in pieces:
        _work_point(p.start, origin)
        _work_point(p.end, origin)
        if p.arc is not None:
            _work_point(p.arc.center, origin)
            # Both major extrema and tangent endpoints must survive. No
            # flattening or guessing from endpoints alone.
            for angle in (p.arc.start, p.arc.start + p.arc.sweep / 2, p.arc.start + p.arc.sweep):
                _work_point(_circle_point(p.arc.center, p.arc.radius, angle), origin)


def _axis_offset(pieces, axis, radius):
    across = 1 - axis.major

    def outset(point):
        transverse = axis.across + (radius if point[across] > axis.across else -radius)
        return (point[axis.major], transverse) if axis.major == 0 else (transverse, point[axis.major])

    return tuple(_Piece(outset(p.start), outset(p.end), None if p.arc is None else
                        _HalfTurn(p.arc.center, radius, p.arc.start, p.arc.sweep)) for p in pieces)


def _checked_work_outline(pieces, origin):
    poly = Polyline(tuple(Vertex(*_work_point(p.start, origin), p.arc.sweep / 180 if p.arc else 0.) for p in pieces), True)
    segments = cam.preview_segments(poly)
    if len(segments) != 4:
        raise WorkbenchError("CAPSULE_PROFILE_PRECISION", "不能保持完整四个原刀心段。")
    for actual, expected in zip(segments, pieces, strict=True):
        arc, wanted = actual.arc, expected.arc
        if ((actual.start, actual.end) != (_work_point(expected.start, origin), _work_point(expected.end, origin))
                or (arc is None) != (wanted is None) or (arc is not None and (
                    arc.center, F(arc.radius), arc.start % 360, arc.sweep
                ) != (_work_point(wanted.center, origin), wanted.radius, wanted.start, wanted.sweep))):
            raise WorkbenchError("CAPSULE_PROFILE_PRECISION", "真实输出圆心、扫角、半径、切点或原顺序无法准确表示。")
    return poly, segments


def preview(entities, ordered, parameters):
    source = tuple(_original(item, reverse) for item, (_, reverse) in zip(entities, ordered, strict=True))
    axis = _outline(source)
    sweep = next(edge.arc.sweep for edge in source if edge.arc is not None)
    winding = "clockwise" if sweep < 0 else "counterclockwise"
    if parameters.get("direction", winding) != winding:
        raise WorkbenchError("INVALID_DIRECTION", "指定方向与原件顺序相反；请明确重排并反向，不自动更改。")
    origin = _fraction_xy(parameters["work_origin_mm"])
    tuple(map(_exact_float, origin))
    _cardinal_points(source, origin)
    delta = F(parameters["tool_diameter_mm"]) / 2
    side = parameters["compensation"]
    radius = axis.radius + (delta if side == "outside" else -delta)
    if radius <= 0:
        raise WorkbenchError("OFFSET_COLLAPSE", "内补偿使真实长圆端弧半径不再为正，不输出部分轮廓。")
    if radius <= F(_CAPSULE_MIN_FEATURE_MM):
        raise WorkbenchError("CAPSULE_PROFILE_PRECISION", "补偿后的端弧太小，不能在本范围可靠表示。")
    _exact_float(radius)
    offset = _axis_offset(source, axis, radius)
    _cardinal_points(offset, origin)
    geom, segments = _checked_work_outline(offset, origin)
    box = bounds_of(geom)
    lo, low, hi, high = map(F, parameters["stock_bounds_mm"])
    if not (lo <= F(box.min_x) <= F(box.max_x) <= hi and low <= F(box.min_y) <= F(box.max_y) <= high):
        raise WorkbenchError("OUT_OF_BOUNDS", "完整补偿刀心超出明确工件边界。")
    path = {"entity_id": entities[0].id, "closed": True, "nesting_depth": 0, "role": "outer"}
    frozen = cam._finish_preview([(path, geom, side, box)], parameters, VERIFICATION)
    evidence = {"verification": VERIFICATION, "winding": winding, "major_axis": "xy"[axis.major],
                "source_radius_mm": float(axis.radius), "centerline_radius_mm": float(radius),
                "stock_verification": "exact_cutter_center_xy_bounds_only",
                "toolpath_exportable": False, "machine_ready": False, "writes_files": False}
    return frozen, segments, evidence


def cut_sources(operation, pieces, ordered):
    """S14 keeps one path anchor. Report the checked native edge per actual cut separately."""
    plan = operation.steps
    if len(plan) % 6:
        raise WorkbenchError("INVALID_TOOLPATH", "长圆层须由一进、四段、一退组成。")
    labels = []
    for layer, start in enumerate(range(0, len(plan), 6)):
        entry, *cuts, leave = plan[start:start+6]
        if (any(not isinstance(step, toolpath_model.Motion) or step.path_ref != (layer, 0)
                or step.path_closed is not True or step.entity_id != ordered[0][0] for step in plan[start:start+6])
                or entry.motion != "approach" or leave.motion != "retract" or entry.end != leave.start):
            raise WorkbenchError("INVALID_TOOLPATH", "长圆层的原闭环、进退刀位置或索引不符。")
        for index, (motion, piece, (key, reverse)) in enumerate(zip(cuts, pieces, ordered, strict=True)):
            arc, expected = motion.arc, piece.arc
            if (motion.motion != "cut" or motion.start != (*piece.start, entry.end[2])
                    or motion.end != (*piece.end, entry.end[2]) or (arc is None) != (expected is None)
                    or (arc is not None and (arc.center, arc.radius, arc.start_angle, arc.sweep)
                        != ((*expected.center, entry.end[2]), expected.radius, expected.start % 360, expected.sweep))):
                raise WorkbenchError("INVALID_TOOLPATH", "统一闭环中的实际切段与原线弧对应关系不符。")
            labels.append({"action_index": start+1+index, "edge_index": index, "entity_id": key, "reverse": reverse})
    return labels
