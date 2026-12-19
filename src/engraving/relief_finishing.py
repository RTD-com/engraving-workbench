"""Design-only flat-end relief preview with certified conservative continuous spans."""

from dataclasses import dataclass
from fractions import Fraction
from hashlib import sha256
import json
from math import ceil, floor, inf, nextafter
from struct import Struct
from typing import Literal

from . import machining_setup
from .cam import canonical_digest
from .document import WorkbenchError
from .geometry import number, point
from .height_grid import DESIGN_Z, HeightGrid

SCOPE = "offline_relief_parallel_finishing_preview"
L_SCOPE = "offline_relief_l_boundary_finishing_preview"
L_BOUNDARY_VERIFICATION = "orthogonal_l_conservative_sweep_square"
KEEP_OUT_SCOPE = "offline_relief_rectangular_keepout_finishing_preview"
KEEP_OUT_VERIFICATION = "rectangular_keepout_conservative_sweep_square"
KEEP_OUT_WITNESS_NAMES = ("left", "right", "below", "above")
MAX_ROWS = 200
MAX_CUTS = 4_000
_MAX_EVALUATIONS = 120_000
_LIMIT_MM = 1_000_000
_XY_TOL = Fraction(1e-8)
_Z_SAMPLE = Struct("<f")
type XYZ = tuple[float, float, float]


@dataclass(frozen=True, slots=True)
class ReliefStep:
    motion: Literal["approach", "cut", "retract", "connect"]
    start_mm: XYZ
    end_mm: XYZ
    row_index: int
    span_index: int | None = None
    surface_z_bounds_mm: tuple[float, float] | None = None
    residual_upper_mm: float | None = None

    def report(self, index, grid_id, boundary_id):
        return {"index": index, "type": "line", "motion": self.motion,
                "start_mm": list(self.start_mm), "end_mm": list(self.end_mm), "row_index": self.row_index,
                "span_index": self.span_index, "grid_id": grid_id, "boundary_id": boundary_id,
                "surface_z_bounds_mm": list(self.surface_z_bounds_mm) if self.surface_z_bounds_mm else None,
                "residual_upper_mm": self.residual_upper_mm}


@dataclass(frozen=True, slots=True)
class ReliefSnapshot:
    """Whole, read-only preview sealed before rendering or serving any page."""

    document_id: str
    revision: int
    grid_id: str
    boundary_id: str
    parameters_json: str
    plan_hash: str
    steps: tuple[ReliefStep, ...]
    cut_span_count: int
    residual_max_upper_mm: float
    scope: str = SCOPE
    keepout_witnesses: tuple[int, ...] = ()

    @property
    def parameters(self) -> dict:
        # Never return mutable references to the sealed provenance.
        return json.loads(self.parameters_json)

    def page(self, offset: int, limit: int) -> dict:
        end = offset + limit
        report = {"schema_version": 1, "scope": self.scope, "units": "mm",
                "document_id": self.document_id, "revision": self.revision, "grid_id": self.grid_id,
                "boundary_id": self.boundary_id, "parameters": self.parameters,
                "plan_hash": self.plan_hash, "offset": offset,
                "next_offset": end if end < len(self.steps) else None,
                "step_count": len(self.steps), "cut_span_count": self.cut_span_count,
                "residual": {"basis": "conservative_swept_square_upper_bound",
                             "max_upper_mm": self.residual_max_upper_mm,
                             "coverage_verified": False},
                "steps": [step.report(i, self.grid_id, self.boundary_id)
                          for i, step in enumerate(self.steps[offset:end], start=offset)]}
        if self.scope == L_SCOPE:
            report.update(boundary_verification=L_BOUNDARY_VERIFICATION,
                          both_outer_arms_scanned=True, machine_ready=False)
        if self.scope == KEEP_OUT_SCOPE:
            report.update(boundary_verification=KEEP_OUT_VERIFICATION,
                          keepout_witness_action_indices=dict(zip(KEEP_OUT_WITNESS_NAMES, self.keepout_witnesses, strict=True)),
                          physical_verified=False, machine_ready=False, writes_files=False)
        return report


def boundary_identity(params):
    fields = {key: params[key] for key in ("bounds_work_mm", "frame")}
    prefix = "rect:"
    if "corner_cutout_work_mm" in params:
        fields["corner_cutout_work_mm"] = params["corner_cutout_work_mm"]
        prefix = "l-corner:"
    elif "keepout_work_mm" in params:
        fields["keepout_work_mm"] = params["keepout_work_mm"]
        prefix = "rect-keepout:"
    return prefix + canonical_digest(fields)


