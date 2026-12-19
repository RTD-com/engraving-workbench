"""Canonical local project declarations for one reviewed four-source S17 contour."""

import json
import re

from . import cam, capsule_contour_toolpath
from .document import SavedCapsuleContourPlan, WorkbenchError

SCOPE = "offline_project_capsule_contour_plan"
REVIEW_SCOPE = "offline_project_capsule_contour_plan_review"
VERSION = 1
NAME_LIMIT = 80
_FIELDS = {"id", "name", "recipe", "source_geometry", "stored_roles", "record_hash"}
_RECIPE_FIELDS = {"edges", "spec", "setup", "intent"}
_ROLES = (None, "outline")


def _invalid(message):
    return WorkbenchError("INVALID_PROJECT_CAPSULE_PLAN", message)


def valid_id(value):
    return type(value) is str and re.fullmatch(r"[0-9a-f]{32}", value) is not None


def valid_hash(value):
    return type(value) is str and re.fullmatch(r"[0-9a-f]{64}", value) is not None


def _entity_id(value):
    return type(value) is str and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}", value) is not None


def plan_name(name):
    if (type(name) is not str or not 1 <= len(name) <= NAME_LIMIT or name.strip() != name
            or not name.isprintable() or any(c in name for c in "/\\:")):
        raise WorkbenchError("INVALID_ARGUMENT", "已核长圆方案须有 1 至 80 字的明确名称，不含路径字符或首尾空格。")
    return name


def _json(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False, sort_keys=True, separators=(",", ":"))


def _digest(body):
    return cam.canonical_digest({"scope": SCOPE, "schema_version": VERSION, **body})


def _normalize(recipe):
    if type(recipe) is not dict or recipe.keys() != _RECIPE_FIELDS:
        raise _invalid("四件长圆归档只接收原对象声明、刀心试算设置及意图。")
    try:
        ordered = capsule_contour_toolpath.order(recipe["edges"])
        settings, setup = capsule_contour_toolpath.normalize_configuration(recipe["spec"], recipe["setup"], recipe["intent"])
    except (WorkbenchError, ValueError, TypeError, OverflowError) as error:
        raise _invalid(f"原长圆声明不符合 S17：{error}") from error
    if any(not _entity_id(key) for key, _ in ordered):
        raise _invalid("长圆原对象 ID 不符合统一刀路身份格式。")
    return {"edges": [{"entity_id": key, "reverse": reverse} for key, reverse in ordered],
            "spec": settings, "setup": setup, "intent": recipe["intent"]}


def _shape_hash(item):
    return cam.geometry_fingerprint([item])


def create(plan_id, name, recipe, drawing):
    recipe = _normalize(recipe)
    refs = [row["entity_id"] for row in recipe["edges"]]
    entities = {item.id: item for item in drawing.entities if item.id in refs}
    roles = dict(drawing.contour_roles)
    if entities.keys() != set(refs):
        raise _invalid("无法绑定四个确切的原图对象。")
    body = {"id": plan_id, "name": name, "recipe": recipe,
            "source_geometry": {key: _shape_hash(entities[key]) for key in refs},
            "stored_roles": {key: roles.get(key) for key in refs}}
    return read(body | {"record_hash": _digest(body)})


def read(row):
    if (type(row) is not dict or row.keys() != _FIELDS or not valid_id(row["id"])
            or not valid_hash(row["record_hash"])):
        raise _invalid("已核长圆方案字段或身份摘要无效。")
    name = plan_name(row["name"])
    recipe = _normalize(row["recipe"])
    if _json(recipe) != _json(row["recipe"]):
        raise _invalid("已核长圆方案没有保存原规范配置，不会丢字段或采用默认值。")
    geometry, roles = row["source_geometry"], row["stored_roles"]
    ids = [item["entity_id"] for item in recipe["edges"]]
    if (type(geometry) is not dict or geometry.keys() != set(ids)
            or any(not valid_hash(h) for h in geometry.values()) or type(roles) is not dict
            or roles.keys() != geometry.keys() or any(role not in _ROLES for role in roles.values())):
        raise _invalid("四个原对象必须逐一匹配确切几何摘要及相容原角色。")
    body = {k: v for k, v in row.items() if k != "record_hash"}
    if _digest(body) != row["record_hash"]:
        raise _invalid("已核长圆方案名称、来源或声明的记录摘要不匹配。")
    return SavedCapsuleContourPlan(row["id"], name, _json(recipe),
                                   tuple((key, geometry[key], roles[key]) for key in ids), row["record_hash"])


def entry(plan):
    if not isinstance(plan, SavedCapsuleContourPlan):
        raise _invalid("工程已核长圆方案记录无效。")
    row = {"id": plan.id, "name": plan.name, "recipe": json.loads(plan.recipe_json),
           "source_geometry": {key: h for key, h, _ in plan.sources},
           "stored_roles": {key: role for key, _, role in plan.sources}, "record_hash": plan.record_hash}
    if read(row) != plan:
        raise _invalid("工程已核长圆方案声明不是规范记录。")
    return row


def source_issues(drawing, plan):
    """Report actual original-source changes, not unrelated project revisions."""
    refs = {key for key, _, _ in plan.sources}
    entities = {item.id: item for item in drawing.entities if item.id in refs}
    layers = {layer.name.casefold(): layer for layer in drawing.layers}
    roles = dict(drawing.contour_roles)
    issues = []
    for key, expected, expected_role in plan.sources:
        item = entities.get(key)
        if item is None:
            code = "CAPSULE_PLAN_SOURCE_MISSING"
        elif _shape_hash(item) != expected:
            code = "CAPSULE_PLAN_SOURCE_CHANGED"
        elif roles.get(key) != expected_role:
            code = "CAPSULE_PLAN_SOURCE_ROLE_CHANGED"
        else:
            layer = layers[item.layer.casefold()]
            code = ("CAPSULE_PLAN_SOURCE_HIDDEN" if not layer.visible else
                    "CAPSULE_PLAN_SOURCE_LOCKED" if layer.locked else None)
        if code is not None:
            issues.append({"code": code, "entity_id": key})
    return issues
