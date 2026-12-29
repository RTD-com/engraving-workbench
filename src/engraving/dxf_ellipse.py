"""Convert explicitly opted-in, XY DXF ellipses and ellipse arcs to bounded polylines."""

from fractions import Fraction
from math import dist, isqrt, tau

from .document import WorkbenchError
from .geometry import Polyline, Vertex, number
from .segments import EPSILON

MAX_ELLIPSE_VERTICES = 4096
MAX_FILE_ELLIPSE_VERTICES = 65536


def checked_ellipse_tolerance(value: object, *, arc: bool = False) -> float | None:
    if value is None:
        return None
    try:
        tolerance = number(value)
        if tolerance > 0:
            return tolerance
    except (ValueError, OverflowError):
        pass
    name = "椭圆弧" if arc else "椭圆"
    raise WorkbenchError("INVALID_ARGUMENT", f"{name}近似容差须为有限的正数（毫米）。")


def ellipse_parameters(entity) -> tuple[float, float]:
    if not all(entity.dxf.hasattr(field) for field in ("start_param", "end_param")):
        raise ValueError("椭圆缺少必要的起止参数字段。")
    return number(entity.dxf.start_param), number(entity.dxf.end_param)


def _axes(entity, scale: float):
    if not all(entity.dxf.hasattr(field) for field in ("center", "major_axis", "ratio")):
        raise ValueError("椭圆缺少必要的轴或中心字段。")
    center, axis = entity.dxf.center, entity.dxf.major_axis
    if number(center.z) != 0 or number(axis.z) != 0:
        raise ValueError("椭圆含非零 Z。")
    ratio = Fraction(number(entity.dxf.ratio))
    if not 0 < ratio <= 1:
        raise ValueError("椭圆轴比必须大于零且不超过 1。")
    factor = Fraction(scale)
    cx, cy, ux, uy = (Fraction(number(v)) * factor for v in (center.x, center.y, axis.x, axis.y))
    if max(abs(ux), abs(uy)) * ratio <= EPSILON:
        raise ValueError("椭圆轴退化或低于工作台的几何分辨率。")
    return cx, cy, ux, uy, -uy * ratio, ux * ratio


