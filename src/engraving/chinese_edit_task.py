"""S30: fixed Chinese task grammar and guarded local S28 → S29 handoff."""

from dataclasses import dataclass, replace
from fractions import Fraction
from re import compile, fullmatch
from time import monotonic
from uuid import uuid4

from . import edit_transaction, selection_candidates
from .cam import canonical_digest
from .document import CamOperation, Document, Drawing, WorkbenchError

TASK_MAX_CHARS = 3072
MAX_CLAUSES = edit_transaction.MAX_STEPS
_CANDIDATE_LIMIT = 24
_SCAN_WORK_LIMIT = 180_000
_RESOLUTION_SECONDS = 300
_VERSION = 1
_ENTITY_TYPES = {"直线": "LINE", "圆": "CIRCLE", "圆弧": "ARC", "多段线": "POLYLINE", "贝塞尔曲线": "BEZIERPATH"}
_ROLES = {"沿线": "on_line", "区域": "region", "外框": "outline", "忽略": "ignore"}
_NAME = r"[^「」；。]+"
_TARGET = rf"把(?:对象「(?P<entity_id>{_NAME})」|图层「(?P<layer>{_NAME})」的(?P<kind>{'|'.join(_ENTITY_TYPES)}))"
_DECIMAL = r"[+-]?(?:[0-9]{1,13}(?:\.[0-9]{1,12})?|\.[0-9]{1,12})"
_MOVE = compile(rf"{_TARGET}平移 *X *(?P<dx>{_DECIMAL}) *毫米 *， *Y *(?P<dy>{_DECIMAL}) *毫米")
_ROLE = compile(rf"{_TARGET}的轮廓角色(?:设为(?P<role>{'|'.join(_ROLES)})|清除)")


@dataclass(frozen=True, slots=True)
class Clause:
    query_parts: tuple[tuple[str, str], ...]
    operation: str
    argument: tuple[float, float] | str | None

    def query(self):
        return {"scope": "drawing", "layer_state": "all", **dict(self.query_parts)}

    def parameters(self):
        return {"delta_mm": list(self.argument)} if self.operation == "move_entities" else {"role": self.argument}

    def step(self, entity_id):
        if self.operation == "move_entities":
            return {"operation": self.operation, "entity_ids": [entity_id], **self.parameters()}
        return {"operation": self.operation, "assignments": [{"entity_id": entity_id, **self.parameters()}]}


@dataclass(frozen=True, slots=True)
class Context:
    document: Document
    drawing: Drawing
    revision: int
    selection_epoch: int

    @classmethod
    def capture(cls, doc):
        return cls(doc, doc.drawing, doc.revision, doc.selection_epoch)

    def matches(self, doc):
        return (self.document is doc and self.drawing is doc.drawing and self.revision == doc.revision
                and self.selection_epoch == doc.selection_epoch)

    def report(self):
        return {"document_id": self.document.id, "revision": self.revision, "selection_epoch": self.selection_epoch}


@dataclass(frozen=True, slots=True)
class IssuedResolution:
    context: Context
    digest: str
    expires_at: float


@dataclass(frozen=True, slots=True)
class TaskPreview:
    context: Context
    id: str
    digest: str
    edit_id: str
    edit_hash: str
    target_ids: tuple[str, ...]
    expected_entities_hash: str


@dataclass(frozen=True, slots=True)
class Receipt:
    id: str
    digest: str
    context: Context
    task_hash: str
    plan_hash: str
    changed: bool
    target_ids: tuple[str, ...]
    affected_ids: tuple[str, ...]
    stale: tuple[tuple[str, bool, tuple[str, ...]], ...]
    stale_plan_hashes: tuple[tuple[str, str], ...]
    expected_entities_hash: str


def _error(code, message):
    return WorkbenchError(code, message)


def _identifier(value):
    return type(value) is str and fullmatch(r"[0-9a-f]{32}", value) is not None


def _epoch(value):
    if type(value) is not int or value < 0:
        raise _error("INVALID_ARGUMENT", "需要原报告中的非负整数选区代数。")
    return value


