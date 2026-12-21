"""Planar geometry in millimetres, independent of the canvas."""

from collections.abc import Callable, Iterable
from dataclasses import dataclass
from math import atan, atan2, cos, degrees, hypot, isfinite, radians, sin

type Point = tuple[float, float]
MAX_EDIT_VERTICES = 10_000
_CARDINAL_DIRECTIONS = {0.0: (1, 0), 90.0: (0, 1), 180.0: (-1, 0), 270.0: (0, -1), 360.0: (1, 0)}


def number(value: object) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError("坐标、半径或角度必须是数字。")
    result = float(value)
    if not isfinite(result):
        raise ValueError("几何数值必须是有限值。")
    return result


def point(values: object) -> Point:
    if not isinstance(values, (list, tuple)) or len(values) != 2:
        raise ValueError("二维坐标需要 X 和 Y。")
    return (number(values[0]), number(values[1]))


def positive_radius(value: object) -> float:
    radius = number(value)
    if radius <= 0:
        raise ValueError("半径必须大于零。")
    return radius


@dataclass(frozen=True, slots=True)
class Line:
    start: Point
    end: Point


@dataclass(frozen=True, slots=True)
class Circle:
    center: Point
    radius: float


@dataclass(frozen=True, slots=True)
class Arc:
    center: Point
    radius: float
    start_angle: float
    end_angle: float


@dataclass(frozen=True, slots=True)
class Vertex:
    x: float
    y: float
    bulge: float = 0.0

    @property
    def xy(self) -> Point:
        return (self.x, self.y)


@dataclass(frozen=True, slots=True)
class Polyline:
    vertices: tuple[Vertex, ...]
    closed: bool = False

    def segments(self):
        yield from zip(self.vertices, self.vertices[1:])
        if self.closed and self.vertices:
            yield self.vertices[-1], self.vertices[0]


type Geometry = Line | Circle | Arc | Polyline


@dataclass(frozen=True, slots=True)
class Bounds:
    min_x: float
    min_y: float
    max_x: float
    max_y: float

    @property
    def width(self) -> float:
        return self.max_x - self.min_x

    @property
    def height(self) -> float:
        return self.max_y - self.min_y

    def union(self, other: "Bounds") -> "Bounds":
        return Bounds(min(self.min_x, other.min_x), min(self.min_y, other.min_y),
                      max(self.max_x, other.max_x), max(self.max_y, other.max_y))

    def as_dict(self) -> dict:
        return {"min_x": self.min_x, "min_y": self.min_y,
                "max_x": self.max_x, "max_y": self.max_y,
                "width": self.width, "height": self.height}


@dataclass(frozen=True, slots=True)
class ArcSpan:
    center: Point
    radius: float
    start: float
    sweep: float

    def at(self, angle: float) -> Point:
        angle %= 360
        direction = _CARDINAL_DIRECTIONS.get(angle)
        if direction is None:
            angle = radians(angle)
            direction = (cos(angle), sin(angle))
        return (self.center[0] + self.radius * direction[0],
                self.center[1] + self.radius * direction[1])

    def includes(self, angle: float) -> bool:
        distance = angle - self.start if self.sweep >= 0 else self.start - angle
        return distance % 360 <= abs(self.sweep) + 1e-10


def arc_span(arc: Arc) -> ArcSpan:
    difference = arc.end_angle - arc.start_angle
    sweep = difference % 360 or (360.0 if difference else 0.0)
    return ArcSpan(arc.center, arc.radius, arc.start_angle % 360, sweep)


def bulge_span(first: Vertex, second: Vertex) -> ArcSpan | None:
    dx, dy = second.x - first.x, second.y - first.y
    bulge = first.bulge
    if (dx == 0 and dy == 0) or abs(bulge) < 1e-14:
        return None
    perpendicular = (1 / bulge - bulge) / 4
    cx = (first.x + second.x) / 2 - dy * perpendicular
    cy = (first.y + second.y) / 2 + dx * perpendicular
    return ArcSpan((cx, cy), hypot(first.x - cx, first.y - cy),
                   degrees(atan2(first.y - cy, first.x - cx)), degrees(4 * atan(bulge)))


