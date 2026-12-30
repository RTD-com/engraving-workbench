"""Planar geometry in millimetres, independent of the canvas."""

from collections.abc import Callable, Iterable
from dataclasses import dataclass
from fractions import Fraction
from math import atan, atan2, copysign, cos, degrees, hypot, isfinite, radians, sin, sqrt, ulp

from .editable_text import EditableText, make_editable_text

type Point = tuple[float, float]
MAX_EDIT_VERTICES = 10_000
MAX_BEZIER_POINTS = 4096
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
class DesignPoint:
    """Zero-dimensional design marker, not a drill instruction or a short path."""

    location: Point


@dataclass(frozen=True, slots=True)
class Line:
    start: Point
    end: Point


@dataclass(frozen=True, slots=True)
class Ellipse:
    """Analytic planar conic: centre + u*cos(t) + v*sin(t), with v=ratio*rot90(u)."""

    center: Point
    major_axis: Point
    ratio: float

    @property
    def minor_axis(self) -> Point:
        ux, uy = self.major_axis
        return -uy * self.ratio, ux * self.ratio


def make_ellipse(center, major_axis, ratio):
    result = Ellipse(point(center), point(major_axis), number(ratio))
    if not 0 < result.ratio <= 1:
        raise ValueError("椭圆短长半径比必须大于零且不超过 1。")
    cx, cy = result.center
    # The stored axes may individually be nonzero although their translated endpoints
    # collapse onto one line. Inspect both signs in the coordinates clients will draw.
    for sign in (1, -1):
        deltas = []
        for x, y in (result.major_axis, result.minor_axis):
            xx, yy = point((cx + sign*x, cy + sign*y))
            deltas.append((Fraction(xx)-Fraction(cx), Fraction(yy)-Fraction(cy)))
        (ax, ay), (bx, by) = deltas
        if ax*by - ay*bx <= 0:
            raise ValueError("椭圆半轴在当前坐标精度下退化。")
    return result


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


@dataclass(frozen=True, slots=True)
class BezierPath:
    """Open sequence of cubic spans. Consecutive spans share an exact anchor."""

    points: tuple[Point, ...]

    def spans(self):
        for start in range(0, len(self.points) - 1, 3):
            yield self.points[start:start + 4]


@dataclass(frozen=True, slots=True)
class CurveStep:
    """One directed span: straight, signed circular bulge, or two cubic handles."""
    end: Point
    bulge: float = 0.0
    handles: tuple[Point, ...] = ()


@dataclass(frozen=True, slots=True)
class CurveChain:
    """One design entity. The first anchor fixes the seam; closed is never inferred."""
    start: Point
    steps: tuple[CurveStep, ...]
    closed: bool
    joins: tuple[tuple[int, str], ...] = ()  # explicit bilateral cubic handle constraints

    @property
    def points(self):
        return (self.start, *(p for s in self.steps for p in (*s.handles, s.end)))

    def pieces(self):
        a = self.start
        for step in self.steps:
            if step.handles:
                yield BezierPath((a, *step.handles, step.end))
            elif step.bulge:
                yield Polyline((Vertex(*a, step.bulge), Vertex(*step.end)))
            else:
                yield Line(a, step.end)
            a = step.end


MAX_CURVE_STEPS = 256


