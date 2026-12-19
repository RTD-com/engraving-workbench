"""Read-only ordinal comparison of S15 evidence and explicit saved or ordered slices."""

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

from . import cam, eng_motion, eng_reference, eng_write_preflight, engraving_recipe, ordered_job_review
from . import r12_trace_plan, relief_job, relief_playback, relief_process, relief_rough_ball, relief_rough_ball_playback
from . import split_convex_recipe_pair_plan, split_convex_recipe_pair_probe, toolpath_model
from .document import WorkbenchError

SCOPE = "offline_eng_reference_comparison"
ORDERED_SCOPE = "offline_ordered_job_eng_reference_comparison"
SPLIT_CONVEX_SCOPE = "offline_project_split_convex_recipe_pair_eng_reference_comparison"
ROUGH_BALL_SCOPE = "offline_saved_relief_flat_rough_ball_finish_eng_reference_comparison"
R12_TRACE_SCOPE = "offline_project_r12_trace_plan_eng_reference_comparison"
R12_TRACE_KIND = "project_r12_trace_plan"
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
class RoughBallPair(Pair):
    phase: str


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


@dataclass(frozen=True, slots=True)
class OrderedSpecification:
    pairs: tuple[Pair, ...]
    tolerances: tuple[tuple[float, float], ...]

    def report(self):
        return {"units": "mm", "pairs": [
            pair.report() | {"position_tolerance_mm": distance, "angle_tolerance_deg": angle}
            for pair, (distance, angle) in zip(self.pairs, self.tolerances, strict=True)]}


def _tolerances(item):
    return (_number(item["position_tolerance_mm"], 0., 1.),
            _number(item["angle_tolerance_deg"], 0., 5.))


def _parse_pairs(items, *, independent_count=0, phase_order=()):
    group = "粗精两相" if phase_order else ("三道" if independent_count == 3 else "两道斜凸")
    if type(items) is not list or (len(items) != independent_count if independent_count else not 1 <= len(items) <= MAX_PAIRS):
        raise ValueError(f"须分别为{group}原工序明确给出一个区间。" if independent_count else
                         f"须明确列出 1 至 {MAX_PAIRS} 对区间。")
    fields = set(Pair.__dataclass_fields__)
    if phase_order:
        fields.update(("phase", "position_tolerance_mm"))
    elif independent_count:
        fields.update(("position_tolerance_mm", "angle_tolerance_deg"))
    pairs, tolerances, count = [], [], 0
    last_ref = None
    for index, item in enumerate(items):
        try:
            if type(item) is not dict or item.keys() != fields:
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
            if independent_count:
                if last_ref is not None and block == last_ref[0]:
                    raise ValueError(f"本{group}对照须各选一个独立参考块，不拆用同一个块。")
                if phase_order:
                    if item["phase"] != phase_order[index]:
                        raise ValueError("请按原序分别绑定 rough 粗相、finish 精相。")
                    # Only original straight v20 cuts can be compared.
                    tolerances.append((_number(item["position_tolerance_mm"], 0., 1.), 0.))
                else:
                    tolerances.append(_tolerances(item))
            last_ref = block, start + n
            values = (block, start, n, item["operation_id"], at, m, item["work_frame_id"], ALIGNMENT, shift)
            pairs.append(RoughBallPair(*values, phase_order[index]) if phase_order else Pair(*values))
            count += max(n, m)
        except (ValueError, OverflowError) as error:
            raise ValueError(f"映射 {index}：{error}") from error
    if count > MAX_ROWS:
        raise WorkbenchError("ENG_COMPARE_LIMIT", f"明确的映射最多比较 {MAX_ROWS} 行。")
    return tuple(pairs), tuple(tolerances)


def parameters(spec):
    try:
        if (type(spec) is not dict
                or spec.keys() != {"units", "position_tolerance_mm", "angle_tolerance_deg", "pairs"}
                or spec["units"] != "mm"):
            raise ValueError("需明确声明毫米、位置和角度容差及有序映射。")
        distance, angle = _tolerances(spec)
        pairs, _ = _parse_pairs(spec["pairs"])
        return Specification(distance, angle, pairs)
    except (ValueError, OverflowError) as error:
        raise WorkbenchError("INVALID_ENG_COMPARE_SPEC", str(error)) from error


