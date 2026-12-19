"""S23: inspect saved paths or diagnose temporary previews. No ENG writer or file I/O."""

from collections import Counter
from dataclasses import dataclass
from fractions import Fraction as F
from hashlib import sha256
import json
from math import isfinite
import re
from typing import Any

from . import cam, engraving_recipe, machining_setup, ordered_job_review, pocket_split_convex
from . import relief_finishing, relief_job, relief_playback, relief_process, relief_rough_ball, relief_rough_ball_playback
from . import split_convex_recipe_pair_plan, split_convex_recipe_pair_probe, toolpath_model
from .document import WorkbenchError

SCOPE = "offline_eng_write_preflight"
TRIAL_SCOPE = "offline_engraving_recipe_pair_eng_requirements"
ORDERED_REVIEW_SCOPE = "offline_ordered_job_eng_requirements"
SPLIT_CONVEX_REVIEW_SCOPE = "offline_project_split_convex_recipe_pair_eng_requirements"
ROUGH_BALL_REVIEW_SCOPE = "offline_saved_relief_flat_rough_ball_finish_eng_requirements"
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

    def __init__(self, code: str, reason: str, location: Location, *, pair_index=False, ordered_index=False, phase=None):
        parts = [f"工序 {location.operation_id}"]
        if phase is not None:
            parts.append(f"独立相 {phase}")
        elif location.operation_index is not None:
            label = "整组复核索引" if ordered_index else "配方复核索引" if pair_index else "工程索引"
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


@dataclass(frozen=True, slots=True)
class OrderedReviewOperation(Operation):
    """Only an evidence view of a neutral ordered review, never a saved preflight operation."""


@dataclass(frozen=True, slots=True)
class SplitConvexReviewOperation(Operation):
    """Evidence of one current v19 recalculation; not an S14 job or a saved CAM source."""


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


def _evaluate(operations, *, source_type=Operation):
    temporary = source_type is TrialOperation
    ordered, reports = [], []
    examples = {code: _Examples(0, []) for code, _ in (*_CONDITIONAL, *_CROSS_JOB)}
    tools, frames = {}, {}
    actions = source_bytes = 0
    for op in operations:
        if type(op) is not source_type:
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
        local = {code: _Examples(0, []) for code, _ in _CONDITIONAL} if source_type is not Operation else None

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
            )
        if local is not None:
            reports[-1].update(common_unverified_codes=[code for code, _ in _BASE],
                               action_requirements=_reported_requirements(local, _CONDITIONAL))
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
        _, operations, requirements, count = _evaluate(sources, source_type=TrialOperation)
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


_SETUP_TRANSITION = ("ENG_MECHANICAL_SETUP_UNVERIFIED",
                     "没有实际装夹、工件停放、机械净空或跨道转接证据。同名义声明也不能证明可以执行转接。")
_STOCK_TRANSITION = ("ENG_STOCK_TRANSITION_UNVERIFIED",
                     "两道毛坯声明不同；没有核定该如何换料、重新定位或确认原装夹。")
_ORDERED_TRANSITION = ("ENG_JOB_TRANSITIONS_UNVERIFIED",
                       "明确复核顺序不等于机器运行顺序；没有已证跨道连线、抬刀、停顿或切换动作。")
_ORDERED_CONDITIONS = dict((*_BASE, *_CROSS_JOB[1:], _ORDERED_TRANSITION, _SETUP_TRANSITION, _STOCK_TRANSITION))


