"""Nominal flat-end point playback for one explicit S14 planar path."""

from dataclasses import dataclass
from fractions import Fraction as F
from math import isfinite

from . import cam, relief_playback as shared, toolpath_model
from .arc_point_sweep import ArcSweep
from .document import WorkbenchError

SCOPE = "offline_saved_planar_point_playback"
SAVED_CELL_SCOPE = "offline_saved_planar_cell_probe"
MAX_LAYERS = shared._MAX_LAYER_FRAMES
MAX_PROBE_POINTS = 64
MAX_PROBE_CELLS = 32
type Box = tuple[F, F, F, F]


@dataclass(frozen=True, slots=True)
class Source:
    document_id: str
    revision: int
    model_hash: str
    operation: toolpath_model.PathOperation
    stock_id: str
    bounds: tuple[float, float, float, float]
    stock_thickness_mm: float
    safety_z_mm: float

    @property
    def operation_id(self):
        return self.operation.operation_id

    @property
    def steps(self):
        return self.operation.steps

    def stock(self):
        return {"stock_id": self.stock_id, "bounds_work_mm": list(self.bounds),
                "thickness_mm": self.stock_thickness_mm}


@dataclass(frozen=True, slots=True)
class PlanarPlaybackSnapshot(shared.PlaybackFrames):
    source: Source

    def identity(self):
        s = self.source
        return {"schema_version": shared.SCHEMA, "scope": SCOPE, "units": "mm",
                "document_id": s.document_id, "revision": s.revision, "operation_id": s.operation_id,
                "source_model_hash": s.model_hash, "playback_hash": self.playback_hash,
                "tool": s.operation.tool.as_dict(), "frame": s.operation.frame.as_dict(), "stock": s.stock(),
                "stock_thickness_mm": s.stock_thickness_mm, "safety_z_mm": s.safety_z_mm,
                "model": "conservative_nominal_flat_end_point_samples", "coverage_verified": False,
                "physical_verified": False, "frame_count": len(self.frames), "sampling": self.sampling()}


@dataclass(frozen=True, slots=True)
class _Move:
    index: int
    step: toolpath_model.Motion
    a: shared.ExactXYZ
    b: shared.ExactXYZ
    box: Box
    arc: ArcSweep | None

    def depth_at(self, x, y, rr, radius):
        if self.arc:
            return self.a[2] if self.arc.touches(x, y, radius, rr) else None
        # Distances to a slanted segment, not to its infinite supporting line.
        px, py = x - self.a[0], y - self.a[1]
        vv = px*px + py*py
        if self.step.motion == "approach":
            return self.b[2] if vv <= rr else None
        dx, dy = self.b[0] - self.a[0], self.b[1] - self.a[1]
        dv, dd = dx*px + dy*py, dx*dx + dy*dy
        if dv <= 0:
            covered = vv <= rr
        elif dv >= dd:
            covered = (px-dx)**2 + (py-dy)**2 <= rr
        else:
            covered = vv*dd - dv*dv <= rr*dd
        return self.a[2] if covered else None


def _reject(source, index, step, reason, code="INVALID_PLANAR_PLAYBACK_PATH"):
    path_ref = step.path_ref if isinstance(step, toolpath_model.Motion) else None
    layer = path_ref[0] if type(path_ref) is tuple and len(path_ref) == 2 else None
    if isinstance(step, toolpath_model.Motion):
        a, b = shared._locate(step.start), shared._locate(step.end)
    elif isinstance(step, toolpath_model.AuxiliaryEvent):
        a = b = shared._locate(step.at)
    else:
        a = b = None
    location = shared.PlaybackLocation(source.operation_id, None, layer, index, a, b, path_ref)
    raise shared.PlaybackError(code, f"工序 {source.operation_id} · 层/路径 {path_ref} · 动作 {index}"
                                     f" · 工件 XYZ {(a, b)}：{reason}", location, reason)


