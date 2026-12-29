"""S05/S29: one approved drawing batch, without an existing target or file."""

from dataclasses import dataclass, replace
from fractions import Fraction
from re import fullmatch
from time import monotonic
from uuid import uuid4

from . import basic_constructions, native_curves, edit_transaction, geometry_review, selection_candidates
from .cam import canonical_digest
from .document import Document, Drawing, Entity, WorkbenchError
from .geometry import Circle, CurveChain, DesignPoint, Ellipse, Line, Polyline, bounds_of, point, positive_radius, validate_extents
from .segments import EPSILON

MAX_ITEMS = 12
SCOPE = "memory_only_drawing_batch_v1"


@dataclass(frozen=True, slots=True)
class _Context:
    document: Document
    drawing: Drawing
    revision: int
    epoch: int
    selection: tuple[str, ...]

    @classmethod
    def capture(cls, doc):
        return cls(doc, doc.drawing, doc.revision, doc.selection_epoch, doc.selection)

    def current(self, doc):
        return (doc is self.document and doc.drawing is self.drawing and self.revision == doc.revision
                and self.epoch == doc.selection_epoch and self.selection == doc.selection)

    def report(self):
        return {"document_id": self.document.id, "revision": self.revision, "selection_epoch": self.epoch}


@dataclass(frozen=True, slots=True)
class _Preview:
    id: str
    digest: str
    context: _Context
    entities: tuple[Entity, ...]
    expires_at: float
    source_task: str | None


@dataclass(frozen=True, slots=True)
class _Receipt:
    id: str
    digest: str
    preview: _Preview
    context: _Context


def _rows(entities):
    return [{"index": index, **e.as_dict(), "bounds_mm": bounds_of(e.geometry).as_dict()}
            for index, e in enumerate(entities)]


def _plan_body(scope, context, entities, source_task):
    return {"scope": scope, "units": "mm", **context.report(),
            "entities": _rows(entities), "entity_count": len(entities), "selection_changed": False,
            "existing_entities_changed": False, "writes_files": False,
            **({"source_task": source_task} if source_task is not None else {})}


def _receipt_body(scope, preview, context, actual):
    return _plan_body(scope, context, actual, preview.source_task) | {
        "plan_hash": preview.digest, "applied": True, "readback_status": "current",
    }


def _identifier(value):
    return type(value) is str and fullmatch(r"[0-9a-f]{32}", value) is not None


def _confirm_inputs(key, digest, epoch):
    if not _identifier(key) or not selection_candidates.valid_hash(digest) or type(epoch) is not int or epoch < 0:
        raise WorkbenchError("INVALID_ARGUMENT", "须使用同次批绘制报告中的有效标识、摘要和非负选区代数。")


def _xy(raw):
    if type(raw) is not list:
        raise ValueError("须以 [X, Y] 明确毫米坐标。")
    return point(raw)


def _geometry(row):
    if type(row) is not dict or type(row.get("kind")) is not str:
        raise ValueError("须明确声明 line、circle、basic 或 curve 的绘制方式。")
    kind = row["kind"]
    if kind == "line" and row.keys() == {"kind", "layer", "start_mm", "end_mm"}:
        return Line(_xy(row["start_mm"]), _xy(row["end_mm"]))
    if kind == "circle" and row.keys() == {"kind", "layer", "center_mm", "radius_mm"}:
        return Circle(_xy(row["center_mm"]), positive_radius(row["radius_mm"]))
    if kind == "curve" and row.keys() == {"kind", "layer", "spec"}:
        return native_curves.construct(row["spec"])
    if kind == "basic" and row.keys() == {"kind", "layer", "spec"}:
        return basic_constructions.construct(row["spec"])
    raise ValueError("须明确图元、对应参数和现有图层；不接受额外字段。")


def _validate_geometry(geometry):
    validate_extents(geometry)
    # Keep established line/circle rejection rules and their first diagnostic.
    if isinstance(geometry, (Polyline, CurveChain, Ellipse, DesignPoint)):
        geometry_review.require_new_shape(geometry)
    limit = edit_transaction.MAX_XY_MM
    if any(abs(value) > limit for value in bounds_of(geometry).as_dict().values()):
        raise ValueError("实际外框超出批绘制的图纸毫米范围。")
    min_feature = Fraction(EPSILON)
    if isinstance(geometry, Line):
        differences = tuple(Fraction(b) - Fraction(a) for a, b in zip(geometry.start, geometry.end, strict=True))
        if sum(value**2 for value in differences) <= min_feature**2:
            raise ValueError("直线重合或短于可用最小长度。")
    elif isinstance(geometry, Polyline):
        if any(a.xy == b.xy for a, b in geometry.segments()):
            raise ValueError("绘制的多段线含退化边。")
    elif isinstance(geometry, CurveChain):
        if any(abs(value) > limit for p in geometry.points for value in p):
            raise ValueError("曲线控制柄超过本入口的毫米范围。")
    elif isinstance(geometry, (DesignPoint, Ellipse)):
        return  # no implied drill or circular primitive; already checked analytic bounds
    else:
        radius = Fraction(geometry.radius)
        if radius <= min_feature:
            raise ValueError("圆半径须大于可用最小长度。")
        tolerance = min(Fraction(1, 10**9), radius / 10**6)
        for axis in geometry.center:
            for sign in (-1, 1):
                ideal = Fraction(axis) + sign * radius
                actual = Fraction(axis + sign * geometry.radius)
                if (abs(ideal) > limit or actual == Fraction(axis) or abs(actual - ideal) > tolerance):
                    raise ValueError("圆的实际轴向边界失精、塌缩或越界。")


