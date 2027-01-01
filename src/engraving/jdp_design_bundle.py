"""Complete supported JDP *design* import. The source of a reference path is never geometry."""
from copy import deepcopy
from dataclasses import dataclass, replace
from pathlib import Path
from time import monotonic
from uuid import uuid4

from .document import Drawing, WorkbenchError, validate_project_metadata
from .height_grid import MAX_HEIGHT_GRIDS, MAX_HEIGHT_SAMPLES
from . import jdp_relief_selection as files
from . import jdp_sections as frames
from .spatial_design import Origin


def build(source, *, review_curve_sections=False):
    raw = source.snapshot.data
    index = frames._sections(raw)
    known = {frames._COMPOSITE_KIND, frames._ROUND_KIND, frames._GROUP, frames._RELIEF, frames._PATH, frames._JOB}
    unknown = sorted({kind for kind, _ in index.extras if kind not in known})
    if unknown:
        raise WorkbenchError("UNSUPPORTED_JDP_RECORD", f"尾表含未识别的声明类型 {unknown[:8]}（共 {len(unknown)} 种）；并未验证为非设计记录。")
    if len(index.relief) > MAX_HEIGHT_GRIDS:
        raise WorkbenchError("HEIGHT_GRID_LIMIT", "全部设计网格超过工程上限；未取部分网格。")
    # Index once, then decode every planar object and all heights from these immutable bytes.
    from .jdp_section_review import SectionReview
    audit = SectionReview(frames._MAX_PLANAR_SEGMENTS - index.planar_segments) if review_curve_sections else None
    drawing, _ = frames._design_from_frames(raw,index,combined=True,section_review=audit)
    grids, origins = [], []
    remaining = MAX_HEIGHT_SAMPLES
    for name, _, _, rows in index.layers:
        for ordinal, record in enumerate(rows):
            if record.kind != frames._RELIEF:
                continue
            origin = f"jdp.{source.sha256}.{record.start:x}"
            try:
                grid = frames._grid_from_frame(raw,record,name=f"{name} · 浮雕 {len(grids)+1}",z_datum_mm=None,
                                               remaining_samples=remaining,origin=Origin("imported",import_id=origin))
            except WorkbenchError as error:
                raise frames._located(error,name,(ordinal,),record.start) from error
            grids.append(grid)
            remaining -= grid.count
            origins.append(dict(grid_id=grid.id,layer=name,index_path=[ordinal],offset=record.start,
                                end_exclusive=record.end,origin_id=origin,shape_yx=[grid.ny,grid.nx],
                                pitch_xy_mm=grid.pitch_xy_mm,origin_xy_mm=grid.origin_xy_mm,z_basis=grid.z_basis))
    # The old planar-only reader has its own, less specific source identity. New imports have
    # an explicit immutable file id in the native source list; never "upgrade" legacy records.
    sources = tuple(replace(s,id=f"jdp.{source.sha256}") for s in drawing.sources)
    drawing = replace(drawing,height_grids=tuple(grids),sources=sources)
    validate_project_metadata(drawing)
    return drawing, dict(scope="supported_521_design_layers_and_relief", source_sha256=source.sha256,
                         source_size=source.size,source_layer_count=len(index.layers),groups=len(drawing.groups),
                         planar_entities=len(drawing.entities),relief_grids=origins,
                         height_samples=MAX_HEIGHT_SAMPLES-remaining,excluded_stored_paths=len(index.paths),
                         excluded_auxiliary_job=index.auxiliary_job,tail_declarations=len(index.extras),
                         section_review=audit.report() if audit else None,
                         known_design_decoded=True,validates_entire_original=False,
                         validates_recorded_paths=False,creates_operations=False)


@dataclass(frozen=True,slots=True)
class Ticket:
    doc: object
    base: Drawing
    revision: int
    epoch: int
    key: str
    deadline: float
    root: Path
    path: str
    source_key: str
    candidate: Drawing
    report: dict

    def current(self,d):
        return (self.doc is d and self.base is d.drawing and self.revision==d.revision
                and self.epoch==d.selection_epoch and monotonic()<self.deadline)


class JdpDesignBundle:
    def _drop_jdp_bundle(self,key=None):
        t=self._jdp_bundle
        if t is not None and (key is None or key==t.key): self._jdp_bundle=None

    def preview_jdp_design_bundle(self,path,document_id,expected_revision,*,workspace,source_sha256=None,
                                  review_curve_sections=False):
        d=self._write_guard(document_id,expected_revision)
        if type(review_curve_sections) is not bool:
            raise WorkbenchError("INVALID_ARGUMENT", "分段复核须明确选择是或否。")
        base,epoch=d.drawing,d.selection_epoch
        if base!=Drawing():
            raise WorkbenchError("BLANK_PROJECT_REQUIRED","请先另存现有工作，另建空白工程；此入口不清空或合并当前内容。")
        if source_sha256 is not None:
            frames._validate_layer_selection("_",source_sha256)
        root=Path(workspace).resolve()
        source=files._file(root,path)
        if source_sha256 is not None and source.sha256!=source_sha256:
            raise WorkbenchError("JDP_SOURCE_CHANGED","文件不是所选目录对应的原件。")
        drawing,report=self._calculate(lambda:build(source,review_curve_sections=review_curve_sections))
        files._check_file(source,root)
        t=Ticket(d,base,expected_revision,epoch,uuid4().hex,monotonic()+300,
                 root,path,source.source_hash,drawing,report)
        if not t.current(self.document):raise WorkbenchError("STALE_PREVIEW","读取期间工程或选区已变。")
        self._jdp_bundle=t
        return self._review_jdp_bundle(t.key)

    def _review_jdp_bundle(self,key):
        t=self._jdp_bundle
        if type(key) is not str or t is None or key!=t.key or not t.current(self.document):
            raise WorkbenchError("STALE_PREVIEW","需要重新核对一份明确的设计导入候选。")
        return dict(deepcopy(t.report),jdp_bundle_preview_id=t.key,desktop_confirmation_required=True)

    def _commit_jdp_bundle(self,key):
        # Only desktop can consume. Select exactly the reviewed snapshot, not a reparse for edits.
        self._review_jdp_bundle(key)
        t=self._jdp_bundle
        try:
            fresh=files._file(t.root,t.path)
            if t.source_key!=fresh.source_hash:
                raise WorkbenchError("JDP_SOURCE_CHANGED","原件或文件身份已变；未修改工程，请重新预览。")
            files._check_file(fresh,t.root)
            self._review_jdp_bundle(key)
            self.document.edit(t.candidate)
        finally:
            self._drop_jdp_bundle(key)
        self._changed()
