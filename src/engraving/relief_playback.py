"""Bounded nominal point playback of a saved S20 relief recipe, never device simulation."""

from bisect import bisect_left, bisect_right
from dataclasses import dataclass
from fractions import Fraction as F
from hashlib import sha256
from math import ceil, isfinite, isqrt
from struct import Struct
from typing import Protocol

from . import cam, relief_finishing, relief_keepout, relief_process
from .document import WorkbenchError
from .relief_job import KEEP_OUT_SAVED_SCOPE, L_SAVED_SCOPE, SAVED_SCOPE, SavedReliefSnapshot

SCOPE = "offline_saved_relief_point_playback"
EXPLICIT_SCOPE = "offline_saved_relief_explicit_point_playback"
EXPLICIT_DOMAIN = "closed_outer_rectangle"
EXPLICIT_STOCK_BASIS = "cumulative_same_tool_from_stock_top"
L_SCOPE = "offline_saved_relief_l_boundary_point_playback"
L_DOMAIN = "outer_rectangle_minus_closed_corner"
KEEP_OUT_SCOPE = "offline_saved_relief_rectangular_keepout_point_playback"
KEEP_OUT_DOMAIN = "outer_rectangle_minus_closed_keepout"
MAX_KEEP_OUT_POINTS = 64
MAX_EXPLICIT_POINTS = 64
SCHEMA = 1
MAX_POINTS = 4096
MAX_POINT_TESTS = 600_000
_MAX_LAYER_FRAMES = relief_process.MAX_LAYERS
_ROOT_BITS = 48
_SAMPLE_STATE = Struct("<dii")  # Work Z and first/last action; -2/-2 reserved for an excluded point.
type ExactXYZ = tuple[F, F, F]


class _PlaybackOperand(Protocol):
    @property
    def operation_id(self) -> str: ...

    @property
    def preview(self) -> relief_process.ProcessSnapshot: ...

    @property
    def steps(self) -> tuple[relief_process.ProcessStep, ...]: ...


@dataclass(frozen=True, slots=True)
class _Layer:
    stage: relief_process.Stage
    layer: relief_process.Layer
    motions: tuple[tuple[str, ExactXYZ, ExactXYZ], ...]


@dataclass(frozen=True, slots=True)
class PointState:
    z_mm: float = 0.
    first_contact_action_index: int | None = None
    last_lowering_action_index: int | None = None

    @property
    def status(self):
        return ("lowered" if self.z_mm < 0 else "contact_only"
                if self.first_contact_action_index is not None else "unreached")

    def after_contact(self, depth, action_index):
        contact = action_index if self.first_contact_action_index is None else self.first_contact_action_index
        z = relief_finishing._up(depth)
        if z < self.z_mm:
            return PointState(z, contact, action_index)
        if self.first_contact_action_index is None:
            return PointState(self.z_mm, contact, self.last_lowering_action_index)
        return self

    def report(self, index, x_axis, y_axis):
        return {**_sample_position(index, x_axis, y_axis), "z_mm": self.z_mm,
                "status": self.status,
                "first_contact_action_index": self.first_contact_action_index,
                "last_lowering_action_index": self.last_lowering_action_index}


def _sample_position(index, x_axis, y_axis):
    iy, ix = divmod(index, len(x_axis))
    return {"index": index, "x_index": ix, "y_index": iy, "xy_mm": [float(x_axis[ix]), float(y_axis[iy])]}


@dataclass(frozen=True, slots=True)
class _ExcludedPoint:
    """An addressable sampling slot with no initial or later stock state."""

    status: str

    def report(self, index, x_axis, y_axis):
        return {**_sample_position(index, x_axis, y_axis), "z_mm": None, "status": self.status,
                "first_contact_action_index": None, "last_lowering_action_index": None}


_EXCLUDED = _ExcludedPoint("excluded_cutout")
_KEEPOUT_EXCLUDED = _ExcludedPoint("excluded_keepout")


@dataclass(frozen=True, slots=True)
class Frame:
    frame_index: int
    stage_id: str | None
    stage_kind: str | None
    layer_index: int | None
    first_action_index: int | None
    last_action_index: int | None
    points: tuple[PointState | _ExcludedPoint, ...]

    def report(self):
        return self._report(self.points)

    def _report(self, evaluated):
        lowered = sum(point.z_mm < 0 for point in evaluated)
        contact = sum(point.first_contact_action_index is not None for point in evaluated)
        return {"frame_index": self.frame_index, "stage_id": self.stage_id, "stage_kind": self.stage_kind,
                "layer_index": self.layer_index, "first_action_index": self.first_action_index,
                "last_action_index": self.last_action_index,
                "completed_action_count": 0 if self.last_action_index is None else self.last_action_index + 1,
                "unreached_count": len(evaluated) - contact, "contact_only_count": contact - lowered,
                "lowered_count": lowered, "min_z_mm": min((point.z_mm for point in evaluated), default=None)}


@dataclass(frozen=True, slots=True)
class _MaskedFrame(Frame):
    def report(self):
        evaluated = tuple(p for p in self.points if isinstance(p, PointState))
        return self._report(evaluated) | {"evaluated_count": len(evaluated),
                                         "excluded_count": len(self.points) - len(evaluated)}