def _ordered_planar(index, path, row):
    """Bind this diagnostic lane to the actual frozen neutral lane, without promoting it."""
    loc = Location(path.operation_id, index)
    if row["source_kind"] == ordered_job_review.PLANAR:
        source_kind, scope = "computed_offline_preview", toolpath_model.SCOPE
    elif row["source_kind"] == ordered_job_review.PAIR:
        source_kind = toolpath_model.OFFLINE_RECIPE_SOURCE
        scope = ("offline_engraving_recipe_toolpath" if row["mode"] == "on_line"
                 else "offline_engraving_region_toolpath")
    else:
        raise EngPreflightError("INVALID_ENG_PREFLIGHT_SOURCE", "不是当前整组的独立二维来源。", loc)
    try:
        wire = toolpath_model.Toolpath((path,)).as_dict()
        steps = wire["operations"][0]["steps"]
        tool, frame, stock = row["tool"], row["frame"], row["stock"]
        if (path.source.kind != source_kind or path.source.record_id != path.operation_id
                or row["operation_index"] != index or row["operation_id"] != path.operation_id
                or row["source_scope"] != scope or row["source"] != path.source.as_dict()
                or tool != path.tool.as_dict() or frame != path.frame.as_dict()
                or row["step_count"] != len(path.steps) or any(not isinstance(step, toolpath_model.Motion) for step in path.steps)
                or row["source_model_sha256"] != cam.canonical_digest(wire)
                or row["action_sha256"] != cam.canonical_digest(steps)):
            raise ValueError("原工序身份、刀具、工件坐标、整道模型或动作摘要不匹配。")
        if (type(stock["thickness_mm"]) not in (int, float) or not 0 < stock["thickness_mm"] < float("inf")):
            raise ValueError("缺有效且可核的原毛坯厚度。")
        return OrderedReviewOperation(path.operation_id, index, row["mode"], scope, row["source_model_hash"],
                                      _json(tool), _json(frame), _json(stock), _json(path.source.as_dict()),
                                      row["safety_z_mm"], path.steps, layers=len(_planar_layers(path)))
    except (AttributeError, KeyError, TypeError, OverflowError, ValueError) as error:
        raise EngPreflightError("INVALID_ENG_PREFLIGHT_SOURCE", str(error), loc) from error


def _ordered_location(op, index):
    step = op.steps[index]
    return op.evidence(index, step).location.report() | {
        "motion": step.motion, "units": "mm", "frame_id": json.loads(op.frame_json)["frame_id"],
    }


def _ordered_motion_facts(op, repeated):
    arc_counts = {"clockwise": 0, "counterclockwise": 0}
    first = last = minimum = None
    for index, step in enumerate(op.steps):
        if step.arc is not None:
            arc_counts["clockwise" if step.arc.sweep < 0 else "counterclockwise"] += 1
        if step.motion in ("cut", "drill"):
            first = index if first is None else first
            last = index
            z = min(step.start[2], step.end[2])
            minimum = z if minimum is None else min(minimum, z)
    first_cut = _ordered_location(op, first)
    last_cut = _ordered_location(op, last)
    return {
        "units": "mm", "arc_direction_counts": arc_counts,
        "first_cut_or_drill": first_cut, "last_cut_or_drill": last_cut,
        "first_cut_or_drill_z_mm": min(op.steps[first].start[2], op.steps[first].end[2]),
        "last_cut_or_drill_z_mm": min(op.steps[last].start[2], op.steps[last].end[2]),
        "minimum_cut_or_drill_z_mm": minimum, "virtual_connection_count": repeated.get("connect", 0),
    }


def _ordered_examples(rows, operations):
    """Attach exact arc details to S23's bounded real examples, not synthesized actions."""
    for row in rows:
        if row["code"] not in ("ENG_SIGNED_XY_ARCS_UNVERIFIED", "ENG_VIRTUAL_CONNECTIONS_UNVERIFIED"):
            continue
        for loc in row["locations"]:
            op = operations[loc["operation_index"]]
            step = op.steps[loc["action_index"]]
            loc["units"] = "mm"
            loc["frame_id"] = json.loads(op.frame_json)["frame_id"]
            if row["code"] == "ENG_SIGNED_XY_ARCS_UNVERIFIED":
                loc["arc"] = step.arc.as_dict()
                loc["direction"] = "clockwise" if step.arc.sweep < 0 else "counterclockwise"
            else:
                loc["motion"] = step.motion
                loc["virtual_safety_plane_z_mm"] = op.safety_z_mm