def parse(task) -> tuple[Clause, ...]:
    if type(task) is not str or not 1 <= len(task) <= TASK_MAX_CHARS or not task.isprintable():
        raise _error("INVALID_CHINESE_TASK", "请用有限长度的一行中文任务，不能包含控制字符。")
    sentences = task.strip(" ").removesuffix("。").split("；")
    if not 1 <= len(sentences) <= MAX_CLAUSES:
        raise _error("INVALID_CHINESE_TASK", f"请用中文分号分隔 1 至 {MAX_CLAUSES} 个完整步骤。")
    result = []
    for index, sentence in enumerate(sentences):
        literal = sentence.strip(" ")
        move = _MOVE.fullmatch(literal)
        match = move or _ROLE.fullmatch(literal)
        if match is None:
            raise _error("INVALID_CHINESE_TASK", f"步骤 {index+1} 不是支持的完整句式，请明确对象、动作和两轴毫米量或角色。")
        fields = match.groupdict()
        key, layer = fields["entity_id"], fields["layer"]
        if key is not None and not selection_candidates.valid_id(key):
            raise _error("INVALID_CHINESE_TASK", f"步骤 {index+1} 需要完整、有效的对象 ID。")
        if layer is not None and (not layer.strip() or len(layer) > selection_candidates.MAX_LAYER_CHARS):
            raise _error("INVALID_CHINESE_TASK", f"步骤 {index+1} 的确切图层名无效。")
        query = (("entity_id", key),) if key is not None else (("layer", layer), ("entity_type", _ENTITY_TYPES[fields["kind"]]))
        if move:
            literal_delta = tuple(Fraction(fields[axis]) for axis in ("dx", "dy"))
            if any(abs(value) > edit_transaction.MAX_XY_MM for value in literal_delta):
                raise _error("INVALID_CHINESE_TASK", f"步骤 {index+1} 的毫米量超出本入口范围。")
            delta = tuple(map(float, literal_delta))
            if any(abs(Fraction(actual) - exact) > min(Fraction(1, 10**9), abs(exact) / 10**6)
                   for actual, exact in zip(delta, literal_delta, strict=True)):
                raise _error("INVALID_CHINESE_TASK", f"步骤 {index+1} 的毫米量不能在允许的误差内表示。")
            result.append(Clause(query, "move_entities", delta))
        else:
            result.append(Clause(query, "set_contour_roles", _ROLES[fields["role"]] if fields["role"] else None))
    return tuple(result)


def _candidate_status(snapshot):
    if snapshot["total"] == 0:
        return "missing"
    if snapshot["total"] > _CANDIDATE_LIMIT:
        return "too_many"
    if not snapshot["selectable_count"]:
        reasons = {row["blocked_reason"] for row in snapshot["candidates"]}
        if reasons == {"LAYER_LOCKED"}:
            return "locked"
        if reasons == {"LAYER_HIDDEN"}:
            return "hidden"
        return "not_selectable"
    return "unique" if snapshot["total"] == 1 else "ambiguous"


def _resolution(commands, task, clauses, context):
    if len(context.drawing.entities) * len({clause.query_parts for clause in clauses}) > _SCAN_WORK_LIMIT:
        raise _error("CHINESE_TASK_LIMIT", "候选检查总量超限，请减少步骤或使用明确 ID 的小批计划。")
    reports = []
    cache = {}
    for index, clause in enumerate(clauses):
        if clause.query_parts not in cache:
            query = clause.query()
            try:
                snapshot = commands._selection_candidates_snapshot(query, context.document.id, context.revision,
                                                                    expected_selection_epoch=context.selection_epoch)
            except WorkbenchError as error:
                if error.code != "UNKNOWN_LAYER":
                    raise
                row = {"status": "missing_layer", "query": query, "candidate_hash": None,
                       "candidate_count": 0, "selectable_count": 0, "candidates": [], "candidates_truncated": False}
            else:
                page = snapshot.page(0, _CANDIDATE_LIMIT)
                row = {"status": _candidate_status(page), "query": page["query"], "candidate_hash": page["candidate_hash"],
                       "candidate_count": page["total"], "selectable_count": page["selectable_count"],
                       "candidates": page["candidates"], "candidates_truncated": page["next_offset"] is not None}
            cache[clause.query_parts] = row
        row = cache[clause.query_parts]
        reports.append({"clause_index": index, "operation": clause.operation, "parameters": clause.parameters(), **row})
    statuses = {row["status"] for row in reports}
    status = "blocked" if statuses - {"unique", "ambiguous"} else "needs_selection" if "ambiguous" in statuses else "ready"
    contents = {"scope": "chinese_edit_task_resolution", "schema_version": _VERSION, **context.report(),
                "task": task, "units": "mm", "status": status, "clauses": reports,
                "selection_changed": False, "writes_files": False}
    return {**contents, "resolution_hash": canonical_digest(contents)}


