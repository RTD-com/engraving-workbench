"""One guarded A308 proposal for either caller. No remote confirm API."""
from dataclasses import dataclass, replace
from time import monotonic
from uuid import uuid4
from .basic_surface import SurfaceRecipe, MAX_EDGES, evaluate
from .free_surface import FreeSurface, REQUIRED as FREE, OFFSET
from .surface_repair import REQUIRED as REPAIR, SurfaceRepair
from .document import WorkbenchError, validate_project_metadata
from .spatial_design import _id

def summary(r):
    o=r.geometry
    return {"recipe":r.wire(),"object_kind":o.kind,"vertex_count":len(o.vertices),
            "face_count":len(o.faces),"bounds_mm":[[f(p[i] for p in o.vertices) for i in range(3)]
                                                 for f in (min,max)],
            "representation":"ordered_planar_face_collection" if r.mode=="combine_faces" else
                             "clipped_planar_domain" if r.mode=="clip_plane" else
                             "analytic_quarter_cylinder_with_display_mesh" if r.mode=="round_corner" else
                             "cubic_G1_strip_with_display_mesh" if r.mode=="stitch_edges" else
                             "analytic_revolution_with_display_mesh" if r.mode=="revolve" else
                             "interpolatory_skin_with_display_mesh" if r.mode=="skin" else
                             "analytic_open_cylinder_with_display_mesh" if r.mode=="pipe" else
                             "planar_domain" if r.mode=="boundary" else "bilinear_patch",
            "bounds_basis":"display_vertices" if r.mode in ("skin","pipe","revolve","round_corner","stitch_edges") else "patch_vertices",
            "design_only":True} | ({"source_faces_trimmed":False,
            "edges_zero_based":r.edges,
            "continuity":"G1_design_rims" if r.mode in ("round_corner","stitch_edges") else "not_claimed",
            "components":list(r.source_ids) if r.mode=="combine_faces" else None} if type(r) is SurfaceRepair else {})

@dataclass(frozen=True)
class SurfaceTicket:
    key: str
    doc: object
    drawing: object
    revision: int
    epoch: int
    deadline: float
    candidate: object
    link: SurfaceRecipe | FreeSurface | SurfaceRepair

    def current(self,doc):
        return (doc is self.doc and doc.drawing is self.drawing and doc.revision==self.revision
                and doc.selection_epoch==self.epoch and monotonic()<self.deadline)

class BasicSurfaceCommands:
    def _drop_surface(self,key=None):
        t=self._surface_ticket
        if key is None or t is not None and t.key==key:
            self._surface_ticket=None

    def preview_basic_surface(self,mode,source_ids,*,document_id,expected_revision,vector=None,
                              distance_mm=None,origin_mm=None,start_deg=None,end_deg=None,segments=None,
                              reverse_ids=None,offsets_mm=None,edges=None):
        doc=self._write_guard(document_id,expected_revision)
        self._drop_surface()
        drawing,epoch=doc.drawing,doc.selection_epoch
        def prepare():
            if not isinstance(source_ids,(list,tuple)) or not 1<=len(source_ids)<=MAX_EDGES:
                raise ValueError("请选择有序的空间直线来源。")
            if type(mode) is not str: raise ValueError("构造方式必须明确。")
            kind="bilinear_patch" if mode in OFFSET or mode in REPAIR else "line"
            if mode not in REPAIR and edges is not None: raise ValueError("边号仅用于面修补。")
            by={o.id:o for o in drawing.spatial_objects}
            sources=[]
            for key in source_ids:
                o=by.get(_id(key))
                if o is None or o.kind!=kind: raise ValueError("来源须为本工程所选方式需要的有向直线或四角面片。")
                sources.append(o.vertices)
            if mode in REPAIR:
                if any(v is not None for v in (reverse_ids,offsets_mm,start_deg,end_deg)):
                    raise ValueError("面修补不接受来源翻转、角域或四角偏移。")
                try:
                    link=SurfaceRepair(uuid4().hex,mode,source_ids,sources,edges,distance_mm,origin_mm,vector,segments)
                except ValueError as exc:
                    raise ValueError(f"来源 {', '.join(source_ids)}（边号 {edges}）：{exc}") from exc
            elif mode in FREE:
                if any(v is not None for v in (origin_mm,start_deg,end_deg)):
                    raise ValueError("自由曲面不接受轴原点或旋转角。")
                link=FreeSurface(uuid4().hex,mode,source_ids,sources,() if reverse_ids is None else reverse_ids,
                                 vector,distance_mm,segments,offsets_mm)
            else:
                if reverse_ids is not None or offsets_mm is not None:
                    raise ValueError("基础曲面不接受自由曲面专用参数。")
                link=SurfaceRecipe(uuid4().hex,mode,source_ids,sources,vector,distance_mm,origin_mm,start_deg,end_deg,segments)
            next_drawing=replace(drawing,spatial_objects=(*drawing.spatial_objects,link.geometry),
                                 surface_recipes=(*drawing.surface_recipes,link))
            validate_project_metadata(next_drawing)
            return next_drawing,link
        candidate,link=self._calculate(prepare)
        t=SurfaceTicket(uuid4().hex,doc,drawing,expected_revision,epoch,monotonic()+300,candidate,link)
        if not t.current(self.document): raise WorkbenchError("STALE_PREVIEW","构面来源已变化。")
        self._surface_ticket=t
        return self._review_surface(t.key)

    def _review_surface(self,key=None):
        t=self._surface_ticket
        if not t or not t.current(self.document) or key is not None and key!=t.key:
            raise WorkbenchError("STALE_PREVIEW","请重新预览基础曲面。")
        return summary(t.link)|{"surface_preview_id":t.key,"document_id":t.doc.id,"revision":t.revision,
                                "desktop_confirmation_required":True}

    def _commit_surface(self,key):
        if type(key) is not str or not key: raise WorkbenchError("STALE_PREVIEW","请先复核候选。")
        self._review_surface(key)
        t=self._surface_ticket
        self.document.edit(t.candidate)
        self._drop_surface(key)
        self._changed()
        return {"result_id":t.link.result_id}

    def inspect_basic_surface(self,result_id,document_id,*,u=None,v=None):
        doc=self._check(document_id)
        for r in doc.drawing.surface_recipes:
            if r.result_id==result_id:
                report=summary(r)|{"direct_dependencies":r.dependencies(doc.drawing.spatial_objects)}
                if u is not None or v is not None:
                    report["design_xyz_mm"]=self._calculate(lambda:evaluate(r,u,v))
                return report
        raise WorkbenchError("INVALID_ARGUMENT","未找到基础曲面的创建记录。")
