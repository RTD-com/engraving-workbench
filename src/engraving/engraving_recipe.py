"""Explicit trial configuration for the existing offline engraving previews."""

from fractions import Fraction as F
import json
from math import isfinite

from . import (
    cam, convex_line_contour_toolpath, engraving_intent, engraving_region, machining_setup, pocket,
    pocket_l_island, pocket_l_perimeter, pocket_mixed_islands, pocket_rectangular_island, pocket_split_convex,
    pocket_split_convex_round_island, pocket_u_island, toolpath_model,
)
from .document import WorkbenchError
from .geometry import Circle, number, point, positive_radius

MAX_PAIR_HANDOFF_BYTES = 256 * 1024
SPLIT_CONVEX_PAIR_KIND = "split_convex_line_pocket"

_CUT_FIELDS = ("depth_mm", "max_stepdown_mm", "safety_z_mm")
_SETUP_FIELDS = ("stock", "tool", "frame")
_OPTIONAL_FIELDS = ("feed_mm_min", "spindle_rpm")
_FIELDS = ("entity_ids", "mode", "compensation", "units", *_CUT_FIELDS, *_SETUP_FIELDS, "sources", *_OPTIONAL_FIELDS)
_SOURCE_KEYS = ("mode", "compensation", *_CUT_FIELDS, *_SETUP_FIELDS)
_REGION_SOURCE_KEYS = ("mode", *_CUT_FIELDS, *_SETUP_FIELDS, "stepover_mm")
_REGION_FIELDS = (set(_FIELDS) - {"entity_ids", "compensation"}) | {"stepover_mm"}
_SOURCE_VALUES = (*machining_setup.PARAMETER_SOURCES, machining_setup.OFFLINE_TRIAL_SOURCE)
_SCOPES = {"mode": "on_line", "compensation": "none", "units": "mm"}


def load_pair_json(text, *, max_bytes=None):
    """Decode a bounded finite text used by both paired handoff and preset."""
    if max_bytes is None:
        max_bytes = MAX_PAIR_HANDOFF_BYTES
    if type(text) is not str:
        raise ValueError("交接须为有效 UTF-8 文本。")
    if len(text) > max_bytes:
        raise ValueError("交接 JSON 不得超过 256 KiB。")

    def distinct(pairs):
        parsed = dict(pairs)
        if len(parsed) != len(pairs):
            raise ValueError("JSON 字段不能重复。")
        return parsed

    def finite(spelling):
        value = float(spelling)
        digits = spelling.lower().partition("e")[0]
        if not isfinite(value) or (value == 0 and any(ch in "123456789" for ch in digits)):
            raise ValueError("JSON 数值须有限且能表示，非零值不能变成零。")
        return value

    try:
        if len(text.encode("utf-8")) > max_bytes:
            raise ValueError("交接 JSON 不得超过 256 KiB。")
    except UnicodeError:
        raise ValueError("交接须为有效 UTF-8 文本。") from None
    try:
        parsed = json.loads(text, object_pairs_hook=distinct, parse_float=finite, parse_constant=finite)
        json.dumps(parsed, ensure_ascii=False, allow_nan=False).encode("utf-8")
    except (json.JSONDecodeError, RecursionError, UnicodeError):
        raise ValueError("请粘贴一个完整、有效的 JSON 对象。") from None
    return parsed


def _invalid(field):
    return WorkbenchError("INVALID_ENGRAVING_RECIPE", f"试算配方字段无效或包含未支持的内容：{field}。")


def _mapping(value, fields, path, *, absent_ok=False):
    if value is None and absent_ok:
        return {}
    if type(value) is not dict or not value.keys() <= set(fields):
        raise _invalid(path)
    return value


def _one_of(value, allowed):
    if type(value) is not str or value not in allowed:
        raise ValueError
    return value


def _choice(*allowed):
    def verify(value):
        return _one_of(value, allowed)
    return verify


