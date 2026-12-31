"""A311 design proposals. Only a desktop event consumes a ticket or writes an OBJ."""
from dataclasses import dataclass, replace
from pathlib import Path
from time import monotonic
from uuid import uuid4

from .document import WorkbenchError, validate_project_metadata
from .geometry import number
from .scan_mesh import ScanRecord, inspect, obj_text, read_obj, _bounded
from .spatial_design import _id


@dataclass(frozen=True)
class ScanTicket:
    key: str
    doc: object
    revision: int
    epoch: int
    base: object
    deadline: float
    candidate: object
    record: ScanRecord
    report: dict

    def current(self,d):
        return (d is self.doc and d.revision==self.revision and d.selection_epoch==self.epoch
                and d.drawing is self.base and monotonic()<self.deadline)


def _mesh(drawing,key):
    _id(key)
    return _bounded(next((o for o in drawing.spatial_objects if o.id==key),None))


class ScanMeshCommands:
    def _drop_scan(self,key=None):
        if key is None or self._scan_ticket is not None and key==self._scan_ticket.key:
            self._scan_ticket=None

    def preview_scan_mesh(self,mode,*,document_id,expected_revision,source_id=None,obj_text=None,
                          unit=None,indices=None,cells=None,section_z_mm=None):
        d=self._write_guard(document_id,expected_revision)
        self._drop_scan()
        old,epoch=d.drawing,d.selection_epoch
        def prepare():
            source=_mesh(old,source_id) if source_id is not None else None
            r=ScanRecord(uuid4().hex,mode,obj_text,unit,source,() if indices is None else indices,() if cells is None else cells)
            candidate=replace(old,spatial_objects=(*old.spatial_objects,r.geometry),scan_history=(*old.scan_history,r))
            validate_project_metadata(candidate)
            z=None if section_z_mm is None else number(section_z_mm)
            before=inspect(source,z) if source else None
            after=inspect(r.geometry,z)
            a=after["algebraic_volume_mm3"];b=before["algebraic_volume_mm3"] if before else None
            delta=a-b if a is not None and b is not None else None
            if delta is not None:
                from math import isfinite
                if not isfinite(delta): delta=None
            return r,candidate,{"mode":mode,"before":before,"after":after,"source_unit":unit,
                                "algebraic_volume_delta_mm3":delta,"source_obj_sha256":
                                r.geometry.origin.import_id if mode=="import_obj" else None,
                                "indices":r.indices,"cells":r.cells,"design_only":True}
        r,candidate,report=self._calculate(prepare)
        t=ScanTicket(uuid4().hex,d,expected_revision,epoch,old,monotonic()+300,candidate,r,report)
        if not t.current(self.document): raise WorkbenchError("STALE_PREVIEW","工程或选择已改变。")
        self._scan_ticket=t
        return self._review_scan(t.key)

    def _review_scan(self,key=None):
        t=self._scan_ticket
        if t is None or not t.current(self.document) or key is not None and key!=t.key:
            raise WorkbenchError("STALE_PREVIEW","请重新预览扫描网格。")
        return {**t.report,"scan_preview_id":t.key,"result_id":t.record.result_id,
                "document_id":t.doc.id,"revision":t.revision,"desktop_confirmation_required":True}

    def _commit_scan(self,key):
        if type(key) is not str or not key: raise WorkbenchError("STALE_PREVIEW","尚未复核网格候选。")
        self._review_scan(key)
        self.document.edit(self._scan_ticket.candidate)
        self._drop_scan(key);self._changed()

    def inspect_scan_mesh(self,object_id,document_id,*,section_z_mm=None):
        d=self._check(document_id).drawing
        def read():
            obj=_mesh(d,object_id)
            z=None if section_z_mm is None else number(section_z_mm)
            r=next((r for r in d.scan_history if r.result_id==obj.id),None)
            s=r.source if r else None
            live=next((o for o in d.spatial_objects if s and o.id==s.id),None)
            return {"after":inspect(obj,z),"before":inspect(s,z) if s else None,
                    "source_state":("missing" if live is None else "unchanged" if live==s else "changed") if s else None,
                    "mode":r.mode if r else None,"source_unit":r.unit if r else None,"cells":r.cells if r else (),"indices":r.indices if r else (),
                    "source_obj_sha256":obj.origin.import_id if r and r.mode=="import_obj" else None}
        return self._calculate(read)

    def _export_scan_obj(self,object_id,path,document_id,expected_revision):
        from .storage import _atomic_write
        d=self._write_guard(document_id,expected_revision)
        path=Path(path)
        if path.suffix.lower()!=".obj": raise WorkbenchError("INVALID_FILE","请选择新的 .obj 文件名。")
        snapshot=d.drawing
        obj=self._calculate(lambda:_mesh(snapshot,object_id))
        data=self._calculate(lambda:obj_text(obj))

        def verify(temporary):
            # Ensure complete serialization before _atomic_write attempts to
            # publish. No existing entry is replaced, including a late arrival.
            copy=read_obj(temporary.read_text("utf-8"),"mm","scan_export")
            if (copy.vertices,copy.faces)!=(obj.vertices,obj.faces):
                raise WorkbenchError("EXPORT_MISMATCH","OBJ 尺寸、顶点或绕序未能准确读回。")
            if self._write_guard(document_id,expected_revision) is not d or d.drawing is not snapshot:
                raise WorkbenchError("STALE_PREVIEW","导出期间工程已变化，未写入目标。")

        return _atomic_write(path,lambda stream:stream.write(data),overwrite=False,verify=verify)