def _independent_parameters(spec, count):
    try:
        if type(spec) is not dict or spec.keys() != {"units", "pairs"} or spec["units"] != "mm":
            group = "三道" if count == 3 else "两道斜凸"
            raise ValueError(f"须明示毫米并分别给出{group}映射及各自容差，不接受全局或默认容差。")
        pairs, tolerances = _parse_pairs(spec["pairs"], independent_count=count)
        return OrderedSpecification(pairs, tolerances)
    except (ValueError, OverflowError) as error:
        raise WorkbenchError("INVALID_ENG_COMPARE_SPEC", str(error)) from error


def ordered_parameters(spec):
    return _independent_parameters(spec, 3)


def split_convex_parameters(spec):
    return _independent_parameters(spec, 2)


@dataclass(frozen=True, slots=True)
class RoughBallSpecification:
    pairs: tuple[RoughBallPair, ...]
    tolerances: tuple[tuple[float, float], ...]

    def report(self):
        return {"units": "mm", "pairs": [
            pair.report() | {"position_tolerance_mm": distance}
            for pair, (distance, _) in zip(self.pairs, self.tolerances, strict=True)]}


def rough_ball_parameters(spec):
    try:
        if type(spec) is not dict or spec.keys() != {"units", "pairs"} or spec["units"] != "mm":
            raise ValueError("须明示毫米并分别给出粗、精两相映射及各自位置容差。")
        return RoughBallSpecification(*_parse_pairs(spec["pairs"], independent_count=2,
                                                    phase_order=relief_rough_ball.PHASES))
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


def _mapped(pairs, operations, envelope, *, by_phase=False):
    def key(row):
        return (row.operation_id, row.phase) if by_phase else row.operation_id

    plans = {key(item): item for item in operations}
    last_plan = None
    all_blocks = set()
    decoded_records = 0
    result = []
    for index, pair in enumerate(pairs):
        plan = plans[key(pair)]
        frame = json.loads(plan.frame_json)
        if pair.work_frame_id != frame["frame_id"]:
            raise WorkbenchError("ENG_COMPARE_FRAME_MISMATCH",
                                 f"映射 {index} 的工件坐标标识不等于工序 {plan.operation_id} 的声明。")
        order = plan.phase_index if by_phase else plan.operation_index
        if last_plan is not None and (order, pair.action_start) < last_plan:
            raise WorkbenchError("INVALID_ENG_COMPARE_RANGE",
                                 f"映射 {index} 的工序/动作区间必须按工程原序且互不重叠。")
        last_plan = order, pair.action_start + pair.action_count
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


def _compare_row(index, pair_index, ri, ai, ref, plan, shift, position, angle, *, cut_only=False):
    checks = {}
    raw_ref = _record(ref) if ref is not None else None
    if ref is None:
        status = "plan_only"
    elif plan is None:
        status = "reference_only"
    elif plan["type"] == "event":
        status = "not_comparable"
        checks = {"reason": "reference_motion_record_does_not_identify_events"}
    elif cut_only and plan["motion"] != "cut":
        status = "not_comparable"
        checks = {"reason": "plan_motion_is_not_a_cut"}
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


def _boundary(ref_point, plan, shift, tolerance, at, index, *, end=False, cut_only=False):
    if plan is None or plan["type"] == "event":
        return {"status": "not_comparable", "reason": "requires_matching_slice_and_motion_at_boundary"}
    if cut_only and plan["motion"] != "cut":
        return {"status": "not_comparable", "reason": "plan_motion_is_not_a_cut"}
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


def _compare_ranges(reference, operations, ranges, tolerances, *, cut_only=False, annotate=None, by_phase=False):
    envelope = eng_reference.parse_eng_envelope(reference.raw)
    mappings = _mapped(ranges, operations, envelope, by_phase=by_phase)
    blocks = _read_selected_blocks(reference.raw, mappings)
    pairs, data, total_counts, size = [], [], Counter(), 0
    digest = sha256()
    for pair_index, ((pair, op, block), bounds) in enumerate(zip(mappings, tolerances, strict=True)):
        position, angle = map(F, bounds)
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
                               shift, position, angle, cut_only=cut_only)
            if annotate is not None:
                annotate(row, op, ai)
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
                     "boundary_start": _boundary(raw_start, start_plan, shift, position, block.offset,
                                                 pair.action_start, cut_only=cut_only),
                     "boundary_end": _boundary(records[last_ri].xyz_mm, end_plan, shift, position, records[last_ri].offset,
                                               last_ai, end=True, cut_only=cut_only),
                     "tool": tool})
        total_counts.update(counts)
    return len(envelope.blocks), pairs, tuple(data), dict(total_counts), digest.hexdigest()


