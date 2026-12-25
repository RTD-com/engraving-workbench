"""Declaration-only archive for an explicitly confirmed S17 four-LINE axis-aligned rectangle."""

from dataclasses import replace
from hashlib import sha256
import json
from re import fullmatch
from uuid import uuid4

from . import cam, convex_line_contour_plan, planar_playback, rectangle_contour_toolpath, toolpath_model, toolpath_preview
from .document import SavedRectangleContourPlan, WorkbenchError
from .geometry import Line

SCOPE = "offline_project_rectangle_contour_plan"
REVIEW_SCOPE = "offline_project_rectangle_contour_plan_review"
PROBE_SCOPE = "offline_project_rectangle_contour_point_probe"
MAX_PROBE_POINTS = 16
_MAX_PROBE_BYTES = 256 * 1024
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


def confirm(commands, name, edges, spec, setup, intent, model_hash, document_id, expected_revision, confirmed,
            *, view_current=None):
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
    if view_current is not None:
        if not view_current():
            raise WorkbenchError("STALE_RECTANGLE_PLAN_VIEW", "确认时定稿、选区、窗口或输入已变，未存入方案。")
        if commands.document is not doc or doc.revision != expected_revision or doc.drawing is not drawing:
            raise WorkbenchError("STALE_DOCUMENT", "确认时工程已改变，未存入方案。")
    if existing is None:
        doc.edit(replace(drawing, rectangle_contour_plan=plan))
    response |= {"changed": existing is None, "revision": doc.revision}
    if existing is None:
        commands._changed()
    return response


def _recalculated_snapshot(commands, doc, drawing, plan_id, name, record_hash, revision):
    document_id = doc.id
    plan = _exact_plan(drawing, plan_id, name, record_hash)
    row = entry(plan)
    if issues := source_issues(drawing, plan):
        issue = issues[0]
        raise WorkbenchError("STALE_PROJECT_RECTANGLE_PLAN_SOURCE",
                             f"原 LINE {issue['entity_id']!r} 不再符合声明：{issue['code']}。")
    snapshot = commands._rectangle_contour_toolpath_snapshot(
        **row["recipe"], document_id=document_id, expected_revision=revision,
    )
    identity = {"scope": REVIEW_SCOPE, "record_schema_version": VERSION, "document_id": document_id,
                "revision": revision, "plan_id": plan_id, "name": name, "record_hash": record_hash,
                "current_model_hash": snapshot[1]["model_hash"]}
    _current(commands, doc, drawing, revision)
    return snapshot, identity, row["recipe"]


def recalculate(commands, plan_id, name, record_hash, document_id, expected_revision, offset, limit, review_hash):
    doc, drawing = _base(commands, document_id, expected_revision)
    commands._guard_design_toolpath_page(offset, limit, review_hash)
    snapshot, identity, _ = _recalculated_snapshot(commands, doc, drawing, plan_id, name, record_hash, expected_revision)
    engine_hash = identity["current_model_hash"]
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


def _cut_sources(operation, edges, reported, outside):
    # A path anchor is not the original cut source: each rail binds one
    # native LINE and each true outside corner binds both neighboring LINEs.
    labels = []
    per_layer = 10 if outside else 6
    if not operation.steps or len(operation.steps) % per_layer:
        raise WorkbenchError("PREVIEW_MISMATCH", "四线矩形动作层不完整，未返回样点。")
    for index, step in enumerate(operation.steps):
        layer, slot = divmod(index, per_layer)
        motion = "approach" if slot == 0 else "retract" if slot == per_layer - 1 else "cut"
        arc = motion == "cut" and outside and slot % 2 == 0
        if (not isinstance(step, toolpath_model.Motion) or step.motion != motion
                or step.path_ref != (layer, 0) or step.path_closed is not True
                or step.entity_id != edges[0]["entity_id"]
                or (step.arc is not None) != arc or (arc and abs(step.arc.sweep) != 90.)):
            raise WorkbenchError("PREVIEW_MISMATCH", "四线矩形动作编号、层或线弧来源不符，未返回样点。")
        if motion == "cut":
            edge = (slot - 1) // 2 if outside else slot - 1
            indices = [edge, (edge + 1) % 4] if arc else [edge]
            labels.append({"action_index": index, "source_kind": "rounded_corner" if arc else "parallel_edge",
                           "edge_indices": indices, "entity_ids": [edges[i]["entity_id"] for i in indices],
                           "reversals": [edges[i]["reverse"] for i in indices]})
    if labels != reported:
        raise WorkbenchError("PREVIEW_MISMATCH", "实际 S17 切段与原边或方向不符，未返回样点。")
    return labels


