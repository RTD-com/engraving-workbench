"""Bounded planar design-region review; no point snapping, repairs or writes."""
from fractions import Fraction
from math import dist, fsum, ulp

from . import contour_diagnostics as diagnostics, regions
from .document import Entity, WorkbenchError
from .geometry import Arc, Circle, Line, Polyline, number
from .geometry_review import BLOCKING, review_geometry
from .segments import EPSILON, intersections, is_closed, same_support


# Bounded by raw source edges *before* analytic expansion; pair reports retain
# one witness, not every coincident point. Detailed self defects remain in S11.
MAX_RINGS = 32
MAX_EDGES = 192


def _budget(items):
    if not 1 <= len(items) <= MAX_RINGS:
        raise ValueError("区域诊断每次选择 1 至 32 个轮廓。")
    if sum(len(s.vertices) if isinstance(s, Polyline) else 2
           for s in (e.geometry for e in items)) > MAX_EDGES:
        raise WorkbenchError("TOO_COMPLEX", "区域诊断超出本次边数预算，请缩小选区。")


def _orientation(a, b, c):
    ax, ay = map(Fraction, a)
    bx, by = map(Fraction, b)
    cx, cy = map(Fraction, c)
    return (bx-ax)*(cy-ay) - (by-ay)*(cx-ax)


def _linear_contact(a, b):
    """Exact signs and closed intervals for the represented binary endpoints."""
    p, q, r, s = a.start, a.end, b.start, b.end
    if any(max(p[k], q[k]) < min(r[k], s[k]) or
           max(r[k], s[k]) < min(p[k], q[k]) for k in (0, 1)):
        return "none"
    o, t, u, v = _orientation(p, q, r), _orientation(p, q, s), _orientation(r, s, p), _orientation(r, s, q)
    if not any((o, t, u, v)):
        if {p, q} == {r, s}:
            return "duplicate_edge"
        k = 0 if p[0] != q[0] else 1
        lo = max(min(p[k], q[k]), min(r[k], s[k]))
        hi = min(max(p[k], q[k]), max(r[k], s[k]))
        return "edge_overlap" if hi > lo else "point"
    if o*t < 0 and u*v < 0:
        return "transverse"
    return "point" if o*t <= 0 and u*v <= 0 else "none"


def _radius_near(first, second):
    """Legacy EPSILON collapses some true circle gaps/thin lenses to one contact."""
    dx, dy = (Fraction(a)-Fraction(b) for a, b in zip(first.center, second.center))
    r, s = Fraction(first.radius), Fraction(second.radius)
    square = dx*dx + dy*dy
    return any(square != z*z and abs(dist(first.center, second.center)-float(z)) <= EPSILON
               for z in (r+s, abs(r-s)))


def _ambiguous_support(a, b, hits):
    if a.arc is not None and b.arc is not None:
        same = (a.arc.center, a.arc.radius) == (b.arc.center, b.arc.radius)
        if same:
            return False
        return bool(hits) and (same_support(a, b) or _radius_near(a.arc, b.arc))
    if a.arc is not None:
        a, b = b, a
    # Detect a secant/disjoint support rounded into a tangent by the kernel.
    if hits:
        ax, ay = map(Fraction, a.start)
        bx, by = map(Fraction, a.end)
        cx, cy = map(Fraction, b.arc.center)
        dx, dy = bx-ax, by-ay
        h = (cx-ax)*dy - (cy-ay)*dx
        d2 = h*h / (dx*dx + dy*dy)
        r = Fraction(b.arc.radius)
        if d2 != r*r and abs(float(d2)**0.5 - b.arc.radius) <= EPSILON:
            return True
    return False