@dataclass(frozen=True, slots=True)
class PlaybackFrames:
    playback_hash: str
    spacing: tuple[float, float]
    bounds: tuple[float, float, float, float]
    x_axis: tuple[F, ...]
    y_axis: tuple[F, ...]
    frames: tuple[Frame, ...]
    candidate_checks: int

    def sampling(self):
        return {"sample_spacing_mm": list(self.spacing), "bounds_work_mm": list(self.bounds),
                "shape": [len(self.x_axis), len(self.y_axis)], "point_count": len(self.x_axis) * len(self.y_axis)}

    def summary(self):
        return self.identity() | {"frames": [frame.report() for frame in self.frames],
                                  "candidate_checks": self.candidate_checks}

    def page(self, frame_index: int, offset: int, limit: int):
        frame = self.frames[frame_index]
        end = offset + limit
        return self.identity() | {"frame": frame.report(), "offset": offset,
                                  "next_offset": end if end < len(frame.points) else None,
                                  "samples": [point.report(i, self.x_axis, self.y_axis)
                                              for i, point in enumerate(frame.points[offset:end], offset)]}


@dataclass(frozen=True, slots=True)
class PlaybackSnapshot(PlaybackFrames):
    source: SavedReliefSnapshot

    def identity(self):
        grid = self.source.preview.source
        params = grid.parameters
        return {"schema_version": SCHEMA, "scope": SCOPE, "units": "mm",
                "document_id": grid.document_id, "revision": grid.revision,
                "operation_id": self.source.operation_id, "grid_id": grid.grid_id, "boundary_id": grid.boundary_id,
                "source_plan_hash": self.source.plan_hash, "playback_hash": self.playback_hash,
                "work_frame": params["frame"], "tool": params["tool"], "stock_thickness_mm": params["stock_thickness_mm"],
                "safety_z_mm": params["safety_z_mm"], "model": "conservative_nominal_flat_end_point_samples",
                "coverage_verified": False, "physical_verified": False, "frame_count": len(self.frames),
                "sampling": self.sampling()}


@dataclass(frozen=True, slots=True)
class LPlaybackSnapshot(PlaybackSnapshot):
    corner: tuple[float, float, float, float]
    sample_state_sha256: str

    def identity(self):
        sampling = self.sampling()
        masked = sum(point is _EXCLUDED for point in self.frames[0].points)
        sampling.update(domain=L_DOMAIN, evaluated_point_count=sampling["point_count"] - masked,
                        excluded_point_count=masked)
        return PlaybackSnapshot.identity(self) | {"scope": L_SCOPE, "sampling": sampling,
                                                  "source_scope": self.source.scope,
                                                  "corner_cutout_work_mm": list(self.corner),
                                                  "sample_state_sha256": self.sample_state_sha256}


@dataclass(frozen=True, slots=True)
class KeepoutPlaybackSnapshot:
    playback_hash: str
    source: SavedReliefSnapshot
    points_work_mm: tuple[tuple[float, float], ...]
    keepout: tuple[float, float, float, float]
    frames: tuple[_MaskedFrame, ...]
    source_action_indices: tuple[int | None, ...]
    sample_state_sha256: str
    candidate_checks: int

    @property
    def bounds(self):
        return tuple(self.source.preview.source.parameters["bounds_work_mm"])

    def identity(self):
        source = self.source.preview.source
        excluded = sum(point is _KEEPOUT_EXCLUDED for point in self.frames[0].points)
        return {"schema_version": SCHEMA, "scope": KEEP_OUT_SCOPE, "units": "mm",
                "document_id": source.document_id, "revision": source.revision,
                "operation_id": self.source.operation_id, "grid_id": source.grid_id, "boundary_id": source.boundary_id,
                "source_scope": self.source.scope, "source_plan_hash": self.source.plan_hash,
                "preview_plan_hash": self.source.preview.plan_hash, "source_s19_plan_hash": source.plan_hash,
                "playback_hash": self.playback_hash, "sample_state_sha256": self.sample_state_sha256,
                "tool": source.parameters["tool"], "work_frame": source.parameters["frame"],
                "stock_thickness_mm": source.parameters["stock_thickness_mm"],
                "safety_z_mm": source.parameters["safety_z_mm"], "keepout_work_mm": list(self.keepout),
                "sampling": {"domain": KEEP_OUT_DOMAIN, "bounds_work_mm": source.parameters["bounds_work_mm"],
                             "points_work_mm": [list(point) for point in self.points_work_mm],
                             "point_count": len(self.points_work_mm), "excluded_point_count": excluded,
                             "evaluated_point_count": len(self.points_work_mm) - excluded},
                "model": "conservative_nominal_flat_end_point_samples", "frame_count": len(self.frames),
                "coverage_verified": False, "physical_verified": False, "machine_ready": False, "writes_files": False}

    def summary(self):
        return self.identity() | {"frames": [frame.report() for frame in self.frames],
                                  "candidate_checks": self.candidate_checks}

    def page(self, frame_index, offset, limit):
        return self.identity() | _explicit_page(self.source, self.frames[frame_index], self.points_work_mm,
                                                self.source_action_indices, offset, limit)


