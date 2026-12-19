"""Bounded preview of explicitly ordered, fixed-grid relief roughing and finishing."""

from dataclasses import dataclass, replace
from fractions import Fraction
from typing import Literal

from . import cam, machining_setup, relief_finishing
from .document import WorkbenchError
from .relief_finishing import ReliefSnapshot, ReliefStep

SCOPE = "offline_relief_rough_finish_preview"
L_SCOPE = "offline_relief_l_boundary_rough_finish_preview"
KEEP_OUT_SCOPE = "offline_relief_rectangular_keepout_rough_finish_preview"
CONNECTION = "virtual_safe_plane"
MAX_LAYERS = 64
MAX_STEPS = 20_000
type XY = tuple[float, float]
type StageKind = Literal["rough", "finish"]
_DROP_BASIS = "prior_identical_nominal_sweep_or_stock_top"
_LIMIT_CODE = "RELIEF_PROCESS_LIMIT"


def _process_scope(source: ReliefSnapshot) -> str:
    if source.scope == relief_finishing.SCOPE:
        return SCOPE
    if source.scope == relief_finishing.L_SCOPE:
        return L_SCOPE
    if source.scope == relief_finishing.KEEP_OUT_SCOPE:
        return KEEP_OUT_SCOPE
    raise WorkbenchError("PREVIEW_MISMATCH", "该精加工来源不属于受支持的粗精分层预览。")


@dataclass(frozen=True, slots=True)
class Stage:
    stage_id: str
    kind: StageKind
    enabled: bool
    max_stepdown_mm: float
    allowance_mm: float | None

    def report(self):
        data = {"stage_id": self.stage_id, "kind": self.kind, "enabled": self.enabled,
                "max_stepdown_mm": self.max_stepdown_mm}
        if self.kind == "rough":
            data["allowance_mm"] = self.allowance_mm
        return data


@dataclass(frozen=True, slots=True)
class Layer:
    layer_index: int
    floor_z_mm: float | None
    first_step_index: int
    step_count: int

    def report(self):
        return {"layer_index": self.layer_index, "floor_z_mm": self.floor_z_mm,
                "first_step_index": self.first_step_index, "step_count": self.step_count}


@dataclass(frozen=True, slots=True)
class StagePlan:
    stage: Stage
    layers: tuple[Layer, ...]

    def report(self):
        return self.stage.report() | {"layer_count": len(self.layers),
                                      "layers": [layer.report() for layer in self.layers]}


@dataclass(frozen=True, slots=True)
class ProcessStep:
    line: ReliefStep
    stage: Stage
    layer_index: int
    previous_nominal_z_mm: tuple[float, float] | None = None
    nominal_engaged_drop_upper_mm: float | None = None

    def report(self, index, grid_id, boundary_id):
        return self.line.report(index, grid_id, boundary_id) | {
            "stage_id": self.stage.stage_id, "stage_kind": self.stage.kind, "layer_index": self.layer_index,
            "previous_nominal_z_mm": list(self.previous_nominal_z_mm) if self.previous_nominal_z_mm else None,
            "nominal_engaged_drop_upper_mm": self.nominal_engaged_drop_upper_mm,
        }


@dataclass(frozen=True, slots=True)
class ProcessSnapshot:
    source: ReliefSnapshot
    plan_hash: str
    stages: tuple[StagePlan, ...]
    steps: tuple[ProcessStep, ...]

    def page(self, offset: int, limit: int) -> dict:
        end = offset + limit
        source = self.source
        scope = _process_scope(source)
        report = {"schema_version": 1, "scope": scope, "units": "mm",
                  "document_id": source.document_id, "revision": source.revision,
                  "grid_id": source.grid_id, "boundary_id": source.boundary_id,
                  "setup": source.parameters, "source_plan_hash": source.plan_hash, "plan_hash": self.plan_hash,
                  "connection": CONNECTION, "stepdown_basis": _DROP_BASIS, "physical_verified": False,
                  "stages": [plan.report() for plan in self.stages], "step_count": len(self.steps),
                  "offset": offset, "next_offset": end if end < len(self.steps) else None,
                  "steps": [step.report(i, source.grid_id, source.boundary_id)
                            for i, step in enumerate(self.steps[offset:end], start=offset)]}
        if scope == L_SCOPE:
            report.update(source_scope=source.scope, boundary_verification=relief_finishing.L_BOUNDARY_VERIFICATION,
                          both_outer_arms_scanned=True, coverage_verified=False, machine_ready=False)
        if scope == KEEP_OUT_SCOPE:
            report.update(source_scope=source.scope, boundary_verification=relief_finishing.KEEP_OUT_VERIFICATION,
                          source_keepout_witness_action_indices=dict(zip(
                              relief_finishing.KEEP_OUT_WITNESS_NAMES, source.keepout_witnesses, strict=True)),
                          coverage_verified=False, machine_ready=False, writes_files=False)
        return report


