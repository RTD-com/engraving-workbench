"""S30 receipt → verified S18 offline pair → optional confirmed v19 declaration."""

from dataclasses import dataclass
import json

from . import cam, chinese_edit_task, convex_line_contour_toolpath, engraving_intent, engraving_recipe, selection_candidates
from .engraving_recipe_pair_preset import project_plan_name
from .document import WorkbenchError

HANDOFF_SCOPE = "chinese_edit_engraving_pair_handoff"
PREVIEW_SCOPE = "chinese_edit_engraving_pair_preview"
CONFIRM_SCOPE = "chinese_edit_engraving_pair_plan_confirmation"
_SCHEMA = 1
_SPLIT = engraving_recipe.SPLIT_CONVEX_PAIR_KIND
_MAX_TRACE_SOURCES = min(48, engraving_intent.MAX_ASSIGNMENTS - convex_line_contour_toolpath.MAX_EDGES)
_ARGS = {"kind", "recipe"}
_HANDOFF_FIELDS = {"assignments", "operations", "draft_hash", "document_id", "expected_revision"}


def _invalid(message):
    raise WorkbenchError("INVALID_CHINESE_ENGRAVING_PAIR", message)


def _declaration(commands, doc, spec, result):
    if type(spec) is not dict or spec.keys() != {"operations"}:
        _invalid("只接受一道沿线、一道原 LINE 斜凸无岛清料的有序声明。")
    operations = spec["operations"]
    if type(operations) is not list or len(operations) != 2:
        _invalid("须明确按序声明两道，不自动添加道。")
    receipt_entities = tuple(row["entity_id"] for row in result["entities"])
    receipt_indices = {key: i for i, key in enumerate(receipt_entities)}
    affected = set(result["affected_entity_ids"])
    if not affected or result["status"] != "applied" or result["changed"] is not True:
        raise WorkbenchError("CHINESE_ENGRAVING_EDIT_REQUIRED", "必须先明确确认实际改变了图纸的中文编辑。")
    kinds, used, assignments, requests, binding = set(), set(), [], [], []
    for lane in operations:
        if type(lane) is not dict or type(lane.get("kind")) is not str:
            _invalid("每道须明确声明 kind、原来源和独立 recipe。")
        kind = lane["kind"]
        if kind in kinds or kind not in ("on_line", _SPLIT):
            _invalid("只能各声明一道沿线、一道原 LINE 斜凸无岛清料，不支持其他种类。")
        kinds.add(kind)
        split = kind == _SPLIT
        field, role = ("edges", "pocket") if split else ("sources", "on_line")
        if lane.keys() != _ARGS | {field}:
            _invalid("沿线只接受 kind/sources/recipe，区域只接受 kind/edges/recipe。")
        sources, recipe = lane[field], lane["recipe"]
        if type(recipe) is not dict or "entity_ids" in recipe:
            _invalid("recipe 声明独立工艺，实体只能从本次明确的来源绑定获取。")
        if type(sources) is not list or not ((3 <= len(sources) <= convex_line_contour_toolpath.MAX_EDGES) if split
                                             else (1 <= len(sources) <= _MAX_TRACE_SOURCES)):
            _invalid(f"沿线须明确给 1–{_MAX_TRACE_SOURCES} 个来源；区域须明确给 3–16 条有序原 LINE。")
        refs, ids, edges = [], [], []
        for source in sources:
            if type(source) is not dict:
                _invalid("每个来源须明确给本次结果行号或完整稳定 ID。")
            extra = {"reverse"} if split else set()
            if source.keys() == {"result_entity_index"} | extra:
                index = source["result_entity_index"]
                if type(index) is not int or not 0 <= index < len(receipt_entities):
                    _invalid("结果行号须在这一次确认读回的 entities 列表内，从 0 开始。")
                key = receipt_entities[index]
            elif source.keys() == {"entity_id"} | extra and selection_candidates.valid_id(source["entity_id"]):
                key = source["entity_id"]
                if key in receipt_indices:
                    _invalid("本次已核读回中的对象请用其结果行号，直接 ID 仅用于明确补充的原图对象。")
                index = None
            else:
                _invalid("只接受明确结果行号或补充原图 ID；每条区域 LINE 另须指定 reverse。")
            if key in used or (split and type(source["reverse"]) is not bool):
                _invalid("同一稳定 ID 只能用于一道一次，reverse 必须是布尔值。")
            used.add(key)
            ids.append(key)
            assignments.append({"entity_id": key, "role": role, "endpoint_intent": "keep"})
            refs.append({"entity_id": key, "result_entity_index": index, "changed_in_result": key in affected,
                         "draft_role": role, "endpoint_intent": "keep"} |
                        ({"reverse": source["reverse"]} if split else {}))
            if split:
                edges.append({"entity_id": key, "reverse": source["reverse"]})
        requests.append({"kind": kind, "recipe": recipe, "edges": edges} if split
                        else {"kind": kind, "recipe": recipe | {"entity_ids": ids}})
        binding.append((refs, ids))
    if not used.intersection(affected):
        raise WorkbenchError("CHINESE_ENGRAVING_EDIT_REQUIRED", "至少一个明确来源须是这一次实际改变的对象。")

    # Confirm exact native existence and visibility. Eligibility, original
    # role conflicts, closure and all process settings remain the S18 verifier's work.
    found = {row.id: row for row in commands._cam_entities(doc, [item["entity_id"] for item in assignments])}
    commands._require_editable(doc, list(found.values()))
    stored = dict(doc.drawing.contour_roles)
    for refs, ids in binding:
        for row, key in zip(refs, ids, strict=True):
            entity = found[key]
            row.update(layer=entity.layer, stored_contour_role=stored.get(key),
                       source_geometry_hash=cam.geometry_fingerprint([entity]))
    return assignments, requests, binding


