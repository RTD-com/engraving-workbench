"""One strict native LINE convex loop, never joined, edited or used as a device path."""

from dataclasses import dataclass
from fractions import Fraction as F
from math import atan2, degrees, inf, isqrt, nextafter

from . import cam, toolpath_preview
from .document import WorkbenchError
from .geometry import Line, Point
from .toolpath_preview import SplitContourCut as _Cut

SCOPE = "offline_convex_line_contour_toolpath"
VERIFICATION = "certified_convex_split_lines"
MAX_EDGES = 16
_XY_LIMIT = 1_000_000
_MIN_FEATURE = F(cam.EPSILON)
_MAX_ERROR = F(1, 10**9)
_SCALE = 1 << 96
_PRECISION = "CONVEX_LINE_PROFILE_PRECISION"
type _Vector = tuple[F, F]
type _Interval = tuple[F, F]
type _Box = tuple[_Interval, _Interval]


def _atan_bounds(x):
    # Alternating arctan series at 1/5 and 1/239 (Machin's identity).
    total = sum(((-1)**i * x**(2*i+1) / (2*i+1) for i in range(36)), F(0))
    return total, total + x**73 / 73


_ATAN_5, _ATAN_239 = _atan_bounds(F(1, 5)), _atan_bounds(F(1, 239))
_PI = (16*_ATAN_5[0]-4*_ATAN_239[1], 16*_ATAN_5[1]-4*_ATAN_239[0])


def order(edges):
    if (type(edges) is not list or not 3 <= len(edges) <= MAX_EDGES
            or any(type(row) is not dict or row.keys() != {"entity_id", "reverse"}
                   or type(row["entity_id"]) is not str or not 1 <= len(row["entity_id"]) <= 128
                   or type(row["reverse"]) is not bool for row in edges)
            or len({row["entity_id"] for row in edges}) != len(edges)):
        raise WorkbenchError("INVALID_ARGUMENT", f"须明确按序声明 3 至 {MAX_EDGES} 个不同原 LINE ID 和 reverse 布尔值。")
    return tuple((row["entity_id"], row["reverse"]) for row in edges)


def normalize_configuration(spec, setup, intent):
    if (type(spec) is not dict or spec.get("mode") != "closed_profile"
            or spec.get("compensation") not in ("inside", "outside") or "work_origin_mm" not in spec):
        raise WorkbenchError("INVALID_ARGUMENT", "凸直线闭环须明确内或外补偿及图纸工件原点。")
    if "start_near_mm" in spec:
        raise WorkbenchError("INVALID_START_HINT", "起点由首个指定原件决定，不择近或自动改序。")
    return toolpath_preview.normalize_design_setup(spec, setup, intent)


def _sub(a, b):
    return a[0]-b[0], a[1]-b[1]


def _dot(a, b):
    return a[0]*b[0] + a[1]*b[1]


def _cross(a, b):
    return a[0]*b[1] - a[1]*b[0]


def _sense(value):
    return (value > 0) - (value < 0)


def _pairs(values):
    return zip(values, values[1:] + values[:1], strict=True)


def _convex(points, sign):
    return len(set(points)) == len(points) and all(
        sign*_cross(_sub(b, a), _sub(q, a)) > 0 for a, b in _pairs(points) for q in points if q not in (a, b))


def _outline(entities, ordered):
    edges = []
    for entity, (_, reverse) in zip(entities, ordered, strict=True):
        if not isinstance(entity.geometry, Line):
            raise WorkbenchError("UNSUPPORTED_CONVEX_LINE_PROFILE", f"原对象 {entity.id} 不是独立原生 LINE。")
        a, b = (tuple(map(F, point)) for point in (entity.geometry.start, entity.geometry.end))
        edges.append((b, a) if reverse else (a, b))
    if any(a == b or b != edges[(i+1) % len(edges)][0] for i, (a, b) in enumerate(edges)):
        raise WorkbenchError("INVALID_CONVEX_LINE_CHAIN", "定向后各原边须严格首尾相接且非零，不吸附或补缝。")
    vertices = tuple(a for a, _ in edges)
    directions = tuple(_sub(b, a) for a, b in edges)
    sign = _sense(_cross(*directions[:2]))
    if not sign or not _convex(vertices, sign) or not any(dx and dy for dx, dy in directions):
        raise WorkbenchError("UNSUPPORTED_CONVEX_LINE_PROFILE", "须为单一严格凸、至少一条斜边的原直线环。")
    if any(_dot(d, d) <= _MIN_FEATURE**2 for d in directions):
        raise WorkbenchError(_PRECISION, "原直边低于可核最小长度。")
    return vertices, directions, sign