def _validate_selection(context):
    if context.selection:
        hidden = {layer.name.casefold() for layer in context.drawing.layers if not layer.visible}
        live = {entity.id for entity in context.drawing.entities if entity.layer.casefold() not in hidden}
        if not set(context.selection) <= live:
            raise WorkbenchError("INVALID_DRAWING_BATCH_SOURCE", "旧选区不能原样保留，未预览或提交。")


def _stage(commands, context, items):
    if type(items) is not list or not 1 <= len(items) <= MAX_ITEMS:
        raise WorkbenchError("INVALID_DRAWING_BATCH", f"须提交 1 至 {MAX_ITEMS} 项按序绘制参数。")
    if len(context.drawing.entities) > edit_transaction.MAX_DOCUMENT_ENTITIES - len(items):
        raise WorkbenchError("DRAWING_BATCH_LIMIT", "图纸对象数超出批绘制入口预算。")
    _validate_selection(context)
    used = {entity.id for entity in context.drawing.entities}
    staged = []
    vertices = 0
    for index, item in enumerate(items):
        try:
            geometry = _geometry(item)
            _validate_geometry(geometry)
            vertices += len(geometry.vertices) if isinstance(geometry, Polyline) else (len(geometry.points) if isinstance(geometry, CurveChain) else 1)
            if vertices > 8192:
                raise ValueError("同批几何超过 8192 个控制点，请拆分成多次明确的绘制。")
            name = item["layer"]
            if type(name) is not str or not 1 <= len(name) <= selection_candidates.MAX_LAYER_CHARS or not name.strip():
                raise ValueError("须明确给出现有的图层名称。")
        except (TypeError, ValueError, OverflowError) as error:
            raise WorkbenchError("INVALID_DRAWING_BATCH", f"第 {index + 1} 项：{error}") from error
        try:
            layer = commands._target_layer(context.document, name)
        except WorkbenchError as error:
            raise WorkbenchError(error.code, f"第 {index + 1} 项：图层 {name} 不存在、隐藏或锁定。") from error
        identifier = uuid4().hex
        if identifier in used:
            raise WorkbenchError("DRAWING_BATCH_ID_COLLISION", "生成的对象 ID 与本工程冲突，整批未预览。")
        used.add(identifier)
        staged.append(Entity(identifier, geometry, layer.name))
    return tuple(staged)