def _validate(source, allowance, bottom, safe, *, source_kind="computed_offline_preview", straight_only=False):
    """Validate all actions before returning any frame, including frame zero."""
    if not 1 <= len(source.steps) <= toolpath_model.MAX_STEPS:
        _reject(source, None, None, "保存动作数无效。" if source_kind == "computed_offline_preview" else "试算动作数无效。")
    if (source.operation.source.kind != source_kind
            or source.operation.source.record_id != source.operation_id):
        _reject(source, None, None, "仅支持该工序计算的 S14 路径，不接受外部或未绑定来源。")
    left, low, right, high = allowance
    layers, moves = [], []
    ref = previous = layer_z = prior_layer_z = None
    state = "done"
    for index, step in enumerate(source.steps):
        if (not isinstance(step, toolpath_model.Motion) or type(step.path_ref) is not tuple
                or len(step.path_ref) != 2 or any(type(n) is not int or n < 0 for n in step.path_ref)
                or step.entity_id is None):
            _reject(source, index, step, "不支持事件或缺少层、路径和图形来源的动作。")
        layer, path = step.path_ref
        if step.path_ref != ref:
            if state != "done":
                _reject(source, index, step, "上一条路径没有完成切削并抬刀。")
            if ref is None or layer != ref[0]:
                if layer >= MAX_LAYERS:
                    _reject(source, index, step, f"离线播放最多复核 {MAX_LAYERS} 层。", "RELIEF_PLAYBACK_LIMIT")
                if path != 0 or layer != (0 if ref is None else ref[0] + 1):
                    _reject(source, index, step, "已有层和路径编号不连贯。")
                if moves:
                    layers.append(tuple(moves))
                moves, prior_layer_z, layer_z = [], layer_z, None
            elif path != ref[1] + 1:
                _reject(source, index, step, "已有路径编号不连贯。")
            ref, state = step.path_ref, "ready"
        try:
            a, b = shared._xyz(step.start), shared._xyz(step.end)
        except ValueError:
            _reject(source, index, step, "工件动作坐标不可表示。")
        if (previous is not None and a != previous) or (not moves and a[2] != safe):
            _reject(source, index, step, "刀路断开，或该层没有从声明的虚拟安全平面开始。")
        kind = step.motion
        if step.arc is not None and kind != "cut":
            _reject(source, index, step, "圆弧只可用于已证实的定深切削。")
        if step.arc is not None and straight_only:
            _reject(source, index, step, "已存工序的整格复核仅支持真实定深直线，不用弦替代真圆弧。",
                    "UNSUPPORTED_PLANAR_CELL_MOTION")
        if kind == "connect":
            if state != "ready" or not a[2] == b[2] == safe or a[:2] == b[:2]:
                _reject(source, index, step, "空移须是声明虚拟安全平面上的 XY 横移。")
            state = "connected"
        elif kind == "approach":
            if (state not in ("ready", "connected") or a[2] != safe or a[:2] != b[:2]
                    or not bottom <= b[2] <= 0):
                _reject(source, index, step, "下刀须垂直从虚拟安全平面进入料顶至料底之间。")
            if layer_z is None:
                if prior_layer_z is not None and b[2] >= prior_layer_z:
                    _reject(source, index, step, "后续加工层须更深。")
                layer_z = b[2]
            elif b[2] != layer_z:
                _reject(source, index, step, "同一工序层包含不同的切深。")
            state = "approached"
        elif kind == "cut":
            if state not in ("approached", "cut") or not a[2] == b[2] == layer_z:
                _reject(source, index, step, "只支持先垂直进入、再同一 XY 平面定深切削。")
            state = "cut"
        elif kind == "retract":
            if state != "cut" or a[:2] != b[:2] or b[2] != safe or a[2] != layer_z:
                _reject(source, index, step, "须在已完成的定深切削末点垂直抬到虚拟安全平面。")
            state = "done"
        else:
            _reject(source, index, step, "此二维复核只支持轮廓或区域的线/弧路径，不支持孔或其他动作。")

        xmin, ymin, xmax, ymax = min(a[0], b[0]), min(a[1], b[1]), max(a[0], b[0]), max(a[1], b[1])
        arc = None
        if step.arc is not None:
            declared = step.arc
            try:
                cx, cy, cz = shared._xyz(declared.center)
                r, start, sweep = map(F, (declared.radius, declared.start_angle, declared.sweep))
            except (ValueError, TypeError, OverflowError):
                _reject(source, index, step, "圆弧不是有限的工件坐标。")
            if cz != layer_z or r <= 0 or not 0 <= start < 360 or not 0 < abs(sweep) <= 360:
                _reject(source, index, step, "圆弧不在本层、或半径/有向角不可表示。")
            arc = ArcSweep.make((cx, cy), r, start, sweep)
            ax0, ay0, ax1, ay1 = arc.bounds
            xmin, ymin, xmax, ymax = min(xmin, ax0), min(ymin, ay0), max(xmax, ax1), max(ymax, ay1)
        elif kind == "cut" and a == b:
            _reject(source, index, step, "切削直线须有位移。")
        if not (left <= xmin <= xmax <= right and low <= ymin <= ymax <= high):
            _reject(source, index, step, "不能证明完整平底刀圆盘扫掠留在声明毛坯内。")

        moves.append(_Move(index, step, a, b, (xmin, ymin, xmax, ymax), arc))
        previous = b

    if state != "done" or previous[2] != safe:
        _reject(source, len(source.steps) - 1, source.steps[-1], "刀路结束时未返回声明的虚拟安全平面。")
    layers.append(tuple(moves))
    return layers


