"""Strict neutral format for ordered, offline-only toolpath evidence."""

from dataclasses import dataclass
import json
from math import cos, dist, fsum, hypot, isfinite, radians, sin, ulp
import re

from . import machining_setup
from .document import WorkbenchError
from .geometry import number

SCOPE = "neutral_offline_toolpath"
VERSION = 1
MAX_OPERATIONS = 100
MAX_STEPS = 32_000
MAX_JSON_BYTES = 16 * 1024 * 1024
OFFLINE_RECIPE_SOURCE = "offline_recipe_preview"
_COMPUTED_SOURCES = ("computed_offline_preview", OFFLINE_RECIPE_SOURCE)
SOURCE_KINDS = (*_COMPUTED_SOURCES, "explicit_design_review", "reference_read_only")
MOTIONS = ("cut", "connect", "approach", "retract", "drill")
EVENTS = ("pause", "tool_change")
type XYZ = tuple[float, float, float]


@dataclass(frozen=True, slots=True)
class PathTool:
    tool_id: str
    kind: str
    diameter_mm: float
    details: tuple[tuple[str, float], ...]

    def as_dict(self):
        return {"tool_id": self.tool_id, "kind": self.kind, "diameter_mm": self.diameter_mm, **dict(self.details)}


@dataclass(frozen=True, slots=True)
class WorkFrame:
    frame_id: str
    origin: tuple[float, float]

    def as_dict(self):
        return {"frame_id": self.frame_id, "origin_drawing_xy_mm": list(self.origin),
                "xy_axes": "drawing_xy_aligned", "z_zero": "stock_top"}


@dataclass(frozen=True, slots=True)
class PathSource:
    kind: str
    record_id: str
    entity_ids: tuple[str, ...]
    parameter_sources: tuple[tuple[str, str], ...]

    def as_dict(self):
        return {"kind": self.kind, "record_id": self.record_id, "entity_ids": list(self.entity_ids),
                "parameter_sources": dict(self.parameter_sources)}


@dataclass(frozen=True, slots=True)
class XYArc:
    center: XYZ
    radius: float
    start_angle: float
    sweep: float

    def as_dict(self):
        return {"center_mm": list(self.center), "radius_mm": self.radius,
                "start_angle_deg": self.start_angle, "sweep_deg": self.sweep}


@dataclass(frozen=True, slots=True)
class Motion:
    motion: str
    start: XYZ
    end: XYZ
    entity_id: str | None
    path_ref: tuple[int, int] | None
    path_closed: bool | None
    arc: XYArc | None = None

    def as_dict(self):
        return {"type": "arc" if self.arc else "line", "motion": self.motion,
                "start_mm": list(self.start), "end_mm": list(self.end), "entity_id": self.entity_id,
                "path_ref": list(self.path_ref) if self.path_ref is not None else None, "path_closed": self.path_closed,
                **(self.arc.as_dict() if self.arc is not None else {})}


@dataclass(frozen=True, slots=True)
class AuxiliaryEvent:
    event: str
    at: XYZ
    tool_id: str | None = None

    def as_dict(self):
        return {"type": "event", "event": self.event, "at_mm": list(self.at),
                **({"tool_id": self.tool_id} if self.tool_id is not None else {})}


@dataclass(frozen=True, slots=True)
class PathOperation:
    operation_id: str
    tool: PathTool
    frame: WorkFrame
    source: PathSource
    steps: tuple[Motion | AuxiliaryEvent, ...]

    def metrics(self) -> dict:
        """Measure only motion in this operation's own work frame."""
        low, high = [float("inf")] * 3, [float("-inf")] * 3
        lengths = []
        lines = 0

        def include(point):
            for i, value in enumerate(point):
                low[i] = min(low[i], value)
                high[i] = max(high[i], value)

        for move in self.steps:
            if not isinstance(move, Motion):
                continue
            include(move.start)
            include(move.end)
            arc = move.arc
            if arc is None:
                lines += 1
                lengths.append(dist(move.start, move.end))
                continue
            lengths.append(arc.radius * radians(abs(arc.sweep)))
            x, y, z = arc.center
            for angle, dx, dy in ((0, 1, 0), (90, 0, 1), (180, -1, 0), (270, 0, -1)):
                delta = angle - arc.start_angle
                travel = (delta if arc.sweep > 0 else -delta) % 360
                if travel <= abs(arc.sweep):
                    include((x + dx * arc.radius, y + dy * arc.radius, z))
        try:
            length = fsum(lengths)
        except OverflowError as error:
            raise WorkbenchError("INVALID_TOOLPATH", "工序运动长度超过数值范围。") from error
        _require(isfinite(length), self.operation_id, "工序运动长度超过数值范围。")
        return {"min_mm": low, "max_mm": high, "length_mm": length, "line_count": lines}

    def as_dict(self):
        return {"operation_id": self.operation_id, "tool": self.tool.as_dict(), "frame": self.frame.as_dict(),
                "source": self.source.as_dict(), "steps": [step.as_dict() for step in self.steps]}