class Workflow:
    def __init__(self, *, scope=SCOPE):
        self._scope = scope
        self._preview = None
        self._receipt = None
        self._checking = None
        self._generation = 0

    def discard_preview(self):
        self._generation += 1
        self._preview = None

    def preview_current(self, doc, key, digest):
        p = self._preview
        return (p is not None and (p.id, p.digest) == (key, digest)
                and p.context.current(doc) and monotonic() < p.expires_at)

    def dismiss(self, key, digest):
        # A form may be hidden while a confirmation is still rechecking. Revoke
        # only its own ticket, never a newer caller's. Already committed edits stand.
        p = self._preview if self._preview is not None else self._checking
        if p is not None and (p.id, p.digest) == (key, digest):
            self.discard_preview()

    def invalidate(self, doc):
        if self._preview is not None and (not self._preview.context.current(doc)
                                          or monotonic() >= self._preview.expires_at):
            self._preview = None
        if self._receipt is not None and not self._receipt.context.current(doc):
            self._receipt = None

    def _require(self, commands, context, generation):
        if not context.current(commands.document):
            raise WorkbenchError("STALE_DRAWING_BATCH", "工程、图纸或选区已经改变，请重新预览。")
        if generation != self._generation:
            raise WorkbenchError("DRAWING_BATCH_PREVIEW_UNAVAILABLE", "本次绘制预览已被另一份请求替换。")

    def preview(self, commands, items, document_id, expected_revision, *, source_task=None):
        doc = commands._write_guard(document_id, expected_revision)
        context = _Context.capture(doc)
        self._generation += 1
        generation = self._generation
        self._preview = None
        staged = _stage(commands, context, items)
        body = _plan_body(self._scope, context, staged, source_task)
        identifier = uuid4().hex
        digest = canonical_digest(body | {"preview_id": identifier})
        self._require(commands, context, generation)
        self._preview = _Preview(identifier, digest, context, staged,
                                 monotonic() + edit_transaction.TICKET_SECONDS, source_task)
        return body | {"preview_id": identifier, "plan_hash": digest, "confirmation_required": True,
                       "expires_in_seconds": edit_transaction.TICKET_SECONDS}

    def confirm(self, commands, preview_id, plan_hash, document_id, expected_revision, expected_selection_epoch, confirmed):
        _confirm_inputs(preview_id, plan_hash, expected_selection_epoch)
        if type(confirmed) is not bool:
            raise WorkbenchError("INVALID_ARGUMENT", "confirmed 须为布尔值。")
        doc = commands._candidate_context(document_id, expected_revision, expected_selection_epoch)
        preview = self._preview
        if preview is None or preview.id != preview_id or monotonic() >= preview.expires_at:
            raise WorkbenchError("DRAWING_BATCH_PREVIEW_UNAVAILABLE", "绘制预览已过期、被替换或被消费。")
        if preview.digest != plan_hash or not preview.context.current(doc):
            raise WorkbenchError("PREVIEW_MISMATCH", "确认与已展示的绘制预览不符。")
        self._preview = None  # A matching decline and a matching confirmation both consume the ticket.
        if not confirmed:
            return {"scope": self._scope, **preview.context.report(), "plan_hash": preview.digest,
                    "applied": False, "readback_status": "cancelled"}
        self._generation += 1
        generation = self._generation
        self._checking = preview
        try:
            # Recheck the frozen geometry and current layer eligibility. No submitted
            # replacement geometry, paths or other action can ride on this approval.
            for entity in preview.entities:
                _validate_geometry(entity.geometry)
                commands._target_layer(doc, entity.layer)
            body = _plan_body(self._scope, preview.context, preview.entities, preview.source_task)
            if canonical_digest(body | {"preview_id": preview.id}) != preview.digest:
                raise WorkbenchError("PREVIEW_MISMATCH", "重核无法证明这是已审阅的同一批几何。")
            if monotonic() >= preview.expires_at:
                raise WorkbenchError("DRAWING_BATCH_PREVIEW_UNAVAILABLE", "绘制预览在确认期间过期。")
            self._require(commands, preview.context, generation)
        finally:
            if self._checking is preview:
                self._checking = None
        original = preview.context.drawing
        doc.edit(replace(original, entities=original.entities + preview.entities))
        committed = _Context.capture(doc)
        identifier = uuid4().hex
        digest = canonical_digest(_receipt_body(self._scope, preview, committed, preview.entities) | {"result_id": identifier})
        receipt = _Receipt(identifier, digest, preview, committed)
        self._receipt = receipt
        commands._changed()
        try:
            return self._read_current(commands, receipt)
        except WorkbenchError:
            if self._receipt is receipt:
                self._receipt = None
            return {"scope": self._scope, **committed.report(), "plan_hash": preview.digest,
                    "applied": True, "readback_status": "unavailable"}

    def _read_current(self, commands, receipt):
        if self._receipt is not receipt or not receipt.context.current(commands.document):
            raise WorkbenchError("DRAWING_BATCH_RESULT_UNAVAILABLE", "这次绘制定稿已不是当前工程结果。")
        document = commands.document
        original = receipt.preview.context.drawing
        n = len(original.entities)
        actual = document.drawing.entities[n:]
        if (document.drawing.entities[:n] != original.entities or actual != receipt.preview.entities
                or document.selection != receipt.preview.context.selection):
            raise WorkbenchError("DRAWING_BATCH_RESULT_UNAVAILABLE", "实际定稿与原图或已确认图元不符。")
        body = _receipt_body(self._scope, receipt.preview, receipt.context, actual) | {"result_id": receipt.id}
        if canonical_digest(body) != receipt.digest or not receipt.context.current(commands.document):
            raise WorkbenchError("DRAWING_BATCH_RESULT_UNAVAILABLE", "复核时结果已变化。")
        return body | {"result_hash": receipt.digest}

    def read(self, commands, result_id, result_hash, document_id, expected_revision, expected_selection_epoch):
        _confirm_inputs(result_id, result_hash, expected_selection_epoch)
        commands._candidate_context(document_id, expected_revision, expected_selection_epoch)
        receipt = self._receipt
        if receipt is None or (receipt.id, receipt.digest) != (result_id, result_hash):
            raise WorkbenchError("DRAWING_BATCH_RESULT_UNAVAILABLE", "没有与本次标识和摘要匹配的当前定稿。")
        return self._read_current(commands, receipt)