def _transition_details(index, before, after, same):
    codes = ["ENG_JOB_TRANSITIONS_UNVERIFIED", "ENG_MECHANICAL_SETUP_UNVERIFIED",
             "ENG_COORDINATE_ENCODING_UNVERIFIED", "ENG_MOTION_SEMANTICS_UNVERIFIED",
             "ENG_FEED_AND_SPEED_UNVERIFIED"]
    for field, code in (("stock", "ENG_STOCK_TRANSITION_UNVERIFIED"),
                        ("tool", "ENG_MULTI_TOOL_MAPPING_UNVERIFIED"),
                        ("frame", "ENG_MULTIPLE_WORK_FRAMES_UNVERIFIED")):
        if not same[field]:
            codes.append(code)
    return {
        "transition_index": index, "outgoing_last_original_action": _ordered_location(before, len(before.steps)-1),
        "incoming_first_original_action": _ordered_location(after, 0),
        "inter_operation_motion_present": False, "same_mechanical_setup_verified": False,
        "requirements": [{"code": code, "reason": _ORDERED_CONDITIONS[code]} for code in codes],
    }


def _ordered_transitions(neutral, operations):
    transitions = []
    for index, (before, after) in enumerate(zip(operations, operations[1:])):
        old, new = neutral["operations"][index:index+2]
        source = neutral["transitions"][index]
        same = {field: old[field] == new[field] for field in ("stock", "tool", "frame")}
        cross = old["source_index"] != new["source_index"]
        expected = {"from_operation_index": index, "from_operation_id": before.operation_id,
                    "to_operation_index": index+1, "to_operation_id": after.operation_id,
                    "same_declared_context": same, "cross_source": cross, "status": "unresolved"}
        if any(source.get(key) != value for key, value in expected.items()):
            raise EngPreflightError("INVALID_ENG_PREFLIGHT_SOURCE", "原相邻来源顺序或转接证据不匹配。", before.location)
        transitions.append(expected | _transition_details(index, before, after, same))
    return transitions


