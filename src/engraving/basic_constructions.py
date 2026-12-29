"""Planar definitions shared by canvas picks and the guarded command API."""

from fractions import Fraction
from math import cos, dist, hypot, pi, sin, tan, tau, ulp

from .constructions import capsule_outline, rounded_rectangle
from .dxf_ellipse import bounded_full_ellipse
from .geometry import Circle, DesignPoint, Polyline, Vertex, make_ellipse, number, point, positive_radius
from .precision import ARRAY_LIMIT
from .segments import arc_through


_FIELDS = {
    "point": ("position_mm",),
    "circle_diameter": ("center_mm", "diameter_mm"),
    "circle_diameter_ends": ("first_mm", "second_mm"),
    "circle_three_points": ("first_mm", "second_mm", "third_mm"),
    "ellipse_box": ("first_mm", "second_mm"),
    "ellipse_directed": ("center_mm", "axis_point_mm", "width_point_mm"),
    "ellipse_axes": ("center_mm", "x_radius_mm", "y_radius_mm"),
    "rectangle_corners": ("first_mm", "second_mm", "corner_radius_mm"),
    "polygon_inscribed": ("center_mm", "radial_mm", "sides"),
    "polygon_circumscribed": ("center_mm", "radial_mm", "sides"),
    "polygon_edge": ("first_mm", "second_mm", "sides", "side"),
    "star_two_radii": ("center_mm", "tip_mm", "inner_radius_mm", "sides"),
}


def _mid(a, b):
    return tuple((Fraction(x) + Fraction(y)) / 2 for x, y in zip(a, b, strict=True))


def _distance_agrees(actual, intended):
    # Relative to the represented feature, not a manufacturing tolerance.
    actual, intended = number(actual), positive_radius(intended)
    if actual <= 0 or abs(actual - intended) > 128 * ulp(intended):
        raise ValueError("已指定的点、边长或半径在当前坐标精度下无法保持。")


def _circle(center, r, refs):
    shape = Circle(point(center), positive_radius(r))
    for p in refs:
        _distance_agrees(dist(shape.center, p), shape.radius)
    return shape


def _polygon(mode, spec):
    n = spec["sides"]
    if type(n) is not int or not 3 <= n <= ARRAY_LIMIT:
        raise ValueError(f"正多边形边数须为 3 至 {ARRAY_LIMIT} 的整数。")
    sign = 1
    if mode == "polygon_edge":
        a, b = point(spec["first_mm"]), point(spec["second_mm"])
        if spec["side"] not in ("left", "right"):
            raise ValueError("必须明确指定有向边的左侧或右侧。")
        sign = 1 if spec["side"] == "left" else -1
        ax, ay = _mid(a, b)
        dx, dy = point((b[0] - a[0], b[1] - a[1]))
        edge = positive_radius(hypot(dx, dy))
        h = sign / (2 * tan(pi / n))
        cx, cy = point((float(ax) - h * dy, float(ay) + h * dx))
        rx, ry = a[0] - cx, a[1] - cy
    else:
        cx, cy = point(spec["center_mm"])
        a = point(spec["radial_mm"])
        rx, ry = point((a[0] - cx, a[1] - cy))
        positive_radius(hypot(rx, ry))
        if mode == "polygon_circumscribed":
            # The picked point denotes the midpoint of side 0, not a vertex.
            h = tan(pi / n)
            rx, ry = rx + h * ry, ry - h * rx
        edge = number((2 * sin(pi / n)) * hypot(rx, ry))
    vertices = []
    for i in range(n):
        angle = sign * tau * i / n
        x, y = cos(angle), sin(angle)
        location = ((a if i == 0 else b) if mode == "polygon_edge" and i < 2 else
                    a if mode == "polygon_inscribed" and i == 0 else
                    (cx + (rx * x - ry * y), cy + (rx * y + ry * x)))
        vertices.append(Vertex(*point(location)))
    poly = Polyline(tuple(vertices), True)
    if len({v.xy for v in vertices}) != n:
        raise ValueError("正多边形顶点在当前坐标精度下重合。")
    # Accumulated trigonometric reduction and absolute-coordinate rounding can
    # exceed one edge ULP. Bound residual against the radius only if it is also
    # small relative to the shortest intended edge.
    radius = hypot(rx, ry)
    for u, v in poly.segments():
        actual = number(dist(u.xy, v.xy))
        if actual <= 0 or abs(actual - edge) > min(128 * ulp(radius), 1e-9 * edge):
            raise ValueError("构造得到的边长不一致，不能作为正多边形提交。")
    return poly


