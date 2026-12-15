"""S23: inspect saved paths or diagnose temporary previews. No ENG writer or file I/O."""

from collections import Counter
from dataclasses import dataclass
from fractions import Fraction as F
from hashlib import sha256
import json
from math import isfinite
import re
from typing import Any

from . import cam, machining_setup, relief_finishing, relief_job, relief_playback, relief_process, toolpath_model
from .document import WorkbenchError

SCOPE = "offline_eng_write_preflight"
TRIAL_SCOPE = "offline_engraving_recipe_pair_eng_requirements"
VERSION = 1
MAX_OPERATIONS = toolpath_model.MAX_OPERATIONS
MAX_ACTIONS = toolpath_model.MAX_STEPS
MAX_SOURCE_BYTES = toolpath_model.MAX_JSON_BYTES
MAX_REPORT_BYTES = 2 * 1024 * 1024
MAX_PAGE = 100
MAX_REQUIREMENT_LOCATIONS = 8
type XYZ = tuple[float, float, float]

# These are unmet writer requirements, not predictions about format bytes.
# The independently supported S15 reader cannot grant any of them.
_BASE = (
    ("ENG_ENVELOPE_UNVERIFIED", "缺目标版本对应的文件封装、必需头字段及完整性规则，不能用只读识别字段当输出模板。"),
    ("ENG_TOOL_TABLE_UNVERIFIED", "缺已声明刀具与目标刀表编号、刀形字段及引用的写出约定。"),
    ("ENG_BLOCK_LAYOUT_UNVERIFIED", "缺合法的块开始、结束、数量、编码选择及边界字段的写出约定。"),
    ("ENG_COORDINATE_ENCODING_UNVERIFIED", "缺目标单位、工件转目标坐标、轴/Z 符号、绝对或相对偏移、精度和溢出规则。"),
    ("ENG_MOTION_SEMANTICS_UNVERIFIED", "缺离线切削、下刀、抬刀及空移与目标运动类别的明确对应。"),
    ("ENG_FEED_AND_SPEED_UNVERIFIED", "离线刀路未记录目标进给、主轴或其它生产参数的确证语义，不可补默认值。"),
    ("ENG_TARGET_COMPATIBILITY_UNVERIFIED", "缺目标软件或控制器兼容合同及独立回读证据，不能声称可装载或加工。"),
)
_CONDITIONAL = (
    ("ENG_SIGNED_XY_ARCS_UNVERIFIED", "本次含带方向真 XY 圆弧；须核本次使用的扫角范围、方向、弧端/圆心及精度，不能以弦代替。"),
    ("ENG_VARIABLE_Z_CUT_UNVERIFIED", "本次有 Z 随切段变化的连续切削；须验证目标编码和运动语义，不能平面化或拆成未经验证的跳步。"),
    ("ENG_VIRTUAL_CONNECTIONS_UNVERIFIED", "本次含虚拟安全平面横移；它不是已验证目标空移，不能据此补机床动作。"),
    ("ENG_DRILL_SEMANTICS_UNVERIFIED", "本次含独立钻孔动作；须确证钻孔/停留/抬刀的原始约定，不能把投影圆当切削弧。"),
    ("ENG_EXPLICIT_EVENTS_UNVERIFIED", "本次来源确有辅助事件；须确证具体目标事件，不能按刀索引或阶段名称推断。"),
    ("ENG_STOCK_BOTTOM_REVIEW_REQUIRED", "本次有名义动作深过已声明料底；缺更正的设置或明确的下方余量证据。"),
)
_CROSS_JOB = (
    ("ENG_JOB_TRANSITIONS_UNVERIFIED", "选了多道独立工序；工程排列顺序不等于机床动作，不存在隐式工序间连线、停顿或抬刀。"),
    ("ENG_MULTI_TOOL_MAPPING_UNVERIFIED", "存在多个刀具声明；没有目标换刀、刀号重用或刀表合并约定。"),
    ("ENG_MULTIPLE_WORK_FRAMES_UNVERIFIED", "存在不同工件坐标声明；没有统一机器坐标、偏置或切换约定。"),
)