@dataclass(frozen=True, slots=True)
class ExplicitPlaybackSnapshot:
    playback_hash: str
    source: SavedReliefSnapshot
    points_work_mm: tuple[tuple[float, float], ...]
    frames: tuple[Frame, ...]
    source_action_indices: tuple[int | None, ...]
    sample_state_sha256: str
    candidate_checks: int

    @property
    def bounds(self):
        return tuple(self.source.preview.source.parameters["bounds_work_mm"])

    def identity(self):
        original = self.source.preview.source
        params = original.parameters
        return {"schema_version": SCHEMA, "scope": EXPLICIT_SCOPE, "units": "mm",
                "document_id": original.document_id, "revision": original.revision,
                "operation_id": self.source.operation_id, "grid_id": original.grid_id, "boundary_id": original.boundary_id,
                "source_scope": self.source.scope, "source_plan_hash": self.source.plan_hash,
                "preview_plan_hash": self.source.preview.plan_hash, "source_s19_plan_hash": original.plan_hash,
                "playback_hash": self.playback_hash, "sample_state_sha256": self.sample_state_sha256,
                "work_frame": params["frame"], "tool": params["tool"], "stock_thickness_mm": params["stock_thickness_mm"],
                "safety_z_mm": params["safety_z_mm"], "stock_basis": EXPLICIT_STOCK_BASIS,
                "sampling": {"domain": EXPLICIT_DOMAIN, "bounds_work_mm": params["bounds_work_mm"],
                             "points_work_mm": [list(point) for point in self.points_work_mm],
                             "point_count": len(self.points_work_mm)},
                "model": "conservative_nominal_flat_end_point_samples", "frame_count": len(self.frames),
                "coverage_verified": False, "physical_verified": False, "machine_ready": False, "writes_files": False}

    def summary(self):
        return self.identity() | {"stages": [stage.report() for stage in self.source.preview.stages],
                                  "frames": [frame.report() for frame in self.frames],
                                  "candidate_checks": self.candidate_checks}

    def page(self, frame_index, offset, limit):
        return self.identity() | _explicit_page(self.source, self.frames[frame_index], self.points_work_mm,
                                                self.source_action_indices, offset, limit)


def _explicit_page(source: _PlaybackOperand, frame, positions, source_action_indices, offset, limit):
    end = offset + limit
    samples, cited = [], set()
    for i, point in enumerate(frame.points[offset:end], offset):
        if isinstance(point, _ExcludedPoint):
            status, z, first, last = point.status, None, None, None
        else:
            status, z = point.status, point.z_mm
            first, last = point.first_contact_action_index, point.last_lowering_action_index
            cited.update(index for index in (first, last) if index is not None)
        samples.append({"index": i, "xy_mm": list(positions[i]), "z_mm": z, "status": status,
                        "first_contact_action_index": first, "last_lowering_action_index": last})
    finishing = source.preview.source
    actions = [source.steps[index].report(index, finishing.grid_id, finishing.boundary_id)
               | {"source_s19_action_index": source_action_indices[index]} for index in sorted(cited)]
    return {"frame": frame.report(), "offset": offset, "next_offset": end if end < len(frame.points) else None,
            "samples": samples, "cited_actions": actions}


def _closed_cutout_mask(x_axis, y_axis, closed_cutout):
    a, b, c, d = closed_cutout
    return tuple(a <= x <= c and b <= y <= d for y in y_axis for x in x_axis)


def parameters(spec, *, error_code="INVALID_RELIEF_PLAYBACK_SETUP"):
    try:
        if type(spec) is not dict or spec.keys() != {"sample_spacing_mm"}:
            raise ValueError("请明确声明唯一的采样参数 sample_spacing_mm。")
        spacings = spec["sample_spacing_mm"]
        if type(spacings) is not list or len(spacings) != 2:
            raise ValueError("采样步距须分别明确 X、Y 两个毫米值。")
        sx, sy = map(relief_finishing._bounded, spacings)
        if not sx > 0 or not sy > 0:
            raise ValueError("采样步距须为正数。")
    except (ValueError, TypeError, OverflowError) as error:
        raise WorkbenchError(error_code, str(error)) from error
    return sx, sy


def _xyz(raw):
    if (type(raw) not in (list, tuple) or len(raw) != 3
            or any(type(value) not in (float, int) for value in raw)):
        raise ValueError
    try:
        if not all(isfinite(value) for value in raw):
            raise ValueError
    except OverflowError as error:
        raise ValueError from error
    return tuple(map(F, raw))


@dataclass(frozen=True, slots=True)
class PlaybackLocation:
    operation_id: str
    stage_id: str | None
    layer_index: int | None
    action_index: int | None
    start_mm: tuple[float, float, float] | None
    end_mm: tuple[float, float, float] | None
    path_ref: tuple[int, int] | None = None


class PlaybackError(WorkbenchError):
    """Keep the established readable error and give viewers typed provenance."""

    def __init__(self, code: str, message: str, location: PlaybackLocation, reason: str):
        super().__init__(code, message)
        self.location = location
        self.reason = reason


def _locate(raw):
    try:
        return tuple(map(float, _xyz(raw)))
    except ValueError:
        return None


def _path_error(saved, stage, layer, index, raw, reason, *, code="INVALID_RELIEF_PLAYBACK_PATH"):
    stage_id = None if stage is None else stage.stage_id
    a, b = (None, None) if raw is None else map(_locate, raw)
    location = PlaybackLocation(saved.operation_id, stage_id, layer, index, a, b)
    return PlaybackError(code, f"工序 {saved.operation_id} · 阶段 {stage_id or '未知'} · 层 {layer} · 动作 {index}"
                         f" · 工件 XYZ {raw}：{reason}", location, reason)


