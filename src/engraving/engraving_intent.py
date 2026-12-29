"""Read-only geometry intent annotations, never a repair or a machining plan."""

from collections import Counter
from fractions import Fraction
from math import hypot, isfinite
from typing import Literal

from .cam import canonical_digest
from .document import WorkbenchError
from .geometry import Arc, BezierPath, CurveChain, Circle, DesignPoint, EditableText, Ellipse, Line, Polyline, arc_span, geometry_dict, geometry_type, number
from .segments import is_closed

type IntentRole = Literal["frame", "ignore", "hold", "on_line", "pocket", "island"]
type EndpointIntent = Literal["keep", "inspect_keep", "preview_close"]
MAX_ASSIGNMENTS = 4096
MAX_POINTS = 65_536
MAX_PAGE = 100
MAX_CLOSURE_MM = 10.0
_ROLES = {
    "frame": "reference_only",
    "hold": "preserve_no_implicit_drill",
    "ignore": "excluded",
    "on_line": "original_stroke_only",
    "pocket": "requires_boundary_and_recipe_checks",
    "island": "preserve_requires_boundary_checks",
}
_INTENTS = ("keep", "inspect_keep", "preview_close")
_BOUNDARY = ("pocket", "island")


def _invalid(message):
    return WorkbenchError("INVALID_ARGUMENT", message)


def _normalized(assignments):
    if type(assignments) is not list or not 1 <= len(assignments) <= MAX_ASSIGNMENTS:
        raise _invalid(f"请明确提供 1 至 {MAX_ASSIGNMENTS} 行工艺意图。")
    normalized = {}
    for spec in assignments:
        if (type(spec) is not dict or not {"entity_id", "role"} <= spec.keys()
                or not spec.keys() <= {"entity_id", "role", "endpoint_intent", "max_gap_mm"}):
            raise _invalid("工艺意图只接受对象 ID、草案角色、端点意图及其可选的明确闭合上限。")
        key, role, intent = spec["entity_id"], spec["role"], spec.get("endpoint_intent", "keep")
        if (type(key) is not str or not 1 <= len(key) <= 128 or key in normalized
                or type(role) is not str or role not in _ROLES
                or type(intent) is not str or intent not in _INTENTS):
            raise _invalid("对象 ID、角色或端点意图无效，或同一对象被列出多次。")
        tolerance = None
        if intent == "preview_close":
            if role not in _BOUNDARY:
                raise _invalid("只有明确是口袋或保留岛的边界才能提出仅供预览的自身闭合。")
            try:
                tolerance = number(spec.get("max_gap_mm"))
            except (ValueError, OverflowError):
                raise _invalid("预览闭合须提供有限的正数毫米上限。") from None
            if not 0 < tolerance <= MAX_CLOSURE_MM:
                raise _invalid(f"预览闭合上限须大于零且不超过 {MAX_CLOSURE_MM:g} mm。")
        elif "max_gap_mm" in spec:
            raise _invalid("只有 preview_close 接受 max_gap_mm，不能在保留时暗中设置闭合。")
        normalized[key] = role, intent, tolerance
    return normalized


def _ends(shape):
    if isinstance(shape, Polyline):
        return shape.vertices[0].xy, shape.vertices[-1].xy
    if isinstance(shape, Line):
        return shape.start, shape.end
    if isinstance(shape, Arc):
        span = arc_span(shape)
        return span.at(span.start), span.at(span.start + span.sweep)
    if isinstance(shape, (CurveChain, BezierPath)):
        return shape.points[0], shape.points[-1]
    return None, None