@dataclass(frozen=True, slots=True)
class Location:
    operation_id: str
    operation_index: int | None
    action_index: int | None = None
    stage_id: str | None = None
    layer_index: int | None = None
    path_ref: tuple[int, int] | None = None
    entity_id: str | None = None
    start_mm: XYZ | None = None
    end_mm: XYZ | None = None

    def report(self):
        return {"operation_id": self.operation_id, "operation_index": self.operation_index,
                "action_index": self.action_index, "stage_id": self.stage_id, "layer_index": self.layer_index,
                "path_ref": list(self.path_ref) if self.path_ref is not None else None, "entity_id": self.entity_id,
                "start_mm": list(self.start_mm) if self.start_mm is not None else None,
                "end_mm": list(self.end_mm) if self.end_mm is not None else None}


class EngPreflightError(WorkbenchError):
    """A whole-selection rejection; no successful prefix can be read."""

    def __init__(self, code: str, reason: str, location: Location, *, pair_index=False):
        parts = [f"工序 {location.operation_id}"]
        if location.operation_index is not None:
            label = "配方复核索引" if pair_index else "工程索引"
            parts.append(f"{label} {location.operation_index}")
        if location.action_index is not None:
            parts.append(f"动作 {location.action_index}")
        if location.stage_id is not None:
            parts.append(f"阶段 {location.stage_id}")
        if location.layer_index is not None:
            parts.append(f"层 {location.layer_index}")
        if location.path_ref is not None:
            parts.append(f"路径 {location.path_ref[1]}")
        if location.start_mm is not None or location.end_mm is not None:
            parts.append(f"工件 XYZ (mm) {location.start_mm} → {location.end_mm}")
        super().__init__(code, " · ".join(parts) + f"：{reason}")
        self.location = location
        self.reason = reason


def valid_id(key):
    return type(key) is str and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}", key) is not None


def selection(operation_ids):
    if (type(operation_ids) is not list or not 1 <= len(operation_ids) <= MAX_OPERATIONS
            or any(not valid_id(key) for key in operation_ids) or len(set(operation_ids)) != len(operation_ids)):
        raise WorkbenchError("INVALID_ARGUMENT", f"请明确给出 1 至 {MAX_OPERATIONS} 个不重复的完整工序 ID。")
    return set(operation_ids)


def _json(data: Any) -> str:
    return json.dumps(data, ensure_ascii=False, allow_nan=False, separators=(",", ":"), sort_keys=True)


def _xyz(point):
    try:
        if type(point) not in (tuple, list) or len(point) != 3:
            return None
        if not all(type(value) in (int, float) and isfinite(value) for value in point):
            return None
    except OverflowError:
        return None
    return tuple(point)


@dataclass(frozen=True, slots=True)
class MotionEvidence:
    kind: str
    location: Location
    arc: bool = False
    variable_z_cut: bool = False

    @property
    def min_z_mm(self):
        # Checked separately against each operation's own declared stock.
        a, b = self.location.start_mm, self.location.end_mm
        return min(a[2], b[2])


