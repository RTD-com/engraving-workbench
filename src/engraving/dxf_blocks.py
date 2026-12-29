"""Validate the deliberately small planar similarity subset of DXF block references."""

from dataclasses import dataclass
from fractions import Fraction
from math import ulp

from ezdxf import units

from .geometry import Arc, arc_span, number, positive_radius

BLOCK_TYPES = {"LINE", "CIRCLE", "ARC", "LWPOLYLINE"}
MAX_BLOCK_ENTITIES = 256
MAX_EXPANDED_ENTITIES = 4096
MAX_BLOCK_POLYLINE_VERTICES = 4096
MAX_EXPANDED_VERTICES = 65536
MAX_MODELSPACE_ENTITIES = 100_000


def millimetre_factor(unit: int) -> float:
    # The drawing and its block definitions must use the same inch factor.
    return 25.4 if unit == units.IN else units.conversion_factor(unit, units.MM)


def _planar(values):
    x, y, z = map(number, values)
    if z != 0:
        raise ValueError("图块插入点或基点含非零 Z。")
    return Fraction(x), Fraction(y)


@dataclass(frozen=True, slots=True)
class BlockPlacement:
    insertion: tuple[Fraction, Fraction]
    base: tuple[Fraction, Fraction]
    rotation_deg: int
    xy_scale: Fraction

    def xy_mm(self, x, y, scale: float) -> tuple[float, float]:
        x = (Fraction(number(x)) - self.base[0]) * self.xy_scale
        y = (Fraction(number(y)) - self.base[1]) * self.xy_scale
        match self.rotation_deg:
            case 90:
                x, y = -y, x
            case 180:
                x, y = -x, -y
            case 270:
                x, y = y, -x
        weight = Fraction(scale)
        return (number(float((self.insertion[0] + x) * weight)),
                number(float((self.insertion[1] + y) * weight)))

    def radius_mm(self, radius, scale: float) -> float:
        return positive_radius(float(Fraction(number(radius)) * self.xy_scale * Fraction(scale)))

    def arc_angles(self, start, end) -> tuple[float, float]:
        start, end = number(start), number(end)
        if not self.rotation_deg:
            return start, end
        # Avoid losing the source sweep when an endpoint moves across 0°.
        a, b = Fraction(start), Fraction(end)
        span = (b - a) % 360 or (360 if a != b else 0)
        first = float((a + self.rotation_deg) % 360) % 360
        last = (first + 360 if span == 360
                else float((b + self.rotation_deg) % 360) % 360)
        mapped_span = arc_span(Arc((0, 0), 1, first, last)).sweep
        if ((span == 0) != (mapped_span == 0) or (span == 360) != (mapped_span == 360)
                or abs(Fraction(mapped_span) - span) > 2 * ulp(360.0)):
            raise ValueError("图块旋转后无法可靠保留圆弧扫掠角。")
        return first, last


def block_definition(source, reference, scale: float, *, allow_quarter_turn_blocks: bool,
                     allow_uniform_scale_blocks: bool):
    dxf = reference.dxf
    if tuple(dxf.get("extrusion", (0, 0, 1))) != (0, 0, 1):
        raise ValueError("图块引用法向不是 +Z。")
    sx, sy, sz = (number(dxf.get(name, 1)) for name in ("xscale", "yscale", "zscale"))
    if (sx, sy, sz) != (1, 1, 1):
        if not allow_uniform_scale_blocks:
            raise ValueError("图块不支持缩放或镜像。")
        if min(sx, sy, sz) <= 0:
            raise ValueError("图块不支持零缩放、负缩放或镜像。")
        if sx != sy or sz not in (1, sx):
            raise ValueError("图块只支持严格等比 XY 缩放；Z 比例需为 1 或与 XY 相同。")
    angle = number(dxf.get("rotation", 0))
    if angle != 0:
        if not allow_quarter_turn_blocks:
            raise ValueError("图块必须仅平移；旋转需要显式允许。")
        if angle not in (90, 180, 270):
            raise ValueError("图块旋转仅支持精确的 90°、180°、270°。")
    if (any(dxf.get(name, 1) != 1 for name in ("row_count", "column_count"))
            or any(number(dxf.get(name, 0)) != 0 for name in ("row_spacing", "column_spacing"))):
        raise ValueError("不支持阵列图块引用。")
    if reference.attribs or dxf.get("attribs_follow", 0):
        raise ValueError("不支持带属性的图块引用。")
    if reference.has_extension_dict:
        raise ValueError("不支持含裁剪或扩展数据的图块引用。")
    name = dxf.name
    if not name or name.startswith("*") or "|" in name:
        raise ValueError("仅支持具名的内部普通图块。")
    block = source.blocks.get(name)
    if block is None:
        raise ValueError("图块定义不存在。")
    if block.block.dxf.flags != 0 or block.block.dxf.get("xref_path", ""):
        raise ValueError("不支持外部参照、匿名或含特殊标记的图块。")
    if block.block.has_extension_dict or block.block_record.has_extension_dict:
        raise ValueError("不支持含扩展数据的图块定义。")
    declared = block.block_record.dxf.get("units", 0)
    if declared:
        try:
            matches = millimetre_factor(declared) == scale
        except (ValueError, TypeError, KeyError, IndexError, ZeroDivisionError):
            matches = False
        if not matches:
            raise ValueError("块定义的单位与 DXF 来源单位不一致。")
    return block, BlockPlacement(_planar(dxf.insert), _planar(block.block.dxf.base_point), int(angle), Fraction(sx))
