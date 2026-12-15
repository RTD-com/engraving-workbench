"""Two independent S19 tool footprints in one neutral, non-executable S20 review."""

from dataclasses import dataclass

from . import cam, machining_setup, relief_finishing, relief_process
from .document import WorkbenchError

SCOPE = "offline_relief_two_tool_separated_phases_preview"
PHASES = ("rough", "finish")
_FINISH_BASIS = "unmodified_stock_top_no_cross_tool_credit"


def parameters(spec):
    """Common stock identity/frame, two independently checked complete S19 declarations."""
    try:
        machining_setup._fields(spec, ("stock_id", "material_id", "phases"))
        stock_id = machining_setup._identifier(spec["stock_id"])
        material_id = machining_setup._identifier(spec["material_id"])
        rows = spec["phases"]
        if type(rows) is not list or len(rows) != 2:
            raise ValueError("请明确给出先粗后精的两个独立阶段。")
        parsed = []
        for tag, row in zip(PHASES, rows, strict=True):
            machining_setup._fields(row, ("setup", "stage"))
            stage = row["stage"]
            if type(stage) is not dict or stage.get("kind") != tag or stage.get("enabled") is not True:
                raise ValueError("双刀复核必须显式启用粗、精各一项，按先粗后精的顺序声明。")
            try:
                setup, (normalized,) = relief_process.parameters({
                    "setup": row["setup"], "connection": relief_process.CONNECTION, "stages": [stage],
                })
            except WorkbenchError as error:
                raise WorkbenchError(error.code, f"{tag} 阶段：{error}") from error
            parsed.append((setup, normalized))
        (rough, rough_stage), (finish, finish_stage) = parsed
        if rough_stage.stage_id.casefold() == finish_stage.stage_id.casefold():
            raise ValueError("粗精阶段需分别声明不同阶段 ID。")
        for key in ("units", "bounds_work_mm", "stock_thickness_mm", "frame"):
            if rough[key] != finish[key]:
                raise ValueError(f"两阶段必须共用完全相同的毛坯和工件系；{key} 不一致。")
        first, second = rough["tool"], finish["tool"]
        if (first["tool_id"].casefold() == second["tool_id"].casefold()
                or first["diameter_mm"] == second["diameter_mm"]):
            raise ValueError("双刀复核须声明两把 ID、直径均不同的平底刀。")
    except (ValueError, KeyError, TypeError) as error:
        raise WorkbenchError("INVALID_RELIEF_TWO_TOOL_SETUP", str(error)) from error
    return stock_id, material_id, tuple(parsed)


@dataclass(frozen=True, slots=True)
class Phase:
    snapshot: relief_process.ProcessSnapshot
    phase_hash: str

    def report(self):
        source = self.snapshot.source
        plan, = self.snapshot.stages
        return {"phase": plan.stage.kind, "setup": source.parameters, "stage": plan.report(),
                "s19_source_hash": source.plan_hash, "phase_hash": self.phase_hash,
                "step_count": len(self.snapshot.steps), "boundary_id": source.boundary_id,
                "intra_phase_connection": relief_process.CONNECTION,
                "stepdown_basis": ("prior_same_tool_sweep_or_stock_top" if plan.stage.kind == "rough" else _FINISH_BASIS)}


@dataclass(frozen=True, slots=True)
class TwoToolPreview:
    stock_id: str
    material_id: str
    phases: tuple[Phase, Phase]
    plan_hash: str

    def page(self, phase, offset, limit):
        selected = self.phases[PHASES.index(phase)].snapshot
        source = selected.source
        end = offset + limit
        return {"schema_version": 1, "scope": SCOPE, "units": "mm", "document_id": source.document_id,
                "revision": source.revision, "grid_id": source.grid_id, "boundary_id": source.boundary_id,
                "stock_id": self.stock_id, "material_id": self.material_id, "plan_hash": self.plan_hash,
                "phase_order": list(PHASES), "phases": [item.report() for item in self.phases],
                "inter_phase_connection": None, "tool_change_planned": False, "stock_transition_verified": False,
                "coverage_verified": False, "physical_verified": False, "machine_ready": False, "writes_files": False,
                "phase": phase, "offset": offset, "step_count": len(selected.steps),
                "next_offset": end if end < len(selected.steps) else None,
                "steps": [step.report(i, source.grid_id, source.boundary_id)
                          for i, step in enumerate(selected.steps[offset:end], offset)]}