def build(reference, source, spec):
    blocks, pairs, data, total_counts, rows_hash = _compare_ranges(
        reference, source.operations, spec.pairs,
        ((spec.position_tolerance_mm, spec.angle_tolerance_deg),) * len(spec.pairs),
    )
    comparisons_hash = cam.canonical_digest({"scope": SCOPE, "schema": VERSION, "reference_token": reference.token(),
                                             "source_preflight_hash": source.preflight_hash, "spec": spec.report(),
                                             "rows_hash": rows_hash, "pairs": pairs})
    info = {"schema_version": VERSION, "scope": SCOPE, "units": "mm", "document_id": source.document_id,
            "revision": source.revision, "comparison_hash": comparisons_hash, "reference_sha256": reference.content_hash,
            "reference_file_size": len(reference.raw), "reference_block_count": blocks,
            "source_preflight_hash": source.preflight_hash, "pair_count": len(pairs), "row_count": len(data),
            "counts": total_counts, "position_tolerance_mm": spec.position_tolerance_mm,
            "angle_tolerance_deg": spec.angle_tolerance_deg,
            "scope_of_match": "selected_position_and_true_xy_arc_evidence_only",
            "whole_file_integrity_verified": False, "motion_classification_verified": False,
            "interblock_motion": "not_inferred", "physical_verified": False, "writes_files": False}
    reference.assert_current()
    return Snapshot(_json(info), _json(pairs), data, reference.identity)


@dataclass(frozen=True, slots=True)
class _OrderedLane:
    """A neutral lane for the ordinal comparator, not a saved S23 operation."""

    path: toolpath_model.PathOperation
    operation_index: int
    kind: str
    source_hash: str

    @property
    def operation_id(self):
        return self.path.operation_id

    @property
    def steps(self):
        return self.path.steps

    @property
    def frame_json(self):
        return _json(self.path.frame.as_dict())

    @property
    def tool_json(self):
        return _json(self.path.tool.as_dict())

    def line(self, index, item):
        return {"index": index, **item.as_dict()}


@dataclass(frozen=True, slots=True)
class OrderedSource:
    operations: tuple[_OrderedLane, ...]
    metadata_json: str

    def summary(self):
        return json.loads(self.metadata_json)


def bind_r12_trace_source(operation, report, record, identity, review_hash, spec):
    """Bind one recomputed original R12 lane and every plan-side range before reference access."""
    if (type(operation) is not toolpath_model.PathOperation
            or operation.source.kind != "computed_offline_preview"
            or operation.source.record_id != operation.operation_id):
        raise WorkbenchError("INVALID_ENG_COMPARE_SOURCE", "须使用当前完整的原序沿线 S14 试算。")
    model_hash = r12_trace_plan.check_recalculated_model(operation, report, record, identity)
    r12_trace_plan.check_path_members(operation, record["r12_source"]["members"])
    last_end = 0
    for index, pair in enumerate(spec.pairs):
        if pair.operation_id != operation.operation_id:
            raise WorkbenchError("INVALID_ENG_COMPARE_RANGE", f"映射 {index} 须使用本次复算的实际工序标识。")
        if pair.work_frame_id != operation.frame.frame_id:
            raise WorkbenchError("ENG_COMPARE_FRAME_MISMATCH", f"映射 {index} 的工件坐标标识与原声明不符。")
        end = pair.action_start + pair.action_count
        if pair.action_start < last_end or end > len(operation.steps):
            raise WorkbenchError("INVALID_ENG_COMPARE_RANGE",
                                 f"映射 {index} 的动作越界、倒序或重叠，不读取参考。")
        last_end = end
    source = {
        "document_id": identity["document_id"], "revision": identity["revision"],
        "source_review_scope": identity["scope"], "source_review_hash": review_hash, "source_model_hash": model_hash,
        "source_record_id": identity["plan_id"], "source_record_name": identity["name"],
        "source_record_hash": identity["record_hash"], "r12_source": record["r12_source"],
        "operation_id": operation.operation_id, "step_count": len(operation.steps), "frame": operation.frame.as_dict(),
    }
    return OrderedSource((_OrderedLane(operation, 0, R12_TRACE_KIND, model_hash),), _json(source))