def describe_ordered_job(document_id, revision, review_hash, snapshot) -> dict:
    """Evidence only, bound to the complete current S14 review; never a writable Snapshot."""
    if not isinstance(snapshot, ordered_job_review.Snapshot) or snapshot.review_hash != review_hash:
        raise WorkbenchError("PREVIEW_MISMATCH", "须先确认当前三道顺序复核摘要，不能诊断旧资料。")
    try:
        neutral = snapshot.summary()
        expected = {"scope": ordered_job_review.SCOPE, "schema_version": ordered_job_review.VERSION, "units": "mm",
                    "document_id": document_id, "revision": revision, "review_hash": review_hash,
                    "inter_operation_motions_generated": False, "machine_ready": False, "executable_model": False,
                    "supports_export": False, "writes_files": False, "operation_count": 3}
        if (any(neutral.get(key) != value for key, value in expected.items())
                or cam.canonical_digest({k: v for k, v in neutral.items() if k != "review_hash"}) != review_hash
                or len(snapshot.operations) != 3 or len(neutral["operations"]) != 3 or len(neutral["transitions"]) != 2):
            raise WorkbenchError("INVALID_ENG_PREFLIGHT_SOURCE", "原三道顺序复核的完整身份或来源范围不匹配。")
        offered = (_ordered_planar(i, path, row)
                   for i, (path, row) in enumerate(zip(snapshot.operations, neutral["operations"], strict=True)))
        operations, reports, requirements, count = _evaluate(offered, source_type=OrderedReviewOperation)
        transitions = _ordered_transitions(neutral, operations)
        if count != neutral["step_count"]:
            raise WorkbenchError("INVALID_ENG_PREFLIGHT_SOURCE", "整组原动作计数不匹配。")
        _ordered_examples(requirements, operations)
        for row in requirements:
            if row["code"] == "ENG_JOB_TRANSITIONS_UNVERIFIED":
                row.update(reason=_ORDERED_TRANSITION[1], affected_count=len(transitions),
                           locations=[transition["outgoing_last_original_action"] for transition in transitions])
        for op, report, row in zip(operations, reports, neutral["operations"], strict=True):
            pair_lane = row["source_kind"] == ordered_job_review.PAIR
            report.update(
                source_index=row["source_index"], source_operation_index=row["source_operation_index"],
                source_kind=row["source_kind"], source_record_id=row["source_record_id"],
                declared_units="mm", neutral_action_sha256=row["action_sha256"],
                source_model_sha256=row["source_model_sha256"], design_preview_available=True, eligible_eng_source=False,
                declared_geometry_parameters=row["parameters"], warning_codes=row["warning_codes"],
                source_blocker={"code": "ENG_ORDERED_REVIEWED_PAIR_NOT_ELIGIBLE" if pair_lane
                                else "ENG_ORDERED_REVIEW_NOT_ELIGIBLE",
                                "reason": ("已核方案中的重算是独立配方复核，不是可写出的已存加工工序。" if pair_lane else
                                           "此处只把原已存二维作为顺序复核证据，不改变单独工序的既有检查范围。")},
                observed_motion=_ordered_motion_facts(op, report["action_counts"]),
            )
            _ordered_examples(report["action_requirements"], operations)
    except EngPreflightError as error:
        raise EngPreflightError(error.code, error.reason, error.location, ordered_index=True) from error
    except (AttributeError, KeyError, OverflowError, TypeError, ValueError) as error:
        raise WorkbenchError("INVALID_ENG_PREFLIGHT_SOURCE", "未能完整核对三道原动作及其转接证据。") from error
    result = {
        "scope": ORDERED_REVIEW_SCOPE, "schema_version": VERSION, "units": "mm", "document_id": document_id,
        "revision": revision, "review_scope": ordered_job_review.SCOPE, "review_hash": review_hash,
        "source_order": neutral["source_order"], "sources": neutral["sources"], "status": "blocked", "operations": reports,
        "operation_count": len(operations), "action_count": count, "requirements": requirements, "transitions": transitions,
        "can_write_eng": False, "supports_export": False, "writes_files": False, "physical_verified": False,
        "machine_ready": False, "executable_model": False, "inter_operation_motions_generated": False,
    }
    result["diagnostic_hash"] = cam.canonical_digest(result)
    if len(_json(result).encode("utf-8")) > MAX_REPORT_BYTES:
        raise WorkbenchError("ENG_PREFLIGHT_LIMIT", "整组缺项诊断超出摘要上限。")
    return result


def _split_convex_planar(index, path, lane):
    location = Location(path.operation_id, index)
    try:
        kind, scope = lane["kind"], lane["scope"]
        expected_scope = ("offline_engraving_recipe_toolpath" if kind == "on_line" else pocket_split_convex.SCOPE)
        tool, frame, stock = (lane[key] for key in ("tool", "frame", "stock"))
        if (type(path) is not toolpath_model.PathOperation or path.source.kind != toolpath_model.OFFLINE_RECIPE_SOURCE
                or path.source.record_id != path.operation_id or lane["operation_id"] != path.operation_id
                or lane["operation_index"] != index or lane["step_count"] != len(path.steps)
                or scope != expected_scope or lane["source"] != path.source.as_dict()
                or tool != path.tool.as_dict() or frame != path.frame.as_dict()
                or lane["machine_parameters"] != {"feed_mm_min": None, "spindle_rpm": None}
                or type(stock["thickness_mm"]) not in (int, float) or not 0 < stock["thickness_mm"] < float("inf")
                or any(type(item) is not toolpath_model.Motion for item in path.steps)):
            raise ValueError("原工序身份、刀具、坐标、毛坯或完整动作不符。")
        return SplitConvexReviewOperation(path.operation_id, index, kind, scope, lane["model_hash"],
                                          _json(tool), _json(frame), _json(stock), _json(lane["source"]),
                                          lane["parameters"]["safety_z_mm"], path.steps, layers=len(_planar_layers(path)))
    except (AttributeError, KeyError, TypeError, OverflowError, ValueError) as error:
        raise EngPreflightError("INVALID_ENG_PREFLIGHT_SOURCE", str(error), location) from error


