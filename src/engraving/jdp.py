"""Read the verified planar records in JDPaint 5.21 (0x5021) projects."""

from dataclasses import dataclass
from math import cos, degrees, dist, isclose, isfinite, sin, tan, tau
import mmap
import os
from pathlib import Path
from struct import Struct
from uuid import uuid4

from ezdxf.colors import DXF_DEFAULT_COLORS, int2rgb

from .document import Drawing, Entity, Layer, WorkbenchError
from .geometry import Arc, Circle, Geometry, Point, Polyline, Vertex, validate_extents


_HEADER_SIZE = 0x118
_VERSION = 0x5021
_UINT16 = Struct("<H")
_UINT32 = Struct("<I")
_PAIR = Struct("<II")
_LAYER = Struct("<H6IHI32sI")
_OBJECT = Struct("<9I")
_LINE = Struct("<HHffHffH")
_ARC = Struct("<5f")
_COMPOSITE_KIND = 1
_ROUND_KIND = 3
_LINE_SEGMENT = 1
_ARC_SEGMENT = 5
_VISIBLE = 0x04
_LOCKED = 0x10
_JOINT_TOLERANCE_MM = 0.005
_MAX_GAP_MM = 0.1
_PALETTE = tuple((aci, int2rgb(color)) for aci, color in enumerate(DXF_DEFAULT_COLORS) if aci)


def _invalid(offset: int, message: str) -> WorkbenchError:
    return WorkbenchError("INVALID_FILE", f"JDP 偏移 0x{offset:X}。{message}")


def _unsupported(offset: int, message: str) -> WorkbenchError:
    return WorkbenchError(
        "UNSUPPORTED_GEOMETRY", f"JDP 偏移 0x{offset:X}。{message}请在 JDPaint 中导出 R12 DXF。"
    )


def _read(layout: Struct, data: mmap.mmap, offset: int, limit: int) -> tuple:
    if offset < 0 or offset + layout.size > limit:
        raise _invalid(offset, "记录超出所在区段。")
    return layout.unpack_from(data, offset)


def _aci(color_ref: int, offset: int) -> int:
    if color_ref > 0xFFFFFF:
        raise _unsupported(offset, "未覆盖的颜色编码。")
    rgb = (color_ref & 0xFF, (color_ref >> 8) & 0xFF, color_ref >> 16)
    if rgb in ((0, 0, 0), (255, 255, 255)):
        return 7
    return min(_PALETTE, key=lambda row: dist(row[1], rgb))[0]


@dataclass(frozen=True, slots=True)
class _Segment:
    start: Point
    end: Point
    bulge: float = 0


def _arc_values(data: mmap.mmap, offset: int, limit: int) -> tuple[float, ...]:
    x, y, radius, start, end = _read(_ARC, data, offset, limit)
    if not all(isfinite(value) for value in (x, y, radius, start, end)) or radius <= 0:
        raise _invalid(offset, "圆弧坐标、角度或半径无效。")
    sweep = end - start
    if not 0 < abs(sweep) <= tau + 1e-6:
        raise _invalid(offset, "圆弧角度范围无效。")
    return x, y, radius, start, end


def _segment(data: mmap.mmap, offset: int, limit: int) -> tuple[_Segment, int]:
    kind, = _read(_UINT16, data, offset, limit)
    if kind == _LINE_SEGMENT:
        _, point_count, x, y, start_flags, dx, dy, end_flags = _read(_LINE, data, offset, limit)
        if (point_count, start_flags, end_flags) != (2, 0, 0):
            raise _unsupported(offset, "未覆盖的直线段记录。")
        if not all(isfinite(value) for value in (x, y, dx, dy)):
            raise _invalid(offset, "直线段坐标无效。")
        return _Segment((x, y), (dx, dy)), offset + _LINE.size
    if kind == _ARC_SEGMENT:
        x, y, radius, start, end = _arc_values(data, offset + _UINT16.size, limit)
        if isclose(abs(end - start), tau, rel_tol=0, abs_tol=1e-6):
            raise _unsupported(offset, "圆形子段须通过完整圆记录导入。")
        first = (x + radius * cos(start), y + radius * sin(start))
        last = (x + radius * cos(end), y + radius * sin(end))
        return _Segment(first, last, tan((end - start) / 4)), offset + _UINT16.size + _ARC.size
    raise _unsupported(offset, f"未支持的多段线子段类型 {kind}。")


