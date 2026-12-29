"""Workbench-owned design templates. The shelf never scans disk or dispatches hardware.

A shelf item is a detached mm drawing. Merely naming a candidate in an external
request cannot install it in the shelf or change the user's open document.
"""
from dataclasses import dataclass
import json
from pathlib import Path
from time import monotonic
from unicodedata import category, normalize
from uuid import uuid4

from . import artwork_library as core
from .document import WorkbenchError
from .editable_text import EditableText
from .node_workflow import Ticket

MAX_SHELF = 32
MAX_SPEC_BYTES = 256 * 1024
MAX_FILE_BYTES = 8 * 1024 * 1024


def _name(value):
    if (type(value) is not str or not value or value != value.strip()
            or len(value) > 64 or normalize("NFC", value) != value
            or any(category(c)[0] == "C" or c in '<>:"/\\|?*' for c in value)
            or value in (".", "..")):
        raise ValueError("图库名需为 1–64 个可见字符，不含路径、控制符或两端空白。")
    return value


def _keys(spec, *wanted):
    if type(spec) is not dict or spec.keys() != set(wanted):
        raise ValueError("本操作的参数不完整，或含未指定字段。")


def _json(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":"))


def _rows(spec, *fixed):
    if "sequence" not in spec:
        _keys(spec, *fixed, "rows")
        return spec["rows"]
    _keys(spec, *fixed, "sequence")
    sequence = spec["sequence"]
    _keys(sequence, "variable", "start", "increment", "count", "width")
    return core.serial_rows(sequence["variable"], sequence["start"], sequence["increment"],
                            sequence["count"], sequence["width"])


def _selection(doc, base, ids, epoch, *, max_count=64):
    if (type(ids) is not list or len(ids) > max_count or type(epoch) is not int
            or any(type(k) is not str or not 1 <= len(k) <= 128 for k in ids)
            or len(set(ids)) != len(ids)):
        raise ValueError("请提供当前有序、无重复的对象 ID 和选区版本。")
    if doc.drawing is not base or epoch != doc.selection_epoch or tuple(ids) != doc.selection:
        raise WorkbenchError("STALE_SELECTION", "当前有序选区或工程已变化，请重新选择。")


def _fonts(drawing, ids):
    """Only the actual reviewed entities, not the rest of an unrelated drawing."""
    from .editable_text_display import font_report

    wanted = set(ids)
    cache = {}
    rows = []
    size = 0
    for e in drawing.entities:
        if e.id not in wanted or not isinstance(e.geometry, EditableText):
            continue
        text = e.geometry
        size += len(text.text)
        if size > 32768:
            raise ValueError("本次文字超过字体复核上限，请分批处理。")
        key = _json(text.as_fields())
        if key not in cache:
            cache[key] = font_report(text)
        rows.append({"entity_id": e.id, "display": cache[key]})
    return rows


@dataclass(frozen=True)
class ArtworkTicket(Ticket):
    action: str
    name: str | None
    review_json: str
    font_json: str

    def report(self):
        return {"document_id": self.doc.id, "revision": self.revision,
                "selection_epoch": self.epoch, "entity_ids": list(self.ids),
                "result_ids": list(self.results), "artwork_preview_id": self.token,
                "action": self.action, "parameters": json.loads(self.request_json),
                "review": json.loads(self.review_json) | {"font_evidence": json.loads(self.font_json)},
                "requires_local_confirmation": True,
                "changes_drawing": self.action not in ("capture", "import"),
                "changes_machining": False, "embeds_fonts": False,
                "notice": "仅设计图样，不嵌入字体，不证明其许可，不创建刀路或输出设备数据。"}


