"""Deterministic, offline-only 2D cutter-centre preview. No controller output."""

from decimal import Decimal, ROUND_CEILING
from fractions import Fraction
from hashlib import sha256
from itertools import combinations
from math import dist, hypot, inf
import json

from .document import Entity, WorkbenchError
from . import (
    pocket, pocket_convex_island, pocket_cutout_islands, pocket_l_island, pocket_l_perimeter, pocket_mixed_islands, pocket_nested, pocket_rectangular_island,
    pocket_slanted, pocket_slanted_islands, pocket_u_island,
)
from .geometry import (
    Arc, ArcSpan, BezierPath, CurveChain, Circle, DesignPoint, EditableText, Ellipse, Polyline, Vertex, arc_span, bounds_of, geometry_dict, geometry_type, number, point,
    translate, validate_extents,
)
from .regions import (
    _bounds, _overlapping_pairs, _ring, _signed_area, offset_contour,
)
from .segments import EPSILON, Segment, intersections, is_closed, point_on_segment, same_support, segments_of

MAX_SEGMENTS = 1000
MAX_DEPTH_LEVELS = 100
MAX_PATHS = 2_000
MAX_OUTPUT_SEGMENTS = 20_000
POCKET_MODES = ("pocket_raster", "round_pocket", "annular_pocket", "eccentric_pocket",
                "convex_pocket", "notched_pocket", "corner_pocket", pocket_cutout_islands.MODE, pocket_nested.MODE, pocket_slanted.MODE, pocket_slanted_islands.MODE)
MODES = ("on_line", "closed_profile", *POCKET_MODES, "drill_points")
OFFLINE_ISLAND_RECIPE_MODES = (*pocket_rectangular_island.OFFLINE_MODES, pocket_convex_island.MODE,
                               pocket_l_island.MODE, pocket_l_perimeter.MODE, pocket_l_perimeter.PAIR_MODE,
                               pocket_mixed_islands.MODE, pocket_u_island.MODE)


