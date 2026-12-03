"""Analytic circle and arc solutions for drawing constraints."""

from itertools import product
from math import copysign, degrees, dist, isclose, sqrt

from .constructions import (
    ReferenceGeometry, ReferenceLookup, add, chord_radius_segment, construction_spec, direction,
    normal, reference_hint, scale, unit,
)
from .geometry import Arc, ArcSpan, Circle, Geometry, Line, Point, number, point, positive_radius, translate
from .segments import EPSILON, Segment, angle_at, circular_segment, cross, dot, intersections, subtract


def _arc(center: Point, radius: float, start: float, sweep: float) -> Arc | Circle:
    sweep = number(sweep)
    if isclose(abs(sweep), 360.0, rel_tol=0, abs_tol=1e-10):
        return Circle(center, radius)
    if not 0 < abs(sweep) < 360:
        raise ValueError("圆弧扫角须大于 0° 且不超过 360°。")
    start = (start if sweep > 0 else start + sweep) % 360
    return Arc(center, radius, start, start + abs(sweep))


def _line_axis(line: Line) -> Point:
    return unit(subtract(line.end, line.start))


def _project_to_reference(where: Point, reference: ReferenceGeometry) -> Point:
    if isinstance(reference, Line):
        axis = _line_axis(reference)
        return add(reference.start, scale(axis, dot(subtract(where, reference.start), axis)))
    return add(reference.center, scale(unit(subtract(where, reference.center)), reference.radius))


def _profile_normal(reference: ReferenceGeometry, at: Point) -> Point:
    return normal(_line_axis(reference)) if isinstance(reference, Line) else unit(subtract(at, reference.center))


def _half_arcs(center: Point, radius: float, touch: Point) -> list[Arc]:
    angle = angle_at(center, touch)
    opposite = (angle + 180) % 360
    return [Arc(center, radius, angle, angle + 180), Arc(center, radius, opposite, opposite + 180)]


def _offset_loci(reference: ReferenceGeometry, radius: float) -> list[Segment]:
    if isinstance(reference, Line):
        axis = normal(_line_axis(reference))
        offsets = [scale(axis, radius), scale(axis, -radius)]
        return [Segment(add(reference.start, offset), add(reference.end, offset)) for offset in offsets]
    radii = (reference.radius + radius, abs(reference.radius - radius))
    return [circular_segment(ArcSpan(reference.center, r, 0, 360)) for r in radii if r > 0]


def _contact(center: Point, radius: float, reference: ReferenceGeometry) -> Point:
    if isinstance(reference, Line):
        return _project_to_reference(center, reference)
    radial = unit(subtract(reference.center, center))
    candidates = [add(center, scale(radial, sign * radius)) for sign in (1, -1)]
    return min(candidates, key=lambda at: abs(dist(at, reference.center) - reference.radius))


def _rref(rows: list[tuple[float, float, float, float]]):
    matrix = [list(row) for row in rows]
    pivots = []
    for column in range(3):
        i = len(pivots)
        if i == len(matrix):
            break
        selected = max(range(i, len(matrix)), key=lambda row: abs(matrix[row][column]))
        if abs(matrix[selected][column]) < 1e-12:
            continue
        matrix[i], matrix[selected] = matrix[selected], matrix[i]
        pivot = matrix[i][column]
        matrix[i] = [value / pivot for value in matrix[i]]
        for row in range(len(matrix)):
            if row != i:
                coefficient = matrix[row][column]
                matrix[row] = [a - coefficient * b for a, b in zip(matrix[row], matrix[i], strict=True)]
        pivots.append(column)
    return matrix, pivots


def _quadratic_roots(a: float, b: float, c: float) -> tuple[float, ...]:
    magnitude = max(abs(a), abs(b), abs(c))
    if not magnitude:
        return ()
    a, b, c = a / magnitude, b / magnitude, c / magnitude
    if abs(a) < 1e-13:
        return (-c / b,) if abs(b) > 1e-13 else ()
    discriminant = b * b - 4 * a * c
    if discriminant < -1e-13:
        return ()
    if discriminant <= 0:
        return (-b / (2 * a),)
    q = -(b + copysign(sqrt(discriminant), b)) / 2
    return (q / a, c / q)


def _signed_three(references, signs):
    lines = []
    curves = []
    for reference, sign in zip(references, signs, strict=True):
        if isinstance(reference, Line):
            n = normal(_line_axis(reference))
            lines.append((*n, -sign, dot(n, reference.start)))
        else:
            curves.append((reference.center, reference.radius, sign))
    if not curves:
        rows, pivots = _rref(lines)
        return [tuple(row[3] for row in rows)] if len(pivots) == 3 else []
    origin, radius, sign = curves[0]
    for center, r, side in curves[1:]:
        dx, dy = subtract(center, origin)
        lines.append((2 * dx, 2 * dy, 2 * (r * side - radius * sign),
                      dot(center, center) - dot(origin, origin) - r * r + radius * radius))
    rows, pivots = _rref(lines)
    if len(pivots) != 2:
        return []
    free, = set(range(3)) - set(pivots)
    offset, axis = [0.0] * 3, [0.0] * 3
    axis[free] = 1.0
    for row, pivot in zip(rows, pivots, strict=True):
        offset[pivot], axis[pivot] = row[3], -row[free]
    delta = subtract(tuple(offset[:2]), origin)
    vector = tuple(axis[:2])
    base, slope = radius + sign * offset[2], sign * axis[2]
    roots = _quadratic_roots(dot(vector, vector) - slope * slope,
                            2 * (dot(delta, vector) - base * slope), dot(delta, delta) - base * base)
    return [tuple(a + b * root for a, b in zip(offset, axis, strict=True)) for root in roots]