def _ring_pair(a, b):
    # The returned direction is referenced to the original input pair.
    all_edges = a.edges + b.edges
    cut = len(a.edges)
    contacts = []
    touch_witness = overlap_witness = None
    smooth_tangent = False
    for i, j in regions._overlapping_pairs(tuple(map(regions._bounds, all_edges))):
        if (i < cut) == (j < cut):
            continue
        i, j = sorted((i, j))
        left, right = all_edges[i], all_edges[j]
        hits = intersections(left, right)
        witness = {"segments": [i+1, j-cut+1], "points_mm": [list(x) for x in hits[:2]]}
        if left.arc is None and right.arc is None:
            kind = _linear_contact(left, right)
            if (kind == "none") != (not hits):
                return "precision_unresolved", witness
            if hits and same_support(left, right) and any(_orientation(left.start, left.end, p)
                                                         for p in (right.start, right.end)):
                return "precision_unresolved", witness
            if kind == "transverse" and (same_support(left, right) or len(hits) != 1):
                return "precision_unresolved", witness
        else:
            if _ambiguous_support(left, right, hits):
                return "precision_unresolved", witness
            if hits:
                if left.arc and right.arc:
                    a1, b1 = left.arc, right.arc
                    dx, dy = (Fraction(x)-Fraction(y) for x, y in zip(a1.center, b1.center))
                    rr, ss = Fraction(a1.radius), Fraction(b1.radius)
                    if dx or dy:
                        smooth_tangent |= dx*dx + dy*dy in ((rr+ss)**2, (rr-ss)**2)
                else:
                    line, arc = (left, right.arc) if right.arc else (right, left.arc)
                    x, y = (Fraction(q)-Fraction(p) for p, q in zip(line.start, line.end))
                    h = _orientation(line.start, line.end, arc.center)
                    smooth_tangent |= h*h == Fraction(arc.radius)**2 * (x*x+y*y)
            kind = "point" if hits else "none"
            if hits and same_support(left, right) and diagnostics._overlap(left, right, hits):
                whole = (set((left.start, left.end)) == set((right.start, right.end))
                         and dist(left.at(.5), right.at(.5)) <= EPSILON)
                kind = "duplicate_edge" if whole else "edge_overlap"
        if hits:
            contacts.append((i, j))
            if kind in ("edge_overlap", "duplicate_edge"):
                if overlap_witness is None or kind == "duplicate_edge":
                    overlap_witness = kind, witness
            if touch_witness is None:
                touch_witness = witness
    if overlap_witness is not None:
        return overlap_witness
    if contacts:
        # Sampling *each analytic interval split at all intersections* is a
        # sidedness test, not a polygonal approximation. Vertex contacts alone
        # cannot distinguish a crossing from an isolated tangent.
        states = (set(), set())
        for index, piece in regions._split(all_edges, contacts):
            side = int(index >= cut)
            states[side].add((a if side else b).contains(piece.at(.5)))
        if any(len(values) > 1 for values in states):
            return "crossing", touch_witness
        return ("tangent_contact" if smooth_tangent else "point_contact"), {
            **touch_witness, "first_inside": True in states[0], "second_inside": True in states[1]}

    inside_a = b.contains(a.edges[0].at(.5))
    inside_b = a.contains(b.edges[0].at(.5))
    if inside_a and inside_b:
        return "precision_unresolved", {}
    return "inside" if inside_a else "contains" if inside_b else "separate", {}


def _one(item):
    s = item.geometry
    row = {"id": item.id, "parent_id": None, "depth": None, "role": None, "issues": []}
    def bad(code, **extra):
        row["issues"].append({"code": code, **extra})
    if not isinstance(s, (Arc, Circle, Line, Polyline)):
        bad("unsupported_native_type")
        return row, None
    geometry = review_geometry(s)
    for issue in geometry["issues"]:
        if issue["code"] in BLOCKING or issue["code"] == "repeated_vertex":
            bad(issue["code"], segments=([] if issue["first_segment"] is None else [1+issue["first_segment"]]))
    incomplete = not is_closed(s)
    if row["issues"]:
        if incomplete:
            bad("open_boundary")
        return row, None
    edges = tuple(diagnostics._pieces(s))
    if any(e.length <= EPSILON or max(map(ulp, (*e.start, *e.end))) >= EPSILON
           or (e.arc and max(map(ulp, (*e.arc.center, e.arc.radius))) >= EPSILON) for e in edges):
        bad("precision_unresolved")
        return row, None
    if incomplete:
        bad("open_boundary")
    info = diagnostics.inspect([item], 0.0)
    for issue in info["issues"][:8]:
        code = {"intersection": "self_intersection", "coincident_endpoint": "self_contact",
                "duplicate": "duplicate_edge", "overlap": "edge_overlap"}.get(issue["kind"], issue["kind"])
        bad(code, segments=issue["segments"], points_mm=issue["points_mm"])
    if info["issues"]:
        row["issue_count"] = sum(info["issue_counts"].values())
        return row, None
    if incomplete:
        return row, None
    try:
        ring = regions._ring(s)
    except ValueError:
        bad("degenerate_or_non_simple")
        return row, None
    row["area_mm2"] = abs(ring.signed_area)
    return row, ring


