"""Read-only v20 point histories, with continuous nominal lower hemisphere geometry."""

from dataclasses import dataclass
from fractions import Fraction as F
from math import isqrt

from . import cam, relief_finishing, relief_job, relief_playback, relief_process, relief_rough_ball
from .document import WorkbenchError

SCOPE = "offline_saved_relief_flat_rough_ball_finish_point_playback"
SCHEMA = 1
MAX_POINTS = 32
MAX_CHECKS = 120_000
STOCK_BASIS = "each_phase_independently_from_unmodified_stock_top"
FLAT_MODEL = "conservative_nominal_flat_end_point_samples"
BALL_MODEL = "analytic_nominal_lower_hemisphere_finite_sweep"
_ROOT_BITS = 96


def _sign(value):
    return (value > 0) - (value < 0)


@dataclass(frozen=True, slots=True)
class _Height:
    """An exact base - sqrt(square), kept exact for contacts and ordering."""

    base: F
    square: F = F(0)

    def compare(self, other):
        delta = self.base - other.base
        if not delta:
            return _sign(other.square - self.square)
        if delta < 0:
            return -other.compare(self)
        # Compare delta + sqrt(other.square) with sqrt(self.square). Both
        # sides are nonnegative; only square the second inequality if needed.
        rest = self.square - other.square - delta * delta
        if rest < 0:
            return 1
        return _sign(4 * delta**2 * other.square - rest**2)

    def outward_bounds(self):
        scale = 1 << _ROOT_BITS
        scaled = self.square * scale**2
        n = isqrt(scaled.numerator // scaled.denominator)
        root_lo = F(n, scale)
        root_hi = root_lo if n*n == scaled else F(n+1, scale)
        return relief_finishing._down(self.base-root_hi), relief_finishing._up(self.base-root_lo)


_STOCK = _Height(F(0))


def _sphere_minimum(kind, a, b, x, y, radius):
    """Exact minimum lower sphere height on one verified X cut or vertical approach."""
    remaining = radius**2 - (y-a[1])**2
    if remaining < 0:
        return None
    left, right = sorted((a[0], b[0]))
    if (min(right, max(left, x))-x)**2 > remaining:
        return None
    if kind == "approach":
        # At fixed XY only the final represented tip Z can minimize the surface.
        return _Height(b[2]+radius, remaining-(x-b[0])**2)

    slope = (b[2]-a[2]) / (b[0]-a[0])
    z_at_projection = a[2] + (x-a[0])*slope
    # Lower hemisphere height along the feasible interval is convex.
    # Its unique minimizer in the full disk chord is x - slope*sqrt(D/(1+slope²)).
    # Testing this algebraic coordinate against finite endpoints is exact;
    # otherwise the nearest endpoint along the chord is the minimizer.
    shift_sq = slope**2 * remaining / (1+slope**2)

    def compare_optimum(edge):
        if slope >= 0:
            return _Height(x-edge, shift_sq).compare(_STOCK)
        return -_Height(edge-x, shift_sq).compare(_STOCK)

    if compare_optimum(left) < 0:
        endpoint = left
    elif compare_optimum(right) > 0:
        endpoint = right
    else:
        return _Height(z_at_projection+radius, remaining*(1+slope**2))
    return _Height(z_at_projection+(endpoint-x)*slope+radius, remaining-(endpoint-x)**2)


@dataclass(frozen=True, slots=True)
class _BallPoint:
    z: _Height = _STOCK
    first_contact_action_index: int | None = None
    last_lowering_action_index: int | None = None

    def after_motion(self, z, index):
        if z is None or z.compare(_STOCK) > 0:
            return self
        first = index if self.first_contact_action_index is None else self.first_contact_action_index
        if z.compare(self.z) < 0:
            return _BallPoint(z, first, index)
        return self if first == self.first_contact_action_index else _BallPoint(self.z, first)

    @property
    def status(self):
        return ("lowered" if self.last_lowering_action_index is not None else
                "contact_only" if self.first_contact_action_index is not None else "unreached")


@dataclass(frozen=True, slots=True)
class _Operand:
    operation_id: str
    preview: relief_process.ProcessSnapshot

    @property
    def steps(self):
        return self.preview.steps


@dataclass(frozen=True, slots=True)
class _Sample:
    status: str
    lower: float | None
    upper: float
    first: int | None
    last: int | None

    @classmethod
    def from_point(cls, point):
        lo, hi = point.z.outward_bounds() if isinstance(point, _BallPoint) else (None, point.z_mm)
        return cls(point.status, lo, min(0., hi), point.first_contact_action_index, point.last_lowering_action_index)

    def report(self):
        return {"status": self.status, "nominal_z_lower_mm": self.lower, "nominal_z_upper_mm": self.upper,
                "first_contact_action_index": self.first, "last_lowering_action_index": self.last}


@dataclass(frozen=True, slots=True)
class _Frame:
    index: int
    layer: relief_playback._Layer | None
    samples: tuple[_Sample, ...]

    def summary(self):
        layer = None if self.layer is None else self.layer.layer
        first = None if layer is None else layer.first_step_index
        count = 0 if layer is None else first + layer.step_count
        return {
            "frame_index": self.index,
            "stage_id": None if layer is None else self.layer.stage.stage_id,
            "stage_kind": None if layer is None else self.layer.stage.kind,
            "layer_index": None if layer is None else layer.layer_index,
            "first_action_index": first, "last_action_index": None if layer is None else count-1,
            "completed_action_count": count,
            **{f"{status}_count": sum(sample.status == status for sample in self.samples)
               for status in ("unreached", "contact_only", "lowered")},
            "min_nominal_z_upper_mm": min(sample.upper for sample in self.samples),
            "min_nominal_z_lower_mm": None if self.samples[0].lower is None else min(sample.lower for sample in self.samples),
        }


@dataclass(frozen=True, slots=True)
class _Phase:
    source: relief_rough_ball.RoughPhase | relief_rough_ball.FinishPhase
    frames: tuple[_Frame, ...]
    checks: int
    state_hash: str

    def identity(self):
        data = self.source.report()
        return {"phase": data["phase"], "tool": data["setup"]["tool"], "stage": data["stage"],
                "phase_hash": data["phase_hash"], "source_s19_plan_hash": data["source_plan_hash"],
                "source_s19_boundary_id": data["boundary_id"], "step_count": data["step_count"],
                "safety_z_mm": data["setup"]["safety_z_mm"], "stock_basis": STOCK_BASIS,
                "model": FLAT_MODEL if data["phase"] == "rough" else BALL_MODEL,
                "frame_count": len(self.frames), "candidate_checks": self.checks, "sample_state_sha256": self.state_hash}


@dataclass(frozen=True, slots=True)
class RoughBallPlaybackSnapshot:
    source: relief_job.SavedRoughBallReliefSnapshot
    points_work_mm: tuple[tuple[float, float], ...]
    phases: tuple[_Phase, _Phase]
    playback_hash: str

    def identity(self):
        original = self.source.preview
        data = self.phases[0].source.source
        params = data.parameters
        return {
            "schema_version": SCHEMA, "scope": SCOPE, "units": "mm",
            "document_id": data.document_id, "revision": data.revision,
            "operation_id": self.source.operation_id, "grid_id": data.grid_id,
            "stock_id": original.stock_id, "material_id": original.material_id, "work_frame": params["frame"],
            "stock_thickness_mm": params["stock_thickness_mm"], "source_scope": self.source.scope,
            "source_plan_hash": self.source.plan_hash, "preview_plan_hash": original.plan_hash,
            "playback_hash": self.playback_hash, "phase_order": list(relief_rough_ball.PHASES),
            "sampling": {"domain": "closed_outer_rectangle", "bounds_work_mm": params["bounds_work_mm"],
                         "points_work_mm": [list(point) for point in self.points_work_mm],
                         "point_count": len(self.points_work_mm)},
            "stock_basis": STOCK_BASIS, "inter_phase_connection": None, "tool_change_planned": False,
            "stock_transition_verified": False, "coverage_verified": False, "physical_verified": False,
            "machine_ready": False, "writes_files": False, "supports_export": False, "can_write_eng": False,
            "candidate_checks": sum(phase.checks for phase in self.phases),
        }

    def summary(self):
        return self.identity() | {"phases": [phase.identity() | {"frames": [frame.summary() for frame in phase.frames]}
                                             for phase in self.phases]}

    def page(self, phase, frame_index, offset, limit):
        return self._frame_report(phase, frame_index, offset, limit)

    def require_frozen_page(self, page, phase, frame_index, offset, limit):
        if type(page) is not dict or page != self._frame_report(phase, frame_index, offset, limit):
            raise WorkbenchError("PREVIEW_MISMATCH", "样点或动作页与本次冻结的 v20 相、层与路径不符。")

    def _frame_report(self, phase, frame_index, offset, limit):
        selected = self.phases[relief_rough_ball.PHASES.index(phase)]
        if not 0 <= frame_index < len(selected.frames) or not 0 <= offset <= len(self.points_work_mm):
            raise WorkbenchError("INVALID_ARGUMENT", "帧序号或样点偏移超出明确所选相。")
        frame = selected.frames[frame_index]
        end = offset + limit
        rows, cited = [], set()
        for i, sample in enumerate(frame.samples[offset:end], offset):
            rows.append({"index": i, "xy_mm": list(self.points_work_mm[i]), **sample.report()})
            cited.update(index for index in (sample.first, sample.last) if index is not None)
        # Keep the real S20/19 action (including contact motion and true XYZ).
        actions = [selected.source.rows(index, 1)[0] for index in sorted(cited)]
        return self.identity() | {"phase": phase, "phases": [p.identity() for p in self.phases],
                                 "frame": frame.summary(), "offset": offset, "samples": rows,
                                 "next_offset": end if end < len(frame.samples) else None, "cited_actions": actions}


def _ball_frames(layers, points, radius):
    states = [_BallPoint() for _ in points]
    frames = [_Frame(0, None, tuple(map(_Sample.from_point, states)))]
    for layer in layers:
        for index, (kind, a, b) in enumerate(layer.motions, layer.layer.first_step_index):
            if kind in ("approach", "cut"):
                for i, (x, y) in enumerate(points):
                    states[i] = states[i].after_motion(_sphere_minimum(kind, a, b, x, y, radius), index)
        frames.append(_Frame(len(frames), layer, tuple(map(_Sample.from_point, states))))
    return tuple(frames)


def _phase(source, frames, checks):
    digest = cam.canonical_digest([frame.summary() | {"samples": [point.report() for point in frame.samples]}
                                  for frame in frames])
    return _Phase(source, frames, checks, digest)


@dataclass(frozen=True, slots=True)
class _CheckedSources:
    bounds: tuple[float, ...]
    radii: tuple[F, F]
    models: tuple[relief_process.ProcessSnapshot, relief_process.ProcessSnapshot]
    layers: tuple[tuple, tuple]


def validate_source_actions(saved):
    """Validate both original independent v20 action inventories; no point model is run."""
    if (type(saved) is not relief_job.SavedRoughBallReliefSnapshot or saved.scope != relief_job.ROUGH_BALL_SAVED_SCOPE
            or type(saved.preview) is not relief_rough_ball.RoughBallReview or len(saved.preview.operands) != 2):
        raise WorkbenchError("PREVIEW_MISMATCH", "仅复核完整当前 v20 已存两相。")
    rough, finish = saved.preview.operands
    if (type(rough) is not relief_rough_ball.RoughPhase or type(finish) is not relief_rough_ball.FinishPhase):
        raise WorkbenchError("PREVIEW_MISMATCH", "必须有原平底粗相与球刀精相，不能互换或代替。")
    if (rough.count + finish.count > relief_process.MAX_STEPS
            or len(rough.stage.layers) + len(finish.stage.layers) > relief_process.MAX_LAYERS):
        raise WorkbenchError("RELIEF_PLAYBACK_LIMIT", "两相合计动作或层数超限。")
    rough_operand = _Operand(saved.operation_id, rough.process)
    bounds, work, radius, bottom, safe = relief_playback._stock(rough_operand)
    rough_layers = relief_playback._validate(rough_operand, work, radius, bottom, safe)
    # A validation-only view of the actual ball-tip lines checks the same
    # finite XY footprints, bounds and safe planes, never a flat material model.
    data, stage = finish.source.parameters, finish.stage.stage
    checked = relief_process.ProcessSnapshot(finish.source, finish.phase_hash, (finish.stage,), tuple(
        relief_process.ProcessStep(line, stage, 0) for line in finish.ball.steps))
    ball_radius, ball_safe = F(data["tool"]["diameter_mm"])/2, F(data["safety_z_mm"])
    ball_layers = relief_playback._validate(_Operand(saved.operation_id, checked), work, ball_radius, bottom, ball_safe)
    return _CheckedSources(bounds, (radius, ball_radius), (rough.process, checked), (rough_layers, ball_layers))


def build(saved, points):
    """Consume only the current v20 native bound source. No alternate path is planned."""
    if not 1 <= len(points) <= MAX_POINTS:
        raise WorkbenchError("PREVIEW_MISMATCH", "仅复核明确工件 XY 样点。")
    checked = validate_source_actions(saved)
    rough, finish = saved.preview.operands
    radius, ball_radius = checked.radii
    rough_layers, ball_layers = checked.layers
    evaluated = relief_playback.explicit_point_domain(points, checked.bounds)
    rough_checks = relief_playback._explicit_work(rough_layers, len(points))
    ball_checks = relief_playback._explicit_work(ball_layers, len(points))
    if rough_checks + ball_checks > MAX_CHECKS:
        raise WorkbenchError("RELIEF_PLAYBACK_LIMIT", "两相合计的有限动作与样点检查超过上限。")
    flat = relief_playback._explicit_frames(rough_layers, [relief_playback.PointState() for _ in points],
        tuple((i, *xy) for i, xy in enumerate(evaluated)), radius, relief_playback.Frame)
    flat_frames = tuple(_Frame(frame.frame_index, layer, tuple(map(_Sample.from_point, frame.points)))
                        for frame, layer in zip(flat, (None, *rough_layers), strict=True))
    phases = (_phase(rough, flat_frames, rough_checks),
              _phase(finish, _ball_frames(ball_layers, evaluated, ball_radius), ball_checks))
    digest = cam.canonical_digest({"schema_version": SCHEMA, "scope": SCOPE, "stock_basis": STOCK_BASIS,
                                  "source_plan_hash": saved.plan_hash, "preview_plan_hash": saved.preview.plan_hash,
                                  "points_work_mm": points, "phases": [phase.identity() for phase in phases]})
    return RoughBallPlaybackSnapshot(saved, points, phases, digest)
