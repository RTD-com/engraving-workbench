"""Independent planar design curves, with explicit segment/control/seam semantics."""
from fractions import Fraction
from math import dist, hypot

from .constructions import construct_segment
from .geometry import MAX_CURVE_STEPS, Polyline, Vertex, geometry_dict, make_curve_chain, number, point


def _offset(anchor, delta, divisor):
    # Calculate from represented coordinates. A swallowed nonzero component would
    # silently rotate a prescribed tangent; reject instead of fabricating a handle.
    result = point(tuple(float(Fraction(x) + d / divisor) for x, d in zip(anchor, delta)))
    if any(d and x == y for d, x, y in zip(delta, anchor, result)):
        raise ValueError("当前毫米坐标不能保留样条的非零控制柄分量。")
    return result


def _direction(vector, scale):
    x, y = point(vector)
    norm = number(hypot(x, y))
    if not norm:
        raise ValueError("端点切矢必须明确非零方向。")
    return tuple(Fraction(v) * Fraction(scale) / Fraction(norm) for v in (x, y))


def _fit(points, closed, tangents):
    if not isinstance(points, (list, tuple)) or not (3 if closed else 2) <= len(points) <= MAX_CURVE_STEPS + (not closed):
        raise ValueError("开放/闭合样条最少需 2/3 个通过点，且不得超过本入口段数限制。")
    p = tuple(map(point, points))
    if any(a == b for a, b in zip(p, p[1:])) or (closed and (p[0] == p[-1] or len(set(p)) < 3)):
        raise ValueError("相邻通过点须不同；周期样条的首节点不要重复输入。")
    if tangents is not None and (closed or not isinstance(tangents, (tuple, list)) or len(tangents) != 2):
        raise ValueError("只在开放样条中成对指定起止方向。")

    def delta(i):
        if not closed and i in (0, len(p)-1):
            a, b = p[:2] if i == 0 else p[-2:]
            if tangents is not None:
                return _direction(tangents[0 if i == 0 else 1], number(dist(a, b)))
            factor = 1
        else:
            a, b = p[i-1], p[(i+1) % len(p)]
            factor = 2
        return tuple((Fraction(y)-Fraction(x))/factor for x, y in zip(a, b))

    directions = tuple(delta(i) for i in range(len(p)))
    if any(not any(d) for d in directions):
        raise ValueError("往返的通过点没有可确定的平滑方向；请改用显式控制柄。")
    rows = []
    for i in range(len(p) if closed else len(p)-1):
        j = (i+1) % len(p)
        rows.append({"kind": "cubic", "end": p[j], "out_control": _offset(p[i], directions[i], 3),
                     "in_control": _offset(p[j], directions[j], -3)})
    return make_curve_chain(p[0], rows, closed)


def construct(spec):
    if type(spec) is not dict:
        raise ValueError("原生曲线需要明确的构造参数。")
    if spec.get("mode") == "fit":
        if (spec.keys() not in ({"mode", "points_mm", "closed"}, {"mode", "points_mm", "closed", "directions"})
                or type(spec["closed"]) is not bool or ("directions" in spec and spec["directions"] is None)):
            raise ValueError("通过点样条须明确 points_mm、closed；开放时可提供一对 directions。")
        return _fit(spec["points_mm"], spec["closed"], spec.get("directions"))
    if spec.get("mode") != "segments" or spec.keys() != {"mode", "start_mm", "steps", "closure"}:
        raise ValueError("逐段构造须明确起点、有序段及接缝方式。")
    start = point(spec["start_mm"])
    steps, closure = spec["steps"], spec["closure"]
    if type(steps) not in (tuple, list) or not 1 <= len(steps) <= MAX_CURVE_STEPS:
        raise ValueError("有序段数超出限制或为空。")
    if closure not in ("open", "joined", "line"):
        raise ValueError("闭合方式只能是 open、joined 或 line。")
    # Never repair, snap, fit or reorder explicit controls. Closing by a line
    # is offered separately; joined accepts only the exact seam the author supplied.
    canonical = []
    cursor = start
    for row in steps:
        if not isinstance(row, dict):
            raise ValueError("每段需要独立的参数。")
        mode = row.get("kind")
        if mode == "fit":
            if row.keys() not in ({"kind", "through"}, {"kind", "through", "directions"}):
                raise ValueError("混合线中的样条只接受后续通过点与可选的一对端点方向。")
            through = row["through"]
            if (not isinstance(through, (list, tuple)) or not 1 <= len(through) <= MAX_CURVE_STEPS-len(canonical)
                    or ("directions" in row and row["directions"] is None)):
                raise ValueError("后续通过点为空、参数不完整或曲线总跨度超限。")
            fit = _fit((cursor, *through), False, row.get("directions"))
            canonical.extend(geometry_dict(fit)["steps"])
            cursor = fit.steps[-1].end
            continue
        if len(canonical) >= MAX_CURVE_STEPS:
            raise ValueError("曲线总跨度超限。")
        if mode in ("three_point", "chord_sweep"):
            field = "through" if mode == "three_point" else "sweep_deg"
            if row.keys() != {"kind", "end", field}:
                raise ValueError("有向圆弧需要端点和通过点或明确的扫角。")
            spec = {"mode": mode, "end_mm": row["end"],
                    ("through_mm" if mode == "three_point" else field): row[field]}
            edge = construct_segment(cursor, spec)
            row = {"kind": "arc", "bulge": edge.bulge, "end": edge.end}
        canonical.append(row)
        cursor = point(row.get("end"))
    if closure == "line" and cursor != start:
        canonical.append({"kind": "line", "end": start})
    chain = make_curve_chain(start, canonical, closure != "open")
    if any(step.handles for step in chain.steps):
        return chain
    # Entirely linear/circular chains keep the existing editable bulged primitive.
    vertices = tuple(Vertex(*a, s.bulge) for a, s in zip(
        (start, *(q.end for q in chain.steps[:-1])), chain.steps, strict=True))
    if chain.closed and len(vertices) == 2 and not any(v.bulge for v in vertices):
        raise ValueError("来回重合的两条直段不能作为闭合曲线。")
    return Polyline(vertices if chain.closed else (*vertices, Vertex(*chain.steps[-1].end)), chain.closed)
