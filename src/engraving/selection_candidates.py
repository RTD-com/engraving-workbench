"""S28: bounded, versioned candidate evidence, with no implicit selection."""

from dataclasses import dataclass
from math import isfinite
import re
from typing import Literal

from .cam import canonical_digest
from .document import CONTOUR_ROLES, Drawing, WorkbenchError
from .geometry import BezierPath, CurveChain, Polyline, bounds_of, geometry_type

SCOPE = "selection_candidate_review"
VERSION = 1
MAX_ID_CHARS = 128
MAX_LAYER_CHARS = 255
MAX_SCANNED_ENTITIES = 100_000
MAX_CANDIDATES = 4096
MAX_BOUND_POINTS = 120_000
MAX_CHOICES = 100
SOURCE_SCOPES = ("drawing", "selected")
LAYER_STATES = ("visible", "selectable", "all")
ENTITY_TYPES = ("PATH_TEXT", "EDITABLE_TEXT", "ELLIPSE", "POINT", "LINE", "CIRCLE", "ARC", "POLYLINE", "BEZIERPATH", "CURVECHAIN")
ROLES = (*CONTOUR_ROLES, "unassigned")
type SourceScope = Literal["drawing", "selected"]
type LayerState = Literal["visible", "selectable", "all"]
type EntityType = Literal["PATH_TEXT", "EDITABLE_TEXT", "ELLIPSE", "POINT", "LINE", "CIRCLE", "ARC", "POLYLINE", "BEZIERPATH", "CURVECHAIN"]
type Role = Literal["on_line", "region", "outline", "ignore", "unassigned"]
type Box = tuple[float, float, float, float]


def valid_id(value):
    return type(value) is str and 1 <= len(value) <= MAX_ID_CHARS and bool(value.strip()) and value.isprintable()


def valid_hash(value):
    return type(value) is str and re.fullmatch(r"[0-9a-f]{64}", value) is not None


@dataclass(frozen=True, slots=True)
class Query:
    scope: SourceScope
    layer_state: LayerState
    layer: str | None = None
    entity_type: EntityType | None = None
    role: Role | None = None
    group_id: str | None = None
    entity_id: str | None = None
    entity_ids: tuple[str, ...] | None = None
    color: int | None = None

    def report(self):
        values = {"scope": self.scope, "layer_state": self.layer_state, "layer": self.layer,
                  "entity_type": self.entity_type, "role": self.role, "group_id": self.group_id,
                  "entity_id": self.entity_id,
                  "entity_ids": None if self.entity_ids is None else list(self.entity_ids), "color": self.color}
        return {key: value for key, value in values.items() if value is not None}


def parameters(raw):
    if (type(raw) is not dict or not raw.keys() <= Query.__dataclass_fields__.keys()
            or type(raw.get("scope")) is not str or raw["scope"] not in SOURCE_SCOPES):
        raise WorkbenchError("INVALID_SELECTION_QUERY", "须指定查找范围 drawing 或 selected，且只接受结构化过滤字段。")
    try:
        for field, choices in (("layer_state", LAYER_STATES), ("entity_type", ENTITY_TYPES), ("role", ROLES)):
            value = raw.get(field, "visible" if field == "layer_state" else None)
            if (field == "layer_state" or value is not None) and (type(value) is not str or value not in choices):
                raise ValueError(f"{field} 取值不支持。")
        for key in ("group_id", "entity_id"):
            if raw.get(key) is not None and not valid_id(raw[key]):
                raise ValueError(f"{key} 需要有限长度的完整标识。")
        ids = raw.get("entity_ids")
        if ids is not None and (type(ids) is not list or len(ids) > MAX_CANDIDATES
                                or any(not valid_id(key) for key in ids) or len(set(ids)) != len(ids)):
            raise ValueError("entity_ids 需要有界、不重复的完整标识列表；空列表明确表示没有命中。")
        color = raw.get("color")
        if color is not None and (type(color) is not int or not 0 <= color <= 256):
            raise ValueError("color 必须为 0 至 256 的对象原始 ACI 色号。")
        layer = raw.get("layer")
        if layer is not None and (type(layer) is not str or not 1 <= len(layer) <= MAX_LAYER_CHARS
                                  or not layer.strip() or not layer.isprintable()):
            raise ValueError("图层名必须为非空可显示文字。")
    except ValueError as error:
        raise WorkbenchError("INVALID_SELECTION_QUERY", str(error)) from error
    values = {"layer_state": "visible"} | raw
    if values.get("entity_ids") is not None:
        values["entity_ids"] = tuple(values["entity_ids"])
    return Query(**values)


def choices(entity_ids):
    if (type(entity_ids) is not list or not 1 <= len(entity_ids) <= MAX_CHOICES
            or any(not valid_id(key) for key in entity_ids) or len(set(entity_ids)) != len(entity_ids)):
        raise WorkbenchError("INVALID_ARGUMENT", f"请明确给出 1 至 {MAX_CHOICES} 个不重复的候选完整 ID。")


@dataclass(frozen=True, slots=True)
class Context:
    document_id: str
    revision: int
    selection_epoch: int

    def report(self):
        return {"document_id": self.document_id, "revision": self.revision, "selection_epoch": self.selection_epoch}


