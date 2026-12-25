"""Read-only ordinal comparison of explicitly mapped S15 and saved S23 evidence."""

from collections import Counter
from contextlib import ExitStack
from dataclasses import asdict, dataclass
from fractions import Fraction as F
from hashlib import sha256
import json
from math import atan2, degrees, hypot, isfinite
import os
from pathlib import Path, PureWindowsPath
import re
import stat

from . import cam, eng_motion, eng_reference, eng_write_preflight
from .document import WorkbenchError

SCOPE = "offline_eng_reference_comparison"
VERSION = 1
ALIGNMENT = "aligned_xyz_translation"
MAX_FILE_BYTES = 16 * 1024 * 1024
MAX_ROWS_BYTES = 16 * 1024 * 1024
MAX_PAIRS = 64
MAX_ROWS = 8192
MAX_DECODED_RECORDS = 64_000
MAX_PAGE = 100
MAX_PATH_CHARS = 240
_WINDOWS = os.name == "nt"


def _json(row):
    return json.dumps(row, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def hash_value(value):
    return type(value) is str and re.fullmatch(r"[0-9a-f]{64}", value) is not None


@dataclass(frozen=True, slots=True)
class Pair:
    block_index: int
    record_start: int
    record_count: int
    operation_id: str
    action_start: int
    action_count: int
    work_frame_id: str
    alignment: str
    reference_to_work_mm: tuple[float, float, float]

    def report(self):
        return asdict(self) | {"reference_to_work_mm": list(self.reference_to_work_mm)}


@dataclass(frozen=True, slots=True)
class Specification:
    position_tolerance_mm: float
    angle_tolerance_deg: float
    pairs: tuple[Pair, ...]

    def report(self):
        return {"units": "mm", "position_tolerance_mm": self.position_tolerance_mm,
                "angle_tolerance_deg": self.angle_tolerance_deg, "pairs": [pair.report() for pair in self.pairs]}

    @property
    def operation_ids(self):
        return list(dict.fromkeys(pair.operation_id for pair in self.pairs))


def _number(value, low, high):
    if type(value) not in (int, float) or not low <= value <= high or not isfinite(value):
        raise ValueError(f"需显式有限数值，范围 {low} 至 {high}。")
    return float(value)


def _index(value, low, high):
    if type(value) is not int or not low <= value <= high:
        raise ValueError(f"索引或计数须为 {low} 至 {high} 的整数。")
    return value


def parameters(spec):
    try:
        if (type(spec) is not dict
                or spec.keys() != {"units", "position_tolerance_mm", "angle_tolerance_deg", "pairs"}
                or spec["units"] != "mm"):
            raise ValueError("需明确声明毫米、位置和角度容差及有序映射。")
        distance = _number(spec["position_tolerance_mm"], 0., 1.)
        angle = _number(spec["angle_tolerance_deg"], 0., 5.)
        if type(spec["pairs"]) is not list or not 1 <= len(spec["pairs"]) <= MAX_PAIRS:
            raise ValueError(f"须明确列出 1 至 {MAX_PAIRS} 对区间。")
        pairs, count = [], 0
        last_ref = None
        for index, item in enumerate(spec["pairs"]):
            try:
                if type(item) is not dict or item.keys() != Pair.__dataclass_fields__.keys():
                    raise ValueError("映射字段缺少或包含未知字段。")
                block = _index(item["block_index"], 0, eng_reference.ENG_MAX_BLOCKS - 1)
                start = _index(item["record_start"], 0, eng_reference.ENG_MAX_MOTION_OFFSET)
                n = _index(item["record_count"], 1, MAX_ROWS)
                at = _index(item["action_start"], 0, eng_write_preflight.MAX_ACTIONS - 1)
                m = _index(item["action_count"], 1, MAX_ROWS)
                if not all(eng_write_preflight.valid_id(item[k]) for k in ("operation_id", "work_frame_id")):
                    raise ValueError("须明确完整工序和工件坐标系标识。")
                if item["alignment"] != ALIGNMENT:
                    raise ValueError("只接受显式同手性同向 XYZ 平移，不拟合、不反射或换算。")
                shift = item["reference_to_work_mm"]
                if type(shift) is not list or len(shift) != 3:
                    raise ValueError("须明确参考→工件 XYZ 三个毫米平移值。")
                shift = tuple(_number(v, -1.e9, 1.e9) for v in shift)
                if last_ref is not None and (block, start) < last_ref:
                    raise ValueError("参考块与所选记录必须按原序且互不重叠。")
                last_ref = block, start + n
                pairs.append(Pair(block, start, n, item["operation_id"], at, m, item["work_frame_id"], ALIGNMENT, shift))
                count += max(n, m)
            except (ValueError, OverflowError) as error:
                raise ValueError(f"映射 {index}：{error}") from error
        if count > MAX_ROWS:
            raise WorkbenchError("ENG_COMPARE_LIMIT", f"明确的映射最多比较 {MAX_ROWS} 行。")
        return Specification(distance, angle, tuple(pairs))
    except (ValueError, OverflowError) as error:
        raise WorkbenchError("INVALID_ENG_COMPARE_SPEC", str(error)) from error


def _changed():
    return WorkbenchError("ENG_REFERENCE_CHANGED", "参考文件已被替换或在读取中改变，请从首屏重新比较。")


def _state(info, *, across_interfaces=False):
    # Windows path stat exposes creation time in ctime, whereas fstat can
    # expose the NTFS change time. Use the common creation stamp across
    # those interfaces and preserve each interface's own ctime separately.
    time = info.st_birthtime_ns if _WINDOWS and across_interfaces else info.st_ctime_ns
    mode = stat.S_IFMT(info.st_mode) if across_interfaces else info.st_mode
    return info.st_dev, info.st_ino, mode, info.st_size, info.st_mtime_ns, time


def _regular(info):
    return (stat.S_ISREG(info.st_mode) and info.st_nlink == 1
            and not (getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT))


def _relative(path):
    if not isinstance(path, (str, Path)):
        raise WorkbenchError("INVALID_ARGUMENT", "参考来源须为当前工作区的相对路径。")
    raw = path.as_posix() if isinstance(path, Path) else path
    if not raw or "\0" in raw:
        raise WorkbenchError("INVALID_ARGUMENT", "参考来源须为当前工作区的相对路径。")
    # Check every literal component before Path can normalize dots or repeat
    # separators. Use one portable spelling on Windows and POSIX alike.
    parts = raw.split("/")
    if (len(raw) > MAX_PATH_CHARS or not raw.isprintable() or any(c in raw for c in '\\:<>"|?*')
            or any(not part or part in {".", ".."} or part.strip() != part or part.endswith(".")
                   or PureWindowsPath(part).is_reserved() for part in parts)):
        raise WorkbenchError("PATH_OUTSIDE_WORKSPACE", "只接受 / 分隔的工作区相对路径，不接受别名或保留名称。")
    return Path(*parts)


def _unguarded_paths(root, name):
    """Verify an ordinary directory chain; refuse links, including reparse points."""
    at = root
    for part in name.parts[:-1]:
        at = at / part
        info = at.lstat()
        if (not stat.S_ISDIR(info.st_mode)
                or (getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT)):
            raise WorkbenchError("PATH_OUTSIDE_WORKSPACE", "参考来源不得经过链接或非普通工作区目录。")
    final = root / name
    info = final.lstat()
    if not _regular(info) or final.resolve(strict=True) != final:
        raise WorkbenchError("INVALID_ENG_REFERENCE_FILE", "参考来源必须是工作区内的普通独立文件，不接受链接。")
    return info


def _opened(root, name, stack):
    flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NONBLOCK", 0)
    if os.open in os.supports_dir_fd and hasattr(os, "O_NOFOLLOW") and hasattr(os, "O_DIRECTORY"):
        flags |= os.O_NOFOLLOW
        dflags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
        parent = os.open(root, dflags)
        stack.callback(os.close, parent)
        for part in name.parts[:-1]:
            parent = os.open(part, dflags, dir_fd=parent)
            stack.callback(os.close, parent)
        return os.open(name.name, flags, dir_fd=parent)
    return os.open(root / name, flags)


@dataclass(frozen=True, slots=True)
class ReferenceIdentity:
    """Small, immutable path/handle stamps; freshness checking reads no payload."""

    root: Path
    name: Path
    path_state: tuple
    handle_state: tuple

    def assert_current(self):
        try:
            before = _unguarded_paths(self.root, self.name)
            with ExitStack() as stack:
                fd = _opened(self.root, self.name, stack)
                stack.callback(os.close, fd)
                opened = os.fstat(fd)
                same = (_regular(opened) and _state(before) == self.path_state
                        and _state(opened) == self.handle_state
                        and _state(before, across_interfaces=True) == _state(opened, across_interfaces=True)
                        and _state(_unguarded_paths(self.root, self.name)) == self.path_state)
        except (OSError, RuntimeError, WorkbenchError) as error:
            raise _changed() from error
        if not same:
            raise _changed()

    def token(self, content_hash):
        # Bind same-byte replacements and selected workspace identities, but
        # do not expose native paths, inode numbers or modification timestamps.
        return cam.canonical_digest({"workspace": str(self.root), "path": self.name.as_posix(),
                                     "path_state": self.path_state, "handle_state": self.handle_state,
                                     "sha256": content_hash})


@dataclass(frozen=True, slots=True)
class Reference:
    identity: ReferenceIdentity
    raw: bytes
    content_hash: str

    def assert_current(self):
        self.identity.assert_current()

    def token(self):
        return self.identity.token(self.content_hash)


def read_reference(workspace, path):
    name = _relative(path)
    try:
        root = Path(workspace).resolve(strict=True)
        before = _unguarded_paths(root, name)
        if not 0 < before.st_size <= MAX_FILE_BYTES:
            raise WorkbenchError("ENG_COMPARE_LIMIT", f"参考文件必须非空且不超过 {MAX_FILE_BYTES:,} 字节。")
        path_state = _state(before)
        with ExitStack() as stack:
            fd = _opened(root, name, stack)
            try:
                stream = os.fdopen(fd, "rb")
            except BaseException:
                os.close(fd)
                raise
            stack.enter_context(stream)
            info = os.fstat(stream.fileno())
            handle_state = _state(info)
            if (not _regular(info) or _state(info, across_interfaces=True) != _state(before, across_interfaces=True)
                    or _state(_unguarded_paths(root, name)) != path_state):
                raise _changed()
            raw = stream.read(MAX_FILE_BYTES + 1)
            if len(raw) != before.st_size or _state(os.fstat(stream.fileno())) != handle_state:
                raise _changed()
        reference = Reference(ReferenceIdentity(root, name, path_state, handle_state), raw, sha256(raw).hexdigest())
        reference.assert_current()
        return reference
    except (OSError, RuntimeError, ValueError, TypeError) as error:
        raise WorkbenchError("ENG_REFERENCE_READ_FAILED", "无法只读打开工作区参考文件。") from error


def _mapped(spec, source, envelope):
    plans = {item.operation_id: item for item in source.operations}
    last_plan = None
    all_blocks = set()
    decoded_records = 0
    result = []
    for index, pair in enumerate(spec.pairs):
        plan = plans[pair.operation_id]
        frame = json.loads(plan.frame_json)
        if pair.work_frame_id != frame["frame_id"]:
            raise WorkbenchError("ENG_COMPARE_FRAME_MISMATCH",
                                 f"映射 {index} 的工件坐标标识不等于工序 {plan.operation_id} 的声明。")
        if last_plan is not None and (plan.operation_index, pair.action_start) < last_plan:
            raise WorkbenchError("INVALID_ENG_COMPARE_RANGE",
                                 f"映射 {index} 的工序/动作区间必须按工程原序且互不重叠。")
        last_plan = plan.operation_index, pair.action_start + pair.action_count
        if pair.block_index >= len(envelope.blocks):
            raise WorkbenchError("INVALID_ENG_COMPARE_RANGE", f"映射 {index} 的参考块 {pair.block_index} 不存在。")
        block = envelope.blocks[pair.block_index]
        if pair.record_start + pair.record_count > block.encoded_command_count:
            raise WorkbenchError("INVALID_ENG_COMPARE_RANGE",
                                 f"映射 {index} 的记录越出块 {block.index}（偏移 0x{block.offset:X}）。")
        if pair.action_start + pair.action_count > len(plan.steps):
            raise WorkbenchError("INVALID_ENG_COMPARE_RANGE",
                                 f"映射 {index} 的动作越出工序 {plan.operation_id}。")
        if block.index not in all_blocks:
            decoded_records += block.encoded_command_count
            all_blocks.add(block.index)
            if decoded_records > MAX_DECODED_RECORDS:
                raise WorkbenchError("ENG_COMPARE_LIMIT", "完整解码所选块超过记录上限。")
        result.append((pair, plan, block))
    return result


def _read_selected_blocks(raw, mappings):
    blocks = {}
    for _, _, block in mappings:
        if block.index not in blocks:
            blocks[block.index] = eng_motion.decode_motion_block(block, raw[block.data_offset:block.end_offset])
    return blocks


def _coords(reference, plan, shift, tolerance):
    # Compare the exact represented values first, then round the report fields
    # for display. A large shift never rounds away a real difference.
    aligned = tuple(F(r) + t for r, t in zip(reference, shift, strict=True))
    delta = tuple(a - F(p) for a, p in zip(aligned, plan, strict=True))
    maximum = max(map(abs, delta))
    return {"within_tolerance": maximum <= tolerance, "reference_work_mm": list(map(float, aligned)),
            "delta_mm": list(map(float, delta)), "max_abs_delta_mm": float(maximum)}


def _delta(value, expected, tolerance):
    d = F(value) - F(expected)
    return {"reference": value, "plan": expected, "delta": float(d), "within_tolerance": abs(d) <= tolerance}


def _radius(record_point, center, ideal, tolerance):
    x, y = (F(point) - F(c) for point, c in zip(record_point[:2], center, strict=True))
    minimum, maximum = max(F(0), F(ideal) - tolerance), F(ideal) + tolerance
    squared = x*x + y*y
    low_squared, high_squared = minimum*minimum, maximum*maximum
    estimate = hypot(float(x), float(y))
    check = {"reference": estimate, "plan": ideal, "delta": estimate - ideal,
             "within_tolerance": low_squared <= squared <= high_squared}
    if not check["within_tolerance"]:
        check["exact_radius_range_relation"] = "below_minimum" if squared < low_squared else "above_maximum"
    return check


def _angle(start, center):
    # The S15 arc decoder already verified the vector nonzero.
    return degrees(atan2(start[1] - center[1], start[0] - center[0])) % 360.


def _heading(value, expected, tolerance):
    delta = (F(value) - F(expected) + 180) % 360 - 180
    return {"reference": value, "plan": expected, "delta": float(delta), "within_tolerance": abs(delta) <= tolerance}


def _record(row):
    raw = {"offset": row.offset, "opcode": row.opcode, "kind": row.kind,
           "start_xyz_mm": list(row.start_xyz_mm), "xyz_mm": list(row.xyz_mm),
           "repeated_position": row.start_xyz_mm == row.xyz_mm}
    if row.kind == "arc":
        raw.update(center_xy_mm=list(row.center_xy_mm), sweep_deg=row.sweep_deg,
                   start_angle_deg=_angle(row.start_xyz_mm, row.center_xy_mm))
    return raw


def _compare_row(index, pair_index, ri, ai, ref, plan, shift, position, angle):
    checks = {}
    raw_ref = _record(ref) if ref is not None else None
    if ref is None:
        status = "plan_only"
    elif plan is None:
        status = "reference_only"
    elif plan["type"] == "event":
        status = "not_comparable"
        checks = {"reason": "reference_motion_record_does_not_identify_events"}
    else:
        checks = {"start": _coords(ref.start_xyz_mm, plan["start_mm"], shift, position),
                  "end": _coords(ref.xyz_mm, plan["end_mm"], shift, position)}
        arc = plan["type"] == "arc"
        checks["arc_kind"] = {"within_tolerance": arc == (ref.kind == "arc")}
        checks["repeated_position"] = {"within_tolerance": raw_ref["repeated_position"] ==
                                      (plan["start_mm"] == plan["end_mm"] and not arc)}
        if arc and ref.kind == "arc":
            checks.update(
                arc_center=_coords(ref.center_xy_mm, plan["center_mm"][:2], shift[:2], position),
                arc_start_radius=_radius(ref.start_xyz_mm, ref.center_xy_mm, plan["radius_mm"], position),
                arc_end_radius=_radius(ref.xyz_mm, ref.center_xy_mm, plan["radius_mm"], position),
                arc_start_angle=_heading(raw_ref["start_angle_deg"], plan["start_angle_deg"], angle),
                arc_sweep=_delta(ref.sweep_deg, plan["sweep_deg"], angle),
                arc_direction={"reference": "ccw" if ref.sweep_deg > 0 else "cw",
                               "plan": "ccw" if plan["sweep_deg"] > 0 else "cw",
                               "within_tolerance": (ref.sweep_deg > 0) == (plan["sweep_deg"] > 0)},
                arc_turn_class={"within_tolerance": abs(plan["sweep_deg"]) < 360},
            )
        status = "match" if all(item["within_tolerance"] for item in checks.values()) else "difference"
    return {"index": index, "pair_index": pair_index, "record_index": ri, "action_index": ai,
            "reference": raw_ref, "plan": plan, "status": status, "checks": checks,
            "motion_classification": "not_verified"}


def _boundary(ref_point, plan, shift, tolerance, at, index, *, end=False):
    if plan is None or plan["type"] == "event":
        return {"status": "not_comparable", "reason": "requires_matching_slice_and_motion_at_boundary"}
    point = plan["end_mm" if end else "start_mm"]
    return {"status": "position_only", "reference_offset": at,
            "reference_xyz_mm": list(ref_point), "action_index": index, "plan_xyz_mm": point,
            "check": _coords(ref_point, point, shift, tolerance)}


def _tool(reference_tool, declared, mm, angle):
    shapes = {"diameter_mm": _delta(reference_tool.diameter_mm, declared["diameter_mm"], mm)}
    if declared["kind"] == "v_bit":
        shapes["tip_diameter_mm"] = _delta(reference_tool.tip_diameter_mm, declared["tip_diameter_mm"], mm)
        shapes["included_angle_deg"] = _delta(degrees(reference_tool.included_angle_rad), declared["included_angle_deg"], angle)
    return {"scope": "observed_dimensions_only", "reference": asdict(reference_tool), "plan": declared,
            "checks": shapes, "identity_or_tool_change_verified": False}


@dataclass(frozen=True, slots=True)
class Snapshot:
    metadata: str
    pairs: str
    rows: tuple[str, ...]
    reference_identity: ReferenceIdentity

    def assert_current(self):
        self.reference_identity.assert_current()

    @property
    def comparison_hash(self):
        return json.loads(self.metadata)["comparison_hash"]

    def summary(self):
        return json.loads(self.metadata) | {"pairs": json.loads(self.pairs)}

    def page(self, offset, limit):
        if offset > len(self.rows):
            raise WorkbenchError("INVALID_ARGUMENT", "比较页偏移超过已明确映射的行数。")
        end = offset + limit
        return json.loads(self.metadata) | {"offset": offset, "next_offset": end if end < len(self.rows) else None,
                                            "rows": [json.loads(row) for row in self.rows[offset:end]]}


def build(reference, source, spec):
    envelope = eng_reference.parse_eng_envelope(reference.raw)
    mappings = _mapped(spec, source, envelope)
    blocks = _read_selected_blocks(reference.raw, mappings)
    position, angle = map(F, (spec.position_tolerance_mm, spec.angle_tolerance_deg))
    pairs, data, total_counts, size = [], [], Counter(), 0
    digest = sha256()
    for pair_index, (pair, op, block) in enumerate(mappings):
        shift = tuple(map(F, pair.reference_to_work_mm))
        records = blocks[block.index]
        count = max(pair.record_count, pair.action_count)
        counts = Counter()
        first_row = len(data)
        for local in range(count):
            ri = pair.record_start + local if local < pair.record_count else None
            ai = pair.action_start + local if local < pair.action_count else None
            row = _compare_row(len(data), pair_index, ri, ai, records[ri] if ri is not None else None,
                               op.line(ai, op.steps[ai]) if ai is not None else None,
                               shift, position, angle)
            counts[row["status"]] += 1
            serialized = _json(row)
            encoded = serialized.encode("utf-8") + b"\n"
            size += len(encoded)
            if size > MAX_ROWS_BYTES:
                raise WorkbenchError("ENG_COMPARE_LIMIT", "明确比较的动作和报告超出总量上限。")
            data.append(serialized)
            digest.update(encoded)
        last_ri = pair.record_start + pair.record_count - 1
        last_ai = pair.action_start + pair.action_count - 1
        start_plan = op.line(pair.action_start, op.steps[pair.action_start]) if pair.record_start == 0 else None
        end_plan = op.line(last_ai, op.steps[last_ai]) if last_ri + 1 == len(records) and pair.record_count == pair.action_count else None
        raw_start = (*block.xy_header_raw, -block.float_plus28_raw)
        tool = _tool(envelope.tools[block.tool_index], json.loads(op.tool_json), position, angle)
        pairs.append(pair.report() | {"pair_index": pair_index, "operation_index": op.operation_index,
                     "operation_kind": op.kind, "source_hash": op.source_hash, "frame": json.loads(op.frame_json),
                     "block_offset": block.offset, "block_data_offset": block.data_offset, "block_end_offset": block.end_offset,
                     "coding_mode": block.coding_mode, "block_record_count": len(records), "first_row_index": first_row,
                     "row_count": count, "counts": dict(counts),
                     "boundary_start": _boundary(raw_start, start_plan, shift, position, block.offset, pair.action_start),
                     "boundary_end": _boundary(records[last_ri].xyz_mm, end_plan, shift, position, records[last_ri].offset,
                                               last_ai, end=True),
                     "tool": tool})
        total_counts.update(counts)
    comparisons_hash = cam.canonical_digest({"scope": SCOPE, "schema": VERSION, "reference_token": reference.token(),
                                             "source_preflight_hash": source.preflight_hash, "spec": spec.report(),
                                             "rows_hash": digest.hexdigest(), "pairs": pairs})
    info = {"schema_version": VERSION, "scope": SCOPE, "units": "mm", "document_id": source.document_id,
            "revision": source.revision, "comparison_hash": comparisons_hash, "reference_sha256": reference.content_hash,
            "reference_file_size": len(reference.raw), "reference_block_count": len(envelope.blocks),
            "source_preflight_hash": source.preflight_hash, "pair_count": len(pairs), "row_count": len(data),
            "counts": dict(total_counts), "position_tolerance_mm": spec.position_tolerance_mm,
            "angle_tolerance_deg": spec.angle_tolerance_deg,
            "scope_of_match": "selected_position_and_true_xy_arc_evidence_only",
            "whole_file_integrity_verified": False, "motion_classification_verified": False,
            "interblock_motion": "not_inferred", "physical_verified": False, "writes_files": False}
    reference.assert_current()
    return Snapshot(_json(info), _json(pairs), tuple(data), reference.identity)