def parameters(spec, *, _tool_kind="flat_end") -> tuple[dict, tuple[Stage, ...]]:
    """No inferred stage list, allowance, or transition policy."""
    try:
        if type(spec) is not dict or spec.keys() != {"setup", "connection", "stages"}:
            raise ValueError("请明确声明公共设置、连接方式和有序工序列表。")
        if spec["connection"] != CONNECTION:
            raise ValueError("本阶段仅支持显式声明的 virtual_safe_plane 虚拟安全平面。")
        rows = spec["stages"]
        if type(rows) is not list or not 1 <= len(rows) <= 2:
            raise ValueError("请列出一至两道工序；每种粗、精加工最多一项。")
        result = []
        for row in rows:
            if type(row) is not dict or row.get("kind") not in ("rough", "finish"):
                raise ValueError("工序只可显式选择 rough 或 finish。")
            kind = row["kind"]
            keys = {"stage_id", "kind", "enabled", "max_stepdown_mm"}
            if kind == "rough":
                keys.add("allowance_mm")
            if row.keys() != keys or type(row["enabled"]) is not bool:
                raise ValueError("工序字段不全或包含未知字段，enabled 必须是布尔值。")
            stage_id = machining_setup._identifier(row["stage_id"])
            limit = relief_finishing._bounded(row["max_stepdown_mm"])
            allowance = relief_finishing._bounded(row["allowance_mm"]) if kind == "rough" else None
            if limit <= 0 or (allowance is not None and allowance <= 0):
                raise ValueError("每阶段最大下切和粗加工余量必须大于零。")
            result.append(Stage(stage_id, kind, row["enabled"], limit, allowance))
        if len({row.stage_id for row in result}) != len(result):
            raise ValueError("工序标识必须唯一。")
        if len(result) == 2 and tuple(row.kind for row in result) != ("rough", "finish"):
            raise ValueError("只支持单个粗、精阶段并按粗在前、精在后的顺序。")
        if not any(row.enabled for row in result):
            raise ValueError("至少显式启用一道工序。")
    except (KeyError, TypeError, ValueError, OverflowError) as error:
        raise WorkbenchError("INVALID_RELIEF_PROCESS_SETUP", str(error)) from error
    return relief_finishing.parameters(spec["setup"], _tool_kind=_tool_kind), tuple(result)


def _drop(start: tuple[float, float], end: tuple[float, float], stage: Stage) -> float:
    """Check the actual binary64 endpoints, not intended decimal slices."""
    deltas = tuple(Fraction(a) - Fraction(b) for a, b in zip(start, end, strict=True))
    limit = Fraction(stage.max_stepdown_mm)
    if min(deltas) < 0 or max(deltas) > limit:
        raise WorkbenchError("RELIEF_PROCESS_STEPDOWN",
                             f"工序 {stage.stage_id} 的同足迹下切超过已表示的下切上限或深度次序无效。")
    return relief_finishing._up(max(deltas))


def _rough_targets(design: dict[XY, float], stage: Stage) -> dict[XY, float]:
    margin = Fraction(stage.allowance_mm)
    targets = {}
    for xy, z in design.items():
        floor = Fraction(z) + margin
        if floor > 0:
            raise WorkbenchError("RELIEF_PROCESS_ALLOWANCE",
                                 f"工序 {stage.stage_id} 的保守屋顶加声明余量超过料顶。")
        targets[xy] = relief_finishing._up(floor)
    return targets


