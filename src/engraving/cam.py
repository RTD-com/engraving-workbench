"""Deterministic, offline-only 2D cutter-centre preview. No controller output."""

from decimal import Decimal, ROUND_CEILING
from hashlib import sha256
import json
from math import inf

from . import pocket
from .document import Entity, WorkbenchError
from .geometry import (
    Arc, Polyline, arc_span, bounds_of, geometry_dict, geometry_type, number, point, translate, validate_extents,
)
from .regions import (
    _bounds, _overlapping_pairs, _ring, offset_contour,
)
from .segments import EPSILON, Segment, intersections, is_closed, point_on_segment, same_support, segments_of

MAX_SEGMENTS = 1000
MAX_DEPTH_LEVELS = 100
MAX_PATHS = 2_000
MAX_OUTPUT_SEGMENTS = 20_000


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


def parameters(spec: dict) -> dict:
    if not isinstance(spec, dict):
        raise WorkbenchError("INVALID_ARGUMENT", "刀路参数必须是对象。")
    required = {"mode", "tool_diameter_mm", "depth_mm", "max_stepdown_mm", "safety_z_mm", "stock_bounds_mm"}
    if required - spec.keys() or spec.keys() - required - {"work_origin_mm", "compensation", "stepover_mm"}:
        raise WorkbenchError("INVALID_ARGUMENT", "刀路参数缺失或包含未知字段。")
    mode = spec["mode"]
    if mode not in ("on_line", "closed_profile", "pocket_raster"):
        raise WorkbenchError("INVALID_ARGUMENT", "支持线上走线、闭环轮廓和矩形口袋。")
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
    if mode == "pocket_raster":
        try:
            stepover = number(spec.get("stepover_mm"))
        except (ValueError, OverflowError) as exc:
            raise WorkbenchError("INVALID_STEPOVER", "口袋需要明确毫米横向步距。") from exc
        if not EPSILON < stepover <= diameter:
            raise WorkbenchError("INVALID_STEPOVER", "步距必须大于零且不超过刀径。")
        result["stepover_mm"] = stepover
    elif "stepover_mm" in spec:
        raise WorkbenchError("INVALID_STEPOVER", "只有口袋模式接受步距。")
    return result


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
        edges = segments_of(geometry)
        if edges and all(_usable_edge(edge) for edge in edges):
            return edges
    except (ValueError, OverflowError) as exc:
        raise WorkbenchError("DEGENERATE_GEOMETRY", message) from exc
    raise WorkbenchError("DEGENERATE_GEOMETRY", message)


def inspect(entities: list[Entity], mode: str = "closed_profile") -> dict:
    if mode not in ("on_line", "closed_profile", "pocket_raster"):
        raise WorkbenchError("INVALID_ARGUMENT", "未知刀路模式。")
    if not entities or len({e.id for e in entities}) != len(entities):
        raise WorkbenchError("INVALID_ARGUMENT", "请选择非空且不重复的对象。")
    if len(entities) > MAX_SEGMENTS or sum(_segment_count(e.geometry) for e in entities) > MAX_SEGMENTS:
        raise WorkbenchError("TOO_COMPLEX", f"一次预览最多支持 {MAX_SEGMENTS} 个几何段。")
    if mode == "pocket_raster":
        if len(entities) > 2:
            raise WorkbenchError("POCKET_SELECTION", "请选择一个轴对齐矩形外框，可另选一个圆形岛。")
        border, islands = pocket.identify(entities)
        contours = [
            {"entity_id": border.id, "closed": True, "nesting_depth": 0, "role": "pocket_boundary"},
        ]
        if islands:
            contours.append({"entity_id": islands[0].id, "closed": True,
                             "nesting_depth": 1, "role": "pocket_island"})
        return {"units": "mm", "contours": contours}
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


def _cutter_bounds(identifier, geometry, stock_bounds):
    bb = bounds_of(geometry)
    left, bottom, right, top = stock_bounds
    if (bb.min_x < left - EPSILON or bb.min_y < bottom - EPSILON
            or bb.max_x > right + EPSILON or bb.max_y > top + EPSILON):
        raise WorkbenchError("OUT_OF_BOUNDS", f"对象 {identifier} 的刀心超出毛坯检查范围。")
    return bb