def build_r12_trace(reference, source, spec):
    """Compare the declared slices as-is. Original witnesses apply only to actual cuts."""
    original = source.summary()
    members = original["r12_source"]["members"]

    def add_witness(row, lane, action_index):
        if action_index is not None:
            step = lane.steps[action_index]
            if step.motion == "cut":
                layer, path = step.path_ref
                row["plan_r12_witness"] = members[path] | {"layer_index": layer, "path_index": path}

    bounds = (spec.position_tolerance_mm, spec.angle_tolerance_deg)
    blocks, pairs, data, counts, rows_hash = _compare_ranges(
        reference, source.operations, spec.pairs, (bounds,) * len(spec.pairs), cut_only=True, annotate=add_witness,
    )
    digest = cam.canonical_digest({"scope": R12_TRACE_SCOPE, "schema": VERSION, "reference_token": reference.token(),
                                   "source": original, "spec": spec.report(), "rows_hash": rows_hash, "pairs": pairs})
    info = original | {
        "schema_version": VERSION, "scope": R12_TRACE_SCOPE, "units": "mm", "comparison_hash": digest,
        "reference_sha256": reference.content_hash, "reference_file_size": len(reference.raw),
        "reference_block_count": blocks, "pair_count": len(pairs), "row_count": len(data), "counts": counts,
        "position_tolerance_mm": bounds[0], "angle_tolerance_deg": bounds[1],
        "scope_of_match": "selected_plan_cut_position_and_true_xy_arc_evidence_only",
        "whole_file_integrity_verified": False, "motion_classification_verified": False,
        "interblock_motion": "not_inferred", "tool_change_verified": False, "target_event_semantics_verified": False,
        "physical_verified": False, "target_format_verified": False, "active_cam_operation": False,
        "executable_model": False, "can_write_eng": False, "writes_files": False, "machine_ready": False,
        "supports_export": False,
    }
    return Snapshot(_json(info), _json(pairs), data, reference.identity)


def bind_ordered_source(snapshot, spec, document_id, revision, review_hash):
    """Verify all three original lanes and their explicit mapping before file access."""
    if not isinstance(snapshot, ordered_job_review.Snapshot) or snapshot.review_hash != review_hash:
        raise WorkbenchError("PREVIEW_MISMATCH", "须使用当前原三道顺序复核摘要，不对照旧结果。")
    try:
        neutral = snapshot.summary()
        expected = {"scope": ordered_job_review.SCOPE, "schema_version": ordered_job_review.VERSION, "units": "mm",
                    "document_id": document_id, "revision": revision, "review_hash": review_hash,
                    "operation_count": 3, "machine_ready": False, "writes_files": False, "supports_export": False,
                    "executable_model": False, "inter_operation_motions_generated": False}
        if (any(neutral.get(key) != value for key, value in expected.items())
                or cam.canonical_digest({k: value for k, value in neutral.items() if k != "review_hash"}) != review_hash
                or len(snapshot.operations) != 3 or len(neutral["operations"]) != 3 or len(spec.pairs) != 3):
            raise ValueError("原三道顺序复核的完整身份、范围或来源不匹配。")
        paths = snapshot.operations
        if any(not isinstance(path, toolpath_model.PathOperation) for path in paths) or len(
                {path.operation_id for path in paths}) != 3:
            raise ValueError("三道原 S14 动作不是具唯一身份的独立工序。")
        if [pair.operation_id for pair in spec.pairs] != [path.operation_id for path in paths]:
            raise WorkbenchError("INVALID_ENG_COMPARE_RANGE", "须按当前顺序复核的三道实际工序各映射一次。")
        lanes = []
        for index, (path, row, pair) in enumerate(zip(paths, neutral["operations"], spec.pairs, strict=True)):
            if pair.work_frame_id != path.frame.frame_id:
                raise WorkbenchError("ENG_COMPARE_FRAME_MISMATCH", f"映射 {index} 的工件坐标标识与原工序不符。")
            if pair.action_start + pair.action_count > len(path.steps):
                raise WorkbenchError("INVALID_ENG_COMPARE_RANGE", f"映射 {index} 的动作区间越界，不读取参考。")
            wire = toolpath_model.Toolpath((path,)).as_dict()
            row_checks = {
                "operation_index": index, "operation_id": path.operation_id, "source": path.source.as_dict(),
                "tool": path.tool.as_dict(), "frame": path.frame.as_dict(), "step_count": len(path.steps),
                "source_model_sha256": cam.canonical_digest(wire),
                "action_sha256": cam.canonical_digest(wire["operations"][0]["steps"]),
            }
            if any(row.get(key) != value for key, value in row_checks.items()):
                raise ValueError(f"三道复核第 {index+1} 道的原动作或声明摘要不符。")
            lanes.append(_OrderedLane(path, index, row["mode"], row["source_model_hash"]))
    except (AttributeError, KeyError, OverflowError, TypeError, ValueError) as error:
        raise WorkbenchError("INVALID_ENG_COMPARE_SOURCE", str(error)) from error
    return OrderedSource(tuple(lanes), _json(neutral))