def _ids(value):
    if (type(value) is not list or not 1 <= len(value) <= cam.MAX_SEGMENTS
            or not all(type(key) is str and 1 <= len(key) <= 128 for key in value)
            or len(set(value)) != len(value)):
        raise ValueError
    return list(value)


def _millimeters(value):
    n = number(value)
    if not cam.EPSILON < n <= 1_000_000:
        raise ValueError
    return n


def _trial_fields(recipe, *, region=False, split_convex=False, round_island=False):
    if region:
        fields = _mapping(recipe, _REGION_FIELDS, "recipe")
        source_keys = _REGION_SOURCE_KEYS
    else:
        fields = _mapping(recipe, _FIELDS, "recipe")
        source_keys = _SOURCE_KEYS
    missing = []

    def take(obj, key, validator, *, parent="", optional=False):
        value = obj.get(key)
        field = parent + key
        if value is None:
            if not optional:
                missing.append(field)
            return None
        try:
            return validator(value)
        except (ValueError, TypeError, OverflowError):
            raise _invalid(field) from None

    def group(name, schema):
        obj = _mapping(fields.get(name), schema, name, absent_ok=True)
        return {key: take(obj, key, validator, parent=name+".") for key, validator in schema.items()}

    if region:
        if round_island:
            modes = (pocket_split_convex_round_island.MODE,)
        else:
            modes = (SPLIT_CONVEX_PAIR_KIND,) if split_convex else engraving_region.S18_CANDIDATE_MODES
        milling = {"mode": take(fields, "mode", _choice(*modes)),
                   "units": take(fields, "units", _choice("mm")),
                   "stepover_mm": take(fields, "stepover_mm", _millimeters)}
    else:
        milling = {"entity_ids": take(fields, "entity_ids", _ids)}
        milling.update({key: take(fields, key, _choice(value)) for key, value in _SCOPES.items()})
    milling.update({key: take(fields, key, _millimeters) for key in _CUT_FIELDS})
    milling["stock"] = group("stock", {"stock_id": machining_setup._identifier, "bounds_work_mm": machining_setup._box,
                                       "thickness_mm": positive_radius})
    milling["tool"] = group("tool", {"tool_id": machining_setup._identifier, "kind": _choice("flat_end"),
                                     "diameter_mm": _millimeters})
    milling["frame"] = group("frame", {"frame_id": machining_setup._identifier, "origin_drawing_xy_mm": lambda xy: list(point(xy)),
                                       "xy_axes": _choice("drawing_xy_aligned"), "z_zero": _choice("stock_top")})
    milling["sources"] = group("sources", dict.fromkeys(source_keys, _choice(*_SOURCE_VALUES)))
    machine = {key: take(fields, key, positive_radius, optional=True) for key in _OPTIONAL_FIELDS}
    return milling, machine, missing


def _select(rows, entity_ids):
    if entity_ids is None:
        return
    by_id = {row["entity_id"]: row for row in rows}
    for key in entity_ids:
        item = by_id.get(key)
        if (item is None or item["role"] != "on_line" or not item["layer_visible"] or item["layer_locked"]
                or item["stored_contour_role"] not in (None, "on_line")):
            raise WorkbenchError("ENGRAVING_RECIPE_TARGET",
                                 f"对象 {key} 不是当前允许的明确沿线目标；不返回部分试算。")


def review(doc, assignments, draft_hash, recipe):
    if (type(draft_hash) is not str or len(draft_hash) != 64 or any(c not in "0123456789abcdef" for c in draft_hash)):
        raise _invalid("draft_hash")
    intent = engraving_intent.snapshot(doc, assignments, draft_hash)
    fields, machine, missing = _trial_fields(recipe)
    _select(intent["rows"], fields["entity_ids"])
    report = {
        "scope": "offline_engraving_recipe_review", "schema_version": 1, "document_id": intent["document_id"],
        "revision": intent["revision"], "draft_hash": draft_hash, "declared_units": fields["units"],
        "entity_ids": fields["entity_ids"], "configuration": fields, "missing_fields": missing,
        "machine_parameters": machine, "machine_ready": False, "toolpath_generated": False,
        "configuration_complete": not missing,
    }
    report["recipe_hash"] = cam.canonical_digest(report)
    if missing:
        return report, None, None
    spec, setup = _machining_declarations(fields)
    return report, spec, setup


