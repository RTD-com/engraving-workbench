"""S21 native mixed pair, isolated from portable recipes, CAM and machine reports."""

from . import cam, engraving_intent, engraving_recipe, engraving_recipe_pair_preset as preset, pocket_mixed_islands
from .document import SavedMixedRecipePairPlan, WorkbenchError

VARIANT = "mixed_rectangular_l_recipe_pair_v1"
SCOPE = "offline_project_mixed_recipe_pair_plan"
REVIEW_SCOPE = SCOPE + "_review"
_DECLARATION = {"assignments", "operations", "source_geometry", "stored_roles", "islands"}
_FIELDS = _DECLARATION | {"id", "name", "variant", "record_hash"}
_OBSERVATIONS = {"feed_mm_min", "spindle_rpm"}


def _invalid(why):
    return WorkbenchError("INVALID_PROJECT_MIXED_RECIPE_PLAN", why)


def check_pair(operations, *, archive=False):
    engraving_recipe.check_pair_requests(operations, prepare=archive, allow_mixed=True)
    if {row["kind"] for row in operations} != {"on_line", pocket_mixed_islands.MODE}:
        raise WorkbenchError("UNSUPPORTED_PROJECT_RECIPE_PLAN", "混合已核方案只接收一道沿线和一道明确的矩形／正交 L 双岛。")
    for row in operations:
        recipe = row["recipe"]
        if any(key in recipe and (archive or recipe[key] is not None) for key in _OBSERVATIONS):
            raise WorkbenchError("PROJECT_RECIPE_PLAN_MACHINE_PARAMETERS",
                                 "混合已核方案不留进给或主轴记录；须明确清空后重新核对及试算。")
        region = row["kind"] != "on_line"
        fields, _, missing = engraving_recipe._trial_fields(recipe, region=region)
        if missing or fields["mode"] != row["kind"]:
            raise _invalid("混合已核方案须包含两道完整、同模式的明确离线参数。")
        spec, _ = engraving_recipe._machining_declarations(fields)
        cam.parameters(spec, allow_offline_recipe=region)


def mixed_operation(operations):
    return next(row for row in operations if row["kind"] == pocket_mixed_islands.MODE)


def island_sources(entities):
    verified = pocket_mixed_islands.identify(entities)
    return [{"entity_id": island.id, "shape": "rectangle" if i == verified.rectangle_index else "orthogonal_l"}
            for i, island in enumerate(verified.islands)]


def _digest(body):
    return cam.canonical_digest({"scope": SCOPE, "schema_version": 1, **body})


def _decode_declaration(value):
    try:
        return engraving_recipe.load_pair_json(value)
    except (ValueError, TypeError, OverflowError, RecursionError):
        raise _invalid("混合已核方案声明必须为有界规范 JSON。") from None


def read(raw):
    if (type(raw) is not dict or raw.keys() != _FIELDS or raw["variant"] != VARIANT
            or not preset.valid_draft_id(raw["id"]) or not preset.valid_record_hash(raw["record_hash"])):
        raise _invalid("混合已核方案的种类、身份或字段不符。")
    body = {key: raw[key] for key in _DECLARATION}
    text = preset._compact(body)
    declaration = _decode_declaration(text)
    operations, assignments = declaration["operations"], declaration["assignments"]
    check_pair(operations, archive=True)
    annotations = engraving_intent._normalized(assignments)
    refs = preset._active_targets(declaration)
    if (annotations.keys() != refs.keys()
            or any(value[0] != refs[key] or value[1] == "preview_close" for key, value in annotations.items())):
        raise _invalid("只保留两道精确使用的原对象角色，不能共享对象或应用预览闭合。")
    sources, roles, islands = (declaration[key] for key in ("source_geometry", "stored_roles", "islands"))
    if (type(sources) is not dict or sources.keys() != refs.keys()
            or any(not preset.valid_record_hash(value) for value in sources.values())):
        raise _invalid("原对象几何摘要须与两道全部角色一一对应。")
    if (type(roles) is not dict or roles.keys() != refs.keys()
            or any(value not in preset._STORED_ROLE[refs[key]] for key, value in roles.items())):
        raise _invalid("两道原轮廓角色与声明不符。")
    if (type(islands) is not list or len(islands) != 2
            or any(type(row) is not dict or row.keys() != {"entity_id", "shape"}
                   or type(row["shape"]) is not str for row in islands)
            or [row["entity_id"] for row in islands] != mixed_operation(operations)["island_ids"]
            or {row["shape"] for row in islands} != {"rectangle", "orthogonal_l"}):
        raise _invalid("两种保留岛的稳定原 ID、实形或先后顺序不符。")
    name = preset.project_plan_name(raw["name"])
    if raw["record_hash"] != _digest({key: value for key, value in raw.items() if key != "record_hash"}):
        raise _invalid("混合已核方案的种类、名称或原声明摘要不符。")
    return SavedMixedRecipePairPlan(raw["id"], name, text, raw["record_hash"])


def entry(plan):
    if type(plan) is not SavedMixedRecipePairPlan:
        raise _invalid("此记录不是混合已核方案。")
    declaration = _decode_declaration(plan.declaration_json)
    if type(declaration) is not dict or declaration.keys() != _DECLARATION:
        raise _invalid("此记录不是规范的混合已核方案。")
    row = declaration | {"id": plan.id, "name": plan.name, "variant": VARIANT, "record_hash": plan.record_hash}
    if read(row) != plan:
        raise _invalid("此记录未保留规范的原声明。")
    return row


def build(plan_id, name, handoff, sources, contour_roles, islands):
    operations = []
    for op in handoff["operations"]:
        operations.append({key: value for key, value in op.items() if key not in ("recipe_hash", "region_hash")}
                          | {"recipe": {key: value for key, value in op["recipe"].items() if key not in _OBSERVATIONS}})
    body = {"id": plan_id, "name": name, "variant": VARIANT, "assignments": handoff["assignments"],
            "operations": operations, "source_geometry": sources,
            "stored_roles": {key: contour_roles.get(key) for key in sources}, "islands": islands}
    return read(body | {"record_hash": _digest(body)})


def source_issues(doc, row):
    issues, count = preset.project_plan_source_issues(doc, {"preset": row, "stored_roles": row["stored_roles"]})
    if count:
        return issues, count
    op = mixed_operation(row["operations"])
    by_id = {item.id: item for item in doc.drawing.entities}
    try:
        shapes = island_sources([by_id[key] for key in [op["pocket_id"], *op["island_ids"]]])
    except WorkbenchError:
        shapes = None
    if shapes != row["islands"]:
        return [{"code": "PROJECT_RECIPE_SOURCE_MIXED_SHAPE_CHANGED", "entity_id": None}], 1
    return (), 0
