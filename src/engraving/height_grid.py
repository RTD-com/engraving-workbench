"""Immutable, ordered height samples. These are design data, not machine Z."""

from base64 import b64decode, b64encode
from dataclasses import dataclass, field
from math import isfinite, ulp
import re
from struct import Struct

from .geometry import Point, number, point
from .spatial_design import Origin
from .image_height_source import PixelMapping
from .section_relief_recipe import Recipe
from .art_surface_recipe import ArtRecipe

MAX_HEIGHT_GRIDS = 16
MAX_HEIGHT_SAMPLES = 4_000_000  # Aggregate project limit as well as per grid.
HEIGHT_GRID_NAME_LIMIT = 120
SOURCE_Z = "source_unverified"
DESIGN_Z = "declared_design_datum"
_ENCODING = "float32_le_row_major"
_SAMPLE = Struct("<f")
_FIELDS = {"id", "name", "nx", "ny", "origin_xy_mm", "pitch_xy_mm", "z_basis", "z_datum_mm",
           "sample_encoding", "elevations_base64", "color_triplets_base64", "color_marker_raw"}


def sample_count(nx: int, ny: int) -> int:
    if type(nx) is not int or type(ny) is not int or nx < 1 or ny < 1:
        raise ValueError("高度网格的行列数必须为正整数。")
    count = nx * ny
    if count > MAX_HEIGHT_SAMPLES:
        raise ValueError("高度网格超过项目采样上限。")
    return count


def _axis_end(start: float, step: float, count: int) -> float:
    if step <= 0:
        raise ValueError("高度网格的采样间距必须为正。")
    end = start + (count - 1) * step
    if not isfinite(end) or (count > 1 and (
        not start + step > start or not end > start + (count - 2) * step
        or step < max(ulp(start), ulp(end))
    )):
        raise ValueError("高度网格无法在当前坐标精度下保留相邻采样。")
    return end


@dataclass(frozen=True, slots=True)
class HeightGrid:
    id: str
    name: str
    nx: int
    ny: int
    origin_xy_mm: Point
    pitch_xy_mm: Point
    elevations: bytes = field(repr=False)
    color_triplets: bytes | None = field(default=None, repr=False)
    color_marker_raw: int | None = None
    z_basis: str = SOURCE_Z
    z_datum_mm: float | None = None
    z_range_mm: tuple[float, float] = field(init=False, repr=False, compare=False)
    last_xy_mm: Point = field(init=False, repr=False, compare=False)

    # Optional v32 metadata; legacy v6 rows stay byte-compatible.
    design_origin: Origin | None = None
    image_mapping: PixelMapping | None = None
    section_recipe: Recipe | None = None  # creation evidence, not a live link to editable outlines

    art_recipe: ArtRecipe | None = None  # historical creation, not a mutable dependency

    def __post_init__(self):
        if self.art_recipe is not None and (type(self.art_recipe) is not ArtRecipe or self.section_recipe is not None
                or self.image_mapping is not None or self.design_origin != Origin("authored") or self.id in self.art_recipe.grid_ids):
            raise ValueError("艺术曲面历史必须属于独立创建的设计网格。")
        if self.section_recipe is not None and (type(self.section_recipe) is not Recipe or
                self.image_mapping is not None or self.design_origin != Origin("authored")):
            raise ValueError("截面建模历史必须对应独立创作的设计网格。")
        if self.design_origin is not None and (type(self.design_origin) is not Origin
                                               or self.design_origin.kind not in ("authored", "imported")):
            raise ValueError("高度场来源应显式声明创作或导入，旧数据保持未知。")
        count = sample_count(self.nx, self.ny)
        if not isinstance(self.id, str) or re.fullmatch(r"[A-Za-z0-9_.-]{1,128}", self.id) is None:
            raise ValueError("高度网格 ID 无效。")
        if (not isinstance(self.name, str) or not 1 <= len(self.name) <= HEIGHT_GRID_NAME_LIMIT
                or not self.name.strip() or not self.name.isprintable()):
            raise ValueError("高度网格名称须为非空可显示文字。")
        origin, pitch = point(self.origin_xy_mm), point(self.pitch_xy_mm)
        last = (_axis_end(origin[0], pitch[0], self.nx), _axis_end(origin[1], pitch[1], self.ny))
        object.__setattr__(self, "origin_xy_mm", origin)
        object.__setattr__(self, "pitch_xy_mm", pitch)
        object.__setattr__(self, "last_xy_mm", last)
        m = self.image_mapping
        if m is not None and (type(m) is not PixelMapping or (m.columns, m.rows) != (self.nx, self.ny)
                or m.origin != origin or m.pitch_xy_mm != pitch
                or self.design_origin != Origin("imported", import_id=m.pixel_id)):
            raise ValueError("图像高度来源与网格尺寸、位置或图像身份不匹配。")
        if self.z_basis == DESIGN_Z:
            object.__setattr__(self, "z_datum_mm", number(self.z_datum_mm))
        elif self.z_basis != SOURCE_Z or self.z_datum_mm is not None:
            raise ValueError("高度网格 Z 基准及其值不匹配。")
        if type(self.elevations) is not bytes or len(self.elevations) != count * _SAMPLE.size:
            raise ValueError("高度样点的字节数与网格尺寸不一致。")
        if self.color_triplets is not None and (type(self.color_triplets) is not bytes
                                                or len(self.color_triplets) != count * 3):
            raise ValueError("颜色数据的字节数与网格尺寸不一致。")
        if self.color_marker_raw is not None and (self.color_triplets is None
                or type(self.color_marker_raw) is not int or not 0 <= self.color_marker_raw <= 0xFFFFFFFF):
            raise ValueError("颜色标记无效。")
        low, high = float("inf"), float("-inf")
        for i, (z,) in enumerate(_SAMPLE.iter_unpack(self.elevations)):
            if not isfinite(z):
                raise ValueError(f"高度网格第 {i + 1} 个采样不是有限数。")
            if z < low:
                low = z
            if z > high:
                high = z
        object.__setattr__(self, "z_range_mm", (low, high))

    @property
    def count(self) -> int:
        return self.nx * self.ny

    def summary(self) -> dict:
        return {"id": self.id, "name": self.name, "nx": self.nx, "ny": self.ny, "sample_count": self.count,
                "origin_xy_mm": list(self.origin_xy_mm), "pitch_xy_mm": list(self.pitch_xy_mm),
                "last_xy_mm": list(self.last_xy_mm), "z_range_mm": list(self.z_range_mm),
                "z_basis": self.z_basis, "z_datum_mm": self.z_datum_mm,
                "color_layout": "raw_triplets_unverified" if self.color_triplets is not None else None,
                "color_marker_raw": self.color_marker_raw,
                **({"art_recipe": self.art_recipe.wire()} if self.art_recipe is not None else {}),
                **({"section_recipe": self.section_recipe.wire()} if self.section_recipe is not None else {}),
                **({"image_mapping": self.image_mapping.summary()} if self.image_mapping is not None else {})}

    def source_identity_fields(self) -> dict:
        """Inventory-only evidence; do not change existing operation snapshot hashes."""
        return {"design_origin": self.design_origin.wire()} if self.design_origin is not None else {}

    def page(self, offset: int, limit: int) -> dict:
        # Command layer validates paging before calling.
        stop = min(self.count, offset + limit)
        rows = []
        for i in range(offset, stop):
            y, x = divmod(i, self.nx)
            rows.append({"row": y, "column": x,
                         "z_mm": _SAMPLE.unpack_from(self.elevations, i * _SAMPLE.size)[0],
                         "color_bytes": (list(self.color_triplets[i * 3:i * 3 + 3])
                                         if self.color_triplets is not None else None)})
            if self.image_mapping is not None:
                m = self.image_mapping
                source_row = self.ny - 1 - y
                j = source_row * self.nx + x
                rgb = None if m.mode == "gray8" else list(m.pixels[3*j:3*j+3])
                gray = m.pixels[j] if rgb is None else m.rgb_gray(*rgb)
                rows[-1]["source_pixel"] = dict(row=source_row, column=x, gray8=gray, rgb=rgb)
        return {**self.summary(), "offset": offset, "samples": rows,
                "next_offset": stop if stop < self.count else None}

    def as_project_row(self) -> dict:
        return {"id": self.id, "name": self.name, "nx": self.nx, "ny": self.ny,
                "origin_xy_mm": list(self.origin_xy_mm), "pitch_xy_mm": list(self.pitch_xy_mm),
                "z_basis": self.z_basis, "z_datum_mm": self.z_datum_mm, "sample_encoding": _ENCODING,
                "elevations_base64": b64encode(self.elevations).decode("ascii"),
                "color_triplets_base64": (b64encode(self.color_triplets).decode("ascii")
                                          if self.color_triplets is not None else None),
                "color_marker_raw": self.color_marker_raw}