def _validate(saved: _PlaybackOperand, bounds, radius, bottom, safe, *,
              closed_cutout=None, closed_keepout=None) -> tuple[_Layer, ...]:
    """Check every finite segment, its actual work frame and routing before playback."""
    steps = saved.steps
    if not 1 <= len(steps) <= relief_process.MAX_STEPS:
        raise _path_error(saved, None, None, None, None, "保存动作数无效。")
    left, low, right, high = bounds
    groups = []
    expected_index = 0
    previous = None
    active_row = None
    cut = False
    seen_kinds, seen_ids = [], set()
    for stage_plan in saved.preview.stages:
        stage = stage_plan.stage
        if (type(stage.stage_id) is not str or not stage.stage_id or stage.stage_id in seen_ids
                or stage.kind not in ("rough", "finish") or stage.kind in seen_kinds
                or (seen_kinds and stage.kind != "finish")):
            raise _path_error(saved, stage, None, expected_index, None, "不支持的阶段类型或顺序。")
        seen_kinds.append(stage.kind)
        seen_ids.add(stage.stage_id)
        if type(stage.enabled) is not bool or stage.enabled != bool(stage_plan.layers):
            raise _path_error(saved, stage, None, expected_index, None, "启停状态与实际层列表不连贯。")
        for layer_index, layer in enumerate(stage_plan.layers):
            if any(type(value) is not int for value in (layer.first_step_index, layer.step_count, layer.layer_index)):
                raise _path_error(saved, stage, layer_index, expected_index, None, "层号、起始动作或动作数量无效。")
            start = layer.first_step_index
            end = start + layer.step_count
            if (start != expected_index or layer.layer_index != layer_index
                    or layer.step_count <= 0 or end > len(steps) or len(groups) >= _MAX_LAYER_FRAMES):
                raise _path_error(saved, stage, layer_index, expected_index, None, "层号或动作索引范围不连贯/超限。")
            motions = []
            for index in range(start, end):
                step = steps[index]
                line = step.line
                raw = (line.start_mm, line.end_mm)
                def reject(message):
                    raise _path_error(saved, stage, layer_index, index, raw, message)
                if step.stage != stage or step.layer_index != layer_index:
                    reject("动作的实际阶段或层号不匹配。")
                if (type(line.row_index) is not int or line.row_index < 0
                        or (line.motion == "cut" and (type(line.span_index) is not int or line.span_index < 0))):
                    reject("已保存动作的行或切段标识无效。")
                try:
                    a, b = map(_xyz, raw)
                except ValueError:
                    reject("动作不是有限、可表示的工件三维坐标。")
                if ((previous is not None and a != previous) or (index == start and a[2] != safe)):
                    reject("路径不相接或未在虚拟安全平面开始该层。")
                for x, y, _ in (a, b):
                    if not left + radius <= x <= right - radius or not low + radius <= y <= high - radius:
                        reject("完整平底圆盘扫掠越过工件矩形。")
                kind = line.motion
                if kind == "connect":
                    if active_row is not None or not a[2] == b[2] == safe or a[:2] == b[:2]:
                        reject("空移必须是工件 XY 上的虚拟安全平面横移。")
                elif kind == "approach":
                    if active_row is not None or a[:2] != b[:2] or a[2] != safe or not bottom <= b[2] <= 0:
                        reject("垂直进入必须从安全平面落在料顶及料底之间。")
                    active_row, cut = line.row_index, False
                elif kind == "cut":
                    if (active_row is None or active_row != line.row_index or a[1] != b[1] or a[0] == b[0]
                            or not (bottom <= a[2] <= 0 and bottom <= b[2] <= 0)):
                        reject("仅支持同一行内的 X 向切段，且全段不能破料底或超出料顶。")
                    cut = True
                elif kind == "retract":
                    if (not cut or active_row != line.row_index or a[:2] != b[:2] or b[2] != safe
                            or not bottom <= a[2] <= 0):
                        reject("抬刀必须从已完成切段同一 XY 垂直回到虚拟安全平面。")
                    active_row, cut = None, False
                else:
                    reject("含不支持的动作；不能当作切削或空移。")
                if closed_cutout is not None and kind in ("approach", "cut"):
                    x, u = sorted((a[0], b[0]))
                    # Approach is a stationary disk in XY. A straight cut's
                    # entire disk sweep fits the same verified S19 rectangle.
                    try:
                        relief_finishing._l_swept_box((x, x), (u, u), (a[1], a[1]), radius, bounds, closed_cutout)
                    except WorkbenchError:
                        reject("完整入刀或切削扫掠不能进入或接触 L 工件的闭缺角或外边。")
                if closed_keepout is not None and kind in ("approach", "cut"):
                    x, u = sorted((a[0], b[0]))
                    try:
                        relief_keepout._sweep((x, x), (u, u), (a[1], a[1]), radius, bounds, closed_keepout)
                    except WorkbenchError:
                        reject("完整入刀或切削扫掠不能进入或接触原闭保留框或外边。")
                previous = b
                motions.append((kind, a, b))
            if active_row is not None or previous[2] != safe:
                raise _path_error(saved, stage, layer_index, end - 1, raw, "该层未在虚拟安全平面结束。")
            groups.append(_Layer(stage, layer, tuple(motions)))
            expected_index = end
    if expected_index != len(steps) or not groups:
        raise _path_error(saved, None, None, expected_index, None, "有动作未归入完整的已启用层。")
    return tuple(groups)


