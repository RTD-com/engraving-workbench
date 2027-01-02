"""A406: recompute one explicit two-dimensional cutter-centre route from its design."""
from fractions import Fraction
from itertools import product
from math import dist, ulp

from . import cam, fixture_setup as fixture
from .declared_drill import fixture_fields
from .document import WorkbenchError
from .machining_setup import _in_work
from .geometry import Arc, Circle, Line, Polyline, bounds_of, geometry_from_dict, point, translate
from .process_catalog import snapshot
from .regions import _offset_chain, _simple
from .segments import EPSILON, is_closed, polyline_from_segments

MODE = "declared_contour"
BASIC = ("tool_diameter_mm", "work_origin_mm", "stock_bounds_mm", "depth_mm", "max_stepdown_mm", "safety_z_mm")


def fail(code, note):
    raise WorkbenchError("CONTOUR_JOB_"+code, note)


def parameters(raw):
    intent = raw.get("intent")
    fields = {"mode", "intent", "tool_id", "compensation", "direction", *BASIC}
    if intent not in ("trace", "profile", "through_cut"):
        fail("INTENT", "请明确选开放刻线、闭合浅轮廓或闭合到料底。")
    if intent != "trace":
        fields.add("start_near_mm")
    if set(raw) != fields:
        fail("FIELDS", "须完整填写当前工序的参数，不忽略无关字段。")
    ref, side, direction = raw["tool_id"], raw["compensation"], raw["direction"]
    if type(ref) is not str or not 1 <= len(ref) <= 80:
        fail("TOOL", "请指定工程刀具的确切版本。")
    if intent == "trace":
        if side not in ("none","left","right") or direction not in ("from_start","from_end"):
            fail("SIDE", "开放刻线须指定从原始哪一端起步；线上或按实际走向左/右补偿。")
    elif side not in ("none","inside","outside") or direction not in ("clockwise","counterclockwise"):
        fail("SIDE", "闭合轮廓须显式指定顺逆及无/内/外补偿。")
    spec = cam.parameters({"mode":"on_line", **{k:raw[k] for k in BASIC}})
    spec.update(mode=MODE, intent=intent, tool_id=ref, compensation=side, direction=direction)
    if intent != "trace":
        try:
            spec["start_near_mm"] = list(point(raw["start_near_mm"]))
        except (ValueError, OverflowError) as exc:
            raise WorkbenchError("CONTOUR_JOB_START", "闭合起点参考须为工件毫米 XY。") from exc
    return spec


def tool_diameter(drawing, ref):
    rows = [r for r in drawing.process_catalog if r.kind == "tool"]
    item = next((r for r in rows if r.identity == ref), None)
    if item is None or any(r.key == item.key and r.archived for r in rows):
        fail("TOOL", "刀具版本不存在或已被归档。")
    tool = snapshot(item)["setup_tool"]
    if not tool or tool["kind"] != "flat_end":
        fail("TOOL", "需要有明确直径的版本化平底刀；不猜测其他刀形的有效直径。")
    return tool["diameter_mm"]


def frame(drawing):
    if drawing is None:
        fail("FIXTURE", "请先在工程中声明装夹。")
    try:
        return fixture_fields(drawing)
    except WorkbenchError as exc:
        raise WorkbenchError("CONTOUR_JOB_FIXTURE", "须完整声明装夹、水平料顶、毛坯和行程。"
                             "仅接受模型及毛坯沿工件同向轴平移，设备翻面须确认。") from exc


def _open(key, geometry, spec):
    edges = cam._require_edges(key, geometry)
    if is_closed(geometry) or edges[0].start == edges[-1].end:
        fail("OPEN", "沿线入口只接受真实开放刻线；不把闭环按开放线算。")
    if spec["direction"] == "from_end":
        edges = tuple(e.reversed() for e in reversed(edges))
    side = spec["compensation"]
    if side != "none":
        if not _simple(edges, closed=False):
            fail("OFFSET", "相交开放线不作侧偏移，不能自动挑选分支。")
        radius = spec["tool_diameter_mm"]/2
        # Segment.as_geometry would change a single clockwise arc into counterclockwise.
        # Retain oriented segments throughout offset and write signed bulges.
        edges = _offset_chain(edges, closed=False, amount=radius if side=="left" else -radius, join="round")
        if not edges or not _simple(edges, closed=False):
            fail("OFFSET", "开放线补偿退化或自交。")
    if side == "none" and spec["direction"] == "from_start":
        return geometry
    result = polyline_from_segments(edges, closed=False)
    roundtrip = cam._require_edges(key, result)
    if len(roundtrip) != len(edges):
        fail("PRECISION", "当前坐标精度不足以保留原段。")
    for a,b in zip(edges, roundtrip):
        if (dist(a.start,b.start)>EPSILON or dist(a.end,b.end)>EPSILON or bool(a.arc)!=bool(b.arc)
            or a.arc and (a.arc.sweep*b.arc.sweep<=0 or abs(a.arc.sweep-b.arc.sweep)>1e-7
                         or abs(a.arc.radius-b.arc.radius)>EPSILON or dist(a.arc.center,b.arc.center)>EPSILON)):
            fail("PRECISION", "当前坐标精度不足以保留真实端点、圆心、半径与方向。")
    return result


