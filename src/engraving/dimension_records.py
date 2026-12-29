"""Associative project dimensions: store the question, never a cached answer.

The binding is the ordered entity identity/type and semantic feature, not a
coordinate or a drawing-list index. Display precision and label placement are
presentation metadata; they never edit the source curve or enter CAM.
"""
from __future__ import annotations

from dataclasses import dataclass
from math import isfinite

from .geometry import geometry_type

MAX_DIMENSIONS = 256
MAX_PREFIX = 64
MAX_DECIMALS = 12

_ARITY = {
    "distance": 2, "horizontal": 2, "vertical": 2, "length": 1,
    "line_angle": 2, "three_point_angle": 3, "arc_sweep": 1,
    "radius": 1, "diameter": 1,
}
_LABELS = {
    "distance": "距离", "horizontal": "水平距离", "vertical": "垂直距离", "length": "长度",
    "line_angle": "直线夹角", "three_point_angle": "三点夹角", "arc_sweep": "扫角",
    "radius": "半径", "diameter": "直径",
}
_KNOWN_TYPES = frozenset(("POINT", "LINE", "CIRCLE", "ARC", "ELLIPSE", "POLYLINE", "CURVECHAIN", "BEZIERPATH"))
_POINT_KINDS = frozenset(("distance", "horizontal", "vertical", "three_point_angle"))
_FEATURES = {"POINT": ("point",), "LINE": ("start", "end", "midpoint"), "CIRCLE": ("center",),
             "ARC": ("center",), "ELLIPSE": ("center",)}
_FIELDS = frozenset(("id", "kind", "ids", "types", "anchors", "placement_mm", "decimals", "prefix"))


def _valid_id(value):
    return type(value) is str and 1 <= len(value) <= 128 and value.isprintable() and bool(value.strip())


@dataclass(frozen=True, slots=True)
class Dimension:
    id: str
    kind: str
    ids: tuple[str, ...]
    types: tuple[str, ...]
    anchors: tuple[str, ...]
    placement_mm: tuple[float, float]
    decimals: int
    prefix: str

    def __post_init__(self):
        if not _valid_id(self.id) or type(self.kind) is not str or self.kind not in _ARITY:
            raise ValueError("持久标注需要稳定 ID 和受支持的标量尺寸类型。")
        n = _ARITY[self.kind]
        if (type(self.ids) is not tuple or len(self.ids) != n or not all(map(_valid_id, self.ids))
                or len(set(self.ids)) != n or type(self.types) is not tuple or len(self.types) != n
                or any(type(t) is not str or t not in _KNOWN_TYPES for t in self.types)):
            raise ValueError("标注必须记录有序、互异的对象 ID 和原类型，数量与标注类型一致。")
        if type(self.anchors) is not tuple:
            raise ValueError("标注特征引用必须是不可变有序序列。")
        if self.kind in _POINT_KINDS:
            if (len(self.anchors) != n or
                    any(type(a) is not str or a not in _FEATURES.get(t, ()) for t, a in zip(self.types, self.anchors))):
                raise ValueError("持久位置尺寸必须逐项指定对象的明确特征；不能按最近点猜测。")
        elif self.anchors:
            raise ValueError("此标注针对整条曲线，不接受点特征。")
        if (self.kind == "line_angle" and self.types != ("LINE", "LINE")
                or self.kind in ("radius", "diameter") and self.types[0] not in ("ARC", "CIRCLE")
                or self.kind == "arc_sweep" and self.types != ("ARC",)
                or self.kind == "length" and self.types[0] not in ("LINE", "CIRCLE", "ARC", "POLYLINE", "CURVECHAIN")):
            raise ValueError("引用对象的类型不支持这类尺寸。")
        if (type(self.placement_mm) is not tuple or len(self.placement_mm) != 2 or
                any(type(v) not in (int, float) for v in self.placement_mm)):
            raise ValueError("标注文字位置需要显式的毫米 X、Y。")
        try:
            xy = tuple(float(v) for v in self.placement_mm)
        except OverflowError as error:
            raise ValueError("标注位置超出可表示的坐标范围。") from error
        if (not all(map(isfinite, xy)) or any(type(v) is int and f != v for v, f in zip(self.placement_mm, xy))):
            raise ValueError("标注位置必须是有限且可表示的坐标。")
        object.__setattr__(self, "placement_mm", xy)
        if type(self.decimals) is not int or not 0 <= self.decimals <= MAX_DECIMALS:
            raise ValueError(f"显示小数位必须是 0–{MAX_DECIMALS} 的整数。")
        if type(self.prefix) is not str or len(self.prefix) > MAX_PREFIX or (self.prefix and not self.prefix.isprintable()):
            raise ValueError("标注前缀须为不超过 64 字的单行可打印文字。")

    def as_dict(self):
        return dict(id=self.id, kind=self.kind, ids=list(self.ids), types=list(self.types),
                    anchors=list(self.anchors), placement_mm=list(self.placement_mm),
                    decimals=self.decimals, prefix=self.prefix)

    @classmethod
    def from_dict(cls, row):
        if (type(row) is not dict or set(row) != _FIELDS or
                any(type(row[key]) is not list or len(row[key]) > 3 for key in ("ids", "types", "anchors")) or
                type(row["placement_mm"]) is not list or len(row["placement_mm"]) != 2):
            raise ValueError("工程标注结构无效；不接受缓存测值、设备参数或额外字段。")
        return cls(row["id"], row["kind"], tuple(row["ids"]), tuple(row["types"]), tuple(row["anchors"]),
                   tuple(row["placement_mm"]), row["decimals"], row["prefix"])


def validate_dimensions(dimensions):
    if type(dimensions) is not tuple or len(dimensions) > MAX_DIMENSIONS:
        raise ValueError("工程标注记录格式无效或数量超限。")
    seen = set()
    for dim in dimensions:
        if type(dim) is not Dimension or dim.id in seen:
            raise ValueError("尺寸标注无效或标注 ID 重复。")
        seen.add(dim.id)


def project(dim: Dimension, by_id: dict):
    """Compute a live label or a visible reason. Never reuse a previous reading."""
    from .dimension_measure import measure
    from .document import WorkbenchError

    def problem(state, reason):
        return dict(state=state, reason=reason, measurement=None, text=f"【标注无有效测值】{reason}")

    missing = [key for key in dim.ids if key not in by_id]
    if missing:
        return problem("missing", "关联对象已缺失：" + "、".join(missing))
    items = tuple(by_id[key] for key in dim.ids)
    if any(e.id != key or geometry_type(e.geometry) != t for e, key, t in zip(items, dim.ids, dim.types)):
        return problem("incompatible", "关联对象的标识或图元类型已变化；未自动绑定其他对象。")
    try:
        reading = measure(items, dim.kind, dim.anchors)
        value, unit = reading["value"], reading["unit"]
        if type(value) not in (int, float) or not isfinite(value) or unit not in ("mm", "deg"):
            return problem("invalid", "当前对象未产生受支持的有限标量测值。")
    except (ValueError, OverflowError, WorkbenchError) as error:
        return problem("invalid", str(error))
    # The label may round down to zero; the original floating measurement remains available to callers.
    number_text = f"{value:z.{dim.decimals}f}"
    label = f"{_LABELS[dim.kind]} {number_text}" + ("°" if unit == "deg" else " mm")
    return dict(state="current", reason="", measurement=reading, text=(dim.prefix + " · " if dim.prefix else "") + label)