def bounds_of(geometry: Geometry) -> Bounds:
    match geometry:
        case Line(start, end):
            points = [start, end]
        case Circle((x, y), r):
            return Bounds(x - r, y - r, x + r, y + r)
        case Arc():
            span = arc_span(geometry)
            points = [span.at(span.start), span.at(span.start + span.sweep)]
            points.extend(span.at(a) for a in (0, 90, 180, 270) if span.includes(a))
        case Polyline():
            points = [vertex.xy for vertex in geometry.vertices]
            for first, second in geometry.segments():
                span = bulge_span(first, second)
                if span is not None:
                    points.extend(span.at(a) for a in (0, 90, 180, 270) if span.includes(a))
    xs, ys = zip(*points)
    return Bounds(min(xs), min(ys), max(xs), max(ys))


def combined_bounds(geometries: Iterable[Geometry]) -> Bounds | None:
    bounds = None
    for geometry in geometries:
        current = bounds_of(geometry)
        bounds = current if bounds is None else bounds.union(current)
    return bounds


def _map_similarity(geometry: Geometry, map_point: Callable[[Point], Point], *,
                    factor: float = 1, angle: float = 0, reflected: bool = False) -> Geometry:
    def mapped(p: Point) -> Point:
        return point(map_point(p))

    match geometry:
        case Line(start, end):
            return Line(mapped(start), mapped(end))
        case Circle(center, radius):
            return Circle(mapped(center), positive_radius(radius * factor))
        case Arc(center, radius, start, end):
            if angle or reflected:
                span = arc_span(geometry)
                # Reflection reverses traversal. A DXF ARC still uses counterclockwise traversal.
                start = (angle - span.start - span.sweep if reflected else span.start + angle) % 360
                if span.sweep == 360:
                    start = 0.0
                end = start + span.sweep
            return Arc(mapped(center), positive_radius(radius * factor), start, end)
        case Polyline(vertices, closed):
            sign = -1 if reflected else 1
            return Polyline(tuple(Vertex(*mapped(v.xy), sign * v.bulge) for v in vertices), closed)


def translate(geometry: Geometry, delta: Point) -> Geometry:
    dx, dy = delta
    return _map_similarity(geometry, lambda p: (p[0] + dx, p[1] + dy))


def rotate(geometry: Geometry, pivot: Point, angle_deg: float) -> Geometry:
    px, py = pivot
    angle = number(angle_deg) % 360
    if angle == 0:
        return geometry
    cosine, sine = cos(radians(angle)), sin(radians(angle))

    def rotated(p: Point) -> Point:
        dx, dy = p[0] - px, p[1] - py
        return (px + dx * cosine - dy * sine, py + dx * sine + dy * cosine)

    return _map_similarity(geometry, rotated, angle=angle)


def mirror(geometry: Geometry, axis_start: Point, axis_end: Point) -> Geometry:
    ax, ay = axis_start
    dx, dy = axis_end[0] - ax, axis_end[1] - ay
    length = number(hypot(dx, dy))
    if length == 0:
        raise ValueError("镜像轴需要两个不同的点。")
    nx, ny = -dy / length, dx / length

    def mirrored(p: Point) -> Point:
        distance = (p[0] - ax) * nx + (p[1] - ay) * ny
        return (p[0] - 2 * nx * distance, p[1] - 2 * ny * distance)

    return _map_similarity(geometry, mirrored, angle=2 * degrees(atan2(dy, dx)), reflected=True)


def scale_uniform(geometry: Geometry, pivot: Point, factor: float) -> Geometry:
    px, py = pivot
    factor = number(factor)
    if factor <= 0:
        raise ValueError("缩放倍率必须大于零。")
    if factor == 1:
        return geometry
    return _map_similarity(geometry, lambda p: (px + factor * (p[0] - px), py + factor * (p[1] - py)),
                           factor=factor)


def geometry_type(geometry: Geometry) -> str:
    return type(geometry).__name__.upper()


