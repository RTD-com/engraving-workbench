"""Inspect the bounded JDP-ENG 0x0501 envelope, never generate or import a path."""

import argparse
from dataclasses import asdict, dataclass
from hashlib import sha256
from io import BytesIO
import json
from math import isfinite
import os
from pathlib import Path
import re
from stat import S_ISREG
from struct import Struct
import sys
from typing import BinaryIO, TYPE_CHECKING

if TYPE_CHECKING:
    from .eng_motion import EngMotionRecord

from .document import WorkbenchError

_MAGIC = b"JDP-ENG\0"
_VERSION = 0x0501
_DIR_END = 32
_TABLE_TAG = 0x0102
_TOOL_BYTES = 84
_FRAME_BYTES = 64
_BLOCK_BYTES = 70
_BLOCK_TAG = 1
# These IDs identify observed envelopes, not implemented decoders.
_OBSERVED_CODING_MODES = frozenset(range(1, 10))
_MAX_BYTES = 128 * 1024 * 1024
_MAX_TOOLS = 256
ENG_MAX_BLOCKS = 8192
_MAX_ENCODED_COMMANDS = 4_000_000
ENG_PAGE = 128
ENG_MAX_MOTION_OFFSET = 0xFFFF
_MOTION_BLOCK_LIMIT = 500_000
_U16 = Struct("<H")
_U32 = Struct("<I")
_I32 = Struct("<i")
_F32 = Struct("<f")
_DIRECTORY = Struct("<H2x2I")
_PAIR16 = Struct("<2H")
_TRIPLE16 = Struct("<3H")
_STRUCTURAL_SPAN = Struct("<II")
_SNAPSHOT_VERSION = "eng-structure-v1"
_SNAPSHOT_ID = re.compile(rf"{_SNAPSHOT_VERSION}:[0-9a-f]{{64}}")
_MOTION_SNAPSHOT_VERSION = "eng-reference-block-v1"
_MOTION_SNAPSHOT_ID = re.compile(rf"{_MOTION_SNAPSHOT_VERSION}:[0-9a-f]{{64}}")

MISSING_MOTION_FIELDS = (
    "codec_mode_and_seed_or_control_fields",
    "opcode_boundaries_operands_and_integrity",
    "ordered_xyz_absolute_relative_and_repeated_points",
    "arc_plane_center_signed_sweep",
    "auxiliary_events_and_motion_types",
    "units_and_coordinate_frame",
)


def _error(code, at, detail):
    return WorkbenchError(code, f"ENG 偏移 0x{at:X}：{detail}")


def _invalid(at, detail):
    return _error("INVALID_ENG", at, detail)


def _unsupported(at, detail):
    return _error("UNSUPPORTED_ENG_ENCODING", at, detail)


def _validate_page(offset, limit, *, max_offset=ENG_MAX_BLOCKS):
    if type(offset) is not int or not 0 <= offset <= max_offset:
        raise WorkbenchError("INVALID_ARGUMENT", "ENG 块分页偏移超出范围。")
    if type(limit) is not int or not 1 <= limit <= ENG_PAGE:
        raise WorkbenchError("INVALID_ARGUMENT", f"ENG 块分页每页须为 1 至 {ENG_PAGE}。")


def _snapshot_changed():
    return WorkbenchError("ENG_CHANGED", "ENG 参考文件已变化或不再可读，请从第 1 页重新检查。")


def _file_state(info):
    # Bind to the opened file, not to its name. The raw identity and times are not reported.
    return (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns)


def _take(stream, offset, n, limit):
    if offset < 0 or n < 0 or offset > limit or n > limit - offset:
        raise _invalid(offset, "结构与声明边界不一致，或数据已截断。")
    stream.seek(offset)
    data = stream.read(n)
    if len(data) != n:
        raise _invalid(offset, "读取中发现截断。")
    return data


def _number(layout, raw, slot, base):
    value, = layout.unpack_from(raw, slot)
    if type(value) is float and not isfinite(value):
        raise _invalid(base + slot, "数值必须为有限数。")
    return value


