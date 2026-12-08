"""Convert explicitly opted-in, complete XY DXF ellipses to bounded polygons."""

from fractions import Fraction
from math import dist, isqrt, tau

from .document import WorkbenchError
from .geometry import Polyline, Vertex, number
from .segments import EPSILON

MAX_ELLIPSE_VERTICES = 4096
MAX_FILE_ELLIPSE_VERTICES = 65536


def checked_ellipse_tolerance(value: object) -> float | None:
    if value is None:
        return None
    try:
        tolerance = number(value)
        if tolerance > 0:
            return tolerance
    except (ValueError, OverflowError):
        pass
    raise WorkbenchError("INVALID_ARGUMENT", "椭圆近似容差须为有限的正数（毫米）。")


def ellipse_polyline(entity, scale: float, tolerance: float, remaining: int) -> Polyline:
    fields = ("center", "major_axis", "ratio", "start_param", "end_param")
    if not all(entity.dxf.hasattr(field) for field in fields):
        raise ValueError("椭圆缺少必要的轴、中心或参数字段。")
    center, axis = entity.dxf.center, entity.dxf.major_axis
    if number(center.z) != 0 or number(axis.z) != 0:
        raise ValueError("椭圆含非零 Z。")
    if number(entity.dxf.start_param) != 0 or number(entity.dxf.end_param) != tau:
        raise ValueError("仅支持参数从 0 到 2π 的完整椭圆，不补椭圆弧。")
    ratio = Fraction(number(entity.dxf.ratio))
    if not 0 < ratio <= 1:
        raise ValueError("椭圆轴比必须大于零且不超过 1。")
    factor = Fraction(scale)
    cx, cy, ux, uy = (Fraction(number(v)) * factor for v in (center.x, center.y, axis.x, axis.y))
    if max(abs(ux), abs(uy)) * ratio <= EPSILON:
        raise ValueError("椭圆轴退化或低于工作台的几何分辨率。")
    vx, vy = -uy * ratio, ux * ratio

    # Rational points on each unit-circle quadrant use t = i / m with
    # angle 2 atan(t), so adjacent angles differ by at most 2/m.
    # Sagitta <= 1/(2*m*m); the ellipse map has norm |u| <= |ux|+|uy|.
    # Budget half for this geometric deviation, half for rounding the final vertices.
    budget = Fraction(tolerance) / 2
    needed = (abs(ux) + abs(uy)) / (2 * budget)
    m = isqrt(needed.numerator // needed.denominator)
    if m * m < needed:
        m += 1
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
