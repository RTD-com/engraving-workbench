"""Read-only S19 ball-tip roof over complete finite sweeps of a single rectangle."""

from dataclasses import dataclass, replace
from fractions import Fraction as F
import json
from math import ceil, floor, isfinite, isqrt

from . import relief_finishing as base
from .cam import canonical_digest
from .document import WorkbenchError
from .height_grid import HeightGrid

SCOPE = "offline_relief_ball_end_finishing_preview"
BASIS = "conservative_ball_surface_gap_upper_bound"
_CERTIFICATE = "continuous_grid_subtiles_ball_tip_roof_v1"
_AFFINE_CERTIFICATE = "continuous_native_affine_ball_tip_roof_v1"
_SUBDIVISIONS = 4
_STANDARD_SUBTILE_BUDGET = 30_000  # At most four exact interpolation evaluations per subtile.
_MAX_SUBTILES = _STANDARD_SUBTILE_BUDGET
_MAX_AFFINE_SAMPLES = 16_384
_ROOT_DENOMINATOR = 1 << 50


class _SubtileWorkLimit(WorkbenchError):
    """Only the legacy roof subdivision budget, not general path/geometry limits."""


class _AffineUnproven(Exception):
    """The native box cannot use the affine fallback; keep the original refusal."""


def _sqrt_upper(value: F) -> F:
    """Bound the root on exact integers, never by binary64 rounding."""
    scaled = value * _ROOT_DENOMINATOR**2
    low = isqrt(scaled.numerator // scaled.denominator)
    return F(low if low * low == scaled else low + 1, _ROOT_DENOMINATOR)


def _apart(a, b, c, d):
    return max(c - b, a - d, F(0))


@dataclass(frozen=True, slots=True)
class _Roof:
    minimum: F
    maximum: F
    tip_floor: F


class _BallSurface:
    """Use the native exact bilinear surface, not samples of the cutting motion."""

    def __init__(self, grid, stock_top, thickness, radius):
        self.surface = base._Surface(grid, stock_top)
        self.bottom = -thickness
        self.radius = radius
        self.radius_sq = radius**2
        self.subtiles = 0
        self._heights = {}

    @staticmethod
    def _axis(lo, hi, origin, pitch, interior):
        main = (lo, *(origin + pitch*i for i in interior), hi)
        return (*(a + (b-a)*F(k, _SUBDIVISIONS)
                  for a, b in zip(main, main[1:]) for k in range(_SUBDIVISIONS)), hi)

    def _height(self, x, y):
        key = x, y
        if key not in self._heights:
            self._heights[key] = self.surface._height(x, y)
        return self._heights[key]

    def roof(self, centres):
        x0, y0, x1, y1 = centres
        r = self.radius
        low_x, high_x, low_y, high_y = x0-r, x1+r, y0-r, y1+r
        s = self.surface
        if not (s.x <= low_x < high_x <= s.last_x and s.y <= low_y < high_y <= s.last_y):
            raise WorkbenchError("RELIEF_FINISHING_BOUNDS", "球刀整段扫掠所需的数据超出了原生网格。")
        ix = s._interior_indices(low_x, high_x, s.x, s.dx)
        iy = s._interior_indices(low_y, high_y, s.y, s.dy)
        self.subtiles += (len(ix)+1) * (len(iy)+1) * _SUBDIVISIONS**2
        if self.subtiles > _MAX_SUBTILES:
            raise _SubtileWorkLimit("TOOLPATH_LIMIT", "连续球刀包络超出子矩形核对预算，请缩小加工域。")
        xs = self._axis(low_x, high_x, s.x, s.dx, ix)
        ys = self._axis(low_y, high_y, s.y, s.dy, iy)
        xd = [(a, b, _apart(a, b, x0, x1)**2) for a, b in zip(xs, xs[1:])]
        minimum = maximum = tip = None
        for c, d in zip(ys, ys[1:]):
            dy_sq = _apart(c, d, y0, y1)**2
            for a, b, dx_sq in xd:
                distance_sq = dx_sq + dy_sq
                if distance_sq > self.radius_sq:
                    continue  # Strictly outside every possible ball footprint.
                # Within one bilinear cell all extrema are at tile corners.
                values = [self._height(x, y) for x in (a, b) for y in (c, d)]
                lo, hi = min(values), max(values)
                if lo < self.bottom or hi > 0:
                    raise WorkbenchError("RELIEF_FINISHING_Z_RANGE", "球刀扫掠包络内的原高程超出了声明的料顶或料底。")
                # Radius minus an UPPER root bound is a LOWER ball lift.
                # Distance to the entire centre enclosure is a lower bound
                # for every time and every point of this subtile.
                lift = max(F(0), r - _sqrt_upper(self.radius_sq-distance_sq))
                roof = max(self.bottom, hi-lift)
                minimum = lo if minimum is None else min(minimum, lo)
                maximum = hi if maximum is None else max(maximum, hi)
                tip = roof if tip is None else max(tip, roof)
        if minimum is None or maximum is None or tip is None:
            raise WorkbenchError("RELIEF_FINISHING_PRECISION", "未能建立完整球刀扫掠的高程包络。")
        return _Roof(minimum, maximum, tip)


def _ratio(value):
    return {"numerator": str(value.numerator), "denominator": str(value.denominator)}


@dataclass(frozen=True, slots=True)
class _AffineEvidence:
    indices: tuple[int, int, int, int]
    native_bounds: tuple[F, F, F, F]
    anchor: tuple[F, F, F]
    gradients: tuple[F, F]

    def height(self, x, y):
        ax, ay, z = self.anchor
        gx, gy = self.gradients
        return z+gx*(x-ax)+gy*(y-ay)

    def report(self):
        ix, iy, last_x, last_y = self.indices
        return {"trigger": "ordinary_legacy_subtile_work_limit",
                "native_node_bounds_inclusive": list(self.indices),
                "node_count": (last_x-ix+1)*(last_y-iy+1),
                "plane_anchor_drawing_x_y_and_work_z_exact": list(map(_ratio, self.anchor)),
                "work_z_gradients_by_drawing_x_y_exact": list(map(_ratio, self.gradients))}


def _certify_native_affine(surface, domain):
    lo_x, lo_y, hi_x, hi_y = domain
    # A clipped interpolation cell uses its four *native* corners. Include
    # all such nodes, even when the requested rectangle cuts through a cell.
    ix = floor((lo_x-surface.x)/surface.dx)
    iy = floor((lo_y-surface.y)/surface.dy)
    last_x = ceil((hi_x-surface.x)/surface.dx)
    last_y = ceil((hi_y-surface.y)/surface.dy)
    count = (last_x-ix+1)*(last_y-iy+1)
    if (not (0 <= ix < last_x < surface.grid.nx and 0 <= iy < last_y < surface.grid.ny)
            or count > _MAX_AFFINE_SAMPLES):
        raise _AffineUnproven
    value = surface._samples(ix, iy)
    delta_x = surface._samples(ix+1, iy)-value
    delta_y = surface._samples(ix, iy+1)-value
    for j in range(iy, last_y+1):
        row_origin = value+delta_y*(j-iy)
        for i in range(ix, last_x+1):
            if surface._samples(i, j) != row_origin+delta_x*(i-ix):
                raise _AffineUnproven
    x0, y0 = surface.x+ix*surface.dx, surface.y+iy*surface.dy
    x1, y1 = surface.x+last_x*surface.dx, surface.y+last_y*surface.dy
    return _AffineEvidence((ix, iy, last_x, last_y), (x0, y0, x1, y1), (x0, y0, value),
                           (delta_x/surface.dx, delta_y/surface.dy))


def _affine_roof(centres, evidence, bottom, radius, lift_upper):
    x0, y0, x1, y1 = centres
    lo_x, lo_y, hi_x, hi_y = x0-radius, y0-radius, x1+radius, y1+radius
    a, b, c, d = evidence.native_bounds
    if not (a <= lo_x < hi_x <= c and b <= lo_y < hi_y <= d):
        raise WorkbenchError("RELIEF_FINISHING_BOUNDS", "球刀整段扫掠超出已核原生仿射网格范围。")
    values = tuple(evidence.height(x, y) for x in (lo_x, hi_x) for y in (lo_y, hi_y))
    lo, hi = min(values), max(values)
    if lo < bottom or hi > 0:
        raise WorkbenchError("RELIEF_FINISHING_Z_RANGE", "球刀扫掠包络内的原高程超出了声明的料顶或料底。")
    centre_height = max(evidence.height(x, y) for x in (x0, x1) for y in (y0, y1))
    return _Roof(lo, hi, max(bottom, centre_height+lift_upper))


def _swept_box(left, right, yy, r, domain):
    centre = (left[0], yy[0], right[1], yy[1])
    x0, y0, x1, y1 = centre
    a, b, c, d = domain
    if not (a < x0-r < x1+r < c and b < y0-r < y1+r < d):
        raise WorkbenchError("RELIEF_FINISHING_BOUNDS", "球刀连续扫掠不能接触或超出已声明的工件矩形。")
    return centre


@dataclass(frozen=True, slots=True)
class BallPreview:
    path: base.ReliefSnapshot
    tip_floors: tuple[float | None, ...]
    subtile_count: int
    affine_evidence: _AffineEvidence | None = None

    @property
    def steps(self):
        return self.path.steps

    @property
    def plan_hash(self):
        return self.path.plan_hash

    def page(self, offset, limit):
        return self._report(offset, limit)

    def require_page(self, report, offset, limit):
        if type(report) is not dict or report != self._report(offset, limit):
            raise WorkbenchError("PREVIEW_MISMATCH", "球刀动作页不属于本次已核快照。")

    def _report(self, offset, limit):
        result = self.path.page(offset, limit)
        result.update(
            certificate=_CERTIFICATE, subtile_count=self.subtile_count,
            residual={"basis": BASIS, "max_upper_mm": self.path.residual_max_upper_mm,
                      "coverage_verified": False},
            coverage_verified=False, physical_verified=False, machine_ready=False,
            supports_save=False, supports_export=False, can_write_eng=False, writes_files=False,
        )
        if self.affine_evidence is not None:
            result["certificate"] = _AFFINE_CERTIFICATE
            result["affine_evidence"] = self.affine_evidence.report()
        for result_step in result["steps"]:
            result_step["nominal_ball_gap_upper_mm"] = result_step.pop("residual_upper_mm")
            result_step["ball_tip_floor_mm"] = self.tip_floors[result_step["index"]]
        return result



def _identity(document_id, revision, grid, boundary, params, steps, floors, subtiles, affine=None):
    inputs = {"certificate": _CERTIFICATE, "subtiles": subtiles, "tip_floors": floors,
              "base": base.plan_identity(document_id, revision, grid, SCOPE, boundary, params, steps)}
    if affine is not None:
        inputs.update(certificate=_AFFINE_CERTIFICATE, affine_evidence=affine.report())
    return canonical_digest(inputs)


def require_current(snapshot, grid, spec, document_id, revision):
    """Check a view's actual frozen sources and steps without solving again."""
    params = base.parameters(spec, _tool_kind="ball_end")
    if (not isinstance(snapshot, BallPreview) or not isinstance(snapshot.path, base.ReliefSnapshot)
            or snapshot.affine_evidence is not None):
        # The existing desktop and S20 readers must not consume a new
        # standalone-only proof or reinterpret any saved declaration.
        raise WorkbenchError("PREVIEW_MISMATCH", "球刀结果不是本次专用快照。")
    path = snapshot.path
    boundary = "ball-" + base.boundary_identity(params)
    cuts = [step for step in path.steps if step.motion == "cut"]
    if ((path.scope, path.document_id, path.revision, path.grid_id, path.boundary_id)
            != (SCOPE, document_id, revision, grid.id, boundary) or path.parameters != params
            or not cuts or path.cut_span_count != len(cuts)
            or path.residual_max_upper_mm != max(step.residual_upper_mm for step in cuts)
            or len(path.steps) != len(snapshot.tip_floors)
            or path.plan_hash != _identity(document_id, revision, grid, boundary, params, path.steps,
                                           snapshot.tip_floors, snapshot.subtile_count)):
        raise WorkbenchError("PREVIEW_MISMATCH", "球刀结果与当前网格、参数、动作或摘要不符。")


def build(grid: HeightGrid, spec: dict, document_id: str, revision: int) -> BallPreview:
    """Legacy-identity solver for shared S20 and desktop behavior."""
    return _build(grid, spec, document_id, revision)


def build_standalone(grid: HeightGrid, spec: dict, document_id: str, revision: int) -> BallPreview:
    """Only extend a workload that exceeded the ordinary legacy subtile budget."""
    try:
        return build(grid, spec, document_id, revision)
    except _SubtileWorkLimit as limit:
        # A deliberately lowered legacy cap remains a hard cap for the old
        # small workload; it must not activate the optimization.
        if _MAX_SUBTILES < _STANDARD_SUBTILE_BUDGET:
            raise
        try:
            return _build(grid, spec, document_id, revision, use_affine=True)
        except _AffineUnproven:
            raise limit from None


def _build(grid, spec, document_id, revision, *, use_affine=False):
    params = base.parameters(spec, _tool_kind="ball_end")
    frame = params["frame"]
    ox, oy = frame["origin_drawing_xy_mm"]
    shifts = tuple(map(F, (ox, oy, ox, oy)))
    work = tuple(map(F, params["bounds_work_mm"]))
    exact = tuple(v+shift for v, shift in zip(work, shifts, strict=True))
    shown = tuple(F(float(v)) for v in exact)
    returned = tuple(F(float(v)-float(shift)) for v, shift in zip(shown, shifts, strict=True))
    radius = F(params["tool"]["diameter_mm"])/2
    thickness = F(params["stock_thickness_mm"])
    bottom = -thickness
    setup = _BallSurface(grid, F(frame["design_height_at_stock_top_mm"]), thickness, radius)
    shape = setup.surface
    drawing_boxes = (exact, shown, tuple(v+shift for v, shift in zip(returned, shifts, strict=True)))
    for bounds in drawing_boxes:
        a, b, c, d = bounds
        if any(abs(v) > base._LIMIT_MM for v in bounds) or not base._positive_bounds(bounds):
            raise WorkbenchError("RELIEF_FINISHING_PRECISION", "球刀加工域在图纸或回映坐标中不可表示。")
        if not (shape.x <= a < c <= shape.last_x and shape.y <= b < d <= shape.last_y):
            raise WorkbenchError("RELIEF_FINISHING_BOUNDS", "声明的球刀加工矩形须完整在原生网格内。")
    # Exact work coordinates plus displayed and returned endpoints. A hull
    # enclosing these motion endpoints also encloses their whole interpolation.
    left, low, right, top = base._inset(work, radius + base._XY_TOL)
    dx, dy = F(params["max_span_mm"]), F(params["stepover_mm"])
    xs = base._positions(left, right, dx, base.MAX_CUTS)
    ys = base._positions(low, top, dy, base.MAX_ROWS-1)
    if (len(xs)-1)*len(ys) > base.MAX_CUTS:
        raise WorkbenchError("TOOLPATH_LIMIT", "球刀精加工切削段总数超出上限。")
    xx = [base._project_axis(x, ox, label="球刀") for x in xs]
    yy = [base._project_axis(y, oy, label="球刀") for y in ys]
    base._projected_spacing(xx, dx, label="球刀")
    base._projected_spacing(yy, dy, label="球刀")

    affine = None
    if use_affine:
        native_box = (min(box[0] for box in drawing_boxes), min(box[1] for box in drawing_boxes),
                      max(box[2] for box in drawing_boxes), max(box[3] for box in drawing_boxes))
        affine = _certify_native_affine(shape, native_box)
        gx, gy = affine.gradients
        # For a plane, maximize g·p - (R - sqrt(R²-|p|²)) over the
        # closed radius-R disk: R*(sqrt(1+|g|²)-1). Round the root out.
        lift_upper = radius*(_sqrt_upper(1+gx*gx+gy*gy)-1)

    safe = params["safety_z_mm"]
    steps, floors, cursor = [], [], None
    for row_index, (y, band) in enumerate(zip(ys, yy, strict=True)):
        roofs = []
        for x_left, x_right in zip(xx, xx[1:]):
            _swept_box(x_left[0], x_right[0], band[0], radius, work)
            _swept_box(x_left[0], x_right[0], band[0], radius, returned)
            draw = _swept_box(x_left[1], x_right[1], band[1], radius, exact)
            _swept_box(x_left[1], x_right[1], band[1], radius, shown)
            roofs.append(setup.roof(draw) if affine is None else _affine_roof(draw, affine, bottom, radius, lift_upper))
        start = len(steps)
        # Reuse the exact existing construction of common adjacent vertices
        # and virtual connections. The provisional flat residual is replaced.
        cursor = base._append_row(steps, cursor, row_index, y, xs,
                                  [(roof.minimum, roof.tip_floor) for roof in roofs], safe)
        for index in range(start, len(steps)):
            move = steps[index]
            if move.motion != "cut":
                floors.append(None)
                continue
            roof = roofs[move.span_index]
            floor = base._up(roof.tip_floor)
            # Across the actual ball footprint its lift is at most R. Include
            # it in the sky gap, rather than reusing the flat-tip residual.
            gap = base._up(max(F(move.start_mm[2]), F(move.end_mm[2])) + radius - roof.minimum)
            floors.append(floor)
            steps[index] = replace(move, surface_z_bounds_mm=(base._down(roof.minimum), base._up(roof.maximum)),
                                   residual_upper_mm=gap)

    _validate_steps(steps, floors, bottom, safe)
    cuts = [step for step in steps if step.motion == "cut"]
    boundary = "ball-" + base.boundary_identity(params)
    digest = _identity(document_id, revision, grid, boundary, params, steps, floors, setup.subtiles, affine)
    path = base.ReliefSnapshot(document_id, revision, grid.id, boundary, json.dumps(params, allow_nan=False),
                               digest, tuple(steps), len(cuts), max(step.residual_upper_mm for step in cuts), SCOPE)
    return BallPreview(path, tuple(floors), setup.subtiles, affine)


def _validate_steps(steps, floors, bottom, safe):
    if not steps or steps[0].motion != "approach" or steps[-1].motion != "retract":
        raise WorkbenchError("INVALID_TOOLPATH", "球刀路径缺少完整的起止。")
    previous = None
    for action, floor in zip(steps, floors, strict=True):
        a, b = action.start_mm, action.end_mm
        mode = action.motion
        valid = False
        if mode == "cut" and floor is not None:
            valid = (a[0] != b[0] and a[1] == b[1] and bottom <= floor <= min(a[2], b[2])
                     <= max(a[2], b[2]) <= 0 and isfinite(action.residual_upper_mm)
                     and action.residual_upper_mm >= 0)
        elif mode == "connect":
            valid = floor is None and a[:2] != b[:2] and a[2] == b[2] == safe
        elif mode == "approach":
            valid = floor is None and a[:2] == b[:2] and a[2] == safe and bottom <= b[2] <= 0
        elif mode == "retract":
            valid = floor is None and a[:2] == b[:2] and b[2] == safe and bottom <= a[2] <= 0
        if not valid or not all(map(isfinite, (*a, *b))) or (previous is not None and previous != a):
            raise WorkbenchError("INVALID_TOOLPATH", "球刀整段证据、进退刀或虚拟连线不成立。")
        previous = b