def _composite(data: mmap.mmap, start: int, end: int) -> Polyline:
    closed, count = _read(_PAIR, data, start, end)
    offset = start + _PAIR.size
    if closed not in (0, 1) or not 1 <= count <= (end - offset) // (_ARC.size + _UINT16.size):
        raise _invalid(start, "多段线闭合值或子段数无效。")
    segments = []
    for _ in range(count):
        segment, offset = _segment(data, offset, end)
        segments.append(segment)
    if offset != end:
        raise _unsupported(offset, "多段线有未识别的附加记录。")
    if count == 1:
        segment = segments[0]
        return Polyline((Vertex(*segment.start, segment.bulge), Vertex(*segment.end)), bool(closed))

    vertices = []
    for index, segment in enumerate(segments):
        if index or closed:
            previous = segments[index - 1]
            gap = dist(previous.end, segment.start)
            if gap > _MAX_GAP_MM:
                raise _unsupported(start, f"多段线子段间存在 {gap:.3f} mm 的间隙。")
            if gap > _JOINT_TOLERANCE_MM:
                # Keep both measured endpoints when the legacy primitives do not meet.
                vertices.append(Vertex(*previous.end))
        vertices.append(Vertex(*segment.start, segment.bulge))
    if not closed:
        vertices.append(Vertex(*segments[-1].end))
    if closed and vertices[0].xy == vertices[-1].xy and vertices[-1].bulge == 0:
        vertices.pop()
    return Polyline(tuple(vertices), bool(closed))


def _object(
    data: mmap.mmap, offset: int, limit: int, layer_name: str, layer_color: int
) -> tuple[Entity, int]:
    kind, next_offset, _, flags, _, meta_first, meta_second, color, _ = _read(
        _OBJECT, data, offset, limit
    )
    if not offset + _OBJECT.size < next_offset <= limit:
        raise _invalid(offset, "对象结束位置无效。")
    if not flags & _VISIBLE or flags & _LOCKED:
        raise _unsupported(offset, "独立对象带隐藏或锁定状态。")
    if (meta_first, meta_second) != (1, 1):
        raise _unsupported(offset, "未覆盖的对象属性。")
    payload = offset + _OBJECT.size
    geometry: Geometry
    if kind == _COMPOSITE_KIND:
        geometry = _composite(data, payload, next_offset)
    elif kind == _ROUND_KIND:
        if next_offset != payload + _ARC.size:
            raise _unsupported(offset, "圆记录长度超出已验证范围。")
        x, y, radius, start, end = _arc_values(data, payload, next_offset)
        if isclose(abs(end - start), tau, rel_tol=0, abs_tol=1e-6):
            geometry = Circle((x, y), radius)
        else:
            first, last = sorted((start, end))
            geometry = Arc((x, y), radius, degrees(first), degrees(last))
    else:
        raise _unsupported(offset, f"未支持的二维对象类型 {kind}。")
    color = 256 if color == layer_color else _aci(color, offset + 28)
    try:
        validate_extents(geometry)
    except (ValueError, OverflowError) as error:
        raise _invalid(offset, "对象几何范围无效。") from error
    return Entity(uuid4().hex, geometry, layer_name, color), next_offset


