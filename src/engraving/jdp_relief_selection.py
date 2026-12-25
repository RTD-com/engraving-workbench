"""Explicit source review and one-time append of one unchanged native JDP relief grid."""

from dataclasses import dataclass, replace
from hashlib import sha256
import json
from math import isfinite
from pathlib import Path
import re
from time import monotonic
from uuid import uuid4

from . import cam, jdp_rounded_evidence, jdp_sections
from .document import Document, Drawing, WorkbenchError
from .height_grid import HEIGHT_GRID_NAME_LIMIT, MAX_HEIGHT_GRIDS, MAX_HEIGHT_SAMPLES, SOURCE_Z, HeightGrid, _axis_end

CATALOG_SCOPE = "jdp_relief_source_catalog"
IMPORT_SCOPE = "jdp_relief_source_bound_height_grid_import"
MAX_RELIEFS = 128
MAX_SOURCE_SAMPLES = 2 * MAX_HEIGHT_SAMPLES
MAX_PREVIEW_SAMPLES = 16
PREVIEW_SECONDS = 300


def _id(value, count=64):
    return type(value) is str and re.fullmatch(f"[0-9a-f]{{{count}}}", value) is not None


@dataclass(frozen=True, slots=True)
class FileSource:
    size: int
    sha256: str
    source_hash: str
    snapshot: jdp_rounded_evidence._Snapshot


def _file(workspace, relative):
    root = Path(workspace).resolve()
    path = jdp_rounded_evidence._workspace_path(root, relative, ".jdp")
    try:
        snapshot = jdp_rounded_evidence._snapshot(root, path, jdp_sections._MAX_FILE_BYTES, require_literal=True)
    except WorkbenchError as issue:
        if issue.code == "REFERENCE_FILE_CHANGED":
            raise WorkbenchError("JDP_RELIEF_SOURCE_CHANGED", "核对期间同名 JDP 来源或文件身份已改变。") from issue
        raise
    content = sha256(snapshot.data).hexdigest()
    source_hash = cam.canonical_digest({
        "scope": CATALOG_SCOPE, "workspace": str(root), "path": relative, "sha256": content,
        "path_state": snapshot.path_stamp, "handle_state": snapshot.handle_stamp,
    })
    return FileSource(len(snapshot.data), content, source_hash, snapshot)


def _check_file(source, workspace):
    try:
        source.snapshot.check_current(Path(workspace).resolve())
    except WorkbenchError as issue:
        raise WorkbenchError("JDP_RELIEF_SOURCE_CHANGED", "核对期间同名 JDP 来源或文件身份已改变。") from issue


@dataclass(frozen=True, slots=True)
class _GridRecord:
    metadata: str
    record: jdp_sections._Record
    z_start: int
    color_start: int

    def report(self):
        return json.loads(self.metadata)


def _records(source):
    raw = source.snapshot.data
    sections = jdp_sections._sections(raw)
    if len(sections.relief) > MAX_RELIEFS:
        raise WorkbenchError("JDP_RELIEF_SELECTION_LIMIT", "本入口最多核对 128 个原生浮雕记录，未返回部分目录。")
    layers = {row.start: name for name, _, _, rows in sections.layers
              for row in rows if row.kind == jdp_sections._RELIEF}
    count = 0
    result = []
    view = memoryview(raw)
    for i, row in enumerate(sections.relief):
        header, z_start, color_start = jdp_sections._relief_header(raw, row)
        try:
            ax, ay = header["origin_xy_mm"]
            dx, dy = header["pitch_xy_mm"]
            header["last_xy_mm"] = [_axis_end(ax, dx, header["nx"]), _axis_end(ay, dy, header["ny"])]
        except ValueError as issue:
            raise jdp_sections._invalid(row.start, str(issue)) from issue
        count += header["sample_count"]
        if count > MAX_SOURCE_SAMPLES:
            raise WorkbenchError("JDP_RELIEF_SELECTION_LIMIT", "原浮雕采样总量超过本入口核对上限，未返回部分目录。")
        z_end = z_start + header["sample_count"] * jdp_sections._Z.size
        for offset, (value,) in enumerate(jdp_sections._Z.iter_unpack(view[z_start:z_end])):
            if not isfinite(value):
                raise jdp_sections._invalid(z_start + offset * jdp_sections._Z.size,
                                            "浮雕高度非有限，未返回部分目录。")
        report = {"index": i, "layer": layers[row.start], "record_start": row.start,
                  "record_end_exclusive": row.end, "record_sha256": sha256(view[row.start:row.end]).hexdigest()} | header
        result.append(_GridRecord(json.dumps(report), row, z_start, color_start))
    return tuple(result)