@dataclass(frozen=True, slots=True)
class Toolpath:
    operations: tuple[PathOperation, ...]

    def as_dict(self):
        return {"schema_version": VERSION, "scope": SCOPE, "units": "mm",
                "operations": [op.as_dict() for op in self.operations]}

    def to_json(self) -> str:
        return json.dumps(self.as_dict(), sort_keys=True, allow_nan=False, separators=(",", ":"))


def _require(ok, where, why):
    if not ok:
        raise WorkbenchError("INVALID_TOOLPATH", f"{where}：{why}")


def _fields(row, expected, where):
    _require(type(row) is dict and row.keys() == set(expected.split()), where, "字段缺失或包含未知字段。")


def _id(value, where):
    _require(type(value) is str and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}", value) is not None,
             where, "标识无效。")
    return value


def _num(value, where):
    try:
        return number(value)
    except (ValueError, TypeError, OverflowError) as error:
        raise WorkbenchError("INVALID_TOOLPATH", f"{where}：需要有限数值。") from error


def _point(value, dimensions, where):
    _require(type(value) in (list, tuple) and len(value) == dimensions, where, "坐标维数不符。")
    return tuple(_num(x, where) for x in value)


def _read_tool(row, where):
    try:
        tool = machining_setup.normalize_tool(row)
    except (ValueError, TypeError, OverflowError) as error:
        raise WorkbenchError("INVALID_TOOLPATH", f"{where}：{error}") from error
    return PathTool(tool["tool_id"], tool["kind"], tool["diameter_mm"],
                    tuple((key, tool[key]) for key in sorted(tool.keys() - {"tool_id", "kind", "diameter_mm"})))


def _read_source(source, where):
    _fields(source, "kind record_id entity_ids parameter_sources", where)
    kind = source["kind"]
    _require(kind in SOURCE_KINDS, where, "来源类型无效。")
    ids = source["entity_ids"]
    _require(type(ids) is list and len(ids) <= 4096, where, "来源对象数量无效。")
    entities = tuple(_id(e, where) for e in ids)
    _require(len(entities) == len(set(entities)), where, "来源对象重复。")
    fields = source["parameter_sources"]
    _require(type(fields) is dict and len(fields) <= 32, where, "参数来源格式无效。")
    allowed = machining_setup.PARAMETER_SOURCES + (
        (machining_setup.OFFLINE_TRIAL_SOURCE,) if kind == OFFLINE_RECIPE_SOURCE else ())
    for key, value in fields.items():
        _id(key, where)
        _require(type(value) is str and value in allowed, where, "未支持的参数来源。")
    if kind in _COMPUTED_SOURCES:
        _require(entities and {"stock", "tool", "frame"} <= fields.keys(), where,
                 "计算预览必须关联设计实体并记录毛坯、刀具和坐标来源。")
    return PathSource(kind, _id(source["record_id"], where), entities, tuple(sorted(fields.items())))