def build_ordered(reference, source, spec):
    """The same S24 comparator, separate scope and independent declared tolerance per lane."""
    neutral = source.summary()
    blocks, pairs, data, counts, rows_hash = _compare_ranges(reference, source.operations, spec.pairs, spec.tolerances)
    for row, lane, (position, angle) in zip(pairs, neutral["operations"], spec.tolerances, strict=True):
        row.update(
            source_kind=lane["source_kind"], source_scope=lane["source_scope"], source_index=lane["source_index"],
            source_record_id=lane["source_record_id"], source_operation_index=lane["source_operation_index"],
            source_model_sha256=lane["source_model_sha256"], source_action_sha256=lane["action_sha256"],
            position_tolerance_mm=position, angle_tolerance_deg=angle,
        )
    hash_ = cam.canonical_digest({"scope": ORDERED_SCOPE, "schema": VERSION, "reference_token": reference.token(),
                                  "source_review_hash": neutral["review_hash"], "spec": spec.report(),
                                  "rows_hash": rows_hash, "pairs": pairs})
    info = {
        "schema_version": VERSION, "scope": ORDERED_SCOPE, "units": "mm", "document_id": neutral["document_id"],
        "revision": neutral["revision"], "comparison_hash": hash_, "reference_sha256": reference.content_hash,
        "reference_file_size": len(reference.raw), "reference_block_count": blocks, "source_review_scope": neutral["scope"],
        "source_review_hash": neutral["review_hash"], "source_order": neutral["source_order"], "sources": neutral["sources"],
        "pair_count": len(pairs), "row_count": len(data), "counts": counts,
        "scope_of_match": "selected_position_and_true_xy_arc_evidence_only",
        "whole_file_integrity_verified": False, "motion_classification_verified": False, "interblock_motion": "not_inferred",
        "inter_operation_motions_generated": False, "physical_verified": False,
        "can_write_eng": False, "writes_files": False, "machine_ready": False, "supports_export": False,
    }
    reference.assert_current()
    return Snapshot(_json(info), _json(pairs), data, reference.identity)


@dataclass(frozen=True, slots=True)
class SplitConvexSource:
    operations: tuple[_OrderedLane, ...]
    metadata_json: str
    scan_evidence_json: str