def _setup(source: Source, *, saved: bool):
    frame = source.operation.frame.as_dict()
    label = "已保存" if saved else "离线试算"
    if (source.operation.tool.kind != "flat_end" or frame["z_zero"] != "stock_top"
            or frame["xy_axes"] != "drawing_xy_aligned"):
        _reject(source, None, None, f"只接受明确料顶和同向工件坐标的{label}平底刀工序。",
                "UNSUPPORTED_PLANAR_PLAYBACK_SETUP")
    try:
        values = (*source.bounds, source.stock_thickness_mm, source.safety_z_mm, source.operation.tool.diameter_mm)
        if not all(type(x) in (int, float) and isfinite(x) for x in values):
            raise ValueError
        left, low, right, high, thickness, safe, diameter = map(F, values)
    except (TypeError, ValueError, OverflowError):
        _reject(source, None, None, f"{label}的毛坯边界、厚度、平底刀或虚拟安全高度无效。")
    radius = diameter / 2
    if not (thickness > 0 and safe > 0 and radius > 0 and left + radius <= right - radius
            and low + radius <= high - radius):
        _reject(source, None, None, f"{label}的毛坯边界、厚度、平底刀或虚拟安全高度无效。")
    return (left, low, right, high), radius, -thickness, safe


def _allowance(bounds, radius):
    left, low, right, high = bounds
    return left + radius, low + radius, right - radius, high - radius


def build(source: Source, spacing: tuple[float, float]) -> PlanarPlaybackSnapshot:
    bounds, radius, bottom, safe = _setup(source, saved=True)
    raster = shared._Raster.create(bounds, spacing)
    layers = _validate(source, _allowance(bounds, radius), bottom, safe)
    for index, layer in enumerate(layers):
        for move in layer:
            if move.step.motion not in ("approach", "cut"):
                continue
            if not raster.sweep(move.box, radius, move.index, lambda x, y, rr: move.depth_at(x, y, rr, radius)):
                _reject(source, move.index, move.step, "候选点检查工作量超限。", "RELIEF_PLAYBACK_LIMIT")
        raster.finish_layer(None, None, index, layer[0].index, layer[-1].index)
    digest = cam.canonical_digest({"schema": shared.SCHEMA, "scope": SCOPE, "source_model_hash": source.model_hash,
                                   "stock": source.stock(), "safety_z_mm": source.safety_z_mm, "spacing": spacing,
                                   "axes": [list(map(float, axis)) for axis in (raster.x_axis, raster.y_axis)],
                                   "frames": [frame.report() for frame in raster.frames]})
    return PlanarPlaybackSnapshot(digest, spacing, source.bounds, raster.x_axis, raster.y_axis,
                                  tuple(raster.frames), raster.checks, source)


def probe_coordinates(raw, *, max_count=MAX_PROBE_POINTS, exact=False):
    """Accept only literal distinct workpiece XY points; no automatic grid/origin."""
    if type(raw) is not list or not 1 <= len(raw) <= max_count:
        raise WorkbenchError("INVALID_ARGUMENT", f"须明确给出 1 至 {max_count} 个不重复工件 XY 样点。")
    points = []
    for index, pair in enumerate(raw):
        try:
            if (type(pair) is not list or len(pair) != 2
                    or any(type(n) not in (int, float) or not isfinite(n) for n in pair)):
                raise ValueError
            xy = tuple(float(n) if n else 0.0 for n in pair)
            if exact and any(a != b for a, b in zip(xy, pair, strict=True)):
                raise ValueError
            points.append(xy)
        except (ValueError, OverflowError) as error:
            raise WorkbenchError("INVALID_ARGUMENT", f"第 {index+1} 个样点须为两个可表示的有限毫米值。") from error
    if len(set(points)) != len(points):
        raise WorkbenchError("INVALID_ARGUMENT", "样点的实际工件坐标不能重复。")
    return tuple(points)


