"""Stage explicitly missing source geometry. A review result cannot itself edit a document."""
from dataclasses import dataclass, field, replace
from hashlib import sha256
from pathlib import Path
from re import fullmatch

from . import r12_source_index, storage
from .document import CamOperation, Drawing, ReliefOperation, WorkbenchError, validate_project_metadata
from .geometry import geometry_type
from .jdp_rounded_evidence import _snapshot, _workspace_path
from .path_text import PathText

MAX_RESTORE = 32
MAX_LIVE = 20_000


def resolve_workspace(workspace: Path) -> Path:
    """Validate the trusted workspace for both preview and confirmation."""
    try:
        root = workspace.resolve(strict=True)
        if root.is_dir():
            return root
    except (OSError, RuntimeError):
        pass
    raise WorkbenchError("STALE_PREVIEW", "原工作区不再可用，请重新打开工作区。")


@dataclass(frozen=True, slots=True)
class SourceWitness:
    # Private to the in-process ticket: neither path nor file contents enter the wire report.
    workspace: Path = field(repr=False)
    filename: str = field(repr=False)
    digest: str
    path_stamp: tuple
    handle_stamp: tuple

    def check_current(self, workspace: Path) -> None:
        root = resolve_workspace(workspace)
        if root != self.workspace:
            raise WorkbenchError("STALE_PREVIEW", "工作区已切换，须重新核对原图。")
        verified = _snapshot(root, _workspace_path(root, self.filename, ".dxf"),
                             r12_source_index.MAX_BYTES, require_literal=True)
        if (verified.path_stamp != self.path_stamp or verified.handle_stamp != self.handle_stamp or
                sha256(verified.data).hexdigest() != self.digest):
            raise WorkbenchError("REFERENCE_FILE_CHANGED", "预览后原图文件已变化，须重新核对。")


@dataclass(frozen=True, slots=True)
class RestoreResult:
    staged: Drawing
    restored_ids: tuple[str, ...]
    rows: tuple[dict, ...]
    witness: SourceWitness


def _blocked(reason):
    return WorkbenchError("SHEET_RESTORE_BLOCKED", reason)


def _check_metadata(drawing):
    try:
        validate_project_metadata(drawing)
    except (ValueError, TypeError, OverflowError) as error:
        raise _blocked("工程原序、成员或元数据不一致；保留原图。") from error


def _check_references(drawing, restoring):
    # Document retains orphan dimension and CAM references intentionally. Restoring
    # the same ID must not silently make any such record look current again.
    if any(not restoring.isdisjoint(dim.ids) for dim in drawing.dimensions):
        raise _blocked("旧标注仍引用缺失 ID，补回会重新绑定；请先由人工处理旧关联。")
    if any(isinstance(e.geometry, PathText) and e.geometry.baseline_id in restoring for e in drawing.entities):
        raise _blocked("沿线文字保留此缺件的基线 ID；本入口不会重新绑定文字基线。")
    if any(not restoring.isdisjoint(p.ids) for p in drawing.design_paints):
        raise _blocked("旧设计外观仍引用所选缺件，须先处理其关联。")
    for operation in drawing.cam_operations:
        if isinstance(operation, CamOperation):
            if not restoring.isdisjoint(operation.entity_ids):
                raise _blocked("已有工序仍引用缺件；不会恢复其加工有效性。")
        elif not isinstance(operation, ReliefOperation):
            raise _blocked("未知工序不能排除历史引用。")
    # Some archived recipes use source IDs, others store identities inside
    # versioned declarations. No generic rebinding of those records is certified.
    plans = (drawing.recipe_pair_draft, drawing.recipe_pair_plan, drawing.capsule_contour_plan,
             drawing.convex_line_contour_plan, drawing.split_convex_recipe_pair_plan,
             drawing.rectangle_contour_plan, drawing.r12_trace_plan)
    if any(p is not None for p in plans):
        raise _blocked("工程保留了已存配方或具名方案；本入口无法排除其重新关联，不补件。")
    other_ids = {row.id for rows in (drawing.groups, drawing.sources, drawing.height_grids,
                                      drawing.dimensions, drawing.cam_operations) for row in rows}
    if not restoring.isdisjoint(other_ids):
        raise _blocked("缺件原 ID 与已有的其他工程记录冲突。")


def _insert(entities, ranks, recovered):
    """Keep current draw order; insert only against consistent surviving source anchors."""
    anchors = [(i, ranks[e.id]) for i, e in enumerate(entities) if e.id in ranks]
    if any(a[1] >= b[1] for a, b in zip(anchors, anchors[1:])):
        raise _blocked("现有原件的画序已调整，无法在不改画序的前提下定位补件。")
    inserts = {}
    i = 0
    for ordinal, entity in sorted(recovered.items()):
        while i < len(anchors) and anchors[i][1] < ordinal:
            i += 1
        slot = (anchors[i][0] if i < len(anchors) else anchors[-1][0] + 1 if anchors else len(entities))
        inserts.setdefault(slot, []).append(entity)
    out = []
    for pos, e in enumerate(entities):
        out.extend(inserts.get(pos, ()))
        out.append(e)
    out.extend(inserts.get(len(entities), ()))
    return tuple(out)


