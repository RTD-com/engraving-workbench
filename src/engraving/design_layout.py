"""A bound design-layout proposal. Calculations are in drawing mm, never screen pixels."""
from dataclasses import dataclass, replace
from fractions import Fraction as Q
import json
from time import monotonic
from uuid import uuid4

from . import design_transform as transform, region_topology
from .design_repair import Repair
from .document import validate_project_metadata
from .geometry import combined_bounds, number, point, validate_extents
from .geometry_review import check_similarity, require_new_shape


def _fields(spec, *names):
    if set(spec) != {"operation", "mode", *names}:
        raise ValueError("所选排版方式的参数缺失或包含额外字段。")


def _units(drawing, items):
    """A whole outer group moves rigidly. Never silently include an unselected sibling."""
    parents = {g.id: g.parent_id for g in drawing.groups}
    roots = {}

    def root(key):
        chain = []
        while key not in roots and parents[key] is not None:
            chain.append(key)
            key = parents[key]
        result = roots.get(key, key)
        for ancestor in chain:
            roots[ancestor] = result
        roots[key] = result
        return result

    memberships = {k: root(g.id) for g in drawing.groups for k in g.entity_ids}
    selected = {e.id for e in items}
    used = {memberships[k] for k in selected if k in memberships}
    if any(g in used and k not in selected for k, g in memberships.items()):
        raise ValueError("布局不能移动部分群组；请先选完整组（含子组）或先取消群组。")
    ordered = {}
    for e in items:
        k = ("group", memberships[e.id]) if e.id in memberships else ("entity", e.id)
        ordered.setdefault(k, []).append(e)
    return tuple(tuple(rows) for rows in ordered.values())


def _bounds(items):
    b = combined_bounds(e.geometry for e in items)
    return ((Q(b.min_x), Q(b.max_x)), (Q(b.min_y), Q(b.max_y)))


def _json_box(box):
    return [float(box[0][0]), float(box[1][0]), float(box[0][1]), float(box[1][1])]


def _size(interval):
    return interval[1] - interval[0]


def _anchor(interval, feature):
    if feature == "min":
        return interval[0]
    if feature == "max":
        return interval[1]
    if feature == "center":
        return sum(interval)/2
    raise ValueError("无效的包围框基准。")


def _features(spec, gap=False):
    names = ("none", "min", "center", "max") + (("gap",) if gap else ())
    features = spec["x"], spec["y"]
    if any(s not in names for s in features) or features == ("none", "none"):
        raise ValueError("请选择至少一个有效的 X/Y 对齐或分布方式。")
    return features


def _replace_unit(rows, mapping):
    out = []
    witnesses = {}
    for e in rows:
        geometry = mapping(e.geometry)
        if type(geometry) is type(e.geometry):
            check_similarity(e.geometry, geometry)
        else:
            require_new_shape(geometry)
        validate_extents(geometry)
        for old, new in zip(transform.locations(e.geometry), transform.locations(geometry), strict=True):
            if witnesses.setdefault(new, old) != old:
                raise ValueError("同一单元内不同控制点在变换后合并，未应用。")
        out.append(replace(e, geometry=geometry))
    return tuple(out)


def _shift(rows, dx, dy):
    if dx == dy == 0:
        return rows
    delta = point((float(dx), float(dy)))
    if any(requested and not represented for requested, represented in zip((dx, dy), delta)):
        raise ValueError("非零间距小于可表示范围。")
    return _replace_unit(rows, lambda g: transform.checked_translate(g, delta))


def _with_reference(units, spec):
    ref = spec["reference_id"]
    index = next((i for i, rows in enumerate(units) if any(e.id == ref for e in rows)), None)
    if not isinstance(ref, str) or index is None or len(units) < 2:
        raise ValueError("请在有序选区中指定独立的参考对象或参考组。")
    others = [u for i, u in enumerate(units) if i != index]
    return units[index], (tuple(e for u in others for e in u),) if transform.flag(spec["as_group"]) else others


