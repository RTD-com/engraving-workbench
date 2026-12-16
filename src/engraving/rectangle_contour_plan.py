"""Declaration-only archive for an explicitly confirmed S17 four-LINE axis-aligned rectangle."""

from dataclasses import replace
import json
from re import fullmatch
from uuid import uuid4

from . import cam, convex_line_contour_plan, rectangle_contour_toolpath, toolpath_preview
from .document import SavedRectangleContourPlan, WorkbenchError
from .geometry import Line

SCOPE = "offline_project_rectangle_contour_plan"
REVIEW_SCOPE = "offline_project_rectangle_contour_plan_review"
VERSION = 1
NAME_LIMIT = convex_line_contour_plan.NAME_LIMIT
_RECIPE_FIELDS = {"edges", "spec", "setup", "intent"}
_RECORD_FIELDS = {"id", "name", "recipe", "source_geometry", "stored_roles", "record_hash"}


def _json(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False, sort_keys=True, separators=(",", ":"))


def _digest(body):
    return cam.canonical_digest({"scope": SCOPE, "schema_version": VERSION, **body})


def _invalid(message):
    return WorkbenchError("INVALID_PROJECT_RECTANGLE_PLAN", message)


def _name(name):
    try:
        return convex_line_contour_plan.plan_name(name)
    except WorkbenchError as error:
        raise WorkbenchError("INVALID_ARGUMENT", "四线矩形方案名称须为 1 至 80 字，不含路径字符或首尾空格。") from error


def _normalize(recipe):
    if type(recipe) is not dict or recipe.keys() != _RECIPE_FIELDS:
        raise _invalid("只保存四原线顺序、方向、S13 声明和 S17 设置及意图。")
    try:
        edges = toolpath_preview.order_four_contour_edges(recipe["edges"])
        params, setup = rectangle_contour_toolpath.normalize_configuration(recipe["spec"], recipe["setup"], recipe["intent"])
    except (WorkbenchError, KeyError, TypeError, ValueError, OverflowError) as error:
        raise _invalid(f"不是规范的 S17 四线矩形声明：{error}") from error
    if any(fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}", key) is None for key, _ in edges):
        raise _invalid("原件必须具有有效的稳定 ID。")
    return {"edges": [{"entity_id": key, "reverse": reverse} for key, reverse in edges],
            "spec": params, "setup": setup, "intent": recipe["intent"]}


def create(plan_id, name, recipe, drawing):
    canonical = _normalize(recipe)
    refs = {edge["entity_id"] for edge in canonical["edges"]}
    sources = [entity for entity in drawing.entities if entity.id in refs]
    if len(sources) != 4 or {item.id for item in sources} != refs or any(
            not isinstance(item.geometry, Line) for item in sources):
        raise _invalid("无法唯一绑定四条原生 LINE。")
    roles = dict(drawing.contour_roles)
    body = {"id": plan_id, "name": name, "recipe": canonical,
            "source_geometry": {item.id: cam.geometry_fingerprint([item]) for item in sources},
            "stored_roles": {item.id: roles.get(item.id) for item in sources}}
    return read(body | {"record_hash": _digest(body)})


def read(row):
    if (type(row) is not dict or row.keys() != _RECORD_FIELDS or not convex_line_contour_plan.valid_id(row["id"])
            or not convex_line_contour_plan.valid_hash(row["record_hash"])):
        raise _invalid("矩形方案字段、身份或摘要无效。")
    name = _name(row["name"])
    canonical = _normalize(row["recipe"])
    recipe_json = _json(canonical)
    if recipe_json != _json(row["recipe"]):
        raise _invalid("不补齐或改写旧声明；只接受规范设置。")
    geometry, roles = row["source_geometry"], row["stored_roles"]
    ids = [edge["entity_id"] for edge in canonical["edges"]]
    if (type(geometry) is not dict or geometry.keys() != set(ids)
            or any(not convex_line_contour_plan.valid_hash(digest) for digest in geometry.values())
            or type(roles) is not dict or roles.keys() != geometry.keys()
            or any(role not in (None, "outline") for role in roles.values())):
        raise _invalid("须逐条原件绑定有效几何摘要和相容角色。")
    if _digest({key: value for key, value in row.items() if key != "record_hash"}) != row["record_hash"]:
        raise _invalid("记录摘要与原件、角色、顺序或声明不一致。")
    return SavedRectangleContourPlan(row["id"], name, recipe_json,
                                     tuple((key, geometry[key], roles[key]) for key in ids), row["record_hash"])


