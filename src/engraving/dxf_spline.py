"""Convert explicitly opted-in, clamped planar cubic DXF SPLINE entities."""

from collections.abc import Iterator
from fractions import Fraction
from math import dist, ulp

from .curve_sampling import flatten_bezier
from .document import WorkbenchError
from .geometry import Point, Polyline, Vertex, number
from .regions import validate_simple_ring
from .segments import EPSILON

MAX_SPLINE_CONTROLS = 64
MAX_SPLINE_VERTICES = 4096
MAX_FILE_SPLINE_VERTICES = 65536

type RationalPoint = tuple[Fraction, Fraction]


def checked_tolerance(value: object) -> float | None:
    if value is None:
        return None
    try:
        tolerance = number(value)
        if tolerance > 0:
            return tolerance
    except (ValueError, OverflowError):
        pass
    raise WorkbenchError("INVALID_ARGUMENT", "样条近似容差须为有限的正数（毫米）。")


def _bezier_spans(controls: list[Point], knots: tuple[float, ...]) -> Iterator[list[Point]]:
    if len(controls) == 4:
        yield controls
        return

    # Keep the DXF knot and millimetre-coordinate floats exact through the
    # conversion. Only the resulting Bézier controls are rounded to float.
    u = tuple(Fraction(k) for k in knots)
    p: list[RationalPoint] = [(Fraction(x), Fraction(y)) for x, y in controls]
    active = u[3:-3]
    if any((b - a) * 10**12 <= active[-1] - active[0] for a, b in zip(active, active[1:])):
        raise ValueError("开放样条的内部节点须为严格递增且可分辨的单重节点。")

    def de_boor(t: Fraction, span: int) -> RationalPoint:
        data = p[span - 3:span + 1]
        for depth in range(1, 4):
            for j in range(3, depth - 1, -1):
                i = span - 3 + j
                alpha = (t - u[i]) / (u[i + 4 - depth] - u[i])
                lx, ly = data[j - 1]
                rx, ry = data[j]
                data[j] = (lx + alpha * (rx - lx), ly + alpha * (ry - ly))
        return data[-1]

    start = p[0]
    for i in range(3, len(p)):
        step = (u[i + 1] - u[i]) / 3
        q1 = de_boor(u[i] + step, i)
        q2 = de_boor(u[i + 1] - step, i)
        end = de_boor(u[i + 1], i)
        # Recover the two inner controls by exactly solving the two Bernstein
        # equations at t=1/3 and t=2/3. This is an exact change of basis for a
        # cubic on a knot span, not a curve fitted to sampled points.
        inner1, inner2 = [], []
        for a, b, c, d in zip(start, q1, q2, end):
            lhs1, lhs2 = 27 * b - 8 * a - d, 27 * c - a - 8 * d
            inner1.append((2 * lhs1 - lhs2) / 18)
            inner2.append((2 * lhs2 - lhs1) / 18)
        yield [(number(float(x)), number(float(y))) for x, y in (start, inner1, inner2, end)]
        start = end


def _validate_closed_controls(controls: list[Point]) -> None:
    if controls[0] != controls[-1]:
        raise ValueError("闭合样条的首尾控制点必须在源文件中精确同点，不作吸附或补线。")
    # For P0 == P3, a closed cubic with noncollinear remaining controls is
    # injective for 0<t<1: in the (P1-P0, P2-P0) basis, y/x = t/(1-t).
    origin, a, b = [tuple(map(Fraction, p)) for p in controls[:3]]
    ux, uy = a[0] - origin[0], a[1] - origin[1]
    vx, vy = b[0] - origin[0], b[1] - origin[1]
    if ux * vy == uy * vx:
        raise ValueError("闭合样条的控制点共线或重合，不能形成有效轮廓。")


def cubic_polyline(entity, scale: float, tolerance: float, remaining: int) -> Polyline:
    count = len(entity.control_points)
    flags = entity.dxf.flags
    closed = bool(flags & 1)
    if (entity.dxf.degree != 3 or flags & ~9 or not 4 <= count <= MAX_SPLINE_CONTROLS
            or len(entity.knots) != count + 4 or len(entity.weights) or len(entity.fit_points)
            or entity.dxf.hasattr("start_tangent") or entity.dxf.hasattr("end_tangent")):
        raise ValueError("仅支持非周期、4–64 控制点、无权重和拟合点的三次样条。")
    if closed and count != 4:
        raise ValueError("闭合样条目前只支持四控制点的单跨度三次曲线。")
    knots = tuple(number(k) for k in entity.knots)
    if (not knots[0] < knots[-1] or knots[:4] != (knots[0],) * 4 or knots[-4:] != (knots[-1],) * 4):
        raise ValueError("样条需要首尾各重复四次的夹持节点。")
    source_controls = []
    for x, y, z in entity.control_points:
        if z != 0:
            raise ValueError("样条含非零 Z 坐标。")
        source_controls.append((number(float(x)), number(float(y))))
    if closed:
        _validate_closed_controls(source_controls)
    controls = [(number(x * scale), number(y * scale)) for x, y in source_controls]
    if not closed and controls[0] == controls[-1]:
        raise ValueError("样条端点重合，不能作为开放折线导入。")
    # Leave room for coordinate rounding and repeated binary subdivisions; the
    # finite-chord test uses only half the requested tolerance.
    resolution = max(ulp(v) for point in controls for v in point)
    chord_tolerance = tolerance / 2
    if chord_tolerance <= 512 * resolution:
        raise ValueError("样条坐标精度不足以满足指定的毫米容差。")
    limit = min(MAX_SPLINE_VERTICES, remaining)
    if limit < (3 if closed else 2):
        raise ValueError("样条近似顶点数超过上限。")
    points = [controls[0]]
    for span in _bezier_spans(controls, knots):
        if span[0] != points[-1]:
            raise ValueError("样条的分段端点不连续。")
        for point in flatten_bezier(span, chord_tolerance):
            if len(points) >= limit + int(closed):
                raise ValueError("样条近似顶点数超过上限。")
            if point == points[-1]:
                if closed and len(points) == 1:
                    raise ValueError("样条近似的顶点不足以封闭轮廓。")
                raise ValueError("样条近似产生零长线段。")
            points.append(point)
    if points[-1] != controls[-1]:
        raise ValueError("样条近似未保留末端坐标。")
    if closed:
        if len(points) < 4:
            raise ValueError("样条近似的顶点不足以封闭轮廓。")
        if any(dist(a, b) <= EPSILON for a, b in zip(points, points[1:])):
            raise ValueError("样条近似产生退化边。")
        points.pop()  # The POLYLINE closed flag supplies the last edge.
        if len(set(points)) != len(points):
            raise ValueError("样条近似产生重复顶点。")
    geometry = Polyline(tuple(Vertex(*point) for point in points), closed)
    if closed:
        validate_simple_ring(geometry)
    return geometry