def _blob(value, expected: int, label: str) -> bytes:
    # Refuse the claimed length before decoding or allocating raw data.
    if type(value) is not str or len(value) != (expected + 2) // 3 * 4:
        raise ValueError(f"{label}编码长度与采样数不符。")
    try:
        result = b64decode(value, validate=True)
    except ValueError as error:
        raise ValueError(f"{label}编码不是有效 Base64。") from error
    if len(result) != expected:
        raise ValueError(f"{label}字节数与采样数不符。")
    return result


def read_grid_rows(rows: object) -> tuple[HeightGrid, ...]:
    if type(rows) is not list or not 1 <= len(rows) <= MAX_HEIGHT_GRIDS:
        raise ValueError("v6 工程的高度网格条目数无效。")
    result = []
    remaining = MAX_HEIGHT_SAMPLES
    for row in rows:
        if type(row) is not dict or row.keys() != _FIELDS or row["sample_encoding"] != _ENCODING:
            raise ValueError("高度网格字段缺失、未知或编码不支持。")
        count = sample_count(row["nx"], row["ny"])
        if count > remaining:
            raise ValueError("全部高度网格超过项目采样上限。")
        remaining -= count
        colors = row["color_triplets_base64"]
        result.append(HeightGrid(
            row["id"], row["name"], row["nx"], row["ny"], row["origin_xy_mm"], row["pitch_xy_mm"],
            _blob(row["elevations_base64"], 4 * count, "高度样点"),
            None if colors is None else _blob(colors, 3 * count, "颜色"),
            row["color_marker_raw"], row["z_basis"], row["z_datum_mm"],
        ))
    return tuple(result)


def validate_grids(grids: tuple[HeightGrid, ...], entity_ids) -> None:
    if type(grids) is not tuple or len(grids) > MAX_HEIGHT_GRIDS:
        raise ValueError("项目高度网格数量超限。")
    if not grids:
        return
    ids = set(entity_ids)
    total = 0
    for grid in grids:
        if not isinstance(grid, HeightGrid) or grid.id in ids:
            raise ValueError("高度网格无效或对象 ID 重复。")
        ids.add(grid.id)
        total += grid.count
    if total > MAX_HEIGHT_SAMPLES:
        raise ValueError("全部高度网格超过项目采样上限。")