def _machining_declarations(fields):
    sources = fields["sources"]
    stock, tool, frame = (fields[key] for key in _SETUP_FIELDS)
    spec = {key: fields[key] for key in ("mode", *_CUT_FIELDS)} | {
        "tool_diameter_mm": tool["diameter_mm"], "stock_bounds_mm": stock["bounds_work_mm"],
        "work_origin_mm": frame["origin_drawing_xy_mm"], "compensation": fields.get("compensation", "none"),
    }
    if "stepover_mm" in fields:
        spec["stepover_mm"] = fields["stepover_mm"]
    # In pocket modes the selected S18 algorithm controls its own radius inset.
    # The legacy compensation key only controls explicit profile compensation.
    setup = {"units": fields["units"], "stock": stock, "tool": tool, "frame": frame,
             "sources": sources | {"tool_diameter_mm": sources["tool"], "stock_bounds_mm": sources["stock"],
                                   "work_origin_mm": sources["frame"],
                                   "compensation": sources.get("compensation", sources["mode"])}}
    return spec, setup


def review_region(doc, assignments, draft_hash, pocket_id, island_ids, region_hash, recipe):
    verified = engraving_region.inspect(doc, assignments, draft_hash, pocket_id, island_ids)
    if type(region_hash) is not str or region_hash != verified["region_hash"]:
        raise WorkbenchError("STALE_ENGRAVING_REGION", "当前外框或保留岛复核已变化，请重新核对本区域。")
    eligible = verified["s18_candidate_mode"]
    if verified["topology_valid"] is not True or eligible not in engraving_region.S18_CANDIDATE_MODES:
        raise WorkbenchError("ENGRAVING_REGION_NOT_ELIGIBLE", "必须是已通过复核的原闭合区域，且有受支持的 S18 候选。")
    fields, machine, missing = _trial_fields(recipe, region=True)
    if fields["mode"] is not None and fields["mode"] != eligible:
        raise WorkbenchError("ENGRAVING_REGION_MODE_MISMATCH", "须明确选择当前区域已确认的 S18 候选；不替换算法。")
    if fields["tool"]["diameter_mm"] is not None and fields["stepover_mm"] is not None:
        if fields["stepover_mm"] > fields["tool"]["diameter_mm"]:
            raise WorkbenchError("INVALID_STEPOVER", "区域扫描步距不能超过明确声明的刀径。")
    report = {
        "scope": "offline_engraving_region_recipe_review", "schema_version": 1,
        "document_id": verified["document_id"], "revision": verified["revision"], "draft_hash": draft_hash,
        "region_hash": region_hash, "s18_candidate_mode": eligible, "declared_units": fields["units"],
        "entity_ids": [pocket_id, *island_ids], "configuration": fields, "missing_fields": missing,
        "machine_parameters": machine, "machine_ready": False, "toolpath_generated": False,
        "configuration_complete": not missing,
    }
    report["recipe_hash"] = cam.canonical_digest(report)
    if missing:
        return report, None, None
    spec, setup = _machining_declarations(fields)
    return report, spec, setup


