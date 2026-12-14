"""Explicit trial configuration for one existing S17 on-line preview."""

from . import cam, engraving_intent, machining_setup
from .document import WorkbenchError
from .geometry import number, point, positive_radius

_CUT_FIELDS = ("depth_mm", "max_stepdown_mm", "safety_z_mm")
_SETUP_FIELDS = ("stock", "tool", "frame")
_OPTIONAL_FIELDS = ("feed_mm_min", "spindle_rpm")
_FIELDS = ("entity_ids", "mode", "compensation", "units", *_CUT_FIELDS, *_SETUP_FIELDS, "sources", *_OPTIONAL_FIELDS)
_SOURCE_KEYS = ("mode", "compensation", *_CUT_FIELDS, *_SETUP_FIELDS)
_SOURCE_VALUES = (*machining_setup.PARAMETER_SOURCES, machining_setup.OFFLINE_TRIAL_SOURCE)
_SCOPES = {"mode": "on_line", "compensation": "none", "units": "mm"}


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


def _trial_fields(recipe):
    fields = _mapping(recipe, _FIELDS, "recipe")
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

    milling = {"entity_ids": take(fields, "entity_ids", _ids)}
    milling.update({key: take(fields, key, _choice(value)) for key, value in _SCOPES.items()})
    milling.update({key: take(fields, key, _millimeters) for key in _CUT_FIELDS})
    milling["stock"] = group("stock", {"stock_id": machining_setup._identifier, "bounds_work_mm": machining_setup._box,
                                       "thickness_mm": positive_radius})
    milling["tool"] = group("tool", {"tool_id": machining_setup._identifier, "kind": _choice("flat_end"),
                                     "diameter_mm": _millimeters})
    milling["frame"] = group("frame", {"frame_id": machining_setup._identifier, "origin_drawing_xy_mm": lambda xy: list(point(xy)),
                                       "xy_axes": _choice("drawing_xy_aligned"), "z_zero": _choice("stock_top")})
    milling["sources"] = group("sources", dict.fromkeys(_SOURCE_KEYS, _choice(*_SOURCE_VALUES)))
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
    sources = fields["sources"]
    stock, tool, frame = (fields[key] for key in _SETUP_FIELDS)
    spec = {key: fields[key] for key in ("mode", "compensation", *_CUT_FIELDS)} | {
        "tool_diameter_mm": tool["diameter_mm"], "stock_bounds_mm": stock["bounds_work_mm"],
        "work_origin_mm": frame["origin_drawing_xy_mm"],
    }
    setup = {"units": fields["units"], "stock": stock, "tool": tool, "frame": frame,
             "sources": sources | {"tool_diameter_mm": sources["tool"], "stock_bounds_mm": sources["stock"],
                                   "work_origin_mm": sources["frame"]}}
    return report, spec, setup
