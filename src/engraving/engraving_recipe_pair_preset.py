"""Portable reviewed input declarations, not a project, operation or toolpath."""

import json

from . import cam, engraving_intent, engraving_recipe, pocket_rectangular_island
from .document import SavedRecipePairDraft, SavedRecipePairPlan, WorkbenchError
from .geometry import Arc, Line, Polyline

_FORMAT = "engraving_offline_recipe_pair"
_VERSION = 1
_MACHINING_OBSERVATIONS = {"feed_mm_min", "spindle_rpm"}
_FIELDS = {"format", "schema_version", "assignments", "operations", "source_geometry", "preset_hash"}


def _invalid(message):
    return WorkbenchError("INVALID_ENGRAVING_PAIR_PRESET", message)


def _sha256(value):
    return type(value) is str and len(value) == 64 and all(ch in "0123456789abcdef" for ch in value)


def source_geometry(doc, assignments, draft_hash=None):
    """Use the same exact represented original geometry as the existing intent review."""
    try:
        intent = engraving_intent.snapshot(doc, assignments, draft_hash)
    except WorkbenchError as error:
        if error.code != "UNKNOWN_ENTITY":
            raise
        raise WorkbenchError("ENGRAVING_PAIR_PRESET_SOURCE_MISMATCH",
                             "预设里至少一个原对象 ID 在当前图纸中不存在，不按相似图形代替。") from None
    return {row["entity_id"]: row["source_geometry_hash"] for row in intent["rows"]}


def build(assignments, operations, sources):
    # Keep design trial inputs, not optional historic feed/spindle observations.
    operations = [row | {"recipe": {k: v for k, v in row["recipe"].items() if k not in _MACHINING_OBSERVATIONS}}
                  for row in operations]
    body = {"format": _FORMAT, "schema_version": _VERSION, "assignments": assignments,
            "operations": operations, "source_geometry": sources}
    return body | {"preset_hash": cam.canonical_digest(body)}


def read(text):
    try:
        preset = engraving_recipe.load_pair_json(text)
    except (TypeError, ValueError, OverflowError):
        raise _invalid("须提供至多 256 KiB 的有效配方预设 JSON 文本，字段唯一、数值有限。") from None
    if (type(preset) is not dict or preset.keys() != _FIELDS or preset["format"] != _FORMAT
            or type(preset["schema_version"]) is not int or preset["schema_version"] != _VERSION):
        raise _invalid("配方预设格式、版本或字段不符；交接 JSON、路径和动作均不能作为预设。")
    sources = preset["source_geometry"]
    if (type(sources) is not dict or not 1 <= len(sources) <= engraving_intent.MAX_ASSIGNMENTS
            or any(not 1 <= len(key) <= 128 or not _sha256(value) for key, value in sources.items())):
        raise _invalid("预设必须包含每个原对象 ID 的有效几何摘要。")
    expected = preset["preset_hash"]
    if not _sha256(expected) or cam.canonical_digest({k: v for k, v in preset.items() if k != "preset_hash"}) != expected:
        raise _invalid("配方预设的完整性摘要不符，不能沿用旧预设。")
    return preset


def require_no_observations(operations):
    if any(row["recipe"].keys() & _MACHINING_OBSERVATIONS for row in operations):
        raise _invalid("配方预设不接受可选进给或转速信息。")


PROJECT_DRAFT_NAME_LIMIT = 80
_PROJECT_FIELDS = {"id", "name", "preset", "record_hash"}
_SOURCE_ISSUE_LIMIT = 32
_STORED_ROLE = {"on_line": (None, "on_line"), "pocket": (None, "region"), "island": (None,)}


def valid_draft_id(value):
    return type(value) is str and len(value) == 32 and all(ch in "0123456789abcdef" for ch in value)


def valid_record_hash(value):
    return _sha256(value)


def project_draft_name(value):
    if (type(value) is not str or not 1 <= len(value) <= PROJECT_DRAFT_NAME_LIMIT
            or value != value.strip() or not value.isprintable() or any(ch in value for ch in "/\\:")):
        raise WorkbenchError("INVALID_ARGUMENT", "离线配方草稿须有 1 至 80 字的明确名称，不得带路径字符或首尾空格。")
    return value


def _compact(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False, separators=(",", ":"))