def _rough_floors(targets: dict[XY, float], stage: Stage):
    deepest = min(targets.values())
    floor = 0.
    limit = Fraction(stage.max_stepdown_mm)
    while floor > deepest:
        # Direct each representing float upwards *from the previous actual
        # floor*. Rounding independent n*stepdown depths can exceed the limit.
        following = max(deepest, relief_finishing._up(Fraction(floor) - limit))
        if not following < floor:
            raise WorkbenchError("RELIEF_PROCESS_PRECISION", f"工序 {stage.stage_id} 的下切无法表示下一层。")
        yield following
        floor = following


def plan_identity(source: ReliefSnapshot, stages: tuple[StagePlan, ...], steps: tuple[ProcessStep, ...]) -> str:
    """Bind the actual process rows to the same finishing source without recalculating them."""
    return cam.canonical_digest({
        "schema_version": 1, "scope": _process_scope(source), "connection": CONNECTION, "stepdown_basis": _DROP_BASIS,
        "source_plan_hash": source.plan_hash, "stages": [plan.report() for plan in stages],
        "steps": [row.report(i, source.grid_id, source.boundary_id) for i, row in enumerate(steps)],
    })


def _layer_step(line, stage, index, previous, actual, floor):
    a, b = line.start_mm, line.end_mm
    axy, bxy = a[:2], b[:2]
    prior = drop = None
    if line.motion == "cut":
        prior = previous[axy], previous[bxy]
        current = actual[axy], actual[bxy]
        drop = _drop(prior, current, stage)
        if floor is not None:
            # The S19 lower bound may be rounded down, so this upper
            # gap remains conservative at the same certified sweep.
            gap = max(map(Fraction, current)) - Fraction(line.surface_z_bounds_mm[0])
            line = replace(line, start_mm=(*axy, current[0]), end_mm=(*bxy, current[1]),
                           residual_upper_mm=relief_finishing._up(gap))
    elif line.motion == "approach":
        prior = (previous[bxy],) * 2
        drop = _drop(prior, (actual[bxy],) * 2, stage)
        line = replace(line, end_mm=(*bxy, actual[bxy]))
    elif line.motion == "retract":
        line = replace(line, start_mm=(*axy, actual[axy]))
    return ProcessStep(line, stage, index, prior, drop)


def keepout_layer_layout(snapshot):
    """Recheck every frozen keep-out layer against the authentic source, without any XY solve."""
    return _source_layer_layout(snapshot, relief_finishing.KEEP_OUT_SCOPE, "保留框")


def rectangular_single_stage_layout(snapshot):
    """The mixed-tool review's operand must be a complete standalone rectangular stage."""
    if len(snapshot.stages) != 1:
        raise WorkbenchError("PREVIEW_MISMATCH", "矩形单刀阶段须明确使用单独的一条工序。")
    return _source_layer_layout(snapshot, relief_finishing.SCOPE, "矩形单刀阶段")


def rectangular_process_layer_layout(snapshot):
    """Recheck the one-tool rectangular process across all its declared stages."""
    return _source_layer_layout(snapshot, relief_finishing.SCOPE, "同刀矩形工序")