@dataclass(frozen=True, slots=True)
class Operation:
    operation_id: str
    operation_index: int
    kind: str
    source_scope: str
    source_hash: str
    tool_json: str
    frame_json: str
    stock_json: str
    source_json: str
    safety_z_mm: float
    steps: tuple[toolpath_model.Motion | toolpath_model.AuxiliaryEvent | relief_process.ProcessStep, ...]
    grid_id: str | None = None
    boundary_id: str | None = None
    layers: int = 0

    @property
    def location(self):
        return Location(self.operation_id, self.operation_index)

    def line(self, index, item):
        if isinstance(item, relief_process.ProcessStep):
            return item.report(index, self.grid_id, self.boundary_id)
        return {"index": index, **item.as_dict()}

    def evidence(self, index, item):
        loc = self.location
        if isinstance(item, toolpath_model.Motion):
            ref = item.path_ref
            has_ref = type(ref) is tuple and len(ref) == 2 and all(type(i) is int and i >= 0 for i in ref)
            a, b = _xyz(item.start), _xyz(item.end)
            loc = Location(self.operation_id, self.operation_index, index, layer_index=ref[0] if has_ref else None,
                           path_ref=ref if has_ref else None, entity_id=item.entity_id,
                           start_mm=a, end_mm=b)
            if (not has_ref or item.entity_id is None or a is None or b is None or item.motion not in toolpath_model.MOTIONS):
                raise EngPreflightError("INVALID_ENG_PREFLIGHT_SOURCE", "二维来源动作缺少有效来源或有限 XYZ。", loc)
            safe = self.safety_z_mm
            if item.motion == "connect":
                valid = item.arc is None and a[2] == b[2] == safe and a[:2] != b[:2]
            elif item.motion in ("approach", "drill"):
                valid = item.arc is None and a[:2] == b[:2] and a[2] == safe and b[2] <= 0
            elif item.motion == "retract":
                valid = item.arc is None and a[:2] == b[:2] and a[2] <= 0 and b[2] == safe
            else:
                valid = max(a[2], b[2]) <= 0 and (item.arc is not None or a != b)
            if not valid:
                raise EngPreflightError("INVALID_ENG_PREFLIGHT_SOURCE", "来源动作不符合该工序的离线切削/进退/虚拟安全平面。", loc)
            if item.arc is not None:
                try:
                    toolpath_model._read_arc(item.arc.as_dict(), a, b, "S14")
                except (AttributeError, WorkbenchError) as error:
                    raise EngPreflightError("INVALID_ENG_PREFLIGHT_SOURCE", str(error), loc) from error
            return MotionEvidence(item.motion, loc, item.arc is not None, item.motion == "cut" and a[2] != b[2])
        if isinstance(item, relief_process.ProcessStep):
            a, b = _xyz(item.line.start_mm), _xyz(item.line.end_mm)
            loc = Location(self.operation_id, self.operation_index, index, item.stage.stage_id,
                           item.layer_index, start_mm=a, end_mm=b)
            if (a is None or b is None or item.line.motion not in ("approach", "cut", "retract", "connect")):
                raise EngPreflightError("INVALID_ENG_PREFLIGHT_SOURCE", "浮雕来源动作类型或 XYZ 无效。", loc)
            return MotionEvidence(item.line.motion, loc, variable_z_cut=item.line.motion == "cut" and a[2] != b[2])
        if isinstance(item, toolpath_model.AuxiliaryEvent):
            at = _xyz(item.at)
            loc = Location(self.operation_id, self.operation_index, index, start_mm=at, end_mm=at)
            if at is None or item.event not in toolpath_model.EVENTS:
                raise EngPreflightError("INVALID_ENG_PREFLIGHT_SOURCE", "辅助事件的动作或坐标无效。", loc)
            return MotionEvidence(item.event, loc)
        raise EngPreflightError("INVALID_ENG_PREFLIGHT_SOURCE", "来源动作类型无效。",
                                Location(loc.operation_id, loc.operation_index, index))


@dataclass(frozen=True, slots=True)
class TrialOperation(Operation):
    recipe_hash: str = ""
    region_hash: str | None = None


def _planar_layers(source):
    return {step.path_ref[0] for step in source.steps if isinstance(step, toolpath_model.Motion)
            and type(step.path_ref) is tuple and len(step.path_ref) == 2 and type(step.path_ref[0]) is int}