def _selected(source, record, name, remaining):
    header = record.report()
    count, nx = header["sample_count"], header["nx"]
    if count > remaining:
        raise WorkbenchError("HEIGHT_GRID_LIMIT", "所选原浮雕超过当前工程剩余采样容量，未导入。")
    raw = source.snapshot.data
    try:
        grid = HeightGrid(uuid4().hex, name, nx, header["ny"], header["origin_xy_mm"], header["pitch_xy_mm"],
                          raw[record.z_start:record.z_start + jdp_sections._Z.size * count],
                          raw[record.color_start:record.record.end], header["color_marker_raw"], SOURCE_Z, None)
    except (TypeError, ValueError, OverflowError) as issue:
        raise jdp_sections._invalid(record.record.start, str(issue)) from issue
    n = min(MAX_PREVIEW_SAMPLES, count)
    indices = tuple(i * (count - 1) // max(1, n - 1) for i in range(n))
    samples = [{"index": i, "row": i // nx, "column": i % nx,
                "z_mm": jdp_sections._Z.unpack_from(grid.elevations, i * jdp_sections._Z.size)[0],
                "color_bytes": list(grid.color_triplets[3*i:3*i+3])} for i in indices]
    return grid, samples


def _workspace_digest(workspace):
    return cam.canonical_digest(str(Path(workspace).resolve()))


@dataclass(frozen=True, slots=True)
class _Ticket:
    document: Document
    drawing: Drawing
    revision: int
    selection_epoch: int
    workspace_hash: str
    path: str
    source_hash: str
    preview_id: str
    plan_hash: str
    index: int
    grid: HeightGrid
    expires_at: float
    owner: object | None

    def current(self, doc):
        return (self.document is doc and self.drawing is doc.drawing and self.revision == doc.revision
                and self.selection_epoch == doc.selection_epoch and monotonic() < self.expires_at)

    def matches(self, preview_id, plan_hash):
        return (self.preview_id, self.plan_hash) == (preview_id, plan_hash)


class Workflow:
    def __init__(self):
        self.pending = self.confirming = None
        self.generation = 0

    def invalidate(self, doc):
        for slot in ("pending", "confirming"):
            ticket = getattr(self, slot)
            if ticket is not None and not ticket.current(doc):
                setattr(self, slot, None)

    def dismiss_owned(self, owner):
        """An opaque in-process lease can only retire its exact desktop ticket."""
        if owner is None:
            return
        for slot in ("pending", "confirming"):
            ticket = getattr(self, slot)
            if ticket is not None and ticket.owner is owner:
                setattr(self, slot, None)

    def owned_current(self, owner, doc, preview_id, plan_hash):
        ticket = self.pending
        return (owner is not None and ticket is not None and ticket.owner is owner and ticket.current(doc)
                and ticket.matches(preview_id, plan_hash))

    @staticmethod
    def _context(commands, doc, drawing, selection_epoch, document_id, expected_revision):
        if (commands._write_guard(document_id, expected_revision) is not doc
                or doc.drawing is not drawing or doc.selection_epoch != selection_epoch):
            raise WorkbenchError("STALE_DOCUMENT", "原工程或选择已变化，请重新核对原生 JDP 浮雕。")

    def inspect(self, commands, workspace, path, document_id, expected_revision):
        return self.inspect_with_identity(commands, workspace, path, document_id, expected_revision)[0]

    def inspect_with_identity(self, commands, workspace, path, document_id, expected_revision):
        doc = commands._write_guard(document_id, expected_revision)
        drawing, selection_epoch = doc.drawing, doc.selection_epoch
        source = _file(workspace, path)
        rows = [record.report() for record in _records(source)]
        _check_file(source, workspace)
        self._context(commands, doc, drawing, selection_epoch, document_id, expected_revision)
        report = {"scope": CATALOG_SCOPE, "units": "mm", "document_id": doc.id, "revision": doc.revision,
                  "source_hash": source.source_hash, "source_file_sha256": source.sha256, "file_size": source.size,
                  "relief_count": len(rows), "reliefs": rows, "writes_files": False, "changes_project": False}
        # The desktop only retains path and fstat observations, not file bytes.
        return report, replace(source.snapshot, data=b"")

    def preview(self, commands, workspace, path, source_hash, index, name, document_id, expected_revision, *,
                owner=None):
        doc = commands._write_guard(document_id, expected_revision)
        drawing, selection_epoch = doc.drawing, doc.selection_epoch
        if (not _id(source_hash) or type(index) is not int or not 0 <= index < MAX_RELIEFS
                or type(name) is not str or not 1 <= len(name) <= HEIGHT_GRID_NAME_LIMIT
                or not name.isprintable() or not name.strip()):
            raise WorkbenchError("INVALID_ARGUMENT", "须明确提供本次原文件目录摘要、原浮雕序号及可显示名称。")
        self.generation += 1
        mark = self.generation
        self.pending = self.confirming = None
        if len(drawing.height_grids) >= MAX_HEIGHT_GRIDS:
            raise WorkbenchError("HEIGHT_GRID_LIMIT", "原工程网格数量已满，未追加。")
        source = _file(workspace, path)
        if source.source_hash != source_hash:
            raise WorkbenchError("JDP_RELIEF_SOURCE_CHANGED", "原 JDP 文件或身份不同，请重新读取全部候选。")
        record = jdp_sections._at(_records(source), index, "浮雕")
        grid, samples = _selected(source, record, name, MAX_HEIGHT_SAMPLES - sum(row.count for row in drawing.height_grids))
        _check_file(source, workspace)
        self._context(commands, doc, drawing, selection_epoch, document_id, expected_revision)
        if mark != self.generation:
            raise WorkbenchError("PREVIEW_MISMATCH", "已另开预览，旧选件未建立可确认的预览。")
        preview_id = uuid4().hex
        report = {"scope": IMPORT_SCOPE, "status": "preview", "units": "mm", "document_id": doc.id,
                  "revision": doc.revision, "selection_epoch": selection_epoch, "source_hash": source.source_hash,
                  "source_file_sha256": source.sha256, "source": record.report(), "preview_id": preview_id,
                  "height_grid": grid.summary(), "samples": samples, "writes_files": False, "changes_project": False,
                  "work_zero_changed": False, "imports_recorded_paths": False}
        digest = cam.canonical_digest(report)
        self.pending = _Ticket(doc, drawing, expected_revision, selection_epoch, _workspace_digest(workspace),
                               path, source_hash, preview_id, digest, index, grid, monotonic() + PREVIEW_SECONDS, owner)
        return report | {"plan_hash": digest}

    def confirm(self, commands, workspace, preview_id, plan_hash, confirmed, document_id, expected_revision):
        doc = commands._write_guard(document_id, expected_revision)
        if not _id(preview_id, 32) or not _id(plan_hash) or type(confirmed) is not bool:
            raise WorkbenchError("INVALID_ARGUMENT", "须提供同一次原浮雕选件预览及明确确认或取消。")
        self.invalidate(doc)
        ticket = self.pending if confirmed or self.confirming is None else self.confirming
        if ticket is None:
            raise WorkbenchError("JDP_RELIEF_PREVIEW_REQUIRED", "没有当前原浮雕预览，或预览已使用、取消或过期。")
        if not ticket.matches(preview_id, plan_hash) or ticket.workspace_hash != _workspace_digest(workspace):
            raise WorkbenchError("PREVIEW_MISMATCH", "不是当前工作区、工程与原浮雕预览。")
        result = {"scope": IMPORT_SCOPE, "preview_id": preview_id, "plan_hash": plan_hash, "source_index": ticket.index,
                  "source_hash": ticket.source_hash, "document_id": doc.id, "writes_files": False,
                  "work_zero_changed": False, "imports_recorded_paths": False}
        if not confirmed:
            if self.pending is ticket:
                self.pending = None
            if self.confirming is ticket:
                self.confirming = None
            return result | {"status": "cancelled", "revision": doc.revision, "changes_project": False}

        self.pending, self.confirming = None, ticket
        try:
            # Re-observe all bytes and identity, but never use a fresh path read
            # to substitute a different grid or regenerate the preview.
            try:
                current = _file(workspace, ticket.path)
            except WorkbenchError as issue:
                raise WorkbenchError("JDP_RELIEF_SOURCE_CHANGED", "原 JDP 文件已不可按核定身份重新读取。") from issue
            if current.source_hash != ticket.source_hash:
                raise WorkbenchError("JDP_RELIEF_SOURCE_CHANGED", "原 JDP 文件内容或身份已变化，未追加。")
            _check_file(current, workspace)
            if (self.confirming is not ticket or commands._write_guard(document_id, expected_revision) is not doc
                    or not ticket.current(doc)):
                raise WorkbenchError("PREVIEW_MISMATCH", "确认期间原工程、原选件预览或取消状态已变化。")
            self.confirming = None
            doc.edit(replace(ticket.drawing, height_grids=(*ticket.drawing.height_grids, ticket.grid)))
            commands._changed()
            return result | {"status": "appended", "revision": doc.revision, "changes_project": True,
                             "height_grid": ticket.grid.summary()}
        finally:
            if self.confirming is ticket:
                self.confirming = None