def _three_circles(references) -> list[Circle]:
    first = references[0]
    origin = first.start if isinstance(first, Line) else first.center
    local = [translate(reference, scale(origin, -1)) for reference in references]
    circles = []
    for signs in product((1.0, -1.0), repeat=3):
        for x, y, radius in _signed_three(local, signs):
            if radius <= EPSILON:
                continue
            center = point(add(origin, (x, y)))
            candidate = Circle(center, positive_radius(radius))
            tolerance = max(EPSILON, radius * 1e-9)
            duplicate = any(dist(center, old.center) <= tolerance and abs(radius - old.radius) <= tolerance
                            for old in circles)
            if not duplicate:
                circles.append(candidate)
    return circles


def _figures(spec: dict, lookup: ReferenceLookup, count: int) -> list[Geometry]:
    keys = ("first", "second", "third")[:count]
    references = [lookup(spec[key]) for key in keys]
    picks = [reference_hint(spec[key]) for key in keys]
    use_circle = spec.get("circle", False)
    if type(use_circle) is not bool:
        raise ValueError("整圆选项需要布尔值。")
    if count == 1:
        radius = positive_radius(spec["radius_mm"])
        ref = references[0]
        touch = _project_to_reference(point(spec["point_mm"]), ref)
        axis = _profile_normal(ref, touch)
        centers = [add(touch, scale(axis, sign * radius)) for sign in (1, -1)]
        if isinstance(ref, (Circle, Arc)) and abs(radius - ref.radius) <= EPSILON:
            centers = [center for center in centers if dist(center, ref.center) > EPSILON]
        if use_circle:
            return [Circle(center, radius) for center in centers]
        return [arc for center in centers for arc in _half_arcs(center, radius, touch)]

    if count == 3:
        circles = _three_circles(references)
    else:
        radius = positive_radius(spec["radius_mm"])
        centers = []
        for a, b in product(*(_offset_loci(ref, radius) for ref in references)):
            centers.extend(intersections(a, b, extend_first=True, extend_second=True))
        circles = [Circle(center, radius) for center in dict.fromkeys(centers)]
    ranked = []
    for circle in circles:
        try:
            touches = [_contact(circle.center, circle.radius, ref) for ref in references]
        except ValueError:
            continue
        tolerance = max(EPSILON, circle.radius * 1e-9)
        if any(abs(dist(at, circle.center) - circle.radius) > tolerance
               or dist(_project_to_reference(at, ref), at) > tolerance
               for at, ref in zip(touches, references, strict=True)):
            continue
        score = sum(dist(at, hint) for at, hint in zip(touches, picks, strict=True) if hint is not None)
        if use_circle:
            ranked.append((score, circle))
        else:
            start, end = angle_at(circle.center, touches[0]), angle_at(circle.center, touches[-1])
            sweep = (end - start) % 360
            if not sweep:
                continue
            arcs = (Arc(circle.center, circle.radius, start, start + sweep),
                    Arc(circle.center, circle.radius, end, end + 360 - sweep))
            for arc in sorted(arcs, key=lambda arc: arc.end_angle - arc.start_angle):
                if count == 2 or ArcSpan(circle.center, circle.radius, arc.start_angle,
                                         arc.end_angle - arc.start_angle).includes(angle_at(circle.center, touches[1])):
                    ranked.append((score, arc))
    return [shape for _, shape in sorted(ranked, key=lambda choice: choice[0])]


def construct_arcs(raw: object, lookup: ReferenceLookup) -> list[Geometry]:
    spec, mode = construction_spec(raw)
    match mode:
        case "center_angles":
            center, radius = point(spec["center_mm"]), positive_radius(spec["radius_mm"])
            start = number(spec["start_deg"])
            return [_arc(center, radius, start, number(spec["end_deg"]) - start)]
        case "center_length":
            center, radius = point(spec["center_mm"]), positive_radius(spec["radius_mm"])
            if "start_mm" in spec:
                start_point = point(spec["start_mm"])
                if start_point == center:
                    raise ValueError("弧长模式的起点方向不能位于圆心。")
                start = angle_at(center, start_point)
            else:
                start = number(spec["start_deg"])
            length = number(spec["length_mm"])
            direction_point = spec.get("direction_point_mm")
            if direction_point is not None:
                second = unit(subtract(point(direction_point), center))
                side = cross(direction(start), second)
                if abs(side) < 1e-12:
                    raise ValueError("请在起始半径的一侧选取弧长方向。")
                length = copysign(length, side)
            return [_arc(center, radius, start, degrees(length / radius))]
        case "two_point":
            start, end = point(spec["start_mm"]), point(spec["end_mm"])
            candidates = [chord_radius_segment(start, end, spec["radius_mm"], sense, major).as_geometry()
                          for major in (False, True) for sense in ("counterclockwise", "clockwise")]
            return list(dict.fromkeys(candidates))
        case "tangent_one" | "tangent_two" | "tangent_three":
            return _figures(spec, lookup, {"tangent_one": 1, "tangent_two": 2, "tangent_three": 3}[mode])
        case "two_lines":
            first, second = lookup(spec["first"]), lookup(spec["second"])
            if not isinstance(first, Line) or not isinstance(second, Line):
                raise ValueError("需要两条直线作为切触和圆心参照。")
            radius = positive_radius(spec["radius_mm"])
            axis = Segment(second.start, second.end)
            centers = [center for line in _offset_loci(first, radius)
                       for center in intersections(line, axis, extend_first=True, extend_second=True)]
            return [Circle(center, radius) for center in centers]
        case _:
            raise ValueError(f"未支持的圆弧绘制模式 {mode}。")