def _split_convex_s24_geometry(op, lane, report):
    cuts = [item for item in op.steps if item.motion == "cut"]
    lines = sum(item.arc is None for item in cuts)
    half = sum(item.arc is not None and abs(item.arc.sweep) == 180.0 for item in cuts)
    facts = _ordered_motion_facts(op, report["action_counts"])
    if op.kind == engraving_recipe.SPLIT_CONVEX_PAIR_KIND:
        for key in ("first_cut_or_drill", "last_cut_or_drill"):
            original = facts[key]
            original["scan_witness"] = split_convex_recipe_pair_probe.scan_witness(lane, original["path_ref"])
    return facts, {
        "line_cut_positions": lines, "true_xy_half_turn_cuts": half, "other_true_xy_arc_cuts": len(cuts)-lines-half,
        "non_cut_actions_not_comparable": len(op.steps)-len(cuts),
    }


def describe_split_convex_recipe_pair(document_id, revision, review_hash, frozen, checked) -> dict:
    """Range-labelled evidence and unmet requirements, without granting writer eligibility."""
    try:
        (paths, batch), current, _ = frozen
        expected = {"scope": split_convex_recipe_pair_plan.REVIEW_SCOPE, "schema_version": 1, "units": "mm",
                    "document_id": document_id, "revision": revision, "review_hash": review_hash, "status": "recalculated",
                    "inter_operation_motions_generated": False, "machine_ready": False, "active_cam_operation": False,
                    "supports_export": False, "writes_files": False}
        lanes = current["operations"]
        if (any(current.get(key) != value for key, value in expected.items())
                or checked != current | {"page": checked["page"]}
                or current["current_batch_hash"] != batch["batch_hash"] or lanes != batch["operations"]
                or len(paths) != 2 or len(lanes) != 2 or len({path.operation_id for path in paths}) != 2
                or {lane["kind"] for lane in lanes} != {"on_line", engraving_recipe.SPLIT_CONVEX_PAIR_KIND}):
            raise WorkbenchError("INVALID_ENG_PREFLIGHT_SOURCE", "必须保留当前斜凸双道两道独立的完整复算身份。")
        offered = (_split_convex_planar(i, path, lane) for i, (path, lane) in enumerate(zip(paths, lanes, strict=True)))
        operations, reports, requirements, count = _evaluate(offered, source_type=SplitConvexReviewOperation)
        if count != current["step_count"]:
            raise WorkbenchError("INVALID_ENG_PREFLIGHT_SOURCE", "斜凸双道原动作计数不一致。")
        before, after = operations
        same = {key: lanes[0][key] == lanes[1][key] for key in ("stock", "tool", "frame")}
        if same != current["same_declared_context"]:
            raise WorkbenchError("INVALID_ENG_PREFLIGHT_SOURCE", "两道工件系、刀具或毛坯的原声明不一致。")
        transition = {
            "from_operation_index": 0, "from_operation_id": before.operation_id,
            "to_operation_index": 1, "to_operation_id": after.operation_id,
            "same_declared_context": same, "status": "unresolved",
        } | _transition_details(0, before, after, same)
        _ordered_examples(requirements, operations)
        for row in requirements:
            if row["code"] == "ENG_JOB_TRANSITIONS_UNVERIFIED":
                row.update(reason=_ORDERED_TRANSITION[1], affected_count=1,
                           locations=[transition["outgoing_last_original_action"]])
        for op, report, lane in zip(operations, reports, lanes, strict=True):
            facts, s24 = _split_convex_s24_geometry(op, lane, report)
            report.update(
                declared_geometry_parameters=lane["parameters"], observational_machine_parameters=lane["machine_parameters"],
                source_model_sha256=lane["s14_model_hash"], design_preview_available=True, eligible_eng_source=False,
                source_blocker={"code": "ENG_PROJECT_SPLIT_CONVEX_REVIEW_NOT_ELIGIBLE",
                                "reason": "已核斜凸双道记录只用于离线复算，不是可写的已存加工工序。"},
                observed_motion=facts, s24_plan_geometry=s24,
            )
            if op.kind == engraving_recipe.SPLIT_CONVEX_PAIR_KIND:
                report.update(source_edges=lane["source_edges"], outer_geometry_hash=lane["outer_geometry_hash"],
                              scan_witness_hash=lane["split_convex_pair_witness_hash"])
            _ordered_examples(report["action_requirements"], operations)
    except EngPreflightError as error:
        raise EngPreflightError(error.code, error.reason, error.location, pair_index=True) from error
    except (AttributeError, IndexError, KeyError, OverflowError, TypeError, ValueError) as error:
        raise WorkbenchError("INVALID_ENG_PREFLIGHT_SOURCE", "未能完整核对斜凸双道原动作或来源。") from error
    result = {
        "scope": SPLIT_CONVEX_REVIEW_SCOPE, "schema_version": VERSION, "units": "mm", "document_id": document_id,
        "revision": revision, "review_scope": current["scope"], "review_hash": review_hash, "status": "blocked",
        "source": {key: current[key] for key in ("plan_id", "name", "record_hash", "current_batch_hash", "replay_evidence_hash")},
        "operations": reports, "operation_count": len(operations), "action_count": count,
        "requirements": requirements, "transitions": [transition],
        "reference_comparison": {
            "tool": "compare_eng_reference_to_split_convex_recipe_pair", "status": "not_performed",
            "evidence_scope": "explicit_cut_position_and_supported_true_xy_arc_only",
            "can_verify_target_format": False, "can_verify_motion_classification": False,
        },
        "can_write_eng": False, "supports_export": False, "writes_files": False, "physical_verified": False,
        "machine_ready": False, "active_cam_operation": False, "executable_model": False,
        "inter_operation_motions_generated": False, "target_event_semantics_verified": False,
    }
    result["diagnostic_hash"] = cam.canonical_digest(result)
    if len(_json(result).encode("utf-8")) > MAX_REPORT_BYTES:
        raise WorkbenchError("ENG_PREFLIGHT_LIMIT", "斜凸双道缺项诊断超出摘要上限。")
    return result


