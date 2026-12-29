"""Ordinary 2D arrangement units, design-boundary sets and directed geometry.

No group tag is a cached fill, a material boundary or a machining instruction.
"""
from dataclasses import replace
from math import ulp
from uuid import uuid4

from .document import DrawingGroup, validate_project_metadata
from .geometry import (Arc, BezierPath, CurveChain, Line, Polyline, Vertex, arc_span,
                       validate_extents)
from .geometry_review import require_new_shape
from .segments import segments_of
from . import node_design, region_topology


def _members(groups, group_id):
    """Bounded by validated group rows; no recursion for deep imported trees."""
    links = {}
    for g in groups:
        links.setdefault(g.parent_id, []).append(g)
    root = next((g for g in groups if g.id == group_id), None)
    if root is None:
        raise ValueError("指定组已不存在。")
    pending, seen, members = [root], set(), set()
    while pending:
        g = pending.pop()
        if g.id in seen:
            raise ValueError("分组包含重复或循环引用。")
        seen.add(g.id)
        members.update(g.entity_ids)
        pending.extend(links.get(g.id, ()))
    return members


def _split_units(groups, ids):
    """Keep existing root subtrees intact. Never silently include unselected objects."""
    selected = set(ids)
    owner = {k: g.id for g in groups for k in g.entity_ids if k in selected}
    lookup = {g.id: g for g in groups}
    roots = set()
    for owner_id in set(owner.values()):
        g = lookup[owner_id]
        while g.parent_id is not None:
            g = lookup[g.parent_id]
        roots.add(g.id)
    for root in roots:
        if _members(groups, root) - selected:
            raise ValueError("当前选区仅覆盖已有组的一部分；请选全整组，或先明确取消该组。")
    return tuple(k for k in ids if k not in owner), roots


def _reverse(g):
    require_new_shape(g)
    if isinstance(g, CurveChain):
        # Reversal swaps handle sides and carries constraints to their new index.
        out = node_design._reverse(g)
    elif isinstance(g, BezierPath):
        out = BezierPath(g.points[::-1])
    elif isinstance(g, Line):
        out = Line(g.end, g.start)
    elif isinstance(g, Polyline):
        v = g.vertices
        if not g.closed and v[-1].bulge:
            raise ValueError("开放末点含未使用凸度，不能静默舍弃。")
        idx = [0, *range(len(v)-1, 0, -1)] if g.closed else range(len(v)-1, -1, -1)
        out = Polyline(tuple(Vertex(*v[i].xy, -v[i-1].bulge if g.closed or i else 0.)
                             for i in idx), g.closed)
    elif isinstance(g, Arc):
        span = arc_span(g)
        if span.sweep == 360:
            # ARC stores CCW only. Keep its stored start seam as the first vertex.
            out = Polyline((Vertex(*span.at(span.start), -1.),
                            Vertex(*span.at(span.start+180), -1.)), True)
        else:
            out = node_design._pack(g, node_design._reverse(node_design.chain(g)))
        # Bulge is the signed-arc representation (not a chord approximation).
        # A very shallow/nearly complete arc at a large origin can lose its
        # original support when an endpoint rounds. Refuse such a conversion.
        edges = segments_of(out)
        expected = -180. if span.sweep == 360 else -span.sweep
        support_resolution = 16 * max(ulp(v) for v in (*span.center, span.radius,
                                    *span.at(span.start), *span.at(span.start+span.sweep)))
        if not edges or any(
                edge.arc is None or edge.arc.sweep >= 0
                or abs(edge.arc.sweep-expected) > 16 * ulp(abs(expected))
                or abs(edge.arc.radius-span.radius) > support_resolution
                or any(abs(a-b) > support_resolution for a, b in zip(edge.arc.center, span.center))
                for edge in edges):
            raise ValueError("反向圆弧的支撑圆或扫角在当前坐标精度下无法可靠保留。")

    else:
        raise ValueError("请选择有明确存储方向的曲线；设计点、无接缝圆和椭圆不虚构起点。")
    require_new_shape(out)
    validate_extents(out)
    return out


def stage_members(base, items, spec):
    """Build, but do not install, a validated Drawing and an ordered review."""
    mode = spec.get("mode")
    if mode not in ("group", "collection", "ungroup", "reverse"):
        raise ValueError("未知编组/方向操作。")
    fields = ({"name"} if mode in ("group", "collection") else
              {"group_id"} if mode == "ungroup" else set())
    if set(spec) != {"operation", "mode"} | fields or spec["operation"] != "layout":
        raise ValueError("编组/方向参数缺失或包含不适用字段。")
    ids = tuple(e.id for e in items)
    if not 1 <= len(ids) <= 32 or len(set(ids)) != len(ids):
        raise ValueError("需要 1 至 32 个有序且不重复的设计实体。")
    report = {"ordered_ids": list(ids), "mode": mode}
    if mode in ("group", "collection"):
        name = spec["name"]
        if (type(name) is not str or not 1 <= len(name) <= 160 or not name.strip()
                or not name.isprintable() or len(ids) < 2):
            raise ValueError("至少选择两个成员，并给出有效的组/集合名称。")
        direct, roots = _split_units(base.groups, ids)
        if mode == "group" and len(direct) + len(roots) < 2:
            raise ValueError("所选实体已组成同一完整组，不嵌套创建等价组。")
        if mode == "collection":
            if len({(e.layer.casefold(), e.color) for e in items}) != 1:
                raise ValueError("边界集合需同一图层和颜色；不会覆盖或迁移源属性。")
            if len(roots) == 1 and not direct and any(g.id in roots and g.kind == mode for g in base.groups):
                raise ValueError("所选边界已组成同一集合。")
            topology = region_topology.inspect(items)
            if not topology["valid"]:
                raise ValueError("轮廓开放、相交、相触、非支持类型或精度不足；不建立边界集合。")
            report.update(topology=topology, fill_rule="even_odd", topology_scope="at_preview_only")
        group = DrawingGroup(uuid4().hex, name, direct, None, mode)
        groups = tuple(replace(g, parent_id=group.id) if g.id in roots else g for g in base.groups)
        result = replace(base, groups=groups + (group,))
        report.update(group_id=group.id, kind=mode, child_group_ids=[g.id for g in groups if g.id in roots])
    elif mode == "ungroup":
        key = spec["group_id"]
        group = next((g for g in base.groups if g.id == key), None)
        if type(key) is not str or group is None or _members(base.groups, key) != set(ids):
            raise ValueError("取消编组必须指定确切组 ID，且选全其直接和嵌套成员。")
        groups = []
        for g in base.groups:
            if g.id == key:
                continue
            if g.parent_id == key:
                g = replace(g, parent_id=group.parent_id)
            elif g.id == group.parent_id:
                # Promote direct members as well as child groups; dropping them
                # would make them disappear from the existing parent selection.
                g = replace(g, entity_ids=g.entity_ids + group.entity_ids)
            groups.append(g)
        result = replace(base, groups=tuple(groups))
        report.update(group_id=key, kind=group.kind, released_ids=list(group.entity_ids),
                      promoted_group_ids=[g.id for g in base.groups if g.parent_id == key])
    else:
        changed = {e.id: replace(e, geometry=_reverse(e.geometry)) for e in items}
        if any(e.geometry == changed[e.id].geometry for e in items):
            raise ValueError("至少一条曲线的方向没有可辨变化；整批未应用。")
        result = replace(base, entities=tuple(changed.get(e.id, e) for e in base.entities))
        report["reversed_ids"] = list(ids)
    validate_project_metadata(result)
    return result, report