def _endpoints(shape, role, intent, maximum):
    if isinstance(shape, (DesignPoint, EditableText, Ellipse, CurveChain)) and (role not in ("ignore", "frame", "hold") or intent != "keep"):
        raise WorkbenchError("UNSUPPORTED_GEOMETRY", "可编辑文字、设计点、解析椭圆和原生混合曲线只接受参考/保留/忽略，不推断可加工边界。")
    if isinstance(shape, (DesignPoint, EditableText)):
        return {"source_closed": False, "start_mm": None, "end_mm": None, "gap_mm": None,
                "endpoint_state": "not_a_contour", "proposed_closure": None, "boundary_status": "not_applicable"}
    closed = is_closed(shape)
    start, end = _ends(shape)
    suggestion, gap = None, None
    if closed:
        state = "native_closed"
    else:
        # Compare against the real represented input, not the rounded display length.
        try:
            dx, dy = (Fraction(q) - Fraction(p) for p, q in zip(start, end))
            exact_gap2 = dx * dx + dy * dy
            gap = hypot(float(dx), float(dy))
        except (ValueError, OverflowError):
            raise _invalid("同一对象的端点距离超出可展示的数值范围。") from None
        if not isfinite(gap):
            raise _invalid("同一对象的端点距离超出可展示的数值范围。")
        state = "coincident_kept" if exact_gap2 == 0 else "open_kept"
        if intent == "inspect_keep" and exact_gap2:
            state = "inspect_open_kept"
        if intent == "preview_close" and exact_gap2:
            if not isinstance(shape, Polyline):
                state = "unsupported_preview_geometry"
            elif len(shape.vertices) < 3:
                state = "insufficient_boundary_vertices"
            elif exact_gap2 > Fraction(maximum) ** 2:
                state = "gap_exceeds_explicit_limit"
            else:
                state = "closure_proposed_only"
                suggestion = {"type": "line", "start_mm": list(end), "end_mm": list(start), "preview_only": True}
    if role in _BOUNDARY:
        boundary = {
            "native_closed": "geometry_unverified",
            "coincident_kept": "coincident_open_flag_unverified",
            "closure_proposed_only": "clip_or_cut_not_authorized",
        }.get(state, "open_or_unsupported")
    else:
        boundary = "not_applicable"
    return {"source_closed": closed, "start_mm": None if start is None else list(start),
            "end_mm": None if end is None else list(end), "gap_mm": gap, "endpoint_state": state,
            "proposed_closure": suggestion, "boundary_status": boundary}


def _source_shape(shape):
    return canonical_digest({"type": geometry_type(shape), **geometry_dict(shape)})


def preview(doc, assignments, offset, limit, draft_hash):
    if (type(offset) is not int or offset < 0 or type(limit) is not int or not 1 <= limit <= MAX_PAGE
            or draft_hash is not None and (type(draft_hash) is not str or len(draft_hash) != 64
                or any(c not in "0123456789abcdef" for c in draft_hash)) or offset > 0 and draft_hash is None):
        raise _invalid("分页须提供有效偏移、条数，以及续页的当前草案摘要。")
    result = snapshot(doc, assignments, draft_hash)
    if offset > result["total"]:
        raise _invalid("草案分页偏移超过标注数量。")
    end = offset + limit
    return result | {"rows": result["rows"][offset:end], "offset": offset,
                     "next_offset": end if end < result["total"] else None}


def snapshot(doc, assignments, draft_hash=None):
    annotations = _normalized(assignments)
    drawing = doc.drawing
    guard = {"document_id": doc.id, "revision": doc.revision}
    by_id = {entity.id: entity for entity in drawing.entities if entity.id in annotations}
    if len(by_id) != len(annotations):
        raise WorkbenchError("UNKNOWN_ENTITY", "有明确标注的对象已不在当前工程中；不返回部分草案。")
    layers = {layer.name.casefold(): layer for layer in drawing.layers}
    stored = dict(drawing.contour_roles)
    points_used = 0
    rows = []
    for entity_id, (role, intent, tolerance) in annotations.items():
        entity = by_id[entity_id]
        shape = entity.geometry
        points_used += (len(shape.vertices) if isinstance(shape, Polyline)
                        else len(shape.points) if isinstance(shape, (CurveChain, BezierPath)) else 2)
        if points_used > MAX_POINTS:
            raise WorkbenchError("TOO_COMPLEX", "标注内原图形点数过多，未返回任何部分结果。")
        layer = layers[entity.layer.casefold()]
        rows.append({"entity_id": entity_id, "entity_type": geometry_type(shape), "layer": entity.layer,
                     "layer_visible": layer.visible, "layer_locked": layer.locked,
                     "stored_contour_role": stored.get(entity_id), "role": role, "endpoint_intent": intent,
                     "max_gap_mm": tolerance, "intent_status": _ROLES[role], "source_geometry_hash": _source_shape(shape),
                     **_endpoints(shape, role, intent, tolerance)})
    digest = canonical_digest({"schema_version": 1, **guard, "rows": rows})
    if draft_hash is not None and draft_hash != digest:
        raise WorkbenchError("STALE_ENGRAVING_INTENT", "原图或标注已变化，不能继续读旧草案。")
    return {"scope": "offline_engraving_intent_only", "schema_version": 1, "units": "mm", **guard,
            "draft_hash": digest, "total": len(rows), "unassigned_count": len(drawing.entities) - len(rows),
            "role_counts": dict(Counter(row["role"] for row in rows)),
            "endpoint_counts": dict(Counter(row["endpoint_state"] for row in rows)),
            "topology_verified": False, "toolpath_generated": False, "rows": rows}
