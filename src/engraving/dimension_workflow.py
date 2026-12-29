"""Transient query and associative label proposals share document/selection guards.

Measurements are calculated from the current design geometry, not from text boxes,
cached display values or the CAM model. A proposal is never a commit.
"""
from dataclasses import dataclass, replace
import json
from time import monotonic
from uuid import uuid4

from . import dimension_measure, dimension_records
from .document import WorkbenchError, validate_project_metadata
from .geometry import geometry_type
from .node_workflow import Ticket

STYLE_KEYS = {"placement_mm", "prefix", "decimals"}


def selection(drawing, doc, ids, epoch, *, allow_empty=False):
    if (type(ids) is not list or not (0 if allow_empty else 1) <= len(ids) <= 32
            or any(type(k) is not str or not 1 <= len(k) <= 128 for k in ids)
            or len(set(ids)) != len(ids)):
        raise ValueError("需要不重复的稳定对象 ID（最多 32 个）。")
    if (doc.drawing is not drawing or type(epoch) is not int or epoch != doc.selection_epoch
            or tuple(ids) != doc.selection):
        raise WorkbenchError("STALE_SELECTION", "请按当前工程的有序选区及选择序号重新核对。")


def presented(record, index, layers):
    # An orphan remains findable by ID, but a hidden source must not reappear
    # as a measured vector or value via this read-only projection.
    if record is None:
        return None
    if any(key in index and index[key].layer.casefold() not in layers for key in record.ids):
        report = dict(state="hidden", reason="引用对象所在图层不可见。", measurement=None, text="图层不可见")
    else:
        report = dimension_records.project(record, index)
    return {**record.as_dict(), **report}


def review_page(drawing, offset, limit):
    if type(offset) is not int or offset < 0 or type(limit) is not int or not 1 <= limit <= 32:
        raise ValueError("标注分页需要非负偏移和 1–32 条页长。")
    index = {e.id: e for e in drawing.entities}
    layers = {l.name.casefold() for l in drawing.layers if l.visible}
    rows = drawing.dimensions[offset:offset+limit]
    more = offset + len(rows) < len(drawing.dimensions)
    return {"total": len(drawing.dimensions), "offset": offset, "next_offset": offset+limit if more else None,
            "dimensions": [presented(row, index, layers) for row in rows]}


@dataclass(frozen=True)
class DimensionTicket(Ticket):
    dim_id: str
    review_json: str

    def report(self):
        return {"document_id": self.doc.id, "revision": self.revision, "selection_epoch": self.epoch,
                "entity_ids": list(self.ids), "dimension_preview_id": self.token,
                "requires_local_confirmation": True, "parameters": json.loads(self.request_json),
                "review": json.loads(self.review_json), "changes_machining": False,
                "notice": "仅在当前工程添加、修改或移除关联标注，不改变图形坐标、加工工序或刀路。"}


def stage(doc, items, action, spec, epoch):
    base = doc.drawing
    ids = tuple(e.id for e in items)
    if type(spec) is not dict or type(action) is not str or action not in ("create", "update", "remove"):
        raise ValueError("标注操作应为 create、update 或 remove，并明确填写对应参数。")
    by_id = {e.id: e for e in base.entities}
    layers = {layer.name.casefold() for layer in base.layers if layer.visible}
    before = after = None
    if action == "create":
        if spec.keys() != STYLE_KEYS | {"kind", "anchors"}:
            raise ValueError("新增标注需明确类型、锚点、放置坐标、小数位数和前缀。")
        if type(spec["anchors"]) is not list:
            raise ValueError("锚点须为有序列表。")
        if type(spec["placement_mm"]) is not list or len(spec["placement_mm"]) != 2:
            raise ValueError("请明确标注放置点的两个毫米坐标。")
        # Resolve a natural default only at creation; serialize the named semantic
        # feature, never an inferred point index or a rounded measured value.
        if spec["kind"] in ("coordinate", "bounds", "curve_length_estimate"):
            raise ValueError("点坐标、外包框与近似曲线弧长仅供临时测量，不能保存为精确标量尺寸。")
        measured = dimension_measure.measure(items, spec["kind"], spec["anchors"])
        bound = tuple(measured["anchors"]) if spec["kind"] in (
            "distance", "horizontal", "vertical", "three_point_angle") else tuple(spec["anchors"])
        after = dimension_records.Dimension(id=uuid4().hex, kind=spec["kind"], ids=ids,
                    types=tuple(geometry_type(e.geometry) for e in items), anchors=bound,
                    placement_mm=tuple(spec["placement_mm"]), decimals=spec["decimals"], prefix=spec["prefix"])
        records = (*base.dimensions, after)
        key = after.id
    else:
        keys = ({"dimension_id"} | STYLE_KEYS) if action == "update" else {"dimension_id"}
        if spec.keys() != keys or type(spec["dimension_id"]) is not str:
            raise ValueError("编辑仅可更改放置和显示样式；删除只接受标注 ID。")
        key = spec["dimension_id"]
        before = next((r for r in base.dimensions if r.id == key), None)
        if before is None:
            raise WorkbenchError("UNKNOWN_DIMENSION", "该标注已不存在或不在当前工程。")
        expected = tuple(k for k in before.ids if k in by_id) if action == "remove" else before.ids
        if ids != expected:
            raise WorkbenchError("STALE_SELECTION", "须按原顺序选中该标注对应的对象；移除失联标注时选中仍存在的引用。")
        if action == "update":
            if type(spec["placement_mm"]) is not list or len(spec["placement_mm"]) != 2:
                raise ValueError("请明确标注放置点的两个毫米坐标。")
            after = replace(before, placement_mm=tuple(spec["placement_mm"]), decimals=spec["decimals"],
                            prefix=spec["prefix"])
            if after == before:
                raise ValueError("放置位置和显示样式均未改变。")
        records = tuple(item for record in base.dimensions
                        for item in ((after,) if record.id == key and after is not None
                                     else () if record.id == key else (record,)))
    dimension_records.validate_dimensions(records)
    prior = presented(before, by_id, layers)
    changed = presented(after, by_id, layers)
    if changed is not None and changed["state"] != "current":
        raise ValueError(changed["reason"] or "无法解析标注引用。")
    candidate = replace(base, dimensions=records)
    validate_project_metadata(candidate)
    return DimensionTicket(doc, base, doc.revision, epoch, ids, doc.project_path, doc.source_path,
                           uuid4().hex, monotonic()+300, candidate, ids,
                           json.dumps({"action": action, "specification": spec}, allow_nan=False), key,
                           json.dumps(dict(dimension_id=key, before=prior, after=changed), allow_nan=False))
