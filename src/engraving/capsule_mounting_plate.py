"""Two coaxial mounting holes in an axis-aligned true-semicircle outline."""

from dataclasses import dataclass
from fractions import Fraction
from math import inf, nextafter

from .constructions import _CAPSULE_MIN_FEATURE_MM, capsule_outline
from .geometry import Circle, Polyline, number
from .segments import segments_of


@dataclass(frozen=True, slots=True)
class CapsuleMountingPlate:
    outline: Polyline
    holes: tuple[Circle, Circle]
    minimum_wall_mm: float
    edge_wall: Fraction
    hole_wall: Fraction

    def wall_check(self) -> dict:
        return {
            "scope": "planar_design_only",
            "units": "mm",
            "minimum_wall_mm": self.minimum_wall_mm,
            "edge_clearance_lower_bound_mm": _lower_bound_mm(self.edge_wall),
            "between_holes_clearance_lower_bound_mm": _lower_bound_mm(self.hole_wall),
        }


def _lower_bound_mm(value: Fraction) -> float:
    rounded = float(value)
    return nextafter(rounded, -inf) if Fraction(rounded) > value else rounded


def mounting_plate(lower_left_mm, width_mm, height_mm, hole_diameter_mm, minimum_wall_mm) -> CapsuleMountingPlate:
    outline = capsule_outline(lower_left_mm, width_mm, height_mm)
    radius_mm = number(hole_diameter_mm) / 2
    wall = number(minimum_wall_mm)
    if radius_mm <= _CAPSULE_MIN_FEATURE_MM:
        raise ValueError("安装孔半径必须大于 0.000001 mm，不能退化。")
    if wall <= 0:
        raise ValueError("设计最小净壁厚必须大于零。")

    axis = 0 if width_mm > height_mm else 1
    caps = sorted((e for e in segments_of(outline) if e.arc is not None), key=lambda e: e.arc.center[axis])
    a, b = caps
    if a.arc.center[1-axis] != b.arc.center[1-axis]:
        raise ValueError("当前坐标精度不能保留两孔同轴。")
    hole_radius = Fraction(radius_mm)
    span = Fraction(b.arc.center[axis]) - Fraction(a.arc.center[axis])
    gap = span - 2 * hole_radius
    if gap <= 0:
        raise ValueError("两个安装孔相切或重叠。")

    # A stadium contains each full cap disk. Use the diameter endpoints
    # to bound the exact disk and debit any rounding of the stored hole
    # center. A lower bound must never pass by adding a numeric allowance.
    cap_clearances = []
    for edge in caps:
        center = tuple((Fraction(x) + Fraction(y)) / 2 for x,y in zip(edge.start, edge.end, strict=True))
        ideal_radius = abs(Fraction(edge.end[1-axis]) - Fraction(edge.start[1-axis])) / 2
        cap_radius = min(ideal_radius, Fraction(edge.arc.radius))
        center_error = sum(abs(Fraction(p)-q) for p,q in zip(edge.arc.center, center, strict=True))
        cap_clearances.append(cap_radius - center_error - hole_radius)
    edge_wall = min(cap_clearances)
    if min(edge_wall, gap) <= Fraction(_CAPSULE_MIN_FEATURE_MM):
        raise ValueError("安装孔至外边或孔间净距太小，无法可靠保留。")
    required = Fraction(wall)
    if edge_wall < required:
        raise ValueError("安装孔至外边的净壁厚小于指定值。")
    if gap < required:
        raise ValueError("两个安装孔之间的净壁厚小于指定值。")
    return CapsuleMountingPlate(
        outline, (Circle(a.arc.center, radius_mm), Circle(b.arc.center, radius_mm)), wall, edge_wall, gap,
    )
