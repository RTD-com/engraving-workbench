"""S21 isolated declaration archive for true tracing plus original split-LINE clearing."""

from . import cam, engraving_intent, engraving_recipe, engraving_recipe_pair_preset as preset, pocket_split_convex
from . import toolpath_model, toolpath_preview
from .document import SavedSplitConvexRecipePairPlan, WorkbenchError

SCOPE = "offline_project_split_convex_recipe_pair_plan"
REVIEW_SCOPE = SCOPE + "_review"
VARIANT = "split_convex_recipe_pair_v1"
VERSION = 1
_KIND = engraving_recipe.SPLIT_CONVEX_PAIR_KIND
_DECLARATION = {"assignments", "operations", "source_geometry", "stored_roles", "replay_evidence_hash"}
_FIELDS = _DECLARATION | {"id", "name", "variant", "record_hash"}
_OBSERVATIONS = {"feed_mm_min", "spindle_rpm"}
_STORED = {"on_line": (None, "on_line"), "pocket": (None, "outline", "region")}
_SOURCE_ISSUE_LIMIT = 32


def _invalid(message):
    return WorkbenchError("INVALID_PROJECT_SPLIT_CONVEX_RECIPE_PLAN", message)


def _mismatch(message):
    return WorkbenchError("PREVIEW_MISMATCH", message)


def check_pair(operations, *, archive=False):
    engraving_recipe.check_pair_requests(operations, prepare=archive, allow_split_convex=True)
    if {row["kind"] for row in operations} != {"on_line", _KIND}:
        raise WorkbenchError("UNSUPPORTED_PROJECT_RECIPE_PLAN", "斜凸双道已核方案只接受一道沿线和一道斜凸原 LINE 无岛清料。")
    for row in operations:
        recipe, region = row["recipe"], row["kind"] == _KIND
        if any(key in recipe and (archive or recipe[key] is not None) for key in _OBSERVATIONS):
            raise WorkbenchError("PROJECT_RECIPE_PLAN_MACHINE_PARAMETERS",
                                 "斜凸双道方案不存进给或主轴观察；须明确清空并重新核对、试算后再确认。")
        fields, _, missing = engraving_recipe._trial_fields(recipe, region=region, split_convex=region)
        if missing or fields["mode"] != row["kind"] or region and fields["stepover_mm"] > fields["tool"]["diameter_mm"]:
            raise _invalid("须有两道完整、明确的离线声明，且清料步距不得大于原刀径。")
        spec, setup = engraving_recipe._machining_declarations(fields)
        if region:
            pocket_split_convex.normalize(spec | {"mode": pocket_split_convex.MODE}, setup)
        else:
            toolpath_preview.normalize_design_setup(spec, setup, "trace", source_kind=toolpath_model.OFFLINE_RECIPE_SOURCE)


def active_targets(operations):
    refs = {}
    for row in operations:
        ids, role = ([edge["entity_id"] for edge in row["edges"]], "pocket") if row["kind"] == _KIND else (
            row["recipe"]["entity_ids"], "on_line",
        )
        for key in ids:
            if key in refs:
                raise _invalid("两道必须绑定彼此独立、无重复的原对象。")
            refs[key] = role
    return refs


def _decode(text):
    try:
        return engraving_recipe.load_pair_json(text)
    except (ValueError, TypeError, OverflowError, RecursionError):
        raise _invalid("已核离线方案须为有界规范 JSON。") from None


def _digest(body):
    return cam.canonical_digest({"scope": SCOPE, "schema_version": VERSION, **body})


def declarations(operations):
    """Declare only original inputs; never persist revision-bound hashes or observations."""
    return [{key: value for key, value in row.items() if key not in ("recipe_hash", "region_hash", "recipe")}
            | {"recipe": {key: value for key, value in row["recipe"].items() if key not in _OBSERVATIONS}}
            for row in operations]


def read(row):
    if (type(row) is not dict or row.keys() != _FIELDS or row["variant"] != VARIANT
            or not preset.valid_draft_id(row["id"]) or not preset.valid_record_hash(row["record_hash"])
            or not preset.valid_record_hash(row["replay_evidence_hash"])):
        raise _invalid("斜凸双道方案种类、字段、身份或双道证据摘要无效。")
    body = {key: row[key] for key in _DECLARATION}
    text = preset._compact(body)
    body = _decode(text)
    check_pair(body["operations"], archive=True)
    annotations = engraving_intent._normalized(body["assignments"])
    refs = active_targets(body["operations"])
    if (annotations.keys() != refs.keys()
            or any(value != (refs[key], "keep", None) for key, value in annotations.items())):
        raise _invalid("已核方案必须逐一绑定两道实际使用的原对象、原端点和明确角色，不接收附带标注。")
    sources, roles = (body[key] for key in ("source_geometry", "stored_roles"))
    if (type(sources) is not dict or sources.keys() != refs.keys()
            or any(not preset.valid_record_hash(value) for value in sources.values())
            or type(roles) is not dict or roles.keys() != refs.keys()
            or any(value not in _STORED[refs[key]] for key, value in roles.items())):
        raise _invalid("逐件原几何摘要和真实已存角色与两道声明不匹配。")
    name = preset.project_plan_name(row["name"])
    if _digest({key: value for key, value in row.items() if key != "record_hash"}) != row["record_hash"]:
        raise _invalid("名称、原声明或双道证据的记录摘要不符。")
    return SavedSplitConvexRecipePairPlan(row["id"], name, text, row["record_hash"])


