"""Presentation-only edit: bounded exact membership, preflight and single-use approval."""
from dataclasses import dataclass, replace
import json
from time import monotonic
from uuid import uuid4

from . import region_topology
from .design_paint import DesignPaint, binding_state, geometry_digest, validate_styles
from .document import WorkbenchError, validate_project_metadata
from .node_workflow import Ticket

FIELDS = frozenset(("fill_rgb", "stroke_rgb", "stroke_visible", "opacity"))


def _report_styles(paints, ids):
    target = set(ids)
    return [dict(position=i+1, **p.as_dict()) for i,p in enumerate(paints) if target.intersection(p.ids)]


def inspect_item(drawing, entity):
    for n, paint in enumerate(drawing.design_paints, 1):
        if entity.id in paint.ids:
            return {**paint.as_dict(), "position":n, "state":binding_state(paint,{e.id:e for e in drawing.entities}),
                    "changes_machining":False}
    return None


@dataclass(frozen=True)
class PaintTicket(Ticket):
    topology_json: str

    def report(self):
        # No duplicate model geometry and no transient GUI-specific values on the wire.
        return {"document_id": self.doc.id, "revision": self.revision, "selection_epoch": self.epoch,
                "design_paint_preview_id": self.token, "requires_local_confirmation": True,
                "parameters":json.loads(self.request_json), "entity_ids":list(self.ids), "result_ids":list(self.results),
                "before": _report_styles(self.original.design_paints,self.ids), "preview":[],
                "review":{"styles":_report_styles(self.staged.design_paints,self.ids),
                          "rings":json.loads(self.topology_json), "geometry_changed":False,
                          "affects_machining":False, "order":"back_to_front"},
                "notice":"仅改变二维设计图外观，不改变几何、图层 ACI、工序、刀路或机床输出。"}


def stage(doc, items, action, spec, epoch):
    base, rev = doc.drawing, doc.revision
    ids = tuple(e.id for e in items)
    if type(epoch) is not int or epoch != doc.selection_epoch or ids != doc.selection:
        raise WorkbenchError("STALE_SELECTION", "请重新核对当前工程的有序选区。")
    chosen = set(ids)
    paints = base.design_paints
    overlap = tuple(i for i,p in enumerate(paints) if chosen.intersection(p.ids))
    covered = {key for i in overlap for key in paints[i].ids}
    if covered - chosen:
        raise WorkbenchError("INCOMPLETE_PAINT_SELECTION", "请选齐该外观组的所有成员，包括孔；不拆分已有填充。")
    chosen_indexes = set(overlap)
    selected = tuple(paints[i] for i in overlap)
    remaining = tuple(p for i,p in enumerate(paints) if i not in chosen_indexes)
    rings = []
    if action == "apply":
        if type(spec) is not dict or spec.keys() != FIELDS:
            raise ValueError("须明确填写填充色、轮廓色、轮廓可见和不透明度，不接受额外字段。")
        style = DesignPaint(ids,geometry_digest(items),**spec)
        validate_styles((style,))
        if style.fill_rgb is not None:
            if len({e.layer.casefold() for e in items}) != 1:
                raise ValueError("复合填充的外环、孔及岛须在同一图层。")
            topology = region_topology.inspect(items)
            if not topology["valid"]:
                codes = [issue["code"] for row in topology["rings"] for issue in row["issues"]]
                codes.extend(row["kind"] for row in topology["relations"] if row["kind"] not in {"inside","contains","separate"})
                raise WorkbenchError("INVALID_FILL_BOUNDARY", "当前选择不能形成无歧义的封闭填充：" +
                                     "、".join(dict.fromkeys(codes or [topology.get("reason","未确认")])) +
                                     "。不会自动补线；文字须显式制作独立轮廓。")
            rings = [{k:r[k] for k in ("id","parent_id","depth","role")} for r in topology["rings"]]
        # A replacement inherits the former frontmost slot; a new group starts in front.
        slot = (sum(i not in chosen_indexes for i in range(overlap[-1])) if overlap else len(remaining))
        result = remaining[:slot] + (style,) + remaining[slot:]
    else:
        if spec is not None or action not in ("clear","front","back"):
            raise ValueError("取消或调整叠放顺序不接受新外观参数。")
        if covered != chosen:
            raise ValueError("所选对象中有未设置外观的成员；请先明确选中完整的外观组。")
        result = remaining if action == "clear" else (
            remaining + selected if action == "front" else selected + remaining)
    if result == paints:
        raise ValueError("外观或显示顺序没有改变，不增加撤销记录。")
    candidate = replace(base, design_paints=result)
    validate_project_metadata(candidate)
    return PaintTicket(doc,base,rev,epoch,ids,doc.project_path,doc.source_path,uuid4().hex,monotonic()+300,
                       candidate,ids,json.dumps(dict(action=action,specification=spec),allow_nan=False),
                       json.dumps(rings,ensure_ascii=False,allow_nan=False))
