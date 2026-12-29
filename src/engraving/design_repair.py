"""Guarded, analytic drawing repairs. This module never writes the open document."""
from dataclasses import dataclass, replace
from math import dist, ulp
from time import monotonic
from uuid import uuid4
import json

from . import contours, regions
from .contour_diagnostics import require_repairable
from .document import WorkbenchError, validate_project_metadata
from .geometry import Arc, Circle, Line, Polyline, Vertex, number, point, positive_radius, validate_extents
from .geometry_review import require_new_shape
from .node_workflow import Ticket
from .segments import EPSILON, intersections, is_closed, point_on_segment, same_support, segments_of


def _keys(spec, *keys):
    if not isinstance(spec, dict) or set(spec) != {"operation", *keys}:
        raise ValueError("缺少参数或包含未支持的参数。")


def _flag(value):
    if type(value) is not bool:
        raise ValueError("请明确选择是或否。")
    return value


def _at(shape, xy):
    p = point(xy)
    hits = [(s, s.closest_parameter(p)) for s in segments_of(shape) if point_on_segment(s, p)]
    if len(hits) != 1:
        raise ValueError("拾取位置不在唯一的目标段上；请放大后点选段内，勿选交叉或重叠点。")
    s, t = hits[0]
    return s.at(t)


def _side(line, picked, joint):
    edge, = segments_of(line)
    start, end = edge.start, edge.end
    p = picked
    at, ix = edge.parameter(p), edge.parameter(joint)
    if abs(at - ix) <= 4 * max(ulp(at), ulp(ix)) or dist(p, joint) <= EPSILON:
        raise ValueError("保留侧位于交点，未裁剪；请在需要留下的一侧重新拾取。")
    return start if at < ix else end


def _two_line_corner(a, b, spec):
    if not isinstance(a, Line) or not isinstance(b, Line):
        raise ValueError("此角部方式支持两个独立直线实体；不把其他几何转成直线。")
    ea, eb = segments_of(a)[0], segments_of(b)[0]
    hits = intersections(ea, eb, extend_first=True, extend_second=True)
    if len(hits) != 1:
        raise ValueError("两条线的支撑直线没有唯一交点。")
    joint, = hits
    p, q = _at(a, spec["first_keep_mm"]), _at(b, spec["second_keep_mm"])
    pa, pb = _side(a, p, joint), _side(b, q, joint)
    radius = positive_radius(spec["radius_mm"]) if spec["operation"] == "fillet" else None
    distances = None if radius is not None else point(spec["distances_mm"])
    cap = contours._corner(pa, joint, pb, radius, distances)
    if not (point_on_segment(ea, cap.start) and point_on_segment(eb, cap.end)):
        raise ValueError("过渡端点不在原线段内，请先明确延伸再试。")
    if cap.start == pa or cap.end == pb or cap.start == cap.end:
        raise ValueError("过渡后端点在当前坐标精度下无法区分。")
    first = Line(pa, cap.start) if pa == a.start else Line(cap.start, pa)
    second = Line(pb, cap.end) if pb == b.start else Line(cap.end, pb)
    if not point_on_segment(segments_of(first)[0], p) or not point_on_segment(segments_of(second)[0], q):
        raise ValueError("选取的保留侧会被倒角移除；请点击实际留下的两段。")
    # Arc is intrinsically CCW. Keep a signed first-to-second clockwise cap.
    transition = (Polyline((Vertex(*cap.start,cap.bulge),Vertex(*cap.end)))
                  if cap.arc is not None and cap.arc.sweep < 0 else cap.as_geometry())
    return first, second, transition


@dataclass(frozen=True)
class Repair(Ticket):
    details: str
    region_report_json: str | None = None

    def report(self):
        result = super().report()
        result["repair_preview_id"] = result.pop("node_preview_id")
        result["notice"] = self.details
        if self.region_report_json is not None:
            result["region_diagnostics"] = json.loads(self.region_report_json)
        return result


