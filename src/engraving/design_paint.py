"""Project-only 2D presentation, never part of an entity or its machining inputs."""
from dataclasses import dataclass
from hashlib import sha256
import json
import re
from typing import TYPE_CHECKING

from .geometry import geometry_dict, geometry_type

if TYPE_CHECKING:
    from .document import Entity

MAX_PAINTS = 256
MAX_MEMBERS = 32
_FIELDS = {"ids", "geometry_sha256", "fill_rgb", "stroke_rgb", "stroke_visible", "opacity"}


def _rgb(value):
    if value is None:
        return None
    if type(value) is not str or re.fullmatch(r"#[0-9a-fA-F]{6}", value) is None:
        raise ValueError("设计颜色必须使用 #RRGGBB。")
    return value.upper()


@dataclass(frozen=True, slots=True)
class DesignPaint:
    ids: tuple[str, ...]
    geometry_sha256: str
    fill_rgb: str | None
    stroke_rgb: str | None
    stroke_visible: bool
    opacity: int

    def __post_init__(self):
        if (type(self.ids) is not tuple or not 1 <= len(self.ids) <= MAX_MEMBERS
                or any(type(i) is not str or not 1 <= len(i) <= 128 or not i.isprintable()
                       or not i.strip() for i in self.ids)
                or len(set(self.ids)) != len(self.ids)):
            raise ValueError("设计外观需要 1–32 个不重复的有效对象 ID。")
        if type(self.geometry_sha256) is not str or re.fullmatch(r"[0-9a-f]{64}", self.geometry_sha256) is None:
            raise ValueError("外观缺少有效的几何绑定摘要。")
        if type(self.stroke_visible) is not bool or type(self.opacity) is not int or not 0 <= self.opacity <= 100:
            raise ValueError("轮廓开关或不透明度无效（应为 0–100 的整数）。")
        object.__setattr__(self, "fill_rgb", _rgb(self.fill_rgb))
        object.__setattr__(self, "stroke_rgb", _rgb(self.stroke_rgb))

    def as_dict(self):
        return dict(ids=list(self.ids), geometry_sha256=self.geometry_sha256, fill_rgb=self.fill_rgb,
                    stroke_rgb=self.stroke_rgb, stroke_visible=self.stroke_visible, opacity=self.opacity)

    @classmethod
    def from_dict(cls, row):
        if (type(row) is not dict or set(row) != _FIELDS or type(row["ids"]) is not list
                or not 1 <= len(row["ids"]) <= MAX_MEMBERS):
            raise ValueError("工程中的设计外观记录格式无效。")
        return cls(tuple(row["ids"]), row["geometry_sha256"], row["fill_rgb"],
                   row["stroke_rgb"], row["stroke_visible"], row["opacity"])


def validate_styles(paints):
    if type(paints) is not tuple or len(paints) > MAX_PAINTS:
        raise ValueError("工程设计外观记录类型无效或超限。")
    seen = set()
    for paint in paints:
        if type(paint) is not DesignPaint or not seen.isdisjoint(paint.ids):
            raise ValueError("设计外观记录无效或其成员重复。")
        seen.update(paint.ids)


def _numeric_form(value):
    # Stable across saving 2 and reopening as 2.0; do not round real distances.
    if type(value) is float and value.is_integer():
        return int(value)
    if type(value) is dict:
        return {k: _numeric_form(v) for k, v in value.items()}
    if type(value) in (list, tuple):
        return [_numeric_form(v) for v in value]
    return value


def geometry_digest(items):
    """Fingerprint ordered identity and native geometry only, never layer/color/role."""
    digest = sha256()
    for item in items:
        row = [item.id, geometry_type(item.geometry), _numeric_form(geometry_dict(item.geometry))]
        digest.update(json.dumps(row, sort_keys=True, ensure_ascii=True, allow_nan=False,
                                 separators=(",", ":")).encode("ascii"))
        digest.update(b"\n")
    return digest.hexdigest()


def binding_state(paint: DesignPaint, by_id: dict[str, "Entity"]) -> str:
    if any(key not in by_id for key in paint.ids):
        return "missing"
    items = [by_id[key] for key in paint.ids]
    if paint.fill_rgb is not None and len({e.layer.casefold() for e in items}) != 1:
        return "mixed_layers"
    return "current" if geometry_digest(items) == paint.geometry_sha256 else "changed"


def validate_bindings(paints, entities):
    """Never trust a stored digest alone as proof of a closed design region."""
    from .document import WorkbenchError
    from . import region_topology

    by_id = {e.id: e for e in entities}
    if len(by_id) != len(entities):
        raise ValueError("重复的实体 ID 无法绑定设计外观。")
    for p in paints:
        state = binding_state(p, by_id)
        if state in ("missing", "mixed_layers"):
            raise ValueError("设计外观成员缺失或填充跨层。")
        if state == "current" and p.fill_rgb is not None:
            try:
                valid = region_topology.inspect([by_id[key] for key in p.ids])["valid"]
            except WorkbenchError as error:
                raise ValueError(str(error)) from error
            if not valid:
                raise ValueError("设计填充不是已核的封闭区域。")
