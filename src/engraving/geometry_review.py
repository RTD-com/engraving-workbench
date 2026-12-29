"""Numeric witnesses for planar design objects; never a machining tolerance."""

from collections import Counter
from fractions import Fraction
from math import isfinite, ulp

from .geometry import Arc, BezierPath, CurveChain, Circle, DesignPoint, EditableText, Ellipse, Geometry, Line, Polyline, arc_span, bulge_span, geometry_type
from .segments import EPSILON, is_closed

# Bound a diagnostic request, not the size of a drawing or a manufacturing limit.
REVIEW_VERTEX_LIMIT = 10000
REASONS = {
    "radius_collapsed": "圆或圆弧在当前中心的一侧轴向半径无法区分。",
    "nonfinite_support": "几何的计算结果不是有限数。",
    "radius_rounded": "轴向极值与名义半径有浮点舍入差异。",
    "zero_length": "直线起终点重合。",
    "zero_sweep": "相同的原始端角表示零扫角，不是整周。",
    "multi_turn": "超过一周的原始角差不能作为单段圆弧验证。",
    "angle_rounded": "表示的扫角与原始端角之差不完全相同。",
    "sweep_collapsed": "非整周弧在当前表示下丢失了端点或扫角区别。",
    "repeated_vertex": "相邻同点的直段被几何分析跳过，原始顶点仍保留。",
    "bulge_lost": "非零凸度段不能按当前解析表示为弧。",
    "inactive_tail": "开放多段线末点的凸度未作用于任何段。",
    "review_limit": "当前对象超过有界报告上限，未检查。",
}
BLOCKING = frozenset(("radius_collapsed", "nonfinite_support", "zero_length", "zero_sweep", "multi_turn",
                      "sweep_collapsed", "bulge_lost"))


def review_geometry(shape: Geometry, *, bounded: bool = True) -> dict:
    """Inspect represented input floats, not original decimal text or physical accuracy.

    Keep only counts and the first zero-based source segment per category, not
    raw vertex arrays. Do not repair, normalize, or fabricate a traversal.
    """
    issues = Counter()
    first = {}

    def issue(code, index=None):
        issues[code] += 1
        if index is not None:
            first.setdefault(code, index)

    info = {"length_unit": "mm", "angle_unit": "deg", "axes": ["right", "up"],
            "angle_positive": "ccw", "type": geometry_type(shape), "closed": is_closed(shape),
            "direction": "source_order", "physical_tolerance_mm": None,
            "segment_predicate_epsilon_mm": EPSILON}
    if isinstance(shape, (DesignPoint, EditableText, Ellipse)):
        info["direction"] = "not_applicable"
    if isinstance(shape, Ellipse):
        info["major_axis_mm"] = list(shape.major_axis)
        info["minor_major_ratio"] = shape.ratio
        info["center_spacing_mm"] = [ulp(v) for v in shape.center]
    if isinstance(shape, (Polyline, BezierPath, CurveChain)):
        size = len(shape.vertices if isinstance(shape, Polyline) else shape.points)
    else:
        size = 1

    if bounded and size > REVIEW_VERTEX_LIMIT:
        issue("review_limit")
    elif isinstance(shape, CurveChain):
        info["seam_anchor_mm"] = list(shape.start) if shape.closed else None
        info["ends_coincident"] = shape.start == shape.steps[-1].end
        counts = Counter()
        for index, part in enumerate(shape.pieces()):
            counts["cubic" if isinstance(part, BezierPath) else "line" if isinstance(part, Line)
                   else "ccw" if part.vertices[0].bulge > 0 else "cw"] += 1
            for row in review_geometry(part, bounded=False)["issues"]:
                issue(row["code"], index)
        info["source_segment_counts"] = dict(counts)
    elif isinstance(shape, Line):
        if shape.start == shape.end:
            issue("zero_length")
    elif isinstance(shape, (Circle, Arc)):
        info["direction"] = "unspecified" if isinstance(shape, Circle) else "ccw"
        info["center_spacing_mm"] = [ulp(v) for v in shape.center]
        worst = Fraction()
        for axis in shape.center:
            low, high = axis - shape.radius, axis + shape.radius
            if not (isfinite(low) and isfinite(high)):
                issue("nonfinite_support")
                continue
            if not low < axis < high:
                issue("radius_collapsed")
            center, radius = Fraction(axis), Fraction(shape.radius)
            worst = max(worst, abs(center - Fraction(low) - radius), abs(Fraction(high) - center - radius))
        info["max_axis_radius_error_mm"] = None if issues["nonfinite_support"] else float(worst)
        if worst:
            issue("radius_rounded")
        if isinstance(shape, Arc):
            delta = Fraction(shape.end_angle) - Fraction(shape.start_angle)
            exact = delta % 360 or (360 if delta else 0)
            span = arc_span(shape)
            info["raw_angles_deg"] = [shape.start_angle, shape.end_angle]
            info["sweep_deg"] = span.sweep if isfinite(span.sweep) else None
            if not delta:
                issue("zero_sweep")
            elif abs(delta) > 360:
                issue("multi_turn")
            if not isfinite(span.sweep):
                issue("nonfinite_support")
            elif Fraction(span.sweep) != exact:
                issue("angle_rounded")
            if 0 < exact < 360 and (span.sweep in (0, 360) or
                                    span.at(span.start) == span.at(span.start + span.sweep)):
                issue("sweep_collapsed")
    elif isinstance(shape, Polyline):
        directions = Counter()
        for index, (a, b) in enumerate(shape.segments()):
            if a.xy == b.xy:
                issue("repeated_vertex", index)
            if a.bulge:
                directions["ccw" if a.bulge > 0 else "cw"] += 1
                span = bulge_span(a, b)
                if span is None:
                    issue("bulge_lost", index)
                elif not all(map(isfinite, (*span.center, span.radius, span.sweep))):
                    issue("nonfinite_support", index)
                elif span.radius == 0 or abs(span.sweep) >= 360:
                    issue("bulge_lost", index)
            else:
                directions["line"] += 1
        info["source_segment_counts"] = dict(directions)
        if not shape.closed and shape.vertices and shape.vertices[-1].bulge:
            issue("inactive_tail", len(shape.vertices) - 1)
    info["issues"] = [{"code": code, "count": count, "first_segment": first.get(code)}
                      for code, count in sorted(issues.items())]
    info["status"] = ("not_checked" if "review_limit" in issues else
                      "loss" if BLOCKING.intersection(issues) else "notice" if issues else "no_issue_detected")
    return info