def _steps(resolution, clauses, choices):
    if type(choices) is not list or len(choices) > MAX_CLAUSES:
        raise _error("INVALID_TASK_CHOICE", "需要明确的候选选择列表；无歧义时给空列表。")
    rows = resolution["clauses"]
    if resolution["status"] == "blocked":
        detail = "、".join(f"{row['clause_index']+1}:{row['status']}" for row in rows if row["status"] not in {"unique", "ambiguous"})
        raise _error("CHINESE_TASK_BLOCKED", f"任务没有完整可用的目标（步骤 {detail}）。")
    by_index = {}
    for choice in choices:
        if type(choice) is not dict or choice.keys() != {"clause_index", "entity_id"}:
            raise _error("INVALID_TASK_CHOICE", "每项选择须给原步骤编号和完整对象 ID。")
        i, key = choice["clause_index"], choice["entity_id"]
        if (type(i) is not int or not 0 <= i < len(rows) or i in by_index
                or rows[i]["status"] != "ambiguous" or not selection_candidates.valid_id(key)):
            raise _error("INVALID_TASK_CHOICE", "仅可为每个歧义步骤明确选一次，不能替换唯一目标。")
        selected = next((r for r in rows[i]["candidates"] if r["entity_id"] == key), None)
        if selected is None:
            raise _error("NOT_TASK_CANDIDATE", f"步骤 {i+1}：指定 ID 不在该步骤的真实候选中。")
        if not selected["selectable"]:
            raise _error("LAYER_NOT_EDITABLE", f"步骤 {i+1}：指定候选不可编辑（{selected['blocked_reason']}）。")
        by_index[i] = key
    if missing := [row["clause_index"]+1 for row in rows if row["status"] == "ambiguous" and row["clause_index"] not in by_index]:
        raise _error("TASK_CHOICE_REQUIRED", "请按候选列表明确选择步骤 " + "、".join(map(str, missing)) + " 的对象。")
    targets = [{"clause_index": i, "entity_id": by_index[i] if i in by_index else row["candidates"][0]["entity_id"],
                "selection_source": "explicit_choice" if i in by_index else "unique_explicit_selector"} for i, row in enumerate(rows)]
    return [clause.step(row["entity_id"]) for clause, row in zip(clauses, targets, strict=True)], targets


def _expected_entities_hash(preview):
    expected = {effect["entity_id"]: effect["after"] for step in preview["steps"] for effect in step["effects"]}
    return canonical_digest(expected)


