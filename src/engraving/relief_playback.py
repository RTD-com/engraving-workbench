"""Bounded nominal point playback of a saved S20 relief recipe, never device simulation."""

from bisect import bisect_left, bisect_right
from dataclasses import dataclass
from fractions import Fraction as F
from math import ceil, isfinite, isqrt

from . import cam, relief_finishing, relief_process
from .document import WorkbenchError
from .relief_job import SavedReliefSnapshot

SCOPE = "offline_saved_relief_point_playback"
SCHEMA = 1
MAX_POINTS = 4096
MAX_POINT_TESTS = 600_000
_MAX_LAYER_FRAMES = relief_process.MAX_LAYERS
_ROOT_BITS = 48
type ExactXYZ = tuple[F, F, F]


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
        iy, ix = divmod(index, len(x_axis))
        return {"index": index, "x_index": ix, "y_index": iy, "xy_mm": [float(x_axis[ix]), float(y_axis[iy])],
                "z_mm": self.z_mm,
                "status": self.status,
                "first_contact_action_index": self.first_contact_action_index,
                "last_lowering_action_index": self.last_lowering_action_index}


@dataclass(frozen=True, slots=True)
class Frame:
    frame_index: int
    stage_id: str | None
    stage_kind: str | None
    layer_index: int | None
    first_action_index: int | None
    last_action_index: int | None
    points: tuple[PointState, ...]

    def report(self):
        lowered = sum(point.z_mm < 0 for point in self.points)
        contact = sum(point.first_contact_action_index is not None for point in self.points)
        return {"frame_index": self.frame_index, "stage_id": self.stage_id, "stage_kind": self.stage_kind,
                "layer_index": self.layer_index, "first_action_index": self.first_action_index,
                "last_action_index": self.last_action_index,
                "completed_action_count": 0 if self.last_action_index is None else self.last_action_index + 1,
                "unreached_count": len(self.points) - contact, "contact_only_count": contact - lowered,
                "lowered_count": lowered, "min_z_mm": min(point.z_mm for point in self.points)}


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
                "tool": params["tool"], "stock_thickness_mm": params["stock_thickness_mm"],
                "safety_z_mm": params["safety_z_mm"], "model": "conservative_nominal_flat_end_point_samples",
                "coverage_verified": False, "physical_verified": False, "frame_count": len(self.frames),
                "sampling": self.sampling()}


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


def _validate(saved: SavedReliefSnapshot, bounds, radius, bottom, safe) -> tuple[_Layer, ...]:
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
    states: list[PointState]
    frames: list[Frame]
    checks: int = 0

    @classmethod
    def create(cls, bounds, spacing):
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
        states = [PointState()] * (nx * ny)
        return cls(x_axis, y_axis, states, [Frame(0, None, None, None, None, None, tuple(states))])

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
                depth = depth_at(self.x_axis[ix], y, rr)
                if depth is None:
                    continue
                index = iy * nx + ix
                self.states[index] = self.states[index].after_contact(depth, action_index)
        return True

    def finish_layer(self, stage_id, stage_kind, layer_index, first, last):
        self.frames.append(Frame(len(self.frames), stage_id, stage_kind, layer_index,
                                 first, last, tuple(self.states)))


def build(saved: SavedReliefSnapshot, spacing: tuple[float, float]) -> PlaybackSnapshot:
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
    raster = _Raster.create((left, low, right, high), spacing)
    layers = _validate(saved, (left, low, right, high), radius, bottom, safe)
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
    digest = cam.canonical_digest({"schema": SCHEMA, "scope": SCOPE, "source_plan_hash": saved.plan_hash,
                                   "spacing": spacing, "axes": [list(map(float, x_axis)), list(map(float, y_axis))],
                                   "frames": [frame.report() for frame in frames]})
    return PlaybackSnapshot(digest, spacing, bounds, x_axis, y_axis, tuple(frames), raster.checks, saved)
