"""Historical section-relief settings for an authored design grid (not machining)."""
from dataclasses import asdict, dataclass
from math import isfinite
import re

from .geometry import number, point


@dataclass(frozen=True, slots=True)
class Recipe:
    mode: str
    profile: str
    direction: str
    entity_ids: tuple[str, ...]
    max_pitch_xy_mm: tuple[float, float]
    base_mm: float
    width_mm: float
    start_lift_mm: float
    end_lift_mm: float

    def __post_init__(self):
        ids = self.entity_ids
        if (not isinstance(ids, (tuple, list)) or not 1 <= len(ids) <= 32 or
                any(type(i) is not str or not re.fullmatch(r"[A-Za-z0-9_.-]{1,128}", i) for i in ids)
                or len(set(ids)) != len(ids)):
            raise ValueError("请明确选择 1–32 个不重复的设计轮廓。")
        object.__setattr__(self, "entity_ids", tuple(ids))
        pitch = point(self.max_pitch_xy_mm)
        if min(pitch) <= 0:
            raise ValueError("XY 最大设计采样间距必须为正毫米数。")
        object.__setattr__(self, "max_pitch_xy_mm", pitch)
        if self.mode not in ("region","feature_box","feature_free","directed_ridge"):
            raise ValueError("请选择区域、特征线包围盒/自由边界或有向单线。")
        if self.profile not in ("flat","triangle","ellipse","smooth"):
            raise ValueError("请选择平顶台阶、线性、四分之一椭圆或三次平滑过渡。")
        for key in ("base_mm","width_mm","start_lift_mm","end_lift_mm"):
            object.__setattr__(self, key, number(getattr(self, key)))
        if self.mode == "directed_ridge":
            if len(ids) != 1 or self.direction not in ("forward","reverse") or self.profile == "flat":
                raise ValueError("有向单线需要一个开口路径、正/反向和连续截面。")
        elif self.direction != "none" or self.start_lift_mm != self.end_lift_mm:
            raise ValueError("非有向模式不使用路径方向，两端升量必须相同。")
        if self.profile == "flat":
            if self.mode != "region" or any((self.width_mm,self.start_lift_mm,self.end_lift_mm)):
                raise ValueError("矩形区域截面只使用基高；过渡宽度与升量须为零。")
        elif self.width_mm <= 0:
            raise ValueError("截面过渡宽度必须为正。")
        if not all(isfinite(self.base_mm+x) for x in (self.start_lift_mm,self.end_lift_mm)):
            raise ValueError("设计高度数值超限。")

    def wire(self):
        result = asdict(self)
        result.update(entity_ids=list(self.entity_ids), max_pitch_xy_mm=list(self.max_pitch_xy_mm))
        return result

    @classmethod
    def read(cls, row):
        if type(row) is not dict or set(row) != set(cls.__dataclass_fields__):
            raise ValueError("区域/单线浮雕历史参数字段不完整或包含未知字段。")
        return cls(**row)