class _Current:
    def __init__(self, commands, result_id, result_hash, document_id, expected_revision, expected_selection_epoch):
        self.commands = commands
        self.result_id, self.result_hash = result_id, result_hash
        self.context = chinese_edit_task.Context.capture(commands._candidate_context(
            document_id, expected_revision, chinese_edit_task._epoch(expected_selection_epoch)))
        self.guard = {"document_id": document_id, "expected_revision": expected_revision}
        self.result = commands.read_chinese_edit_result(result_id, result_hash, **self.guard,
                                                       expected_selection_epoch=expected_selection_epoch)
        self.require()

    def require(self):
        commands, context = self.commands, self.context
        chinese_edit_task.Workflow._check(commands, context)
        if not commands._chinese_edit_result_is_current(self.result_id, self.result_hash):
            raise WorkbenchError("TASK_RESULT_UNAVAILABLE", "原 S30 定稿已替换，不能继续两道交接。")

    def identity(self):
        return {"schema_version": _SCHEMA, **self.context.report(),
                "result_id": self.result_id, "result_hash": self.result_hash, "units": "mm"}


def _prepare(commands, current, spec):
    # Bound and detach the declared input before any S18 review, including
    # independent stock/tool/frame and their provenance.
    commands._engraving_recipe_pair_handoff_json(spec)
    assignments, requests, binding = _declaration(commands, current.context.document, spec, current.result)
    declaration = json.loads(commands._engraving_recipe_pair_handoff_json({
        "assignments": assignments, "operations": requests, "binding": binding,
    }))
    assignments, requests, binding = (declaration[key] for key in ("assignments", "operations", "binding"))
    checked = commands.prepare_engraving_recipe_pair(assignments, requests, **current.guard)
    current.require()
    if (type(checked) is not dict or checked.get("scope") != "offline_engraving_recipe_pair_handoff"
            or checked.get("document_id") != current.guard["document_id"]
            or checked.get("revision") != current.guard["expected_revision"]
            or checked.get("status") not in ("ready_for_preview", "blocked", "incomplete")
            or type(checked.get("operations")) is not list or len(checked["operations"]) != 2
            or any(checked.get(key) is not False for key in ("toolpath_generated", "machine_ready", "writes_files",
                                                            "supports_save", "supports_export"))):
        raise WorkbenchError("PREVIEW_MISMATCH", "S18 没有返回当前工程的完整只读配方核对。")
    handoff = checked.get("handoff")
    status = checked["status"]
    if handoff is not None:
        if (status != "ready_for_preview" or type(handoff) is not dict or handoff.keys() != _HANDOFF_FIELDS
                or handoff["assignments"] != assignments
                or any(handoff[key] != value for key, value in current.guard.items())
                or type(handoff["operations"]) is not list or len(handoff["operations"]) != 2
                or any(type(actual) is not dict or any(actual.get(key) != value for key, value in request.items())
                       for actual, request in zip(handoff["operations"], requests, strict=True))):
            raise WorkbenchError("PREVIEW_MISMATCH", "S18 交接与当前定稿的显式来源或配方不符。")
        commands._check_engraving_recipe_pair_requests(handoff["operations"], allow_split_convex=True)
    elif status == "ready_for_preview":
        raise WorkbenchError("PREVIEW_MISMATCH", "S18 未返回完整的已核两道交接。")
    lanes = []
    for index, ((refs, ids), request, review) in enumerate(zip(binding, requests, checked["operations"], strict=True)):
        if (type(review) is not dict or review.get("operation_index") != index or review.get("kind") != request["kind"]
                or ("entity_ids" in review and review["entity_ids"] != ids)
                or (handoff is not None and (review["status"] != "ready_for_preview" or review["missing_fields"]))):
            raise WorkbenchError("PREVIEW_MISMATCH", "S18 道序或原对象核对不符。")
        lanes.append({**{key: review[key] for key in ("operation_index", "kind", "status", "missing_fields", "issues")},
                      "sources": refs, "recipe": {k: v for k, v in request["recipe"].items() if k != "entity_ids"}})
    identity = {"scope": HANDOFF_SCOPE, **current.identity(), "status": status, "operations": lanes,
                "toolpath_generated": False, "machine_ready": False, "writes_files": False,
                "supports_save": False, "supports_export": False}
    digest = None if handoff is None else cam.canonical_digest(identity | {"s18_handoff": handoff})
    return identity | {"handoff_hash": digest}, handoff


