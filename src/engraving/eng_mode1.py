"""Read-only motion records for the supported subset of ENG coding mode 1."""

from dataclasses import dataclass
from math import atan2, degrees, frexp, fsum, hypot, isfinite, ldexp, ulp
from struct import Struct
from typing import TYPE_CHECKING, Literal

from .document import WorkbenchError

if TYPE_CHECKING:
    from .eng_reference import EngBlock

_F32 = Struct("<f")
_LINE_AXES = {0x01: (0,), 0x04: (2,), 0x05: (0, 2)}
_ARC_OPS = (0x10, 0x11)
# Upper bound for comparing the two radii of a stored, quantized arc.
# This is a readback comparison, not an allowable machining error.
_ARC_RADIUS_LIMIT_MM = 0.00001


@dataclass(frozen=True, slots=True)
class EngMode1Record:
    offset: int
    opcode: int
    kind: Literal["line", "arc"]
    start_xyz_mm: tuple[float, float, float]
    xyz_mm: tuple[float, float, float]
    center_xy_mm: tuple[float, float] | None = None
    sweep_deg: float | None = None


def _error(offset: int, reason: str, *, unsupported=False) -> WorkbenchError:
    return WorkbenchError("UNSUPPORTED_ENG_ENCODING" if unsupported else "INVALID_ENG",
                          f"ENG 偏移 0x{offset:X}：{reason}")


def _binary32_spacing(value: float) -> float:
    return ldexp(1.0, max(-149, frexp(value)[1] - 24) if value else -149)


def _arc_sweep(start, end, center, opcode: int, offset: int) -> float:
    sx, sy = start[0] - center[0], start[1] - center[1]
    ex, ey = end[0] - center[0], end[1] - center[1]
    r_start, r_end = hypot(sx, sy), hypot(ex, ey)
    if not r_start or not r_end:
        raise _error(offset, "圆弧端点与圆心重合，无法确定半径。")
    if start[:2] == end[:2]:
        raise _error(offset, "圆弧首尾重合，不能推定为整圆。")

    # Quantization of each stored component can change its radius by at most
    # half its binary32 spacing (sum an upper bound, including center twice).
    precision = fsum(_binary32_spacing(v) for v in (*start[:2], *end[:2], *center, *center)) / 2
    tolerance = min(_ARC_RADIUS_LIMIT_MM, precision + 4 * max(ulp(r_start), ulp(r_end)))
    if abs(r_start - r_end) > tolerance:
        raise _error(offset, "圆弧两端到圆心的距离不一致。")

    # atan2 resolves the minor signed angle; the explicit on-file direction
    # selects the applicable side around the center, also for a half-circle.
    minor = degrees(atan2(sx * ey - sy * ex, sx * ex + sy * ey))
    if minor == 0:
        raise _error(offset, "同一径向的圆弧端点不能确定扫角。")
    if opcode == 0x10:
        sweep = minor if minor < 0 else minor - 360.0
    else:
        sweep = minor if minor > 0 else minor + 360.0
    if not 0 < abs(sweep) < 360:
        raise _error(offset, "圆弧扫角无法可靠区分。")
    return sweep


def decode_mode1_block(block: "EngBlock", payload: bytes) -> tuple[EngMode1Record, ...]:
    """Decode one block exactly, or report the unresolved byte without returning rows."""
    if block.coding_mode != 1:
        raise _error(block.offset + 64, "不支持该编码模式的运动记录。", unsupported=True)
    if type(payload) is not bytes:
        raise WorkbenchError("INVALID_ARGUMENT", "ENG 运动数据必须是不可变的 bytes。")
    if (block.offset < 0 or not 0 <= block.header_padding_bytes <= 2
            or block.data_offset != block.offset + 70 + block.header_padding_bytes):
        raise _error(block.offset + 68, "运动记录的块头边界不一致。")
    width = block.encoded_byte_count
    if not 1 <= width <= 0xFFFF or len(payload) != width or block.data_offset + width != block.end_offset:
        raise _error(block.offset + 56, "块长度与实际编码数据不一致。")
    count = block.encoded_command_count
    if not 1 <= count <= width:
        raise _error(block.offset + 54, "块的申报命令数与编码数据不相容。")
    x, y = block.xy_header_raw
    raw_z = block.float_plus28_raw
    for slot, value in zip((20, 24, 28), (x, y, raw_z), strict=True):
        if not isfinite(value):
            raise _error(block.offset + slot, "块起点包含非有限坐标。")
    current = (x, y, -raw_z)
    key = block.coding_field_plus66_raw & 0xFF
    pos = 0
    rows = []
    for _ in range(count):
        at = block.data_offset + pos
        if pos >= width:
            raise _error(at, "按申报的命令数读取时缺少记录。")
        opcode = payload[pos] ^ key
        axes = _LINE_AXES.get(opcode)
        if axes is None and opcode not in _ARC_OPS:
            raise _error(at, f"未支持的模式 1 操作码 0x{opcode:02X}。", unsupported=True)
        number_of_values = len(axes) if axes is not None else 4
        stop = pos + 1 + 4 * number_of_values
        if stop > width:
            raise _error(at, "记录跨出申报的块边界，或编码数据已截断。")
        values = []
        for index in range(pos + 1, stop, 4):
            value, = _F32.unpack(bytes(c ^ key for c in payload[index:index + 4]))
            if not isfinite(value):
                raise _error(block.data_offset + index, "运动记录包含非有限坐标。")
            values.append(value)
        if axes is not None:
            xyz = list(current)
            for axis, value in zip(axes, values, strict=True):
                xyz[axis] = -value if axis == 2 else value
            end = (xyz[0], xyz[1], xyz[2])
            rows.append(EngMode1Record(at, opcode, "line", current, end))
        else:
            px, py, cx, cy = values
            end = (px, py, current[2])
            center = (cx, cy)
            sweep = _arc_sweep(current, end, center, opcode, at)
            rows.append(EngMode1Record(at, opcode, "arc", current, end, center, sweep))
        current, pos = end, stop
    if pos != width:
        raise _error(block.data_offset + pos, "申报的命令没有恰好消耗整块编码数据。")
    return tuple(rows)