def stage(doc, items, spec, epoch):
    ids = tuple(e.id for e in items)
    if type(epoch) is not int or epoch != doc.selection_epoch or ids != doc.selection:
        raise WorkbenchError("STALE_SELECTION","请使用当前有序选区并重新核对。")
    if not 1 <= len(ids) <= 32 or type(spec) is not dict or type(spec.get("operation")) is not str:
        raise ValueError("需要 1 至 32 项有序选区及明确的操作。")
    if spec["operation"] == "layout":
        from . import design_layout
        return design_layout.stage(doc, items, spec, epoch)
    if spec["operation"] == "transform":
        from . import design_transform
        return design_transform.stage(doc, items, spec, epoch)
    if any(not isinstance(e.geometry,(Arc,Circle,Line,Polyline)) for e in items):
        raise WorkbenchError("UNSUPPORTED_GEOMETRY","仅处理解析直线、圆弧、圆和线弧多段线；不近似椭圆或原生三次/多义曲线。")
    require_repairable(items)
    if sum(len(segments_of(e.geometry)) for e in items) > 400:
        raise ValueError("当前提案最多 400 段，请缩小选区。")
    for e in items:
        require_new_shape(e.geometry)
        if any(edge.length <= EPSILON for edge in segments_of(e.geometry)):
            raise ValueError("存在小于当前几何谓词分辨范围的线弧段；未丢弃或自动修复。")
    base = doc.drawing
    roles = dict(base.contour_roles)
    op = spec["operation"]
    shapes = [e.geometry for e in items]
    changes = {}
    extras = []
    details = ""
    topology = None
    def change(e, *pieces):
        changes[e.id] = tuple(replace(e, id=e.id if i == 0 else uuid4().hex, geometry=g)
                              for i,g in enumerate(pieces))
    def add(e,g):
        extras.append(replace(e,id=uuid4().hex,geometry=g))
    if op in {"trim","extend"}:
        _keys(spec,"pick_mm")
        if len(items) < 2:
            raise ValueError("先选边界（可多选），最后选目标。")
        edges, target = shapes[:-1], shapes[-1]
        pick = _at(target, spec["pick_mm"])
        parts = segments_of(target)
        relevant = parts
        if op == "extend":
            if is_closed(target):
                raise ValueError("闭合轮廓没有可延伸端点。")
            d1,d2 = dist(pick,parts[0].start), dist(pick,parts[-1].end)
            if abs(d1-d2) <= 4 * max(ulp(d1),ulp(d2)):
                raise ValueError("到两端等距，不能确定延伸端；请靠近其中一端。")
            endpoint = "start" if d1<d2 else "end"
            relevant = (parts[0] if endpoint == "start" else parts[-1],)
        for curve in edges:
            for edge in segments_of(curve):
                for part in relevant:
                    hits = intersections(part,edge) if op=="trim" else ()
                    if same_support(part,edge) and (op == "extend" or len(hits)>1):
                        raise ValueError("边界与目标共线或共圆且无法唯一界定；请另选明确的边界。")
                    if any(0 < dist(h,p) <= EPSILON for h in hits for p in (part.start,part.end)):
                        raise ValueError("交点紧邻端点，可能丢失非零短段；请明确修订边界。")
        if op == "trim":
            pieces = contours.trim_path(target,edges,pick)
            if not pieces:
                raise ValueError("不允许把全部目标段当作裁剪余量。")
            change(items[-1],*pieces)
            details = f"边界 {len(edges)} 项保持不变；删除拾取所在区间，留下 {len(pieces)} 段。"
        else:
            change(items[-1],contours.extend_path(target,edges,endpoint))
            details = f"边界保持不变，只延伸目标的{'起点' if endpoint=='start' else '终点'}到最近有效交点。"
    elif op in {"fillet","chamfer"}:
        _keys(spec,"first_keep_mm","second_keep_mm","trim_inputs",
              "radius_mm" if op=="fillet" else "distances_mm")
        if len(items)!=2: raise ValueError("请按次序选择两条不同直线。")
        a,b,cap = _two_line_corner(*shapes,spec)
        trim = _flag(spec["trim_inputs"])
        if trim:
            change(items[0],a)
            change(items[1],b)
        add(items[0],cap)
        details = ("按两侧拾取缩短原线，保留原 ID" if trim else "保持两条原线不动")+"；新增独立过渡，不自动连接或闭合。"
    elif op == "join":
        _keys(spec,"tolerance_mm","allow_bridge","allow_close")
        tolerance = number(spec["tolerance_mm"])
        if tolerance<0 or len(items)<2:
            raise ValueError("至少选择两条开轮廓并显式给非负连接距离。")
        allow_bridge,allow_close = _flag(spec["allow_bridge"]),_flag(spec["allow_close"])
        def memberships(e):
            return (e.layer,e.color,roles.get(e.id),*(tuple(r.id for r in rows if e.id in r.entity_ids)
                                                     for rows in (base.groups,base.sources)))
        if len({memberships(e) for e in items}) != 1:
            raise ValueError("来源、分组、图层、颜色或角色不同，不能安全地合并。")
        paths=[segments_of(s) for s in shapes]
        ends,links=contours.endpoint_links(paths,tolerance,reject_branches=True)
        bridges=sum(1 for a,bs in links.items() for b in bs if a<b and ends[a]!=ends[b])
        if bridges and not allow_bridge: raise ValueError("存在实际间隙；请明确同意加入连接直线。")
        out=contours.join_paths(shapes,tolerance)
        if out.closed and not allow_close: raise ValueError("结果将闭合，需要单独明确允许。")
        change(items[0],out)
        for e in items[1:]: change(e)
        details=f"合成一条{'闭合' if out.closed else '开放'}线弧链，新增 {bridges} 条跨隙直线；仅保留首项 ID。"
    elif op == "region_boolean":
        from . import region_topology
        _keys(spec, "mode", "subject_ids")
        topology, out = region_topology.boolean_review(items, spec["subject_ids"], spec["mode"])
        if not out:
            raise WorkbenchError("REGION_NOT_APPLIED", region_topology.status_text(topology))
        subject = next(e for e in items if e.id == spec["subject_ids"][0])
        for g in out:
            add(subject, g)
        # Link ephemeral output names in the read-only review to the exact new
        # entity IDs in the frozen proposal. No imported ordinals are fabricated.
        topology["result_ids"] = {f"result:{i}": e.id for i, e in enumerate(extras, 1)}
        details = region_topology.status_text(topology) + " 保留所有输入；仅在确认后新增结果轮廓。"
    elif op == "offset":
        side=spec.get("side")
        _keys(spec,"distance_mm","side","join", *(("pick_mm",) if side=="point" else ()))
        if len(items)!=1: raise ValueError("每次选一条源轮廓，单独判断偏移侧。")
        out=regions.offset_contour(shapes[0],distance_mm=positive_radius(spec["distance_mm"]),side=side,
                                   side_point_mm=point(spec["pick_mm"]) if side=="point" else None,
                                   join=spec["join"])
        if not out or any(g==shapes[0] for g in out):
            raise ValueError("偏移结果为空或距离在当前坐标精度下消失。")
        for g in out:
            edges = segments_of(shapes[0])
            if isinstance(g,Arc) and len(edges)==1 and edges[0].arc is not None and edges[0].arc.sweep<0:
                rev = segments_of(g)[0].reversed()
                g = Polyline((Vertex(*rev.start,rev.bulge),Vertex(*rev.end)))
            add(items[0],g)
        details=f"原轮廓不变，新增 {len(out)} 条独立设计线；这不是刀具补偿。"
    else:
        raise ValueError("未知的几何修整方式。")

    indexed = {r.original_id for r in base.r12_source_index.entries} if base.r12_source_index else set()
    for key,rows in changes.items():
        if len(rows)!=1 and key in indexed:
            raise ValueError("原序记录涉及实体拆分或消耗；请在独立图形副本上修整。")
        if len(rows)>1 and roles.get(key) not in (None,"ignore"):
            raise ValueError("拆分会改变已有角色的适用范围，请先明确处理角色。")
    # Unchanged boundary entities remain in place. New copies/caps are synthetic entities,
    # not new import ordinals, contour roles, or inherited manufacturing assignments.
    made=tuple(x for rows in changes.values() for x in rows)+tuple(extras)
    for row in made:
        require_new_shape(row.geometry)
        validate_extents(row.geometry)
    original = {e.id:e for e in items}
    if not made or (not extras and all(rows==(original[k],) for k,rows in changes.items())):
        raise ValueError("几何未变化，请核对尺寸和坐标精度。")
    def rebind(keys):
        return tuple(x for k in keys for x in (tuple(o.id for o in changes[k]) if k in changes else (k,)))
    def bind(rows):
        return tuple(replace(r,entity_ids=rebind(r.entity_ids)) if changes.keys() & set(r.entity_ids) else r for r in rows)
    entities=tuple(x for e in base.entities for x in changes.get(e.id,(e,)))+tuple(extras)
    new_roles = tuple((new,r) for k,r in base.contour_roles for new in rebind((k,)))
    if any(roles.get(e.id)=="ignore" for e in items):
        new_roles += tuple((e.id,"ignore") for e in extras)
    staged=replace(base,entities=entities,groups=bind(base.groups),sources=bind(base.sources),contour_roles=new_roles)
    validate_project_metadata(staged)
    return Repair(doc,base,doc.revision,epoch,ids,doc.project_path,doc.source_path,uuid4().hex,monotonic()+300,
                  staged,tuple(x.id for x in made),json.dumps(spec,ensure_ascii=False,allow_nan=False),details,
                  json.dumps(topology, allow_nan=False) if topology is not None else None)