def probe_recipe(source: Source, points):
    """Sample a digest-checked temporary recipe in work coordinates using S22."""
    return _probe_points(source, points, source_kind=toolpath_model.OFFLINE_RECIPE_SOURCE,
                         evaluated_motions=("approach", "cut"))


def probe_capsule_cuts(source: Source, points):
    """Only genuine cutting actions contribute to the separately bound capsule review."""
    return prepare_preview_cut_probe(source, points).evaluate()


def prepare_preview_cut_probe(source: Source, points):
    """Validate the complete native preview before the caller binds its cut-only samples."""
    return _prepare_points(source, points, source_kind="computed_offline_preview", evaluated_motions=("cut",))


def _probe_points(source: Source, points, *, source_kind, evaluated_motions):
    return _prepare_points(source, points, source_kind=source_kind, evaluated_motions=evaluated_motions).evaluate()


def prepare_recipe_cut_probe(source: Source, points):
    """Validate a complete offline recipe; caller may bind several independent probes before sampling."""
    return _prepare_points(source, points, source_kind=toolpath_model.OFFLINE_RECIPE_SOURCE, evaluated_motions=("cut",))


def _prepare_points(source: Source, points, *, source_kind, evaluated_motions):
    bounds, radius, bottom, safe = _setup(source, saved=source_kind == "computed_offline_preview")
    left, low, right, high = bounds
    actual = tuple(tuple(map(F, xy)) for xy in points)
    for index, (x, y) in enumerate(actual):
        if not (left <= x <= right and low <= y <= high):
            raise WorkbenchError("PLANAR_PROBE_OUTSIDE_STOCK", f"第 {index+1} 个样点不在声明的毛坯边界内。")
    layers = tuple(_validate(source, _allowance(bounds, radius), bottom, safe, source_kind=source_kind))
    # This sparse check is bounded before producing frames, even if only a
    # small number of the requested points lie near a given cutting action.
    occupied = tuple(tuple(move for move in layer if move.step.motion in evaluated_motions) for layer in layers)
    checks = len(points) * sum(map(len, occupied))
    if checks > shared.MAX_POINT_TESTS:
        raise WorkbenchError("RELIEF_PLAYBACK_LIMIT", "离线样点与切削动作的检查量超限；请减少明确样点。")
    return _PreparedProbe(points, actual, layers, occupied, radius, checks)


@dataclass(frozen=True, slots=True)
class _PreparedProbe:
    points: tuple[tuple[float, float], ...]
    actual: tuple[tuple[F, F], ...]
    layers: tuple[tuple[_Move, ...], ...]
    occupied: tuple[tuple[_Move, ...], ...]
    radius: F
    checks: int

    def evaluate(self):
        states = [shared.PointState()] * len(self.points)
        frames = []

        def record(layer_index, first, last):
            frame = shared.Frame(len(frames), None, None, layer_index, first, last, tuple(states))
            frames.append(frame.report() | {
                "samples": [{"index": i, "xy_mm": list(self.points[i]), "status": row.status, "z_mm": row.z_mm,
                             "first_contact_action_index": row.first_contact_action_index,
                             "last_lowering_action_index": row.last_lowering_action_index}
                            for i, row in enumerate(frame.points)],
            })

        record(None, None, None)
        rr = self.radius * self.radius
        for i, (motions, cuts) in enumerate(zip(self.layers, self.occupied, strict=True)):
            for move in cuts:
                for index, (x, y) in enumerate(self.actual):
                    depth = move.depth_at(x, y, rr, self.radius)
                    if depth is not None:
                        states[index] = states[index].after_contact(depth, move.index)
            record(i, motions[0].index, motions[-1].index)
        return {"point_action_checks": self.checks, "frame_count": len(frames), "frames": frames}


