"""Immutable, explicit instructions used to create a design height field."""
from dataclasses import dataclass
import re
from .geometry import number


def _ids(value):
    if (type(value) not in (list, tuple) or not 2 <= len(value) <= 16 or any(
            type(k) is not str or not re.fullmatch(r"[A-Za-z0-9_.-]{1,128}", k) for k in value)):
        raise ValueError("需要 2–16 个明确的来源网格 ID。")
    return tuple(value)


@dataclass(frozen=True, slots=True)
class ArtRecipe:
    mode: str
    grid_ids: tuple
    indices: tuple = ()
    reverse: tuple = ()
    station_pitch_mm: float | None = None
    zero_mm: float | None = None
    gain: float | None = None

    def __post_init__(self):
        ids = _ids(self.grid_ids)
        object.__setattr__(self, "grid_ids", ids)
        for k in ("indices", "reverse"):
            v = getattr(self, k)
            if type(v) not in (list, tuple) or len(v) > 16:
                raise ValueError("截面序列或纹理方向无效。")
            object.__setattr__(self, k, tuple(v))
        if any(type(x) is not bool for x in self.reverse):
            raise ValueError("方向标记必须是明确的布尔值。")
        if self.mode in ("loft_x", "loft_y"):
            if (len(self.indices) != len(ids) or len(self.reverse) != len(ids)
                    or any(type(x) is not int or x < 0 for x in self.indices)
                    or len(set(zip(ids,self.indices))) != len(ids)
                    or self.zero_mm is not None or self.gain is not None):
                raise ValueError("每个有序截面需要网格 ID、行/列索引与方向；不能重复截面。")
            step = number(self.station_pitch_mm)
            if step <= 0:
                raise ValueError("放样站间采样间距须大于零。")
            object.__setattr__(self, "station_pitch_mm", step)
        elif self.mode in ("texture_fit", "texture_tile"):
            if len(ids) != 2 or ids[0] == ids[1] or self.indices or len(self.reverse) != 2 or self.station_pitch_mm is not None:
                raise ValueError("纹理需要不同的基面和纹理网格，并明确 X/Y 方向。")
            for k in ("zero_mm", "gain"):
                object.__setattr__(self, k, number(getattr(self, k)))
        elif self.mode in ("sum", "overlay_minus_base", "higher", "lower", "replace"):
            if (len(ids) != 2 or ids[0] == ids[1] or self.indices or self.reverse or
                    any(v is not None for v in (self.station_pitch_mm, self.zero_mm, self.gain))):
                raise ValueError("高度合成需要按基面、叠放面的顺序指定两个不同网格，不接受隐含映射。")
        else:
            raise ValueError("未知艺术曲面方法。")

    def wire(self):
        return dict(mode=self.mode, grid_ids=list(self.grid_ids), indices=list(self.indices),
                    reverse=list(self.reverse), station_pitch_mm=self.station_pitch_mm,
                    zero_mm=self.zero_mm, gain=self.gain)

    @classmethod
    def read(cls, row):
        if type(row) is not dict or row.keys() != cls.__dataclass_fields__.keys():
            raise ValueError("艺术曲面历史字段不完整或包含未知字段。")
        return cls(**row)