def _centers(low: F, high: F, count: int, spacing: F) -> tuple[F, ...]:
    # Use the actual published float centers for exact reachability. Never
    # claim another point was reached because its XY rounded into the disk.
    centers = tuple(F(float(low + (high - low) * F(2 * i + 1, 2 * count))) for i in range(count))
    if (not low < centers[0] <= centers[-1] < high
            or any(not 0 < b - a <= spacing for a, b in zip(centers, centers[1:]))):
        raise WorkbenchError("RELIEF_PLAYBACK_PRECISION", "工作坐标无法表示等分采样中心或明确的采样间距。")
    return centers


def _root_below(square: F) -> F:
    scale = 1 << _ROOT_BITS
    return F(isqrt((square.numerator << (2 * _ROOT_BITS)) // square.denominator), scale)


def _covered_depth(kind, a, b, x, y, rr):
    remaining = rr - (y - a[1]) ** 2
    if remaining < 0:
        return None
    if kind == "approach":
        return b[2] if (x - b[0]) ** 2 <= remaining else None

    left, right = sorted((a[0], b[0]))
    nearest = min(right, max(left, x))
    if (nearest - x) ** 2 > remaining:
        return None
    if a[2] == b[2]:
        return a[2]
    slope = (b[2] - a[2]) / (b[0] - a[0])
    end = left if slope > 0 else right
    if (end - x) ** 2 <= remaining:
        at = end
    else:
        inner_radius = _root_below(remaining)
        # At a clipped tangency the conservative interval can be empty by
        # one root unit. Use the exact, already certified nearest point.
        at = min(nearest, max(left, x - inner_radius)) if slope > 0 else max(nearest, min(right, x + inner_radius))
    return a[2] + (at - a[0]) * slope


@dataclass(slots=True)
class _Raster:
    """Shared bounded point grid, contact evidence and frame production."""
    x_axis: tuple[F, ...]
    y_axis: tuple[F, ...]
    states: list[PointState | _ExcludedPoint]
    frames: list[Frame]
    checks: int = 0

    @classmethod
    def create(cls, bounds, spacing, *, closed_cutout=None):
        left, low, right, high = bounds
        sx, sy = map(F, spacing)
        # Small fixed reserve before converting the requested-grid centers to
        # floats; validate the actual represented adjacent steps afterwards.
        nx = ceil((right - left) / (sx - min(sx / 100, F(1e-9))))
        ny = ceil((high - low) / (sy - min(sy / 100, F(1e-9))))
        if not 1 <= nx * ny <= MAX_POINTS:
            raise WorkbenchError("RELIEF_PLAYBACK_LIMIT",
                                 f"离线播放最多采样 {MAX_POINTS} 点；请明确增大采样间距。")
        x_axis, y_axis = _centers(left, right, nx, sx), _centers(low, high, ny, sy)
        original = PointState()
        if closed_cutout is None:
            states = [original] * (nx * ny)
            frame_type = Frame
        else:
            states = [_EXCLUDED if masked else original for masked in _closed_cutout_mask(x_axis, y_axis, closed_cutout)]
            frame_type = _MaskedFrame
        return cls(x_axis, y_axis, states, [frame_type(0, None, None, None, None, None, tuple(states))])

    def sweep(self, box, radius, action_index, depth_at):
        xmin, ymin, xmax, ymax = box
        xs = range(bisect_left(self.x_axis, xmin - radius), bisect_right(self.x_axis, xmax + radius))
        ys = range(bisect_left(self.y_axis, ymin - radius), bisect_right(self.y_axis, ymax + radius))
        self.checks += len(xs) * len(ys)
        if self.checks > MAX_POINT_TESTS:
            return False
        rr, nx = radius * radius, len(self.x_axis)
        for iy in ys:
            y = self.y_axis[iy]
            for ix in xs:
                index = iy * nx + ix
                point = self.states[index]
                if point is _EXCLUDED:
                    continue
                depth = depth_at(self.x_axis[ix], y, rr)
                if depth is None:
                    continue
                self.states[index] = point.after_contact(depth, action_index)
        return True

    def finish_layer(self, stage_id, stage_kind, layer_index, first, last):
        self.frames.append(type(self.frames[0])(len(self.frames), stage_id, stage_kind, layer_index,
                                                first, last, tuple(self.states)))


def build(saved: SavedReliefSnapshot, spacing: tuple[float, float]) -> PlaybackSnapshot:
    if saved.scope != SAVED_SCOPE or saved.preview.source.scope != relief_finishing.SCOPE:
        raise WorkbenchError("UNSUPPORTED_OPERATION_TYPE", "原矩形浮雕播放只接收已存的未分区矩形工序。")
    return _build(saved, spacing, use_l_boundary=False)


def build_l(saved: SavedReliefSnapshot, spacing: tuple[float, float]) -> LPlaybackSnapshot:
    if saved.scope != L_SAVED_SCOPE or saved.preview.source.scope != relief_finishing.L_SCOPE:
        raise WorkbenchError("PREVIEW_MISMATCH", "L 工件播放必须来自明确已存的 L 形浮雕工序。")
    return _build(saved, spacing, use_l_boundary=True)


def _masked_state_digest(frames):
    checksum = sha256()
    for frame in frames:
        for point in frame.points:
            if isinstance(point, _ExcludedPoint):
                checksum.update(_SAMPLE_STATE.pack(0., -2, -2))
            else:
                first, last = point.first_contact_action_index, point.last_lowering_action_index
                checksum.update(_SAMPLE_STATE.pack(point.z_mm, -1 if first is None else first, -1 if last is None else last))
    return checksum.hexdigest()


def _playback_identity(saved, spacing, x_axis, y_axis, frames, *, corner=None, state_hash=None):
    declaration = {"schema": SCHEMA, "scope": L_SCOPE if corner is not None else SCOPE,
                   "source_plan_hash": saved.plan_hash, "spacing": spacing,
                   "axes": [list(map(float, x_axis)), list(map(float, y_axis))],
                   "frames": [frame.report() for frame in frames]}
    if corner is not None:
        declaration.update(domain=L_DOMAIN, corner_cutout_work_mm=corner, sample_state_sha256=state_hash)
    return cam.canonical_digest(declaration)


def require_l_view_identity(snapshot: LPlaybackSnapshot):
    """Verify the actual frozen values for presentation without rebuilding a sweep."""
    count = len(snapshot.x_axis) * len(snapshot.y_axis)
    layers = [(stage.stage, layer) for stage in snapshot.source.preview.stages for layer in stage.layers]
    if (not 1 <= count <= MAX_POINTS or not 1 < len(snapshot.frames) <= _MAX_LAYER_FRAMES + 1
            or len(snapshot.frames) != len(layers) + 1
            or any(type(value) is not F for axis in (snapshot.x_axis, snapshot.y_axis) for value in axis)):
        raise WorkbenchError("PREVIEW_MISMATCH", "冻结 L 样点网格或帧数量无效。")
    mask = _closed_cutout_mask(snapshot.x_axis, snapshot.y_axis, tuple(map(F, snapshot.corner)))
    material_actions = {i for i, step in enumerate(snapshot.source.steps) if step.line.motion in ("approach", "cut")}
    bottom = -snapshot.source.preview.source.parameters["stock_thickness_mm"]
    for i, frame in enumerate(snapshot.frames):
        if i == 0:
            expected = (None, None, None, None, None)
        else:
            stage, layer = layers[i-1]
            start = layer.first_step_index
            expected = (stage.stage_id, stage.kind, layer.layer_index, start, start + layer.step_count - 1)
        if (not isinstance(frame, _MaskedFrame) or frame.frame_index != i or len(frame.points) != count
                or (frame.stage_id, frame.stage_kind, frame.layer_index, frame.first_action_index,
                    frame.last_action_index) != expected
                or any((point is not _EXCLUDED if masked else not isinstance(point, PointState))
                       for point, masked in zip(frame.points, mask, strict=True))):
            raise WorkbenchError("PREVIEW_MISMATCH", "冻结 L 帧的原层、样点或原闭缺角排除状态不一致。")
        for point in frame.points:
            if point is _EXCLUDED:
                continue
            first, last = point.first_contact_action_index, point.last_lowering_action_index
            refs = (index for index in (first, last) if index is not None)
            if (type(point.z_mm) not in (int, float) or not isfinite(point.z_mm) or not bottom <= point.z_mm <= 0
                    or any(type(index) is not int or frame.last_action_index is None
                           or index > frame.last_action_index or index not in material_actions for index in refs)
                    or (point.z_mm < 0) != (last is not None)
                    or (last is not None and (first is None or first > last))):
                raise WorkbenchError("PREVIEW_MISMATCH", "冻结 L 样点的名义高度或动作引用不属于已核切削。")
    checksum = _masked_state_digest(snapshot.frames)
    if (snapshot.sample_state_sha256 != checksum or snapshot.playback_hash != _playback_identity(
            snapshot.source, snapshot.spacing, snapshot.x_axis, snapshot.y_axis, snapshot.frames,
            corner=snapshot.corner, state_hash=checksum)):
        raise WorkbenchError("PREVIEW_MISMATCH", "冻结 L 播放摘要与实际样点状态不一致。")


def _validate_l_lineage(saved, layers, safe):
    """Each layer must keep the original S19 strokes, not another path in the same L."""
    source = saved.preview.source.steps
    for group in layers:
        stage, layer = group.stage, group.layer
        start = layer.first_step_index

        def reject(index, reason):
            line = saved.steps[index].line
            raise _path_error(saved, stage, layer.layer_index, index, (line.start_mm, line.end_mm), reason)

        prefix = len(group.motions) - len(source)
        if prefix not in (0, 1) or (prefix and (start == 0 or group.motions[0][0] != "connect")):
            reject(start, "L 分层不符合原 S19 动作数，至多只能另有一条层间虚拟连接。")
        floor = layer.floor_z_mm
        if (stage.kind == "finish" and floor is not None
                or stage.kind == "rough" and (type(floor) not in (int, float) or not isfinite(floor) or floor >= 0)):
            reject(start, "L 分层的粗层或精层 Z 声明无效。")
        for index, original in enumerate(source, start=start + prefix):
            step = saved.steps[index].line
            if ((step.motion, step.row_index, step.span_index) != (original.motion, original.row_index, original.span_index)
                    or step.start_mm[:2] != original.start_mm[:2] or step.end_mm[:2] != original.end_mm[:2]):
                reject(index, "L 分层动作不是同序原 S19 切段或连接的同一工件 XY。")
            old = original.start_mm[2], original.end_mm[2]
            expected = old if stage.kind == "finish" else tuple(
                z if z == safe else max(floor, relief_finishing._up(F(z) + F(stage.allowance_mm))) for z in old)
            if (step.start_mm[2], step.end_mm[2]) != expected:
                reject(index, "L 分层的实际 Z 不等于原精加工高度或该粗层的保守余量。")


def _stock(saved: _PlaybackOperand):
    params = saved.preview.source.parameters
    try:
        if (params["tool"]["kind"] != "flat_end" or params["frame"]["z_zero"] != "stock_top"
                or params["frame"]["xy_axes"] != "drawing_xy_aligned"):
            raise _path_error(saved, None, None, None, None, "仅支持同一把平底刀及显式料顶/同向工件坐标。")
        bounds = tuple(params["bounds_work_mm"])
        left, low, right, high = map(F, bounds)
        radius = F(params["tool"]["diameter_mm"]) / 2
        bottom, safe = -F(params["stock_thickness_mm"]), F(params["safety_z_mm"])
    except (KeyError, TypeError, ValueError, OverflowError) as error:
        raise _path_error(saved, None, None, None, None, "已保存的刀具、工件坐标或边界不可解析。") from error
    if not (radius > 0 and bottom < 0 < safe and left < right and low < high):
        raise _path_error(saved, None, None, None, None, "工件边界、刀具、料顶/料底或虚拟安全 Z 无效。")
    return bounds, (left, low, right, high), radius, bottom, safe


def _build(saved, spacing, *, use_l_boundary):
    bounds, work, radius, bottom, safe = _stock(saved)
    params = saved.preview.source.parameters
    domain = None
    if use_l_boundary:
        try:
            corner = tuple(relief_finishing.corner_parameters(params, params["corner_cutout_work_mm"]))
        except (KeyError, WorkbenchError) as error:
            raise _path_error(saved, None, None, None, None, "L 工件的原缺角不可解析。") from error
        domain = tuple(map(F, corner))
    raster = _Raster.create(work, spacing, closed_cutout=domain)
    layers = _validate(saved, work, radius, bottom, safe, closed_cutout=domain)
    if use_l_boundary:
        _validate_l_lineage(saved, layers, safe)
        if saved.preview.plan_hash != relief_process.plan_identity(saved.preview.source, saved.preview.stages, saved.steps):
            raise WorkbenchError("PREVIEW_MISMATCH", "真实 L 工序分层和动作已变化，不能生成部分播放结果。")
    for layer in layers:
        start = layer.layer.first_step_index
        for i, (kind, a, b) in enumerate(layer.motions, start=start):
            if kind not in ("approach", "cut"):
                continue
            if not raster.sweep((min(a[0], b[0]), a[1], max(a[0], b[0]), a[1]), radius, i,
                                lambda x, y, rr: _covered_depth(kind, a, b, x, y, rr)):
                raise _path_error(saved, layer.stage, layer.layer.layer_index, i,
                                  (tuple(map(float, a)), tuple(map(float, b))), "候选点检查工作量超限。",
                                  code="RELIEF_PLAYBACK_LIMIT")
        raster.finish_layer(layer.stage.stage_id, layer.stage.kind, layer.layer.layer_index,
                            start, start + layer.layer.step_count - 1)
    x_axis, y_axis, frames = raster.x_axis, raster.y_axis, raster.frames
    if use_l_boundary:
        checksum = _masked_state_digest(frames)
        digest = _playback_identity(saved, spacing, x_axis, y_axis, frames, corner=corner, state_hash=checksum)
        return LPlaybackSnapshot(digest, spacing, bounds, x_axis, y_axis, tuple(frames), raster.checks, saved, corner, checksum)
    digest = _playback_identity(saved, spacing, x_axis, y_axis, frames)
    return PlaybackSnapshot(digest, spacing, bounds, x_axis, y_axis, tuple(frames), raster.checks, saved)


def explicit_point_domain(points, bounds):
    """Check the literal evaluation domain before any path generation."""
    left, low, right, high = map(F, bounds)
    positions = tuple((F(x), F(y)) for x, y in points)
    for index, (x, y) in enumerate(positions):
        if not left <= x <= right or not low <= y <= high:
            raise WorkbenchError("INVALID_ARGUMENT", f"第 {index+1} 个样点在声明的工件外矩形之外。")
    return positions


def _explicit_work(layers, point_count):
    return point_count * sum(kind in ("approach", "cut") for layer in layers for kind, _, _ in layer.motions)


def _explicit_frames(layers, states, evaluated, radius, frame_type):
    """Start with the supplied nominal stock state and sweep only certified material actions."""
    frames = [frame_type(0, None, None, None, None, None, tuple(states))]
    rr = radius * radius
    for group in layers:
        start = group.layer.first_step_index
        for index, (kind, start_xyz, end_xyz) in enumerate(group.motions, start):
            if kind in ("approach", "cut"):
                for slot, x, y in evaluated:
                    depth = _covered_depth(kind, start_xyz, end_xyz, x, y, rr)
                    if depth is not None:
                        states[slot] = states[slot].after_contact(depth, index)
        frames.append(frame_type(len(frames), group.stage.stage_id, group.stage.kind, group.layer.layer_index,
                                 start, start + group.layer.step_count - 1, tuple(states)))
    return tuple(frames)


def _explicit_source_indices(layers, layout):
    result = []
    for group in layers:
        _, _, lead = layout[group.layer.first_step_index]
        result.extend(None if index < lead else index - lead for index in range(len(group.motions)))
    return tuple(result)


def build_explicit(saved: SavedReliefSnapshot, points: tuple[tuple[float, float], ...]) -> ExplicitPlaybackSnapshot:
    """Evaluate literal positions in one current v10 same-tool rectangular process."""
    if (type(saved) is not SavedReliefSnapshot or saved.scope != SAVED_SCOPE
            or saved.preview.source.scope != relief_finishing.SCOPE or not 1 <= len(points) <= MAX_EXPLICIT_POINTS):
        raise WorkbenchError("PREVIEW_MISMATCH", "明确样点只接收当前原矩形的已存同刀浮雕工序。")
    _, work, radius, bottom, safe = _stock(saved)
    positions = explicit_point_domain(points, work)
    layers = _validate(saved, work, radius, bottom, safe)
    # Unlike independent v17 cutter phases, this is one stock history.
    # Keep all enabled stages together, and prove the actual S19 mapping
    # (including inserted virtual transfers) for every S20 layer first.
    layout = relief_process.rectangular_process_layer_layout(saved.preview)
    if saved.preview.plan_hash != relief_process.plan_identity(saved.preview.source, saved.preview.stages, saved.steps):
        raise WorkbenchError("PREVIEW_MISMATCH", "同刀矩形实际分层与其冻结摘要不匹配。")
    checks = _explicit_work(layers, len(positions))
    if checks > MAX_POINT_TESTS:
        raise WorkbenchError("RELIEF_PLAYBACK_LIMIT", "明确样点与真实切段的工作量超限，请减少样点。")
    evaluated = [(i, x, y) for i, (x, y) in enumerate(positions)]
    frames = _explicit_frames(layers, [PointState()] * len(positions), evaluated, radius, Frame)
    references = _explicit_source_indices(layers, layout)
    checksum = _masked_state_digest(frames)
    digest = cam.canonical_digest({"schema": SCHEMA, "scope": EXPLICIT_SCOPE, "domain": EXPLICIT_DOMAIN,
                                   "stock_basis": EXPLICIT_STOCK_BASIS, "source_plan_hash": saved.plan_hash,
                                   "preview_plan_hash": saved.preview.plan_hash, "points_work_mm": points,
                                   "frames": [frame.report() for frame in frames], "source_s19_indices": references,
                                   "sample_state_sha256": checksum})
    return ExplicitPlaybackSnapshot(digest, saved, points, frames, references, checksum, checks)


def build_keepout(saved: SavedReliefSnapshot, points: tuple[tuple[float, float], ...]) -> KeepoutPlaybackSnapshot:
    """Evaluate just the caller's explicit positions after the entire v16 path passes."""
    source = saved.preview.source
    if saved.scope != KEEP_OUT_SAVED_SCOPE or source.scope != relief_finishing.KEEP_OUT_SCOPE:
        raise WorkbenchError("PREVIEW_MISMATCH", "保留框播放必须来自明确已存的同类浮雕工序。")
    _, work, radius, bottom, safe = _stock(saved)
    params = source.parameters
    keepout = tuple(relief_keepout.parameters(params, params.get("keepout_work_mm")))
    a, b, c, d = inner = tuple(map(F, keepout))
    evaluated = []
    states = []
    for index, (x, y) in enumerate(explicit_point_domain(points, work)):
        if a <= x <= c and b <= y <= d:
            states.append(_KEEPOUT_EXCLUDED)
        else:
            evaluated.append((index, x, y))
            states.append(PointState())
    layers = _validate(saved, work, radius, bottom, safe, closed_keepout=inner)
    layout = relief_process.keepout_layer_layout(saved.preview)
    if saved.preview.plan_hash != relief_process.plan_identity(source, saved.preview.stages, saved.steps):
        raise WorkbenchError("PREVIEW_MISMATCH", "保留框真实分层与其冻结摘要不匹配。")
    checks = _explicit_work(layers, len(evaluated))
    if checks > MAX_POINT_TESTS:
        raise WorkbenchError("RELIEF_PLAYBACK_LIMIT", "明确样点与真实切段的工作量超限，请减少样点。")
    frames = _explicit_frames(layers, states, evaluated, radius, _MaskedFrame)
    references = _explicit_source_indices(layers, layout)
    checksum = _masked_state_digest(frames)
    digest = cam.canonical_digest({"schema": SCHEMA, "scope": KEEP_OUT_SCOPE, "domain": KEEP_OUT_DOMAIN,
                                   "source_plan_hash": saved.plan_hash, "keepout_work_mm": keepout,
                                   "points_work_mm": points, "frames": [frame.report() for frame in frames],
                                   "source_s19_indices": references, "sample_state_sha256": checksum})
    return KeepoutPlaybackSnapshot(digest, saved, points, keepout, frames, references, checksum, checks)
