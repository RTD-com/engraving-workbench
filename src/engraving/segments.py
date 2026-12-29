"""Oriented lines and circular arcs shared by planar editing operations."""

from collections.abc import Iterable
from dataclasses import dataclass
from math import atan2, degrees, dist, fsum, hypot, radians, sqrt, tan

from .document import WorkbenchError
from .geometry import Arc, ArcSpan, BezierPath, CurveChain, Circle, DesignPoint, EditableText, Ellipse, Geometry, Line, Point, Polyline, Vertex, arc_span, bulge_span, number

EPSILON = 1e-8


def subtract(a: Point, b: Point) -> Point:
    return a[0] - b[0], a[1] - b[1]


def cross(a: Point, b: Point) -> float:
    return a[0] * b[1] - a[1] * b[0]


def dot(a: Point, b: Point) -> float:
    return a[0] * b[0] + a[1] * b[1]


def angle_at(center: Point, point: Point) -> float:
    x, y = subtract(point, center)
    return degrees(atan2(y, x)) % 360


@dataclass(frozen=True, slots=True)
class Segment:
    start: Point
    end: Point
    arc: ArcSpan | None = None

    @property
    def length(self) -> float:
        if self.arc is not None:
            return abs(radians(self.arc.sweep)) * self.arc.radius
        return dist(self.start, self.end)

    @property
    def bulge(self) -> float:
        return tan(radians(self.arc.sweep) / 4) if self.arc is not None else 0.0

    def at(self, fraction: float) -> Point:
        if fraction == 0:
            return self.start
        if fraction == 1:
            return self.end
        if self.arc is not None:
            return self.arc.at(self.arc.start + fraction * self.arc.sweep)
        dx, dy = subtract(self.end, self.start)
        return self.start[0] + fraction * dx, self.start[1] + fraction * dy

    def parameter(self, point: Point) -> float:
        if point == self.start:
            return 0.0
        if point == self.end:
            return 1.0
        if self.arc is not None:
            angle = angle_at(self.arc.center, point)
            sweep = self.arc.sweep
            delta = (angle - self.arc.start if sweep > 0 else self.arc.start - angle) % 360
            if 360 - delta < 1e-10:
                delta = 0.0
            return delta / abs(sweep)
        dx, dy = subtract(self.end, self.start)
        length = hypot(dx, dy)
        if length == 0:
            return 0.0
        return dot(subtract(point, self.start), (dx / length, dy / length)) / length

    def closest_parameter(self, point: Point) -> float:
        fraction = self.parameter(point)
        if self.arc is not None and fraction > 1:
            return 0.0 if dist(point, self.start) <= dist(point, self.end) else 1.0
        return min(1.0, max(0.0, fraction))

    def portion(self, first: float, last: float) -> "Segment":
        span = self.arc
        if span is not None:
            span = ArcSpan(span.center, span.radius, span.start + first * span.sweep, (last - first) * span.sweep)
        return Segment(self.at(first), self.at(last), span)

    def reversed(self) -> "Segment":
        return self.portion(1.0, 0.0)

    def as_geometry(self) -> Line | Arc:
        if self.arc is None:
            return Line(self.start, self.end)
        start = self.arc.start if self.arc.sweep > 0 else self.arc.start + self.arc.sweep
        start %= 360
        return Arc(self.arc.center, self.arc.radius, start, start + abs(self.arc.sweep))


def circular_segment(span: ArcSpan) -> Segment:
    return Segment(span.at(span.start), span.at(span.start + span.sweep), span)


def segments_of(geometry: Geometry) -> tuple[Segment, ...]:
    match geometry:
        case EditableText():
            raise WorkbenchError("UNSUPPORTED_GEOMETRY", "可编辑文字不是线弧几何，不把字格或字体轮廓隐式转为路径。")
        case DesignPoint():
            return ()  # A design marker has no traversable edge.
        case Line(start, end):
            return (Segment(start, end),) if start != end else ()
        case Circle(center, radius):
            return tuple(circular_segment(ArcSpan(center, radius, angle, 180.0)) for angle in (0.0, 180.0))
        case Arc():
            span = arc_span(geometry)
            if span.sweep == 0:
                return ()
            if span.sweep == 360:
                return segments_of(Circle(span.center, span.radius))
            return (circular_segment(span),)
        case Polyline():
            return tuple(Segment(first.xy, second.xy, bulge_span(first, second))
                         for first, second in geometry.segments() if first.xy != second.xy)
        case Ellipse():
            raise WorkbenchError("UNSUPPORTED_GEOMETRY", "解析椭圆不是线弧链，不静默离散。")
        case BezierPath() | CurveChain():
            raise WorkbenchError("UNSUPPORTED_GEOMETRY", "该操作只支持直线和圆弧，不会将 Bézier 路径视作折线。")


def is_closed(geometry: Geometry) -> bool:
    return isinstance(geometry, (Circle, Ellipse)) or (isinstance(geometry, (Polyline, CurveChain)) and geometry.closed) or (
        isinstance(geometry, Arc) and arc_span(geometry).sweep == 360
    )


def polyline_from_segments(segments: Iterable[Segment], *, closed: bool) -> Polyline:
    chain = tuple(segments)
    if not chain or (closed and len(chain) < 2):
        raise ValueError("轮廓缺少有效的线段或圆弧。")
    vertices = tuple(Vertex(*segment.start, segment.bulge) for segment in chain)
    if not closed:
        vertices += (Vertex(*chain[-1].end),)
    return Polyline(vertices, closed)


