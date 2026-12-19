"""One explicitly confirmed R12 original-stroke declaration, never cached motion."""

from dataclasses import replace
from hashlib import sha256
import json
from uuid import uuid4

from . import cam, convex_line_contour_plan, r12_source_index, toolpath_model, toolpath_preview
from .document import SavedR12TracePlan, WorkbenchError

SCOPE = "offline_project_r12_trace_plan"
REVIEW_SCOPE = "offline_project_r12_trace_plan_review"
VERSION = 1
NAME_LIMIT = convex_line_contour_plan.NAME_LIMIT
_RECORD_FIELDS = {"id", "name", "recipe", "r12_source", "record_hash"}
_SOURCE_FIELDS = {"source_id", "source_sha256", "authenticated", "ordinal_basis", "index_sha256", "members"}
_MEMBER_FIELDS = {"ordinal", "original_type", "entity_id", "geometry_sha256"}


def _json(data):
    return json.dumps(data, ensure_ascii=False, allow_nan=False, sort_keys=True, separators=(",", ":"))


def _digest(body):
    return cam.canonical_digest({"scope": SCOPE, "schema_version": VERSION, **body})


def _invalid(message):
    return WorkbenchError("INVALID_PROJECT_R12_TRACE_PLAN", message)


def _name(name):
    try:
        return convex_line_contour_plan.plan_name(name)
    except WorkbenchError as error:
        raise WorkbenchError("INVALID_ARGUMENT", "原序沿线方案需有 1 至 80 字的明确名称，不含路径字符或首尾空格。") from error


def _valid_evidence(evidence):
    if (type(evidence) is not dict or evidence.keys() != _SOURCE_FIELDS
            or not convex_line_contour_plan.valid_id(evidence["source_id"])
            or not all(convex_line_contour_plan.valid_hash(evidence[key])
                       for key in ("source_sha256", "index_sha256"))
            or evidence["authenticated"] is not False
            or evidence["ordinal_basis"] != "original_modelspace_1based"):
        return False
    rows = evidence["members"]
    if type(rows) is not list or not 1 <= len(rows) <= r12_source_index.MAX_ROLE_REVIEW_ROWS:
        return False
    return (all(type(row) is dict and row.keys() == _MEMBER_FIELDS
                and type(row["ordinal"]) is int and 1 <= row["ordinal"] <= r12_source_index.MAX_ROWS
                and row["original_type"] in ("LINE", "ARC", "POLYLINE")
                and convex_line_contour_plan.valid_id(row["entity_id"])
                and convex_line_contour_plan.valid_hash(row["geometry_sha256"]) for row in rows)
            and len({row["ordinal"] for row in rows}) == len(rows)
            and len({row["entity_id"] for row in rows}) == len(rows))


def read(record):
    if (type(record) is not dict or record.keys() != _RECORD_FIELDS
            or not convex_line_contour_plan.valid_id(record["id"])
            or not convex_line_contour_plan.valid_hash(record["record_hash"])):
        raise _invalid("原序沿线声明的字段、身份或记录摘要无效。")
    name = _name(record["name"])
    recipe, evidence = record["recipe"], record["r12_source"]
    if not _valid_evidence(evidence) or type(recipe) is not dict or recipe.keys() != {"spec", "setup", "intent"}:
        raise _invalid("只接受明确排序的 R12 原件证据及 S17 沿线参数和 S13 声明。")
    try:
        toolpath_preview.validate_r12_trace_spec(recipe["spec"], recipe["intent"])
        spec, setup = toolpath_preview.normalize_design_setup(recipe["spec"], recipe["setup"], recipe["intent"])
        canonical = _json({"spec": spec, "setup": setup, "intent": recipe["intent"]})
        if canonical != _json(recipe):
            raise _invalid("不补齐旧设置；保存的沿线配置须为规范值。")
        body = {key: value for key, value in record.items() if key != "record_hash"}
        if _digest(body) != record["record_hash"]:
            raise _invalid("记录摘要与来源、原件顺序或配置不符。")
    except (KeyError, ValueError, TypeError, OverflowError, RecursionError) as error:
        raise _invalid(f"原序沿线声明的配置无效：{error}") from error
    return SavedR12TracePlan(record["id"], name, canonical, _json(evidence), record["record_hash"])


