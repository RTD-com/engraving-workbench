"""Explicit trial configuration for the existing offline engraving previews."""

import json
from math import isfinite

from . import cam, engraving_intent, engraving_region, machining_setup
from .document import WorkbenchError
from .geometry import number, point, positive_radius

MAX_PAIR_HANDOFF_BYTES = 256 * 1024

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


def _trial_fields(recipe, *, region=False):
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
        milling = {"mode": take(fields, "mode", _choice(*engraving_region.S18_CANDIDATE_MODES)),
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