def point_on_segment(segment: Segment, point: Point, *, tolerance: float = EPSILON) -> bool:
    if dist(point, segment.start) <= tolerance or dist(point, segment.end) <= tolerance:
        return True
    if segment.length == 0:
        return False
    fraction = segment.closest_parameter(point)
    return dist(point, segment.at(fraction)) <= tolerance


def _line_circle(line: Segment, circle: ArcSpan) -> tuple[Point, ...]:
    dx, dy = subtract(line.end, line.start)
    length = hypot(dx, dy)
    unit = dx / length, dy / length
    center_delta = subtract(circle.center, line.start)
    along = dot(center_delta, unit)
    height = abs(cross(center_delta, unit))
    if height > circle.radius + EPSILON:
        return ()
    middle = line.start[0] + along * unit[0], line.start[1] + along * unit[1]
    if abs(height - circle.radius) <= EPSILON:
        return (middle,)
    offset = sqrt(circle.radius - height) * sqrt(circle.radius + height)
    return tuple((middle[0] + step * unit[0], middle[1] + step * unit[1]) for step in (-offset, offset))


def _circle_circle(first: ArcSpan, second: ArcSpan) -> tuple[Point, ...]:
    dx, dy = subtract(second.center, first.center)
    separation = hypot(dx, dy)
    difference = abs(first.radius - second.radius)
    total = first.radius + second.radius
    if separation == 0 or separation > total + EPSILON or separation < difference - EPSILON:
        return ()
    along = (separation + (first.radius - second.radius) * (total / separation)) / 2
    ux, uy = dx / separation, dy / separation
    x, y = first.center[0] + along * ux, first.center[1] + along * uy
    if abs(separation - total) <= EPSILON or abs(separation - difference) <= EPSILON:
        return ((x, y),)
    height = sqrt(max(0.0, first.radius - abs(along))) * sqrt(first.radius + abs(along))
    return ((x - height * uy, y + height * ux), (x + height * uy, y - height * ux))


def same_support(first: Segment, second: Segment) -> bool:
    if first.arc is not None and second.arc is not None:
        return dist(first.arc.center, second.arc.center) <= EPSILON and abs(first.arc.radius - second.arc.radius) <= EPSILON
    if first.arc is not None or second.arc is not None:
        return False
    delta = subtract(first.end, first.start)
    length = hypot(*delta)
    if length == 0:
        return False
    unit = delta[0] / length, delta[1] / length
    return all(abs(cross(subtract(point, first.start), unit)) <= EPSILON for point in (second.start, second.end))


def intersections(first: Segment, second: Segment, *,
                  extend_first: bool = False, extend_second: bool = False) -> tuple[Point, ...]:
    """Return points on both pieces, using their infinite supports when requested."""
    if first.length == 0 or second.length == 0:
        return ()
    if same_support(first, second):
        if extend_first and extend_second:
            return ()
        candidates = (() if extend_first else (first.start, first.end)) + (
            () if extend_second else (second.start, second.end)
        )
    elif first.arc is not None and second.arc is not None:
        candidates = _circle_circle(first.arc, second.arc)
    elif first.arc is not None:
        candidates = _line_circle(second, first.arc)
    elif second.arc is not None:
        candidates = _line_circle(first, second.arc)
    else:
        a = subtract(first.end, first.start)
        b = subtract(second.end, second.start)
        scale_a, scale_b = max(abs(a[0]), abs(a[1])), max(abs(b[0]), abs(b[1]))
        direction_a = a[0] / scale_a, a[1] / scale_a
        direction_b = b[0] / scale_b, b[1] / scale_b
        determinant = cross(direction_a, direction_b)
        if determinant == 0:
            return ()
        delta = subtract(second.start, first.start)
        fraction = cross((delta[0] / scale_a, delta[1] / scale_a), direction_b) / determinant
        candidates = (first.at(fraction),)

    result = []
    for candidate in candidates:
        if (extend_first or point_on_segment(first, candidate)) and (extend_second or point_on_segment(second, candidate)):
            if all(dist(candidate, existing) > EPSILON for existing in result):
                result.append(candidate)
    return tuple(result)


def arc_through(start: Point, through: Point, end: Point) -> Arc:
    bx, by = subtract(through, start)
    cx, cy = subtract(end, start)
    scale = max(hypot(bx, by), hypot(cx, cy))
    if not scale:
        raise ValueError("三点圆弧需要三个不同且不共线的点。")
    bx, by, cx, cy = bx / scale, by / scale, cx / scale, cy / scale
    determinant = 2 * cross((bx, by), (cx, cy))
    if abs(determinant) <= 1e-14:
        raise ValueError("三点圆弧需要三个不同且不共线的点。")
    bs, cs = bx * bx + by * by, cx * cx + cy * cy
    dx = (bs * cy - cs * by) / determinant * scale
    dy = (bx * cs - cx * bs) / determinant * scale
    center = number(fsum((start[0], dx))), number(fsum((start[1], dy)))
    first, last = (start, end) if determinant > 0 else (end, start)
    start_angle = angle_at(center, first)
    sweep = (angle_at(center, last) - start_angle) % 360
    if sweep == 0:
        raise ValueError("三点圆弧在当前坐标精度下退化。")
    return Arc(center, hypot(dx, dy), start_angle, start_angle + sweep)
