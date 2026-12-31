"""Design-only candidate for joint manual/AI review; desktop alone commits."""
from dataclasses import dataclass, replace
from time import monotonic
from uuid import uuid4
from .document import WorkbenchError, validate_project_metadata
from .spatial_curve import CurveLink, corners
from .spatial_design import _id


@dataclass(frozen=True)
class CurveTicket:
    key: str
    doc: object
    drawing: object
    revision: int
    epoch: int
    deadline: float
    candidate: object
    link: CurveLink

    def current(self,doc):
        return (doc is self.doc and doc.drawing is self.drawing and doc.revision==self.revision
                and doc.selection_epoch==self.epoch and monotonic()<self.deadline)

    def report(self):
        return {"spatial_curve_preview_id":self.key,"document_id":self.doc.id,"revision":self.revision,
                "recipe":self.link.wire(),"start_mm":self.link.vertices[0],"end_mm":self.link.vertices[1],
                "desktop_confirmation_required":True,"design_only":True}


class SpatialCurveCommands:
    def _drop_spatial_curve(self,key=None):
        t=self._spatial_curve_ticket
        if key is None or t is not None and t.key==key:
            self._spatial_curve_ticket=None

    def preview_spatial_curve(self,mode,surface_id,vector,*,document_id,expected_revision,
                              line_id=None,section_origin_mm=None,face_index=None):
        doc=self._write_guard(document_id,expected_revision)
        self._drop_spatial_curve()
        drawing,epoch=doc.drawing,doc.selection_epoch

        def prepare():
            objects={o.id:o for o in drawing.spatial_objects}
            surf=objects.get(_id(surface_id))
            if surf is None:
                raise ValueError("找不到指定母面。")
            source=None
            if line_id is not None:
                source=objects.get(_id(line_id))
                if source is None or source.kind!="line":
                    raise ValueError("源线必须是工程内已存在的有向空间直线。")
            link=CurveLink(uuid4().hex,mode,surface_id,face_index,corners(surf,face_index),vector,
                           line_id,source.vertices if source else None,section_origin_mm)
            frozen=replace(drawing,spatial_objects=(*drawing.spatial_objects,link.result()),
                           spatial_curve_links=(*drawing.spatial_curve_links,link))
            validate_project_metadata(frozen)
            return frozen,link

        frozen,link=self._calculate(prepare)
        t=CurveTicket(uuid4().hex,doc,drawing,expected_revision,epoch,monotonic()+300,frozen,link)
        if not t.current(self.document):
            raise WorkbenchError("STALE_PREVIEW","空间来源在预览期间已变化。")
        self._spatial_curve_ticket=t
        return t.report()

    def inspect_spatial_curve(self,result_id,document_id):
        doc=self._check(document_id)
        for link in doc.drawing.spatial_curve_links:
            if link.result_id==result_id:
                return {"recipe":link.wire(),"start_mm":link.vertices[0],"end_mm":link.vertices[1],
                        "direct_dependencies":link.dependencies(doc.drawing.spatial_objects),"design_only":True}
        raise WorkbenchError("INVALID_ARGUMENT","未找到所选派生曲线的来源记录。")

    def _review_spatial_curve(self,key=None):
        t=self._spatial_curve_ticket
        if not t or not t.current(self.document) or (key is not None and key!=t.key):
            raise WorkbenchError("STALE_PREVIEW","请重新预览当前设计来源。")
        return t.report()

    def _commit_spatial_curve(self,key):
        if type(key) is not str or not key:
            raise WorkbenchError("STALE_PREVIEW","请先核对候选。")
        self._review_spatial_curve(key)
        t=self._spatial_curve_ticket
        self.document.edit(t.candidate)
        self._drop_spatial_curve(key)
        self._changed()
        return {"result_id":t.link.result_id}