def _contour_paths(entities, spec):
    mode = spec["mode"]
    contour_rows = inspect(entities, mode)["contours"]
    xy_offset = tuple(-v for v in spec["work_origin_mm"])
    coords = []
    for entity, row in zip(entities, contour_rows):
        try:
            geom = translate(entity.geometry, xy_offset)
        except (ValueError, OverflowError) as exc:
            raise WorkbenchError("DEGENERATE_GEOMETRY", f"对象 {entity.id} 的工件坐标超出可表示范围。") from exc
        edges = _require_edges(entity.id, geom)
        side = spec["compensation"]
        if side == "auto":
            side = "outside" if row["role"] == "outer" else "inside"
        if side != "none":
            try:
                result = offset_contour(geom, distance_mm=spec["tool_diameter_mm"] / 2, side=side, join="round")
                if len(result) != 1:
                    raise ValueError("补偿产生多个不连通边界。")
                geom = result[0]
                edges = _require_edges(entity.id, geom)
                _ring(geom)
            except (ValueError, WorkbenchError) as exc:
                raise WorkbenchError("OFFSET_COLLAPSE", f"对象 {entity.id} 无法生成单一补偿轮廓。{exc}") from exc
        bb = _cutter_bounds(entity.id, geom, spec["stock_bounds_mm"])
        coords.append((row, geom, side, bb, edges))
    if mode == "closed_profile":
        try:
            new_depths = _relations([(row["entity_id"], geom) for row, geom, _, _, _ in coords], output=True)
        except ValueError as exc:
            raise WorkbenchError("DEGENERATE_GEOMETRY", "工件坐标中的轮廓已退化。") from exc
        if new_depths != [row["nesting_depth"] for row in contour_rows]:
            raise WorkbenchError("OFFSET_COLLAPSE", "补偿后轮廓包含关系发生变化。")
        coords.sort(key=lambda item: -(item[0]["nesting_depth"] or 0))
    return coords


def preview(entities: list[Entity], spec: dict) -> dict:
    spec = parameters(spec)
    mode = spec["mode"]
    verification = "cutter_center_xy_bounds_only"
    if mode == "pocket_raster":
        border, islands, lines = pocket.raster_lines(
            entities, spec["tool_diameter_mm"] / 2, spec["stepover_mm"], tuple(spec["work_origin_mm"]),
        )
        if len(islands) > 1:
            verification = "analytic_2d_multiple_circle_island_clearance"
            island_fields = {"island_entity_ids": [island.id for island in islands]}
        elif islands:
            verification = "analytic_2d_circle_island_clearance"
            island_fields = {"island_entity_id": islands[0].id}
        else:
            verification = "analytic_2d_rectangular_clearance"
            island_fields = {}
        side = "keep_island" if islands else "inside"
        coords = []
        for row, line in lines:
            details = {"entity_id": border.id, **island_fields, "scan_row": row,
                       "closed": False, "nesting_depth": None, "role": "pocket_scan"}
            edges = _require_edges(border.id, line)
            bb = _cutter_bounds(border.id, line, spec["stock_bounds_mm"])
            coords.append((details, line, side, bb, edges))
    else:
        coords = _contour_paths(entities, spec)

    depth = Decimal(str(spec["depth_mm"]))
    step = Decimal(str(spec["max_stepdown_mm"]))
    level_count = int((depth / step).to_integral_value(rounding=ROUND_CEILING))
    if (level_count > MAX_DEPTH_LEVELS or len(coords) * level_count > MAX_PATHS
            or sum(len(edges) for _, _, _, _, edges in coords) * level_count > MAX_OUTPUT_SEGMENTS):
        raise WorkbenchError("TOO_COMPLEX", "离线预览超出层数、路径数或输出段数上限。")

    safe_z = spec["safety_z_mm"]
    levels = []
    last_xy = None
    for index in range(1, level_count + 1):
        z = -float(min(depth, step * index))
        paths = []
        for row, geom, side, bb, edges in coords:
            start = edges[0].start
            if row["closed"] and isinstance(geom, Arc):
                # A full-turn ARC retains its own start angle when exported in the preview.
                span = arc_span(geom)
                start = span.at(span.start)
            end = start if row["closed"] else edges[-1].end
            motions = []
            if last_xy is not None and last_xy != start:
                motions.append({"kind": "travel", "from_mm": [*last_xy, safe_z], "to_mm": [*start, safe_z]})
            motions.extend((
                {"kind": "approach", "from_mm": [*start, safe_z], "to_mm": [*start, z]},
                {"kind": "cut", "z_mm": z},
                {"kind": "retract", "from_mm": [*end, z], "to_mm": [*end, safe_z]},
            ))
            paths.append({**row, "side": side, "centerline": serialized_shape(geom),
                          "bounds_mm": bb.as_dict(), "motions": motions})
            last_xy = end
        levels.append({"z_mm": z, "paths": paths})
    return {"schema_version": 1, "scope": "offline_preview_only", "units": "mm",
            "verification": verification, "parameters": spec, "levels": levels}
