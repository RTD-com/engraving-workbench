"""Read-only projection for the A-109 inspector, never a second model or a write API."""

from collections import Counter
from dataclasses import dataclass
from math import isfinite

from .document import Drawing
from .geometry import bounds_of, geometry_type


@dataclass(frozen=True, slots=True)
class Mixed:
    values: tuple

    @property
    def kind(self):
        return "empty" if not self.values else "same" if len(self.values) == 1 else "mixed"

    @property
    def value(self):
        return self.values[0] if self.kind == "same" else None


def _mixed(values):
    # Distinct actual values, in first occurrence order; no comparison of rounded labels.
    return Mixed(tuple(dict.fromkeys(values)))


@dataclass(frozen=True, slots=True)
class SelectionProperties:
    ids: tuple[str, ...]
    missing: int
    types: Mixed
    layers: Mixed
    colors: Mixed
    groups: Mixed   # None explicitly means not grouped (direct membership)
    sizes: Mixed    # per-object bounding-box dimensions in mm, not selection extents
    editable_count: int
    hidden_count: int
    locked_count: int
    overall_size: tuple[float, float] | None

    @property
    def count(self):
        return len(self.ids)


@dataclass(frozen=True, slots=True)
class LayerRow:
    name: str
    color: int
    off: bool
    frozen: bool
    locked: bool
    count: int

    @property
    def visible(self):
        return not (self.off or self.frozen)

    @property
    def editable(self):
        return self.visible and not self.locked


def _size(bounds):
    if bounds is None:
        return None
    width, height = bounds.width, bounds.height
    return (width, height) if all(isfinite(x) for x in (width, height)) else None


def selection_properties(drawing: Drawing, ids: tuple[str, ...]):
    by_id = {entity.id: entity for entity in drawing.entities}
    entities = tuple(by_id[key] for key in ids if key in by_id)
    layers = {layer.name.casefold(): layer for layer in drawing.layers}
    groups = {key: group.id for group in drawing.groups for key in group.entity_ids}
    kinds, layer_names, colors, memberships, sizes = [], [], [], [], []
    combined = None
    editable = hidden = locked = 0
    bounds_complete = True
    for entity in entities:
        layer = layers.get(entity.layer.casefold())
        kinds.append(geometry_type(entity.geometry))
        layer_names.append(layer.name if layer is not None else entity.layer)
        colors.append(entity.color)
        memberships.append(groups.get(entity.id))
        # Same layer write precondition as Commands._require_editable.
        if layer is None or not layer.visible:
            hidden += 1
        if layer is not None and layer.locked:
            locked += 1
        if layer is not None and layer.visible and not layer.locked:
            editable += 1
        try:
            bounds = bounds_of(entity.geometry)
            size = _size(bounds)
            if size is None or not all(isfinite(x) for x in
                    (bounds.min_x, bounds.min_y, bounds.max_x, bounds.max_y)):
                bounds_complete = False
                size = None
            else:
                combined = bounds if combined is None else combined.union(bounds)
        except (ValueError, OverflowError):
            bounds_complete = False
            size = None
        sizes.append(size)
    missing = len(ids) - len(entities)
    return SelectionProperties(tuple(entity.id for entity in entities), missing, _mixed(kinds), _mixed(layer_names),
                               _mixed(colors), _mixed(memberships), _mixed(sizes), editable, hidden, locked,
                               _size(combined) if bounds_complete and not missing else None)


def layer_rows(drawing: Drawing):
    counts = Counter(entity.layer.casefold() for entity in drawing.entities)
    return tuple(LayerRow(l.name, l.color, l.off, l.frozen, l.locked, counts[l.name.casefold()])
                 for l in drawing.layers)


def aci_text(value):
    if value == 0:
        return "0（随块）"
    if value == 256:
        return "256（随图层）"
    return str(value)


def size_text(value):
    if value is None or not all(isfinite(v) for v in value):
        return "无法表示"
    # Keep enough significant digits to distinguish small real features and large drawings.
    return f"{value[0]:.8g} × {value[1]:.8g} mm"


def mixed_text(field, formatter=str):
    if field.kind == "empty":
        return "—"
    if field.kind == "same":
        return formatter(field.value)
    return f"混合（{len(field.values)} 种）"


def group_title(drawing, group_id):
    if group_id is None:
        return "未分组"
    group = next((item for item in drawing.groups if item.id == group_id), None)
    if group is None:
        return "分组已不存在"
    parent = next((item for item in drawing.groups if item.id == group.parent_id), None)
    return (f"{group.name} [{group.id}]" +
            (f" · 父组 {parent.name} [{parent.id}]" if parent else " · 顶层"))