def review_split_convex_region(doc, assignments, draft_hash, edges, recipe, *, region_hash=None, island_id=None):
    """Bind one complete native split-line rim to the same explicit role handoff."""
    intent = engraving_intent.snapshot(doc, assignments, draft_hash)
    ordered = convex_line_contour_toolpath.order(edges)
    ids = [key for key, _ in ordered]
    by_id = {row["entity_id"]: row for row in intent["rows"]}
    round_island = island_id is not None
    if ({key for key, row in by_id.items() if row["role"] == "island"} != ({island_id} if round_island else set())
            or {key for key, row in by_id.items() if row["role"] == "pocket"} != set(ids)):
        message = ("圆岛清料须且仅须明确标注全部原边为 pocket，并指定唯一原生 CIRCLE 为 island。" if round_island else
                   "无岛清料须把每一条原边明确标为 pocket，不可有其它口袋边或保留岛。")
        raise WorkbenchError("ENGRAVING_RECIPE_TARGET", message)
    if round_island and any(row["endpoint_intent"] != "keep" for row in by_id.values() if row["role"] == "on_line"):
        raise WorkbenchError("ENGRAVING_RECIPE_TARGET", "圆岛组合的沿线来源也须保留原端点，不启用拟闭合。")
    all_ids = [*ids, island_id] if round_island else ids
    for key in all_ids:
        role = by_id[key]
        allowed = (None, "region") if key == island_id else (None, "outline", "region")
        if (role["endpoint_intent"] != "keep" or not role["layer_visible"] or role["layer_locked"]
                or role["stored_contour_role"] not in allowed):
            raise WorkbenchError("ENGRAVING_RECIPE_TARGET", f"原对象 {key} 的端点意图、可见性、锁定或已存角色不允许清料。")
    wanted = set(all_ids)
    entities = {entity.id: entity for entity in doc.drawing.entities if entity.id in wanted}
    sources = [entities[key] for key in ids]
    # Each LINE is open by itself. Only the native chain in the supplied
    # orientation must close, exactly, with no proposed closure accepted.
    vertices, _, winding = convex_line_contour_toolpath._outline(sources, ordered)
    binding = {"scope": "offline_split_convex_pair_region", "document_id": intent["document_id"],
               "revision": intent["revision"], "draft_hash": draft_hash, "source_edges": edges,
               "outer_geometry_hash": cam.geometry_fingerprint(sources), "entity_ids": all_ids,
               "outer_winding": "clockwise" if winding < 0 else "counterclockwise"}
    algorithm = pocket_split_convex_round_island
    if round_island:
        island = entities[island_id]
        if type(island.geometry) is not Circle:
            raise WorkbenchError("POCKET_ISLAND_TYPE", "唯一明确保留岛必须为原生 CIRCLE。")
        algorithm.require_original_disk(tuple(map(F, island.geometry.center)), pocket_split_convex._planes(vertices, winding),
                                        F(island.geometry.radius))
        binding |= {"scope": "offline_split_convex_round_island_pair_region", "island_id": island_id,
                    "island_geometry_hash": cam.geometry_fingerprint([island])}
    current = cam.canonical_digest(binding)
    if region_hash is not None and region_hash != current:
        message = ("原 LINE、原圆、顺序、方向或图纸摘要改变，须重新准备。" if round_island else
                   "原 LINE、顺序、方向或图纸摘要改变，须重新准备。")
        raise WorkbenchError("STALE_ENGRAVING_REGION", message)
    fields, observations, missing = _trial_fields(recipe, region=True, split_convex=True, round_island=round_island)
    if fields["tool"]["diameter_mm"] is not None and fields["stepover_mm"] is not None:
        if fields["stepover_mm"] > fields["tool"]["diameter_mm"]:
            raise WorkbenchError("INVALID_STEPOVER", "区域扫描步距不得超过明确刀径。")
    report = binding | {"region_hash": current, "configuration": fields, "missing_fields": missing,
                        "machine_parameters": observations, "machine_ready": False, "toolpath_generated": False}
    report["recipe_hash"] = cam.canonical_digest(report)
    if missing:
        return report, None, None
    spec, setup = _machining_declarations(fields)
    return report, spec | {"mode": algorithm.MODE if round_island else pocket_split_convex.MODE}, setup