def _read_arc(row, start, end, where):
    center = _point(row["center_mm"], 3, where)
    radius, angle, sweep = (_num(row[key], where) for key in ("radius_mm", "start_angle_deg", "sweep_deg"))
    _require(radius > 0 and 0 <= angle < 360 and 0 < abs(sweep) <= 360, where, "圆弧半径、起角或扫角无效。")
    _require(start[2] == end[2] == center[2], where, "v1 圆弧限于同一 XY 平面。")
    _require((start == end) == (abs(sweep) == 360), where, "仅整周圆弧允许首尾重合。")
    _require(isfinite(2 * radius) and all(
        isfinite(value - radius) and isfinite(value + radius) and value - radius < value < value + radius
        for value in center[:2]), where,
             "工件坐标圆心处的半径无法表示。")
    tolerance = max(16 * ulp(radius), min(1e-8, radius * 1e-6))
    chord = 2 * radius * abs(sin(radians(sweep) / 2))
    _require(radius > 4 * tolerance and (abs(sweep) == 360 or chord > 4 * tolerance), where,
             "圆弧或弦在当前精度下不可区分。")
    for p, theta in ((start, angle), (end, angle + sweep)):
        rad = radians(theta % 360)
        rx, ry = radius * cos(rad), radius * sin(rad)
        delta = hypot((p[0] - center[0]) - rx, (p[1] - center[1]) - ry)
        _require(delta <= tolerance, where, "圆弧端点与圆心、起角或带方向的扫角不一致。")
    return XYArc(center, radius, angle, sweep)


def _read_motion(row, source, where, entity_set):
    typ = row.get("type") if type(row) is dict else None
    required = "type motion start_mm end_mm entity_id path_ref path_closed"
    _require(typ in ("line", "arc"), where, "未知动作几何类型。")
    _fields(row, required + (" center_mm radius_mm start_angle_deg sweep_deg" if typ == "arc" else ""), where)
    motion = row["motion"]
    _require(motion in MOTIONS, where, "未知运动语义。")
    _require(source.kind != OFFLINE_RECIPE_SOURCE or motion != "drill", where, "离线沿线配方不接收钻孔动作。")
    a, b = (_point(row[key], 3, where) for key in ("start_mm", "end_mm"))
    entity = row["entity_id"]
    if entity is not None:
        _require(_id(entity, where) in entity_set, where, "动作引用未声明的来源对象。")
    ref = row["path_ref"]
    if ref is not None:
        _require(type(ref) in (list, tuple) and len(ref) == 2
                 and all(type(i) is int and 0 <= i <= MAX_STEPS for i in ref), where, "层/路径索引无效。")
        ref = tuple(ref)
    closed = row["path_closed"]
    _require((closed is None if ref is None else type(closed) is bool), where,
             "声明路径索引时必须同时声明原路径开闭；无索引时不能猜测。")
    if source.kind in _COMPUTED_SOURCES:
        _require(entity is not None and ref is not None, where, "计算动作缺少路径来源。")
    if motion in ("approach", "retract", "drill"):
        downward = motion != "retract"
        _require(typ == "line" and a[:2] == b[:2] and (a[2] > b[2] if downward else a[2] < b[2]),
                 where, "进入、退刀或钻孔的垂直方向不符。")
    if typ == "line":
        _require(a != b and isfinite(dist(a, b)), where, "直线段位移为零或超出有限范围。")
    arc = _read_arc(row, a, b, where) if typ == "arc" else None
    return Motion(motion, a, b, entity, ref, closed, arc)


