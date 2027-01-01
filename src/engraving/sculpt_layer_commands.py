"""A312 manual/AI shared layer preview. Only desktop review can apply the edit."""
from dataclasses import dataclass, replace
from time import monotonic
from uuid import uuid4

from .document import WorkbenchError, validate_project_metadata
from .geometry import bounds_of
from .sculpt_layers import F, LAYERS, MAX_MODELS, Policy, check_budget, initialize, source_fingerprint, update
from .spatial_design import _id


@dataclass(frozen=True, slots=True)
class LayerTicket:
    key: str
    doc: object
    revision: int
    epoch: int
    base: object
    deadline: float
    candidate: object
    report: dict

    def current(self,d):
        return (self.doc is d and self.revision==d.revision and self.epoch==d.selection_epoch
                and self.base is d.drawing and monotonic()<self.deadline)


def _grid(d,k):
    _id(k)
    for g in d.height_grids:
        if g.id==k:return g
    raise ValueError("未找到选定的高度网格。")


def _record(d,k):
    for r in d.sculpt_layers:
        if r.grid_id==k:return r
    raise ValueError("选中的对象不是已创建的雕塑分层模型。")


def _summary(g,r):
    return {"grid_id":g.id,"source_id":r.source_id,"shape":[g.ny,g.nx],
            "origin_xy_mm":g.origin_xy_mm,"pitch_xy_mm":g.pitch_xy_mm,
            "z_basis":g.z_basis,"z_datum_mm":g.z_datum_mm,"policy":r.policy.wire(),
            "allowed_points":g.count if r.policy.box is None and r.policy.color_mode == 'off' else sum(r.policy.allows(g,r.labels,i) for i in range(g.count)),
            "total_points":g.count,"composite_range_mm":g.z_range_mm}


