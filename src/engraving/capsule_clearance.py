"""Read-only wall proof for an existing axis-aligned stadium and two circles."""

from dataclasses import dataclass
from fractions import Fraction
from math import isqrt

from .capsule_mounting_plate import _lower_bound_mm
from .constructions import _CAPSULE_COORD_LIMIT_MM, _CAPSULE_MIN_FEATURE_MM
from .document import WorkbenchError
from .geometry import Circle, Polyline, number, point


type ExactXY = tuple[Fraction, Fraction]
_BOUND_SCALE = 10**9
_OUTLINE_ERROR = "UNSUPPORTED_CAPSULE_OUTLINE"
_HOLE_ERROR = "INVALID_CAPSULE_HOLE"


@dataclass(frozen=True, slots=True)
class _CapsuleAxis:
    major: int
    low: Fraction
    high: Fraction
    across: Fraction
    radius: Fraction


def _outline_error(message: str) -> WorkbenchError:
    return WorkbenchError(_OUTLINE_ERROR, message)


def _capsule_axis(outline: Polyline) -> _CapsuleAxis:
    if not isinstance(outline, Polyline) or not outline.closed or len(outline.vertices) != 4:
        raise _outline_error("外轮廓必须是闭合四顶点的轴向长圆。")
    try:
        xy = [tuple(Fraction(v) for v in point(vertex.xy)) for vertex in outline.vertices]
        bulges = [number(vertex.bulge) for vertex in outline.vertices]
    except (ValueError, TypeError, OverflowError) as error:
        raise _outline_error("外轮廓需有限的二维数值。") from error
    ends = xy[1:] + xy[:1]
    xs, ys = {p[0] for p in xy}, {p[1] for p in xy}
    if len(xs) != 2 or len(ys) != 2 or len(set(xy)) != 4:
        raise _outline_error("外轮廓需四个不同、共用轴向直边的接点。")
    if any((a[0] == b[0]) == (a[1] == b[1]) for a,b in zip(xy,ends,strict=True)):
        raise _outline_error("外轮廓接点顺序歪斜或交叉。")
    arcs = [i for i,b in enumerate(bulges) if b != 0]
    if (len(arcs) != 2 or arcs[1] - arcs[0] != 2 or
            abs(bulges[arcs[0]]) != 1 or bulges[arcs[0]] != bulges[arcs[1]]):
        raise _outline_error("仅接受相对的两个同向真半圆和两条直边。")
    area2 = sum(a[0]*b[1] - a[1]*b[0] for a,b in zip(xy,ends,strict=True))
    if area2 * int(bulges[arcs[0]]) <= 0:
        raise _outline_error("两个端弧必须朝外，和直边保持相切。")
    idx = arcs[0]
    major = 0 if xy[idx][0] == ends[idx][0] else 1
    low, high = sorted(xs if major == 0 else ys)
    bottom, top = sorted(ys if major == 0 else xs)
    radius = (top - bottom) / 2
    if min(radius, high-low) <= Fraction(_CAPSULE_MIN_FEATURE_MM):
        raise _outline_error("长圆端弧半径或轴段间距太小，无法可靠判定。")
    if max(abs(low-radius), abs(high+radius), abs(bottom), abs(top), high-low+2*radius, 2*radius
           ) > _CAPSULE_COORD_LIMIT_MM:
        raise _outline_error("长圆外框及尺寸必须在此命令可核对的 ±1,000,000 mm 范围内。")
    return _CapsuleAxis(major, low, high, (bottom+top)/2, radius)


def _canonical_horizontal_axis(outline: Polyline, *, unsupported_code: str) -> _CapsuleAxis:
    """The horizontal lower-left/CCW vertex order used by 113 and 114."""
    axis = _capsule_axis(outline)
    low, high, across, radius = axis.low, axis.high, axis.across, axis.radius
    wanted = ((low, across-radius, 0), (high, across-radius, 1),
              (high, across+radius, 0), (low, across+radius, 1))
    if axis.major != 0 or tuple((v.x, v.y, v.bulge) for v in outline.vertices) != wanted:
        raise WorkbenchError(unsupported_code, "只接受 113/114 水平长圆的默认起点及正向四接点。")
    return axis


def _checked_hole(hole: Circle, label: int) -> tuple[ExactXY, Fraction]:
    if not isinstance(hole, Circle):
        raise WorkbenchError(_HOLE_ERROR, f"孔 {label} 必须是完整圆图元。")
    try:
        x, y = (Fraction(v) for v in point(hole.center))
        r = Fraction(number(hole.radius))
    except (TypeError, ValueError, OverflowError) as error:
        raise WorkbenchError(_HOLE_ERROR, f"孔 {label} 的坐标或半径不是有限数值。") from error
    if r <= Fraction(_CAPSULE_MIN_FEATURE_MM) or max(abs(x)+r, abs(y)+r) > _CAPSULE_COORD_LIMIT_MM:
        raise WorkbenchError(_HOLE_ERROR, f"孔 {label} 的坐标或半径超出可核对的范围。")
    return (x, y), r


def _root_bounds(square: Fraction) -> tuple[Fraction, Fraction]:
    # Quantization is only for the reported lower bound, never the decision.
    units = isqrt(square.numerator * _BOUND_SCALE**2 // square.denominator)
    lower = Fraction(units, _BOUND_SCALE)
    return lower, lower if lower**2 == square else Fraction(units+1, _BOUND_SCALE)


def check_clearances(outline: Polyline, holes: tuple[Circle, Circle], minimum_wall_mm: float) -> dict:
    """Prove signed margins using exact stored binary coordinates and squared distances."""
    try:
        minimum_wall = number(minimum_wall_mm)
        if not 0 < minimum_wall <= _CAPSULE_COORD_LIMIT_MM:
            raise ValueError("所需净壁厚须为正数且不超过 1,000,000 mm。")
    except (ValueError, TypeError, OverflowError) as error:
        raise WorkbenchError("INVALID_ARGUMENT", str(error)) from error
    required = Fraction(minimum_wall)
    axis = _capsule_axis(outline)
    pair = tuple(_checked_hole(hole, i) for i,hole in enumerate(holes, 1))
    a, b = pair
    edges = []
    for center, hole_radius in pair:
        major = center[axis.major]
        projected = min(axis.high, max(axis.low, major))
        # The stadium contains precisely the points within R of this finite
        # axis segment; eroding by a disk just subtracts its radius from R.
        square = (major-projected)**2 + (center[1-axis.major]-axis.across)**2
        center_allowance = axis.radius - hole_radius - required
        _, distance_upper = _root_bounds(square)
        edges.append({
            "edge_clearance_lower_bound_mm": _lower_bound_mm(axis.radius - hole_radius - distance_upper),
            "edge_meets_minimum_wall": center_allowance >= 0 and square <= center_allowance**2,
            "nearest_axis_region": "end" if major != projected else "axis_span",
        })
    distance_sq = sum((x-y)**2 for x,y in zip(a[0],b[0],strict=True))
    radii = a[1] + b[1]
    distance_lower, _ = _root_bounds(distance_sq)
    between = {
        "clearance_lower_bound_mm": _lower_bound_mm(distance_lower - radii),
        "meets_minimum_wall": distance_sq >= (radii + required)**2,
    }
    return {
        "scope": "planar_design_only", "units": "mm", "minimum_wall_mm": minimum_wall,
        "comparison": "exact_binary_coordinates_squared_distances",
        "axis": "x" if axis.major == 0 else "y",
        "holes": edges, "between_holes": between,
        "fits": between["meets_minimum_wall"] and all(e["edge_meets_minimum_wall"] for e in edges),
    }