def canonical_digest(data: object) -> str:
    data_bytes = json.dumps(data, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")
    return sha256(data_bytes).hexdigest()


def geometry_fingerprint(entities: list[Entity]) -> str:
    return canonical_digest([serialized_shape(e.geometry) | {"id": e.id} for e in entities])


def serialized_shape(geometry) -> dict:
    return {"type": geometry_type(geometry), **geometry_dict(geometry)}


def _box(value):
    if not isinstance(value, (list, tuple)) or len(value) != 4:
        raise WorkbenchError("INVALID_STOCK", "毛坯框需要 [左, 下, 右, 上] 四个毫米坐标。")
    try:
        left, bottom, right, top = map(number, value)
    except (ValueError, OverflowError) as exc:
        raise WorkbenchError("INVALID_STOCK", str(exc)) from exc
    if left >= right or bottom >= top:
        raise WorkbenchError("INVALID_STOCK", "毛坯框的宽和高必须为正。")
    return left, bottom, right, top


def parameters(spec: dict, *, allow_offline_recipe=False) -> dict:
    if not isinstance(spec, dict):
        raise WorkbenchError("INVALID_ARGUMENT", "刀路参数必须是对象。")
    if spec.get("mode") == "declared_region":
        from .declared_region import parameters as region_parameters
        return region_parameters(spec)
    if spec.get("mode") == "declared_contour":
        from .declared_contour import parameters as contour_parameters
        return contour_parameters(spec)
    if spec.get("mode") == "declared_drill":
        from .declared_drill import parameters as point_parameters
        return point_parameters(spec)
    required = {"mode", "tool_diameter_mm", "depth_mm", "max_stepdown_mm", "safety_z_mm", "stock_bounds_mm"}
    if required - spec.keys() or spec.keys() - required - {"work_origin_mm", "compensation", "stepover_mm", "direction", "start_near_mm", "window_ids"}:
        raise WorkbenchError("INVALID_ARGUMENT", "刀路参数缺失或包含未知字段。")
    mode = spec["mode"]
    offline_island = allow_offline_recipe and mode in OFFLINE_ISLAND_RECIPE_MODES
    if mode not in MODES and not offline_island:
        raise WorkbenchError("INVALID_ARGUMENT", "支持线上走线、闭环轮廓、不同外框的口袋和圆心钻孔。")
    compensation = spec.get("compensation", "auto" if mode == "closed_profile" else "none")
    if compensation not in ("auto", "inside", "outside", "none") or (mode != "closed_profile" and compensation != "none"):
        raise WorkbenchError("INVALID_ARGUMENT", "只有闭环轮廓支持显式补偿；口袋自动保留外框和岛。")
    try:
        diameter, depth, step, safe_z = (number(spec[k]) for k in
                                        ("tool_diameter_mm", "depth_mm", "max_stepdown_mm", "safety_z_mm"))
        origin = point(spec.get("work_origin_mm", (0, 0)))
    except (ValueError, OverflowError) as exc:
        raise WorkbenchError("INVALID_ARGUMENT", "刀路参数必须是有限的毫米数值。") from exc
    if not all(EPSILON < x <= 1_000_000 for x in (diameter, depth, step)):
        raise WorkbenchError("INVALID_ARGUMENT", "刀径、深度、分层上限必须为有效正值。")
    if not EPSILON < safe_z <= 1_000_000:
        raise WorkbenchError("INVALID_SAFE_Z", "安全平面必须高于毛坯顶面 Z=0。")
    result = dict(mode=mode, compensation=compensation, tool_diameter_mm=diameter, depth_mm=depth, max_stepdown_mm=step,
                safety_z_mm=safe_z, stock_bounds_mm=list(_box(spec["stock_bounds_mm"])),
                work_origin_mm=list(origin))
    if mode in POCKET_MODES or offline_island:
        try:
            stepover = number(spec.get("stepover_mm"))
        except (ValueError, OverflowError) as exc:
            raise WorkbenchError("INVALID_STEPOVER", "口袋需要明确毫米横向步距。") from exc
        if not EPSILON < stepover <= diameter:
            raise WorkbenchError("INVALID_STEPOVER", "步距必须大于零且不超过刀径。")
        result["stepover_mm"] = stepover
    elif "stepover_mm" in spec:
        raise WorkbenchError("INVALID_STEPOVER", "只有口袋模式接受步距。")
    if "direction" in spec:
        direction = spec["direction"]
        if mode != "closed_profile" or direction not in ("preserve", "clockwise", "counterclockwise"):
            raise WorkbenchError("INVALID_DIRECTION", "只有闭环轮廓支持沿用原走向、顺时针或逆时针。")
        # Do not change legacy settings JSON or preview hashes for the default.
        if direction != "preserve":
            result["direction"] = direction
    if "start_near_mm" in spec:
        if mode != "closed_profile":
            raise WorkbenchError("INVALID_START_HINT", "只有闭环轮廓接受刀路起点参考。")
        try:
            result["start_near_mm"] = list(point(spec["start_near_mm"]))
        except (ValueError, OverflowError) as exc:
            raise WorkbenchError("INVALID_START_HINT", "起点参考需要有限的工件坐标 [X, Y]（毫米）。") from exc
    if mode == pocket_nested.MODE:
        result["window_ids"] = pocket_nested.window_ids(spec.get("window_ids"))
    elif "window_ids" in spec:
        raise WorkbenchError("POCKET_WINDOW_SELECTION", "只有显式嵌套口袋模式接受回开圆 ID。")
    return result


def preview_segments(geometry) -> tuple[Segment, ...]:
    """Share the stored path order between preview motions and offline audit rows."""
    if isinstance(geometry, Arc):
        span = arc_span(geometry)
        if span.sweep == 360:
            first, middle = span.at(span.start), span.at(span.start + 180)
            return (Segment(first, middle, ArcSpan(span.center, span.radius, span.start, 180)),
                    Segment(middle, first, ArcSpan(span.center, span.radius, span.start + 180, 180)))
    return segments_of(geometry)


def _orient_closed_profile(geometry, direction: str):
    """Assign traversal after offset, retaining the calculated first point."""
    clockwise = direction == "clockwise"
    edges = segments_of(geometry)
    if isinstance(geometry, Polyline):
        if (_signed_area(edges) < 0) == clockwise:
            return geometry
        vertices = geometry.vertices
        order = (0, *range(len(vertices) - 1, 0, -1))
        return Polyline(tuple(Vertex(*vertices[i].xy, -vertices[i - 1].bulge
                                     if vertices[i - 1].bulge else 0.0) for i in order), closed=True)

    # A Circle (or a full Arc) has no stored direction. Represent it by two
    # analytic semicircles sharing the old eastmost start, not a chord fan.
    bulge = -1.0 if clockwise else 1.0
    result = Polyline(tuple(Vertex(*edge.start, bulge) for edge in edges), closed=True)
    encoded = segments_of(result)
    if len(encoded) != 2 or any(
        new.arc is None or dist(new.arc.center, old.arc.center) > EPSILON
        or abs(new.arc.radius - old.arc.radius) > EPSILON
        for new, old in zip(encoded, edges)
    ):
        raise WorkbenchError("DIRECTION_PRECISION", "当前坐标精度不足，无法按原半径给整圆指定走向。")
    return result


def _start_closed_profile(geometry, near: tuple[Fraction, Fraction]) -> Polyline:
    if not isinstance(geometry, Polyline):
        # Use the same two half-arcs (east and west nodes) as explicit direction.
        geometry = _orient_closed_profile(geometry, "counterclockwise")
    vertices = geometry.vertices

    def key(index):
        x, y = vertices[index].xy
        # Exact comparison of finite binary coordinates; avoids overflow and
        # rounding a genuinely nearer node to an equal distance at large XY.
        dx, dy = Fraction(x) - near[0], Fraction(y) - near[1]
        return dx * dx + dy * dy, x, y

    first = min(range(len(vertices)), key=key)
    return Polyline(vertices[first:] + vertices[:first], closed=True)


def _relations(shapes, *, output=False):
    """Reject contacts instead of silently resolving an ambiguous machining region."""
    rings = [_ring(geometry) for _, geometry in shapes]
    nesting = [0] * len(rings)
    for i, j in _overlapping_pairs([r.bounds for r in rings]):
        a, b = rings[i], rings[j]
        edges = a.edges + b.edges
        for x, y in _overlapping_pairs(tuple(map(_bounds, edges))):
            if (x < len(a.edges)) == (y < len(a.edges)):
                continue
            u, v = edges[x], edges[y]
            contacts = intersections(u, v)
            if contacts:
                if output:
                    code = "OFFSET_COLLAPSE"
                elif same_support(u, v) and (point_on_segment(v, u.at(0.5))
                                               or point_on_segment(u, v.at(0.5))):
                    code = "DUPLICATE_EDGE"
                else:
                    code = "AMBIGUOUS_NESTING"
                raise WorkbenchError(code, f"轮廓接触、相交或重叠：{shapes[i][0]}、{shapes[j][0]}。")
        nesting[i] += int(b.contains(a.edges[0].at(0.5)))
        nesting[j] += int(a.contains(b.edges[0].at(0.5)))
    return nesting


def _segment_count(geometry):
    return len(segments_of(geometry))


def _usable_edge(edge: Segment) -> bool:
    if edge.start == edge.end or not EPSILON < edge.length < inf:
        return False
    if edge.arc is None:
        return True
    left, bottom, right, top = _bounds(edge)
    return left < right and bottom < top


def _require_edges(identifier, geometry):
    if isinstance(geometry, Polyline) and any(first.xy == second.xy for first, second in geometry.segments()):
        raise WorkbenchError("DEGENERATE_GEOMETRY", f"对象 {identifier} 有零长度段。")
    message = f"对象 {identifier} 没有有效路径。"
    try:
        validate_extents(geometry)
        edges = preview_segments(geometry)
        if edges and all(_usable_edge(edge) for edge in edges):
            return edges
    except (ValueError, OverflowError) as exc:
        raise WorkbenchError("DEGENERATE_GEOMETRY", message) from exc
    raise WorkbenchError("DEGENERATE_GEOMETRY", message)


def _has_duplicate_centers(centers) -> bool:
    return any(hypot(x - px, y - py) <= EPSILON for (x, y), (px, py) in combinations(centers, 2))


def _drill_targets(entities: list[Entity]) -> list[Entity]:
    if len(entities) > MAX_SEGMENTS:
        raise WorkbenchError("TOO_COMPLEX", f"钻孔预览最多接受 {MAX_SEGMENTS} 个圆。")
    if not entities or any(not isinstance(entity.geometry, Circle) for entity in entities):
        raise WorkbenchError("DRILL_CIRCLE_REQUIRED", "钻孔预览只接受圆形目标。")
    ordered = sorted(entities, key=lambda entity: (*entity.geometry.center, entity.id))
    if _has_duplicate_centers(entity.geometry.center for entity in ordered):
        raise WorkbenchError("DRILL_DUPLICATE_CENTER", "钻孔目标不能共享圆心。")
    return ordered


def _drill_footprint_bounds(footprint):
    bb = bounds_of(footprint)
    x, y = footprint.center
    extents = (x - bb.min_x, y - bb.min_y, bb.max_x - x, bb.max_y - y)
    if not all(distance > 0 and abs(distance - footprint.radius) <= EPSILON for distance in extents):
        raise WorkbenchError("DEGENERATE_GEOMETRY", "坐标精度不足以表示完整的钻孔投影。")
    return bb


def _drill_paths(entities, spec):
    diameter = spec["tool_diameter_mm"]
    radius = diameter / 2
    origin = tuple(spec["work_origin_mm"])
    offset = tuple(-value for value in origin)
    left, bottom, right, top = spec["stock_bounds_mm"]
    coords = []
    for entity in _drill_targets(entities):
        target = entity.geometry
        if abs(target.radius * 2 - diameter) > EPSILON:
            raise WorkbenchError("DRILL_DIAMETER_MISMATCH", "目标圆直径必须等于本工序刀径。")
        try:
            footprint = translate(Circle(target.center, radius), offset)
            drawing_footprint = translate(footprint, origin)
        except (ValueError, OverflowError) as exc:
            raise WorkbenchError("DEGENERATE_GEOMETRY", f"对象 {entity.id} 的工件坐标超出可表示范围。") from exc
        x, y = footprint.center
        # Subtract the stock edges from the center before comparing with the radius.
        # Rounding center ± radius first can hide overhang at large coordinates.
        if min(x - left, y - bottom, right - x, top - y) + EPSILON < radius:
            raise WorkbenchError("OUT_OF_BOUNDS", f"对象 {entity.id} 的钻孔投影超出毛坯检查范围。")
        dx = drawing_footprint.center[0] - target.center[0]
        dy = drawing_footprint.center[1] - target.center[1]
        if hypot(dx, dy) > EPSILON:
            raise WorkbenchError("DEGENERATE_GEOMETRY", f"对象 {entity.id} 的圆心无法从工件坐标准确还原。")
        bb = _drill_footprint_bounds(footprint)
        if origin != (0, 0):
            _drill_footprint_bounds(drawing_footprint)
        details = {"entity_id": entity.id, "closed": True, "nesting_depth": None, "role": "drill_target"}
        coords.append((details, footprint, "none", bb))
    if _has_duplicate_centers(footprint.center for _, footprint, _, _ in coords):
        raise WorkbenchError("DEGENERATE_GEOMETRY", "工件坐标精度不足，钻孔圆心重合。")
    return coords


def inspect(entities: list[Entity], mode: str = "closed_profile", *, window_ids=None) -> dict:
    if mode not in MODES:
        raise WorkbenchError("INVALID_ARGUMENT", "未知刀路模式。")
    if not entities or len({e.id for e in entities}) != len(entities):
        raise WorkbenchError("INVALID_ARGUMENT", "请选择非空且不重复的对象。")
    if len(entities) > MAX_SEGMENTS or sum(_segment_count(e.geometry) for e in entities) > MAX_SEGMENTS:
        raise WorkbenchError("TOO_COMPLEX", f"一次预览最多支持 {MAX_SEGMENTS} 个几何段。")
    if window_ids is not None and mode != pocket_nested.MODE:
        raise WorkbenchError("POCKET_WINDOW_SELECTION", "只有显式嵌套口袋模式接受回开圆 ID。")
    if mode == "drill_points":
        return {"units": "mm", "contours": [
            {"entity_id": e.id, "closed": True, "nesting_depth": None,
             "role": "drill_target", "center_mm": list(e.geometry.center),
             "diameter_mm": e.geometry.radius * 2}
            for e in _drill_targets(entities)
        ]}
    if mode == pocket_slanted_islands.MODE:
        border, islands, _, _, _ = pocket_slanted_islands.identify(entities)
        return {"units": "mm", "contours": [
            {"entity_id": border.id, "closed": True, "nesting_depth": 0, "role": "pocket_boundary"},
            *({"entity_id": island.id, "closed": True, "nesting_depth": 1, "role": "pocket_island"}
              for island in islands),
        ]}
    if mode == pocket_slanted.MODE:
        border, _, _, _ = pocket_slanted.identify(entities)
        return {"units": "mm", "contours": [
            {"entity_id": border.id, "closed": True, "nesting_depth": 0, "role": "pocket_boundary"},
        ]}
    if mode == pocket_nested.MODE:
        border, islands, windows = pocket_nested.identify(entities, window_ids)
        return {"units": "mm", "contours": [
            {"entity_id": border.id, "closed": True, "nesting_depth": 0, "role": "pocket_boundary"},
            *({"entity_id": island.id, "closed": True, "nesting_depth": 1, "role": "pocket_island"}
              for island in islands),
            *({"entity_id": window.id, "closed": True, "nesting_depth": 2, "role": "pocket_window",
               "parent_island_id": parent.id} for parent, window in windows),
        ]}
    if mode == pocket_cutout_islands.MODE:
        border, islands, _, _ = pocket_cutout_islands.identify(entities)
        return {"units": "mm", "contours": [
            {"entity_id": border.id, "closed": True, "nesting_depth": 0, "role": "pocket_boundary"},
            *({"entity_id": island.id, "closed": True, "nesting_depth": 1, "role": "pocket_island"}
              for island in islands),
        ]}
    if mode in ("convex_pocket", "notched_pocket", "corner_pocket"):
        identify = {"convex_pocket": pocket.identify_convex, "notched_pocket": pocket.identify_notched,
                    "corner_pocket": pocket.identify_corner}[mode]
        boundary, _, _ = identify(entities)
        return {"units": "mm", "contours": [
            {"entity_id": boundary.id, "closed": True, "nesting_depth": 0, "role": "pocket_boundary"},
        ]}
    if mode in ("annular_pocket", "eccentric_pocket"):
        identify = pocket.identify_annular if mode == "annular_pocket" else pocket.identify_eccentric
        boundary, island = identify(entities)
        return {"units": "mm", "contours": [
            {"entity_id": boundary.id, "closed": True, "nesting_depth": 0, "role": "pocket_boundary"},
            {"entity_id": island.id, "closed": True, "nesting_depth": 1, "role": "pocket_island"},
        ]}
    if mode == "round_pocket":
        boundary = pocket.identify_round(entities)
        return {"units": "mm", "contours": [
            {"entity_id": boundary.id, "closed": True, "nesting_depth": 0, "role": "pocket_boundary"},
        ]}
    if mode == "pocket_raster":
        border, islands = pocket.identify(entities)
        return {"units": "mm", "contours": [
            {"entity_id": border.id, "closed": True, "nesting_depth": 0, "role": "pocket_boundary"},
            *({"entity_id": island.id, "closed": True, "nesting_depth": 1, "role": "pocket_island"}
              for island in islands),
        ]}
    shapes = [(e.id, e.geometry) for e in entities]
    for identifier, geometry in shapes:
        edges = _require_edges(identifier, geometry)
        if mode == "closed_profile":
            if not is_closed(geometry):
                raise WorkbenchError("OPEN_CONTOUR", f"对象 {identifier} 不是闭合轮廓。")
            try:
                _ring(geometry)
            except ValueError as exc:
                for i, j in _overlapping_pairs(tuple(map(_bounds, edges))):
                    u, v = edges[i], edges[j]
                    if same_support(u, v) and (point_on_segment(v, u.at(0.5))
                                                or point_on_segment(u, v.at(0.5))):
                        raise WorkbenchError("DUPLICATE_EDGE", f"对象 {identifier} 有重叠边。") from exc
                raise WorkbenchError("SELF_INTERSECTION", f"对象 {identifier} 自交或退化。") from exc
    depths = _relations(shapes) if mode == "closed_profile" else [None] * len(shapes)
    return {"units": "mm", "contours": [
        {"entity_id": identifier, "closed": is_closed(geometry), "nesting_depth": depth,
         "role": ("centerline" if depth is None else "outer" if depth % 2 == 0 else "hole")}
        for (identifier, geometry), depth in zip(shapes, depths)
    ]}


def preview(entities: list[Entity], spec: dict, *, drawing=None) -> dict:
    if isinstance(spec, dict) and spec.get("mode") == "declared_region":
        from .declared_region import solve as region_solve
        try:
            return region_solve(drawing, entities, parameters(spec))
        except (ValueError, TypeError, OverflowError) as exc:
            raise WorkbenchError("REGION_JOB_GEOMETRY", f"所选区域或参数不能可靠计算：{exc}") from exc
    if isinstance(spec, dict) and spec.get("mode") == "declared_contour":
        from .declared_contour import solve as contour_solve
        try:
            return contour_solve(drawing, entities, parameters(spec))
        except (ValueError, TypeError, OverflowError) as exc:
            raise WorkbenchError("CONTOUR_JOB_GEOMETRY", f"不能可靠表示所选线弧或补偿：{exc}") from exc
    if isinstance(spec, dict) and spec.get("mode") == "declared_drill":
        from .declared_drill import solve
        try:
            return solve(drawing, entities, parameters(spec))
        except (ValueError, TypeError, OverflowError) as exc:
            raise WorkbenchError("POINT_JOB_GEOMETRY", f"钻孔清单不能可靠表示这些声明：{exc}") from exc
    if any(isinstance(e.geometry, EditableText) for e in entities):
        raise WorkbenchError("UNSUPPORTED_GEOMETRY", "可编辑文字不提供切削轮廓，预览字形不是加工几何。")
    if any(isinstance(e.geometry, Ellipse) for e in entities):
        raise WorkbenchError("UNSUPPORTED_GEOMETRY", "解析椭圆是设计图元，不能直接作为线弧刀路。")
    if any(isinstance(e.geometry, DesignPoint) for e in entities):
        raise WorkbenchError("UNSUPPORTED_GEOMETRY", "设计点不是钻孔或切削轮廓，不生成刀路。")
    if any(isinstance(e.geometry, (BezierPath, CurveChain)) for e in entities):
        raise WorkbenchError("UNSUPPORTED_GEOMETRY", "原生 Bézier 目前仅用于设计图，不生成刀路。")
    spec = parameters(spec)
    mode = spec["mode"]
    verification = "cutter_center_xy_bounds_only"
    if mode == "drill_points":
        verification = "analytic_2d_drill_footprint_bounds"
        coords = _drill_paths(entities, spec)
    elif mode == pocket_slanted_islands.MODE:
        border, islands, lines = pocket_slanted_islands.raster_lines(
            entities, spec["tool_diameter_mm"] / 2, spec["stepover_mm"], tuple(spec["work_origin_mm"]),
            spec["stock_bounds_mm"])
        verification = pocket_slanted_islands.VERIFICATION
        island_ids = [island.id for island in islands]
        coords = [
            ({"entity_id": border.id, "island_entity_ids": island_ids, "scan_row": row, "closed": False,
              "nesting_depth": None, "role": "pocket_scan"}, line, "keep_island", bounds_of(line))
            for row, line in lines
        ]
    elif mode == pocket_slanted.MODE:
        border, lines = pocket_slanted.raster_lines(
            entities, spec["tool_diameter_mm"] / 2, spec["stepover_mm"], tuple(spec["work_origin_mm"]),
            spec["stock_bounds_mm"])
        verification = pocket_slanted.VERIFICATION
        coords = [
            ({"entity_id": border.id, "scan_row": row, "closed": False,
              "nesting_depth": 0, "role": "pocket_scan"}, line, "inside", bounds_of(line))
            for row, line in lines
        ]
    elif mode == pocket_nested.MODE:
        border, islands, outside, inside = pocket_nested.raster_lines(
            entities, spec["window_ids"], spec["tool_diameter_mm"] / 2, spec["stepover_mm"],
            tuple(spec["work_origin_mm"]), spec["stock_bounds_mm"])
        verification = pocket_nested.VERIFICATION
        island_ids = [island.id for island in islands]
        coords = [
            ({"entity_id": border.id, "region_id": border.id, "role": "pocket_scan",
              "nesting_depth": 0, "scan_row": row, "closed": False, "island_entity_ids": island_ids},
             line, "keep_island", bounds_of(line)) for row, line in outside
        ]
        for parent, window, runs in inside:
            coords.extend(
                ({"entity_id": window.id, "region_id": window.id, "parent_island_id": parent.id,
                  "role": "pocket_window_scan", "nesting_depth": 2, "scan_row": row, "closed": False},
                 line, "inside", bounds_of(line)) for row, line in runs
            )
    elif mode == pocket_cutout_islands.MODE:
        border, islands, lines = pocket_cutout_islands.raster_lines(
            entities, spec["tool_diameter_mm"] / 2, spec["stepover_mm"], tuple(spec["work_origin_mm"]),
            spec["stock_bounds_mm"])
        verification = pocket_cutout_islands.VERIFICATION
        island_ids = [island.id for island in islands]
        coords = [
            ({"entity_id": border.id, "island_entity_ids": island_ids, "scan_row": row, "closed": False,
              "nesting_depth": None, "role": "pocket_scan"}, line, "keep_island", bounds_of(line))
            for row, line in lines
        ]
    elif mode in ("notched_pocket", "corner_pocket"):
        identify = pocket.identify_notched if mode == "notched_pocket" else pocket.identify_corner
        border, outer, notch = identify(entities)
        lines = pocket.cutout_raster_lines(outer, notch, spec["tool_diameter_mm"] / 2,
                                          spec["stepover_mm"], tuple(spec["work_origin_mm"]),
                                          spec["stock_bounds_mm"])
        verification = f"analytic_2d_{mode}_clearance"
        coords = [
            ({"entity_id": border.id, "scan_row": row, "closed": False,
              "nesting_depth": None, "role": "pocket_scan"}, line, "inside", bounds_of(line))
            for row, line in lines
        ]
    elif mode == "convex_pocket":
        border, points, planes = pocket.identify_convex(entities)
        ax, ay = border.geometry.vertices[0].xy
        ox, oy = spec["work_origin_mm"]
        sx, sy = ax - ox, ay - oy
        left, bottom, right, top = spec["stock_bounds_mm"]
        if any(not (left - EPSILON <= x + sx <= right + EPSILON and
                    bottom - EPSILON <= y + sy <= top + EPSILON) for x, y in points):
            raise WorkbenchError("OUT_OF_BOUNDS", "凸多边形口袋外框超出毛坯检查范围。")
        lines = pocket.convex_raster_lines(points, planes, spec["tool_diameter_mm"] / 2,
                                          spec["stepover_mm"], (sx, sy), origin=(ox, oy), anchor=(ax, ay))
        verification = "analytic_2d_convex_pocket_clearance"
        coords = [
            ({"entity_id": border.id, "scan_row": row, "closed": False,
              "nesting_depth": None, "role": "pocket_scan"}, line, "inside", bounds_of(line))
            for row, line in lines
        ]
    elif mode in ("round_pocket", "annular_pocket", "eccentric_pocket"):
        if mode != "round_pocket":
            identify = pocket.identify_annular if mode == "annular_pocket" else pocket.identify_eccentric
            border, island = identify(entities)
            verification = f"analytic_2d_{mode}_clearance"
            fields = {"island_entity_id": island.id}
        else:
            border, island = pocket.identify_round(entities), None
            verification = "analytic_2d_round_pocket_clearance"
            fields = {}
        footprint, lines = pocket.round_raster_lines(
            border, spec["tool_diameter_mm"] / 2, spec["stepover_mm"],
            tuple(spec["work_origin_mm"]), island=island)
        box = bounds_of(footprint)
        left, bottom, right, top = spec["stock_bounds_mm"]
        if island is None:
            # Center-to-edge subtraction avoids losing a sub-ULP overhang
            # when the outline's bounding box is rounded at a far origin.
            x, y = footprint.center
            outside = min(x - left, y - bottom, right - x, top - y) + EPSILON < footprint.radius
        else:
            outside = (box.min_x < left - EPSILON or box.min_y < bottom - EPSILON
                       or box.max_x > right + EPSILON or box.max_y > top + EPSILON)
        if outside:
            raise WorkbenchError("OUT_OF_BOUNDS", "圆形口袋外框超出毛坯检查范围。")
        coords = [
            ({"entity_id": border.id, **fields, "scan_row": row, "closed": False,
              "nesting_depth": None, "role": "pocket_scan"}, line, "keep_island" if island is not None else "inside", bounds_of(line))
            for row, line in lines
        ]
    elif mode == "pocket_raster":
        border, islands, lines = pocket.raster_lines(entities, spec["tool_diameter_mm"] / 2,
                                                   spec["stepover_mm"], tuple(spec["work_origin_mm"]))
        if len(islands) > 1:
            verification = "analytic_2d_multiple_circle_island_clearance"
            island_fields = {"island_entity_ids": [island.id for island in islands]}
        elif islands:
            verification = "analytic_2d_circle_island_clearance"
            island_fields = {"island_entity_id": islands[0].id}
        else:
            verification = "analytic_2d_rectangular_clearance"
            island_fields = {}
        coords = [
            ({"entity_id": border.id, **island_fields, "scan_row": row,
              "closed": False, "nesting_depth": None, "role": "pocket_scan"},
             line, "keep_island" if islands else "inside", bounds_of(line))
            for row, line in lines
        ]
    else:
        contour_rows = inspect(entities, mode)["contours"]
        xy_offset = tuple(-v for v in spec["work_origin_mm"])
        coords = []
        for entity, row in zip(entities, contour_rows):
            try:
                geom = translate(entity.geometry, xy_offset)
            except (ValueError, OverflowError) as exc:
                raise WorkbenchError("DEGENERATE_GEOMETRY", f"对象 {entity.id} 的工件坐标超出可表示范围。") from exc
            _require_edges(entity.id, geom)
            side = spec["compensation"]
            if side == "auto":
                side = "outside" if row["role"] == "outer" else "inside"
            if side != "none":
                try:
                    result = offset_contour(geom, distance_mm=spec["tool_diameter_mm"] / 2, side=side, join="round")
                    if len(result) != 1:
                        raise ValueError("补偿产生多个不连通边界。")
                    geom = result[0]
                    _require_edges(entity.id, geom)
                    _ring(geom)
                except (ValueError, WorkbenchError) as exc:
                    raise WorkbenchError("OFFSET_COLLAPSE", f"对象 {entity.id} 无法生成单一补偿轮廓。{exc}") from exc
            coords.append((row, geom, side, bounds_of(geom)))
        if mode == "closed_profile":
            try:
                new_depths = _relations([(row["entity_id"], geom) for row, geom, _, _ in coords], output=True)
            except ValueError as exc:
                raise WorkbenchError("DEGENERATE_GEOMETRY", "工件坐标中的轮廓已退化。") from exc
            if new_depths != [row["nesting_depth"] for row in contour_rows]:
                raise WorkbenchError("OFFSET_COLLAPSE", "补偿后轮廓包含关系发生变化。")
            coords.sort(key=lambda item: -(item[0]["nesting_depth"] or 0))
            direction = spec.get("direction")
            hint = spec.get("start_near_mm")
            if direction is not None or hint is not None:
                near = tuple(map(Fraction, hint)) if hint is not None else None
                for index, (row, geom, side, _) in enumerate(coords):
                    if direction is not None:
                        geom = _orient_closed_profile(geom, direction)
                    if near is not None:
                        geom = _start_closed_profile(geom, near)
                    coords[index] = row, geom, side, bounds_of(geom)

    return _finish_preview(coords, spec, verification)


def preview_rectangular_island_recipe(entities: list[Entity], spec: dict) -> dict:
    """Build only an explicit offline rectangular-island recipe; not a saved CAM mode."""
    spec = parameters(spec, allow_offline_recipe=True)
    args = entities, spec["tool_diameter_mm"] / 2, spec["stepover_mm"], tuple(spec["work_origin_mm"]), spec["stock_bounds_mm"]
    if spec["mode"] == pocket_rectangular_island.MODE:
        border, island, lines = pocket_rectangular_island.raster_lines(*args)
        island_ids, verification = [island.id], pocket_rectangular_island.VERIFICATION
    elif spec["mode"] == pocket_rectangular_island.PAIR_MODE:
        border, islands, lines = pocket_rectangular_island.raster_pair_lines(*args)
        island_ids, verification = [island.id for island in islands], pocket_rectangular_island.PAIR_VERIFICATION
    else:
        raise WorkbenchError("INVALID_ARGUMENT", "该试算仅接受明确的矩形保留岛模式。")
    return _island_recipe_preview(spec, border, island_ids, lines, verification)


def preview_convex_linear_island_recipe(entities: list[Entity], spec: dict) -> dict:
    """Explicit preview only; do not add this mode to ordinary saved CAM."""
    spec = parameters(spec, allow_offline_recipe=True)
    if spec["mode"] != pocket_convex_island.MODE:
        raise WorkbenchError("INVALID_ARGUMENT", "该试算仅接受明确的凸直边保留岛模式。")
    border, island, lines = pocket_convex_island.raster_lines(
        entities, spec["tool_diameter_mm"] / 2, spec["stepover_mm"],
        tuple(spec["work_origin_mm"]), spec["stock_bounds_mm"],
    )
    return _island_recipe_preview(spec, border, [island.id], lines, pocket_convex_island.VERIFICATION)


def preview_orthogonal_l_island_recipe(entities: list[Entity], spec: dict) -> dict:
    """Try one native L keepout in an explicit offline recipe only."""
    spec = parameters(spec, allow_offline_recipe=True)
    if spec["mode"] != pocket_l_island.MODE:
        raise WorkbenchError("INVALID_ARGUMENT", "该试算仅接受明确的正交 L 保留岛模式。")
    border, island, lines = pocket_l_island.raster_lines(
        entities, spec["tool_diameter_mm"] / 2, spec["stepover_mm"],
        tuple(spec["work_origin_mm"]), spec["stock_bounds_mm"],
    )
    return _island_recipe_preview(spec, border, [island.id], lines, pocket_l_island.VERIFICATION)


def preview_orthogonal_u_island_recipe(entities: list[Entity], spec: dict) -> dict:
    """Try one explicit U keepout without adding the mode to ordinary CAM."""
    spec = parameters(spec, allow_offline_recipe=True)
    if spec["mode"] != pocket_u_island.MODE:
        raise WorkbenchError("INVALID_ARGUMENT", "该试算仅接受明确的正交 U 保留岛模式。")
    border, island, lines = pocket_u_island.raster_lines(
        entities, spec["tool_diameter_mm"] / 2, spec["stepover_mm"],
        tuple(spec["work_origin_mm"]), spec["stock_bounds_mm"],
    )
    return _island_recipe_preview(spec, border, [island.id], lines, pocket_u_island.VERIFICATION)


def preview_orthogonal_l_perimeter_recipe(entities: list[Entity], spec: dict) -> dict:
    """Try a native L rim and explicitly selected rectangles only as an offline recipe."""
    spec = parameters(spec, allow_offline_recipe=True)
    args = entities, spec["tool_diameter_mm"] / 2, spec["stepover_mm"], tuple(spec["work_origin_mm"]), spec["stock_bounds_mm"]
    if spec["mode"] == pocket_l_perimeter.MODE:
        rim, island, lines = pocket_l_perimeter.raster_lines(*args)
        ids, verification = [island.id], pocket_l_perimeter.VERIFICATION
    elif spec["mode"] == pocket_l_perimeter.PAIR_MODE:
        rim, islands, lines = pocket_l_perimeter.raster_pair_lines(*args)
        ids, verification = [island.id for island in islands], pocket_l_perimeter.PAIR_VERIFICATION
    else:
        raise WorkbenchError("INVALID_ARGUMENT", "该试算仅接受明确的正交 L 外框与矩形岛模式。")
    return _island_recipe_preview(spec, rim, ids, lines, verification)


def preview_mixed_linear_islands_recipe(entities: list[Entity], spec: dict) -> dict:
    """Try one native rectangle and one real orthogonal L only as an explicit offline recipe."""
    spec = parameters(spec, allow_offline_recipe=True)
    if spec["mode"] != pocket_mixed_islands.MODE:
        raise WorkbenchError("INVALID_ARGUMENT", "该试算仅接受明确的矩形与正交 L 混合保留岛模式。")
    geometry, lines = pocket_mixed_islands.raster_lines(
        entities, spec["tool_diameter_mm"] / 2, spec["stepover_mm"],
        tuple(spec["work_origin_mm"]), spec["stock_bounds_mm"],
    )
    ids = [island.id for island in geometry.islands]
    return _island_recipe_preview(spec, geometry.rim, ids, lines, pocket_mixed_islands.VERIFICATION) | {
        "rectangular_island_id": ids[geometry.rectangle_index],
        "orthogonal_l_island_id": ids[1-geometry.rectangle_index],
        "concavity_scan_verified": True, "two_sided_island_scan_verified_ids": ids,
    }


def _island_recipe_preview(spec, border, island_ids, lines, verification):
    coords = [
        ({"entity_id": border.id, "island_entity_ids": island_ids, "scan_row": row, "closed": False,
          "nesting_depth": None, "role": "pocket_scan"}, line, "keep_island", bounds_of(line))
        for row, line in lines
    ]
    return _finish_preview(coords, spec, verification)


def _finish_preview(coords, spec, verification, *, depths=None):
    mode = spec["mode"]
    left, bottom, right, top = spec["stock_bounds_mm"]
    paths_with_edges = []
    for row, geom, side, bb in coords:
        edges = () if mode == "drill_points" else _require_edges(row["entity_id"], geom)
        paths_with_edges.append((row, geom, side, bb, edges))
        if mode != "drill_points" and (bb.min_x < left - EPSILON or bb.min_y < bottom - EPSILON
                                      or bb.max_x > right + EPSILON or bb.max_y > top + EPSILON):
            raise WorkbenchError("OUT_OF_BOUNDS", f"对象 {row['entity_id']} 的刀心超出毛坯检查范围。")

    if depths is None:
        depth = Decimal(str(spec["depth_mm"]))
        step = Decimal(str(spec["max_stepdown_mm"]))
        level_count = int((depth / step).to_integral_value(rounding=ROUND_CEILING))
    else:
        level_count = len(depths)
    if (not 1 <= level_count <= MAX_DEPTH_LEVELS or len(coords) * level_count > MAX_PATHS
            or sum(len(edges) if mode != "drill_points" else _segment_count(geom)
                   for _, geom, _, _, edges in paths_with_edges) * level_count > MAX_OUTPUT_SEGMENTS):
        raise WorkbenchError("TOO_COMPLEX", "离线预览超出层数、路径数或输出段数上限。")

    safe_z = spec["safety_z_mm"]
    levels = []
    last_xy = None
    if depths is None:
        depths = (-float(min(depth, step * index)) for index in range(1, level_count + 1))
    for z in depths:
        paths = []
        for row, geom, side, bb, edges in paths_with_edges:
            drilling = mode == "drill_points"
            if drilling:
                start = end = list(geom.center)
                draw_fields = {"drill_xy_mm": start, "footprint": serialized_shape(geom)}
            else:
                start = list(edges[0].start)
                end = start if row["closed"] else list(edges[-1].end)
                draw_fields = {"centerline": serialized_shape(geom)}
            motions = []
            if last_xy is not None and last_xy != start:
                motions.append({"kind": "travel", "from_mm": [*last_xy, safe_z], "to_mm": [*start, safe_z]})
            motions.extend((
                {"kind": "drill" if drilling else "approach", "from_mm": [*start, safe_z], "to_mm": [*start, z]},
                *(() if drilling else ({"kind": "cut", "z_mm": z},)),
                {"kind": "retract", "from_mm": [*end, z], "to_mm": [*end, safe_z]},
            ))
            paths.append({**row, "side": side, **draw_fields,
                          "bounds_mm": bb.as_dict(), "motions": motions})
            last_xy = end
        levels.append({"z_mm": z, "paths": paths})
    return {"schema_version": 1, "scope": "offline_preview_only", "units": "mm",
            "verification": verification,
            "parameters": spec, "levels": levels}
