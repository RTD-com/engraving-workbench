"""Read a nominal 2D design measurement; no scene, persistent state or machining units.

Points are binding *features*, never nearest-neighbour guesses or mutable vertex indices.
A report contains full binary-float model values. Display formatting is the caller's job.
"""
from fractions import Fraction
from math import atan2, degrees, dist, fsum, hypot

from .geometry import (Arc, BezierPath, Circle, CurveChain, DesignPoint, Ellipse,
                       Line, Polyline, arc_span, combined_bounds, number, point)

POSITION_KINDS = frozenset(("coordinate", "distance", "horizontal", "vertical", "three_point_angle"))
KINDS = POSITION_KINDS | {"length", "line_angle", "arc_sweep", "radius", "diameter", "bounds",
                          "curve_length_estimate"}
CARDINALITY = {"coordinate": 1, "distance": 2, "horizontal": 2, "vertical": 2,
               "length": 1, "line_angle": 2, "three_point_angle": 3, "arc_sweep": 1,
               "radius": 1, "diameter": 1, "curve_length_estimate": 1}
MAX_SELECTION = 32
# Input complexity limit; neither a snap distance nor a material tolerance.
MAX_MEASURE_POINTS = 10_000
CURVE_ABSOLUTE_GAP_MM = 1e-3
CURVE_RELATIVE_GAP = 1e-6
CURVE_MAX_DEPTH = 24
CURVE_MAX_VISITS = 16384


def _budget(shape):
    if isinstance(shape, Polyline):
        return len(shape.vertices)
    if isinstance(shape, BezierPath):
        return len(shape.points)
    if isinstance(shape, CurveChain):
        return 1 + sum(1 + len(s.handles) for s in shape.steps)
    return 1


def _checked_shape(shape):
    # Deferred import: the review helper also serves document/undo clients.
    from .geometry_review import BLOCKING, REASONS, review_geometry

    if not isinstance(shape, (Line, Circle, Arc, Polyline, BezierPath, CurveChain,
                              Ellipse, DesignPoint)):
        raise ValueError("尺寸测量只接受明确的二维设计几何，不用文字字格或其他显示框代替。")
    info = review_geometry(shape)
    for issue in info["issues"]:
        if issue["code"] in BLOCKING or issue["code"] == "review_limit":
            raise ValueError(REASONS[issue["code"]])


def _feature(shape, selector):
    if isinstance(shape, Line):
        if selector == "start":
            return selector, point(shape.start)
        if selector == "end":
            return selector, point(shape.end)
        if selector == "midpoint":
            # Avoid overflow in (a+b)/2 and loss of a small representable midpoint.
            middle = tuple(float((Fraction(x) + Fraction(y)) / 2)
                           for x, y in zip(shape.start, shape.end))
            if shape.start != shape.end and middle in (shape.start, shape.end):
                raise ValueError("直线中点在当前坐标范围内无法与端点区分。")
            return selector, middle
        raise ValueError("测量直线位置时须明确选 start、end 或 midpoint。")
    if isinstance(shape, DesignPoint) and selector in (None, "point"):
        return "point", point(shape.location)
    if isinstance(shape, (Circle, Arc, Ellipse)) and selector in (None, "center"):
        return "center", point(shape.center)
    raise ValueError("该对象没有指定的稳定特征点；不会改选邻近点或控制点。")


def _angle(a, b, c, d):
    # Vectors b-a and d-c. Exact float-coordinate differences, cross and dot prevent
    # overflow, underflow or cancellation from turning a real angle into 0/180.
    ux, uy = (Fraction(q) - Fraction(p) for p, q in zip(a, b))
    vx, vy = (Fraction(q) - Fraction(p) for p, q in zip(c, d))
    if (not ux and not uy) or (not vx and not vy):
        raise ValueError("角度需要两条非零方向；不能用重合的点构造角度。")
    cross, dot = abs(ux * vy - uy * vx), ux * vx + uy * vy
    scale = max(cross, abs(dot))
    value = degrees(atan2(float(cross / scale), float(dot / scale)))
    if cross and value in (0.0, 180.0):
        raise ValueError("当前坐标精度不足以报告该非共线夹角。")
    return value


def _length(shape):
    # segments_of knows signed circular bulges and true full turns; it rejects
    # Bezier/ellipse rather than silently traversing their control polygons.
    from .segments import segments_of

    if isinstance(shape, (DesignPoint, Ellipse, BezierPath)):
        raise ValueError("该类型没有受支持的解析线弧长度；不以弦、控制多边形或近似周长代替。")
    parts = shape.pieces() if isinstance(shape, CurveChain) else (shape,)
    def lengths():
        for part in parts:
            if isinstance(part, BezierPath):
                raise ValueError("组合曲线含三次段，不能报告为解析线弧长度。")
            for edge in segments_of(part):
                value = number(edge.length)
                if value <= 0:
                    raise ValueError("边长在当前表示下不能解析。")
                yield value
    length = number(fsum(lengths()))
    if length <= 0:
        raise ValueError("所选对象没有可量测的线弧段。")
    return length