@dataclass(frozen=True, slots=True)
class EngTool:
    index: int
    offset: int
    name: str
    diameter_mm: float
    tip_diameter_mm: float
    included_angle_rad: float
    length_field_raw: int
    last_float_raw: float


@dataclass(frozen=True, slots=True)
class EngBlock:
    index: int
    offset: int
    data_offset: int
    end_offset: int
    tool_index: int
    encoded_command_count: int
    encoded_byte_count: int
    coding_mode: int
    header_padding_bytes: int
    integer_plus4_raw: int
    float_plus8_raw: float
    xy_header_raw: tuple[float, float]
    float_plus28_raw: float
    coding_field_plus66_raw: int


@dataclass(frozen=True, slots=True)
class EngEnvelope:
    file_size: int
    tool_header_offset: int
    frame_offset: int
    first_block_offset: int
    frame_flags_raw: tuple[int, int]
    tools: tuple[EngTool, ...]
    blocks: tuple[EngBlock, ...]
    snapshot_id: str

    def report(self, *, offset=0, limit=ENG_PAGE):
        _validate_page(offset, limit)
        last = min(offset + limit, len(self.blocks))
        return {
            "format": "JDP-ENG",
            "version": "0x0501",
            "scope": "reference_read_only_envelope",
            "motion_decoded": False,
            "motion_status": "unsupported",
            "missing_fields": list(MISSING_MOTION_FIELDS),
            "first_undecoded_offset": self.blocks[0].data_offset,
            "file_size": self.file_size,
            "tool_header_offset": self.tool_header_offset,
            "frame_offset": self.frame_offset,
            "first_block_offset": self.first_block_offset,
            "frame_flags_raw": list(self.frame_flags_raw),
            "tools": [asdict(tool) for tool in self.tools],
            "block_count": len(self.blocks),
            "snapshot_id": self.snapshot_id,
            "offset": offset,
            "next_offset": last if last < len(self.blocks) else None,
            "blocks": [dict(asdict(block), xy_header_raw=list(block.xy_header_raw))
                       for block in self.blocks[offset:last]],
        }


@dataclass(frozen=True, slots=True)
class EngMotionBlock:
    block: EngBlock
    block_count: int
    tool: EngTool
    previous_tool_index: int | None
    records: tuple["EngMotionRecord", ...]
    snapshot_id: str

    def report(self, *, offset=0, limit=ENG_PAGE):
        _validate_page(offset, limit, max_offset=ENG_MAX_MOTION_OFFSET)
        end = min(offset + limit, len(self.records))
        block = self.block
        xyz = [*block.xy_header_raw, -block.float_plus28_raw]
        change = None
        if self.previous_tool_index is not None and self.previous_tool_index != block.tool_index:
            change = {
                "kind": "tool_index_change",
                "evidence": "adjacent_block_tool_indices",
                "offset": block.offset,
                "previous_tool_index": self.previous_tool_index,
                "tool_index": block.tool_index,
            }
        return {
            "format": "JDP-ENG",
            "version": "0x0501",
            "scope": "reference_read_only_motion_block",
            "motion_status": "supported_block_only",
            "units": "mm",
            "coordinate_scope": "stored_reference_coordinates",
            "block_index": block.index,
            "block_count": self.block_count,
            "coding_mode": block.coding_mode,
            "block_start": {"offset": block.offset, "xyz_mm": xyz},
            "tool": asdict(self.tool),
            "tool_index_change": change,
            "interblock_motion": "not_inferred",
            "snapshot_id": self.snapshot_id,
            "record_count": len(self.records),
            "offset": offset,
            "next_offset": end if end < len(self.records) else None,
            "records": [_motion_record(row) for row in self.records[offset:end]],
        }


def _motion_record(row):
    data = asdict(row)
    return {key: list(value) if isinstance(value, tuple) else value
            for key, value in data.items() if value is not None}