def _ceil_sqrt(value: Fraction) -> int:
    n = isqrt(value.numerator // value.denominator)
    return n + (n * n < value)


def ellipse_polyline(entity, scale: float, tolerance: float, remaining: int) -> Polyline:
    if ellipse_parameters(entity) != (0, tau):
        raise ValueError("仅支持参数从 0 到 2π 的完整椭圆，不补椭圆弧。")
    return bounded_full_ellipse(_axes(entity, scale), tolerance, remaining)


def bounded_full_ellipse(axes, tolerance: float, remaining: int = MAX_ELLIPSE_VERTICES) -> Polyline:
    """Exact centre and two perpendicular, positively ordered axes, major first."""
    cx, cy, ux, uy, vx, vy = axes

    # Rational points on each unit-circle quadrant use t = i / m with
    # angle 2 atan(t), so adjacent angles differ by at most 2/m.
    # Sagitta <= 1/(2*m*m); the ellipse map has norm |u| <= |ux|+|uy|.
    # Budget half for this geometric deviation, half for rounding the final vertices.
    budget = Fraction(tolerance) / 2
    m = _ceil_sqrt((abs(ux) + abs(uy)) / (2 * budget))
    if 4 * m > min(MAX_ELLIPSE_VERTICES, remaining):
        raise ValueError("椭圆近似顶点超出单实体或整图上限。")

    points = []
    rays = []
    for quadrant in range(4):
        for i in range(m):
            denominator = m * m + i * i
            x, y = Fraction(m * m - i * i, denominator), Fraction(2 * i * m, denominator)
            x, y = ((x, y), (-y, x), (-x, -y), (y, -x))[quadrant]
            px, py = cx + ux * x + vx * y, cy + uy * x + vy * y
            fx, fy = number(float(px)), number(float(py))
            rx, ry = Fraction(fx), Fraction(fy)
            if abs(rx - px) + abs(ry - py) > budget:
                raise ValueError("坐标舍入已超出椭圆近似预算。")
            points.append(Vertex(fx, fy))
            dx, dy = rx - cx, ry - cy
            rays.append((dx, dy, dy < 0 or (not dy and dx < 0)))

    # The rounded vertices must still form one turn around the exact centre.
    # Each chord then stays in its own angular sector, so no crossing is possible.
    wraps = 0
    for i, (x, y, lower) in enumerate(rays):
        nx, ny, next_lower = rays[(i + 1) % len(rays)]
        if x * ny <= y * nx or dist(points[i].xy, points[(i + 1) % len(points)].xy) <= EPSILON:
            raise ValueError("椭圆近似产生退化或重叠边。")
        wraps += lower and not next_lower
    if wraps != 1:
        raise ValueError("椭圆近似不能形成单一闭环。")
    return Polyline(tuple(points), closed=True)

# Trig at bounded radian angles using deterministic signed fixed-point arithmetic.
_TRIG_SCALE = 1 << 120
_TRIG_ERROR = Fraction(1, 1 << 100)


def _unit_at(parameter: Fraction) -> tuple[Fraction, Fraction]:
    angle = (parameter * _TRIG_SCALE).__floor__()
    square, unit_squared = angle * angle, _TRIG_SCALE ** 2
    cos_sum = cos_term = _TRIG_SCALE
    sin_sum = sin_term = angle
    for k in range(2, 63, 2):
        cos_term = (-cos_term * square) // (unit_squared * k * (k - 1))
        sin_term = (-sin_term * square) // (unit_squared * k * (k + 1))
        cos_sum += cos_term
        sin_sum += sin_term
    # For |angle| < 7, consecutive term error amplification is bounded by
    # 49/(k*(k-1)): the first step rounds by <1 unit, the next three errors
    # are <6, 11 and 11 units, and later errors remain <16 units. Sine's
    # denominators are larger. Total term error <512 units, plus one unit
    # for quantizing the exact parameter (sin and cos are 1-Lipschitz).
    # Taylor remainder is <= 7**63/63! (sine uses one further term),
    # so these contributions together are strictly below _TRIG_ERROR.
    return Fraction(cos_sum, _TRIG_SCALE), Fraction(sin_sum, _TRIG_SCALE)


def ellipse_arc_polyline(entity, scale: float, tolerance: float, remaining: int) -> Polyline:
    start, end = ellipse_parameters(entity)
    if not 0 <= start < end <= tau or (start, end) == (0, tau):
        raise ValueError("仅支持正向非绕回的开放椭圆弧，参数须在 0 到 2π 内。")
    cx, cy, ux, uy, vx, vy = _axes(entity, scale)
    a = Fraction(start)
    span = Fraction(end) - a
    radius_bound = abs(ux) + abs(uy)
    budget = Fraction(tolerance) / 2
    # The vector interpolation error is <= max |r''| * step**2 / 8,
    # with max |r''| <= radius_bound. Also cap angular steps at 1.5 rad.
    n = max(_ceil_sqrt(radius_bound * span ** 2 / (8 * budget)), (span * 2 / 3).__ceil__())
    if n + 1 > min(MAX_ELLIPSE_VERTICES, remaining):
        raise ValueError("椭圆弧近似顶点超出单实体或整图上限。")
    trig_error = (radius_bound + abs(vx) + abs(vy)) * _TRIG_ERROR
    if trig_error >= budget:
        raise ValueError("数值精度不足以保证椭圆弧近似容差。")

    points: list[Vertex] = []
    rays: list[tuple[Fraction, Fraction]] = []
    for i in range(n + 1):
        x, y = _unit_at(a + span * i / n)
        px, py = cx + ux * x + vx * y, cy + uy * x + vy * y
        fx, fy = number(float(px)), number(float(py))
        rx, ry = Fraction(fx), Fraction(fy)
        if abs(rx - px) + abs(ry - py) + trig_error > budget:
            raise ValueError("坐标舍入已超出椭圆弧近似预算。")
        points.append(Vertex(fx, fy))
        rays.append((rx - cx, ry - cy))

    if dist(points[0].xy, points[-1].xy) <= EPSILON:
        raise ValueError("开放椭圆弧的两端无法区分，不自动闭合。")
    sx, sy = rays[0]
    lower = False
    for i, ((x, y), (nx, ny)) in enumerate(zip(rays, rays[1:])):
        cross = sx * ny - sy * nx
        dot = sx * nx + sy * ny
        next_lower = cross < 0 or (not cross and dot < 0)
        # Strictly increasing angular sectors, and no second crossing of
        # the starting ray after rounding: the open chain cannot overlap.
        if (x * ny <= y * nx or dist(points[i].xy, points[i + 1].xy) <= EPSILON
                or (lower and not next_lower) or (not cross and dot >= 0)):
            raise ValueError("椭圆弧近似的端点或相邻线段退化、重叠。")
        lower = next_lower
    return Polyline(tuple(points), closed=False)