def _active_targets(preset):
    refs = {}
    for op in preset["operations"]:
        if op["kind"] == "on_line":
            roles = [(key, "on_line") for key in op["recipe"]["entity_ids"]]
        else:
            pocket, islands = engraving_recipe.pair_region_ids(op)
            roles = [(pocket, "pocket"), *((key, "island") for key in islands)]
        for key, role in roles:
            if key in refs:
                raise _invalid("同一原对象不能用于两道配方或重复出现。")
            refs[key] = role
    return refs


def _project_preset(preset):
    """Check the complete inactive archive independently of the live drawing."""
    try:
        declarations, operations = preset["assignments"], preset["operations"]
        annotations = engraving_intent._normalized(declarations)
        if preset["source_geometry"].keys() != annotations.keys():
            raise _invalid("归档来源须与全部原对象声明准确对应。")
        engraving_recipe.check_pair_requests(operations, prepare=True)
        require_no_observations(operations)
        for row in operations:
            region = row["kind"] != "on_line"
            fields, _, missing = engraving_recipe._trial_fields(row["recipe"], region=region)
            if missing or fields["mode"] != row["kind"]:
                raise _invalid("归档只接受字段齐全且模式明确的原配方。")
            if region and fields["stepover_mm"] > fields["tool"]["diameter_mm"]:
                raise _invalid("归档区域的扫描步距不能超过已声明刀径。")
        refs = _active_targets(preset)
        if any(key not in annotations or annotations[key][0] != role for key, role in refs.items()):
            raise _invalid("归档的两道配方须绑定声明的原对象及角色。")
    except WorkbenchError as error:
        raise _invalid(str(error)) from error


def new_project_draft(draft_id, name, preset):
    body = {"id": draft_id, "name": name, "preset": preset}
    return read_project_draft(body | {"record_hash": cam.canonical_digest(body)})


def read_project_draft(row):
    if (type(row) is not dict or row.keys() != _PROJECT_FIELDS
            or not valid_draft_id(row["id"]) or not valid_record_hash(row["record_hash"])):
        raise _invalid("工程离线草稿的字段或身份摘要无效。")
    name = project_draft_name(row["name"])
    text = _compact(row["preset"])
    _project_preset(read(text))
    body = {key: row[key] for key in ("id", "name", "preset")}
    if cam.canonical_digest(body) != row["record_hash"]:
        raise _invalid("工程离线草稿的名字、身份或预设摘要不匹配。")
    return SavedRecipePairDraft(row["id"], name, text, row["record_hash"])


def project_draft_row(draft):
    if not isinstance(draft, SavedRecipePairDraft):
        raise _invalid("工程离线草稿记录无效。")
    row = {"id": draft.id, "name": draft.name, "preset": read(draft.preset_json), "record_hash": draft.record_hash}
    if read_project_draft(row) != draft:
        raise _invalid("工程离线草稿不是规范的原配方声明。")
    return row


def project_source_issues(doc, preset, *, expected_roles=None):
    """Return bounded stale explanations without a fresh handoff or any CAM work."""
    sources = preset["source_geometry"]
    live = {item.id for item in doc.drawing.entities}
    issues = [{"code": "PROJECT_RECIPE_SOURCE_MISSING", "entity_id": key} for key in sources if key not in live]
    remaining = [row for row in preset["assignments"] if row["entity_id"] in live]
    if remaining:
        try:
            intent = engraving_intent.snapshot(doc, remaining)
        except WorkbenchError as error:
            issues.append({"code": error.code, "entity_id": None})
        else:
            active = _active_targets(preset)
            for row in intent["rows"]:
                key = row["entity_id"]
                code = None
                if row["source_geometry_hash"] != sources[key]:
                    code = "PROJECT_RECIPE_SOURCE_CHANGED"
                elif key in active:
                    if not row["layer_visible"]:
                        code = "PROJECT_RECIPE_SOURCE_HIDDEN"
                    elif row["layer_locked"]:
                        code = "PROJECT_RECIPE_SOURCE_LOCKED"
                    elif (row["stored_contour_role"] not in _STORED_ROLE[active[key]]
                          or expected_roles is not None and row["stored_contour_role"] != expected_roles[key]):
                        code = "PROJECT_RECIPE_SOURCE_ROLE_CHANGED"
                if code is not None:
                    issues.append({"code": code, "entity_id": key})
    return issues[:_SOURCE_ISSUE_LIMIT], len(issues)