def _read_envelope(stream: BinaryIO, size: int, *, file_state=()) -> EngEnvelope:
    if size > _MAX_BYTES:
        raise _error("ENG_LIMIT", 0, "ENG 文件超过只读检查上限。")

    # Only hash bytes this structure check already reads. Payload and skipped data
    # are not part of the token; it is for pagination, not a file integrity digest.
    digest = sha256((_SNAPSHOT_VERSION + json.dumps((size, *file_state))).encode("ascii"))

    def take(offset, length, limit):
        data = _take(stream, offset, length, limit)
        digest.update(_STRUCTURAL_SPAN.pack(offset, length))
        digest.update(data)
        return data

    head = take(0, _DIR_END, size)
    if not head.startswith(_MAGIC):
        raise _unsupported(0, "文件签名不是 JDP-ENG。")
    version, table, frame = _DIRECTORY.unpack_from(head, 20)
    if version != _VERSION:
        raise _unsupported(20, f"未支持的版本 0x{version:04X}。")
    if not _DIR_END <= table <= size - 4:
        raise _invalid(24, "刀表的目录偏移无效。")
    if not table + 4 <= frame <= size:
        raise _invalid(28, "工件帧的目录偏移无效，或与刀表相冲突。")
    count, tag = _PAIR16.unpack(take(table, 4, frame))
    if tag != _TABLE_TAG:
        raise _unsupported(table + 2, f"未支持的刀表标记 0x{tag:04X}。")
    if not 1 <= count <= _MAX_TOOLS:
        raise _invalid(table, "刀表数量为零或超过上限。")
    if table + 4 + count * _TOOL_BYTES != frame:
        raise _invalid(table, "刀表数量与目录边界不符。")

    tools = []
    for index in range(count):
        at = table + 4 + index * _TOOL_BYTES
        raw = take(at, _TOOL_BYTES, frame)
        name_raw, nul, _ = raw[:32].partition(b"\0")
        if not nul or not name_raw:
            raise _unsupported(at, "刀具名称缺少有界结束标记或为空。")
        try:
            name = name_raw.decode("gbk")
        except UnicodeDecodeError as error:
            raise _unsupported(at + error.start, "未支持的刀具名称编码。") from error
        if not name.isprintable():
            raise _invalid(at, "刀具名称含控制字符。")
        tools.append(EngTool(index, at, name, _number(_F32, raw, 68, at),
                             _number(_F32, raw, 72, at), _number(_F32, raw, 76, at),
                             _number(_I32, raw, 64, at), _number(_F32, raw, 80, at)))

    raw_frame = take(frame, _FRAME_BYTES, size)
    first, = _U32.unpack_from(raw_frame, 4)
    if first != frame + _FRAME_BYTES:
        raise _unsupported(frame + 4, "未支持的帧长度或首块目录值。")
    if first >= size:
        raise _invalid(first, "缺少第一个刀路数据块。")

    blocks = []
    at, total_commands = first, 0
    while at < size:
        if len(blocks) >= ENG_MAX_BLOCKS:
            raise _error("ENG_LIMIT", at, "超过只读数据块数量上限。")
        raw = take(at, _BLOCK_BYTES, size)
        tag, tool = _PAIR16.unpack_from(raw)
        if tag != _BLOCK_TAG:
            raise _unsupported(at, f"未支持的块类型 0x{tag:04X}，不能跳过。")
        if tool >= len(tools):
            raise _invalid(at + 2, "块引用了不存在的零基刀表索引。")
        commands, payload = _PAIR16.unpack_from(raw, 54)
        mode, field, padding = _TRIPLE16.unpack_from(raw, 64)
        if mode not in _OBSERVED_CODING_MODES:
            raise _unsupported(at + 64, f"未知编码模式 {mode}，不能解码记录。")
        if padding > 2:
            raise _unsupported(at + 68, "未支持的块头扩展长度。")
        if not commands:
            raise _invalid(at + 54, "块声明了空命令。")
        if not payload:
            raise _invalid(at + 56, "块声明了空编码数据。")
        total_commands += commands
        if total_commands > _MAX_ENCODED_COMMANDS:
            raise _error("ENG_LIMIT", at + 54, "超过申报命令总数上限。")
        payload_at = at + _BLOCK_BYTES + padding
        if payload_at > size or payload > size - payload_at:
            raise _invalid(at + 56, "编码数据与块声明长度不符，或块已截断。")
        end = payload_at + payload
        blocks.append(EngBlock(
            len(blocks), at, payload_at, end, tool, commands, payload, mode, padding,
            _number(_I32, raw, 4, at), _number(_F32, raw, 8, at),
            (_number(_F32, raw, 20, at), _number(_F32, raw, 24, at)),
            _number(_F32, raw, 28, at), field,
        ))
        at = end
    return EngEnvelope(size, table, frame, first, _PAIR16.unpack_from(raw_frame), tuple(tools),
                       tuple(blocks), f"{_SNAPSHOT_VERSION}:{digest.hexdigest()}")


