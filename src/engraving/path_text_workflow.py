"""Atomic, user-confirmed operations on a bound text master and independent contour copies."""
from dataclasses import dataclass, replace
import json
from time import monotonic
from uuid import uuid4

from .document import Entity, WorkbenchError, validate_project_metadata
from .editable_text import EditableText, make_editable_text
from .geometry import validate_extents
from .node_workflow import Ticket
from .path_text import PathText, bind_text


def baseline_state(master, by_id):
    entity = by_id.get(master.baseline_id)
    if entity is None:
        return "missing"
    return "current" if entity.geometry == master.baseline_geometry else "changed"


def unbound(master):
    return make_editable_text(EditableText.as_fields(master))


def _require_current(master, by_id):
    if baseline_state(master, by_id) != "current":
        raise WorkbenchError("STALE_BASELINE", "基线已删除或改变；请选择当前基线重新绑定，或先解除关联。")


def _json(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, allow_nan=False, separators=(",", ":"))


@dataclass(frozen=True)
class PathTicket(Ticket):
    review_json: str
    action: str

    def report(self):
        before = {e.id: e for e in self.original.entities}
        after = {e.id: e for e in self.staged.entities}
        return {"document_id": self.doc.id, "revision": self.revision, "selection_epoch": self.epoch,
                "path_text_preview_id": self.token, "requires_local_confirmation": True,
                "parameters": json.loads(self.request_json), "review": json.loads(self.review_json),
                "entity_ids": list(self.ids), "result_ids": list(self.results),
                "before": [before[i].as_dict() for i in self.ids],
                "preview": [after[i].as_dict() for i in self.results],
                "notice": "沿线排版是设计效果。轮廓副本必须在桌面明确确认，既有文字、基线不会因转曲被删除。"}

    def verify_display(self):
        from .editable_text_display import font_report
        from .path_text_display import outline_copies
        report = json.loads(self.review_json)
        by_id = {e.id:e for e in self.staged.entities}
        master = by_id[self.ids[0]].geometry
        if self.action == "outlines":
            _require_current(master, by_id)
            rings, font = outline_copies(master)
            if tuple(rings) != tuple(by_id[k].geometry for k in self.results):
                raise WorkbenchError("STALE_PREVIEW", "字形轮廓已改变，必须重新预览。")
        else:
            font = font_report(master)
        if font != report["font"]:
            raise WorkbenchError("STALE_PREVIEW", "实际字体或显示条件已变化，必须重新预览。")


def stage(doc, items, action, layout, epoch):
    from .editable_text_display import font_report
    from .path_text_display import outline_copies
    base, revision = doc.drawing, doc.revision
    project_path, source_path = doc.project_path, doc.source_path
    ids = tuple(e.id for e in items)
    if type(epoch) is not int or doc.selection_epoch != epoch or ids != doc.selection:
        raise WorkbenchError("STALE_SELECTION", "请重新核对当前有序选区，文字在前、基线在后。")
    target = items[0]
    master = target.geometry
    if not isinstance(master, EditableText):
        raise WorkbenchError("UNSUPPORTED_GEOMETRY", "首项必须是原生可编辑文字，不能从轮廓猜测原文。")
    by_id = {e.id:e for e in base.entities}
    old_state = baseline_state(master, by_id) if isinstance(master, PathText) else "not_bound"
    if action == "bind":
        guide = items[1]
        result = bind_text(master, guide.id, guide.geometry, layout)
        if result == master:
            raise ValueError("关联基线与参数未改变。")
        font = font_report(result)
        facts = dict(baseline_id=guide.id, baseline_state="current", previous_baseline_state=old_state,
                     layout=result.layout_diagnostics(), source_anchor_mm=list(master.anchor_mm))
    elif action == "detach":
        if not isinstance(master, PathText):
            raise ValueError("只可解除沿线文字母版的关联。")
        result = unbound(master)
        font = font_report(result)
        facts = dict(baseline_id=master.baseline_id, baseline_state=old_state, result_state="not_bound",
                     source_anchor_mm=list(master.anchor_mm))
    else:
        if not isinstance(master, PathText):
            raise ValueError("先选择已有沿线排版关联的文字。")
        _require_current(master, by_id)
        rings, font = outline_copies(master)
        if not rings:
            raise ValueError("没有可供复核的独立闭合轮廓。")
        # No source/group/role is inherited by a new derived outline.
        for ring in rings:
            validate_extents(ring)
        added = tuple(Entity(uuid4().hex, ring, target.layer, target.color) for ring in rings)
        entities, result_ids = base.entities + added, tuple(e.id for e in added)
        facts = dict(baseline_id=master.baseline_id, baseline_state=old_state, master_id=target.id,
                     layout=master.layout_diagnostics(), copied_rings=len(rings), source_preserved=True,
                     unassigned_cutting_roles=True, requires_desktop_font_rights=True)
    if action != "outlines":
        modified = replace(target, geometry=result)
        entities = tuple(modified if e.id == target.id else e for e in base.entities)
        result_ids = (target.id,)
    candidate = replace(base, entities=entities)
    validate_project_metadata(candidate)
    t = PathTicket(doc, base, revision, epoch, ids, project_path, source_path,
                   uuid4().hex, monotonic() + 300, candidate, result_ids, _json({"action":action,"layout":layout}),
                   _json(dict(font=font, **facts)), action)
    # Always bound the complete native review, even if the transport returns only
    # outline counts/hashes pending the user's desktop rights acknowledgement.
    if len(_json(t.report()).encode("utf-8")) > 750_000:
        raise ValueError("文字预览超出单次完整复核容量；请缩短字串或简化基线。")
    return t