def bind_split_convex_source(frozen, checked, spec, document_id, revision, review_hash):
    """Project-specific two-lane adapter; never becomes an S14 job or an S23 source."""
    try:
        (paths, batch), current, handoff = frozen
        identity = {key: current[key] for key in ("scope", "schema_version", "document_id", "revision", "plan_id", "name",
                                                   "record_hash", "current_batch_hash", "replay_evidence_hash")}
        if (cam.canonical_digest(identity) != review_hash or current["review_hash"] != review_hash
                or current["scope"] != split_convex_recipe_pair_plan.REVIEW_SCOPE
                or (current["document_id"], current["revision"]) != (document_id, revision)
                or current["current_batch_hash"] != batch["batch_hash"]
                or checked != current | {"page": checked["page"]}
                or any(current.get(key) is not False for key in (
                    "machine_ready", "writes_files", "active_cam_operation", "supports_export",
                    "inter_operation_motions_generated"))
                or len(paths) != 2 or len(spec.pairs) != 2
                or {lane["kind"] for lane in current["operations"]} != {"on_line", engraving_recipe.SPLIT_CONVEX_PAIR_KIND}
                or len({path.operation_id for path in paths}) != 2):
            raise ValueError("两道离线方案的当前复算身份或范围不符。")
        if [pair.operation_id for pair in spec.pairs] != [path.operation_id for path in paths]:
            raise WorkbenchError("INVALID_ENG_COMPARE_RANGE", "须按当前已核方案对两道原工序各映射一次。")
        lanes, origins, evidence = [], [], []
        for index, (path, lane, pair, request) in enumerate(
                zip(paths, current["operations"], spec.pairs, handoff["operations"], strict=True)):
            if pair.work_frame_id != path.frame.frame_id:
                raise WorkbenchError("ENG_COMPARE_FRAME_MISMATCH", f"映射 {index} 的工件坐标标识与原工序不符。")
            if pair.action_start + pair.action_count > len(path.steps):
                raise WorkbenchError("INVALID_ENG_COMPARE_RANGE", f"映射 {index} 的动作区间越界，不读取参考。")
            if (type(path) is not toolpath_model.PathOperation or lane["operation_index"] != index
                    or lane["operation_id"] != path.operation_id or lane["source"] != path.source.as_dict()
                    or lane["kind"] != request["kind"] or lane["frame"] != path.frame.as_dict()):
                raise ValueError(f"原第 {index+1} 道的模型、顺序或声明不符。")
            lanes.append(_OrderedLane(path, index, lane["kind"], lane["model_hash"]))
            origin = {key: lane[key] for key in ("operation_index", "operation_id", "kind", "entity_ids", "source",
                                                "frame", "tool", "stock", "parameters", "model_hash", "s14_model_hash")}
            if lane["kind"] == engraving_recipe.SPLIT_CONVEX_PAIR_KIND:
                origin |= {key: lane[key] for key in ("source_edges", "outer_geometry_hash", "split_convex_pair_witness_hash")}
                evidence.append({"source_edges": lane["source_edges"], "scan_rows": lane["scan_rows"]})
            else:
                evidence.append(None)
            origins.append(origin)
    except (AttributeError, KeyError, OverflowError, TypeError, ValueError) as error:
        raise WorkbenchError("INVALID_ENG_COMPARE_SOURCE", str(error)) from error
    return SplitConvexSource(tuple(lanes), _json(identity | {"review_hash": review_hash, "operations": origins}), _json(evidence))


def build_split_convex(reference, source, spec):
    original = json.loads(source.metadata_json)
    evidence = json.loads(source.scan_evidence_json)

    def add_witness(row, lane, ai):
        scan = evidence[lane.operation_index]
        if scan is not None and ai is not None:
            step = lane.steps[ai]
            if step.motion == "cut":
                row["plan_scan_witness"] = split_convex_recipe_pair_probe.scan_witness(scan, step.path_ref)

    blocks, pairs, data, counts, rows_hash = _compare_ranges(
        reference, source.operations, spec.pairs, spec.tolerances, cut_only=True, annotate=add_witness,
    )
    for row, lane, (position, angle) in zip(pairs, original["operations"], spec.tolerances, strict=True):
        row.update(position_tolerance_mm=position, angle_tolerance_deg=angle,
                   source_model_sha256=lane["s14_model_hash"], source_kind=lane["source"]["kind"])
    hash_ = cam.canonical_digest({"scope": SPLIT_CONVEX_SCOPE, "schema": VERSION, "reference_token": reference.token(),
                                  "source": original, "spec": spec.report(), "rows_hash": rows_hash, "pairs": pairs})
    info = {
        "schema_version": VERSION, "scope": SPLIT_CONVEX_SCOPE, "units": "mm", "document_id": original["document_id"],
        "revision": original["revision"], "comparison_hash": hash_, "reference_sha256": reference.content_hash,
        "reference_file_size": len(reference.raw), "reference_block_count": blocks, "source_review_scope": original["scope"],
        "source_review_hash": original["review_hash"], "source_batch_hash": original["current_batch_hash"],
        "source_record_id": original["plan_id"], "source_record_name": original["name"],
        "source_record_hash": original["record_hash"], "source_replay_evidence_hash": original["replay_evidence_hash"],
        "operations": original["operations"], "pair_count": len(pairs), "row_count": len(data), "counts": counts,
        "scope_of_match": "selected_plan_cut_position_and_true_xy_arc_evidence_only",
        "interblock_motion": "not_inferred", "tool_change_verified": False, "inter_operation_transition_verified": False,
        "whole_file_integrity_verified": False, "motion_classification_verified": False,
        "inter_operation_motions_generated": False, "physical_verified": False, "active_cam_operation": False,
        "can_write_eng": False, "writes_files": False, "machine_ready": False, "supports_export": False,
    }
    reference.assert_current()
    return Snapshot(_json(info), _json(pairs), data, reference.identity)