def plan_identity(document_id, revision, grid, scope, boundary_id, params, steps, *, keepout_witnesses=()):
    """Seal native grid samples, exact request context and actual typed actions."""
    context = {"schema_version": 1, "scope": scope, "units": "mm", "document_id": document_id,
               "revision": revision, "grid_id": grid.id, "boundary_id": boundary_id, "parameters": params}
    if scope == KEEP_OUT_SCOPE:
        context["keepout_witness_action_indices"] = dict(zip(KEEP_OUT_WITNESS_NAMES, keepout_witnesses, strict=True))
    return canonical_digest({
        "context": context, "grid": grid.summary(), "elevations_sha256": sha256(grid.elevations).hexdigest(),
        "steps": [step.report(i, grid.id, boundary_id) for i, step in enumerate(steps)],
    })


def _bounded(value):
    value = number(value)
    if abs(value) > _LIMIT_MM:
        raise ValueError("本阶段毫米数值须在正负一百万的安全表示范围内。")
    return value


def _fields(row, keys):
    if type(row) is not dict or row.keys() != set(keys.split()):
        raise ValueError("精加工参数字段缺失或包含未支持项。")


def parameters(spec, *, _tool_kind="flat_end"):
    """Normalize one declared offline frame; never use the grid datum as work zero."""
    try:
        _fields(spec, "units bounds_work_mm tool frame stock_thickness_mm stepover_mm max_span_mm safety_z_mm")
        if spec["units"] != "mm":
            raise ValueError("请明确使用毫米。")
        frame = spec["frame"]
        _fields(frame, "frame_id origin_drawing_xy_mm xy_axes z_zero design_height_at_stock_top_mm")
        if frame["xy_axes"] != "drawing_xy_aligned" or frame["z_zero"] != "stock_top":
            raise ValueError("只接受与图纸同向的 XY 平移及显式料顶 Z=0，不支持旋转或机床参考。")
        frame_id = machining_setup._identifier(frame["frame_id"])
        origin = list(map(_bounded, point(frame["origin_drawing_xy_mm"])))
        top = _bounded(frame["design_height_at_stock_top_mm"])
        bounds = spec["bounds_work_mm"]
        if type(bounds) not in (list, tuple) or len(bounds) != 4:
            raise ValueError("工件加工矩形需要四个明确的毫米边界。")
        left, bottom, right, upper = bounds = list(map(_bounded, bounds))
        if left >= right or bottom >= upper:
            raise ValueError("工件加工矩形必须有正宽度及高度。")
        tool = machining_setup.normalize_tool(spec["tool"])
        if tool["kind"] != _tool_kind:
            raise ValueError("本阶段只支持明确声明的球头刀。" if _tool_kind == "ball_end"
                             else "本阶段只支持明确声明的平底刀。")
        diameter = _bounded(tool["diameter_mm"])
        stock, step, span, safe = (_bounded(spec[key]) for key in
                                   ("stock_thickness_mm", "stepover_mm", "max_span_mm", "safety_z_mm"))
        if any(v <= _XY_TOL for v in (diameter, stock, step, span, safe)) or step > diameter:
            raise ValueError("厚度、步距、段长和虚拟安全 Z 须为可表示正值，且步距不得超过刀径。")
    except (KeyError, TypeError, ValueError, OverflowError) as error:
        raise WorkbenchError("INVALID_RELIEF_FINISHING_SETUP", str(error)) from error

    return {"units": "mm", "bounds_work_mm": bounds, "tool": tool,
            "frame": {"frame_id": frame_id, "origin_drawing_xy_mm": origin,
                      "xy_axes": "drawing_xy_aligned", "z_zero": "stock_top", "design_height_at_stock_top_mm": top},
            "stock_thickness_mm": stock, "stepover_mm": step, "max_span_mm": span, "safety_z_mm": safe}


def _up(value: Fraction) -> float:
    q = float(value)
    return nextafter(q, inf) if Fraction(q) < value else q


def _down(value: Fraction) -> float:
    q = float(value)
    return nextafter(q, -inf) if Fraction(q) > value else q