def entry(plan):
    if type(plan) is not SavedRectangleContourPlan:
        raise _invalid("不是已存矩形方案。")
    body = {"id": plan.id, "name": plan.name, "recipe": json.loads(plan.recipe_json),
            "source_geometry": {key: digest for key, digest, _ in plan.sources},
            "stored_roles": {key: role for key, _, role in plan.sources}, "record_hash": plan.record_hash}
    if read(body) != plan:
        raise _invalid("工程四线矩形方案不是规范记录。")
    return body


def source_issues(drawing, plan):
    # The same source rule as the distinct S21 oblique plan: native LINE
    # identity and geometry, exact role, visible/unlocked; display style is not machining.
    return convex_line_contour_plan.source_issues(drawing, plan, code_prefix="RECTANGLE_PLAN_SOURCE_")


def _metadata(doc, plan):
    issues = source_issues(doc.drawing, plan) if plan is not None else []
    status = "empty" if plan is None else "stale" if issues else "ready_to_recalculate"
    return {"scope": SCOPE, "schema_version": VERSION, "document_id": doc.id, "revision": doc.revision,
            "status": status, "plan": entry(plan) if plan is not None else None, "source_issues": issues,
            "toolpath_generated": False, "active_cam_operation": False, "supports_export": False,
            "machine_ready": False, "writes_files": False}


def _base(commands, document_id, revision):
    doc = commands._write_guard(document_id, revision)
    return doc, doc.drawing


def _current(commands, doc, drawing, revision):
    if commands._write_guard(doc.id, revision) is not doc or doc.drawing is not drawing:
        raise WorkbenchError("STALE_DOCUMENT", "处理矩形声明时工程或原图已改变。")


def _exact_plan(drawing, plan_id, name, record_hash):
    _name(name)
    if not convex_line_contour_plan.valid_id(plan_id) or not convex_line_contour_plan.valid_hash(record_hash):
        raise WorkbenchError("INVALID_ARGUMENT", "须提供确切的已存矩形方案身份与记录摘要。")
    plan = drawing.rectangle_contour_plan
    if plan is None or (plan.id, plan.name, plan.record_hash) != (plan_id, name, record_hash):
        raise WorkbenchError("PROJECT_RECTANGLE_PLAN_MISMATCH", "当前工程不是这项已存矩形方案。")
    return plan


def inspect(commands, document_id, expected_revision):
    doc, drawing = _base(commands, document_id, expected_revision)
    report = _metadata(doc, drawing.rectangle_contour_plan)
    _current(commands, doc, drawing, expected_revision)
    return report