def make_curve_chain(start, steps, closed, *, joins=()):
    if type(closed) is not bool or not isinstance(steps, (tuple, list)) or not 1 <= len(steps) <= MAX_CURVE_STEPS:
        raise ValueError(f"原生曲线须明确开闭，包含 1 到 {MAX_CURVE_STEPS} 段。")
    a = start = point(start)
    result = []
    for row in steps:
        if type(row) is not dict or not isinstance(row.get("kind"), str):
            raise ValueError("每段须指明真实段型。")
        kind = row["kind"]
        fields = {"line": {"kind", "end"}, "arc": {"kind", "end", "bulge"},
                  "cubic": {"kind", "end", "out_control", "in_control"}}
        if kind not in fields or row.keys() != fields[kind]:
            raise ValueError("原生段型和字段不一致。")
        end = point(row["end"])
        if end == a:
            raise ValueError("相邻锚点重合，不能构造方向明确的段。")
        b = number(row["bulge"]) if kind == "arc" else 0.0
        if kind == "arc":
            span = bulge_span(Vertex(*a, b), Vertex(*end))
            if span is None or not all(isfinite(v) for v in (*span.center, span.radius, span.sweep)) or not 0 < abs(span.sweep) < 360 or span.radius <= 0:
                raise ValueError("有向凸度不能可靠表示为真弧。")
            chord = hypot(end[0]-a[0], end[1]-a[1])
            # Work in endpoint scale, not the distant supporting circle's ULP:
            # a huge circle must not turn the input chord into disconnected arcs.
            tol = 16 * max(ulp(x) for x in (*a, *end, chord))
            for actual, expected in ((span.at(span.start), a), (span.at(span.start+span.sweep), end)):
                if not all(isfinite(v) for v in actual) or hypot(actual[0]-expected[0], actual[1]-expected[1]) > tol:
                    raise ValueError("真弧的支撑圆不能在当前精度接回输入锚点。")
        handles = (point(row["out_control"]), point(row["in_control"])) if kind == "cubic" else ()
        result.append(CurveStep(end, b, handles))
        a = end
    if closed and a != start:
        raise ValueError("闭合接缝必须精确返回第一个锚点；不会以近似距离补齐。")
    if not isinstance(joins, (tuple, list)) or len(joins) > len(result):
        raise ValueError("节点连接约束超出范围。")
    bound = []
    for row in joins:
        if not isinstance(row, (tuple, list)) or len(row) != 2:
            raise ValueError("需要节点编号和连接方式。")
        i, mode = row
        if (type(i) is not int or not (0 if closed else 1) <= i < len(result)
                or (bound and i <= bound[-1][0]) or mode not in ("smooth", "symmetric")
                or not result[i-1].handles or not result[i].handles):
            raise ValueError("约束只能标记有序且唯一的双三次连接点。")
        a = result[i-1].end
        left = tuple(Fraction(x)-Fraction(y) for x,y in zip(a, result[i-1].handles[1]))
        right = tuple(Fraction(x)-Fraction(y) for x,y in zip(result[i].handles[0], a))
        dot = left[0]*right[0]+left[1]*right[1]
        # Relative angular arithmetic witness, not a positional snap/merge tolerance.
        if dot <= 0 or abs(left[0]*right[1]-left[1]*right[0]) > dot*Fraction(1,10**12):
            raise ValueError("当前数值不能保留双三次手柄的非零公切向。")
        if mode == "symmetric" and any(abs(x-y) > max(abs(x),abs(y))*Fraction(1,10**12)
                                      for x,y in zip(left,right)):
            raise ValueError("当前数值不能保留对称手柄。")
        bound.append((i,mode))
    return CurveChain(start, tuple(result), closed, tuple(bound))


type Geometry = EditableText | CurveChain | DesignPoint | Ellipse | Line | Circle | Arc | Polyline | BezierPath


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


def _cubic_axis_extrema(values: tuple[float, ...]):
    yield values[0]
    yield values[-1]
    differences = tuple(b - a for a, b in zip(values, values[1:]))
    if not all(map(isfinite, differences)):
        scale = max(map(abs, values))
        differences = tuple(b / scale - a / scale for a, b in zip(values, values[1:]))
    scale = max(map(abs, differences))
    if not scale:
        return
    first, middle, last = (value / scale for value in differences)
    a, b, c = first - 2 * middle + last, 2 * (middle - first), first
    roots = ()
    if not a:
        if b:
            roots = (-c / b,)
    else:
        discriminant = b * b - 4 * a * c
        if discriminant >= 0:
            q = -(b + copysign(sqrt(discriminant), b)) / 2
            roots = (q / a, c / q) if q else (-b / (2 * a),)
    for t in roots:
        if 0 < t < 1:
            row = values
            for _ in range(3):
                row = tuple((1 - t) * left + t * right for left, right in zip(row, row[1:]))
            yield row[0]