def prepare(commands, result_id, result_hash, spec, document_id, expected_revision, expected_selection_epoch):
    current = _Current(commands, result_id, result_hash, document_id, expected_revision, expected_selection_epoch)
    review, _ = _prepare(commands, current, spec)
    current.require()
    return review


@dataclass(frozen=True, slots=True)
class _Snapshot:
    current: _Current
    pair: tuple
    handoff: dict
    identity: dict
    digest: str

    def page(self, operation_index, offset, limit, review_hash):
        commands = self.current.commands
        commands._guard_engraving_recipe_pair_page(operation_index, offset, limit, review_hash)
        self.current.require()
        if review_hash is not None and review_hash != self.digest:
            raise WorkbenchError("PREVIEW_MISMATCH", "续页须用同一个 S30 定稿与完整实际两道相绑定的复核摘要。")
        _, summary = self.pair
        projection = commands._page_engraving_recipe_pair(self.pair, operation_index, offset, limit,
                                                          self.identity["source_pair_hash"])
        if (projection.get("batch_hash") != self.identity["source_pair_hash"]
                or projection.get("operations") != summary["operations"]
                or projection.get("page", {}).get("operation_index") != operation_index
                or projection["page"].get("offset") != offset):
            raise WorkbenchError("PREVIEW_MISMATCH", "动作页不属于本次明确所选的独立工序与整组。")
        self.current.require()
        return self.identity | {"review_hash": self.digest, "toolpath_generated": True, **{key: projection[key] for key in
                               ("step_count", "operations", "same_declared_context", "page")},
                               "machine_ready": False, "writes_files": False, "supports_save": False,
                               "supports_export": False, "inter_operation_motions_generated": False}