def inspect_points(commands, plan_id, name, record_hash, review_hash, points_work_xy_mm, document_id, expected_revision):
    doc, drawing = _base(commands, document_id, expected_revision)
    if not convex_line_contour_plan.valid_hash(review_hash):
        raise WorkbenchError("INVALID_ARGUMENT", "须提供当前矩形声明完整复算的复核摘要。")
    points = planar_playback.probe_coordinates(points_work_xy_mm, max_count=MAX_PROBE_POINTS, exact=True)
    snapshot, identity, recipe = _recalculated_snapshot(
        commands, doc, drawing, plan_id, name, record_hash, expected_revision,
    )
    operation, report, bindings = snapshot
    if review_hash != cam.canonical_digest(identity):
        raise WorkbenchError("PREVIEW_MISMATCH", "须使用当前工程、具名记录和完整 S17 复算的复核摘要。")
    edges, spec, setup = (recipe[key] for key in ("edges", "spec", "setup"))
    ids = [edge["entity_id"] for edge in edges]
    expected = {"scope": rectangle_contour_toolpath.SCOPE, "verification": rectangle_contour_toolpath.VERIFICATION,
                "document_id": document_id, "revision": expected_revision, "units": "mm", "source_edges": edges,
                "entity_ids": ids, "parameters": spec, "stock": setup["stock"], "tool": setup["tool"],
                "frame": setup["frame"], "intent": recipe["intent"], "operation_id": operation.operation_id,
                "source": operation.source.as_dict(), "step_count": len(operation.steps)}
    if (any(report.get(key) != value for key, value in expected.items())
            or list(operation.source.entity_ids) != ids or operation.tool.as_dict() != setup["tool"]
            or operation.frame.as_dict() != setup["frame"]
            or dict(operation.source.parameter_sources) != setup["sources"]):
        raise WorkbenchError("PREVIEW_MISMATCH", "样点来源不是当前四原线声明和配置。")
    stock = setup["stock"]
    source = planar_playback.Source(document_id, expected_revision, identity["current_model_hash"], operation,
                                    stock["stock_id"], tuple(stock["bounds_work_mm"]), stock["thickness_mm"],
                                    spec["safety_z_mm"])
    # Full-path validation (including the final non-cut action and whole
    # cutter disk) precedes evaluation; no path or point prefix is published.
    prepared = planar_playback.prepare_preview_cut_probe(source, points)
    actual_hash = sha256(toolpath_model.Toolpath((operation,)).to_json().encode("utf-8")).hexdigest()
    if actual_hash != source.model_hash:
        raise WorkbenchError("PREVIEW_MISMATCH", "实际 S14 动作与本次复算摘要不符，未返回样点。")
    labels = _cut_sources(operation, edges, bindings, spec["compensation"] == "outside")
    frames = prepared.evaluate()
    output = {key: value for key, value in identity.items() if key not in ("scope", "current_model_hash")} | {
        "scope": PROBE_SCOPE, "schema_version": 1, "units": "mm", "source_review_hash": review_hash,
        "source_model_hash": actual_hash, "source_preview_scope": report["scope"], "operation_id": operation.operation_id,
        "source_edges": edges, "cut_sources": labels, "stock": source.stock(), "tool": expected["tool"],
        "frame": expected["frame"], "safety_z_mm": source.safety_z_mm, "point_count": len(points),
        "model": "conservative_nominal_flat_end_cut_point_samples", "evaluated_motion": "cut_only",
        "coverage_verified": False, "physical_verified": False, "machine_ready": False,
        "active_cam_operation": False, "supports_export": False, "writes_files": False, **frames,
    }
    result = output | {"probe_hash": cam.canonical_digest(output)}
    if len(_json(result).encode("utf-8")) > _MAX_PROBE_BYTES:
        raise WorkbenchError("RELIEF_PLAYBACK_LIMIT", "矩形样点报告超限，请减少明确样点。")
    _current(commands, doc, drawing, expected_revision)
    return result


def remove(commands, plan_id, name, record_hash, document_id, expected_revision, confirmed, *, view_current=None):
    if confirmed is not True:
        raise WorkbenchError("RECTANGLE_PLAN_CONFIRMATION_REQUIRED", "须明确确认移除已存声明，原图不删除。")
    doc, drawing = _base(commands, document_id, expected_revision)
    _exact_plan(drawing, plan_id, name, record_hash)
    _current(commands, doc, drawing, expected_revision)
    if view_current is not None:
        if not view_current():
            raise WorkbenchError("STALE_RECTANGLE_PLAN_VIEW", "移除确认已失效；原声明未变。")
        if commands.document is not doc or doc.revision != expected_revision or doc.drawing is not drawing:
            raise WorkbenchError("STALE_DOCUMENT", "确认期间工程已变化；原声明未变。")
    doc.edit(replace(drawing, rectangle_contour_plan=None))
    response = _metadata(doc, None) | {"changed": True}
    commands._changed()
    return response
