"""A local, single-use node-edit proposal; not a public commit tool."""
from dataclasses import dataclass, replace
import json
from time import monotonic
from uuid import uuid4

from .document import Drawing, WorkbenchError, validate_project_metadata
from .node_design import edit
from .geometry import geometry_type


@dataclass(frozen=True)
class Ticket:
    doc: object
    original: Drawing
    revision: int
    epoch: int
    ids: tuple
    project_path: object
    source_path: object
    token: str
    expires: float
    staged: Drawing
    results: tuple
    request_json: str

    def current(self,doc):
        return (doc is self.doc and doc.drawing is self.original and self.revision==doc.revision
                and self.epoch==doc.selection_epoch and self.ids==doc.selection
                and self.project_path==doc.project_path and self.source_path==doc.source_path
                and monotonic()<self.expires)

    def report(self):
        by_id={e.id:e for e in self.staged.entities}
        originals={e.id:e for e in self.original.entities}
        removed=[k for k in self.ids if k not in by_id]
        labels={"LINE":"直线","POLYLINE":"多段线","CURVECHAIN":"多义曲线","BEZIERPATH":"三次路径",
                "ARC":"圆弧","CIRCLE":"圆","ELLIPSE":"椭圆","POINT":"点"}
        def names(entities):
            return "、".join(labels.get(t,t) for t in (geometry_type(e.geometry) for e in entities))
        note=(f"原图 {len(self.ids)} 个（{names(originals[k] for k in self.ids)}） → "
              f"结果 {len(self.results)} 个（{names(by_id[k] for k in self.results)}）。"
              f"保留 {self.results[0]}。"+("将移除："+"、".join(removed)+"。" if removed else "")+
              "不会重算关联工序或输出机床数据。")
        return {"document_id":self.doc.id,"revision":self.revision,"selection_epoch":self.epoch,
                "node_preview_id":self.token,"requires_local_confirmation":True,
                "parameters":json.loads(self.request_json),"entity_ids":list(self.ids),
                "result_ids":list(self.results),"removed_ids":removed,
                "before":[originals[k].as_dict() for k in self.ids],
                "preview":[by_id[k].as_dict() for k in self.results],
                "notice":note}


def stage(doc,items,spec,epoch):
    base=doc.drawing
    ids=tuple(e.id for e in items)
    if type(epoch) is not int or doc.selection_epoch!=epoch or not ids or ids!=doc.selection:
        raise WorkbenchError("STALE_SELECTION","请以当前有序选区及选择序号重新提出节点编辑。")
    current=items[0]
    if len(items)==2:
        def memberships(item):
            return (item.layer,item.color,
                    tuple(x.id for x in base.groups if item.id in x.entity_ids),
                    tuple(x.id for x in base.sources if item.id in x.entity_ids),
                    dict(base.contour_roles).get(item.id))
        if memberships(current)!=memberships(items[1]):
            raise ValueError("融合会丢失不同图层、颜色、分组、来源或角色；先明确整理它们。")
    pieces=edit([item.geometry for item in items],spec)
    ids_changed=len(items)>1 or len(pieces)>1
    if ids_changed and base.r12_source_index is not None:
        indexed={r.original_id for r in base.r12_source_index.entries}
        if indexed.intersection(ids):
            raise ValueError("此操作改变带 R12 原序证明的实体边界；应先编辑独立副本。")
    role=dict(base.contour_roles).get(current.id)
    if len(pieces)>1 and role not in (None,"ignore"):
        raise ValueError("分离将改变已分配加工角色的范围；请先显式清除或忽略。")
    results=tuple(replace(current,id=uuid4().hex if j else current.id,geometry=s)
                  for j,s in enumerate(pieces))
    result_ids=tuple(e.id for e in results)
    entities=tuple(out for e in base.entities for out in (
        results if e.id==current.id else () if e.id in ids else (e,)))
    def bind(rows):
        if not ids_changed: return rows
        return tuple(replace(row,entity_ids=tuple(k for old in row.entity_ids
                         for k in (result_ids if old==current.id else () if old in ids else (old,))))
                     if current.id in row.entity_ids else row for row in rows)
    roles=tuple((k,r) for old,r in base.contour_roles
                for k in (result_ids if old==current.id else () if old in ids else (old,)))
    # Never relabel a fragment as an original ordinal, mutate an historical operation,
    # or erase recorded sources/groups because an object was split or consumed.
    staged=replace(base,entities=entities,sources=bind(base.sources),groups=bind(base.groups),contour_roles=roles)
    validate_project_metadata(staged)
    return Ticket(doc,base,doc.revision,epoch,ids,doc.project_path,doc.source_path,
                  uuid4().hex,monotonic()+300,staged,result_ids,json.dumps(spec,allow_nan=False))