def _sqrt(value):
    n, d = isqrt(value.numerator), isqrt(value.denominator)
    if (n*n, d*d) == (value.numerator, value.denominator):
        exact = F(n, d)
        return exact, exact
    lo = F(isqrt((value.numerator * _SCALE**2) // value.denominator), _SCALE)
    return lo, lo + F(1, _SCALE)


def _sum(a, b):
    return a[0]+b[0], a[1]+b[1]


def _times(box, scalar):
    a, b = box[0]*scalar, box[1]*scalar
    return min(a, b), max(a, b)


def _dot_box(vector, box):
    return _sum(_times(box[0], vector[0]), _times(box[1], vector[1]))


def _point_box(point):
    return tuple((c, c) for c in point)


def _translate(box, delta):
    return tuple(_sum(interval, (v, v)) for interval, v in zip(box, delta, strict=True))


@dataclass(frozen=True, slots=True)
class _Position:
    work: Point
    roundtrip: _Vector
    reprojected: _Vector
    ideal: _Box


def _within_error(value, interval, budget):
    return all(abs(value - edge) <= budget for edge in interval)


def _position(ideal, origin, budget, *, original=None):
    work, mapped, reprojected = [], [], []
    for i, ((lo, hi), anchor) in enumerate(zip(ideal, origin, strict=True)):
        if max(abs(lo), abs(hi), abs(lo+anchor), abs(hi+anchor), abs(anchor)) > _XY_LIMIT:
            raise WorkbenchError(_PRECISION, "原图、刀心或来回坐标超出 ±1,000,000 mm 可核范围。")
        w = float((lo + hi)/2)
        drawn = F(w + float(anchor))
        back = F(float(drawn)-float(anchor))
        if (abs(drawn) > _XY_LIMIT or abs(back) > _XY_LIMIT
                or original is not None and drawn != original[i]
                or not all(_within_error(v, (lo, hi), budget) for v in (F(w), drawn-anchor, back))):
            raise WorkbenchError(_PRECISION, "原线或补偿端点在实际工件与来回图纸坐标不能保留。")
        work.append(w)
        mapped.append(drawn-anchor)
        reprojected.append(back)
    return _Position(tuple(work), tuple(mapped), tuple(reprojected), ideal)


def _directions_match(a, b, direction):
    for d in (_sub(tuple(map(F, b.work)), tuple(map(F, a.work))),
              _sub(b.roundtrip, a.roundtrip), _sub(b.reprojected, a.reprojected)):
        if (_dot(d, d) <= _MIN_FEATURE**2
                or tuple(map(_sense, d)) != tuple(map(_sense, direction))):
            raise WorkbenchError(_PRECISION, "补偿边方向或长度在实际坐标／来回映射中塌缩。")


def _inset(points, directions, outward, lengths, radius, origin, budget, sign):
    inward = tuple((-x, -y) for x, y in outward)
    lines = tuple(_sum((_dot(n, p),)*2, _times(length, radius))
                  for p, n, length in zip(points, inward, lengths, strict=True))
    shifted = []
    for i, n in enumerate(inward):
        previous = inward[i-1]
        den = _cross(previous, n)
        box = (_sum(_times(lines[i-1], n[1]/den), _times(lines[i], -previous[1]/den)),
               _sum(_times(lines[i-1], -n[0]/den), _times(lines[i], previous[0]/den)))
        # Do not erase an original side. Every nonincident inset half-plane
        # must retain this vertex strictly, not just the original polygon.
        vertex = _position(box, origin, budget)
        for k, (normal, offset) in enumerate(zip(inward, lines, strict=True)):
            if k in (i, (i-1) % len(inward)):
                continue
            if any(_dot_box(normal, possible)[0] <= offset[1] for possible in _position_boxes(vertex)):
                raise WorkbenchError("OFFSET_COLLAPSE", "内移交点失去一条原边、净宽不正或无法保留全部原边。")
        shifted.append(vertex)
    for name in ("work", "roundtrip", "reprojected"):
        if not _convex(tuple(tuple(map(F, getattr(p, name))) for p in shifted), sign):
            raise WorkbenchError(_PRECISION, "内移后的实际闭环不能保留原严格凸边与走向。")
    cuts = []
    for i, ((a, b), vector) in enumerate(zip(_pairs(shifted), directions, strict=True)):
        _directions_match(a, b, vector)
        cuts.append(_Cut(a.work, b.work, (i,)))
    return cuts, [box for edge in shifted for box in _position_boxes(edge)]


def _taylor(x, sine):
    term = x if sine else F(1)
    total = term
    for i in range(1, 16):
        j = 2*i + int(sine)
        term *= -x*x / (j*(j-1))
        total += term
    n = 32 + int(sine)
    next_bound = total - term*x*x/(n*(n-1))
    return min(total, next_bound), max(total, next_bound)


def _cardinal(index):
    x, y = ((1, 0), (0, 1), (-1, 0), (0, -1))[index % 4]
    return F(x), F(y)


def _encoded_unit(angle):
    """Bound the actual encoded angular endpoint, independently of libm."""
    quadrant, remainder = divmod(angle % 360, F(90))
    if not remainder:
        return _point_box(_cardinal(quadrant))
    lo, hi = _times(_PI, remainder/180)
    mid = F(int((lo+hi)/2 * _SCALE), _SCALE)
    reserve = max(abs(lo-mid), abs(hi-mid))  # sine and cosine are 1-Lipschitz.
    intervals = (_sum(_taylor(mid, sine), (-reserve, reserve)) for sine in (False, True))
    c, s = ((max(F(-1), a), min(F(1), b)) for a, b in intervals)
    if quadrant == 0:
        return c, s
    if quadrant == 1:
        return _times(s, -1), c
    if quadrant == 2:
        return _times(c, -1), _times(s, -1)
    return s, _times(c, -1)


def _position_boxes(p):
    return p.ideal, _point_box(tuple(map(F, p.work))), _point_box(p.roundtrip), _point_box(p.reprojected)


def _arc_bounds(start, end, center, na, nb, sign, radius, budget):
    # atan2 proposes encoding only. Check its mathematical decoded endpoints
    # below using exact intervals before trusting the chosen arc.
    angle = degrees(atan2(float(na[1]), float(na[0]))) % 360
    if angle == 360:
        angle = 0.
    sweep = degrees(atan2(float(_cross(na, nb)), float(_dot(na, nb))))
    delta = _sub(tuple(map(F, start.work)), tuple(map(F, end.work)))
    if not 0 < sweep*sign < 180 or _dot(delta, delta) <= _MIN_FEATURE**2:
        raise WorkbenchError(_PRECISION, "外圆角的真实顺逆、角度或弦长不能可靠表示。")
    work = tuple(map(F, center.work))
    origin_of_circle = tuple(q[0] for q in center.ideal)
    boxes = []
    start_angle = F(angle)
    # Also enclose implementations that add the two published binary64
    # angles before evaluating the arc endpoint.
    end_angles = (start_angle + F(sweep), F(angle+sweep))
    for p, angles in ((start, (start_angle,)), (end, end_angles)):
        for theta in angles:
            displacement = tuple(_times(v, radius) for v in _encoded_unit(theta))
            for xy, desired in ((work, _point_box(tuple(map(F, p.work)))),
                                (center.roundtrip, _point_box(p.roundtrip)), (origin_of_circle, p.ideal),
                                (center.reprojected, _point_box(p.reprojected))):
                endpoint = _translate(displacement, xy)
                if not all(_within_error(v, interval, budget) for expected, interval in zip(desired, endpoint, strict=True)
                           for v in expected):
                    raise WorkbenchError(_PRECISION, "真圆角编码端点不能在误差上限内保留原补偿切点。")
                boxes.append(endpoint)
    low, high = min(start_angle, *end_angles), max(start_angle, *end_angles)
    for i in range(4):
        cardinal = _cardinal(i)
        ideal = sign*_cross(na, cardinal) >= 0 and sign*_cross(cardinal, nb) >= 0
        encoded = any(low <= 90*i + turn <= high for turn in (-360, 0, 360))
        if ideal or encoded:
            for xy in (work, center.roundtrip, origin_of_circle, center.reprojected):
                boxes.append(_point_box(tuple(a + radius*b for a, b in zip(xy, cardinal, strict=True))))
    return angle, sweep, boxes


def _outside(points, anchors, directions, outward, lengths, radius, origin, budget, sign):
    rails = []
    for (a, b), normal, (lo, hi) in zip(_pairs(points), outward, lengths, strict=True):
        if not 0 < lo <= hi:
            raise WorkbenchError(_PRECISION, "不能界定原斜边的单位法线。")
        shift = tuple(_times((radius/hi, radius/lo), component) for component in normal)
        rails.append(tuple(_position(_translate(shift, p), origin, budget) for p in (a, b)))
    cuts, boxes = [], []
    for i, ((a, b), vector) in enumerate(zip(rails, directions, strict=True)):
        _directions_match(a, b, vector)
        following = (i+1) % len(rails)
        next_start = rails[following][0]
        corner = anchors[following]
        angle, sweep, envelope = _arc_bounds(b, next_start, corner, outward[i], outward[following],
                                               sign, radius, budget)
        cuts.extend((_Cut(a.work, b.work, (i,)),
                     _Cut(b.work, next_start.work, (i, following), corner.work, angle, sweep)))
        boxes.extend((*_position_boxes(a), *_position_boxes(b), *envelope))
    return cuts, boxes


def _extent(boxes):
    return tuple(extreme(box[axis][end] for box in boxes) for end, extreme in enumerate((min, max)) for axis in (0, 1))


def _directed(value, upper):
    n = float(value)
    if (upper and F(n) < value) or (not upper and F(n) > value):
        return nextafter(n, inf if upper else -inf)
    return n


def preview(entities, ordered, parameters):
    drawing, directions, sign = _outline(entities, ordered)
    winding = "clockwise" if sign < 0 else "counterclockwise"
    if parameters.get("direction", winding) != winding:
        raise WorkbenchError("INVALID_DIRECTION", "声明走向相反；不自动翻转原件顺序。")
    origin = tuple(map(F, parameters["work_origin_mm"]))
    radius = F(parameters["tool_diameter_mm"])/2
    if radius <= _MIN_FEATURE:
        raise WorkbenchError(_PRECISION, "刀具半径低于可核最小尺寸。")
    budget = min(_MAX_ERROR, radius/1_000_000)
    points = tuple(_sub(p, origin) for p in drawing)
    anchors = tuple(_position(_point_box(p), origin, budget, original=d) for p, d in zip(points, drawing, strict=True))
    if not _convex(tuple(tuple(map(F, p.work)) for p in anchors), sign):
        raise WorkbenchError(_PRECISION, "原闭环在实际工件坐标不能保留严格凸性。")
    for (a, b), vector in zip(_pairs(anchors), directions, strict=True):
        _directions_match(a, b, vector)
    normals = tuple((sign*dy, -sign*dx) for dx, dy in directions)
    lengths = tuple(_sqrt(_dot(d, d)) for d in directions)
    outside = parameters["compensation"] == "outside"
    if outside:
        cuts, boxes = _outside(points, anchors, directions, normals, lengths, radius, origin, budget, sign)
    else:
        cuts, boxes = _inset(points, directions, normals, lengths, radius, origin, budget, sign)
    bounds = _extent(boxes)
    a, b, c, d = bounds
    left, bottom, right, top = map(F, parameters["stock_bounds_mm"])
    if not (left <= a < c <= right and bottom <= b < d <= top):
        raise WorkbenchError("OUT_OF_BOUNDS", "完整补偿刀心及真弧轴向极值未证实留在明确工件边界内。")
    ox, oy = origin
    if any(abs(x) > _XY_LIMIT for x in (*bounds, a+ox, b+oy, c+ox, d+oy)):
        raise WorkbenchError(_PRECISION, "实际轮廓极值在工件或图纸超过可核坐标限。")
    steps, sources = toolpath_preview.split_contour_steps(
        cuts, ordered, float(radius), parameters["safety_z_mm"],
        toolpath_preview.split_contour_depths(parameters, precision_code=_PRECISION, label="凸直线闭环"),
    )
    evidence = {
        "verification": VERIFICATION, "winding": winding,
        "corner_policy": "rounded_convex_vertex" if outside else "inset_line_intersection",
        "source_bounds_drawing_xy_mm": list(map(float, _extent([_point_box(p) for p in drawing]))),
        "centerline_bounds_work_xy_mm": [_directed(x, i >= 2) for i, x in enumerate(bounds)],
        "stock_verification": "bounded_cutter_center_xy_including_directed_arc_extrema",
        "xy_encoding_error_limit_mm": _directed(budget, True),
        "toolpath_exportable": False, "machine_ready": False, "writes_files": False,
    }
    return steps, sources, evidence