def _arrange_relative(units, spec):
    mode = spec["mode"]
    _fields(spec, "reference_id", "as_group", *(("x", "y") if mode == "align" else ("axes",)))
    reference, moving = _with_reference(units, spec)
    rb = _bounds(reference)
    groups = [reference]
    if mode == "align":
        modes = _features(spec)
    else:
        axes = spec["axes"]
        if axes not in ("x", "y", "both"):
            raise ValueError("尺寸等同方向应为 X、Y 或双轴。")
    for group in moving:
        box = _bounds(group)
        if mode == "align":
            offset = [_anchor(rb[k], f)-_anchor(box[k], f) if f != "none" else Q(0)
                      for k, f in enumerate(modes)]
            placed = _shift(group, *offset)
        else:
            factors = [1., 1.]
            for k, axis in enumerate(("x", "y")):
                if axes in (axis, "both"):
                    if min(_size(rb[k]), _size(box[k])) <= 0:
                        raise ValueError("选定方向的目标或参考尺寸为零，不能按比例匹配。")
                    factors[k] = number(float(_size(rb[k]) / _size(box[k])))
            # Explicit workspace convention, not an undocumented 5.21 default.
            pivot = [float(_anchor(ax, "center")) for ax in box]
            mapper, = transform._placements(dict(operation="transform", mode="scale", keep_original=False,
                                                  base_mm=pivot, factors=factors), group)
            placed = _replace_unit(group, mapper)
            actual = _bounds(placed)
            for k, axis in enumerate(("x", "y")):
                if axes in (axis, "both") and _size(box[k]) != _size(rb[k]) and _size(actual[k]) == _size(box[k]):
                    raise ValueError("等同目标尺寸在当前坐标精度下消失。")
        groups.append(placed)
    return groups, {"reference_ids": [e.id for e in reference], "as_group": spec["as_group"]}


def _distributed(units, spec):
    _fields(spec, "x", "y")
    if len(units) < 3:
        raise ValueError("均分至少需要三个独立布局单元；组始终整体移动。")
    boxes = [_bounds(g) for g in units]
    shifts = [[Q(0), Q(0)] for _ in units]
    trace = {}
    for k, feature in enumerate(_features(spec, gap=True)):
        if feature == "none":
            continue
        intervals = [box[k] for box in boxes]
        ranked = sorted(range(len(units)), key=lambda i: _anchor(intervals[i], "min" if feature == "gap" else feature))
        a, z = intervals[ranked[0]], intervals[ranked[-1]]
        if feature == "gap":
            step = (z[0] - a[1] - sum(_size(intervals[i]) for i in ranked[1:-1]))/(len(units)-1)
            if step < 0:
                raise ValueError("两个锚定端点之间空间不足，不能均分非负净间隙。")
            pos = a[1]
            for i in ranked[1:-1]:
                pos += step
                shifts[i][k] = pos - intervals[i][0]
                pos += _size(intervals[i])
        else:
            start = _anchor(a, feature)
            step = (_anchor(z, feature)-start)/(len(units)-1)
            for order, i in enumerate(ranked[1:-1], 1):
                shifts[i][k] = start + order*step - _anchor(intervals[i], feature)
        trace["xy"[k]] = {"feature": feature, "spacing_mm": float(step),
                           "order": [[e.id for e in units[i]] for i in ranked]}
    return [_shift(u, *delta) for u, delta in zip(units, shifts)], {"distribution": trace}


def _nested(units, spec):
    """No rotation, hole filling or optimality claim. Check *actual* final envelopes as well."""
    _fields(spec, "corner1_mm", "corner2_mm", "gap_mm", "margin_mm", "row_axis")
    p, q = point(spec["corner1_mm"]), point(spec["corner2_mm"])
    gap, margin = (Q(number(spec[k])) for k in ("gap_mm", "margin_mm"))
    sheet = tuple(tuple(sorted((Q(a), Q(b)))) for a, b in zip(p, q))
    if spec["row_axis"] not in ("x", "y") or min(gap, margin) < 0:
        raise ValueError("明确给出非负净间隙、边距和先排的轴向。")
    a = 0 if spec["row_axis"] == "x" else 1
    b = 1-a
    usable = tuple((lo+margin, hi-margin) for lo, hi in sheet)
    if any(_size(interval) <= 0 for interval in usable):
        raise ValueError("扣除双边边距后没有矩形排版空间。")
    u0, u1 = usable[a]
    v0, v1 = usable[b]
    u, v, breadth = u0, v0, Q(0)
    placed, topology, actual = [], [], []
    for group in units:
        topo = region_topology.inspect(group)
        if not topo["valid"] or topo["component_count"] != 1:
            raise ValueError("每件须为可判定的单一闭合外轮廓，可含本组孔；开放、自交、复合多外环及未知轮廓不排。")
        box = _bounds(group)
        w, h = _size(box[a]), _size(box[b])
        if min(w, h) <= 0 or w > u1-u0:
            raise ValueError("样件包围框退化或超过可用板宽。")
        if u+w > u1:
            u, v, breadth = u0, v+breadth+gap, Q(0)
        if v+h > v1:
            raise ValueError("依照当前顺序、边距和间距不能在一个矩形内排完；没有部分提交。")
        xy = [Q(0), Q(0)]
        xy[a], xy[b] = u-box[a][0], v-box[b][0]
        new = _shift(group, *xy)
        readback = _bounds(new)
        if any(not lo <= x <= y <= hi for (lo, hi), (x, y) in zip(usable, readback)):
            raise ValueError("实际坐标舍入后突破边距。")
        for other in actual:
            if not any(axis[0]-old[1] >= gap or old[0]-axis[1] >= gap
                       for axis, old in zip(readback, other)):
                raise ValueError("实际排版包围框相交或间隙不足。")
        again = region_topology.inspect(new)
        def tree(result):
            return [(r["id"], r["role"], r["parent_id"]) for r in result["rings"]]
        if not again["valid"] or tree(again) != tree(topo):
            raise ValueError("实际平移后的孔岛层级未能独立复核。")
        actual.append(readback)
        placed.append(new)
        topology.append([{"id": k, "role": r, "parent_id": parent} for k, r, parent in tree(again)])
        u += w+gap
        breadth = max(breadth, h)
    return placed, {"algorithm": "ordered_axis_aligned_shelves", "sheet_mm": _json_box(sheet),
                    "usable_mm": _json_box(usable), "gap_mm": float(gap), "margin_mm": float(margin),
                    "boundary_check": "inside", "clearance_check": "separated_selected_piece_envelopes",
                    "topology": topology, "rotated": False, "optimality_proven": False,
                    "unselected_as_obstacles": False, "holes_filled": False}