def entry(plan):
    if type(plan) is not SavedSplitConvexRecipePairPlan:
        raise _invalid("此记录不是斜凸双道已核方案。")
    body = _decode(plan.declaration_json)
    if type(body) is not dict or body.keys() != _DECLARATION:
        raise _invalid("此记录不是规范的斜凸双道已核方案。")
    row = body | {"id": plan.id, "name": plan.name, "variant": VARIANT, "record_hash": plan.record_hash}
    if read(row) != plan:
        raise _invalid("此记录未保留规范的原声明。")
    return row


def build(plan_id, name, handoff, sources, roles, evidence):
    body = {"id": plan_id, "name": name, "variant": VARIANT, "assignments": handoff["assignments"],
            "operations": declarations(handoff["operations"]), "source_geometry": sources,
            "stored_roles": {key: roles.get(key) for key in sources}, "replay_evidence_hash": evidence}
    return read(body | {"record_hash": _digest(body)})


def source_issues(doc, row):
    refs = active_targets(row["operations"])
    live = {item.id for item in doc.drawing.entities}
    issues = [{"code": "PROJECT_RECIPE_SOURCE_MISSING", "entity_id": key} for key in refs if key not in live]
    remaining = [spec for spec in row["assignments"] if spec["entity_id"] in live]
    if remaining:
        try:
            intent = engraving_intent.snapshot(doc, remaining)
        except WorkbenchError as error:
            issues.append({"code": error.code, "entity_id": None})
        else:
            for item in intent["rows"]:
                key = item["entity_id"]
                code = None
                if item["source_geometry_hash"] != row["source_geometry"][key]:
                    code = "PROJECT_RECIPE_SOURCE_CHANGED"
                elif not item["layer_visible"]:
                    code = "PROJECT_RECIPE_SOURCE_HIDDEN"
                elif item["layer_locked"]:
                    code = "PROJECT_RECIPE_SOURCE_LOCKED"
                elif item["stored_contour_role"] != row["stored_roles"][key]:
                    code = "PROJECT_RECIPE_SOURCE_ROLE_CHANGED"
                elif ((refs[key] == "pocket" and item["entity_type"] != "LINE") or
                      (refs[key] == "on_line" and (item["entity_type"] not in ("LINE", "ARC", "POLYLINE")
                                                  or item["source_closed"] is True))):
                    code = "PROJECT_RECIPE_SOURCE_UNSUPPORTED_GEOMETRY"
                if code is not None:
                    issues.append({"code": code, "entity_id": key})
    return issues[:_SOURCE_ISSUE_LIMIT], len(issues)


def verify_replay_evidence(snapshot, handoff):
    """Digest the complete typed evidence, excluding volatile document/operation IDs."""
    paths, summary = snapshot
    context = {key: handoff[key] for key in ("document_id", "expected_revision", "draft_hash")}
    expected = {"scope": "offline_engraving_recipe_pair", "schema_version": 1,
                "revision": context["expected_revision"], "document_id": context["document_id"],
                "draft_hash": context["draft_hash"], "units": "mm"}
    if (len(paths) != 2 or len(summary["operations"]) != 2
            or any(summary.get(key) != value for key, value in expected.items())
            or any(summary.get(key) is not False for key in (
                "machine_ready", "supports_save", "supports_export", "inter_operation_motions_generated"))):
        raise _mismatch("双道已核方案必须绑定同一当前工程的两道独立真实模型。")
    evidence = []
    for i, (op, report, request) in enumerate(zip(paths, summary["operations"], handoff["operations"], strict=True)):
        kind, recipe = request["kind"], request["recipe"]
        if (type(op) is not toolpath_model.PathOperation or report.get("operation_index") != i or report.get("kind") != kind
                or report.get("recipe_hash") != request["recipe_hash"] or report.get("operation_id") != op.operation_id
                or report.get("step_count") != len(op.steps) or report.get("source") != op.source.as_dict()
                or op.source.kind != toolpath_model.OFFLINE_RECIPE_SOURCE
                or report.get("machine_parameters") != dict.fromkeys(_OBSERVATIONS)
                or any(
                    report.get(key) != recipe[key] for key in ("frame", "tool", "stock"))
                or op.frame.as_dict() != report["frame"] or op.tool.as_dict() != report["tool"]):
            raise _mismatch("本道实际动作、顺序、配方或独立工件设置与原声明不一致。")
        extra = {}
        if kind == _KIND:
            edges = request["edges"]
            if (report.get("scope") != pocket_split_convex.SCOPE or report.get("region_hash") != request["region_hash"]
                    or report.get("source_edges") != edges
                    or op.source.entity_ids != tuple(edge["entity_id"] for edge in edges)
                    or report.get("outer_winding") not in ("clockwise", "counterclockwise")
                    or report.get("parameters", {}).get("safety_z_mm") != recipe["safety_z_mm"]):
                raise _mismatch("清料道原 LINE、顺序或方向与原声明不一致。")
            engraving_recipe.verify_split_convex_witness(op, report)
            extra = {key: report[key] for key in ("source_edges", "outer_geometry_hash", "scan_rows", "outer_winding",
                                                  "cutter_clearance_proof", "verification")}
        else:
            engraving_recipe.require_trial_pair_model(context, recipe, request["recipe_hash"], kind, op, report)
        source = op.source.as_dict()
        evidence.append({"kind": kind, "tool": report["tool"], "frame": report["frame"], "stock": report["stock"],
                         "source": {key: source[key] for key in ("kind", "entity_ids", "parameter_sources")},
                         "steps_hash": cam.canonical_digest([step.as_dict() for step in op.steps]), **extra})
    return cam.canonical_digest({"scope": SCOPE + "_replay_evidence", "schema_version": VERSION, "lanes": evidence})