def planar(index, operation_id, source, context, setup, settings) -> Operation:
    loc = Location(operation_id, index)
    if (not isinstance(source, toolpath_model.PathOperation) or source.operation_id != operation_id
            or source.source.kind != "computed_offline_preview" or source.source.record_id != operation_id):
        raise EngPreflightError("INVALID_ENG_PREFLIGHT_SOURCE", "必须是指定已存工序独立计算的 S14 模型。", loc)
    try:
        setup = machining_setup.normalize(setup, settings)
        if source.tool.as_dict() != setup["tool"] or source.frame.as_dict() != setup["frame"]:
            raise ValueError("刀具或工件坐标不等于 S13 声明。")
        if context["scope"] != toolpath_model.SCOPE:
            raise ValueError("不是 S14 模型。")
        return Operation(operation_id, index, relief_job.PLANAR, toolpath_model.SCOPE, context["model_hash"],
                         _json(setup["tool"]), _json(setup["frame"]), _json(setup["stock"]),
                         _json(source.source.as_dict()), settings["safety_z_mm"], source.steps,
                         layers=len(_planar_layers(source)))
    except (AttributeError, KeyError, TypeError, OverflowError, ValueError) as error:
        raise EngPreflightError("INVALID_ENG_PREFLIGHT_SOURCE", str(error), loc) from error


def _trial_planar(index, source, report) -> TrialOperation:
    """Adapt only the typed result paired with the current S18/S17 preview report."""
    operation_id = report["operation_id"]
    loc = Location(operation_id, index)
    kind, scope = report["kind"], report["scope"]
    expected_scope = "offline_engraving_recipe_toolpath" if kind == "on_line" else "offline_engraving_region_toolpath"
    if (not isinstance(source, toolpath_model.PathOperation) or source.operation_id != operation_id
            or source.source.kind != toolpath_model.OFFLINE_RECIPE_SOURCE or source.source.record_id != operation_id
            or report["operation_index"] != index or report["model_scope"] != toolpath_model.SCOPE
            or scope != expected_scope):
        raise EngPreflightError("INVALID_ENG_PREFLIGHT_SOURCE", "必须是本次已绑定的 S14 临时配方预览。", loc)
    try:
        # The pair has already validated the explicit stock/recipe and normalized
        # the S13 frame. Do not re-tag it as an approved or saved setup.
        tool, frame, stock = report["tool"], report["frame"], report["stock"]
        if (source.tool.as_dict() != tool or source.frame.as_dict() != frame
                or tuple(report["entity_ids"]) != source.source.entity_ids
                or len(source.steps) != report["step_count"]):
            raise ValueError("动作数、原对象、刀具或工件坐标不等于本次配方预览。")
        thickness = stock["thickness_mm"]
        if type(thickness) not in (int, float) or not 0 < thickness < float("inf"):
            raise ValueError("缺有效的已声明毛坯厚度。")
        return TrialOperation(operation_id, index, kind, scope, report["model_hash"],
                              _json(tool), _json(frame), _json(stock), _json(source.source.as_dict()),
                              report["parameters"]["safety_z_mm"], source.steps,
                              layers=len(_planar_layers(source)), recipe_hash=report["recipe_hash"],
                              region_hash=report.get("region_hash"))
    except (AttributeError, KeyError, TypeError, OverflowError, ValueError) as error:
        raise EngPreflightError("INVALID_ENG_PREFLIGHT_SOURCE", str(error), loc) from error