def bounds_of(geometry: Geometry) -> Bounds:
    match geometry:
        case EditableText():
            return Bounds(*geometry.layout_box_mm())
        case DesignPoint((x, y)):
            return Bounds(x, y, x, y)
        case Line(start, end):
            points = [start, end]
        case Ellipse((x, y), (ux, uy), _):
            vx, vy = geometry.minor_axis
            dx, dy = hypot(ux, vx), hypot(uy, vy)
            return Bounds(x - dx, y - dy, x + dx, y + dy)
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
        case CurveChain():
            parts = iter(geometry.pieces())
            bounds = bounds_of(next(parts))
            for part in parts:
                bounds = bounds.union(bounds_of(part))
            return bounds
        case BezierPath():
            xs, ys = [], []
            for span in geometry.spans():
                xs.extend(_cubic_axis_extrema(tuple(p[0] for p in span)))
                ys.extend(_cubic_axis_extrema(tuple(p[1] for p in span)))
            return Bounds(min(xs), min(ys), max(xs), max(ys))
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
        case EditableText():
            raise ValueError("请在文字对象编辑中修改定位和大小；不将文字作为普通曲线变换。")
        case DesignPoint(location):
            return DesignPoint(mapped(location))
        case Line(start, end):
            return Line(mapped(start), mapped(end))
        case Ellipse(center, (ux, uy), ratio):
            if reflected:
                uy = -uy
            cosine, sine = _CARDINAL_DIRECTIONS.get(angle % 360, (cos(radians(angle)), sin(radians(angle))))
            return make_ellipse(mapped(center), ((ux*cosine - uy*sine)*factor, (ux*sine + uy*cosine)*factor), ratio)
        case Circle(center, radius):
            return Circle(mapped(center), positive_radius(radius * factor))
        case Arc(center, radius, start, end):
            if angle or reflected:
                span = arc_span(geometry)
                # Reflection reverses traversal. A DXF ARC still uses counterclockwise traversal.
                if span.sweep == 360:
                    # Station zero is used by path text and along-curve arrays.
                    # Derive both angles from the same rounded endpoint so the
                    # stored difference stays exactly one turn, even at 0.1°.
                    seam = (angle - span.start if reflected else span.start + angle) % 360
                    end = seam + 360
                    start = end - 360
                    if 0 < seam < 360 and start in (0, 360):
                        raise ValueError("整周圆弧的起点角度在当前精度下丢失。")
                else:
                    start = (angle - span.start - span.sweep if reflected else span.start + angle) % 360
                    end = start + span.sweep
            return Arc(mapped(center), positive_radius(radius * factor), start, end)
        case Polyline(vertices, closed):
            sign = -1 if reflected else 1
            return Polyline(tuple(Vertex(*mapped(v.xy), sign * v.bulge) for v in vertices), closed)
        case CurveChain(start, steps, closed):
            rows = [{"kind": "cubic", "out_control": mapped(s.handles[0]), "in_control": mapped(s.handles[1]),
                     "end": mapped(s.end)} if s.handles else
                    {"kind": "arc", "end": mapped(s.end), "bulge": -s.bulge if reflected else s.bulge} if s.bulge
                    else {"kind": "line", "end": mapped(s.end)} for s in steps]
            return make_curve_chain(mapped(start), rows, closed, joins=geometry.joins)
        case BezierPath(points):
            return make_bezier_path(tuple(mapped(p) for p in points))


def translate(geometry: Geometry, delta: Point) -> Geometry:
    dx, dy = delta
    return _map_similarity(geometry, lambda p: (p[0] + dx, p[1] + dy))


def rotate(geometry: Geometry, pivot: Point, angle_deg: float) -> Geometry:
    px, py = pivot
    angle = number(angle_deg) % 360
    if angle == 0:
        return geometry
    cosine, sine = _CARDINAL_DIRECTIONS.get(angle, (cos(radians(angle)), sin(radians(angle))))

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
    if isinstance(geometry, EditableText):
        # The binding model itself uses the planar primitives above.
        from .path_text import PathText
        return "PATH_TEXT" if isinstance(geometry, PathText) else "EDITABLE_TEXT"
    return "POINT" if isinstance(geometry, DesignPoint) else type(geometry).__name__.upper()