def _positions(low: Fraction, high: Fraction, spacing: Fraction, divisions_limit: int):
    """Directed inward ends and verified step size after binary64 conversion."""
    if high <= low:
        raise WorkbenchError("RELIEF_TOOL_CLEARANCE", "刀具在指定加工矩形中没有有效的刀心区域。")
    divisions = ceil((high - low) / (spacing - min(spacing / 100, Fraction(1e-9))))
    if not 1 <= divisions <= divisions_limit:
        raise WorkbenchError("TOOLPATH_LIMIT", "浮雕走线超过扫描行或分段数量上限。")
    result = [_up(low), *(float(low + (high - low) * Fraction(i, divisions))
                            for i in range(1, divisions)), _down(high)]
    if any(not 0 < Fraction(b) - Fraction(a) <= spacing for a, b in zip(result, result[1:])):
        raise WorkbenchError("RELIEF_FINISHING_PRECISION", "工件坐标不能正确保留扫描步距或线段长度。")
    return result


class _Surface:
    """Exact bilinear patches from finite stored binary32 samples."""

    def __init__(self, grid: HeightGrid, reference: Fraction):
        if grid.z_basis != DESIGN_Z:
            raise WorkbenchError("RELIEF_DESIGN_DATUM_REQUIRED", "该网格的设计高度基准尚未声明，不能猜作已知工件高度。")
        if grid.nx < 2 or grid.ny < 2:
            raise WorkbenchError("INVALID_RELIEF_GRID", "浮雕精加工须使用至少两行两列的高度网格。")
        self.grid = grid
        self.x, self.y = map(Fraction, grid.origin_xy_mm)
        self.dx, self.dy = map(Fraction, grid.pitch_xy_mm)
        self.last_x = self.x + self.dx * (grid.nx - 1)
        self.last_y = self.y + self.dy * (grid.ny - 1)
        self.reference = reference
        self._sample_cache = {}
        self._budget = _MAX_EVALUATIONS

    def _samples(self, ix, iy):
        index = iy * self.grid.nx + ix
        if index not in self._sample_cache:
            (z,) = _Z_SAMPLE.unpack_from(self.grid.elevations, index * _Z_SAMPLE.size)
            self._sample_cache[index] = Fraction(z) - self.reference
        return self._sample_cache[index]

    @staticmethod
    def _interior_indices(low, high, origin, pitch):
        return range(floor((low - origin) / pitch) + 1, ceil((high - origin) / pitch))

    def _height(self, x, y):
        u, v = (x - self.x) / self.dx, (y - self.y) / self.dy
        ix, iy = min(floor(u), self.grid.nx - 2), min(floor(v), self.grid.ny - 2)
        fx, fy = u - ix, v - iy
        a, b = self._samples(ix, iy), self._samples(ix + 1, iy)
        c, d = self._samples(ix, iy + 1), self._samples(ix + 1, iy + 1)
        return ((1 - fx) * a + fx * b) * (1 - fy) + ((1 - fx) * c + fx * d) * fy

    def envelope(self, left, bottom, right, top):
        if not self.x <= left < right <= self.last_x or not self.y <= bottom < top <= self.last_y:
            raise WorkbenchError("RELIEF_FINISHING_BOUNDS", "刀具连续扫掠所需的数据超出了原生网格。")
        xs = self._interior_indices(left, right, self.x, self.dx)
        ys = self._interior_indices(bottom, top, self.y, self.dy)
        need = (len(xs) + 2) * (len(ys) + 2)
        if need > self._budget:
            raise WorkbenchError("TOOLPATH_LIMIT", "浮雕包络检查超出采样工作量上限，请缩小区域。")
        self._budget -= need
        x_knots = (left, *(self.x + i * self.dx for i in xs), right)
        low = high = None
        # A bilinear patch reaches both extrema at corners of every clipped
        # rectangular piece. The Cartesian breakpoint set covers all pieces.
        for y in (bottom, *(self.y + i * self.dy for i in ys), top):
            for x in x_knots:
                value = self._height(x, y)
                low = value if low is None else min(low, value)
                high = value if high is None else max(high, value)
        return low, high


def _drawing_interval(value: float, origin: float):
    represented = Fraction(value) + Fraction(origin)
    returned = Fraction(value + origin)
    if abs(returned - represented) > _XY_TOL:
        raise WorkbenchError("RELIEF_FINISHING_PRECISION", "浮雕刀心坐标映回图纸时精度不足。")
    return min(represented, returned), max(represented, returned)