def entry(plan):
    if type(plan) is not SavedR12TracePlan:
        raise _invalid("不是原序沿线声明。")
    record = {"id": plan.id, "name": plan.name, "recipe": json.loads(plan.recipe_json),
              "r12_source": json.loads(plan.source_json), "record_hash": plan.record_hash}
    if read(record) != plan:
        raise _invalid("工程原序沿线声明不是规范记录。")
    return record


def check_recorded_index(record, index):
    """Verify provenance, not current live geometry, so stale declarations can be reopened."""
    evidence = record["r12_source"]
    if (index is None or (index.source_id, index.source_sha256, index.wire()["index_sha256"])
            != (evidence["source_id"], evidence["source_sha256"], evidence["index_sha256"])):
        raise ValueError("声明的 R12 来源实例或摘要与工程原序索引不符。")
    for row in evidence["members"]:
        ordinal = row["ordinal"]
        if ordinal > len(index.entries):
            raise ValueError("声明的原序号不在工程原序索引内。")
        original = index.entries[ordinal - 1]
        if (original.ordinal, original.original_type, original.original_id, original.geometry_sha256) != (
                ordinal, row["original_type"], row["entity_id"], row["geometry_sha256"]):
            raise ValueError(f"声明的原件 #{ordinal} 与工程原序索引不符。")


def _inputs(record):
    evidence = record["r12_source"]
    return {"source_id": evidence["source_id"], "source_sha256": evidence["source_sha256"],
            "ordinals": [row["ordinal"] for row in evidence["members"]]}


def _source_issues(commands, doc, drawing, revision, record):
    try:
        check_recorded_index(record, drawing.r12_source_index)
    except ValueError:
        return [{"entity_id": None, "code": "R12_TRACE_PLAN_ORIGIN_MISMATCH"}]
    args = _inputs(record)
    review = commands.review_r12_contour_roles(doc.id, revision, source_id=args["source_id"],
                                               source_sha256=args["source_sha256"], proposals=[
                                                   {"ordinal": n, "role": "on_line"} for n in args["ordinals"]])
    if [row["ordinal"] for row in review["rows"]] != args["ordinals"]:
        return [{"entity_id": None, "code": "R12_TRACE_PLAN_ORIGIN_MISMATCH"}]
    return [{"entity_id": row["original_id"], "ordinal": row["ordinal"], "code": code}
            for row in review["rows"] for code in toolpath_preview.r12_trace_blockers(row)]


def _metadata(doc, record, issues=()):
    return {"scope": SCOPE, "schema_version": VERSION, "document_id": doc.id, "revision": doc.revision,
            "status": "empty" if record is None else "stale" if issues else "ready_to_recalculate",
            "plan": record, "source_issues": list(issues),
            "toolpath_generated": False, "active_cam_operation": False, "supports_export": False,
            "machine_ready": False, "writes_files": False}


def _current(commands, doc, drawing, revision):
    if commands._write_guard(doc.id, revision) is not doc or doc.drawing is not drawing:
        raise WorkbenchError("STALE_DOCUMENT", "处理原序沿线声明时工程或原图已改变。")


def _exact_plan(drawing, plan_id, name, record_hash):
    _name(name)
    if not convex_line_contour_plan.valid_id(plan_id) or not convex_line_contour_plan.valid_hash(record_hash):
        raise WorkbenchError("INVALID_ARGUMENT", "须提供确切的原序沿线方案 ID、名称和记录摘要。")
    plan = drawing.r12_trace_plan
    if plan is None or (plan.id, plan.name, plan.record_hash) != (plan_id, name, record_hash):
        raise WorkbenchError("PROJECT_R12_TRACE_PLAN_MISMATCH", "当前工程不是这项原序沿线声明。")
    return entry(plan)


def inspect(commands, document_id, expected_revision):
    doc = commands._write_guard(document_id, expected_revision)
    drawing = doc.drawing
    record = None if drawing.r12_trace_plan is None else entry(drawing.r12_trace_plan)
    issues = () if record is None else _source_issues(commands, doc, drawing, expected_revision, record)
    _current(commands, doc, drawing, expected_revision)
    return _metadata(doc, record, issues)