def geometry_dict(geometry: Geometry) -> dict:
    match geometry:
        case EditableText():
            return geometry.as_fields()
        case DesignPoint(location):
            return {"location": list(location)}
        case Line(start, end):
            return {"start": list(start), "end": list(end)}
        case Ellipse(center, axis, ratio):
            return {"center": list(center), "major_axis": list(axis), "ratio": ratio}
        case Circle(center, radius):
            return {"center": list(center), "radius": radius}
        case Arc(center, radius, start, end):
            return {"center": list(center), "radius": radius, "start_angle": start, "end_angle": end}
        case Polyline(vertices, closed):
            return {"vertices": [[v.x, v.y, v.bulge] for v in vertices], "closed": closed}
        case CurveChain(start, steps, closed):
            return {"start": list(start), "closed": closed,
                    **({"joins": [list(x) for x in geometry.joins]} if geometry.joins else {}),
                    "steps": [{"kind": "cubic", "end": list(s.end), "out_control": list(s.handles[0]),
                               "in_control": list(s.handles[1])} if s.handles else
                              {"kind": "arc", "end": list(s.end), "bulge": s.bulge} if s.bulge else
                              {"kind": "line", "end": list(s.end)} for s in steps]}
        case BezierPath(points):
            return {"points": [list(p) for p in points], "closed": False}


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


def make_bezier_path(points: object) -> BezierPath:
    if not isinstance(points, (list, tuple)) or not 4 <= len(points) <= MAX_BEZIER_POINTS or len(points) % 3 != 1:
        raise ValueError("三次 Bézier 路径需要 3n+1 个有序坐标，并在相邻段之间共享节点。")
    path = BezierPath(tuple(point(row) for row in points))
    if path.points[0] == path.points[-1] or any(p[0] == p[-1] for p in path.spans()):
        raise ValueError("本版本的开放 Bézier 路径不接受首尾或连续节点重合。")
    return path


def geometry_from_dict(kind: str, fields: dict) -> Geometry:
    match kind:
        case "PATH_TEXT":
            from .path_text import make_path_text
            return make_path_text({k: v for k, v in fields.items()
                                   if k not in {"id", "layer", "color", "type"}})
        case "EDITABLE_TEXT":
            # Some callers pass a whole Entity row, others only its shape.
            return make_editable_text({k: v for k, v in fields.items()
                                       if k not in {"id", "layer", "color", "type"}})
        case "POINT":
            return DesignPoint(point(fields["location"]))
        case "LINE":
            return Line(point(fields["start"]), point(fields["end"]))
        case "ELLIPSE":
            return make_ellipse(fields["center"], fields["major_axis"], fields["ratio"])
        case "CIRCLE":
            return Circle(point(fields["center"]), positive_radius(fields["radius"]))
        case "ARC":
            return Arc(point(fields["center"]), positive_radius(fields["radius"]),
                       number(fields["start_angle"]), number(fields["end_angle"]))
        case "POLYLINE":
            return make_polyline(fields["vertices"], fields["closed"])
        case "CURVECHAIN":
            chain = make_curve_chain(fields["start"], fields["steps"], fields["closed"], joins=fields.get("joins", ()))
            if not any(step.handles for step in chain.steps):
                raise ValueError("无三次段的线弧链应使用原生 POLYLINE。")
            return chain
        case "BEZIERPATH":
            if fields["closed"] is not False:
                raise ValueError("本版本只支持开放 Bézier 路径。")
            return make_bezier_path(fields["points"])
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
    if isinstance(original, EditableText):
        raise ValueError("请使用文字对象编辑及确认，不能把文字当作普通曲线数值编辑。")
    if isinstance(original, (BezierPath, CurveChain)):
        raise ValueError("暂不支持 Bézier 节点的数值编辑。")
    keys = {"ELLIPSE": {"center", "major_axis", "ratio"}, "POINT": {"location"}, "LINE": {"start", "end"}, "CIRCLE": {"center", "radius"},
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