def snapshot(commands, result_id, result_hash, spec, handoff_hash, document_id, expected_revision, expected_selection_epoch):
    if not selection_candidates.valid_hash(handoff_hash):
        _invalid("须给同一次原定稿的完整两道交接摘要。")
    current = _Current(commands, result_id, result_hash, document_id, expected_revision, expected_selection_epoch)
    reviewed, handoff = _prepare(commands, current, spec)
    if handoff is None:
        raise WorkbenchError("CHINESE_ENGRAVING_HANDOFF_BLOCKED", "原定稿两道交接未完整通过，不计算任何道。")
    if reviewed["handoff_hash"] != handoff_hash:
        raise WorkbenchError("PREVIEW_MISMATCH", "原 S30 定稿、明确道序、来源或独立配方已变化，须重新审阅。")

    paths, summary = commands._engraving_recipe_pair_snapshot(**handoff)
    current.require()
    # The shared pager verifies both typed models and all witnesses before any page.
    if (summary.get("draft_hash") != handoff["draft_hash"]
            or summary.get("document_id") != document_id or summary.get("revision") != expected_revision
            or len(summary.get("operations", ())) != 2
            or any(summary.get(key) is not False for key in ("machine_ready", "supports_save", "supports_export",
                                                            "inter_operation_motions_generated"))):
        raise WorkbenchError("PREVIEW_MISMATCH", "两道离线结果不属于此次当前 S30／S18 交接。")
    for result, raw, lane in zip(summary["operations"], handoff["operations"], reviewed["operations"], strict=True):
        if (result.get("kind") != raw["kind"] or result.get("recipe_hash") != raw["recipe_hash"]
                or result.get("entity_ids") != [row["entity_id"] for row in lane["sources"]]
                or any(result.get(key) != raw["recipe"][key] for key in ("frame", "tool", "stock"))
                or (raw["kind"] == _SPLIT and result.get("region_hash") != raw["region_hash"])):
            raise WorkbenchError("PREVIEW_MISMATCH", "实际道序、来源或配方与当前 S30 确证交接不符。")
    identity = {"scope": PREVIEW_SCOPE, **current.identity(), "handoff_hash": handoff_hash,
                "source_pair_hash": summary["batch_hash"]}
    return _Snapshot(current, (paths, summary), handoff, identity, cam.canonical_digest(identity))


def preview(commands, result_id, result_hash, spec, handoff_hash, document_id, expected_revision,
            expected_selection_epoch, operation_index, offset, limit, review_hash):
    if not selection_candidates.valid_hash(handoff_hash):
        _invalid("须给同一次原定稿的完整两道交接摘要。")
    commands._guard_engraving_recipe_pair_page(operation_index, offset, limit, review_hash)
    frozen = snapshot(commands, result_id, result_hash, spec, handoff_hash, document_id, expected_revision,
                      expected_selection_epoch)
    return frozen.page(operation_index, offset, limit, review_hash)


def confirm_plan(commands, name, result_id, result_hash, spec, handoff_hash, review_hash, document_id, expected_revision,
                 expected_selection_epoch, *, confirmed, expected_plan_id, expected_record_hash, view_current=None):
    def require_view():
        if view_current is not None and not view_current():
            raise WorkbenchError("STALE_PROJECT_RECIPE_PLAN_CONFIRMATION", "中文任务的存入确认已失效，未存入方案。")

    if confirmed is not True:
        raise WorkbenchError("PROJECT_RECIPE_PLAN_CONFIRMATION_REQUIRED", "须另行明确确认当前 S30 完整双道复核后才入档。")
    project_plan_name(name)
    require_view()
    if not selection_candidates.valid_hash(review_hash):
        _invalid("须提供本次 S30 两道实际试算的专用复核摘要，不接受底层交接或试算摘要。")
    frozen = snapshot(commands, result_id, result_hash, spec, handoff_hash, document_id, expected_revision,
                      expected_selection_epoch)
    if frozen.digest != review_hash:
        raise WorkbenchError("PREVIEW_MISMATCH", "S30 定稿、配方或实际两道的专用复核摘要不符，未存入任何声明。")
    # Only this local bridge sees its authentically rebuilt S18 handoff. Reuse
    # the v19 full-typed-path/evidence verifier and archive CAS even with a
    # computed snapshot; neither flattened paths nor a caller's hash suffice.
    def require_at_edit():
        require_view()
        frozen.current.require()

    result = commands._confirm_project_split_convex_recipe_pair_plan(
        name, frozen.handoff, frozen.identity["source_pair_hash"], document_id, expected_revision,
        confirmed=confirmed, expected_plan_id=expected_plan_id, expected_record_hash=expected_record_hash,
        offline_snapshot=frozen.pair, receipt_current=require_at_edit,
    )
    # The revision in the v19 response is the committed revision. The S30
    # identity is useful to the caller, but is not persisted with the record.
    return result | {"confirmation_scope": CONFIRM_SCOPE, "confirmed_review_hash": review_hash,
                     "source_result_id": result_id, "source_revision": expected_revision}