@dataclass(frozen=True, slots=True)
class _RoughBallPhaseOperation(Operation):
    """Private evidence adapter only; cannot populate a general S23 Snapshot."""

    operand: relief_rough_ball.RoughPhase | relief_rough_ball.FinishPhase | None = None

    def line(self, index, item):
        return self.operand.rows(index, 1)[0]  # The exact original S20 wire row, including S19 provenance.


def _rough_ball_phase(index, oid, model, original, stock):
    phase = relief_rough_ball.PHASES[index]
    setup, stage = original.source.parameters, original.stage
    provenance = {"phase": phase, "grid_id": original.source.grid_id, "boundary_id": original.source.boundary_id,
                  "stage": stage.report(), "source_scope": original.source.scope,
                  "source_s19_plan_hash": original.source.plan_hash}
    return _RoughBallPhaseOperation(oid, index, relief_job.ROUGH_BALL_KIND, relief_job.ROUGH_BALL_SAVED_SCOPE,
                                   original.phase_hash, _json(setup["tool"]), _json(setup["frame"]), _json(stock),
                                   _json(provenance), setup["safety_z_mm"], model.steps, original.source.grid_id,
                                   original.source.boundary_id, len(stage.layers), original)


def _phase_position(op, index):
    phase = relief_rough_ball.PHASES[op.operation_index]
    context = {"phase": phase, "phase_index": op.operation_index, "operation_id": op.operation_id,
               "frame_id": json.loads(op.frame_json)["frame_id"], "units": "mm"}
    if index is None:
        return context | {"action_index": None}
    step = op.steps[index]
    line = step.line
    result = context | {"action_index": index, "stage_id": step.stage.stage_id, "layer_index": step.layer_index,
                        "motion": line.motion, "row_index": line.row_index, "span_index": line.span_index,
                        "start_mm": list(line.start_mm), "end_mm": list(line.end_mm),
                        "source_s19_action_index": op.operand.source_indices[index] if phase == "rough" else index}
    if line.motion == "connect":
        result["virtual_safety_plane_z_mm"] = op.safety_z_mm
    return result