def _append_row(steps, cursor, row_index, y, xs, roofs, safe):
    # Adjacent segments share precisely one XY/Z vertex. Each of its Z
    # values is at or above both incident segment maxima; a linear ramp
    # between them is therefore bounded over the entire continuous span.
    z = [_up(roofs[0][1]), *(_up(max(a[1], b[1])) for a, b in zip(roofs, roofs[1:])), _up(roofs[-1][1])]
    vertices = [(x, y, depth) for x, depth in zip(xs, z, strict=True)]
    indices = range(len(roofs))
    if row_index % 2:
        vertices.reverse()
        indices = reversed(indices)
    start = vertices[0]
    incoming = (*start[:2], safe)
    if cursor is not None and cursor != incoming:
        steps.append(ReliefStep("connect", cursor, incoming, row_index))
    steps.append(ReliefStep("approach", incoming, start, row_index))
    for index, a, b in zip(indices, vertices[:-1], vertices[1:], strict=True):
        low, high = roofs[index]
        residual = max(Fraction(a[2]), Fraction(b[2])) - low
        steps.append(ReliefStep("cut", a, b, row_index, index, (_down(low), _up(high)), _up(residual)))
    finish = vertices[-1]
    cursor = (*finish[:2], safe)
    steps.append(ReliefStep("retract", finish, cursor, row_index))
    return cursor


def generate(grid: HeightGrid, spec: dict) -> tuple[ReliefStep, ...]:
    """Produce typed 3D lines only. No persistence, simulation or controller parameter."""
    frame = spec["frame"]
    ox, oy = frame["origin_drawing_xy_mm"]
    l, b, r, t = map(Fraction, spec["bounds_work_mm"])
    dl, db, dr, dt = l + Fraction(ox), b + Fraction(oy), r + Fraction(ox), t + Fraction(oy)
    surface = _Surface(grid, Fraction(frame["design_height_at_stock_top_mm"]))
    if not surface.x <= dl < dr <= surface.last_x or not surface.y <= db < dt <= surface.last_y:
        raise WorkbenchError("RELIEF_FINISHING_BOUNDS", "指定的完整加工矩形必须落在原生网格内。")
    if any(abs(value) > _LIMIT_MM for value in (dl, db, dr, dt)):
        raise WorkbenchError("RELIEF_FINISHING_PRECISION", "图纸加工区域超出本阶段支持的毫米坐标范围。")
    radius = Fraction(spec["tool"]["diameter_mm"]) / 2
    # The tiny inward reserve preserves the rectangle under the overlay's
    # coordinate addition; physical clearance is verified without rounding.
    inset = radius + _XY_TOL
    xs = _positions(l + inset, r - inset, Fraction(spec["max_span_mm"]), MAX_CUTS)
    ys = _positions(b + inset, t - inset, Fraction(spec["stepover_mm"]), MAX_ROWS - 1)
    if (len(xs) - 1) * len(ys) > MAX_CUTS:
        raise WorkbenchError("TOOLPATH_LIMIT", "浮雕精加工切削段总数超出上限。")
    x_drawing = [_drawing_interval(x, ox) for x in xs]
    y_drawing = [_drawing_interval(y, oy) for y in ys]
    dx_limit, dy_limit = Fraction(spec["max_span_mm"]), Fraction(spec["stepover_mm"])
    for intervals, spacing in ((x_drawing, dx_limit), (y_drawing, dy_limit)):
        if any(not (0 < ln - hp and hn - lp <= spacing)
               for (lp, hp), (ln, hn) in zip(intervals, intervals[1:])):
            raise WorkbenchError("RELIEF_FINISHING_PRECISION", "图纸往返坐标不能保证段距或行距。")

    safe = spec["safety_z_mm"]
    stock_bottom = -Fraction(spec["stock_thickness_mm"])
    cursor = None
    steps = []
    for row_index, (y, (yl, yh)) in enumerate(zip(ys, y_drawing, strict=True)):
        roofs = []
        low_y, high_y = yl - radius, yh + radius
        for (left, _), (_, right) in zip(x_drawing, x_drawing[1:]):
            x_min, x_max = left - radius, right + radius
            if not dl <= x_min < x_max <= dr or not db <= low_y < high_y <= dt:
                raise WorkbenchError("RELIEF_FINISHING_BOUNDS", "完整刀具扫掠区域不能越过选定加工矩形。")
            # Entire disk sweep of every point on the straight line is
            # contained within this square-based XY enclosure.
            low, high = surface.envelope(x_min, low_y, x_max, high_y)
            if low < stock_bottom or high > 0:
                raise WorkbenchError("RELIEF_FINISHING_Z_RANGE", "该扫掠区域转换后的浮雕高程超出了声明毛坯的上下表面。")
            roofs.append((low, high))

        cursor = _append_row(steps, cursor, row_index, y, xs, roofs, safe)
    return tuple(steps)