def verify_split_convex_witness(operation, report):
    """Check original scan-row references against the entire typed region model."""
    metadata, n = report.get("scan_rows"), report.get("row_count")
    if (type(n) is not int or not 1 <= n <= pocket.MAX_SCAN_ROWS or type(metadata) is not list or len(metadata) != n
            or report.get("verification") != pocket_split_convex.VERIFICATION
            or report.get("scanline_axis") != "work_x"
            or report.get("cutter_clearance_proof") != "strict_original_and_represented_inward_halfplanes"
            or report.get("coverage_verified") is not False or report.get("residual_material_possible") is not True
            or report.get("toolpath_exportable") is not False or report.get("writes_files") is not False):
        raise WorkbenchError("INVALID_TOOLPATH", "无岛斜凸区域缺少完整的真实扫描见证。")
    ids = operation.source.entity_ids
    for index, row in enumerate(metadata):
        if (type(row) is not dict or row.keys() != {"scan_row", "start_edge_indices", "end_edge_indices"}
                or type(row["scan_row"]) is not int or row["scan_row"] != index):
            raise WorkbenchError("INVALID_TOOLPATH", "无岛斜凸区域扫描索引不符。")
        for key in ("start_edge_indices", "end_edge_indices"):
            values = row[key]
            if (type(values) is not list or not 1 <= len(values) <= 2
                    or any(type(i) is not int or not 0 <= i < len(ids) for i in values)
                    or values != sorted(set(values))):
                raise WorkbenchError("INVALID_TOOLPATH", "扫描端点不属于当前依次声明的原 LINE。")
    rows = []
    safe = report["parameters"]["safety_z_mm"]
    for step in operation.steps:
        if (not isinstance(step, toolpath_model.Motion) or step.entity_id != ids[0]
                or step.arc is not None or step.path_closed is not False or step.path_ref is None
                or step.motion not in ("approach", "cut", "retract", "connect")
                or (step.motion == "connect" and (step.start[2] != safe or step.end[2] != safe))):
            raise WorkbenchError("INVALID_TOOLPATH", "区域类型、原线锚点或虚拟安全面动作不符。")
        if step.motion == "cut":
            row = step.path_ref[1]
            if step.start[1:] != step.end[1:] or step.start[0] == step.end[0] or (
                    (step.start[0] < step.end[0]) != (row % 2 == 0)):
                raise WorkbenchError("INVALID_TOOLPATH", "无岛区域扫描切线没有遵守原行方向。")
            rows.append(step.path_ref)
    if (not rows or rows[-1][0] >= cam.MAX_DEPTH_LEVELS or len(rows) != n*(rows[-1][0]+1)
            or any(ref != divmod(i, n) for i, ref in enumerate(rows))):
        raise WorkbenchError("INVALID_TOOLPATH", "无岛斜凸区域未按原层及扫描行提供完整切段。")


def split_convex_witness_hash(report):
    """Bind all returned original-edge and scan-row metadata, distinct from the ordinary lane digest."""
    keys = ("s14_model_hash", "model_hash", "region_hash", "outer_geometry_hash", "source_edges", "scan_rows",
            "scope", "verification", "row_count", "outer_winding", "boundary_path_anchor_id", "cutter_clearance_proof",
            "scanline_axis", "coverage_verified", "residual_material_possible", "machine_ready", "writes_files",
            "toolpath_exportable")
    if any(key not in report for key in keys):
        raise WorkbenchError("PREVIEW_MISMATCH", "无岛斜凸区域缺少当前整组见证。")
    return cam.canonical_digest({"scope": "offline_split_convex_pair_scan_witness", **{k: report[k] for k in keys}})