def _drawing(data: mmap.mmap) -> Drawing:
    size = len(data)
    if size < _HEADER_SIZE or data[:8] != b"JDPAINT\0":
        raise _invalid(0, "文件签名或头部长度无效。")
    version, = _read(_UINT32, data, 0x14, size)
    if version != _VERSION:
        raise WorkbenchError(
            "UNSUPPORTED_JDP_VERSION", f"当前仅导入 JDPaint 5.21 的 0x5021 工程，文件版本为 0x{version:X}。"
            "请在对应版本的 JDPaint 中导出 R12 DXF。"
        )
    count_table, layer_table = _read(_PAIR, data, 0xE4, size)
    layer_section, next_section = _read(_PAIR, data, 0x24, size)
    if not _HEADER_SIZE <= layer_section == layer_table - _PAIR.size < layer_table < next_section <= count_table:
        raise _invalid(0x24, "二维图层区段位置无效。")
    count_entries, _ = _read(_PAIR, data, count_table, size)
    first_count = count_table + _PAIR.size
    if first_count + count_entries * _PAIR.size != size:
        raise _invalid(count_table, "对象统计表长度与文件字节数不一致。")
    for offset in range(first_count, size, _PAIR.size):
        count, kind = _read(_PAIR, data, offset, size)
        if count:
            raise _unsupported(offset, f"工程含其他模型或加工对象，类型 {kind}，数量 {count}。")
    section_type, linked_table = _read(_PAIR, data, layer_section, next_section)
    if section_type != 0 or linked_table != layer_table:
        raise _unsupported(layer_section, "未覆盖的二维模型区段。")
    layer_count, = _read(_UINT32, data, layer_table, next_section)
    offset = layer_table + _UINT32.size
    if layer_count > (next_section - offset) // _LAYER.size:
        raise _invalid(layer_table, "图层数量超出区段长度。")

    layers: dict[str, Layer] = {}
    entities = []
    for _ in range(layer_count):
        layer_start = offset
        _, _, flags, _, meta_first, meta_second, color, index, _, raw_name, count = _read(
            _LAYER, data, offset, next_section
        )
        if (meta_first, meta_second) != (1, 1):
            raise _unsupported(offset, "未覆盖的图层属性。")
        try:
            name = raw_name.split(b"\0", 1)[0].decode("gbk")
        except UnicodeError as error:
            raise _invalid(offset + 32, "图层名称编码无效。") from error
        if not name and not count:
            # JDPaint appends an empty unnamed layer slot alongside imported named layers.
            offset += _LAYER.size
            continue
        name = name or f"图层{index}"
        key = name.casefold()
        if key in layers:
            raise _unsupported(offset, "图层名称重复。")
        layers[key] = Layer(name, _aci(color, offset + 22), off=not flags & _VISIBLE,
                            locked=bool(flags & _LOCKED))
        offset += _LAYER.size
        if count > (next_section - offset) // _OBJECT.size:
            raise _invalid(layer_start + 64, "对象数量超出图层区段。")
        for _ in range(count):
            entity, offset = _object(data, offset, next_section, name, color)
            entities.append(entity)
    if offset != next_section:
        raise _unsupported(offset, "二维图层之后有未识别的记录。")
    layers.setdefault("0", Layer("0"))
    return Drawing(tuple(layers.values()), tuple(entities))


def read_jdp(path: Path, source_unit: str | None = None) -> Drawing:
    """Read one supported millimetre JDP. Return a drawing only after full validation."""
    path = Path(path)
    if path.suffix.lower() != ".jdp":
        raise WorkbenchError("INVALID_FILE", "请选择 .jdp 文件。")
    if source_unit is not None and (not isinstance(source_unit, str) or source_unit.lower() != "mm"):
        raise WorkbenchError("UNIT_MISMATCH", "此版本的 JDP 二维坐标使用毫米。")
    try:
        with path.open("rb") as source:
            if os.fstat(source.fileno()).st_size < _HEADER_SIZE:
                raise _invalid(0, "文件头不完整。")
            with mmap.mmap(source.fileno(), 0, access=mmap.ACCESS_READ) as data:
                return _drawing(data)
    except FileNotFoundError as error:
        raise WorkbenchError("FILE_NOT_FOUND", f"找不到文件 {path.name}。") from error
    except (OSError, ValueError) as error:
        raise WorkbenchError("INVALID_FILE", f"无法读取 JDP 文件 {path.name}。") from error
