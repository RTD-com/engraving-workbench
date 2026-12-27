"""Read-only A-111 document/ordered selection review for one workspace."""

from __future__ import annotations

import hashlib
import os
from pathlib import Path
import re

from .document import WorkbenchError
from .geometry import bounds_of, geometry_type

PAGE_LIMIT = 100
DEFAULT_PAGE = 50


def workspace_key(workspace: Path) -> str:
    """Exactly the existing same-user socket name, not an authentication token."""
    canonical = os.path.normcase(str(workspace.resolve()))
    prefix = hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:24]
    return f"engraving-{prefix}"


def context_arguments(review: dict) -> dict:
    return {"expected_workspace_key": review["workspace_key"],
            "expected_document_id": review["document_id"],
            "expected_revision": review["revision"],
            "expected_selection_epoch": review["selection_epoch"]}


def _page_arguments(key, document_id, revision, selection_epoch, offset, limit):
    if (type(offset) is not int or offset < 0
            or type(limit) is not int or not 1 <= limit <= PAGE_LIMIT):
        raise WorkbenchError("INVALID_ARGUMENT", "交接偏移须为非负整数，每页 1 至 100 个对象。")
    token = (key, document_id, revision, selection_epoch)
    if all(value is None for value in token):
        if offset:
            raise WorkbenchError("INVALID_ARGUMENT", "续页需要原工作区、工程 ID、版本和选区代数。")
        return False
    if (not isinstance(key, str) or not re.fullmatch(r"engraving-[a-f0-9]{24}", key)
            or not isinstance(document_id, str) or not document_id
            or type(revision) is not int or revision < 0
            or type(selection_epoch) is not int or selection_epoch < 0):
        raise WorkbenchError("INVALID_ARGUMENT", "请完整提供原工作区、工程 ID、版本及选区代数。")
    return True


def _location(path, workspace):
    if path is None:
        return "unsaved", "未命名工程"
    try:
        inside = path.resolve().is_relative_to(workspace)
    except (OSError, RuntimeError):
        raise WorkbenchError("WORKSPACE_MISMATCH", "无法核对当前工程文件所属工作区。") from None
    if not inside:
        raise WorkbenchError("WORKSPACE_MISMATCH", "当前工程文件不在绑定工作区，请在该工作区打开或另存后再交接。")
    return "within_workspace", path.name


def read_context(commands, workspace: Path, *, expected_workspace_key=None,
                 expected_document_id=None, expected_revision=None,
                 expected_selection_epoch=None, offset=0, limit=DEFAULT_PAGE) -> dict:
    """Atomically inspect current ordered IDs; no callbacks, tickets or changes."""
    bound = _page_arguments(expected_workspace_key, expected_document_id, expected_revision,
                            expected_selection_epoch, offset, limit)
    try:
        root = workspace.resolve()
        if not root.is_dir():
            raise WorkbenchError("INVALID_WORKSPACE", "找不到绑定工作区。")
        key = workspace_key(root)
    except (OSError, RuntimeError):
        raise WorkbenchError("INVALID_WORKSPACE", "无法核对绑定工作区。") from None
    if bound and expected_workspace_key != key:
        raise WorkbenchError("WORKSPACE_MISMATCH", "交接工作区不符，请核对本机窗口。")
    doc = commands.document
    drawing, document_id, revision = doc.drawing, doc.id, doc.revision
    epoch, selection, dirty = doc.selection_epoch, doc.selection, doc.dirty
    project, source = doc.project_path, doc.source_path
    if bound and (expected_document_id != document_id or expected_revision != revision):
        raise WorkbenchError("STALE_DOCUMENT", "交接工程或版本已变化，请重新读取。")
    if bound and expected_selection_epoch != epoch:
        raise WorkbenchError("STALE_SELECTION", "交接选区已变化，请重新读取。")
    location, label = _location(project or source, root)
    count = len(selection)
    if offset > count:
        raise WorkbenchError("INVALID_ARGUMENT", "交接偏移超过当前选区。")
    ids = selection[offset:offset + limit]
    rows = []
    entities = {entity.id: entity for entity in drawing.entities}
    layers = {layer.name.casefold(): layer for layer in drawing.layers}
    for index, entity_id in enumerate(ids, offset):
        entity = entities.get(entity_id)
        if entity is None:
            raise WorkbenchError("STALE_SELECTION", "交接对象已不存在，请重新读取。")
        layer = layers[entity.layer.casefold()]
        blockers = commands._layer_edit_blockers(layer)
        rows.append({"id": entity_id, "selection_index": index, "type": geometry_type(entity.geometry),
                     "layer": layer.name, "editable": not blockers, "blocked_reasons": list(blockers),
                     "bounds_mm": bounds_of(entity.geometry).as_dict()})
    # Capture references before reading rows and recheck immediately before returning.
    # An edit/undo or same-revision reopen cannot pass; neither can selection ABA.
    if (commands.document is not doc or doc.drawing is not drawing or doc.id != document_id
            or doc.revision != revision or doc.project_path != project or doc.source_path != source
            or doc.dirty != dirty):
        raise WorkbenchError("STALE_DOCUMENT", "读取期间工程已变化，请重新读取。")
    if doc.selection_epoch != epoch or doc.selection != selection:
        raise WorkbenchError("STALE_SELECTION", "读取期间选区已变化，请重新读取。")
    end = offset + len(rows)
    return {"workspace_key": key, "document_id": document_id, "revision": revision,
            "selection_epoch": epoch, "units": "mm", "dirty": dirty,
            "document_label": label, "project_location": location,
            "entity_count": len(drawing.entities), "count": count,
            "offset": offset, "limit": limit, "next_offset": end if end < count else None,
            "entities": rows}
