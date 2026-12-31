"""A316. One shared transient 3-D selection. No model calls or remote confirmation."""
from dataclasses import dataclass, replace
from time import monotonic
from uuid import uuid4

from .document import WorkbenchError, validate_project_metadata
from .sculpt_brush import _bounds, _pair, _value
from .sculpt_effects import effect, section
from .sculpt_layer_commands import LayerTicket, _grid, _record, _summary
from .sculpt_layers import F, LAYERS, update


@dataclass(frozen=True, slots=True)
class Scope:
    doc: object
    base: object
    revision: int
    epoch: int
    key: str
    model: str
    layer: str
    box: tuple
    start: tuple
    end: tuple
    count: int

    def current(self, d):
        return (self.doc is d and self.base is d.drawing and self.revision == d.revision
                and self.epoch == d.selection_epoch)

    def report(self):
        return dict(scope_id=self.key, grid_id=self.model, layer=self.layer, box_xy_mm=self.box,
                    start_xy_mm=self.start, end_xy_mm=self.end, samples=self.count)


class SculptHandoff:
    """Ephemeral operators share a compare-and-swap cursor, not another document selection."""
    def _clear_sculpt_scope(self, key):
        s = self._sculpt_scope
        if s is None or s.key != key:
            return
        self._sculpt_scope = None
        self._sculpt_generation += 1
        t = self._sculpt_ticket
        if t is not None and t.report.get("scope_id") == key:
            self._drop_sculpt(t.key)

    def _live_sculpt_scope(self, doc):
        s = self._sculpt_scope
        if s is not None and not s.current(doc):
            self._clear_sculpt_scope(s.key)
        return self._sculpt_scope

    def inspect_sculpt_handoff(self, document_id):
        d = self._check(document_id)
        s = self._live_sculpt_scope(d)
        by_id = {g.id: g for g in d.drawing.height_grids}
        return dict(document_id=d.id, revision=d.revision, selection_epoch=d.selection_epoch,
                    scope_generation=self._sculpt_generation, scope=s.report() if s else None,
                    models=[dict(grid_id=r.grid_id, name=by_id[r.grid_id].name, source_id=r.source_id,
                                 shape_yx=[r.ny,r.nx], origin_xy_mm=by_id[r.grid_id].origin_xy_mm,
                                 last_xy_mm=by_id[r.grid_id].last_xy_mm) for r in d.drawing.sculpt_layers],
                    supported_layers=list(LAYERS), writable_layers=["flow","composite"], design_only=True)

    def select_sculpt_handoff(self, document_id, expected_revision, selection_epoch, scope_generation,
                              grid_id, layer, box_xy_mm, start_xy_mm, end_xy_mm, samples):
        d = self._write_guard(document_id,expected_revision)
        old = self._live_sculpt_scope(d)
        if (type(selection_epoch) is not int or selection_epoch != d.selection_epoch or
                type(scope_generation) is not int or scope_generation != self._sculpt_generation):
            raise WorkbenchError("STALE_SELECTION","选择已变化，请重新读取当前模型、层与范围。")
        def build():
            g = _grid(d.drawing,grid_id)
            r = _record(d.drawing,grid_id)
            if not isinstance(box_xy_mm,(tuple,list)) or len(box_xy_mm)!=4:
                raise ValueError("须明确输入工作框 xmin,ymin,xmax,ymax，单位 mm。")
            box = tuple(_value(v) for v in box_xy_mm)
            ox,oy=g.origin_xy_mm; ex,ey=_bounds(g)
            if not (ox<=box[0]<=box[2]<=ex and oy<=box[1]<=box[3]<=ey):
                raise ValueError("工作框必须在模型样点域内，且下界不大于上界。")
            if type(samples) is not int or not 2<=samples<=64:
                raise ValueError("交接截面要求 2–64 点。")
            a,b=_pair(start_xy_mm),_pair(end_xy_mm)
            if layer not in LAYERS:raise ValueError("明确选择固化、流动或复合层，不能采用颜色或二维填充。")
            q = section(g,r,a,b,layer,samples)
            return Scope(d,d.drawing,d.revision,d.selection_epoch,uuid4().hex,grid_id,layer,box,a,b,samples),q
        s,baseline = self._calculate(build)
        if not s.current(self.document) or scope_generation!=self._sculpt_generation:
            raise WorkbenchError("STALE_SELECTION","读取期间目标已变。")
        if old is not None:self._clear_sculpt_scope(old.key)
        self._sculpt_scope=s
        self._sculpt_generation+=1
        return dict(opened_sculpt_scope_id=s.key,scope_generation=self._sculpt_generation,
                    scope=s.report(),section_before=baseline,design_only=True)

    def preview_sculpt_handoff(self, document_id, expected_revision, scope_id, cell=None, target_height_mm=None,
                              *, operation="set_sample", strength=None):
        d=self._write_guard(document_id,expected_revision)
        s=self._live_sculpt_scope(d)
        if s is None or s.key!=scope_id:raise WorkbenchError("STALE_SELECTION","已换模型、层或范围，请重新交接。")
        if s.layer=="solid":raise WorkbenchError("READ_ONLY","固化层只能检查；明确选择流动或复合层再修改。")
        old=d.drawing
        def build():
            g=_grid(old,s.model);r=_record(old,s.model)
            if operation=="set_sample":
                if strength is not None:raise ValueError("指定单点高度不接受磨光强度。")
                if (not isinstance(cell,(list,tuple)) or len(cell)!=2 or any(type(i) is not int for i in cell)
                        or not (0<=cell[0]<g.ny and 0<=cell[1]<g.nx)):
                    raise ValueError("输入域内样点 [行,列]，从 0 开始。")
                row,col=cell;i=row*g.nx+col
                x,y=(o+k*p for o,k,p in zip(g.origin_xy_mm,(col,row),g.pitch_xy_mm))
                if not (s.box[0]<=x<=s.box[2] and s.box[1]<=y<=s.box[3]):
                    raise ValueError("样点不属于这次交接的工作框。")
                target=_value(target_height_mm)
                nxt,gg,n=update(g,r,"set_sample",cell=cell,height_mm=target,target=s.layer)
                base_z=F.unpack_from(r.bytes_for(s.layer),4*i)[0]
                end_z=F.unpack_from(nxt.bytes_for(s.layer),4*i)[0]
                if end_z!=target or n!=1:raise ValueError("未得到指定层的实际目标高度。")
                params=dict(cell_rc=(row,col),cell_xy_mm=(x,y),old_height_mm=base_z,target_height_mm=end_z)
            elif operation=="polish":
                if cell is not None or target_height_mm is not None:
                    raise ValueError("局部磨光不接收单点或指定高度。")
                # Existing A315 evaluates frozen composite donors, writing only flow.
                # Explicitly require composite as the observed surface: polishing
                # a flow image in isolation is a different operation.
                if s.layer!="composite":raise ValueError("局部磨光须选复合层；固化高度不动。")
                box=s.box
                if r.policy.box is not None:
                    x0,y0,x1,y1=r.policy.box
                    box=(max(x0,box[0]),max(y0,box[1]),min(x1,box[2]),min(y1,box[3]))
                local=replace(r,policy=replace(r.policy,box=box))
                tmp,gg,stats=effect(g,local,"polish",strength=strength)
                nxt=replace(tmp,policy=r.policy);n=stats["changed_points"]
                params=dict(strength=stats["parameters"]["strength"],changed_cells_xy=stats["changed_cells_xy"],
                            max_height_change_mm=stats["max_height_change_mm"])
            else:raise ValueError("模型交接仅支持单点赋高和复合层局部磨光。")
            after=replace(old,height_grids=tuple(gg if v is g else v for v in old.height_grids),
                          sculpt_layers=tuple(nxt if v is r else v for v in old.sculpt_layers))
            validate_project_metadata(after)
            a=section(g,r,s.start,s.end,s.layer,s.count)
            b=section(gg,nxt,s.start,s.end,s.layer,s.count)
            rows=[dict(x_mm=u["x_mm"],y_mm=u["y_mm"],distance_mm=u["distance_from_clipped_start_mm"],
                       before_mm=u["height_mm"],after_mm=v["height_mm"],delta_mm=v["height_mm"]-u["height_mm"])
                  for u,v in zip(a["samples"],b["samples"],strict=True)]
            return after,dict(mode="handoff",result_id=s.model,scope_id=s.key,scope=s.report(),
                              before=_summary(g,r),after=_summary(gg,nxt),changed_points=n,
                              operation=operation,**params,
                              section_clipped=b["clipped"],section_report=rows,
                              sampled_delta_max_mm=max(abs(p["delta_mm"]) for p in rows),
                              design_only=True)
        cand,report=self._calculate(build)
        if self._sculpt_scope is not s or not s.current(self.document):
            raise WorkbenchError("STALE_SELECTION","计算期间目标已变。")
        t=LayerTicket(uuid4().hex,d,s.revision,s.epoch,old,monotonic()+300,cand,report)
        self._sculpt_ticket=t
        return self._review_sculpt(t.key)