def _readback(commands, entry):
    doc = entry.context.document
    roles = dict(doc.drawing.contour_roles)
    entities = []
    witnessed = {}
    for key in entry.target_ids:
        live = commands.get_entity(doc.id, key)
        # Keep style/layer in the readback, but compare the exact S29 evidence schema.
        geometry = {name: value for name, value in live.items() if name not in {"id", "layer", "color"}}
        state = {"geometry": geometry, "bounds_mm": commands.measure_bounds(doc.id, [key])["bounds"], "role": roles.get(key)}
        witnessed[key] = state
        entities.append({"entity_id": key, "layer": live["layer"], "color": live["color"], **state})
    if canonical_digest(witnessed) != entry.expected_entities_hash:
        raise _error("TASK_READBACK_MISMATCH", "原图实际对象和已审阅的结果不一致。")
    stale = []
    if entry.stale:
        by_id = {row.id: row for row in doc.drawing.cam_operations if isinstance(row, CamOperation)}
        index = {row.id: row for row in doc.drawing.entities}
        for key, enabled, reasons in entry.stale:
            operation = by_id.get(key)
            if operation is None:
                raise _error("TASK_READBACK_MISMATCH", "原工序已经不在当前工程。")
            state, _ = commands._cam_entry(doc, operation, index=index, roles=roles)
            if (not state["stale"] or state["enabled"] != enabled or tuple(state["stale_reasons"]) != reasons):
                raise _error("TASK_READBACK_MISMATCH", "真实工序状态与本次确认报告不一致。")
            stale.append({name: state[name] for name in ("operation_id", "kind", "enabled", "stale", "stale_reasons", "dependency_status")})
    plan_evidence = {}
    if entry.stale_plan_hashes:
        live = edit_transaction.stale_project_plans(commands)
        plans = []
        for kind, digest in entry.stale_plan_hashes:
            if kind not in live or canonical_digest(live[kind]) != digest:
                raise _error("TASK_READBACK_MISMATCH", "实际离线方案或失效原因与本次确认报告不一致。")
            plans.append(live[kind])
        plan_evidence["newly_stale_project_plans"] = plans
    return {"scope": "chinese_edit_task_result", "schema_version": _VERSION, **entry.context.report(),
            "status": "applied" if entry.changed else "no_change", "changed": entry.changed,
            "readback_status": "current", "task_hash": entry.task_hash, "plan_hash": entry.plan_hash,
            "units": "mm", "affected_entity_ids": list(entry.affected_ids), "entities": entities,
            "newly_stale_operations": stale, **plan_evidence, "writes_files": False}


