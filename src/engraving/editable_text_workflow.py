"""One version-bound text proposal shared by the desktop and the local MCP client."""
from dataclasses import dataclass, replace
import json
from time import monotonic
from uuid import uuid4

from .document import Entity, WorkbenchError, validate_project_metadata
from .editable_text import EditableText, make_editable_text
from .node_workflow import Ticket


@dataclass(frozen=True)
class TextTicket(Ticket):
    font_evidence_json: str

    def report(self):
        by_id = {item.id: item for item in self.staged.entities}
        originals = {item.id: item for item in self.original.entities}
        return {"document_id": self.doc.id, "revision": self.revision, "selection_epoch": self.epoch,
                "text_preview_id": self.token, "requires_local_confirmation": True,
                "parameters": json.loads(self.request_json), "entity_ids": list(self.ids),
                "result_ids": list(self.results), "before": [originals[k].as_dict() for k in self.ids],
                "preview": [by_id[self.results[0]].as_dict()], "text_review": json.loads(self.font_evidence_json),
                "notice": "仅保存可编辑文字与字体选择，不嵌入字体、不生成轮廓、不生成加工路径。"}


def stage(doc, target, specification, epoch, layer):
    from .editable_text_display import font_report

    base = doc.drawing
    revision = doc.revision
    ids = () if target is None else (target.id,)
    if type(epoch) is not int or epoch != doc.selection_epoch or ids != doc.selection:
        raise WorkbenchError("STALE_SELECTION", "新建请先清空选区，编辑请仅选中一项可编辑文字。")
    if target is not None and not isinstance(target.geometry, EditableText):
        raise WorkbenchError("UNSUPPORTED_GEOMETRY", "选中项不是原生可编辑文字，不能从既有轮廓猜测文字或字体。")
    text = make_editable_text(specification)
    if target is not None:
        from .path_text import PathText, bind_text
        from .path_text_workflow import _require_current
        if isinstance(target.geometry, PathText):
            old = target.geometry
            _require_current(old, {e.id:e for e in base.entities})
            # A content/font edit must never silently detach a living association.
            text = bind_text(text, old.baseline_id, old.baseline_geometry, old.layout_spec())
    if target is not None and target.geometry == text:
        raise ValueError("文字和排版参数未改变，不产生空历史。")
    entity = Entity(uuid4().hex, text, layer.name) if target is None else replace(target, geometry=text)
    entities = (base.entities + (entity,) if target is None else
                tuple(entity if e is target else e for e in base.entities))
    staged = replace(base, entities=entities)
    validate_project_metadata(staged)
    evidence = font_report(text)
    return TextTicket(doc, base, revision, epoch, ids, doc.project_path, doc.source_path,
                      uuid4().hex, monotonic()+300, staged, (entity.id,),
                      json.dumps(EditableText.as_fields(text), ensure_ascii=False, allow_nan=False),
                      json.dumps(evidence, ensure_ascii=False, allow_nan=False))
