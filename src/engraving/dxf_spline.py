"""Convert the explicit single-span planar cubic subset of DXF SPLINE."""

from math import ulp

from .curve_sampling import flatten_bezier
from .document import WorkbenchError
from .geometry import Polyline, Vertex, number

MAX_SPLINE_VERTICES = 4096
MAX_FILE_SPLINE_VERTICES = 65536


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


def cubic_polyline(entity, scale: float, tolerance: float, remaining: int) -> Polyline:
    if (entity.dxf.degree != 3 or entity.dxf.flags & ~8 or len(entity.control_points) != 4
            or len(entity.knots) != 8 or len(entity.weights) or len(entity.fit_points)
            or entity.dxf.hasattr("start_tangent") or entity.dxf.hasattr("end_tangent")):
        raise ValueError("仅支持四控制点、无权重和拟合点的单跨度开放三次样条。")
    knots = tuple(number(k) for k in entity.knots)
    if not knots[0] < knots[-1] or knots != (knots[0],) * 4 + (knots[-1],) * 4:
        raise ValueError("样条需要首尾各重复四次的夹持节点。")
    controls = []
    for x, y, z in entity.control_points:
        if z != 0:
            raise ValueError("样条含非零 Z 坐标。")
        controls.append((number(float(x) * scale), number(float(y) * scale)))
    if controls[0] == controls[-1]:
        raise ValueError("样条端点重合，不能作为开放折线导入。")
    # Leave room for coordinate rounding and repeated binary subdivisions; the
    # finite-chord test uses only half the requested tolerance.
    resolution = max(ulp(v) for point in controls for v in point)
    chord_tolerance = tolerance / 2
    if chord_tolerance <= 512 * resolution:
        raise ValueError("样条坐标精度不足以满足指定的毫米容差。")
    limit = min(MAX_SPLINE_VERTICES, remaining)
    if limit < 2:
        raise ValueError("样条近似顶点数超过上限。")
    points = [controls[0]]
    for point in flatten_bezier(controls, chord_tolerance):
        if len(points) >= limit:
            raise ValueError("样条近似顶点数超过上限。")
        if point == points[-1]:
            raise ValueError("样条近似产生零长线段。")
        points.append(point)
    return Polyline(tuple(Vertex(*point) for point in points), False)