def relief(index, operation_id, saved) -> Operation:
    loc = Location(operation_id, index)
    if not isinstance(saved, relief_job.SavedReliefSnapshot) or saved.operation_id != operation_id:
        raise EngPreflightError("INVALID_ENG_PREFLIGHT_SOURCE", "必须是指定已存浮雕工序的冻结 S20 模型。", loc)
    native = saved.preview.source
    try:
        params = relief_finishing.parameters(native.parameters)
        bounds = tuple(map(F, params["bounds_work_mm"]))
        radius = F(params["tool"]["diameter_mm"]) / 2
        thickness = params["stock_thickness_mm"]
        safe = params["safety_z_mm"]
        # Reuse continuous typed relief action checks, not S22 sample/playback.
        layers = relief_playback._validate(saved, bounds, radius, -F(thickness), F(safe))
        stock = {"bounds_work_mm": params["bounds_work_mm"], "thickness_mm": thickness}
        provenance = {"grid_id": native.grid_id, "boundary_id": native.boundary_id,
                      "stages": [phase.report() for phase in saved.preview.stages]}
        return Operation(operation_id, index, relief_job.KIND, relief_job.SAVED_SCOPE, saved.plan_hash,
                         _json(params["tool"]), _json(params["frame"]), _json(stock), _json(provenance),
                         safe, saved.steps, native.grid_id, native.boundary_id, len(layers))
    except relief_playback.PlaybackError as error:
        where = error.location
        raise EngPreflightError("INVALID_ENG_PREFLIGHT_SOURCE", error.reason, Location(
            operation_id, index, where.action_index, where.stage_id, where.layer_index,
            start_mm=where.start_mm, end_mm=where.end_mm)) from error
    except (AttributeError, KeyError, TypeError, OverflowError, ValueError) as error:
        raise EngPreflightError("INVALID_ENG_PREFLIGHT_SOURCE", str(error), loc) from error


@dataclass(frozen=True, slots=True)
class Snapshot:
    document_id: str
    revision: int
    preflight_hash: str
    operations: tuple[Operation, ...]
    summaries_json: str
    requirements_json: str
    action_count: int

    def identity(self):
        return {"scope": SCOPE, "schema_version": VERSION, "units": "mm", "document_id": self.document_id,
                "revision": self.revision, "preflight_hash": self.preflight_hash, "status": "blocked",
                "can_write_eng": False, "writes_files": False, "physical_verified": False}

    def summary(self):
        return self.identity() | {"operations": json.loads(self.summaries_json),
                                  "operation_count": len(self.operations), "action_count": self.action_count,
                                  "requirements": json.loads(self.requirements_json),
                                  "operation_relation": "ordered_independent_work_frames_no_implicit_motion"}

    def page(self, operation_id, offset, limit):
        for operation in self.operations:
            if operation.operation_id == operation_id:
                break
        else:
            raise EngPreflightError("UNKNOWN_OPERATION", "该工序不在本次明确选区内。", Location(operation_id, None))
        if offset > len(operation.steps):
            raise WorkbenchError("INVALID_ARGUMENT", "分页偏移超过本工序原有动作总数。")
        end = offset + limit
        return self.identity() | {
            "operation_id": operation_id, "operation_index": operation.operation_index, "kind": operation.kind,
            "source_scope": operation.source_scope, "source_hash": operation.source_hash,
            "offset": offset, "next_offset": end if end < len(operation.steps) else None,
            "step_count": len(operation.steps),
            "steps": [operation.line(i, row) for i, row in enumerate(operation.steps[offset:end], offset)],
        }


@dataclass(slots=True)
class _Examples:
    count: int
    locations: list[Location]

    def add(self, location):
        self.count += 1
        if len(self.locations) < MAX_REQUIREMENT_LOCATIONS:
            self.locations.append(location)


def _reported_requirements(examples, rules):
    rows = []
    for code, reason in rules:
        example = examples[code]
        if example.count:
            rows.append({"code": code, "reason": reason, "affected_count": example.count,
                         "locations": [loc.report() for loc in example.locations]})
    return rows