def _guides(shape):
    """A few semantic guide points only, not a sampled polyline or toolpath."""
    if isinstance(shape, Line):
        return [shape.start, shape.end]
    if isinstance(shape, Circle):
        c = shape.center
        return [c, (c[0] + shape.radius, c[1])]
    if isinstance(shape, Arc):
        span = arc_span(shape)
        return [span.center, span.at(span.start), span.at(span.start + span.sweep)]
    if isinstance(shape, Polyline):
        return [shape.vertices[0].xy, shape.vertices[-1].xy]
    return [shape.start, shape.steps[-1].end]   # line/arc-only CurveChain


def _curve_chord(a, b):
    # The controls are exact dyadic differences of the represented input floats.
    # Only the distance itself is evaluated in floating point. The interval is
    # an estimate, not a directed-rounding/certified numerical error bound.
    dx, dy = b[0] - a[0], b[1] - a[1]
    length = number(hypot(float(dx), float(dy)))
    if length == 0 and (dx or dy):
        raise ValueError("三次段在当前数值范围下的弦长不可表示。")
    return length


def _split_cubic(row):
    def midway(a, b):
        return tuple((x+y)/2 for x, y in zip(a, b))

    a, b, c, d = row
    ab, bc, cd = midway(a, b), midway(b, c), midway(c, d)
    abc, bcd = midway(ab, bc), midway(bc, cd)
    mid = midway(abc, bcd)
    return (a, ab, abc, mid), (mid, bcd, cd, d)


def _curve_length_estimate(shape):
    """Chord/control-polygon estimate for stored native cubic curves only.

    Evaluate each cubic in its own translated coordinate system. At a leaf,
    accept polygon-minus-chord <= its share of the fixed absolute budget plus
    the relative target times the chord. Splitting halves the absolute share.
    Thus the observed aggregate interval width is bounded approximately by
    absolute target + relative target * aggregate lower estimate. Coordinate
    differences and subdivision are dyadic exact; distance/sums are not rounded
    outward. Never issue an enclosure certificate or a manufacturing tolerance.
    """
    if isinstance(shape, BezierPath):
        parts = (shape,)
        guides = [shape.points[0], shape.points[-1]] if shape.points else []
    elif isinstance(shape, CurveChain):
        parts = tuple(shape.pieces())
        guides = [shape.start, shape.steps[-1].end] if shape.steps else []
    else:
        raise ValueError("仅含原生三次 Bézier 的曲线可用三次弧长估算；其他曲线使用相应的解析测量。")
    spans, lows, highs = [], [], []
    for part in parts:
        if isinstance(part, BezierPath):
            if len(part.points) < 4 or len(part.points) % 3 != 1:
                raise ValueError("原生三次路径缺少完整控制点。")
            for span in part.spans():
                origin = span[0]
                controls = tuple(tuple(Fraction(x) - Fraction(o) for x, o in zip(p, origin))
                                 for p in map(point, span))
                spans.append(controls)
        else:
            value = _length(part)
            lows.append(value)
            highs.append(value)
    if not spans:
        raise ValueError("所选曲线不含原生三次 Bézier 段；请使用解析长度。")
    visits = leaves = 0
    budget = CURVE_ABSOLUTE_GAP_MM / len(spans)
    for controls in spans:
        stack = [(controls, budget, 0)]
        while stack:
            row, allowed, depth = stack.pop()
            visits += 1
            if visits > CURVE_MAX_VISITS:
                raise ValueError("三次弧长估算超过工作量上限，未获得目标估算区间。")
            lower = _curve_chord(row[0], row[-1])
            upper = number(fsum(_curve_chord(a, b) for a, b in zip(row, row[1:])))
            if upper < lower:
                raise ValueError("当前浮点表示不能取得方向一致的三次弧长估算区间。")
            if upper-lower <= allowed + CURVE_RELATIVE_GAP * lower:
                lows.append(lower)
                highs.append(upper)
                leaves += 1
                continue
            if depth >= CURVE_MAX_DEPTH:
                raise ValueError("三次弧长估算达到细分深度上限，未取得目标估算区间。")
            left, right = _split_cubic(row)
            stack.append((right, allowed/2, depth+1))
            stack.append((left, allowed/2, depth+1))
    lower, upper = number(fsum(lows)), number(fsum(highs))
    gap = upper-lower
    if upper <= 0 or gap < 0 or gap > CURVE_ABSOLUTE_GAP_MM + CURVE_RELATIVE_GAP * lower:
        raise ValueError("三次弧长估算未取得有限、非退化的目标估算区间。")
    return lower + gap/2, guides, dict(
        method="cubic_de_casteljau_chord_control_polygon", estimated=True, certified=False,
        lower_estimate_mm=lower, upper_estimate_mm=upper, observed_interval_width_mm=gap,
        absolute_gap_target_mm=CURVE_ABSOLUTE_GAP_MM, relative_gap_target=CURVE_RELATIVE_GAP,
        cubic_span_count=len(spans), cubic_leaf_count=leaves, subdivision_visits=visits)