def inspect(items):
    _budget(items)
    rows, rings = zip(*(_one(e) for e in items))
    valid = all(r is not None for r in rings)
    ancestors = [set() for _ in rows]
    relations = []
    for i, first in enumerate(rings):
        for j in range(i+1, len(rows)):
            second = rings[j]
            if first is None or second is None:
                continue
            kind, details = _ring_pair(first, second)
            relations.append({"ids": [rows[i]["id"], rows[j]["id"]], "kind": kind, **details})
            if kind == "inside":
                ancestors[i].add(j)
            elif kind == "contains":
                ancestors[j].add(i)
            elif kind != "separate":
                valid = False
    if valid:
        # A parent must contain exactly the child's other ancestors. Reject
        # inconsistent predicates rather than picking a parent by area alone.
        for i, parents in enumerate(ancestors):
            if parents:
                direct = [p for p in parents if ancestors[p] == parents-{p}]
                if len(direct) != 1:
                    rows[i]["issues"].append({"code": "ambiguous_hierarchy"})
                    valid = False
    area = None
    components = None
    if valid:
        for i, (row, parents) in enumerate(zip(rows, ancestors)):
            row["depth"] = d = len(parents)
            row["role"] = "outer" if not d else "hole" if d % 2 else "island"
            if d:
                row["parent_id"] = rows[next(p for p in parents if ancestors[p] == parents-{p})]["id"]
        area = number(fsum((-1 if r["depth"] % 2 else 1)*r["area_mm2"] for r in rows))
        if area <= 0:
            return {"valid": False, "rings": [r | {"parent_id": None, "depth": None, "role": None} for r in rows],
                    "relations": relations, "component_count": None, "net_area_mm2": None,
                    "reason": "nonpositive_area", "predicate_epsilon_mm": EPSILON, "manufacturing_tolerance_mm": None}
        components = sum(r["depth"] % 2 == 0 for r in rows)
    return {"valid": valid, "rings": list(rows), "relations": relations,
            "component_count": components, "net_area_mm2": area,
            "predicate_epsilon_mm": EPSILON, "manufacturing_tolerance_mm": None}