def construct(spec):
    if type(spec) is not dict or type(spec.get("mode")) is not str or spec["mode"] not in _FIELDS:
        raise ValueError("未知基础绘图方式。")
    mode = spec["mode"]
    allowed = {"mode", *_FIELDS[mode]}
    if mode.startswith("ellipse_") and "tolerance_mm" in spec:
        allowed.add("tolerance_mm")
    if set(spec) != allowed:
        raise ValueError("该方式须且只可提供：" + "、".join(_FIELDS[mode]) + "。")
    if mode == "point":
        return DesignPoint(point(spec["position_mm"]))
    if mode == "star_two_radii":
        cx, cy = point(spec["center_mm"])
        tip = point(spec["tip_mm"])
        ux, uy = point((tip[0] - cx, tip[1] - cy))
        outer = positive_radius(hypot(ux, uy))
        inner = positive_radius(spec["inner_radius_mm"])
        n = spec["sides"]
        if type(n) is not int or not 3 <= n <= ARRAY_LIMIT // 2 or not inner < outer * cos(pi/n):
            raise ValueError("双半径直边星形须有至少三个尖，内部半径须形成可分辨的凹角。")
        vertices = []
        for i in range(2*n):
            ratio = inner/outer if i % 2 else 1.
            ang = i*pi/n
            x, y = ux*ratio, uy*ratio
            v = tip if i == 0 else point((cx + (x*cos(ang)-y*sin(ang)), cy + (x*sin(ang)+y*cos(ang))))
            _distance_agrees(dist(v, (cx, cy)), inner if i % 2 else outer)
            vertices.append(Vertex(*v))
        if len({v.xy for v in vertices}) != 2*n:
            raise ValueError("星形顶点在当前坐标下无法区分。")
        return Polyline(tuple(vertices), True)
    if mode.startswith("polygon_"):
        return _polygon(mode, spec)
    if mode == "circle_diameter":
        return Circle(point(spec["center_mm"]), positive_radius(positive_radius(spec["diameter_mm"]) / 2))
    if mode == "ellipse_directed":
        cx, cy = map(Fraction, point(spec["center_mm"]))
        x, y = map(Fraction, point(spec["axis_point_mm"]))
        ux, uy = x-cx, y-cy
        x, y = map(Fraction, point(spec["width_point_mm"]))
        length2 = ux*ux + uy*uy
        if not length2:
            raise ValueError("第一轴端点不能与中心重合。")
        ratio = abs(ux*(y-cy) - uy*(x-cx)) / length2
        if not ratio:
            raise ValueError("宽度点不能落在第一轴上。")
        vx, vy = -uy*ratio, ux*ratio
        if ratio > 1:
            ux, uy, vx, vy, ratio = vx, vy, -ux, -uy, 1/ratio
        return _ellipse(cx, cy, ux, uy, vx, vy, ratio, spec)
    if mode == "ellipse_axes":
        cx, cy = map(Fraction, point(spec["center_mm"]))
        rx, ry = (Fraction(positive_radius(spec[k])) for k in ("x_radius_mm", "y_radius_mm"))
    else:
        a, b = point(spec["first_mm"]), point(spec["second_mm"])
        if mode == "circle_diameter_ends":
            center = tuple(map(float, _mid(a, b)))
            r = hypot(*(float((Fraction(x) - Fraction(y)) / 2) for x, y in zip(a, b, strict=True)))
            return _circle(center, r, (a, b))
        if mode == "circle_three_points":
            c = point(spec["third_mm"])
            arc = arc_through(a, b, c)
            return _circle(arc.center, arc.radius, (a, b, c))
        if a[0] == b[0] or a[1] == b[1]:
            raise ValueError("对角点需要形成非零的宽和高。")
        if mode == "rectangle_corners":
            r = number(spec["corner_radius_mm"])
            x, y = min(a[0], b[0]), min(a[1], b[1])
            u, v = max(a[0], b[0]), max(a[1], b[1])
            if r == 0:
                return Polyline((Vertex(x, y), Vertex(u, y), Vertex(u, v), Vertex(x, v)), True)
            w, h = number(u - x), number(v - y)
            if x + w != u or y + h != v:
                raise ValueError("当前坐标精度无法保持指定的对角点。")
            # Explicit full rounding: the short side limits the fillet. Preserve true arcs.
            if r >= min(w, h)/2:
                if w == h:
                    return Circle(tuple(map(float, _mid((x, y), (u, v)))), positive_radius(w/2))
                return capsule_outline((x, y), w, h)
            return rounded_rectangle((x, y), w, h, r)
        cx, cy = _mid(a, b)
        rx, ry = (abs(Fraction(x) - Fraction(y)) / 2 for x, y in zip(a, b, strict=True))
    axes = (rx, 0, 0, ry) if rx >= ry else (0, ry, -rx, 0)
    return _ellipse(cx, cy, *axes, min(rx, ry)/max(rx, ry), spec)


def _ellipse(cx, cy, ux, uy, vx, vy, ratio, spec):
    if "tolerance_mm" in spec:
        return bounded_full_ellipse((cx, cy, ux, uy, vx, vy), positive_radius(spec["tolerance_mm"]))
    return make_ellipse((float(cx), float(cy)), (float(ux), float(uy)), float(ratio))