_PLAN_FIELDS = {"id", "name", "preset", "stored_roles", "record_hash"}
PROJECT_PLAN_SCOPE = "offline_project_recipe_pair_plan"
_PLAN_KINDS = {"on_line", pocket_rectangular_island.MODE}


def project_plan_name(value):
    try:
        return project_draft_name(value)
    except WorkbenchError:
        raise WorkbenchError("INVALID_ARGUMENT", "已核离线方案须有 1 至 80 字的明确名称，不得带路径字符或首尾空格。") from None


def check_project_plan_trial(operations):
    """Do not turn a qualified or observed trial into differently described evidence."""
    if {row["kind"] for row in operations} != _PLAN_KINDS:
        raise WorkbenchError("UNSUPPORTED_PROJECT_RECIPE_PLAN",
                             "已核方案仅接收一道沿线和一道矩形外框单矩形岛清料。")
    if any(row["recipe"].get(key) is not None for row in operations for key in _MACHINING_OBSERVATIONS):
        raise WorkbenchError("PROJECT_RECIPE_PLAN_MACHINE_PARAMETERS",
                             "预览含进给或主轴记录；必须明确清空后重新核对并试算，不能直接存为已核方案。")


def _plan_digest(body):
    return cam.canonical_digest({"scope": PROJECT_PLAN_SCOPE, "schema_version": 1, **body})


def new_project_plan(plan_id, name, preset, contour_roles):
    roles = {key: contour_roles.get(key) for key in preset["source_geometry"]}
    body = {"id": plan_id, "name": name, "preset": preset, "stored_roles": roles}
    return read_project_plan(body | {"record_hash": _plan_digest(body)})


def read_project_plan(row):
    if (type(row) is not dict or row.keys() != _PLAN_FIELDS
            or not valid_draft_id(row["id"]) or not valid_record_hash(row["record_hash"])):
        raise _invalid("工程已核离线方案的字段或身份摘要无效。")
    name = project_plan_name(row["name"])
    text = _compact(row["preset"])
    preset = read(text)
    _project_preset(preset)
    check_project_plan_trial(preset["operations"])
    declarations = engraving_intent._normalized(preset["assignments"])
    targets = _active_targets(preset)
    # No unrelated reference or merely suggested repair can become an accepted source.
    if declarations.keys() != targets.keys() or any(row[1] == "preview_close" for row in declarations.values()):
        raise _invalid("已核方案须仅包含两道明确使用的原对象，不能有其他角色或闭合建议。")
    role_map = row["stored_roles"]
    if (type(role_map) is not dict or role_map.keys() != targets.keys()
            or any(value not in _STORED_ROLE[targets[key]] for key, value in role_map.items())):
        raise _invalid("已核方案须保存每个原对象确切且相容的原轮廓角色。")
    body = {key: row[key] for key in ("id", "name", "preset", "stored_roles")}
    if _plan_digest(body) != row["record_hash"]:
        raise _invalid("已核方案的名称、原对象角色或声明摘要不匹配。")
    return SavedRecipePairPlan(row["id"], name, text, tuple(sorted(role_map.items())), row["record_hash"])


def project_plan_row(plan):
    if not isinstance(plan, SavedRecipePairPlan):
        raise _invalid("工程已核离线方案记录无效。")
    row = {"id": plan.id, "name": plan.name, "preset": read(plan.preset_json),
           "stored_roles": dict(plan.stored_roles), "record_hash": plan.record_hash}
    if read_project_plan(row) != plan:
        raise _invalid("工程已核离线方案不是规范声明。")
    return row


def project_plan_source_issues(doc, row):
    preset = row["preset"]
    issues, count = project_source_issues(doc, preset, expected_roles=row["stored_roles"])
    if count:
        return issues, count
    trace = next(set(op["recipe"]["entity_ids"]) for op in preset["operations"] if op["kind"] == "on_line")
    issues = [{"code": "PROJECT_RECIPE_PLAN_UNSUPPORTED_TRACE", "entity_id": item.id}
              for item in doc.drawing.entities if item.id in trace and not isinstance(item.geometry, (Line, Arc, Polyline))]
    return issues[:_SOURCE_ISSUE_LIMIT], len(issues)
