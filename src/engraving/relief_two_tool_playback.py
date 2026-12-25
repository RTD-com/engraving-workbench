"""Independent nominal point histories of the two current v17 operands."""

from dataclasses import dataclass

from . import cam, relief_finishing, relief_job, relief_playback, relief_process, relief_two_tools
from .document import WorkbenchError
from .relief_playback import Frame, PointState

SCOPE = "offline_saved_relief_two_tool_point_playback"
SCHEMA = 1
MAX_POINTS = 64
MODEL = "conservative_nominal_flat_end_point_samples"
STOCK_BASIS = "each_phase_independently_from_unmodified_stock_top"


@dataclass(frozen=True, slots=True)
class _PhaseOperand:
    operation_id: str
    origin: relief_two_tools.Phase

    @property
    def preview(self):
        return self.origin.snapshot

    @property
    def steps(self):
        return self.preview.steps


@dataclass(frozen=True, slots=True)
class _PhasePlayback:
    source: _PhaseOperand
    frames: tuple[Frame, ...]
    source_action_indices: tuple[int | None, ...]
    sample_state_sha256: str
    candidate_checks: int

    def identity(self):
        origin = self.source.origin.report()
        return {
            "phase": origin["phase"], "tool": origin["setup"]["tool"], "stage": origin["stage"],
            "phase_hash": origin["phase_hash"], "source_s19_plan_hash": origin["s19_source_hash"],
            "step_count": origin["step_count"], "safety_z_mm": origin["setup"]["safety_z_mm"],
            "stock_basis": STOCK_BASIS, "frame_count": len(self.frames),
            "candidate_checks": self.candidate_checks, "sample_state_sha256": self.sample_state_sha256,
        }

    def summary(self):
        return self.identity() | {"frames": [frame.report() for frame in self.frames]}


@dataclass(frozen=True, slots=True)
class TwoToolPlaybackSnapshot:
    source: relief_job.SavedTwoToolReliefSnapshot
    points_work_mm: tuple[tuple[float, float], ...]
    phases: tuple[_PhasePlayback, _PhasePlayback]
    playback_hash: str

    def identity(self):
        original = self.source.preview
        grid = self.phases[0].source.preview.source
        params = grid.parameters
        return {
            "schema_version": SCHEMA, "scope": SCOPE, "units": "mm",
            "document_id": grid.document_id, "revision": grid.revision,
            "operation_id": self.source.operation_id, "grid_id": grid.grid_id, "boundary_id": grid.boundary_id,
            "stock_id": original.stock_id, "material_id": original.material_id, "work_frame": params["frame"],
            "stock_thickness_mm": params["stock_thickness_mm"], "source_scope": relief_job.TWO_TOOL_SAVED_SCOPE,
            "source_plan_hash": self.source.plan_hash, "preview_plan_hash": original.plan_hash,
            "playback_hash": self.playback_hash, "phase_order": list(relief_two_tools.PHASES),
            "sampling": {"domain": "closed_outer_rectangle", "bounds_work_mm": params["bounds_work_mm"],
                         "points_work_mm": [list(point) for point in self.points_work_mm],
                         "point_count": len(self.points_work_mm)},
            "model": MODEL, "stock_basis": STOCK_BASIS,
            "inter_phase_connection": None, "tool_change_planned": False, "stock_transition_verified": False,
            "coverage_verified": False, "physical_verified": False, "machine_ready": False, "writes_files": False,
            "candidate_checks": sum(phase.candidate_checks for phase in self.phases),
        }

    def summary(self):
        return self.identity() | {"phases": [phase.summary() for phase in self.phases]}

    def page(self, phase, frame_index, offset, limit):
        return self._frame_report(phase, frame_index, offset, limit)

    def require_frozen_page(self, page, phase, frame_index, offset, limit):
        """Recheck a page projection before painting; no paths or points are recomputed."""
        if type(page) is not dict or page != self._frame_report(phase, frame_index, offset, limit):
            raise WorkbenchError("PREVIEW_MISMATCH", "双刀样点页与本次冻结的阶段、名义 Z 或动作来源不符。")

    def _frame_report(self, phase, frame_index, offset, limit):
        selected = self.phases[relief_two_tools.PHASES.index(phase)]
        if frame_index >= len(selected.frames) or offset > len(self.points_work_mm):
            raise WorkbenchError("INVALID_ARGUMENT", "帧序号或点偏移超出所选独立阶段。")
        page = relief_playback._explicit_page(selected.source, selected.frames[frame_index], self.points_work_mm,
                                              selected.source_action_indices, offset, limit)
        return self.identity() | {"phase": phase, "phases": [p.identity() for p in self.phases]} | page