def _phase_examples(requirements, operations):
    for item in requirements:
        item["locations"] = [_phase_position(operations[loc["operation_index"]], loc["action_index"])
                             for loc in item["locations"]]


def _rough_ball_facts(op, counts):
    cuts = [(i, min(step.line.start_mm[2], step.line.end_mm[2]))
            for i, step in enumerate(op.steps) if step.line.motion == "cut"]
    first, last = cuts[0], cuts[-1]
    return {"first_cut": _phase_position(op, first[0]), "last_cut": _phase_position(op, last[0]),
            "first_cut_min_z_mm": first[1], "last_cut_min_z_mm": last[1],
            "minimum_cut_z_mm": min(z for _, z in cuts), "variable_z_cut_count": counts["variable_z_cut_count"],
            "virtual_connection_count": counts["action_counts"].get("connect", 0),
            "explicit_tool_change_count": 0}


_TOOL_CHANGE = ("ENG_INTER_PHASE_TOOL_CHANGE_UNVERIFIED",
                "平底刀和球刀之间没有经目标控制器验证的换刀、补偿或进退／暂停序列。")
_ROUGH_STOCK_STATE = ("ENG_INTER_PHASE_STOCK_STATE_UNVERIFIED",
                      "精相独立从名义原料顶计算；没有验证粗相实际去料后的毛坯状态或精相进入条件。")


