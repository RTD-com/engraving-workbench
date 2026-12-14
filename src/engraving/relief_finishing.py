"""Design-only flat-end relief preview with certified conservative continuous spans."""

from dataclasses import dataclass
from fractions import Fraction
import json
from math import ceil, floor, inf, nextafter
from struct import Struct
from typing import Literal

from . import machining_setup
from .document import WorkbenchError
from .geometry import number, point
from .height_grid import DESIGN_Z, HeightGrid

SCOPE = "offline_relief_parallel_finishing_preview"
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

    @property
    def parameters(self) -> dict:
        # Never return mutable references to the sealed provenance.
        return json.loads(self.parameters_json)

    def page(self, offset: int, limit: int) -> dict:
        end = offset + limit
        return {"schema_version": 1, "scope": SCOPE, "units": "mm",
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


def _bounded(value):
    value = number(value)
    if abs(value) > _LIMIT_MM:
        raise ValueError("本阶段毫米数值须在正负一百万的安全表示范围内。")
    return value


def _fields(row, keys):
    if type(row) is not dict or row.keys() != set(keys.split()):
        raise ValueError("精加工参数字段缺失或包含未支持项。")


def parameters(spec):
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
        if tool["kind"] != "flat_end":
            raise ValueError("本阶段只支持明确声明的平底刀。")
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
    return tuple(steps)
