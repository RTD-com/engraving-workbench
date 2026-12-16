"""Declaration-only archive and original-source guards for one reviewed S17 convex LINE contour."""

import json
import re

from . import cam, convex_line_contour_toolpath
from .document import SavedConvexLineContourPlan, WorkbenchError
from .geometry import Line

SCOPE = "offline_project_convex_line_contour_plan"
REVIEW_SCOPE = "offline_project_convex_line_contour_plan_review"
VERSION = 1
NAME_LIMIT = 80
_RECIPE_FIELDS = {"edges", "spec", "setup", "intent"}
_RECORD_FIELDS = {"id", "name", "recipe", "source_geometry", "stored_roles", "record_hash"}


def valid_id(value):
    return type(value) is str and re.fullmatch(r"[0-9a-f]{32}", value) is not None


def valid_hash(value):
    return type(value) is str and re.fullmatch(r"[0-9a-f]{64}", value) is not None


def plan_name(name):
    if (type(name) is not str or not 1 <= len(name) <= NAME_LIMIT or name.strip() != name
            or not name.isprintable() or any(char in name for char in "/\\:")):
        raise WorkbenchError("INVALID_ARGUMENT", "斜边凸闭环方案须有 1 至 80 字的明确名称，不含路径字符或首尾空格。")
    return name


def _invalid(message):
    return WorkbenchError("INVALID_PROJECT_CONVEX_LINE_PLAN", message)


def _json(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False, sort_keys=True, separators=(",", ":"))


def _digest(body):
    return cam.canonical_digest({"scope": SCOPE, "schema_version": VERSION, **body})


def _normalize(recipe):
    if type(recipe) is not dict or recipe.keys() != _RECIPE_FIELDS:
        raise _invalid("斜边凸闭环方案只接收原线顺序及方向、刀心试算设置和意图。")
    try:
        ordered = convex_line_contour_toolpath.order(recipe["edges"])
        settings, setup = convex_line_contour_toolpath.normalize_configuration(recipe["spec"], recipe["setup"], recipe["intent"])
    except (WorkbenchError, ValueError, TypeError, OverflowError) as error:
        raise _invalid(f"原闭环声明不符合 S17：{error}") from error
    if any(re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}", key) is None for key, _ in ordered):
        raise _invalid("原 LINE ID 不符合统一刀路身份格式。")
    return {"edges": [{"entity_id": key, "reverse": reverse} for key, reverse in ordered],
            "spec": settings, "setup": setup, "intent": recipe["intent"]}


def create(plan_id, name, recipe, drawing):
    recipe = _normalize(recipe)
    refs = {row["entity_id"] for row in recipe["edges"]}
    sources = [item for item in drawing.entities if item.id in refs]
    if len(sources) != len(refs) or {item.id for item in sources} != refs or any(
            not isinstance(item.geometry, Line) for item in sources):
        raise _invalid("无法唯一绑定所有原 LINE。")
    roles = dict(drawing.contour_roles)
    body = {"id": plan_id, "name": name, "recipe": recipe,
            "source_geometry": {item.id: cam.geometry_fingerprint([item]) for item in sources},
            "stored_roles": {item.id: roles.get(item.id) for item in sources}}
    return read(body | {"record_hash": _digest(body)})


def read(row):
    if (type(row) is not dict or row.keys() != _RECORD_FIELDS or not valid_id(row["id"])
            or not valid_hash(row["record_hash"])):
        raise _invalid("斜边凸闭环方案字段、身份或记录摘要无效。")
    name = plan_name(row["name"])
    recipe = _normalize(row["recipe"])
    recipe_json = _json(recipe)
    if recipe_json != _json(row["recipe"]):
        raise _invalid("仅接受已经核对的规范声明，不补字段或使用默认值。")
    geometry, roles = row["source_geometry"], row["stored_roles"]
    ids = [edge["entity_id"] for edge in recipe["edges"]]
    if (type(geometry) is not dict or geometry.keys() != set(ids)
            or any(not valid_hash(digest) for digest in geometry.values())
            or type(roles) is not dict or roles.keys() != geometry.keys()
            or any(role not in (None, "outline") for role in roles.values())):
        raise _invalid("须逐边绑定确切原几何摘要及相容角色。")
    if _digest({key: value for key, value in row.items() if key != "record_hash"}) != row["record_hash"]:
        raise _invalid("方案身份、名称、原线顺序、来源或设置与记录摘要不匹配。")
    return SavedConvexLineContourPlan(row["id"], name, recipe_json,
                                     tuple((key, geometry[key], roles[key]) for key in ids), row["record_hash"])


def entry(plan):
    if type(plan) is not SavedConvexLineContourPlan:
        raise _invalid("不是工程斜边凸闭环方案。")
    row = {"id": plan.id, "name": plan.name, "recipe": json.loads(plan.recipe_json),
           "source_geometry": {key: digest for key, digest, _ in plan.sources},
           "stored_roles": {key: role for key, _, role in plan.sources}, "record_hash": plan.record_hash}
    if read(row) != plan:
        raise _invalid("工程斜边凸闭环方案不是规范记录。")
    return row


def source_issues(drawing, plan, *, code_prefix="CONVEX_LINE_PLAN_SOURCE_"):
    refs = {key for key, _, _ in plan.sources}
    entities, duplicates = {}, set()
    for item in drawing.entities:
        if item.id in refs:
            if item.id in entities:
                duplicates.add(item.id)
            entities[item.id] = item
    roles = dict(drawing.contour_roles)
    layers = {layer.name.casefold(): layer for layer in drawing.layers}
    issues = []
    for index, (key, digest, role) in enumerate(plan.sources):
        entity = entities.get(key)
        if entity is None:
            status = "MISSING"
        elif key in duplicates:
            status = "AMBIGUOUS"
        elif not isinstance(entity.geometry, Line) or cam.geometry_fingerprint([entity]) != digest:
            status = "CHANGED"
        elif roles.get(key) != role:
            status = "ROLE_CHANGED"
        else:
            layer = layers.get(entity.layer.casefold())
            status = ("LAYER_MISSING" if layer is None else "HIDDEN" if not layer.visible else
                      "LOCKED" if layer.locked else None)
        if status is not None:
            issues.append({"entity_id": key, "edge_index": index, "code": f"{code_prefix}{status}"})
    return issues
