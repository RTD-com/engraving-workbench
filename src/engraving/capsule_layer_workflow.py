"""Select one plaque by explicit roles in the current, already loaded drawing."""

from ezdxf.lldxf.validator import is_valid_layer_name

from .document import Drawing, WorkbenchError
from .geometry import Arc, Circle, Line, Polyline, geometry_type


MAX_ROLE_LAYER_NAME = 255
_ROLES = (
    ("outline", "外框", Polyline, 1, "一条闭合多段线"),
    ("holes", "圆孔", Circle, 2, "两个完整圆"),
    ("line", "直刻线", Line, 1, "一条独立直线"),
    ("arc", "半圆刻纹", Arc, 1, "一条独立圆弧"),
)
_KEYS = {role for role, *_ in _ROLES}


def validated_role_layer_names(role_layers: dict) -> dict[str, str]:
    if type(role_layers) is not dict or role_layers.keys() != _KEYS:
        raise WorkbenchError("INVALID_ARGUMENT", "须明确给出外框、圆孔、直刻线和半圆刻纹四个图层名。")

    requested = {}
    for role, label, *_ in _ROLES:
        name = role_layers[role]
        if (type(name) is not str or not 1 <= len(name) <= MAX_ROLE_LAYER_NAME
                or not name.strip() or not name.isprintable() or not is_valid_layer_name(name)):
            raise WorkbenchError("INVALID_ARGUMENT", f"{label}的图层名不合法。")
        normalized = name.casefold()
        if normalized in requested:
            raise WorkbenchError("CAPSULE_ROLE_LAYER_DUPLICATE",
                                 f"{label}与{requested[normalized]}须指定不同图层。")
        requested[normalized] = label
    return requested


def resolve_capsule_roles(drawing: Drawing, role_layers: dict) -> tuple[dict, dict]:
    requested = validated_role_layer_names(role_layers)
    live_layers = {}
    for layer in drawing.layers:
        key = layer.name.casefold()
        if key not in requested:
            continue
        if key in live_layers:
            raise WorkbenchError("CAPSULE_ROLE_LAYER_DUPLICATE", f"{requested[key]}的图层名对应多个图层。")
        live_layers[key] = layer

    # Retain only enough objects to resolve an unambiguous match; count even
    # wrong-type members rather than filtering them out and guessing a role.
    caps = {role_layers[role].casefold(): count for role, _, _, count, _ in _ROLES}
    candidates = {k: [] for k in requested}
    counts = dict.fromkeys(requested, 0)
    for entity in drawing.entities:
        key = entity.layer.casefold()
        if key in counts:
            counts[key] += 1
            if len(candidates[key]) < caps[key]:
                candidates[key].append(entity)

    evidence = {}
    for role, label, kind, count, shape in _ROLES:
        key = role_layers[role].casefold()
        layer = live_layers.get(key)
        if layer is None:
            raise WorkbenchError("CAPSULE_ROLE_LAYER_MISSING", f"{label}图层不存在。")
        if not layer.visible:
            raise WorkbenchError("CAPSULE_ROLE_LAYER_HIDDEN", f"{label}图层「{layer.name}」隐藏或冻结。")
        if counts[key] != count:
            raise WorkbenchError("CAPSULE_ROLE_ENTITY_COUNT", f"{label}图层「{layer.name}」"
                                 f"应有 {count} 个对象，实际有 {counts[key]} 个。")
        rows = candidates[key]
        if any(not isinstance(e.geometry, kind) or (kind is Polyline and not e.geometry.closed) for e in rows):
            raise WorkbenchError("CAPSULE_ROLE_ENTITY_TYPE", f"{label}图层「{layer.name}」须为{shape}。")
        if role == "holes":
            rows.sort(key=lambda e: (*e.geometry.center, e.id))
        evidence[role] = {
            "role": role, "layer": layer.name,
            "entities": [{"entity_id": e.id, "type": geometry_type(e.geometry)} for e in rows],
        }

    ids = {role: [item["entity_id"] for item in evidence[role]["entities"]] for role in evidence}
    return {
        "outline_entity_id": ids["outline"][0], "hole_entity_ids": ids["holes"],
        "line_entity_id": ids["line"][0], "arc_entity_id": ids["arc"][0],
    }, evidence