def _source_layer_layout(snapshot, expected_scope, label):
    source = snapshot.source
    if source.scope != expected_scope or not source.steps:
        raise WorkbenchError("PREVIEW_MISMATCH", f"{label}分层需要同一完整原生精加工来源。")
    if not snapshot.steps or len(snapshot.steps) > MAX_STEPS:
        raise WorkbenchError("PREVIEW_MISMATCH", f"{label}分层动作为空或超限。")
    first = source.steps[0].start_mm
    safe = source.parameters["safety_z_mm"]
    design = {p[:2]: p[2] for line in source.steps if line.motion == "cut" for p in (line.start_mm, line.end_mm)}
    previous = dict.fromkeys(design, 0.)
    layers, cursor = {}, 0
    end_marker = object()
    for plan in snapshot.stages:
        stage = plan.stage
        if stage.enabled != bool(plan.layers):
            raise WorkbenchError("PREVIEW_MISMATCH", f"{label}工序启用状态与实际层不符。")
        if not stage.enabled:
            continue
        targets = _rough_targets(design, stage) if stage.kind == "rough" else design
        floors = iter(_rough_floors(targets, stage) if stage.kind == "rough" else (None,))
        for index, layer in enumerate(plan.layers):
            floor = next(floors, end_marker)
            end = (snapshot.steps[cursor-1].line.end_mm if cursor else first)
            lead = int(end != first)
            count = len(source.steps) + lead
            if (len(layers) >= MAX_LAYERS or floor is end_marker or cursor + count > len(snapshot.steps)
                    or layer != Layer(index, floor, cursor, count)):
                raise WorkbenchError("PREVIEW_MISMATCH", f"{label}的实际层、深度或动作范围不符。")
            if lead:
                connection = ProcessStep(ReliefStep("connect", end, first, 0), stage, index)
                if end[2] != safe or first[2] != safe or snapshot.steps[cursor] != connection:
                    raise WorkbenchError("PREVIEW_MISMATCH", f"{label}跨层只能在声明安全平面虚拟连接。")
            actual = design if floor is None else {xy: max(z, floor) for xy, z in targets.items()}
            accepted = snapshot.steps[cursor + lead:cursor + count]
            if any(candidate != _layer_step(line, stage, index, previous, actual, floor)
                   for candidate, line in zip(accepted, source.steps, strict=True)):
                raise WorkbenchError("PREVIEW_MISMATCH", f"{label}真实分层动作与冻结来源或声明名义 Z 不符。")
            layers[cursor] = (plan, layer, lead)
            cursor += count
            previous = actual
        if next(floors, end_marker) is not end_marker:
            raise WorkbenchError("PREVIEW_MISMATCH", f"{label}分层缺少声明的最后一层。")
    if not layers or cursor != len(snapshot.steps):
        raise WorkbenchError("PREVIEW_MISMATCH", f"{label}的分层动作不完整，不能返回局部结果。")
    return layers


def generate(source: ReliefSnapshot, stages: tuple[Stage, ...]) -> ProcessSnapshot:
    """Reuse every certified S19 span; never infer swept stock from other plans."""
    _process_scope(source)
    safe = source.parameters["safety_z_mm"]
    design = {p[:2]: p[2] for step in source.steps if step.motion == "cut" for p in (step.start_mm, step.end_mm)}
    previous = dict.fromkeys(design, 0.)  # Any finish-only stage starts at the original stock top.
    rows = []
    plans = []
    layer_total = 0
    for stage in stages:
        layers = []
        if not stage.enabled:
            plans.append(StagePlan(stage, ()))
            continue
        targets = _rough_targets(design, stage) if stage.kind == "rough" else design
        floors = _rough_floors(targets, stage) if stage.kind == "rough" else (None,)
        for floor in floors:
            start_index = len(rows)
            first = source.steps[0].start_mm
            add_transfer = bool(rows and rows[-1].line.end_mm != first)
            layer_total += 1
            if layer_total > MAX_LAYERS or start_index + len(source.steps) + int(add_transfer) > MAX_STEPS:
                raise WorkbenchError(_LIMIT_CODE, "粗精加工预览超过累计层数或动作数上限，请缩小范围或增加步距。")
            actual = design if floor is None else {xy: max(z, floor) for xy, z in targets.items()}
            index = len(layers)
            if add_transfer:
                last = rows[-1].line.end_mm
                if not last[2] == first[2] == safe:
                    raise WorkbenchError("RELIEF_PROCESS_CONNECTION", "层间或工序间只能在已声明的虚拟安全 Z 连接。")
                rows.append(ProcessStep(ReliefStep("connect", last, first, 0), stage, index))

            rows.extend(_layer_step(line, stage, index, previous, actual, floor) for line in source.steps)

            layers.append(Layer(index, floor, start_index, len(rows) - start_index))
            previous = actual
        if not layers:
            # For example, every rough node is precisely at the stock top
            # with the requested allowance. No fake Z=0 pass is generated.
            raise WorkbenchError("RELIEF_PROCESS_EMPTY_STAGE", f"工序 {stage.stage_id} 无可声明的下切层。")
        plans.append(StagePlan(stage, tuple(layers)))

    sealed_plans, sealed_rows = tuple(plans), tuple(rows)
    return ProcessSnapshot(source, plan_identity(source, sealed_plans, sealed_rows), sealed_plans, sealed_rows)