def round_island_pair_witness_hash(report):
    """Bind indexed original-rim and circle witnesses to the typed lane's exact scope."""
    algorithm = pocket_split_convex_round_island
    try:
        scan = algorithm.witness_digest(report["source_edges"], report)
        identity = {key: report[key] for key in ("draft_hash", "region_hash", "recipe_hash", "machine_parameters",
                                                "s14_model_hash", "entity_ids", "island_ids", "scope", "operation_id")}
        model = cam.canonical_digest({key: identity[key] for key in ("draft_hash", "region_hash", "recipe_hash",
                                                                    "machine_parameters", "s14_model_hash")})
        if (identity["scope"] == algorithm.SCOPE and report["scan_witness_hash"] == scan
                and report["model_hash"] == model):
            return cam.canonical_digest(identity | {"scan_witness_hash": scan, "model_hash": model})
    except (KeyError, TypeError, ValueError, OverflowError, RecursionError):
        pass
    raise WorkbenchError("PREVIEW_MISMATCH", "圆岛区域的原 LINE、原圆、配方或完整扫描见证已变化。")


def require_u_island_snapshot(context, recipe, recipe_hash, operation, report):
    """Bind the typed U model and conservative evidence to the reviewed declaration."""
    if not isinstance(operation, toolpath_model.PathOperation):
        raise WorkbenchError("PREVIEW_MISMATCH", "U 岛必须使用本次单道 S14 离线模型。")
    ids = (context["pocket_id"], *context["island_ids"])
    hashes = {key: context[key] for key in ("draft_hash", "region_hash")} | {"recipe_hash": recipe_hash}
    expected = {key: context[key] for key in ("document_id", "pocket_id", "island_ids")} | hashes
    frame = recipe["frame"] | {"origin_drawing_xy_mm": list(recipe["frame"]["origin_drawing_xy_mm"])}
    stock = recipe["stock"] | {"bounds_work_mm": list(recipe["stock"]["bounds_work_mm"])}
    expected |= {"revision": context["expected_revision"], "scope": "offline_engraving_region_toolpath",
                 "operation_id": operation.operation_id, "entity_ids": list(ids), "step_count": len(operation.steps),
                 "units": "mm", "intent": "clear_reviewed_region", "tool": recipe["tool"], "frame": frame,
                 "stock": stock, "source": operation.source.as_dict()}
    parameters = report.get("parameters")
    declared = {key: recipe[key] for key in (*_CUT_FIELDS, "stepover_mm", "mode")}
    if (any(report.get(key) != value for key, value in expected.items())
            or type(parameters) is not dict or any(parameters.get(key) != value for key, value in declared.items())
            or recipe["mode"] != pocket_u_island.MODE
            or report.get("machine_parameters") != {key: recipe.get(key) for key in _OPTIONAL_FIELDS}
            or len(ids) != 2 or operation.source.entity_ids != ids or operation.source.kind != toolpath_model.OFFLINE_RECIPE_SOURCE
            or operation.frame.as_dict() != frame or operation.tool.as_dict() != recipe["tool"]):
        raise WorkbenchError("PREVIEW_MISMATCH", "U 岛切线不属于当前已核对的原对象、工件坐标或配方。")
    model_hash = cam.canonical_digest(toolpath_model.Toolpath((operation,)).as_dict())
    if (report.get("s14_model_hash") != model_hash or report.get("model_hash") != cam.canonical_digest(
            hashes | {"machine_parameters": report.get("machine_parameters"), "s14_model_hash": model_hash})):
        raise WorkbenchError("PREVIEW_MISMATCH", "U 岛切线与当前离线模型摘要不符。")
    if (report.get("verification") != pocket_u_island.VERIFICATION or report.get("keepout_buffer") != pocket_u_island.BUFFER
            or report.get("channel_scan_verified") is not True or report.get("coverage_verified") is not False
            or report.get("residual_material_possible") is not True or report.get("machine_ready") is not False):
        raise WorkbenchError("INVALID_TOOLPATH", "未取得进入 U 岛原凹道的可靠离线切线证据。")