def corner_parameters(params, corner_cutout_work_mm):
    """One removed rectangle touching exactly two adjacent original outer sides."""
    try:
        if type(corner_cutout_work_mm) not in (list, tuple) or len(corner_cutout_work_mm) != 4:
            raise ValueError("缺角须明确给出四个工件毫米边界。")
        a, b, c, d = corner = list(map(_bounded, corner_cutout_work_mm))
        l, low, r, high = params["bounds_work_mm"]
        if (not (l <= a < c <= r and low <= b < d <= high)
                or (l == a) == (r == c) or (low == b) == (high == d)):
            raise ValueError("仅支持从原矩形相邻两边移去一个正矩形缺角；不接受内部孔、边中缺口、整边或越界。")
    except (TypeError, ValueError, OverflowError) as error:
        raise WorkbenchError("INVALID_RELIEF_L_BOUNDARY", str(error)) from error
    return corner


def _corner_arms(outer, corner, opens_left, opens_bottom):
    l, b, r, t = outer
    cl, cb, cr, ct = corner
    vertical = (cr, cb, r, ct) if opens_left else (l, cb, cl, ct)
    horizontal = (cl, ct, cr, t) if opens_bottom else (cl, b, cr, cb)
    return vertical, horizontal


def _inset(bounds, reserve):
    a, b, c, d = bounds
    return a + reserve, b + reserve, c - reserve, d - reserve


def _positive_bounds(bounds):
    a, b, c, d = bounds
    return a < c and b < d


def _project_axis(value, origin, *, label="L 边界"):
    """Hull of canonical, displayed and retranslated endpoint coordinates."""
    shown = value + origin
    roundtrip = Fraction(shown - origin)
    work, shift = Fraction(value), Fraction(origin)
    lo, hi = _drawing_interval(value, origin)
    if abs(roundtrip - work) > _XY_TOL:
        raise WorkbenchError("RELIEF_FINISHING_PRECISION", f"浮雕 {label}工件坐标往返失精。")
    return ((min(work, lo-shift, roundtrip), max(work, hi-shift, roundtrip)),
            (min(lo, roundtrip+shift), max(hi, roundtrip+shift)))


def _projected_spacing(projected, limit, *, label="L 边界"):
    # All possible adjacent endpoints in both frames must remain distinct and within the declared pitch/span.
    if any(not 0 < following[0] - current[1] or following[1] - current[0] > limit
           for left, right in zip(projected, projected[1:])
           for current, following in zip(left, right, strict=True)):
        raise WorkbenchError("RELIEF_FINISHING_PRECISION", f"{label}往返坐标不能保持声明的行距或段长。")


def _l_swept_box(left, right, y, radius, outer, corner):
    x0, y0, x1, y1 = left[0]-radius, y[0]-radius, right[1]+radius, y[1]+radius
    a, b, c, d = outer
    p, q, r, s = corner
    # A rectangular enclosure of the entire flat-end disk sweep must avoid
    # the original closed missing box, not just keep its centre or endpoints out.
    if (not (a < x0 < x1 < c and b < y0 < y1 < d)
            or not (x1 < p or x0 > r or y1 < q or y0 > s)):
        raise WorkbenchError("RELIEF_FINISHING_BOUNDS", "完整刀具方形扫掠界在原 L 边界内净距不足，不能进入或接触缺角。")
    return x0, y0, x1, y1


def _band_witness(left, right, y, arm):
    a, b, c, d = arm
    return b < y[0] <= y[1] < d and max(a, left[1]) < min(c, right[0])