def boolean_review(items, subject_ids, mode):
    _budget(items)
    ids = [e.id for e in items]
    if (type(subject_ids) is not list or not 0 < len(subject_ids) < len(ids)
            or not all(type(k) is str for k in subject_ids)
            or subject_ids != [k for k in ids if k in subject_ids]
            or mode not in ("union", "intersection", "difference")):
        raise ValueError("主体应为有序选区的非空子集，其余为工具；方式只能为并、交、差。")
    subjects = [e for e in items if e.id in subject_ids]
    tools = [e for e in items if e.id not in subject_ids]
    left, right = inspect(subjects), inspect(tools)
    report = {"operation": mode, "subject": left, "tool": right, "result": None}
    if not left["valid"] or not right["valid"]:
        return report | {"status": "invalid_operand"}, ()
    # Crossings/overlap between groups are expected for a Boolean, but the
    # same pair inside one compound operand cannot define strict nesting.
    groups = set(subject_ids)
    cross = [p for p in inspect(items)["relations"] if (p["ids"][0] in groups) != (p["ids"][1] in groups)]
    report["operand_relations"] = cross
    if any(p["kind"] == "precision_unresolved" for p in cross):
        return report | {"status": "precision_unresolved"}, ()
    try:
        result = regions.boolean_contours([e.geometry for e in subjects], [e.geometry for e in tools], mode)
    except ValueError as error:
        return report | {"status": "unresolved_result", "reason": str(error)}, ()
    if not result:
        # Don't label a numerically vanished sliver as a valid empty result.
        # Prove only simple, supported empty cases; compound/ambiguous ones
        # remain unresolved rather than exporting a fictitious zero area.
        apart = all(p["kind"] == "separate" or
                    (p["kind"] in {"point_contact", "tangent_contact"} and not p["first_inside"]
                     and not p["second_inside"]) for p in cross)
        enclosed = False
        if len(subjects) == len(tools) == 1:
            pair, = cross
            subject_first = pair["ids"][0] == subjects[0].id
            enclosed = (subjects[0].geometry == tools[0].geometry
                        or pair["kind"] == ("inside" if subject_first else "contains")
                        or (pair["kind"] in {"point_contact", "tangent_contact"} and
                            pair["first_inside" if subject_first else "second_inside"]))
        evident = (mode == "intersection" and apart) or (mode == "difference" and enclosed)
        return report | {"status": "empty_result" if evident else "unresolved_result"}, ()
    synthetic = [Entity(f"result:{n}", s) for n, s in enumerate(result, 1)]
    if len(synthetic) > MAX_RINGS:
        return report | {"status": "review_limit"}, ()
    try:
        output = inspect(synthetic)
    except WorkbenchError as error:
        if error.code != "TOO_COMPLEX":
            raise
        return report | {"status": "review_limit"}, ()
    report["result"] = output
    if output["valid"]:
        x, y = left["net_area_mm2"], right["net_area_mm2"]
        lo, hi = {"union": (max(x, y), x+y), "intersection": (0.0, min(x, y)),
                  "difference": (max(0.0, x-y), x)}[mode]
        # Numerical sanity check on the result, not a geometric acceptance tolerance.
        rounding = 16 * MAX_EDGES * max(ulp(v) for v in (x, y, output["net_area_mm2"]))
        if not lo-rounding <= output["net_area_mm2"] <= hi+rounding:
            return report | {"status": "invalid_result", "reason": "area_bounds"}, ()
    return report | {"status": "reviewable" if output["valid"] else "invalid_result"}, (
        result if output["valid"] else ())


LABELS = {
    "outer": "外边界", "hole": "孔", "island": "孔内岛", "contains": "包含", "inside": "在其内部",
    "review_limit": "结果超出本次复核预算，未建提案。",
    "separate": "互离", "tangent_contact": "相切", "point_contact": "点接触",
    "crossing": "穿越相交", "duplicate_edge": "重复边", "edge_overlap": "部分重叠边",
    "precision_unresolved": "当前数值谓词无法区分", "open_boundary": "边界未显式闭合",
    "self_contact": "自身接触", "self_intersection": "自交", "unsupported_native_type": "未支持的原生类型（未近似）",
    "degenerate_or_non_simple": "退化或非简单闭环", "repeated_vertex": "相邻重复顶点",
    "empty_result": "此运算未形成面积轮廓，保留原图。",
    "invalid_operand": "主体或工具自身不能组成无歧义区域。",
    "invalid_result": "结果边界未通过独立复核，未提交。",
    "unresolved_result": "内核未形成可解释的闭合结果。", "ambiguous_hierarchy": "包含层级不唯一",
}


def status_text(report):
    code = report["status"]
    if code != "reviewable":
        return LABELS.get(code, code)
    result = report["result"]
    return f"布尔结果：{result['component_count']} 个填充区域，{len(result['rings'])} 个边界；净面积 {result['net_area_mm2']:.9g} mm²。"


def describe(review):
    lines = ["严格区域有效。" if review["valid"] else "不能作为一个无歧义的复合区域。"]
    for row in review["rings"]:
        issue_names = [LABELS.get(x["code"], x["code"]) + ("（边 " + "/".join(map(str,x["segments"]))+"）"
                       if "segments" in x else "") for x in row["issues"]]
        lines.append(f"{row['id']}：{LABELS.get(row['role'], '角色未判定')}" +
                     (f"；深度 {row['depth']}，父环 {row['parent_id'] or '无'}" if row["depth"] is not None else "") +
                     ("；"+"、".join(issue_names) if issue_names else ""))
    for pair in review["relations"]:
        if pair["kind"] != "separate":
            lines.append(" / ".join(pair["ids"])+"："+LABELS.get(pair["kind"], pair["kind"]) +
                         ("（边 "+"/".join(map(str,pair["segments"]))+"）" if "segments" in pair else ""))
    return "\n".join(lines)