@dataclass(frozen=True, slots=True)
class _RoughBallLane:
    operation_id: str
    operation_index: int
    phase: str
    phase_index: int
    kind: str
    model: relief_process.ProcessSnapshot
    operand: relief_rough_ball.RoughPhase | relief_rough_ball.FinishPhase

    @property
    def steps(self):
        return self.model.steps

    @property
    def frame_json(self):
        return _json(self.operand.source.parameters["frame"])

    @property
    def tool_json(self):
        return _json(self.operand.source.parameters["tool"])

    @property
    def source_hash(self):
        return self.operand.phase_hash

    def line(self, index, step):
        line = step.line
        source = self.operand.source
        return {
            "index": index, "phase": self.phase, "phase_index": self.phase_index,
            "operation_id": self.operation_id, "operation_index": self.operation_index,
            "type": "line", "motion": line.motion,
            "start_mm": list(line.start_mm), "end_mm": list(line.end_mm),
            "stage_id": step.stage.stage_id, "layer_index": step.layer_index,
            "row_index": line.row_index, "span_index": line.span_index, "grid_id": source.grid_id,
            "boundary_id": source.boundary_id,
            "source_s19_action_index": self.operand.source_indices[index] if self.phase == "rough" else index,
        }


@dataclass(frozen=True, slots=True)
class RoughBallSource:
    operations: tuple[_RoughBallLane, ...]
    metadata_json: str