@dataclass(frozen=True)
class LayoutRepair(Repair):
    layout_json: str = "{}"

    def report(self):
        report = super().report()
        report["layout_diagnostics"] = json.loads(self.layout_json)
        return report


def stage(doc, items, spec, epoch):
    mode = spec.get("mode")
    if sum(transform.cost(e.geometry) for e in items) > transform.MAX_CONTROLS:
        raise ValueError("超出单次排版控制点预算。")
    base = doc.drawing
    if mode in ("group", "collection", "ungroup", "reverse"):
        from .layout_membership import stage_members
        staged, report = stage_members(base, items, spec)
    else:
        units = _units(base, items)
        if mode in ("align", "match_size"):
            arranged, report = _arrange_relative(units, spec)
        elif mode == "distribute":
            arranged, report = _distributed(units, spec)
        elif mode == "nest":
            arranged, report = _nested(units, spec)
        else:
            raise ValueError("不支持此二维排版操作。")
        changes = {e.id: e for rows in arranged for e in rows}
        staged = replace(base, entities=tuple(changes.get(e.id, e) for e in base.entities))
        after = [_bounds(tuple(changes[e.id] for e in unit)) for unit in units]
        hits = []
        for i, box in enumerate(after):
            for j in range(i):
                if all(min(x[1], y[1]) > max(x[0], y[0]) for x, y in zip(box, after[j])):
                    hits.append([j, i])
        report.update(units=[{"ids": [e.id for e in u], "before_bounds_mm": _json_box(_bounds(u)),
                              "after_bounds_mm": _json_box(box)} for u, box in zip(units, after)],
                      bbox_overlaps=hits, bounds_order="xmin,ymin,xmax,ymax")
    if staged == base:
        raise ValueError("未发生排版或元数据变化；未占用撤销记录。")
    validate_project_metadata(staged)
    ids = tuple(e.id for e in items)
    report.update(mode=mode, ordered_ids=list(ids), manufacturing_verified=False)
    note = {"nest": "按选取顺序排入矩形，真实外包框已复核；不利用孔洞，不声称最优或可加工。",
            "align": "参考单元不动，按实际包围框对齐。",
            "match_size": "参考单元不动，围绕目标框中心做尺寸等同。",
            "distribute": "各轴按原位置独立排序，首尾固定、同值按选取顺序。",
            "group": "建立群组，保留成员和已有组层次。",
            "collection": "建立闭合设计边界集合；不自动设置加工角色或填充。",
            "ungroup": "仅解除所选组或集合的联系，保留成员。",
            "reverse": "调整曲线走向，保留原件 ID。"}[mode]
    if "bbox_overlaps" in report:
        note += f" 选区内不同单元的外包框有 {len(report['bbox_overlaps'])} 对内部重叠，不等同于轮廓相交。"
    if mode == "nest":
        note += f" 边距 {report['margin_mm']:g} mm、净距 {report['gap_mm']:g} mm；未选对象不作障碍。"
    return LayoutRepair(doc, base, doc.revision, epoch, ids, doc.project_path, doc.source_path,
                        uuid4().hex, monotonic()+300, staged, ids, json.dumps(spec, allow_nan=False),
                        note, layout_json=json.dumps(report, ensure_ascii=False, allow_nan=False))