def require_trial_pair_model(context, recipe, recipe_hash, kind, operation, report):
    """Check the whole actual lane, independently of any witness or trusted-size page."""
    if not isinstance(operation, toolpath_model.PathOperation):
        raise WorkbenchError("PREVIEW_MISMATCH", "本次离线复核需要完整的原 S14 模型。")
    region = kind != "on_line"
    fields, observations, missing = _trial_fields(recipe, region=region)
    if missing or fields["mode"] != kind:
        raise WorkbenchError("PREVIEW_MISMATCH", "本次离线复核须绑定明确完整的原配方。")
    spec, setup = _machining_declarations(fields)
    parameters = cam.parameters(spec, allow_offline_recipe=region)
    ids = [context["pocket_id"], *context["island_ids"]] if region else fields["entity_ids"]
    hashes = {"draft_hash": context["draft_hash"], "recipe_hash": recipe_hash, "machine_parameters": observations}
    expected = {**hashes, "scope": "offline_engraving_region_toolpath" if region else "offline_engraving_recipe_toolpath",
                "document_id": context["document_id"], "revision": context["expected_revision"],
                "operation_id": operation.operation_id, "entity_ids": ids, "step_count": len(operation.steps),
                "units": "mm", "intent": "clear_reviewed_region" if region else "trace", "tool": setup["tool"],
                "frame": setup["frame"], "stock": setup["stock"], "source": operation.source.as_dict(),
                "parameters": parameters, "machine_ready": False}
    if region:
        hashes["region_hash"] = context["region_hash"]
        expected |= {key: context[key] for key in ("pocket_id", "island_ids", "region_hash")}
    wire = toolpath_model.Toolpath((operation,)).as_dict()
    toolpath_model.parse_toolpath(wire)
    model = toolpath_model.Toolpath((operation,))
    s14 = cam.canonical_digest(wire)
    expected |= {"s14_model_hash": s14, "model_hash": cam.canonical_digest(hashes | {"s14_model_hash": s14})}
    if (any(report.get(key) != value for key, value in expected.items())
            or operation.source.kind != toolpath_model.OFFLINE_RECIPE_SOURCE
            or operation.source.entity_ids != tuple(ids)
            or operation.frame.as_dict() != setup["frame"] or operation.tool.as_dict() != setup["tool"]):
        raise WorkbenchError("PREVIEW_MISMATCH", "切线不属于当前已核原对象、实际配置或完整离线模型。")
    return len(model.to_json().encode("utf-8"))


def require_mixed_island_snapshot(context, recipe, recipe_hash, operation, report, roles):
    bytes_used = require_trial_pair_model(context, recipe, recipe_hash, pocket_mixed_islands.MODE, operation, report)
    if (report.get("verification") != pocket_mixed_islands.VERIFICATION
            or report.get("keepout_buffer") != pocket_mixed_islands.BUFFER
            or report.get("two_sided_island_scan_verified_ids") != context["island_ids"]
            or roles.get(report.get("rectangular_island_id")) != "rectangle"
            or roles.get(report.get("orthogonal_l_island_id")) != "orthogonal_l"
            or report.get("concavity_scan_verified") is not True or report.get("coverage_verified") is not False
            or report.get("residual_material_possible") is not True):
        raise WorkbenchError("INVALID_TOOLPATH", "未证实本次原矩形岛与正交 L 岛两侧及原凹角的实际切线。")
    return bytes_used