def probe_cells(raw, *, max_count=MAX_PROBE_CELLS):
    """Require explicit, distinct, representable positive workpiece rectangles."""
    if type(raw) is not list or not 1 <= len(raw) <= max_count:
        raise WorkbenchError("INVALID_ARGUMENT", f"须明确给出 1 至 {max_count} 个不重复工件 XY 矩形。")
    cells = []
    for index, cell in enumerate(raw):
        try:
            if (type(cell) is not list or len(cell) != 4
                    or any(type(n) not in (int, float) or not isfinite(n) for n in cell)):
                raise ValueError
            box = tuple(float(n) if n else 0.0 for n in cell)
            if any(a != b for a, b in zip(box, cell, strict=True)):
                raise ValueError
        except (ValueError, OverflowError) as error:
            raise WorkbenchError("INVALID_ARGUMENT", f"第 {index+1} 格须为四个可表示的有限毫米值。") from error
        if not (box[0] < box[2] and box[1] < box[3]):
            raise WorkbenchError("INVALID_ARGUMENT", f"第 {index+1} 格须按左下、右上的顺序给出正宽和正高。")
        cells.append(box)
    if len(set(cells)) != len(cells):
        raise WorkbenchError("INVALID_ARGUMENT", "复核格的实际工件坐标不能重复。")
    return tuple(cells)


def probe_recipe_cells(source: Source, cells):
    return _probe_cut_cells(source, cells, saved=False)


def probe_saved_cells(source: Source, cells):
    return _probe_cut_cells(source, cells, saved=True)


def _validated_cell_cuts(source: Source, cells, *, saved: bool):
    """Bind all rectangles to the stock and validate the complete finite-cut source."""
    bounds, radius, bottom, safe = _setup(source, saved=saved)
    left, low, right, high = bounds
    corners = []
    for index, cell in enumerate(cells):
        x0, y0, x1, y1 = map(F, cell)
        if not (left <= x0 < x1 <= right and low <= y0 < y1 <= high):
            raise WorkbenchError("PLANAR_PROBE_OUTSIDE_STOCK", f"第 {index+1} 格不完全在声明的毛坯边界内。")
        corners.append(((x0, y0), (x0, y1), (x1, y0), (x1, y1)))

    source_kind = "computed_offline_preview" if saved else toolpath_model.OFFLINE_RECIPE_SOURCE
    layers = _validate(source, _allowance(bounds, radius), bottom, safe, source_kind=source_kind, straight_only=saved)
    cuts = []
    for layer in layers:
        straight = []
        for move in layer:
            if move.step.motion != "cut":
                continue
            if move.arc is not None or move.a[2] >= 0:
                _reject(source, move.index, move.step, "整格复核只接受料顶以下的定深直线切段。")
            straight.append(move)
        cuts.append(tuple(straight))
    return tuple(corners), tuple(cuts), radius, bottom


def _cut_contains_cell(move, vertices, radius, rr):
    # The Minkowski sum of a closed disk and a finite segment is convex,
    # so all four corners must be inside the SAME capsule.
    (x0, y0), *_, (x1, y1) = vertices
    return (move.box[0]-radius <= x0 and move.box[1]-radius <= y0
            and x1 <= move.box[2]+radius and y1 <= move.box[3]+radius
            and all(move.depth_at(x, y, rr, radius) is not None for x, y in vertices))


def _probe_cut_cells(source: Source, cells, *, saved: bool):
    """Prove a closed workpiece rectangle lies in one exact finite cut capsule."""
    corners, cuts, radius, _ = _validated_cell_cuts(source, cells, saved=saved)
    cut_count = sum(map(len, cuts))
    max_checks = 4 * len(cells) * cut_count
    if max_checks > shared.MAX_POINT_TESTS:
        raise WorkbenchError("RELIEF_PLAYBACK_LIMIT", "离线整格与切段的检查量超限；请减少明确矩形。")

    rr = radius * radius
    deepest_first = tuple(move for layer in reversed(cuts) for move in layer)
    report = []
    for index, (cell, vertices) in enumerate(zip(cells, corners, strict=True)):
        move = next((m for m in deepest_first if _cut_contains_cell(m, vertices, radius, rr)), None)
        report.append({
            "index": index, "bounds_work_xy_mm": list(cell),
            "status": "proven_nominal" if move else "unknown",
            "z_mm": float(move.a[2]) if move else None,
            "witness": ({"layer_index": move.step.path_ref[0], "path_ref": list(move.step.path_ref),
                         "action_index": move.index} if move else None),
        })
    return {"cell_count": len(report), "cut_action_count": cut_count, "max_corner_action_checks": max_checks, "cells": report}