class SculptLayerCommands:
    def _drop_sculpt(self,key=None):
        if key is None or self._sculpt_ticket and self._sculpt_ticket.key==key:self._sculpt_ticket=None

    def preview_sculpt_layers(self,mode,grid_id,document_id,expected_revision,*,box=None,range_entity_id=None,
                              color_mode=None,color=None,height_mode=None,swatch=None,cell=None,height_mm=None,target=None):
        return self._layer_preview(mode, grid_id, document_id, expected_revision, box=box,
                                   range_entity_id=range_entity_id, color_mode=color_mode, color=color,
                                   height_mode=height_mode, swatch=swatch, cell=cell, height_mm=height_mm, target=target)

    def _layer_preview(self, mode, grid_id, document_id, expected_revision, *, progress=None,
                       box=None, range_entity_id=None, color_mode=None, color=None,
                       height_mode=None, swatch=None, cell=None, height_mm=None, target=None):
        d=self._write_guard(document_id,expected_revision)
        self._drop_sculpt()
        old,epoch=d.drawing,d.selection_epoch
        def make():
            g=_grid(old,grid_id)
            settings=(box,range_entity_id,color_mode,color,height_mode)
            extras=(swatch,cell,height_mm,target)
            if mode=="initialize":
                if any(v is not None for v in settings+extras):raise ValueError("创建分层不接受限制或高度参数。")
                if any(r.grid_id==grid_id for r in old.sculpt_layers):raise ValueError("这是已有的雕塑模型，请选择源网格。")
                if len(old.sculpt_layers) >= MAX_MODELS:
                    raise ValueError("雕塑副本数量已达上限。")
                check_budget([(r.nx,r.ny) for r in old.sculpt_layers] + [(g.nx,g.ny)])
                r,next_g=initialize(g,uuid4().hex,progress);before=None;n=0
                result=replace(old,height_grids=(*old.height_grids,next_g),sculpt_layers=(*old.sculpt_layers,r))
            else:
                prev=_record(old,grid_id);before=_summary(g,prev)
                p=None
                if mode=="configure":
                    if range_entity_id is not None and box is not None:raise ValueError("请只指定实体框或 XY 框之一。")
                    bounds=box
                    if range_entity_id is not None:
                        _id(range_entity_id)
                        e=next((e for e in old.entities if e.id==range_entity_id),None)
                        if not e:raise ValueError("找不到所选二维对象。")
                        b=bounds_of(e.geometry)
                        bounds=(b.min_x,b.min_y,b.max_x,b.max_y)
                    if color_mode is None or height_mode is None:raise ValueError("须明确颜色和高度模式。")
                    p=Policy(bounds,color_mode,color,height_mode)
                elif any(v is not None for v in settings):
                    raise ValueError("请先单独预览与确认保护设置。")
                r,next_g,n=update(g,prev,mode,policy=p,swatch=swatch,cell=cell,height_mm=height_mm,target=target)
                result=replace(old,height_grids=tuple(next_g if x.id==grid_id else x for x in old.height_grids),
                               sculpt_layers=tuple(r if x.grid_id==grid_id else x for x in old.sculpt_layers))
            validate_project_metadata(result)
            report={"mode":mode,"result_id":next_g.id,"before":before,"after":_summary(next_g,r),
                    "changed_points":n,"cell":cell,"target_layer":target,"requested_height_mm":height_mm,
                    "range_entity_id":range_entity_id,"assigned_swatch":swatch,"design_only":True}
            return result,report
        candidate,report=self._calculate(make)
        if progress:
            count = report["after"]["total_points"]
            progress(count, count)
            if self._sculpt_ticket is not None:
                raise WorkbenchError("STALE_PREVIEW", "期间已有新候选，未替换。")
        t=LayerTicket(uuid4().hex,d,expected_revision,epoch,old,monotonic()+300,candidate,report)
        if not t.current(self.document):raise WorkbenchError("STALE_PREVIEW","工程或选区已变化。")
        self._sculpt_ticket=t
        return self._review_sculpt(t.key)

    def preview_sculpt_brush(self,mode,grid_id,path_xy_mm,radius_mm,strength,document_id,expected_revision,*,height_mm=None):
        from .sculpt_brush import stroke
        d=self._write_guard(document_id,expected_revision)
        self._drop_sculpt()
        old,epoch=d.drawing,d.selection_epoch
        def make():
            g=_grid(old,grid_id);prev=_record(old,grid_id)
            r,out,stats=stroke(g,prev,mode,path_xy_mm,radius_mm,strength,height_mm)
            result=replace(old,height_grids=tuple(out if x.id==grid_id else x for x in old.height_grids),
                           sculpt_layers=tuple(r if x.grid_id==grid_id else x for x in old.sculpt_layers))
            validate_project_metadata(result)
            return result,dict(mode="brush",brush_mode=mode,result_id=grid_id,before=_summary(g,prev),
                               after=_summary(out,r),design_only=True,**stats)
        candidate,report=self._calculate(make)
        t=LayerTicket(uuid4().hex,d,expected_revision,epoch,old,monotonic()+300,candidate,report)
        if not t.current(self.document):raise WorkbenchError("STALE_PREVIEW","工程或选区已变化。")
        # Share the *same* single-owner keyed ticket and IPC short-write/close
        # cleanup as layer edits; no new externally invocable confirmation.
        self._sculpt_ticket=t
        return self._review_sculpt(t.key)

    def preview_sculpt_deform(self,mode,grid_id,document_id,expected_revision,*,source_id=None,
                              center_xy_mm=None,target_xy_mm=None,radius_mm=None,angle_deg=None,
                              vector_xyz_mm=None,height_mm=None,merge=None):
        from .sculpt_deform import deform
        d=self._write_guard(document_id,expected_revision);self._drop_sculpt()
        old,epoch=d.drawing,d.selection_epoch
        def make():
            g=_grid(old,grid_id);prev=_record(old,grid_id)
            r,out,stats=deform(old,g,prev,mode,source_id=source_id,center_xy_mm=center_xy_mm,
                               target_xy_mm=target_xy_mm,radius_mm=radius_mm,angle_deg=angle_deg,
                               vector_xyz_mm=vector_xyz_mm,height_mm=height_mm,merge=merge)
            candidate=replace(old,height_grids=tuple(out if x.id==grid_id else x for x in old.height_grids),
                              sculpt_layers=tuple(r if x.grid_id==grid_id else x for x in old.sculpt_layers))
            validate_project_metadata(candidate)
            return candidate,dict(mode="deform",deform_mode=mode,result_id=grid_id,before=_summary(g,prev),
                                  after=_summary(out,r),design_only=True,**stats)
        candidate,report=self._calculate(make)
        t=LayerTicket(uuid4().hex,d,expected_revision,epoch,old,monotonic()+300,candidate,report)
        if not t.current(self.document):raise WorkbenchError("STALE_PREVIEW","工程或选区已变化。")
        self._sculpt_ticket=t
        return self._review_sculpt(t.key)

    def preview_sculpt_effect(self, mode, grid_id, document_id, expected_revision, *,
                              cell=None, swatch=None, side=None, strength=None):
        from .sculpt_effects import effect
        d = self._write_guard(document_id,expected_revision)
        self._drop_sculpt()
        old, epoch = d.drawing, d.selection_epoch
        def make():
            grid = _grid(old,grid_id); previous = _record(old,grid_id)
            model, out, stats = effect(grid, previous, mode, cell=cell, swatch=swatch,
                                       side=side, strength=strength)
            candidate = replace(old, height_grids=tuple(out if g is grid else g for g in old.height_grids),
                                sculpt_layers=tuple(model if r is previous else r for r in old.sculpt_layers))
            validate_project_metadata(candidate)
            return candidate, dict(mode="effect", effect_mode=mode, result_id=grid_id,
                                   before=_summary(grid,previous), after=_summary(out,model),
                                   design_only=True, **stats)
        candidate, report = self._calculate(make)
        t = LayerTicket(uuid4().hex,d,expected_revision,epoch,old,monotonic()+300,candidate,report)
        if not t.current(self.document):raise WorkbenchError("STALE_PREVIEW","工程或选区已变化。")
        self._sculpt_ticket = t
        return self._review_sculpt(t.key)

    def inspect_sculpt_section(self, document_id, grid_id, start_xy_mm, end_xy_mm, layer, samples):
        from .sculpt_effects import section
        d = self._check(document_id).drawing
        return self._calculate(lambda: section(_grid(d,grid_id), _record(d,grid_id),
                                               start_xy_mm,end_xy_mm,layer,samples))

    def inspect_sculpt_properties(self, document_id, grid_id):
        from .sculpt_effects import properties
        d = self._check(document_id).drawing
        return self._calculate(lambda: properties(_grid(d,grid_id),_record(d,grid_id)))

    def _review_sculpt(self,key=None):
        from copy import deepcopy
        t=self._sculpt_ticket
        if t is None or not t.current(self.document) or (key is not None and t.key!=key):
            raise WorkbenchError("STALE_PREVIEW","请重做雕塑分层预览。")
        return dict(deepcopy(t.report),sculpt_preview_id=t.key,document_id=t.doc.id,revision=t.revision,
                    desktop_confirmation_required=True)

    def _commit_sculpt(self,key):
        if not isinstance(key,str) or not key:raise WorkbenchError("STALE_PREVIEW","请先复核有身份的分层候选。")
        self._review_sculpt(key)
        self.document.edit(self._sculpt_ticket.candidate);self._drop_sculpt(key);self._changed()

    def inspect_sculpt_layers(self,document_id,grid_id=None,*,layer="composite",offset=0,limit=64):
        d=self._check(document_id).drawing
        def read():
            if layer not in LAYERS or type(offset) is not int or offset<0 or type(limit) is not int or not 1<=limit<=256:
                raise ValueError("层或分页参数无效。")
            if grid_id is None:return {"models":[{"grid_id":r.grid_id,"source_id":r.source_id} for r in d.sculpt_layers]}
            g=_grid(d,grid_id);r=_record(d,grid_id);buf=r.bytes_for(layer)
            if offset>g.count:raise ValueError("起始索引在网格之外。")
            src=next((g for g in d.height_grids if g.id==r.source_id),None)
            stop=min(g.count,offset+limit)
            return {**_summary(g,r),"source_state":("missing" if src is None else
                     "unchanged" if source_fingerprint(src)==r.source_hash else "changed"),
                    "layer":layer,"samples":[{"row":i//g.nx,"column":i%g.nx,"height_mm":F.unpack_from(buf,4*i)[0],
                        "editable_area":r.policy.allows(g,r.labels,i),
                        "swatch":list(r.labels[4*i+1:4*i+4]) if r.labels[4*i] else None} for i in range(offset,stop)],
                    "next_offset":stop if stop<g.count else None}
        return self._calculate(read)