def _envelope(shape, spec, f):
    """Nominal conservative box, not a machine collision simulator.

    Includes the analytic arc extrema and the whole interval between cutting and lift
    planes. One source per operation: cross-layer reposition lies inside that box.
    """
    return _envelope_bounds(bounds_of(shape), spec, f)


def _envelope_bounds(b, spec, f):
    """Check an entire work-coordinate cutter-centre box, including raised travel."""
    r = Fraction(spec["tool_diameter_mm"])/2
    x = (Fraction(b.min_x)-r, Fraction(b.max_x)+r)
    y = (Fraction(b.min_y)-r, Fraction(b.max_y)+r)
    z = (-Fraction(spec["depth_mm"]), Fraction(spec["safety_z_mm"]))
    for kind, pose, inv in (("stock",f["stock_to_work"],True),("device",f["work_to_device"],False)):
        corners = [fixture._move(p,pose,inverse=inv) for p in product(x,y,z)]
        lo = [min(axis) for axis in zip(*corners)]
        hi = [max(axis) for axis in zip(*corners)]
        limit = list(map(Fraction, f[kind+"_bounds"]))
        if any(lo[i]<limit[i] or hi[i]>limit[i+3] for i in (0,1)) or lo[2]<limit[2]:
            fail("ENVELOPE","含平底刀半径的名义包络超出毛坯或设备声明。")
        if kind == "device" and hi[2]>limit[5]:
            fail("ENVELOPE","抬刀平面超出设备声明。")
        if kind == "stock":
            for box in f["clamps_stock"]:
                if all(lo[i]<=box[i+3] and hi[i]>=box[i] for i in range(3)):
                    fail("CLAMP","刀具包围盒可能接触夹具，不能证明间隙；未采用弦或稀疏点代替真弧检查。")


def solve(drawing, entities, spec):
    if len(entities)!=1:
        fail("SELECTION","每道工序明确选择一个设计源，多源请分工序。")
    e = entities[0]
    if not isinstance(e.geometry,(Line,Arc,Circle,Polyline)):
        fail("SOURCE","仅支持原生直线、圆、圆弧或有向线弧多段线。")
    f, origin, box = frame(drawing)
    if spec["work_origin_mm"] != origin or spec["stock_bounds_mm"] != box:
        fail("DATUM","工件原点或范围与当前装夹声明不一致。")
    if any(l.name.casefold()==e.layer.casefold() and not l.visible for l in drawing.layers):
        fail("HIDDEN","所选源所在层已隐藏。")
    if tool_diameter(drawing,spec["tool_id"]) != spec["tool_diameter_mm"]:
        fail("TOOL","刀具版本与工序标称直径不一致。")
    thickness = Fraction(f["stock_bounds"][5])-Fraction(f["stock_bounds"][2])
    depth = Fraction(spec["depth_mm"])
    if (depth != thickness if spec["intent"]=="through_cut" else depth>=thickness):
        fail("DEPTH","到料底须恰等于已声明料厚；浅轮廓和开放刻线须严格小于料厚。")
    if isinstance(e.geometry,Polyline) and len(e.geometry.vertices)>cam.MAX_SEGMENTS+1:
        fail("LIMIT","单源线弧段数超出预算。")
    # Validate the translation of each endpoint/centre, not just the typed XY origin.
    for edge in cam._require_edges(e.id, e.geometry):
        for xy in (edge.start, edge.end, *((edge.arc.center,) if edge.arc else ())):
            work = _in_work(tuple(map(Fraction,xy)), origin)
            if any(ulp(v)>EPSILON/8 for v in work):
                fail("PRECISION","工件坐标间隔不足以复核毫米补偿和圆弧；请核对真实工件基准。")
    common = {k:spec[k] for k in BASIC}
    if spec["intent"] == "trace":
        cam.inspect(entities, "on_line")
        geom = translate(e.geometry,tuple(-v for v in origin))
        shape = _open(e.id, geom, spec)
        coords = [({"entity_id":e.id,"closed":False,"nesting_depth":None,"role":"centerline"},
                   shape,spec["compensation"],bounds_of(shape))]
        out = cam._finish_preview(coords, dict(common,mode="on_line",compensation="none"),
                                  "declared_planar_nominal_box")
    else:
        legacy = dict(common,mode="closed_profile",compensation=spec["compensation"],
                      direction=spec["direction"],start_near_mm=spec["start_near_mm"])
        out = cam.preview(entities,legacy)
        wire = out["levels"][0]["paths"][0]["centerline"]
        shape = geometry_from_dict(wire["type"],wire)
    _envelope(shape,spec,f)
    edges = cam._require_edges(e.id,shape)
    out["verification"] = "declared_planar_nominal_box"
    out["parameters"] = spec
    out["contour_job_review"] = dict(entity_id=e.id, intent=spec["intent"], direction=spec["direction"],
            compensation=spec["compensation"], tool_id=spec["tool_id"], material_ref=f["material_ref"],
            start_work_mm=list(edges[0].start), end_work_mm=list(edges[0].start if is_closed(shape) else edges[-1].end),
            segment_count=len(edges), arc_count=sum(s.arc is not None for s in edges),
            levels_work_z_mm=[l["z_mm"] for l in out["levels"]], centerline_work=cam.serialized_shape(shape),
            verification="conservative_whole_route_box", feed_mm_min=None, spindle_rpm=None,
            machine_output_allowed=False, machining_approved=False)
    return out