def measure(items, kind, anchors=()):
    """Measure one stable ordered selection. Units: mm or deg (XY, X-right/Y-up).

    A line has no implicit position selector. A named point or conic centre is
    unambiguous without one. Non-position measurements reject extra selectors.
    Angle between directed lines is unsigned [0,180]; the vertex of a three-point
    angle is the second selected point. A native ARC uses CCW sweep, not the
    smaller angle between its endpoint radii. BOUNDS is [minX,minY,maxX,maxY].
    curve_length_estimate is explicitly approximate and is not a persisted
    dimension kind (only native curves containing cubic Bézier spans).
    """
    if (not isinstance(kind, str) or kind not in KINDS or
            not isinstance(items, (list, tuple)) or not 1 <= len(items) <= MAX_SELECTION):
        raise ValueError("请选择有效的测量方式和 1–32 个设计对象。")
    if kind in CARDINALITY and len(items) != CARDINALITY[kind]:
        raise ValueError(f"此测量方式需要 {CARDINALITY[kind]} 个有序对象。")
    if len({e.id for e in items}) != len(items):
        raise ValueError("每个特征须来自明确且不重复的选定对象。")
    if (not isinstance(anchors, (list, tuple)) or
            (anchors and (kind not in POSITION_KINDS or len(anchors) != len(items)
                          or any(type(a) is not str for a in anchors)))):
        raise ValueError("特征名称必须与所选对象逐一对应；非特征点测量不接受特征名称。")
    shapes = [e.geometry for e in items]
    if sum(_budget(s) for s in shapes) > MAX_MEASURE_POINTS:
        raise ValueError("此次测量的原始点数超出上限；请缩小选区。")
    for s in shapes:
        _checked_shape(s)

    s = shapes[0]
    unit, names, extra = "mm", [], {}
    if kind in POSITION_KINDS:
        resolved = [_feature(g, a) for g, a in zip(shapes, anchors or [None] * len(items))]
        names, guides = zip(*resolved)
        if kind == "coordinate":
            value = list(guides[0])
        elif kind == "three_point_angle":
            a, b, c = guides
            value, unit = _angle(b, a, b, c), "deg"
        else:
            a, b = guides
            value = (dist(a, b) if kind == "distance" else
                     abs(b[0] - a[0]) if kind == "horizontal" else abs(b[1] - a[1]))
    elif kind == "bounds":
        b = combined_bounds(shapes)
        value = [number(v) for v in (b.min_x, b.min_y, b.max_x, b.max_y)]
        guides = [(b.min_x, b.min_y), (b.max_x, b.max_y)]
        extra.update(width_mm=number(b.width), height_mm=number(b.height))
    elif kind == "line_angle":
        if not all(isinstance(g, Line) for g in shapes):
            raise ValueError("直线夹角需要两条带有起点、终点的直线。")
        t = shapes[1]
        guides = [s.start, s.end, t.start, t.end]
        value, unit = _angle(*guides), "deg"
    elif kind == "length":
        value, guides = _length(s), _guides(s)
    elif kind == "curve_length_estimate":
        value, guides, extra = _curve_length_estimate(s)
    else:
        if not isinstance(s, (Circle, Arc)):
            raise ValueError("此处要求原生圆或圆弧，不能将椭圆或多段线拟合为圆。")
        c = s.center
        span = arc_span(s) if isinstance(s, Arc) else None
        ref = span.at(span.start) if span else (c[0] + s.radius, c[1])
        if kind == "arc_sweep":
            if span is None:
                raise ValueError("独立圆没有起始方向或有向扫角；整周圆弧与圆不是同一种记录。")
            unit, value, guides = "deg", span.sweep, _guides(s)
        elif kind == "radius":
            value, guides = s.radius, [c, ref]
        else:
            opposite = span.at(span.start + 180) if span else (c[0] - s.radius, c[1])
            value, guides = 2 * s.radius, [opposite, ref]
        extra.update(center_mm=list(point(c)), radius_mm=number(s.radius))
    return {"kind": kind, "value": value if isinstance(value, list) else number(value),
            "unit": unit, "anchors": list(names), "points_mm": [list(point(p)) for p in guides], **extra}