def _current_write(commands, doc, drawing, revision, view_current):
    _current(commands, doc, drawing, revision)
    if view_current is not None:
        if not view_current():
            raise WorkbenchError("STALE_R12_TRACE_PLAN_VIEW", "当前窗口、试算或待确认声明已失效，未修改工程。")
        _current(commands, doc, drawing, revision)


def confirm(commands, name, source_id, source_sha256, ordinals, spec, setup, intent, model_hash,
            document_id, expected_revision, confirmed, *, view_current=None):
    if confirmed is not True:
        raise WorkbenchError("R12_TRACE_PLAN_CONFIRMATION_REQUIRED", "先审阅 S17 原序试算，再明确确认存入工程内存。")
    _name(name)
    if not convex_line_contour_plan.valid_hash(model_hash):
        raise WorkbenchError("INVALID_ARGUMENT", "须提供当前 S17 原序沿线实算的模型摘要。")
    doc = commands._write_guard(document_id, expected_revision)
    drawing = doc.drawing
    existing = drawing.r12_trace_plan
    if existing is not None and existing.name != name:
        raise WorkbenchError("PROJECT_R12_TRACE_PLAN_EXISTS", "已有具名原序沿线声明，不自动覆盖。")
    operation, report = commands._r12_trace_toolpath_snapshot(
        source_id, source_sha256, ordinals, spec, setup, intent, document_id, expected_revision,
    )
    if report["model_hash"] != model_hash:
        raise WorkbenchError("PREVIEW_MISMATCH", "须匹配当前 S17 原序沿线完整模型，普通沿线预览不可替代。")
    canonical_setup = {"units": report["units"], "stock": report["stock"], "tool": operation.tool.as_dict(),
                       "frame": operation.frame.as_dict(), "sources": dict(operation.source.parameter_sources)}
    body = {"id": existing.id if existing is not None else uuid4().hex, "name": name,
            "recipe": {"spec": report["parameters"], "setup": canonical_setup, "intent": report["intent"]},
            "r12_source": report["r12_source"]}
    record = body | {"record_hash": _digest(body)}
    plan = read(record)
    if existing is not None and plan != existing:
        raise WorkbenchError("PROJECT_R12_TRACE_PLAN_EXISTS", "已有具名原序沿线声明；须明确移除后另建。")
    _current_write(commands, doc, drawing, expected_revision, view_current)
    if existing is None:
        doc.edit(replace(drawing, r12_trace_plan=plan))
    response = _metadata(doc, record) | {"changed": existing is None}
    if existing is None:
        commands._changed()
    return response


def _recalculated_snapshot(commands, doc, drawing, plan_id, name, record_hash, expected_revision, review_hash):
    """Shared complete S21 recomputation; no downstream view changes this digest."""
    document_id = doc.id
    record = _exact_plan(drawing, plan_id, name, record_hash)
    if issues := _source_issues(commands, doc, drawing, expected_revision, record):
        issue = issues[0]
        raise WorkbenchError("STALE_PROJECT_R12_TRACE_PLAN_SOURCE",
                             f"原件 #{issue.get('ordinal', '?')} 或来源不再符合声明：{issue['code']}。")
    operation, report = commands._r12_trace_toolpath_snapshot(
        **_inputs(record), **record["recipe"], document_id=document_id, expected_revision=expected_revision,
    )
    if report["r12_source"] != record["r12_source"]:
        raise WorkbenchError("STALE_PROJECT_R12_TRACE_PLAN_SOURCE", "复算原件或来源与声明不符，不返回任何动作。")
    identity = {"scope": REVIEW_SCOPE, "document_id": doc.id, "revision": expected_revision, "plan_id": plan_id,
                "name": name, "record_hash": record_hash, "s17_model_hash": report["model_hash"]}
    digest = cam.canonical_digest(identity)
    if review_hash is not None and review_hash != digest:
        raise WorkbenchError("PREVIEW_MISMATCH", "声明、工程版本或复算结果已变，请重读首屏。")
    return operation, report, record, identity, digest