@dataclass(frozen=True, slots=True)
class Candidate:
    entity_id: str
    drawing_index: int
    type: EntityType
    layer: str
    color: int
    role: Role | None
    direct_group_id: str | None
    selected: bool
    visible: bool
    locked: bool
    bounds_mm: Box | None

    def report(self):
        blocked = "LAYER_HIDDEN" if not self.visible else "LAYER_LOCKED" if self.locked else None
        bounds = dict(zip(("min_x", "min_y", "max_x", "max_y"), self.bounds_mm, strict=True)) if self.bounds_mm else None
        return {"entity_id": self.entity_id, "drawing_index": self.drawing_index, "type": self.type, "layer": self.layer, "color": self.color,
                "role": self.role, "direct_group_id": self.direct_group_id, "selected": self.selected,
                "visible": self.visible, "locked": self.locked, "selectable": blocked is None,
                "highlightable": self.visible, "blocked_reason": blocked, "bounds_mm": bounds}


@dataclass(frozen=True, slots=True)
class Snapshot:
    context: Context
    query: Query
    rows: tuple[Candidate, ...]
    candidate_hash: str

    def page(self, offset, limit):
        total = len(self.rows)
        if offset > total:
            raise WorkbenchError("INVALID_ARGUMENT", "候选的分页偏移超过本次完整候选数。")
        end = offset + limit
        return self.context.report() | {
            "scope": SCOPE, "schema_version": VERSION, "query": self.query.report(),
            "candidate_hash": self.candidate_hash, "status": "not_found" if total == 0 else "unique" if total == 1 else "ambiguous",
            "total": total, "selectable_count": sum(row.visible and not row.locked for row in self.rows),
            "highlightable_count": sum(row.visible for row in self.rows),
            "offset": offset, "next_offset": end if end < total else None,
            "candidates": [row.report() for row in self.rows[offset:end]], "auto_selected": False,
        }


def build(drawing: Drawing, selection: tuple[str, ...], query: Query,
          context: Context, members: set[str] | None) -> Snapshot:
    if len(drawing.entities) > MAX_SCANNED_ENTITIES:
        raise WorkbenchError("SELECTION_QUERY_LIMIT", "当前图形数超过有界候选扫描范围。")
    layers = {row.name.casefold(): row for row in drawing.layers}
    roles = dict(drawing.contour_roles)
    groups = {eid: group.id for group in drawing.groups for eid in group.entity_ids}
    selected = set(selection)
    limited = None if query.entity_ids is None else set(query.entity_ids)
    layer_key = query.layer.casefold() if query.layer is not None else None
    rows, seen = [], set()
    bound_points = 0
    for index, entity in enumerate(drawing.entities):
        entity_id = entity.id
        if type(entity_id) is not str or not entity_id or entity_id in seen:
            raise WorkbenchError("INVALID_SELECTION_SOURCE", "对象标识缺失或在图纸中重复，不能按稳定 ID 匹配。")
        seen.add(entity_id)
        if (query.scope == "selected" and entity_id not in selected
                or (query.entity_id is not None and entity_id != query.entity_id)
                or (limited is not None and entity_id not in limited)
                or (members is not None and entity_id not in members)
                or (query.color is not None and entity.color != query.color)):
            continue
        key = entity.layer.casefold()
        if layer_key is not None and key != layer_key:
            continue
        layer = layers.get(key)
        if layer is None:
            raise WorkbenchError("INVALID_SELECTION_SOURCE", "对象引用不存在的图层，拒绝候选。")
        if ((query.layer_state != "all" and not layer.visible)
                or (query.layer_state == "selectable" and layer.locked)):
            continue
        kind, role = geometry_type(entity.geometry), roles.get(entity_id)
        if ((query.entity_type is not None and query.entity_type != kind)
                or (query.role is not None and query.role != (role if role is not None else "unassigned"))):
            continue
        if not valid_id(entity_id) or kind not in ENTITY_TYPES:
            raise WorkbenchError("INVALID_SELECTION_SOURCE", "候选的对象标识或几何类型无效。")
        if len(rows) >= MAX_CANDIDATES:
            raise WorkbenchError("SELECTION_QUERY_LIMIT", f"候选超过 {MAX_CANDIDATES:,} 个，请明确缩小范围。")
        bounds = None
        if layer.visible:
            geometry = entity.geometry
            bound_points += len(geometry.vertices) if isinstance(geometry, Polyline) else (
                len(geometry.points) if isinstance(geometry, (BezierPath, CurveChain)) else 1)
            if bound_points > MAX_BOUND_POINTS:
                raise WorkbenchError("SELECTION_QUERY_LIMIT", "候选图形的外框计算量超限，请明确缩小范围。")
            try:
                b = bounds_of(geometry)
                bounds = (b.min_x, b.min_y, b.max_x, b.max_y)
                if not all(isfinite(x) for x in bounds) or b.min_x > b.max_x or b.min_y > b.max_y:
                    raise ValueError("无效外框")
            except (ValueError, TypeError, OverflowError, AttributeError) as error:
                raise WorkbenchError("INVALID_SELECTION_SOURCE", "有候选的图形外框无法表示。") from error
        rows.append(Candidate(entity_id, index, kind, layer.name, entity.color, role, groups.get(entity_id), entity_id in selected,
                              layer.visible, layer.locked, bounds))
    frozen = tuple(rows)
    digest = canonical_digest({"scope": SCOPE, "schema": VERSION, **context.report(),
                               "query": query.report(), "rows": [row.report() for row in frozen]})
    return Snapshot(context, query, frozen, digest)