def _prepare(operand, point_count):
    _, work, radius, bottom, safe = relief_playback._stock(operand)
    layers = relief_playback._validate(operand, work, radius, bottom, safe)
    layout = relief_process.rectangular_single_stage_layout(operand.preview)
    references = relief_playback._explicit_source_indices(layers, layout)
    checks = relief_playback._explicit_work(layers, point_count)
    return layers, radius, references, checks


def _evaluate(operand, prepared, positions):
    layers, radius, references, checks = prepared
    # A fresh frame 0 and fresh point states for *each* phase. No end state
    # from the rough tool enters this call for the finish tool.
    states = [PointState() for _ in positions]
    frames = relief_playback._explicit_frames(layers, states, positions, radius, Frame)
    return _PhasePlayback(operand, frames, references, relief_playback._masked_state_digest(frames), checks)


def build(saved, points):
    """Accept a fully bound v17 source and finish *both* safe, bounded reads."""
    if (not isinstance(saved, relief_job.SavedTwoToolReliefSnapshot)
            or not isinstance(saved.preview, relief_two_tools.TwoToolPreview)
            or len(saved.preview.phases) != len(relief_two_tools.PHASES)
            or not 1 <= len(points) <= MAX_POINTS):
        raise WorkbenchError("PREVIEW_MISMATCH", "双刀样点需要同一完整已存双刀复核组及明确坐标。")
    rough, finish = tuple(_PhaseOperand(saved.operation_id, origin) for origin in saved.preview.phases)
    if (len(rough.steps) + len(finish.steps) > relief_process.MAX_STEPS
            or sum(len(stage.layers) for operand in (rough, finish) for stage in operand.preview.stages)
            > relief_process.MAX_LAYERS):
        raise WorkbenchError("RELIEF_PLAYBACK_LIMIT", "两相合计的动作数量或层数超过上限。")
    grid = rough.preview.source
    params = grid.parameters
    for operand, kind in zip((rough, finish), relief_two_tools.PHASES, strict=True):
        source = operand.preview.source
        if (source.scope != relief_finishing.SCOPE or source.keepout_witnesses
                or (source.document_id, source.revision, source.grid_id, source.boundary_id)
                != (grid.document_id, grid.revision, grid.grid_id, grid.boundary_id)
                or any(source.parameters[key] != params[key]
                       for key in ("units", "bounds_work_mm", "stock_thickness_mm", "frame"))
                or len(operand.preview.stages) != 1 or operand.preview.stages[0].stage.kind != kind):
            raise WorkbenchError("PREVIEW_MISMATCH", "双刀样点需要同一原矩形和工件系的真实粗、精独立动作。")
    positions = tuple((i, *xy) for i, xy in enumerate(relief_playback.explicit_point_domain(
        points, params["bounds_work_mm"])))
    first = _prepare(rough, len(positions))
    second = _prepare(finish, len(positions))
    if first[-1] + second[-1] > relief_playback.MAX_POINT_TESTS:
        raise WorkbenchError("RELIEF_PLAYBACK_LIMIT", "两相合计的样点候选检查超过上限，请减少明确样点。")
    phases = (_evaluate(rough, first, positions), _evaluate(finish, second, positions))
    digest = cam.canonical_digest({"schema_version": SCHEMA, "scope": SCOPE, "stock_basis": STOCK_BASIS,
                                   "source_plan_hash": saved.plan_hash, "preview_plan_hash": saved.preview.plan_hash,
                                   "points_work_mm": points,
                                   "phases": [phase.summary() | {"source_s19_indices": phase.source_action_indices}
                                              for phase in phases]})
    return TwoToolPlaybackSnapshot(saved, points, phases, digest)