def geometry_dict(geometry: Geometry) -> dict:
    match geometry:
        case Line(start, end):
            return {"start": list(start), "end": list(end)}
        case Circle(center, radius):
            return {"center": list(center), "radius": radius}
        case Arc(center, radius, start, end):
            return {"center": list(center), "radius": radius, "start_angle": start, "end_angle": end}
        case Polyline(vertices, closed):
            return {"vertices": [[v.x, v.y, v.bulge] for v in vertices], "closed": closed}


def make_polyline(vertices: object, closed: bool) -> Polyline:
    if not isinstance(vertices, (list, tuple)) or len(vertices) < 2:
        raise ValueError("多段线至少需要两个顶点。")
    if not isinstance(closed, bool):
        raise ValueError("闭合状态必须是布尔值。")
    points = []
    for vertex in vertices:
        if not isinstance(vertex, (list, tuple)) or len(vertex) not in (2, 3):
            raise ValueError("每个顶点需要 X、Y 和可选圆弧凸度。")
        x, y = point(vertex[:2])
        points.append(Vertex(x, y, number(vertex[2]) if len(vertex) == 3 else 0.0))
    return Polyline(tuple(points), closed)


def geometry_from_dict(kind: str, fields: dict) -> Geometry:
    match kind:
        case "LINE":
            return Line(point(fields["start"]), point(fields["end"]))
        case "CIRCLE":
            return Circle(point(fields["center"]), positive_radius(fields["radius"]))
        case "ARC":
            return Arc(point(fields["center"]), positive_radius(fields["radius"]),
                       number(fields["start_angle"]), number(fields["end_angle"]))
        case "POLYLINE":
            return make_polyline(fields["vertices"], fields["closed"])
        case _:
            raise ValueError(f"不支持的工程对象类型 {kind}。")


def validate_extents(geometry: Geometry) -> None:
    bounds = bounds_of(geometry)
    for coordinate in bounds.as_dict().values():
        number(coordinate)



def replacement_geometry(original: Geometry, fields: dict) -> Geometry:
    """Check a complete numeric edit without changing the entity's geometric type."""
    if not isinstance(fields, dict):
        raise ValueError("需要完整的几何参数。")
    kind = geometry_type(original)
    keys = {"LINE": {"start", "end"}, "CIRCLE": {"center", "radius"},
            "ARC": {"center", "radius", "start_angle", "end_angle"}, "POLYLINE": {"vertices", "closed"}}
    if set(fields) != {"type", *keys[kind]} or fields.get("type") != kind:
        raise ValueError("参数必须完整，并且不能改变对象类型。")
    if kind == "POLYLINE":
        vertices = fields["vertices"]
        if not isinstance(vertices, (list, tuple)) or len(vertices) > MAX_EDIT_VERTICES:
            raise ValueError(f"数值编辑最多支持 {MAX_EDIT_VERTICES:,} 个顶点。")
    edited = geometry_from_dict(kind, fields)
    match edited:
        case Line(start, end):
            if start == end:
                raise ValueError("直线起点和终点不能重合。")
        case Arc() | Circle():
            radius = edited.radius
            for coordinate in edited.center:
                if not number(coordinate - radius) < coordinate < number(coordinate + radius):
                    raise ValueError("圆或圆弧在当前坐标精度下退化。")
            if isinstance(edited, Arc):
                difference = number(edited.end_angle - edited.start_angle)
                if not 0 < abs(difference) <= 360:
                    raise ValueError("圆弧需要非零角差，绝对值不得超过 360°。")
                span = arc_span(edited)
                if abs(difference) < 360 and span.at(span.start) == span.at(span.start + span.sweep):
                    raise ValueError("圆弧端点在当前坐标精度下重合。")
        case Polyline(vertices, closed):
            if closed and len(vertices) == 2 and not (vertices[0].bulge or vertices[1].bulge):
                raise ValueError("闭合轮廓不能仅由来回重合的两条直边组成。")
            for first, second in edited.segments():
                if first.xy == second.xy:
                    raise ValueError("相邻多段线顶点不能重合；闭合时无需重复首点。")
                if first.bulge:
                    span = bulge_span(first, second)
                    if span is None:
                        raise ValueError("圆弧凸度过小，无法保留为弧。")
                    point(span.center)
                    positive_radius(span.radius)
    validate_extents(edited)
    return edited