class Workflow:
    """Only local metadata; all edits/undo are performed solely by the shared S29 command."""

    def __init__(self):
        self.resolution: IssuedResolution | None = None
        self.preview: TaskPreview | None = None
        self.confirming: TaskPreview | None = None
        self.receipt: Receipt | None = None
        self._resolution_generation = 0
        self._confirmation_generation = 0

    def invalidate(self, doc):
        for attr in ("resolution", "preview", "receipt"):
            entry = getattr(self, attr)
            if entry is not None and not entry.context.matches(doc):
                setattr(self, attr, None)

    def _retire_preview(self, commands):
        # A fresh successful Chinese resolution supersedes our unfinished intent,
        # but an independent S29 caller may already own another ticket.
        for attr in ("preview", "confirming"):
            current = getattr(self, attr)
            if current is not None:
                commands._dismiss_edit_transaction_preview(current.edit_id, current.edit_hash)
                setattr(self, attr, None)

    def dismiss_preview(self, commands, preview_id, task_hash):
        """Retire only the desktop owner's exact S30 and corresponding S29 approval."""
        for attr in ("preview", "confirming"):
            current = getattr(self, attr)
            if current is not None and (current.id, current.digest) == (preview_id, task_hash):
                commands._dismiss_edit_transaction_preview(current.edit_id, current.edit_hash)
                setattr(self, attr, None)

    def preview_is_current(self, commands, preview_id, task_hash):
        current = self.preview
        return (current is not None and (current.id, current.digest) == (preview_id, task_hash)
                and current.context.matches(commands.document)
                and commands._edit_transaction_preview_is_current(current.edit_id, current.edit_hash,
                    current.context.document.id, current.context.revision, current.context.selection_epoch))

    def resolution_is_current(self, commands, resolution_hash):
        current = self.resolution
        return (current is not None and current.digest == resolution_hash
                and current.context.matches(commands.document) and monotonic() < current.expires_at)

    def result_is_current(self, commands, result_id, result_hash):
        current = self.receipt
        return (current is not None and (current.id, current.digest) == (result_id, result_hash)
                and current.context.matches(commands.document))

    @staticmethod
    def _check(commands, context):
        doc = commands._candidate_context(context.document.id, context.revision, context.selection_epoch)
        if not context.matches(doc):
            raise _error("STALE_DOCUMENT", "原任务的工程内容已不再是该快照。")

    def resolve(self, commands, task, document_id, expected_revision):
        context = Context.capture(commands._candidate_context(document_id, expected_revision))
        clauses = parse(task)
        self._resolution_generation += 1
        generation = self._resolution_generation
        resolved = _resolution(commands, task, clauses, context)
        self._check(commands, context)
        if generation != self._resolution_generation:
            raise _error("TASK_RESOLUTION_UNAVAILABLE", "已有更新的中文候选报告，不能回到此前解析。")
        self._retire_preview(commands)
        self.resolution = IssuedResolution(context, resolved["resolution_hash"], monotonic() + _RESOLUTION_SECONDS)
        return resolved

    def prepare(self, commands, task, resolution_hash, document_id, expected_revision, expected_selection_epoch, choices):
        context = Context.capture(commands._candidate_context(document_id, expected_revision, _epoch(expected_selection_epoch)))
        if not selection_candidates.valid_hash(resolution_hash):
            raise _error("INVALID_ARGUMENT", "需要本次候选报告的有效摘要。")
        issued = self.resolution
        if issued is None or not issued.context.matches(context.document) or monotonic() >= issued.expires_at:
            raise _error("TASK_RESOLUTION_UNAVAILABLE", "此工作台未给出当前候选报告，或报告已过期。")
        if issued.digest != resolution_hash:
            raise _error("TASK_RESOLUTION_MISMATCH", "需使用此工作台最近一次发布的原候选摘要。")
        clauses = parse(task)
        result = _resolution(commands, task, clauses, context)
        if result["resolution_hash"] != resolution_hash:
            raise _error("TASK_RESOLUTION_MISMATCH", "原句、顺序或真实候选与原报告不一致。")
        steps, targets = _steps(result, clauses, choices)
        self._check(commands, context)
        if self.resolution is not issued or monotonic() >= issued.expires_at:
            raise _error("TASK_RESOLUTION_UNAVAILABLE", "解析报告已被替换或过期，请重新审阅。")
        review = commands.preview_edit_transaction(steps, document_id, expected_revision)
        inner_key = review["preview_id"], review["plan_hash"]
        try:
            self._check(commands, context)
            if self.resolution is not issued or monotonic() >= issued.expires_at:
                raise _error("TASK_RESOLUTION_UNAVAILABLE", "候选报告在试算时被替换或过期。")
            if not commands._edit_transaction_preview_is_current(*inner_key, document_id, expected_revision, expected_selection_epoch):
                raise _error("TASK_PREVIEW_UNAVAILABLE", "该事务已被更新的编辑预览替代。")
            public = {"scope": "chinese_edit_task_preview", "schema_version": _VERSION, **context.report(),
                      "resolution_hash": resolution_hash, "resolved_targets": targets, "confirmation_required": True,
                      "writes_files": False, "plan_hash": inner_key[1],
                      "edit_preview": {k: v for k, v in review.items() if k != "preview_id"}}
            key = uuid4().hex
            digest = canonical_digest(public)
            self.preview = TaskPreview(context, key, digest, *inner_key, tuple(review["targeted_entity_ids"]),
                                       _expected_entities_hash(review))
            return {**public, "task_preview_id": key, "task_hash": digest}
        except WorkbenchError:
            commands._dismiss_edit_transaction_preview(*inner_key)
            raise

    def confirm(self, commands, task_preview_id, task_hash, document_id, expected_revision, expected_selection_epoch, confirmed):
        if type(confirmed) is not bool:
            raise _error("INVALID_ARGUMENT", "confirmed 必须是布尔值。")
        if not confirmed:
            raise _error("CONFIRMATION_REQUIRED", "只有操作者审阅并明确同意后才能确认任务。")
        if not _identifier(task_preview_id) or not selection_candidates.valid_hash(task_hash):
            raise _error("INVALID_ARGUMENT", "需要同一中文任务试算的标识和摘要。")
        doc = commands._candidate_context(document_id, expected_revision, _epoch(expected_selection_epoch))
        preview = self.preview
        if preview is None or preview.id != task_preview_id or not preview.context.matches(doc):
            raise _error("TASK_PREVIEW_UNAVAILABLE", "没有当前可确认的中文任务试算，或已使用。")
        if preview.digest != task_hash:
            raise _error("TASK_PREVIEW_MISMATCH", "确认摘要与这次任务试算不一致。")
        self.preview = None
        if not commands._edit_transaction_preview_is_current(preview.edit_id, preview.edit_hash, document_id,
                                                             expected_revision, expected_selection_epoch):
            raise _error("TASK_PREVIEW_UNAVAILABLE", "底层编辑试算已过期或被另一份编辑试算替换。")
        self._confirmation_generation += 1
        generation = self._confirmation_generation
        self.confirming = preview
        try:
            answer = commands.confirm_edit_transaction(preview.edit_id, preview.edit_hash, document_id,
                                                       expected_revision, expected_selection_epoch, confirmed=True)
        finally:
            if self.confirming is preview:
                self.confirming = None
        # At this point S29 reported a real edit (or a no-op). If an observer
        # advanced the document during refresh, never label that other state our result.
        try:
            context = Context(doc, commands.document.drawing, answer["revision"], answer["selection_epoch"])
            self._check(commands, context)
            if generation != self._confirmation_generation:
                raise _error("TASK_RESULT_UNAVAILABLE", "有更新的任务结果接管了当前读回。")
            pending = Receipt(uuid4().hex, "", context, task_hash, answer["plan_hash"], answer["changed"], preview.target_ids,
                              tuple(answer["affected_entity_ids"]), tuple((row["operation_id"], row["enabled"], tuple(row["stale_reasons"]))
                              for row in answer["newly_stale_operations"]),
                              tuple((row["kind"], canonical_digest(row)) for row in answer.get("newly_stale_project_plans", ())),
                              preview.expected_entities_hash)
            report = _readback(commands, pending)
            self._check(commands, context)
            if generation != self._confirmation_generation:
                raise _error("TASK_RESULT_UNAVAILABLE", "有更新的任务结果接管了当前读回。")
        except WorkbenchError as error:
            return {**{key: value for key, value in answer.items()
                       if key not in ("newly_stale_operations", "newly_stale_project_plans")},
                    "scope": "chinese_edit_task_result", "schema_version": _VERSION, "task_hash": task_hash, "units": "mm",
                    "status": "applied" if answer["changed"] else "no_change", "readback_status": "unavailable",
                    "result_id": None, "result_hash": None, "writes_files": False,
                    "readback_error": {"code": error.code, "message": str(error)}}
        self.receipt = replace(pending, digest=canonical_digest(report))
        return {**report, "result_id": self.receipt.id, "result_hash": self.receipt.digest}

    def read(self, commands, result_id, result_hash, document_id, expected_revision, expected_selection_epoch):
        if not _identifier(result_id) or not selection_candidates.valid_hash(result_hash):
            raise _error("INVALID_ARGUMENT", "需要这一次真实读回的标识和摘要。")
        doc = commands._candidate_context(document_id, expected_revision, _epoch(expected_selection_epoch))
        entry = self.receipt
        if entry is None or entry.id != result_id or not entry.context.matches(doc):
            raise _error("TASK_RESULT_UNAVAILABLE", "找不到该任务在当前工程和版本的原读回。")
        if entry.digest != result_hash:
            raise _error("TASK_RESULT_MISMATCH", "确认结果摘要与这一次实际读回不一致。")
        report = _readback(commands, entry)
        self._check(commands, entry.context)
        if self.receipt is not entry or canonical_digest(report) != result_hash:
            raise _error("TASK_RESULT_MISMATCH", "当前读回与本次确证结果不一致。")
        return {**report, "result_id": entry.id, "result_hash": result_hash}