def generate_l_boundary(grid: HeightGrid, spec: dict, corner_cutout_work_mm: list[float]) -> tuple[ReliefStep, ...]:
    """Use the unchanged S19 envelopes and Z joins on one bounded concave scan domain."""
    frame = spec["frame"]
    ox, oy = frame["origin_drawing_xy_mm"]
    shift = tuple(map(Fraction, (ox, oy, ox, oy)))
    outer, corner = (tuple(map(Fraction, values)) for values in (spec["bounds_work_mm"], corner_cutout_work_mm))
    opens_left, opens_bottom = corner[0] == outer[0], corner[1] == outer[1]
    exact_outer, exact_corner = [tuple(a + origin for a, origin in zip(box, shift, strict=True))
                                 for box in (outer, corner)]
    drawn_outer, drawn_corner = [tuple(Fraction(float(v)) for v in box) for box in (exact_outer, exact_corner)]
    return_outer, return_corner = [tuple(Fraction(float(v) - float(o)) for v, o in zip(box, shift, strict=True))
                                   for box in (drawn_outer, drawn_corner)]
    domains = ((outer, corner), (exact_outer, exact_corner), (drawn_outer, drawn_corner),
               (return_outer, return_corner))
    surface = _Surface(grid, Fraction(frame["design_height_at_stock_top_mm"]))
    for bounds in (exact_outer, drawn_outer):
        a, b, c, d = bounds
        if any(abs(v) > _LIMIT_MM for v in bounds):
            raise WorkbenchError("RELIEF_FINISHING_PRECISION", "图纸 L 边界超出支持的毫米坐标范围。")
        if not _positive_bounds(bounds):
            raise WorkbenchError("RELIEF_FINISHING_PRECISION", "L 外框在图纸坐标中不可表示。")
        if not (surface.x <= a < c <= surface.last_x and surface.y <= b < d <= surface.last_y):
            raise WorkbenchError("RELIEF_FINISHING_BOUNDS", "选定原 L 的完整外部范围须落在原生网格内。")
    radius = Fraction(spec["tool"]["diameter_mm"]) / 2
    reserve = radius + 2 * _XY_TOL
    arms = tuple(tuple(_inset(box, reserve) for box in _corner_arms(*domain, opens_left, opens_bottom))
                 for domain in domains)
    if not all(_positive_bounds(box) for pair in arms for box in pair):
        raise WorkbenchError("RELIEF_TOOL_CLEARANCE", "L 的两条原臂延伸区须各有可表示的正刀心范围。")
    left, bottom, right, top = _inset(outer, reserve)
    cx0, cy0, cx1, cy1 = _inset(corner, -reserve)
    dx, dy = Fraction(spec["max_span_mm"]), Fraction(spec["stepover_mm"])
    ys = set(_positions(bottom, top, dy, MAX_ROWS-1))
    ys.update(float((box[1]+box[3])/2) for box in arms[0])
    if len(ys) > MAX_ROWS:
        raise WorkbenchError("TOOLPATH_LIMIT", "L 边界的浮雕精加工扫描行超出上限。")
    ys = sorted(ys)
    project_y = [_project_axis(y, oy) for y in ys]
    _projected_spacing(project_y, dy)
    row_x = {}
    candidates = []
    cut_count = 0
    for y in ys:
        span = (left, right)
        if cy0 <= Fraction(y) <= cy1:
            span = (max(left, cx1), right) if opens_left else (left, min(right, cx0))
        if span not in row_x:
            xs = _positions(*span, dx, MAX_CUTS)
            projected = [_project_axis(x, ox) for x in xs]
            _projected_spacing(projected, dx)
            row_x[span] = xs, projected
        xs, projected = row_x[span]
        cut_count += len(xs)-1
        if cut_count > MAX_CUTS:
            raise WorkbenchError("TOOLPATH_LIMIT", "L 边界的浮雕精加工切段超出上限。")
        candidates.append((xs, projected))

    safe, stock_bottom = spec["safety_z_mm"], -Fraction(spec["stock_thickness_mm"])
    cursor, steps, witnessed = None, [], [False, False]
    for row_index, (y, yy, (xs, xx)) in enumerate(zip(ys, project_y, candidates, strict=True)):
        roofs = []
        for left_x, right_x in zip(xx, xx[1:]):
            work = (left_x[0], right_x[0], yy[0])
            draw = (left_x[1], right_x[1], yy[1])
            frames = (work, draw, draw, work)
            _l_swept_box(*work, radius, *domains[0])
            draw_box = _l_swept_box(*draw, radius, *domains[1])
            _l_swept_box(*draw, radius, *domains[2])
            _l_swept_box(*work, radius, *domains[3])
            low, high = surface.envelope(*draw_box)
            if low < stock_bottom or high > 0:
                raise WorkbenchError("RELIEF_FINISHING_Z_RANGE", "该 L 边界扫掠区的浮雕高程超出毛坯上下表面。")
            roofs.append((low, high))
            for i in range(2):
                witnessed[i] = witnessed[i] or all(_band_witness(*values, pair[i])
                                                    for values, pair in zip(frames, arms, strict=True))
        cursor = _append_row(steps, cursor, row_index, y, xs, roofs, safe)
    if not all(witnessed):
        raise WorkbenchError("RELIEF_TOOL_CLEARANCE", "未在工件及回映图纸同时证实实际切段进入 L 的两条原臂延伸区。")
    return tuple(steps)
