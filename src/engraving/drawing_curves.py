"""Fit-point spline and paired-line drawing in workpiece coordinates."""

from math import dist, fsum

from ezdxf.math import Vec3, global_bspline_interpolation

from .curve_sampling import flatten_bezier
from .geometry import Line, Point, Polyline, Vertex, number, point, positive_radius
from .regions import offset_contour

SPLINE_CHORD_TOLERANCE_MM = 0.005


def drawing_points(values: object, minimum: int = 2) -> list[Point]:
    if not isinstance(values, (list, tuple)) or len(values) < minimum:
        raise ValueError(f"绘制需要至少 {minimum} 个坐标点。")
    result = [point(pair) for pair in values]
    if any(a == b for a, b in zip(result, result[1:])):
        raise ValueError("相邻输入点需要不同。")
    return result


def _closed_beziers(points: list[Point]):
    count = len(points)
    knots = [Vec3(p) for p in points]
    chords = [knots[(i + 1) % count] - knot for i, knot in enumerate(knots)]
    lengths = [chord.magnitude for chord in chords]
    if all(lengths):
        directions = [chord / length for chord, length in zip(chords, lengths, strict=True)]
        bisector = directions[-1] + directions[0]
        if bisector.magnitude > 1e-12:
            yield from _clamped_closed_spans(knots, lengths, directions, bisector.normalize())
            return

    # Opposite chords have no shared bisector. Preserve the piecewise fallback.
    directions = [(knots[(i + 1) % count] - knots[i - 1]) * 0.5 for i in range(count)]
    for i in range(count):
        j = (i + 1) % count
        yield (knots[i], knots[i] + directions[i] / 3, knots[j] - directions[j] / 3, knots[j])


def _clamped_closed_spans(knots, lengths, directions, tangent):
    """Solve the tridiagonal C2 equations with a shared unit tangent at the seam."""
    coefficients = [0.0]
    derivatives = [tangent]
    for i in range(1, len(knots)):
        before, after = lengths[i - 1], lengths[i]
        before_weight = before / (before + after)
        after_weight = after / (before + after)
        rhs = 3 * (after_weight * directions[i - 1] + before_weight * directions[i])
        diagonal = 2 - after_weight * coefficients[-1]
        derivatives.append((rhs - after_weight * derivatives[-1]) / diagonal)
        coefficients.append(before_weight / diagonal)
    derivatives.append(tangent)
    for i in range(len(knots) - 1, 0, -1):
        derivatives[i] -= coefficients[i] * derivatives[i + 1]

    for i, (start, length) in enumerate(zip(knots, lengths, strict=True)):
        end = knots[(i + 1) % len(knots)]
        scale = length / 3
        yield start, start + derivatives[i] * scale, end - derivatives[i + 1] * scale, end


def _open_beziers(points: list[Point], start_tangent_mm: object, end_tangent_mm: object):
    if start_tangent_mm is None and end_tangent_mm is None:
        knots = [Vec3(p) for p in points]
        chords = [(end - start).normalize() for start, end in zip(knots, knots[1:])]
        # JDPaint's unconstrained directions extrapolate the normalized end chords.
        directions = (3 * chords[0] - chords[1], 3 * chords[-1] - chords[-2])
    else:
        directions = tuple(Vec3(point(vector)) for vector in (start_tangent_mm, end_tangent_mm))
        if any(not direction.magnitude for direction in directions):
            raise ValueError("样条端点切矢必须具有方向。")
    length = number(fsum(dist(a, b) for a, b in zip(points, points[1:])))
    tangents = tuple(direction.normalize(length) for direction in directions)
    curve = global_bspline_interpolation(points, degree=3, tangents=tangents, method="chord")
    return curve.bezier_decomposition()


def _flatten_spans(spans, first: Point) -> list[Point]:
    coordinates = [first]
    for span in spans:
        controls = [(p.x, p.y) for p in span]
        coordinates.extend(flatten_bezier(controls, SPLINE_CHORD_TOLERANCE_MM))
    return coordinates


def spline_shape(values: object, *, closed: bool = False,
                 start_tangent_mm: object = None, end_tangent_mm: object = None) -> Polyline:
    if type(closed) is not bool:
        raise ValueError("样条闭合选项需要布尔值。")
    points = drawing_points(values, 3 if closed else 2)
    if closed:
        if start_tangent_mm is not None or end_tangent_mm is not None:
            raise ValueError("端点切矢用于开放样条。")
        if points[0] == points[-1]:
            points.pop()
        if len(set(points)) < 3:
            raise ValueError("闭合样条需要至少三个不同点。")
        coordinates = _flatten_spans(_closed_beziers(points), points[0])
        coordinates.pop()
    elif len(points) == 2 and start_tangent_mm is None and end_tangent_mm is None:
        coordinates = points
    else:
        coordinates = _flatten_spans(_open_beziers(points, start_tangent_mm, end_tangent_mm), points[0])
        coordinates[-1] = points[-1]
    return Polyline(tuple(Vertex(*point(xy)) for xy in coordinates), closed)


def double_line_shapes(values: object, width_mm: object) -> tuple[Polyline, Polyline]:
    width = positive_radius(width_mm)
    path = Polyline(tuple(Vertex(*xy) for xy in drawing_points(values)))
    rails = []
    for side in ("left", "right"):
        rail, = offset_contour(path, distance_mm=width / 2, side=side, join="miter")
        if isinstance(rail, Line):
            rail = Polyline((Vertex(*rail.start), Vertex(*rail.end)))
        if not isinstance(rail, Polyline):
            raise ValueError("双线边界未生成多段线。")
        # An offset swallowed at a distant origin is not a pair of distinct rails.
        if (rail.vertices[0].xy == path.vertices[0].xy
                or rail.vertices[-1].xy == path.vertices[-1].xy):
            raise ValueError("双线宽度在当前坐标下无法区分。")
        rails.append(rail)
    if rails[0] == rails[1]:
        raise ValueError("双线边界在当前坐标下重合。")
    return rails[0], rails[1]