class ArtworkCommands:
    """Mixin: document guards, history, extent validation and IPC admission belong to Commands."""

    def _new_artwork_name(self, value):
        name = self._calculate(lambda: _name(value))
        if name.casefold() in self._artwork_shelf:
            raise WorkbenchError("ALREADY_EXISTS", "已有同名图样，请使用新名称；不会覆盖旧模板。")
        if len(self._artwork_shelf) >= MAX_SHELF:
            raise WorkbenchError("SHELF_FULL", "会话图库已满；请先保存需要的模板，再开新会话。")
        return name

    def _artwork_item(self, name):
        key = self._calculate(lambda: _name(name)).casefold()
        if key not in self._artwork_shelf:
            raise WorkbenchError("UNKNOWN_ARTWORK", "此工作台会话没有该模板。")
        return self._artwork_shelf[key]

    def list_artwork_library(self, document_id: str, expected_revision: int):
        self._write_guard(document_id, expected_revision)
        return {"document_id": document_id, "revision": expected_revision, "read_only": True,
                "scope": "workbench_session", "entries": [
                    {"name": name, "entity_count": len(drawing.entities)}
                    for name, drawing in self._artwork_shelf.values()]}

    def _publish_artwork_preview(self, doc, base, rev, epoch, ids, paths, action,
                                 name, spec_json, staged, results, report):
        self._verify_extent(e.geometry for e in staged.entities)
        evidence = self._calculate(lambda: _fonts(staged, results))
        t = ArtworkTicket(doc, base, rev, epoch, tuple(ids), *paths, uuid4().hex, monotonic()+300,
                          staged, tuple(results), spec_json, action, name, _json(report), _json(evidence))
        if not t.current(self.document):
            raise WorkbenchError("STALE_PREVIEW", "预览期间工程、选择或文件已变化。")
        self._artwork_ticket = t
        return t.report()

    def preview_artwork_library(self, entity_ids, action, specification, selection_epoch,
                                *, document_id, expected_revision):
        doc = self._write_guard(document_id, expected_revision)
        base = doc.drawing
        paths = (doc.project_path, doc.source_path)
        self._calculate(lambda: _selection(doc, base, entity_ids, selection_epoch))
        if type(specification) is not dict or type(action) is not str:
            raise WorkbenchError("INVALID_ARGUMENT", "需明确的操作和参数。")
        if ((action in ("insert", "serial") and entity_ids)
                or (action in ("capture", "number_selection", "replace") and not entity_ids)):
            raise WorkbenchError("STALE_SELECTION", "取样与改字要选对象；插入独立副本前须清空选区。")
        encoded = self._calculate(lambda: _json(specification))
        if len(encoded.encode("utf-8")) > MAX_SPEC_BYTES:
            raise WorkbenchError("INVALID_ARGUMENT", "模板参数过大，请分批。")
        ids = list(entity_ids)
        spec = json.loads(encoded)
        items = self._entities(doc, ids)
        if action in ("number_selection", "replace"):
            self._require_editable(doc, items)
        if action == "capture" and any(not self._find_layer(doc, e.layer).visible for e in items):
            raise WorkbenchError("LAYER_NOT_EDITABLE", "不能从不可见图层取样。")
        name = None
        if action == "capture":
            self._calculate(lambda: _keys(spec, "name", "origin_mm"))
            name = self._new_artwork_name(spec["name"])
            staged = self._calculate(lambda: core.capture_artwork(base, ids, spec["origin_mm"]))
            results = tuple(e.id for e in staged.entities)
            info = self._calculate(lambda: core.validate_artwork(staged))
        elif action in ("insert", "serial"):
            if action == "insert":
                self._calculate(lambda: _keys(spec, "name", "position_mm"))
            else:
                placement = "grid" if "grid" in spec else "step_mm"
                rows = self._calculate(lambda: _rows(spec, "name", "position_mm", placement))
            name, motif = self._artwork_item(spec["name"])
            staged, results, info = self._calculate(
                lambda: core.insert_artwork(base, motif, spec["position_mm"]) if action == "insert" else
                core.serial_artwork(base, motif, spec["position_mm"], spec.get("step_mm"), rows,
                                    grid=spec.get("grid")))
        elif action == "replace":
            self._calculate(lambda: _keys(spec, "find", "replacement"))
            staged, results, info = self._calculate(lambda: core.replace_artwork_text(
                base, ids, spec["find"], spec["replacement"]))
        elif action == "number_selection":
            rows = self._calculate(lambda: _rows(spec, "template_text"))
            staged, results, info = self._calculate(lambda: core.serial_selected_text(
                base, ids, spec["template_text"], rows))
        else:
            raise WorkbenchError("INVALID_ARGUMENT", "未知的设计图库操作。")
        return self._publish_artwork_preview(doc, base, expected_revision, selection_epoch, ids, paths,
                                             action, name, encoded, staged, results, info)

    def _pending_artwork(self, token=None):
        t = self._artwork_ticket
        if t is None or not t.current(self.document) or (token is not None and token != t.token):
            raise WorkbenchError("STALE_PREVIEW", "当前图库提案失效；请重新核对工程和选区。")
        return t

    def review_artwork_library_preview(self):
        return self._pending_artwork().report()

    def review_artwork_library_drawing(self, token):
        return self._pending_artwork(token).staged

    def _drop_artwork_library(self, token):
        if self._artwork_ticket is not None and self._artwork_ticket.token == token:
            self._artwork_ticket = None

    def _confirm_artwork_library(self, token):
        if type(token) is not str or not token:
            raise WorkbenchError("STALE_PREVIEW", "请在本机复核当前提案。")
        t = self._pending_artwork(token)
        try:
            fonts = self._calculate(lambda: _fonts(t.staged, t.results))
            if fonts != json.loads(t.font_json):
                raise WorkbenchError("STALE_PREVIEW", "字体或字形情况变化，请重新预览。")
            if self._pending_artwork(token) is not t:
                raise WorkbenchError("STALE_PREVIEW", "提案已替换。")
            if t.action in ("capture", "import"):
                name = self._new_artwork_name(t.name)
                self._artwork_shelf[name.casefold()] = (name, t.staged)
            else:
                self.document.edit(t.staged)
                self.document.selection = t.results
                self._changed()
        finally:
            self._drop_artwork_library(token)
        return {**self.guard(), "action": t.action, "name": t.name, "entity_ids": list(t.results)}

    def _preview_artwork_file(self, path, name, entity_ids, selection_epoch, *, document_id, expected_revision):
        from . import storage
        doc = self._write_guard(document_id, expected_revision)
        base = doc.drawing
        paths = (doc.project_path, doc.source_path)
        self._calculate(lambda: _selection(doc, base, entity_ids, selection_epoch))
        name = self._new_artwork_name(name)
        path = Path(path)
        if not path.name.lower().endswith(".cad.json"):
            raise WorkbenchError("INVALID_FILE", "请选择不超过 8 MiB 的可读原生模板工程 .cad.json。")
        motif = storage.read_project(path, max_bytes=MAX_FILE_BYTES)
        info = self._calculate(lambda: core.validate_artwork(motif))
        return self._publish_artwork_preview(doc, base, expected_revision, selection_epoch, entity_ids, paths,
                    "import", name, _json({"name": name}), motif, tuple(e.id for e in motif.entities), info)

    def _save_artwork_file(self, path, name, *, document_id, expected_revision):
        from . import storage
        doc = self._write_guard(document_id, expected_revision)
        name, motif = self._artwork_item(name)
        def current():
            if (self._write_guard(document_id, expected_revision) is not doc
                    or self._artwork_item(name)[1] is not motif):
                raise WorkbenchError("STALE_DOCUMENT", "保存前工程或模板已变化。")
        return storage.save_project(motif, Path(path), overwrite=False, before_publish=current)

    def _paper_preview_plan(self, entity_ids, specification, selection_epoch, *, document_id, expected_revision):
        from .paper_preview import build_paper_preview

        doc = self._write_guard(document_id, expected_revision)
        base = doc.drawing
        self._calculate(lambda: _keys(specification, "scope", "page_size_mm", "margins_mm",
                                      "scale_denominator", "fit"))
        scope = specification["scope"]
        if scope not in ("selection", "visible"):
            raise WorkbenchError("INVALID_ARGUMENT", "纸面范围应为 selection 或 visible。")
        self._calculate(lambda: _selection(doc, base, entity_ids, selection_epoch, max_count=1024))
        if scope == "selection" and not entity_ids:
            raise WorkbenchError("INVALID_ARGUMENT", "请先选择图元，或明确选择全部可见设计。")
        plan = self._calculate(lambda: build_paper_preview(
            base, selected_ids=list(entity_ids) if scope == "selection" else None,
            page_size_mm=specification["page_size_mm"], margins_mm=specification["margins_mm"],
            scale_denominator=specification["scale_denominator"], fit=specification["fit"]))
        self._write_guard(document_id, expected_revision)
        self._calculate(lambda: _selection(self.document, base, entity_ids, selection_epoch, max_count=1024))
        return plan

    def review_paper_preview(self, entity_ids, specification, selection_epoch, *, document_id, expected_revision):
        plan = self._paper_preview_plan(entity_ids, specification, selection_epoch,
                                       document_id=document_id, expected_revision=expected_revision)
        return {"document_id": document_id, "revision": expected_revision, "selection_epoch": selection_epoch,
                "read_only": True, "scope": specification["scope"], "paper": plan.as_dict(),
                "dispatches_printer": False, "changes_machining": False}