def bind_rough_ball_source(saved, operation, operation_index, grid, parameters, spec, document_id, revision,
                           source_plan_hash, preview_plan_hash):
    """Bind both complete native-v20 action inventories before opening the reference."""
    try:
        if (type(saved) is not relief_job.SavedRoughBallReliefSnapshot
                or saved.scope != relief_job.ROUGH_BALL_SAVED_SCOPE or saved.operation_id != operation.id
                or type(saved.preview) is not relief_rough_ball.RoughBallReview
                or saved.plan_hash != source_plan_hash or saved.preview.plan_hash != preview_plan_hash
                or saved.plan_hash != relief_job.saved_plan_identity(operation, preview_plan_hash, saved.scope)):
            raise WorkbenchError("PREVIEW_MISMATCH", "请使用同一当前已存混刀组与本次完整复算摘要。")
        preview = saved.preview
        checked = relief_rough_ball_playback.validate_source_actions(saved)
        relief_rough_ball.require_current(preview, grid, parameters, document_id, revision)
        lanes, facts = [], []
        for i, (phase, original, model, pair) in enumerate(
                zip(relief_rough_ball.PHASES, preview.operands, checked.models, spec.pairs, strict=True)):
            setup, source = original.source.parameters, original.source
            if (pair.operation_id, pair.phase) != (operation.id, phase):
                raise WorkbenchError("INVALID_ENG_COMPARE_RANGE", f"映射 {i} 须绑定已存工序及其原 {phase} 相。")
            if pair.work_frame_id != setup["frame"]["frame_id"]:
                raise WorkbenchError("ENG_COMPARE_FRAME_MISMATCH", f"映射 {i} 的工件坐标标识与原 {phase} 相不符。")
            if pair.action_start + pair.action_count > original.count:
                raise WorkbenchError("INVALID_ENG_COMPARE_RANGE", f"映射 {i} 越出原 {phase} 相的动作区间。")
            lanes.append(_RoughBallLane(operation.id, operation_index, phase, i, relief_job.ROUGH_BALL_KIND,
                                        model, original))
            facts.append({
                "phase": phase, "phase_index": i, "operation_id": operation.id, "operation_index": operation_index,
                "phase_hash": original.phase_hash, "source_s19_plan_hash": source.plan_hash,
                "source_s19_scope": source.scope, "step_count": original.count,
                "grid_id": source.grid_id, "boundary_id": source.boundary_id, "stage": original.stage.report(),
                "frame": setup["frame"], "tool": setup["tool"], "virtual_safety_plane_z_mm": setup["safety_z_mm"],
            })
        setup = preview.operands[0].source.parameters
        metadata = {
            "document_id": document_id, "revision": revision, "operation_id": operation.id,
            "operation_index": operation_index, "source_scope": saved.scope,
            "source_plan_hash": source_plan_hash, "preview_plan_hash": preview_plan_hash,
            "phase_order": list(relief_rough_ball.PHASES), "phases": facts,
            "stock": {"stock_id": preview.stock_id, "material_id": preview.material_id,
                      "bounds_work_mm": setup["bounds_work_mm"], "thickness_mm": setup["stock_thickness_mm"]},
        }
    except relief_playback.PlaybackError as error:
        # Shared bounds check applies to both XY footprints, not to flat stock removal.
        message = str(error).replace("完整平底圆盘扫掠", "完整刀具 XY 投影圆盘扫掠")
        raise WorkbenchError("INVALID_ENG_COMPARE_SOURCE", message) from error
    except (AttributeError, KeyError, IndexError, OverflowError, RecursionError, TypeError, ValueError) as error:
        raise WorkbenchError("INVALID_ENG_COMPARE_SOURCE", "未能完整核对已存混刀原相、阶段或动作。") from error
    return RoughBallSource(tuple(lanes), _json(metadata))


def build_rough_ball(reference, source, spec):
    origin = json.loads(source.metadata_json)

    def tag_phase(row, lane, _ai):
        # Even a reference-only extra record retains the actual bound phase.
        row.update(phase=lane.phase, phase_index=lane.phase_index, operation_id=lane.operation_id,
                   operation_index=lane.operation_index)

    blocks, pairs, data, counts, rows_hash = _compare_ranges(
        reference, source.operations, spec.pairs, spec.tolerances, cut_only=True, annotate=tag_phase, by_phase=True,
    )
    for row, phase, (position, _) in zip(pairs, origin["phases"], spec.tolerances, strict=True):
        row.update(phase_index=phase["phase_index"], position_tolerance_mm=position,
                   source_s19_plan_hash=phase["source_s19_plan_hash"])
        row["tool"]["tool_geometry_verified"] = False
    digest = cam.canonical_digest({"scope": ROUGH_BALL_SCOPE, "schema": VERSION, "reference_token": reference.token(),
                                   "source": origin, "spec": spec.report(), "rows_hash": rows_hash, "pairs": pairs})
    info = origin | {
        "schema_version": VERSION, "scope": ROUGH_BALL_SCOPE, "units": "mm", "comparison_hash": digest,
        "reference_sha256": reference.content_hash, "reference_file_size": len(reference.raw),
        "reference_block_count": blocks, "pair_count": len(pairs), "row_count": len(data), "counts": counts,
        "scope_of_match": "selected_plan_straight_cut_start_end_xyz_geometry_only",
        "whole_file_integrity_verified": False, "motion_classification_verified": False,
        "interblock_motion": "not_inferred", "inter_phase_connection": None, "tool_change_verified": False,
        "stock_transition_verified": False, "physical_verified": False, "target_format_verified": False,
        "target_event_semantics_verified": False, "active_cam_operation": False, "executable_model": False,
        "can_write_eng": False, "writes_files": False, "machine_ready": False, "supports_export": False,
    }
    reference.assert_current()
    return Snapshot(_json(info), _json(pairs), data, reference.identity)