def check_recalculated_model(operation, report, record, identity, *, evidence_name=""):
    """Keep downstream evidence tied to the typed S14 result, not just its receipt."""
    spec, setup, intent = (record["recipe"][key] for key in ("spec", "setup", "intent"))
    ids = [row["entity_id"] for row in record["r12_source"]["members"]]
    expected = {
        "scope": "offline_r12_trace_toolpath", "model_scope": toolpath_model.SCOPE,
        "schema_version": toolpath_model.VERSION, "document_id": identity["document_id"],
        "revision": identity["revision"], "units": "mm", "intent": intent, "parameters": spec,
        "stock": setup["stock"], "tool": setup["tool"], "frame": setup["frame"],
        "entity_ids": ids, "source": operation.source.as_dict(), "operation_id": operation.operation_id,
        "step_count": len(operation.steps), "r12_source": record["r12_source"], "model_hash": identity["s17_model_hash"],
    }
    if (any(report.get(key) != value for key, value in expected.items())
            or list(operation.source.entity_ids) != ids
            or operation.tool.as_dict() != setup["tool"] or operation.frame.as_dict() != setup["frame"]
            or dict(operation.source.parameter_sources) != setup["sources"]):
        raise WorkbenchError("PREVIEW_MISMATCH", f"{evidence_name}来源不是当前完整的原序沿线声明、模型和工件配置。")
    try:
        actual_hash = sha256(toolpath_model.Toolpath((operation,)).to_json().encode("utf-8")).hexdigest()
    except (TypeError, ValueError, OverflowError) as error:
        raise WorkbenchError("PREVIEW_MISMATCH", "无法核对当前完整 S14 动作摘要。") from error
    if actual_hash != expected["model_hash"]:
        suffix = f"，未返回{evidence_name}" if evidence_name else ""
        raise WorkbenchError("PREVIEW_MISMATCH", f"实际 S14 动作与本次复算摘要不符{suffix}。")
    return actual_hash


def check_path_members(operation, members):
    """Bind complete open-path layers to the explicitly ordered original R12 members."""
    required = set(range(len(members)))
    layers = {}
    for step in operation.steps:
        if type(step) is not toolpath_model.Motion or step.path_ref is None:
            raise WorkbenchError("PREVIEW_MISMATCH", "原序沿线复算包含无原件路径的动作。")
        layer, path = step.path_ref
        if path not in required or step.entity_id != members[path]["entity_id"] or step.path_closed is not False:
            raise WorkbenchError("PREVIEW_MISMATCH", "开放路径动作不属于声明中的有序原件。")
        cuts = layers.setdefault(layer, set())
        if step.motion == "cut":
            cuts.add(path)
    if not layers or any(cuts != required for cuts in layers.values()):
        raise WorkbenchError("PREVIEW_MISMATCH", "原序沿线试算没有完整复算每层的所有原件。")


def recalculate(commands, plan_id, name, record_hash, document_id, expected_revision, offset, limit, review_hash):
    doc = commands._write_guard(document_id, expected_revision)
    drawing = doc.drawing
    commands._guard_design_toolpath_page(offset, limit, review_hash)
    operation, report, _, identity, digest = _recalculated_snapshot(
        commands, doc, drawing, plan_id, name, record_hash, expected_revision, review_hash)
    result = commands._page_design_toolpath(operation, report, offset, limit, model_hash=None)
    _current(commands, doc, drawing, expected_revision)
    return {key: value for key, value in result.items() if key != "model_hash"} | identity | {
        "review_hash": digest, "source_preview_scope": report["scope"], "status": "recalculated",
        "toolpath_generated": True, "active_cam_operation": False, "supports_export": False,
        "machine_ready": False, "writes_files": False,
    }


def remove(commands, plan_id, name, record_hash, document_id, expected_revision, confirmed, *, view_current=None):
    if confirmed is not True:
        raise WorkbenchError("R12_TRACE_PLAN_CONFIRMATION_REQUIRED", "须明确确认移除指定声明。")
    doc = commands._write_guard(document_id, expected_revision)
    drawing = doc.drawing
    _exact_plan(drawing, plan_id, name, record_hash)
    _current_write(commands, doc, drawing, expected_revision, view_current)
    doc.edit(replace(drawing, r12_trace_plan=None))
    response = _metadata(doc, None) | {"changed": True}
    commands._changed()
    return response
