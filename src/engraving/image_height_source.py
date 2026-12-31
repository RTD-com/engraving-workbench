"""Persistent pixel evidence, independent of Qt, file paths and machining coordinates."""
from base64 import b64decode, b64encode
from dataclasses import dataclass, field
from hashlib import sha256
from math import isfinite
from struct import pack

from .geometry import number, point


@dataclass(frozen=True, slots=True)
class PixelMapping:
    columns: int
    rows: int
    mode: str  # decoded source pixels, top-down
    pixels: bytes = field(repr=False)
    anchor: str
    anchor_xy_mm: tuple[float, float]
    pitch_xy_mm: tuple[float, float]
    black_z_mm: float
    white_z_mm: float

    def __post_init__(self):
        if (any(type(n) is not int or not 2 <= n <= 128 for n in (self.columns, self.rows))
                or self.mode not in ("gray8", "rgb24") or type(self.pixels) is not bytes
                or len(self.pixels) != self.columns * self.rows * (1 if self.mode == "gray8" else 3)):
            raise ValueError("需要 2–128 行列的完整原始像素。")
        if self.anchor not in ("bottom_left", "top_left", "bottom_right", "top_right"):
            raise ValueError("请指定图像的定位角点。")
        for key in ("anchor_xy_mm", "pitch_xy_mm"):
            object.__setattr__(self, key, point(getattr(self, key)))
        for key in ("black_z_mm", "white_z_mm"):
            object.__setattr__(self, key, number(getattr(self, key)))
        if (not all(1e-6 <= s <= 1e6 for s in self.span)
                or max(abs(self.black_z_mm), abs(self.white_z_mm)) > 1e6
                or abs(self.white_z_mm - self.black_z_mm) < 1e-6):
            raise ValueError("须使用正的节点间距和可区分的黑白高度（单位 mm）。")
        # Both endpoints, including the specified anchor, must remain distinguishable.
        origin = self.origin
        for i, n in enumerate((self.columns, self.rows)):
            at_far = self.anchor.endswith("right") if i == 0 else self.anchor.startswith("top")
            recovered = origin[i] + self.span[i] if at_far else origin[i]
            if not isfinite(recovered) or recovered != self.anchor_xy_mm[i]:
                raise ValueError("指定角点不能在当前工程精度下无损定位。")

    @property
    def span(self):
        return ((self.columns - 1) * self.pitch_xy_mm[0], (self.rows - 1) * self.pitch_xy_mm[1])

    @property
    def origin(self):
        return (self.anchor_xy_mm[0] - (self.span[0] if self.anchor.endswith("right") else 0),
                self.anchor_xy_mm[1] - (self.span[1] if self.anchor.startswith("top") else 0))

    @property
    def pixel_id(self):
        return "pixels-" + sha256(self.mode.encode("ascii") + pack("<HH", self.columns, self.rows)
                                   + self.pixels).hexdigest()

    @staticmethod
    def rgb_gray(r, g, b):
        return (299*r + 587*g + 114*b + 500)//1000

    def gray(self):
        if self.mode == "gray8":
            return self.pixels
        p = self.pixels
        # Explicit integer BT.601 luma over source RGB bytes, rounded to nearest.
        return bytes(self.rgb_gray(p[i], p[i+1], p[i+2]) for i in range(0, len(p), 3))

    def summary(self):
        return dict(source_pixel_id=self.pixel_id, source_mode=self.mode, source_rows="top_to_bottom",
                    grid_rows="bottom_to_top", sample_placement="boundary_nodes", columns=self.columns,
                    rows=self.rows, anchor=self.anchor, anchor_xy_mm=list(self.anchor_xy_mm),
                    pitch_xy_mm=list(self.pitch_xy_mm), black_z_mm=self.black_z_mm, white_z_mm=self.white_z_mm,
                    polarity="black_high" if self.black_z_mm > self.white_z_mm else "white_high")

    def wire(self):
        return dict(columns=self.columns, rows=self.rows, mode=self.mode,
                    pixels=b64encode(self.pixels).decode("ascii"), anchor=self.anchor,
                    anchor_xy_mm=list(self.anchor_xy_mm), pitch_xy_mm=list(self.pitch_xy_mm),
                    black_z_mm=self.black_z_mm, white_z_mm=self.white_z_mm)

    @classmethod
    def read(cls, row):
        fields = {"columns","rows","mode","pixels","anchor","anchor_xy_mm","pitch_xy_mm",
                  "black_z_mm","white_z_mm"}
        if type(row) is not dict or set(row) != fields:
            raise ValueError("图像高度来源字段不完整。")
        n, m, mode = row["columns"], row["rows"], row["mode"]
        if (any(type(v) is not int or not 2 <= v <= 128 for v in (n,m))
                or mode not in ("gray8", "rgb24")):
            raise ValueError("原始像素规格无效。")
        count = n*m*(1 if mode == "gray8" else 3)
        if type(row["pixels"]) is not str or len(row["pixels"]) != 4*((count+2)//3):
            raise ValueError("原始像素编码长度有误。")
        return cls(**{**row, "pixels": b64decode(row["pixels"], validate=True)})
