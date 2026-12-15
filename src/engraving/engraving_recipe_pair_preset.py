"""Portable reviewed input declarations, not a project, operation or toolpath."""

from . import cam, engraving_intent, engraving_recipe
from .document import WorkbenchError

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