def parse_eng_envelope(data: bytes) -> EngEnvelope:
    if type(data) is not bytes:
        raise WorkbenchError("INVALID_ARGUMENT", "ENG 解析仅接受不可变的 bytes。")
    if len(data) > _MAX_BYTES:
        raise _error("ENG_LIMIT", 0, "ENG 文件超过只读检查上限。")
    return _read_envelope(BytesIO(data), len(data))


def _with_eng_file(path, visit, *, structure_id=None, retained=False):
    # Hold one opened regular file while checking inventory and, if explicitly
    # requested, a bounded supported payload. Never combine versions or paths.
    try:
        fd = os.open(path, os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NONBLOCK", 0))
        with os.fdopen(fd, "rb", buffering=0) as stream:
            before = os.fstat(stream.fileno())
            if not S_ISREG(before.st_mode):
                if retained:
                    raise _snapshot_changed()
                raise WorkbenchError("INVALID_ENG", "ENG 来源必须为普通文件。")
            state = _file_state(before)
            try:
                try:
                    envelope = _read_envelope(stream, before.st_size, file_state=state)
                except WorkbenchError as error:
                    if retained:
                        raise _snapshot_changed() from error
                    raise
                if structure_id is not None and structure_id != envelope.snapshot_id:
                    raise _snapshot_changed()
                return visit(stream, envelope)
            finally:
                if state != _file_state(os.fstat(stream.fileno())):
                    raise _snapshot_changed()
    except (OSError, ValueError, TypeError) as error:
        if retained:
            raise _snapshot_changed() from error
        raise WorkbenchError("ENG_READ_FAILED", "无法只读打开 ENG 来源。") from error


def read_eng_envelope(path: Path | str) -> EngEnvelope:
    """Read the bounded structure only, without opening any encoded payload."""
    return _with_eng_file(path, lambda _stream, envelope: envelope)


def _motion_payload(stream, block, *, retained=False):
    from .eng_motion import motion_coding

    try:
        motion_coding(block)  # Never open a payload with unsupported header parameters.
    except WorkbenchError as error:
        if retained:
            raise _snapshot_changed() from error
        raise
    return _take(stream, block.data_offset, block.encoded_byte_count, block.end_offset)


def _whole_motion_report(stream, envelope):
    from .eng_motion import decode_motion_block

    verified = 0
    for block in envelope.blocks:
        payload = _motion_payload(stream, block)
        if verified + block.encoded_command_count > _MOTION_BLOCK_LIMIT:
            raise _error("ENG_LIMIT", block.offset + 54, "整份 ENG 的只读动作检查超过记录数量上限。")
        verified += len(decode_motion_block(block, payload))
    return verified


def inspect_eng_reference(path: Path | str, *, offset=0, limit=ENG_PAGE, require_motion=False,
                          snapshot_id: str | None = None):
    _validate_page(offset, limit)
    if type(require_motion) is not bool:
        raise WorkbenchError("INVALID_ARGUMENT", "require_motion 需要布尔值。")
    if snapshot_id is None and offset:
        raise WorkbenchError("ENG_SNAPSHOT_REQUIRED", "ENG 后续页需要第 1 页返回的 snapshot_id。")
    if snapshot_id is not None and (type(snapshot_id) is not str
                                    or not _SNAPSHOT_ID.fullmatch(snapshot_id)):
        raise WorkbenchError("INVALID_ARGUMENT", "ENG 结构快照标识格式不正确。")

    def inspect(stream, envelope):
        report = envelope.report(offset=offset, limit=limit)
        if require_motion:
            count = _whole_motion_report(stream, envelope)
            report.update(motion_decoded=True, motion_status="decoded_supported_file",
                          decoded_record_count=count, first_undecoded_offset=None,
                          missing_fields=["unverified_process_settings_and_machine_frame"])
        return report

    return _with_eng_file(path, inspect, structure_id=snapshot_id, retained=snapshot_id is not None)


def read_eng_motion_block(path: Path | str, block_index: int, *, snapshot_id: str | None = None) -> EngMotionBlock:
    """Read one supported block without connecting it to another block or toolpath."""
    from .eng_motion import decode_motion_block

    if type(block_index) is not int or not 0 <= block_index < ENG_MAX_BLOCKS:
        raise WorkbenchError("INVALID_ARGUMENT", "ENG 块索引必须为有效的零基整数。")
    structure_id = motion_id = None
    if snapshot_id is not None:
        if type(snapshot_id) is str and _SNAPSHOT_ID.fullmatch(snapshot_id):
            structure_id = snapshot_id
        elif type(snapshot_id) is str and _MOTION_SNAPSHOT_ID.fullmatch(snapshot_id):
            motion_id = snapshot_id
        else:
            raise WorkbenchError("INVALID_ARGUMENT", "ENG 快照标识格式不正确。")

    def inspect(stream, envelope):
        if block_index >= len(envelope.blocks):
            if motion_id is not None:
                raise _snapshot_changed()
            raise WorkbenchError("INVALID_ARGUMENT", "ENG 文件没有该块索引。")
        block = envelope.blocks[block_index]
        payload = _motion_payload(stream, block, retained=motion_id is not None)
        digest = sha256(f"{_MOTION_SNAPSHOT_VERSION}:{envelope.snapshot_id}:{block_index}:".encode("ascii"))
        digest.update(payload)
        current = f"{_MOTION_SNAPSHOT_VERSION}:{digest.hexdigest()}"
        if motion_id is not None and current != motion_id:
            raise _snapshot_changed()
        previous = envelope.blocks[block_index - 1].tool_index if block_index else None
        return EngMotionBlock(block, len(envelope.blocks), envelope.tools[block.tool_index],
                              previous, decode_motion_block(block, payload), current)

    return _with_eng_file(path, inspect, structure_id=structure_id, retained=snapshot_id is not None)


def inspect_eng_block_motion(path: Path | str, block_index: int, *, offset=0, limit=ENG_PAGE,
                             snapshot_id: str | None = None) -> dict:
    _validate_page(offset, limit, max_offset=ENG_MAX_MOTION_OFFSET)
    if offset and (type(snapshot_id) is not str or not _MOTION_SNAPSHOT_ID.fullmatch(snapshot_id)):
        raise WorkbenchError("ENG_SNAPSHOT_REQUIRED", "动作后续页需要该块首屏返回的 snapshot_id。")
    return read_eng_motion_block(path, block_index, snapshot_id=snapshot_id).report(offset=offset, limit=limit)


def main(argv=None):
    cli = argparse.ArgumentParser(description="只读 ENG 0x0501 结构与受支持的参考块检查，不写加工文件。")
    cli.add_argument("path", type=Path)
    cli.add_argument("--offset", type=int, default=0)
    cli.add_argument("--limit", type=int, default=ENG_PAGE)
    cli.add_argument("--snapshot-id", help="传入第 1 页返回的 snapshot_id，继续同一次结构检查。")
    kind = cli.add_mutually_exclusive_group()
    kind.add_argument("--require-motion", action="store_true", help="只在全部块可解码时报告已检查；不生成刀路。")
    kind.add_argument("--motion-block", type=int, help="只读指定零基块的已证实动作。")
    args = cli.parse_args(argv)
    try:
        if args.motion_block is None:
            report = inspect_eng_reference(args.path, offset=args.offset, limit=args.limit,
                                           require_motion=args.require_motion, snapshot_id=args.snapshot_id)
        else:
            report = inspect_eng_block_motion(args.path, args.motion_block, offset=args.offset, limit=args.limit,
                                              snapshot_id=args.snapshot_id)
    except WorkbenchError as error:
        print(json.dumps({"error": {"code": error.code, "message": str(error)}}, ensure_ascii=True), file=sys.stderr)
        return 2
    print(json.dumps(report, ensure_ascii=True, allow_nan=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