def describe_saved_rough_ball(document_id, revision, operation_index, saved, grid, spec) -> dict:
    """Describe two original phase inventories, never a writable source or point sample."""
    loc = Location(saved.operation_id, operation_index)
    try:
        preview = saved.preview
        checked = relief_rough_ball_playback.validate_source_actions(saved)
        relief_rough_ball.require_current(preview, grid, spec, document_id, revision)
        rough, finish = preview.operands
        setup = rough.source.parameters
        stock = {"stock_id": preview.stock_id, "material_id": preview.material_id,
                 "bounds_work_mm": setup["bounds_work_mm"], "thickness_mm": setup["stock_thickness_mm"]}
        phases, reports, requirements, count = _evaluate(
            (_rough_ball_phase(i, saved.operation_id, model, operand, stock)
             for i, (model, operand) in enumerate(zip(checked.models, preview.operands, strict=True))),
            source_type=_RoughBallPhaseOperation,
        )
        if count != rough.count + finish.count:
            raise WorkbenchError("INVALID_ENG_PREFLIGHT_SOURCE", "粗精原动作总数与完整复算不一致。")
        before, after = phases
        _phase_examples(requirements, phases)
        for phase, report in zip(phases, reports, strict=True):
            i = report.pop("operation_index")
            _phase_examples(report["action_requirements"], phases)
            report.update(phase=relief_rough_ball.PHASES[i], phase_index=i, design_preview_available=True,
                          eligible_eng_source=False,
                          source_blocker={"code": "ENG_SAVED_ROUGH_BALL_REVIEW_NOT_ELIGIBLE",
                                          "reason": "已存混刀条目只是两相独立离线复核，不是可写活动工序。"},
                          observational_machine_parameters={"feed_mm_min": None, "spindle_rpm": None},
                          observed_motion=_rough_ball_facts(phase, report))
        outgoing = _phase_position(before, len(before.steps)-1)
        incoming = _phase_position(after, 0)
        transition_codes = ("ENG_JOB_TRANSITIONS_UNVERIFIED", "ENG_MECHANICAL_SETUP_UNVERIFIED",
                            "ENG_TOOL_TABLE_UNVERIFIED", "ENG_MULTI_TOOL_MAPPING_UNVERIFIED",
                            "ENG_COORDINATE_ENCODING_UNVERIFIED", "ENG_MOTION_SEMANTICS_UNVERIFIED",
                            "ENG_FEED_AND_SPEED_UNVERIFIED", "ENG_TARGET_COMPATIBILITY_UNVERIFIED")
        transition_rows = [(code, _ORDERED_CONDITIONS[code]) for code in transition_codes] + [_TOOL_CHANGE, _ROUGH_STOCK_STATE]
        transition = {
            "status": "unresolved", "transition_index": 0, "from_phase": "rough", "to_phase": "finish",
            "same_declared_context": {"stock": before.stock_json == after.stock_json, "frame": before.frame_json == after.frame_json,
                                      "tool": before.tool_json == after.tool_json},
            "outgoing_last_original_action": outgoing, "incoming_first_original_action": incoming,
            "inter_phase_motion_present": False, "tool_change_planned": False, "same_mechanical_setup_verified": False,
            "stock_transition_verified": False,
            "requirements": [{"code": code, "reason": reason} for code, reason in transition_rows],
        }
        for row in requirements:
            if row["code"] == "ENG_JOB_TRANSITIONS_UNVERIFIED":
                row.update(reason=_ORDERED_TRANSITION[1], affected_count=1, locations=[outgoing])
        requirements.extend({"code": code, "reason": reason, "affected_count": 1, "locations": [outgoing]}
                            for code, reason in (_TOOL_CHANGE, _ROUGH_STOCK_STATE))
    except relief_playback.PlaybackError as error:
        where = error.location
        phase = next((label for label, p in zip(relief_rough_ball.PHASES, saved.preview.operands, strict=True)
                      if p.stage.stage.stage_id == where.stage_id), None)
        raise EngPreflightError("INVALID_ENG_PREFLIGHT_SOURCE", error.reason, Location(
            saved.operation_id, operation_index, where.action_index, where.stage_id, where.layer_index,
            start_mm=where.start_mm, end_mm=where.end_mm), phase=phase) from error
    except EngPreflightError as error:
        phase = relief_rough_ball.PHASES[error.location.operation_index]
        raise EngPreflightError(error.code, error.reason, error.location, phase=phase) from error
    except (AttributeError, IndexError, KeyError, OverflowError, TypeError, ValueError, RecursionError) as error:
        raise EngPreflightError("INVALID_ENG_PREFLIGHT_SOURCE", "未能完整核对 v20 原相、阶段或动作。", loc) from error

    result = {
        "scope": ROUGH_BALL_REVIEW_SCOPE, "schema_version": VERSION, "units": "mm", "document_id": document_id,
        "revision": revision, "operation_id": saved.operation_id, "operation_index": operation_index,
        "source_scope": saved.scope, "source_plan_hash": saved.plan_hash, "preview_plan_hash": preview.plan_hash,
        "phase_order": list(relief_rough_ball.PHASES), "phase_count": len(reports), "phases": reports,
        "action_count": count, "requirements": requirements, "transitions": [transition], "status": "blocked",
        "inter_phase_connection": None, "tool_change_planned": False, "stock_transition_verified": False,
        "physical_verified": False, "coverage_verified": False, "target_event_semantics_verified": False,
        "active_cam_operation": False, "executable_model": False, "machine_ready": False,
        "supports_export": False, "can_write_eng": False, "writes_files": False,
    }
    result["diagnostic_hash"] = cam.canonical_digest(result)
    if len(_json(result).encode("utf-8")) > MAX_REPORT_BYTES:
        raise WorkbenchError("ENG_PREFLIGHT_LIMIT", "平底粗与球刀精缺项诊断超出摘要上限。")
    return result