def confirm(commands, name, edges, spec, setup, intent, model_hash, document_id, expected_revision, confirmed):
    if confirmed is not True:
        raise WorkbenchError("RECTANGLE_PLAN_CONFIRMATION_REQUIRED", "须在 S17 试算后另行明确确认存入，仅改工程内存。")
    _name(name)
    if not convex_line_contour_plan.valid_hash(model_hash):
        raise WorkbenchError("INVALID_ARGUMENT", "须提供当前原 S17 四线矩形实算的完整模型摘要。")
    doc, drawing = _base(commands, document_id, expected_revision)
    existing = drawing.rectangle_contour_plan
    if existing is not None and existing.name != name:
        raise WorkbenchError("PROJECT_RECTANGLE_PLAN_EXISTS", "已有具名矩形方案，不自动覆盖。")
    operation, report, _ = commands._rectangle_contour_toolpath_snapshot(
        edges, spec, setup, intent, document_id, expected_revision,
    )
    if report["model_hash"] != model_hash:
        raise WorkbenchError("PREVIEW_MISMATCH", "本次声明、原边、工件或 S17 完整模型已与审阅结果不一致。")
    recipe = {"edges": report["source_edges"], "spec": report["parameters"], "intent": report["intent"],
              "setup": {"units": report["units"], "stock": report["stock"], "tool": operation.tool.as_dict(),
                        "frame": operation.frame.as_dict(), "sources": dict(operation.source.parameter_sources)}}
    plan = create(uuid4().hex if existing is None else existing.id, name, recipe, drawing)
    if existing is not None and plan != existing:
        raise WorkbenchError("PROJECT_RECTANGLE_PLAN_EXISTS", "已有矩形声明，不覆盖；可明确移除后另建。")
    response = _metadata(doc, plan)
    if response["source_issues"]:
        raise WorkbenchError("STALE_PROJECT_RECTANGLE_PLAN_SOURCE", "原边身份、角色或图层有变化，未保存。")
    _current(commands, doc, drawing, expected_revision)
    if existing is None:
        doc.edit(replace(drawing, rectangle_contour_plan=plan))
    response |= {"changed": existing is None, "revision": doc.revision}
    if existing is None:
        commands._changed()
    return response


def recalculate(commands, plan_id, name, record_hash, document_id, expected_revision, offset, limit, review_hash):
    doc, drawing = _base(commands, document_id, expected_revision)
    commands._guard_design_toolpath_page(offset, limit, review_hash)
    plan = _exact_plan(drawing, plan_id, name, record_hash)
    row = entry(plan)
    if issues := source_issues(drawing, plan):
        issue = issues[0]
        raise WorkbenchError("STALE_PROJECT_RECTANGLE_PLAN_SOURCE",
                             f"原 LINE {issue['entity_id']!r} 不再符合声明：{issue['code']}。")
    snapshot = commands._rectangle_contour_toolpath_snapshot(
        **row["recipe"], document_id=document_id, expected_revision=expected_revision,
    )
    engine_hash = snapshot[1]["model_hash"]
    identity = {"scope": REVIEW_SCOPE, "record_schema_version": VERSION, "document_id": document_id,
                "revision": expected_revision, "plan_id": plan_id, "name": name, "record_hash": record_hash,
                "current_model_hash": engine_hash}
    digest = cam.canonical_digest(identity)
    if review_hash is not None and digest != review_hash:
        raise WorkbenchError("PREVIEW_MISMATCH", "续页须用当前工程、记录与全量复算共同绑定的摘要。")
    page = commands._page_rectangle_contour_toolpath(snapshot, offset, limit, engine_hash)
    _current(commands, doc, drawing, expected_revision)
    return {key: value for key, value in page.items() if key != "model_hash"} | identity | {
        "review_hash": digest, "source_preview_scope": snapshot[1]["scope"], "status": "recalculated",
        "toolpath_generated": True, "active_cam_operation": False, "supports_export": False,
        "machine_ready": False, "writes_files": False,
    }


def remove(commands, plan_id, name, record_hash, document_id, expected_revision, confirmed):
    if confirmed is not True:
        raise WorkbenchError("RECTANGLE_PLAN_CONFIRMATION_REQUIRED", "须明确确认移除已存声明，原图不删除。")
    doc, drawing = _base(commands, document_id, expected_revision)
    _exact_plan(drawing, plan_id, name, record_hash)
    _current(commands, doc, drawing, expected_revision)
    doc.edit(replace(drawing, rectangle_contour_plan=None))
    response = _metadata(doc, None) | {"changed": True}
    commands._changed()
    return response