def _read_operation(row, where, budget):
    _fields(row, "operation_id tool frame source steps", where)
    op_id = _id(row["operation_id"], where)
    tool = _read_tool(row["tool"], f"{where}.tool")
    frame = row["frame"]
    _fields(frame, "frame_id origin_drawing_xy_mm xy_axes z_zero", f"{where}.frame")
    _require(frame["xy_axes"] == "drawing_xy_aligned" and frame["z_zero"] == "stock_top", where,
             "v1 工件坐标需显式声明同向 XY 和材料顶面 Z=0。")
    frame = WorkFrame(_id(frame["frame_id"], where), _point(frame["origin_drawing_xy_mm"], 2, where))
    source = _read_source(row["source"], f"{where}.source")
    if source.kind in _COMPUTED_SOURCES:
        _require(source.record_id == op_id, where, "保存工序来源与工序标识不同。")
    _require(type(row["steps"]) is list and 1 <= len(row["steps"]) <= budget, where, "动作列表为空或合计超限。")
    steps, cursor, last_ref = [], None, None
    moved = changed_tool = False
    entity_set = set(source.entity_ids)
    path_labels, cuts = {}, {}
    for index, item in enumerate(row["steps"]):
        loc = f"{where}.steps[{index}]"
        if type(item) is dict and item.get("type") == "event":
            kind = item.get("event")
            _require(kind in EVENTS, loc, "未知辅助事件。")
            _require(source.kind != OFFLINE_RECIPE_SOURCE, loc, "离线配方不接收辅助事件。")
            fields = "type event at_mm" + (" tool_id" if kind == "tool_change" else "")
            _fields(item, fields, loc)
            at = _point(item["at_mm"], 3, loc)
            if kind == "tool_change":
                _require(not moved and not changed_tool and item["tool_id"] == tool.tool_id, loc,
                         "换刀标签只能出现在首次运动前，且刀具须与该工序相同。")
                changed_tool = True
            _require(cursor is None or cursor == at, loc, "事件位置与动作末点不一致。")
            cursor = at
            steps.append(AuxiliaryEvent(kind, at, item.get("tool_id")))
        else:
            move = _read_motion(item, source, loc, entity_set)
            _require(cursor is None or cursor == move.start, loc, "动作未与上一位置接续；不会自动添加连接。")
            if move.path_ref is not None:
                _require(last_ref is None or last_ref <= move.path_ref, loc, "路径索引不能退回前一层或前一路径。")
                last_ref = move.path_ref
                label = (move.entity_id, move.path_closed)
                _require(path_labels.setdefault(last_ref, label) == label, loc, "同一路径的来源或开闭标记冲突。")
                if move.motion == "cut":
                    cuts[last_ref] = (cuts.get(last_ref, (move.start, None))[0], move.end)
            cursor, moved = move.end, True
            steps.append(move)
    for ref, (_, closed) in path_labels.items():
        if closed:
            _require(ref in cuts and cuts[ref][0] == cuts[ref][1], where,
                     f"第 {ref[0]} 层第 {ref[1]} 条闭合路径的切削首尾不闭合。")
    _require(moved, where, "工序必须至少有一段运动。")
    return PathOperation(op_id, tool, frame, source, tuple(steps))


def parse_toolpath(row) -> Toolpath:
    """Decode an object without I/O, coordinate repair, interpolation or inference."""
    _fields(row, "schema_version scope units operations", "toolpath")
    _require(type(row["schema_version"]) is int and row["schema_version"] == VERSION
             and row["scope"] == SCOPE and row["units"] == "mm", "toolpath", "版本、范围或单位不受支持。")
    rows = row["operations"]
    _require(type(rows) is list and 1 <= len(rows) <= MAX_OPERATIONS, "toolpath", "工序列表为空或超限。")
    operations, ids, tools, frames = [], set(), {}, {}
    budget = MAX_STEPS
    for i, value in enumerate(rows):
        where = f"operations[{i}]"
        op = _read_operation(value, where, budget)
        _require(op.operation_id not in ids, where, "工序 ID 重复。")
        _require(tools.setdefault(op.tool.tool_id, op.tool) == op.tool, where, "同一刀具 ID 的定义冲突。")
        _require(frames.setdefault(op.frame.frame_id, op.frame) == op.frame, where, "同一坐标系 ID 的定义冲突。")
        ids.add(op.operation_id)
        budget -= len(op.steps)
        operations.append(op)
    return Toolpath(tuple(operations))


def read_toolpath_json(text: str) -> Toolpath:
    """Strict in-memory interchange, not an ENG/NC reader and does not access files."""
    def unique(pairs):
        row = {}
        for key, value in pairs:
            if key in row:
                raise ValueError("JSON 字段重复。")
            row[key] = value
        return row

    try:
        _require(type(text) is str and len(text) <= MAX_JSON_BYTES and len(text.encode("utf-8")) <= MAX_JSON_BYTES,
                 "toolpath", "JSON 体积超限。")
        model = parse_toolpath(json.loads(text, object_pairs_hook=unique))
        # Normalizing integer coordinates to floats can increase the encoded size.
        _require(len(model.to_json().encode("utf-8")) <= MAX_JSON_BYTES,
                 "toolpath", "规范化后的 JSON 体积超限。")
        return model
    except (ValueError, UnicodeError, RecursionError) as error:
        raise WorkbenchError("INVALID_TOOLPATH", f"路径 JSON 无效：{error}") from error
