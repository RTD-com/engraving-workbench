"""Neutral rectangular S20 review: independently proven flat rough and ball finish."""

from dataclasses import dataclass
from fractions import Fraction

from . import cam, machining_setup, relief_ball_finishing, relief_finishing, relief_process, relief_two_tools
from .document import WorkbenchError

SCOPE = "offline_relief_flat_rough_ball_finish_separated_preview"
PHASES = relief_two_tools.PHASES
_FINISH_BASIS = "unmodified_stock_top_no_cross_tool_credit"


def parameters(spec):
    """Both stages explicit, on one declared material/stock, with separate tools/settings."""
    try:
        machining_setup._fields(spec, ("stock_id", "material_id", "phases"))
        stock_id = machining_setup._identifier(spec["stock_id"])
        material_id = machining_setup._identifier(spec["material_id"])
        rows = spec["phases"]
        if type(rows) is not list or len(rows) != 2:
            raise ValueError("请明确提供平底粗和球刀精两相，按粗、精顺序排列。")
        parsed = []
        for phase, tool_kind, row in zip(PHASES, ("flat_end", "ball_end"), rows, strict=True):
            machining_setup._fields(row, ("setup", "stage"))
            declaration = {"setup": row["setup"], "connection": relief_process.CONNECTION, "stages": [row["stage"]]}
            try:
                setup, (stage,) = relief_process.parameters(declaration, _tool_kind=tool_kind)
            except WorkbenchError as error:
                raise WorkbenchError(error.code, f"{phase} 阶段：{error}") from error
            if stage.kind != phase or not stage.enabled:
                raise ValueError("粗、精各须显式启用一项，不倒序。")
            parsed.append((setup, stage))
        (rough, r), (finish, f) = parsed
        if r.stage_id.casefold() == f.stage_id.casefold():
            raise ValueError("两个阶段必须使用不同的 ID。")
        if rough["tool"]["tool_id"].casefold() == finish["tool"]["tool_id"].casefold():
            raise ValueError("平底刀与球头刀必须分别声明不同刀具 ID。")
        for key in ("units", "bounds_work_mm", "stock_thickness_mm", "frame"):
            if rough[key] != finish[key]:
                raise ValueError(f"两阶段必须使用完全相同的毛坯矩形、单位和工件坐标；{key} 不一致。")
    except (TypeError, ValueError, KeyError) as error:
        raise WorkbenchError("INVALID_RELIEF_ROUGH_BALL_SETUP", str(error)) from error
    return stock_id, material_id, tuple(parsed)


@dataclass(frozen=True, slots=True)
class RoughPhase:
    process: relief_process.ProcessSnapshot
    source_indices: tuple[int | None, ...]
    phase_hash: str

    @property
    def source(self):
        return self.process.source

    @property
    def stage(self):
        return self.process.stages[0]

    @property
    def count(self):
        return len(self.process.steps)

    def report(self):
        return {"phase": "rough", "setup": self.source.parameters, "stage": self.stage.report(),
                "source_scope": self.source.scope, "source_plan_hash": self.source.plan_hash,
                "phase_hash": self.phase_hash, "step_count": self.count, "boundary_id": self.source.boundary_id,
                "intra_phase_connection": relief_process.CONNECTION,
                "stepdown_basis": "prior_same_tool_sweep_or_stock_top"}

    def rows(self, offset, limit):
        return [step.report(i, self.source.grid_id, self.source.boundary_id)
                | {"source_s19_action_index": self.source_indices[i]}
                for i, step in enumerate(self.process.steps[offset:offset+limit], offset)]


@dataclass(frozen=True, slots=True)
class FinishPhase:
    ball: relief_ball_finishing.BallPreview
    stage: relief_process.StagePlan
    drops: tuple[float | None, ...]
    phase_hash: str

    @property
    def source(self):
        return self.ball.path

    @property
    def count(self):
        return len(self.ball.steps)

    def report(self):
        page = self.ball.page(0, 0)
        self.ball.require_page(page, 0, 0)
        return {"phase": "finish", "setup": self.source.parameters, "stage": self.stage.report(),
                "source_scope": self.source.scope, "source_plan_hash": self.source.plan_hash,
                "phase_hash": self.phase_hash, "step_count": self.count, "boundary_id": self.source.boundary_id,
                "certificate": page["certificate"], "subtile_count": page["subtile_count"],
                "residual": page["residual"], "intra_phase_connection": relief_process.CONNECTION,
                "stepdown_basis": _FINISH_BASIS}

    def rows(self, offset, limit):
        page = self.ball.page(offset, limit)
        self.ball.require_page(page, offset, limit)
        return [step | {"stage_id": self.stage.stage.stage_id, "stage_kind": "finish", "layer_index": 0,
                        "source_s19_action_index": step["index"],
                        "previous_nominal_z_mm": [0., 0.] if self.drops[step["index"]] is not None else None,
                        "nominal_engaged_drop_upper_mm": self.drops[step["index"]]}
                for step in page["steps"]]


def rough_phase(source, stage, grid, document_id, revision, setup):
    # The legacy stage verifier works only on independently proven flat S19.
    model = relief_two_tools.from_source(source, stage, grid, document_id, revision, setup).snapshot
    return _rough_operand(model)


def _rough_operand(model):
    source = model.source
    # Each independently verified layer contains all S19 moves,
    # possibly preceded by a virtual transfer created by S20 itself.
    source_indices = (None, *range(len(source.steps)))
    indices = tuple(index for layer in model.stages[0].layers
                    for index in source_indices[len(source_indices)-layer.step_count:])
    if len(indices) != len(model.steps):
        raise WorkbenchError("PREVIEW_MISMATCH", "平底粗相缺少完整的原始动作映射。")
    digest = cam.canonical_digest({"scope": SCOPE, "phase": "rough", "process": model.plan_hash,
                                  "source_s19_action_indices": indices})
    return RoughPhase(model, indices, digest)