def check_pair_requests(operations, *, prepare=False, allow_mixed=False, allow_split_convex=False,
                        allow_round_island=False):
    rectangle, two_rectangles = pocket_rectangular_island.MODE, pocket_rectangular_island.PAIR_MODE
    fields = {"kind", "recipe"}
    selection = {"pocket_id"}
    if not prepare:
        fields.add("recipe_hash")
        selection.add("region_hash")
    single_island = fields | selection | {"island_id"}
    two_islands = fields | selection | {"island_ids"}
    schemas = {"on_line": fields, rectangle: single_island, pocket_l_island.MODE: single_island,
               pocket_u_island.MODE: single_island, pocket_l_perimeter.MODE: single_island, two_rectangles: two_islands,
               pocket_l_perimeter.PAIR_MODE: two_islands}
    if allow_mixed:
        schemas[pocket_mixed_islands.MODE] = two_islands
    if allow_split_convex:
        schemas[SPLIT_CONVEX_PAIR_KIND] = fields | {"edges"} | (set() if prepare else {"region_hash"})
    round_kind = pocket_split_convex_round_island.MODE
    if allow_round_island:
        schemas[round_kind] = fields | {"edges", "island_id"} | (set() if prepare else {"region_hash"})
    requirement = "须按顺序明确声明一道沿线与一道受支持的清料（单矩形岛、双矩形岛、单正交 L／U 岛或正交 L 外框与一至两个矩形岛）。"
    if allow_mixed:
        requirement += "临时交接与试算也接受原矩形外框内一矩形与一正交 L 岛。"
    if allow_split_convex:
        requirement += "临时交接与试算也接受明确顺序与方向的斜凸原线无岛外域。"
    if allow_round_island:
        requirement += "临时交接与试算也接受按序原 LINE 斜凸外域与一个明确原圆岛。"
    if type(operations) is not list or len(operations) != 2:
        raise WorkbenchError("INVALID_ARGUMENT", requirement)
    kinds = set()
    for request in operations:
        if type(request) is not dict or type(request.get("kind")) is not str:
            raise WorkbenchError("INVALID_ARGUMENT", "每道工序须明确给出类型和已核对配方。")
        kind = request["kind"]
        if kind in kinds or kind not in schemas or request.keys() != schemas[kind]:
            raise WorkbenchError("INVALID_ARGUMENT", requirement + "不能缺项、重复或加其他字段。")
        if type(request["recipe"]) is not dict or not prepare and request["recipe"].get("mode") != kind:
            raise WorkbenchError("INVALID_ENGRAVING_RECIPE", "配方须明确使用该道工序的同一模式。")
        if kind in (SPLIT_CONVEX_PAIR_KIND, round_kind):
            edges = convex_line_contour_toolpath.order(request["edges"])
            if kind == round_kind:
                island = request["island_id"]
                if type(island) is not str or not 1 <= len(island) <= 128 or island in {key for key, _ in edges}:
                    raise WorkbenchError("INVALID_ARGUMENT", "须明确提供一个不同于所有原外边的原 CIRCLE 岛 ID。")
            if not prepare and any(type(request[key]) is not str or len(request[key]) != 64
                                   or any(c not in "0123456789abcdef" for c in request[key])
                                   for key in ("region_hash", "recipe_hash")):
                raise WorkbenchError("INVALID_ARGUMENT", "须提供经准备的原 LINE 区域与配方完整摘要。")
        elif kind in (two_rectangles, pocket_l_perimeter.PAIR_MODE, pocket_mixed_islands.MODE):
            islands = request["island_ids"]
            if type(islands) is not list or len(islands) != 2:
                raise WorkbenchError("INVALID_ARGUMENT", "双岛工序须按核对顺序明确给出两个保留岛 ID。")
            engraving_region._object_ids(request["pocket_id"], islands)
        elif kind in (pocket_l_island.MODE, pocket_u_island.MODE, pocket_l_perimeter.MODE) or prepare and kind == rectangle:
            engraving_region._object_ids(request["pocket_id"], [request["island_id"]])
        kinds.add(kind)
    if "on_line" not in kinds:
        raise WorkbenchError("INVALID_ARGUMENT", requirement)


def pair_region_ids(request):
    # Validated single-island requests keep the explicit singular field.
    islands = (request["island_ids"]
               if request["kind"] in (pocket_rectangular_island.PAIR_MODE, pocket_l_perimeter.PAIR_MODE, pocket_mixed_islands.MODE)
               else [request["island_id"]])
    return request["pocket_id"], islands