def _evaluate(operations, *, temporary=False):
    ordered, reports = [], []
    examples = {code: _Examples(0, []) for code, _ in (*_CONDITIONAL, *_CROSS_JOB)}
    tools, frames = {}, {}
    actions = source_bytes = 0
    for op in operations:
        if isinstance(op, TrialOperation) != temporary:
            raise EngPreflightError("INVALID_ENG_PREFLIGHT_SOURCE", "该来源不能用于此类检查。", op.location)
        actions += len(op.steps)
        if len(op.steps) == 0:
            label = "临时预览" if temporary else "保存工序"
            raise EngPreflightError("INVALID_ENG_PREFLIGHT_SOURCE", label + "没有任何真实动作。", op.location)
        if actions > MAX_ACTIONS:
            raise EngPreflightError("ENG_PREFLIGHT_LIMIT", f"已选工序合计最多 {MAX_ACTIONS:,} 动作。", op.location)
        if (type(op.source_hash) is not str or re.fullmatch(r"[0-9a-f]{64}", op.source_hash) is None
                or type(op.safety_z_mm) not in (int, float) or not 0 < op.safety_z_mm < float("inf")):
            raise EngPreflightError("INVALID_ENG_PREFLIGHT_SOURCE", "来源摘要或该工序的虚拟安全平面不合法。", op.location)
        ordered.append(op)
        counts, arcs, variable_z = Counter(), 0, 0
        stock = json.loads(op.stock_json)
        previous = None
        digest = sha256()
        local = {code: _Examples(0, []) for code, _ in _CONDITIONAL} if temporary else None

        def flag(code, where):
            examples[code].add(where)
            if local is not None:
                local[code].add(where)

        for index, item in enumerate(op.steps):
            evidence = op.evidence(index, item)
            where = evidence.location
            a, b = where.start_mm, where.end_mm
            if previous is not None and a != previous:
                raise EngPreflightError("INVALID_ENG_PREFLIGHT_SOURCE", "工序来源动作不接续，不能补隐式连接。", where)
            previous = b
            counts[evidence.kind] += 1
            if evidence.arc:
                arcs += 1
                flag("ENG_SIGNED_XY_ARCS_UNVERIFIED", where)
            if evidence.variable_z_cut:
                variable_z += 1
                flag("ENG_VARIABLE_Z_CUT_UNVERIFIED", where)
            code = {"connect": "ENG_VIRTUAL_CONNECTIONS_UNVERIFIED", "drill": "ENG_DRILL_SEMANTICS_UNVERIFIED",
                    "pause": "ENG_EXPLICIT_EVENTS_UNVERIFIED", "tool_change": "ENG_EXPLICIT_EVENTS_UNVERIFIED"}.get(evidence.kind)
            if code:
                flag(code, where)
            if evidence.kind in ("approach", "cut", "drill") and evidence.min_z_mm < -stock["thickness_mm"]:
                flag("ENG_STOCK_BOTTOM_REVIEW_REQUIRED", where)
            try:
                encoded = _json(op.line(index, item)).encode("utf-8") + b"\n"
            except (AttributeError, TypeError, ValueError, UnicodeError) as error:
                raise EngPreflightError("INVALID_ENG_PREFLIGHT_SOURCE", "来源动作不可表示。", where) from error
            source_bytes += len(encoded)
            if source_bytes > MAX_SOURCE_BYTES:
                raise EngPreflightError("ENG_PREFLIGHT_LIMIT", "有界中立动作总量超过 16 MiB。", where)
            digest.update(encoded)
        if not (counts["cut"] or counts["drill"]):
            raise EngPreflightError("INVALID_ENG_PREFLIGHT_SOURCE", "来源工序没有切削或钻孔动作。", op.location)
        reports.append({"operation_id": op.operation_id, "operation_index": op.operation_index, "kind": op.kind,
                        "source_scope": op.source_scope, "source_hash": op.source_hash, "source": json.loads(op.source_json),
                        "tool": json.loads(op.tool_json), "frame": json.loads(op.frame_json), "stock": stock,
                        "safety_z_mm": op.safety_z_mm, "layer_count": op.layers, "step_count": len(op.steps),
                        "arc_count": arcs, "variable_z_cut_count": variable_z, "action_counts": dict(counts),
                        "source_action_hash": digest.hexdigest()})
        if temporary:
            reports[-1].update(
                design_preview_available=True, eligible_eng_source=False,
                source_blocker={"code": "ENG_TEMPORARY_PREVIEW_NOT_ELIGIBLE",
                                "reason": "临时离线配方不是已存工序，不是写出来源；复核不会保存或放行。"},
                recipe_hash=op.recipe_hash, region_hash=op.region_hash,
                common_unverified_codes=[code for code, _ in _BASE],
                action_requirements=_reported_requirements(local, _CONDITIONAL),
            )
        tools.setdefault(op.tool_json, op.location)
        frames.setdefault(op.frame_json, op.location)

    if len(ordered) > 1:
        for op in ordered:
            examples["ENG_JOB_TRANSITIONS_UNVERIFIED"].add(op.location)
    for code, distinct in (("ENG_MULTI_TOOL_MAPPING_UNVERIFIED", tools), ("ENG_MULTIPLE_WORK_FRAMES_UNVERIFIED", frames)):
        if len(distinct) > 1:
            for loc in distinct.values():
                examples[code].add(loc)
    requirements = [{"code": code, "reason": why, "affected_count": None, "locations": []} for code, why in _BASE]
    cross = _CROSS_JOB
    if temporary:
        code, _ = cross[0]
        cross = ((code, "两道是独立离线预览；复核顺序不是机床动作，不存在隐式工序间连线、停顿或抬刀。"), *cross[1:])
    requirements.extend(_reported_requirements(examples, (*_CONDITIONAL, *cross)))
    return tuple(ordered), reports, requirements, actions