def require_new_shape(shape):
    """Guard ordinary new geometry, not imports or historically legal repeated vertices."""
    report = review_geometry(shape, bounded=False)
    for row in report["issues"]:
        if row["code"] in BLOCKING:
            raise ValueError(REASONS[row["code"]])


def check_similarity(before, after):
    """A similarity is injective; two distinct stored locations cannot become one.

    This is a loss witness, not a claim of perfect coordinates after rotation.
    Keep historically repeated/closed source points and identity transforms.
    """
    if before == after:
        return
    if isinstance(before, Line):
        pairs = zip((before.start, before.end), (after.start, after.end), strict=True)
    elif isinstance(before, Polyline):
        pairs = ((a.xy, b.xy) for a, b in zip(before.vertices, after.vertices, strict=True))
    elif isinstance(before, (BezierPath, CurveChain)):
        pairs = zip(before.points, after.points, strict=True)
    else:
        pairs = ()
    origins = {}
    for source, result in pairs:
        if origins.setdefault(result, source) != source:
            raise ValueError("不同原始点在变换后重合，未提交。")
    # Existing questionable inputs stay readable. Do not introduce a new
    # unsupported span or misrepresent a partial arc as an entire ring.
    issues = review_geometry(after, bounded=False)["issues"]
    if any(row["code"] in BLOCKING for row in issues):
        previous = {row["code"]: row["count"] for row in review_geometry(before, bounded=False)["issues"]}
        for row in issues:
            if row["code"] in BLOCKING and row["count"] > previous.get(row["code"], 0):
                raise ValueError(REASONS[row["code"]])
    if isinstance(before, Arc) and is_closed(before) != is_closed(after):
        raise ValueError("变换改变了圆弧的整周状态，未提交。")


def display_review(info):
    statuses = {"loss": "存在退化或表示损失", "notice": "有说明", "not_checked": "未检查",
                "no_issue_detected": "未发现所检查的表示问题"}
    lines = [f"模型：毫米，X 向右、Y 向上，角度逆时针为正。{statuses[info['status']]}。",
             "可编辑文字：毫米逻辑字格，不是墨迹边界或切削轮廓。" if info["type"] in ("EDITABLE_TEXT", "PATH_TEXT") else
             "设计点：无轮廓、无方向。" if info["type"] == "POINT" else
             f"轮廓：{'闭合' if info['closed'] else '开放'}。"]
    if "max_axis_radius_error_mm" in info:
        error = info["max_axis_radius_error_mm"]
        lines.append("支撑圆轴极值最大半径误差：" + ("未知" if error is None else f"{error:.8g} mm") + "。")
    if "major_axis_mm" in info:
        u, v = info["major_axis_mm"]
        lines.append(f"解析椭圆：长半轴向量 ({u:.8g}, {v:.8g}) mm，短长轴比 {info['minor_major_ratio']:.8g}。")
    if "sweep_deg" in info:
        lines.append(f"原始端角 {info['raw_angles_deg']}°，表示扫角 {info['sweep_deg']}°。")
    if counts := info.get("source_segment_counts"):
        lines.append(f"按原始顺序：直段 {counts.get('line', 0)}，正凸度 {counts.get('ccw', 0)}，负凸度 {counts.get('cw', 0)}，三次段 {counts.get('cubic', 0)}。")
    for row in info["issues"]:
        where = "" if row["first_segment"] is None else f" 首处索引 {row['first_segment']}。"
        lines.append(f"{REASONS[row['code']]}（{row['count']} 处）{where}")
    lines.append("只检查数值表示；像素拾取与几何判断分开，不代表实物公差。")
    return "\n".join(lines)
