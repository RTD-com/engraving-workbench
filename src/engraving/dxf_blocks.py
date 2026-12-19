"""Validate the deliberately small translation-only subset of DXF block references."""

from fractions import Fraction

from ezdxf import units

from .geometry import number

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


def translated_definition(source, reference, scale: float):
    dxf = reference.dxf
    if tuple(dxf.get("extrusion", (0, 0, 1))) != (0, 0, 1):
        raise ValueError("图块引用法向不是 +Z。")
    if any(number(dxf.get(name, 1)) != 1 for name in ("xscale", "yscale", "zscale")):
        raise ValueError("图块必须仅平移，不支持缩放或镜像。")
    if number(dxf.get("rotation", 0)) != 0:
        raise ValueError("图块必须仅平移，不支持旋转。")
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
    ix, iy = _planar(dxf.insert)
    bx, by = _planar(block.block.dxf.base_point)
    return block, (ix - bx, iy - by)