def build(document_id, revision, operations) -> Snapshot:
    ordered, reports, requirements, actions = _evaluate(operations)
    summaries_json, requirements_json = _json(reports), _json(requirements)
    if len(summaries_json.encode("utf-8")) + len(requirements_json.encode("utf-8")) > MAX_REPORT_BYTES:
        raise WorkbenchError("ENG_PREFLIGHT_LIMIT", "ENG 预检摘要超出总量，请分批选择工序。")
    digest = cam.canonical_digest({"scope": SCOPE, "schema": VERSION, "document_id": document_id,
                                   "revision": revision, "operations": reports, "requirements": requirements})
    return Snapshot(document_id, revision, digest, ordered, summaries_json, requirements_json, actions)


def describe_trial_pair(document_id, revision, batch_hash, paths, reports) -> dict:
    """Report only proof gaps; there is deliberately no saved snapshot or step page."""
    if len(paths) != 2 or len(reports) != 2:
        raise WorkbenchError("INVALID_ENG_PREFLIGHT_SOURCE", "只能复核从当前成对配方获得的两份完整预览。")
    try:
        sources = (_trial_planar(index, typed, report)
                   for index, (typed, report) in enumerate(zip(paths, reports, strict=True)))
        _, operations, requirements, count = _evaluate(sources, temporary=True)
    except EngPreflightError as error:
        raise EngPreflightError(error.code, error.reason, error.location, pair_index=True) from error
    for row, source_report in zip(operations, reports, strict=True):
        row["observational_machine_parameters"] = source_report["machine_parameters"]
    result = {
        "scope": TRIAL_SCOPE, "schema_version": 1, "units": "mm", "document_id": document_id,
        "revision": revision, "batch_hash": batch_hash, "status": "blocked",
        "can_write_eng": False, "writes_files": False, "physical_verified": False, "machine_ready": False,
        "operation_count": len(operations), "action_count": count, "operations": operations,
        "requirements": requirements, "operation_relation": "declared_pair_order_independent_no_implicit_motion",
        "inter_operation_motions_generated": False,
    }
    result["diagnostic_hash"] = cam.canonical_digest(result)
    if len(_json(result).encode("utf-8")) > MAX_REPORT_BYTES:
        raise WorkbenchError("ENG_PREFLIGHT_LIMIT", "临时配方的缺项诊断超出摘要上限。")
    return result