def finish_phase(ball, stage, grid, document_id, revision, setup):
    relief_ball_finishing.require_current(ball, grid, setup, document_id, revision)
    relief_ball_finishing._validate_steps(ball.steps, ball.tip_floors,
                                         -Fraction(setup["stock_thickness_mm"]), setup["safety_z_mm"])
    drops = []
    for line in ball.steps:
        if line.motion == "cut":
            target = line.start_mm[2], line.end_mm[2]
        elif line.motion == "approach":
            target = (line.end_mm[2],) * 2
        else:
            drops.append(None)
            continue
        # The exact S20 test of represented endpoints, with the untouched
        # stock top as both reference values. Sky motion is not material.
        drops.append(relief_process._drop((0., 0.), target, stage))
    plan = relief_process.StagePlan(stage, (relief_process.Layer(0, None, 0, len(ball.steps)),))
    digest = cam.canonical_digest({"scope": SCOPE, "phase": "finish", "source": ball.plan_hash,
                                  "stage": plan.report(), "stepdown_basis": _FINISH_BASIS, "drops": drops})
    return FinishPhase(ball, plan, tuple(drops), digest)


@dataclass(frozen=True, slots=True)
class RoughBallReview:
    stock_id: str
    material_id: str
    operands: tuple[RoughPhase, FinishPhase]
    plan_hash: str

    def page(self, phase, offset, limit):
        return self._report(phase, offset, limit)

    def require_page(self, page, phase, offset, limit):
        if type(page) is not dict or page != self._report(phase, offset, limit):
            raise WorkbenchError("PREVIEW_MISMATCH", "动作页不属于本次平底粗与球刀精的完整复核组。")

    def _report(self, phase, offset, limit):
        operand = self.operands[PHASES.index(phase)]
        source = operand.source
        if not 0 <= offset <= operand.count:
            raise WorkbenchError("INVALID_ARGUMENT", "分页偏移超过该相的动作总数。")
        end = offset+limit
        return {"schema_version": 1, "scope": SCOPE, "units": "mm", "document_id": source.document_id,
                "revision": source.revision, "grid_id": source.grid_id, "boundary_id": source.boundary_id,
                "stock_id": self.stock_id, "material_id": self.material_id, "plan_hash": self.plan_hash,
                "phase_order": list(PHASES), "phases": [part.report() for part in self.operands],
                "inter_phase_connection": None, "tool_change_planned": False, "stock_transition_verified": False,
                "coverage_verified": False, "physical_verified": False, "machine_ready": False, "writes_files": False,
                "supports_save": False, "supports_export": False, "can_write_eng": False,
                "phase": phase, "offset": offset, "step_count": operand.count,
                "next_offset": end if end < operand.count else None, "steps": operand.rows(offset, limit)}


def assemble(stock_id, material_id, rough, finish):
    operands = rough, finish
    if (sum(p.count for p in operands) > relief_process.MAX_STEPS
            or sum(len(p.stage.layers) for p in operands) > relief_process.MAX_LAYERS):
        raise WorkbenchError("RELIEF_PROCESS_LIMIT", "平底粗和球刀精的合计动作数或层数超限。")
    digest = cam.canonical_digest({"scope": SCOPE, "schema_version": 1, "stock_id": stock_id,
                                  "material_id": material_id, "phases": [p.report() for p in operands],
                                  "stock_transition_verified": False, "inter_phase_connection": None})
    return RoughBallReview(stock_id, material_id, operands, digest)

def require_current(review, grid, spec, document_id, revision):
    """Check a desktop binding to the frozen source actions, without solving XY or Z again."""
    stock, material, ((flat_setup, flat_stage), (ball_setup, ball_stage)) = parameters(spec)
    if not isinstance(review, RoughBallReview) or len(review.operands) != 2:
        raise WorkbenchError("PREVIEW_MISMATCH", "结果不是完整的平底粗与球刀精复核组。")
    rough, finish = review.operands
    if (not isinstance(rough, RoughPhase) or not isinstance(finish, FinishPhase)
            or (review.stock_id, review.material_id) != (stock, material)):
        raise WorkbenchError("PREVIEW_MISMATCH", "复核组的刀型、毛坯或材质与声明不符。")
    model, source = rough.process, rough.source
    boundary = relief_finishing.boundary_identity(flat_setup)
    if ((source.scope, source.document_id, source.revision, source.grid_id, source.boundary_id)
            != (relief_finishing.SCOPE, document_id, revision, grid.id, boundary) or source.parameters != flat_setup
            or tuple(p.stage for p in model.stages) != (flat_stage,)
            or source.plan_hash != relief_finishing.plan_identity(document_id, revision, grid, source.scope,
                                                                 boundary, flat_setup, source.steps)
            or model.plan_hash != relief_process.plan_identity(source, model.stages, model.steps)
            or rough != _rough_operand(model)):
        raise WorkbenchError("PREVIEW_MISMATCH", "平底粗相与原网格、设置或完整动作不符。")
    relief_process.rectangular_single_stage_layout(model)
    if (finish != finish_phase(finish.ball, ball_stage, grid, document_id, revision, ball_setup)
            or review.plan_hash != assemble(stock, material, rough, finish).plan_hash):
        raise WorkbenchError("PREVIEW_MISMATCH", "球刀精相或完整组与冻结声明、动作不符。")