def from_source(source, stage, grid, doc_id, revision, setup):
    """Accept only this phase's complete, independently calculated rectangular operand."""
    boundary_id = relief_finishing.boundary_identity(setup)
    if (not isinstance(source, relief_finishing.ReliefSnapshot) or source.scope != relief_finishing.SCOPE
            or source.keepout_witnesses or source.parameters != setup or source.boundary_id != boundary_id
            or (source.document_id, source.revision, source.grid_id) != (doc_id, revision, grid.id)):
        raise WorkbenchError("PREVIEW_MISMATCH", "该阶段不是同一原生网格、原矩形及本道明确刀具所求的精加工来源。")
    if source.plan_hash != relief_finishing.plan_identity(doc_id, revision, grid, source.scope, boundary_id, setup,
                                                            source.steps):
        raise WorkbenchError("PREVIEW_MISMATCH", "该阶段的 S19 实际动作与冻结来源不符。")
    # Passing just one stage is deliberate: the existing generator starts each
    # from zero, and cannot use the other cutter's trajectory as a Z reference.
    process = relief_process.generate(source, (stage,))
    if (not isinstance(process, relief_process.ProcessSnapshot) or process.source is not source
            or len(process.stages) != 1 or process.stages[0].stage != stage):
        raise WorkbenchError("PREVIEW_MISMATCH", "该阶段分层与同一独立刀具、源动作或明确声明不符。")
    relief_process.rectangular_single_stage_layout(process)
    if process.plan_hash != relief_process.plan_identity(source, process.stages, process.steps):
        raise WorkbenchError("PREVIEW_MISMATCH", "该阶段的独立粗精动作与冻结摘要不一致。")
    # The legacy single-stage confirmation token is never returned here.
    return Phase(process, phase_identity(process))


def phase_identity(process):
    return cam.canonical_digest({"schema_version": 1, "scope": SCOPE, "phase": process.stages[0].stage.kind,
                                 "single_stage_digest": process.plan_hash})


def assemble(stock_id, material_id, rough, finish):
    phases = (rough, finish)
    snapshots = tuple(p.snapshot for p in phases)
    if (sum(len(p.steps) for p in snapshots) > relief_process.MAX_STEPS
            or sum(len(p.stages[0].layers) for p in snapshots) > relief_process.MAX_LAYERS):
        raise WorkbenchError("RELIEF_PROCESS_LIMIT", "双刀独立复核超过两阶段合计的层数或动作上限。")
    digest = cam.canonical_digest({"schema_version": 1, "scope": SCOPE, "stock_id": stock_id,
                                  "material_id": material_id, "phases": [phase.report() for phase in phases],
                                  "stock_transition_verified": False, "inter_phase_connection": None})
    return TwoToolPreview(stock_id, material_id, phases, digest)


def require_native_binding(snapshot, grid, spec, document_id, revision):
    """Recheck both declared operands and their full digest before a saved review boundary."""
    stock, material, declarations = parameters(spec)
    if (not isinstance(snapshot, TwoToolPreview) or len(snapshot.phases) != len(declarations)
            or (snapshot.stock_id, snapshot.material_id) != (stock, material)):
        raise WorkbenchError("PREVIEW_MISMATCH", "双刀复核组不属于原毛坯及明确的两道配方。")
    for phase, (setup, stage) in zip(snapshot.phases, declarations, strict=True):
        process = phase.snapshot
        source = process.source
        boundary = relief_finishing.boundary_identity(setup)
        if ((source.document_id, source.revision, source.grid_id) != (document_id, revision, grid.id)
                or source.scope != relief_finishing.SCOPE or source.keepout_witnesses
                or source.parameters != setup or source.boundary_id != boundary
                or len(process.stages) != 1 or process.stages[0].stage != stage
                or source.plan_hash != relief_finishing.plan_identity(document_id, revision, grid,
                    source.scope, boundary, setup, source.steps)
                or process.plan_hash != relief_process.plan_identity(source, process.stages, process.steps)
                or phase.phase_hash != phase_identity(process)):
            raise WorkbenchError("PREVIEW_MISMATCH", f"双刀 {stage.kind} 阶段与原网格、刀具和完整动作摘要不符。")
        relief_process.rectangular_single_stage_layout(process)
    if snapshot.plan_hash != assemble(stock, material, *snapshot.phases).plan_hash:
        raise WorkbenchError("PREVIEW_MISMATCH", "双刀完整分相复核组摘要不符。")