def stage(drawing: Drawing, *, workspace: Path, filename: str, source_id: str, source_sha256: str,
          ordinals: list[int]) -> RestoreResult:
    """Explicit-mm native R12 only; every failure precedes creation of any undo entry."""
    if (type(source_id) is not str or not fullmatch(r"[0-9a-f]{32}", source_id)
            or type(source_sha256) is not str or not fullmatch(r"[0-9a-f]{64}", source_sha256)
            or type(ordinals) is not list or not 1 <= len(ordinals) <= MAX_RESTORE
            or any(type(n) is not int or n < 1 for n in ordinals) or len(set(ordinals)) != len(ordinals)):
        raise WorkbenchError("INVALID_ARGUMENT", "请给出原图导入实例、完整摘要及 1–32 个不重复的原序号（从 1 起）。")
    if len(drawing.entities) + len(ordinals) > MAX_LIVE:
        raise _blocked("本次补件超出受限的整图审阅范围。")
    index = drawing.r12_source_index
    if index is None:
        raise WorkbenchError("R12_SOURCE_INDEX_UNAVAILABLE", "此工程未记录原序。不会用相似或相邻的曲线代替。")
    _check_metadata(drawing)
    if (index.source_id, index.source_sha256) != (source_id, source_sha256):
        raise WorkbenchError("R12_SOURCE_MISMATCH", "原序绑定不是当前工程记录的导入实例与文件摘要。")
    if max(ordinals) > len(index.entries):
        raise WorkbenchError("INVALID_ARGUMENT", "序号超出原图已记录的对象范围。")
    targets = tuple(index.entries[n - 1] for n in ordinals)
    restoring = {row.original_id for row in targets}
    if any(e.id in restoring for e in drawing.entities):
        raise _blocked("该原 ID 仍存在（包括已改形的原件），不允许覆盖或重复补回。")
    _check_references(drawing, restoring)

    root = resolve_workspace(workspace)
    snapshot = _snapshot(root, _workspace_path(root, filename, ".dxf"), r12_source_index.MAX_BYTES,
                         require_literal=True)
    if sha256(snapshot.data).hexdigest() != source_sha256:
        raise WorkbenchError("R12_SOURCE_MISMATCH", "所选原图字节与记录不一致，不解析替代文件。")
    source = storage._read_native_r12_snapshot(snapshot.data)
    fresh = source.r12_source_index
    if (fresh is None or fresh.source_sha256 != source_sha256 or
            len(fresh.entries) != len(index.entries) or len(source.entities) != len(index.entries) or
            any((a.ordinal, a.original_type, a.geometry_sha256) != (b.ordinal, b.original_type, b.geometry_sha256)
                for a, b in zip(index.entries, fresh.entries, strict=True))):
        raise WorkbenchError("R12_SOURCE_MISMATCH", "原序清册的类型、顺序或原始几何摘要不能逐项读回。")

    layers = {layer.name.casefold(): layer for layer in drawing.layers}
    if len(layers) != len(drawing.layers):
        raise _blocked("当前图层名不唯一。")
    original_layers = {l.name.casefold(): l for l in source.layers}
    by_original = {row.original_id: row for row in index.entries}
    recovered = {}
    footprints = set()
    rows = []
    for row in targets:
        e = source.entities[row.ordinal - 1]
        old = original_layers.get(e.layer.casefold())
        layer = layers.get(e.layer.casefold())
        if layer is None or old is None or not layer.visible or layer.locked or not old.visible or old.locked:
            raise _blocked(f"#{row.ordinal} 的原图层或当前对应层缺失、不可见或锁定；不会重建或解锁图层。")
        restored = replace(e, id=row.original_id, layer=layer.name)
        recovered[row.ordinal] = restored
        footprints.add((layer.name.casefold(), row.geometry_sha256))
        rows.append({"ordinal": row.ordinal, "original_id": row.original_id, "current_id": None,
                     "entity_id": row.original_id, "result_id": row.original_id,
                     "geometry_type": row.original_type, "layer": layer.name,
                     "geometry_sha256": row.geometry_sha256, "role": None})

    # Two *original* identical items can be independent. A new/reworked object
    # at the exact same shape may instead be an intentional replacement. Surface
    # the ambiguity rather than guessing, deleting it, or silently duplicating it.
    target_layers = {name for name, _ in footprints}
    for e in drawing.entities:
        layer = e.layer.casefold()
        if layer not in target_layers or geometry_type(e.geometry) not in r12_source_index.NATIVE:
            continue
        digest = r12_source_index.geometry_sha(e.geometry)
        if (layer, digest) in footprints:
            original = by_original.get(e.id)
            if original is None or original.geometry_sha256 != digest:
                raise _blocked("同层存在未登记或已改形的完全重合对象；请人工核对，不自动选替或叠放。")
    ordered = _insert(drawing.entities, {k: v.ordinal for k, v in by_original.items()}, recovered)
    live = {e.id for e in ordered}
    members = tuple(row.original_id for row in index.entries if row.original_id in live)
    staged = replace(drawing, entities=ordered, sources=tuple(
        replace(s, entity_ids=members) if s.id == source_id else s for s in drawing.sources))
    _check_metadata(staged)
    snapshot.check_current(root)
    return RestoreResult(staged, tuple(row.original_id for row in targets), tuple(rows),
                         SourceWitness(root, filename, source_sha256, snapshot.path_stamp, snapshot.handle_stamp))
