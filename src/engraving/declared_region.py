"""A407 offline area jobs: declared topology, versioned cutter and shared fixture."""
from fractions import Fraction as F
from math import ceil, cos, pi, sin, sqrt, ulp

from . import cam, pocket, pocket_cutout_islands
from .declared_contour import BASIC, _envelope_bounds, frame, tool_diameter
from .document import WorkbenchError
from .geometry import Circle, Polyline, Vertex, bounds_of, geometry_from_dict, number
from .machining_setup import _in_work
from .segments import EPSILON

MODE = "declared_region"
STRATEGIES = ("raster", "rings", "spiral", "edge")
MAX_ISLANDS = pocket.MAX_ISLANDS


def fail(code, text):
    raise WorkbenchError("REGION_JOB_" + code, text)


def ref(value):
    return type(value) is str and 0 < len(value) <= 128 and value.isprintable()


def declared_ids(s):
    return [s["boundary_id"], *s["island_ids"], *s["window_ids"]]


def parameters(raw):
    strategy = raw.get("strategy")
    fields = {"mode", "strategy", "tool_id", "boundary_id", "island_ids", "window_ids", *BASIC}
    if strategy not in STRATEGIES:
        fail("STRATEGY", "须明确指定行切、环切、平面螺旋或修边。")
    if strategy == "edge":
        fields.update(("edge_allowance_mm", "edge_passes"))
    else:
        fields.add("stepover_mm")
    if strategy in ("rings", "spiral"):
        fields.add("radial_order")
    if strategy == "spiral":
        fields.add("chord_tolerance_mm")
    if set(raw) != fields:
        fail("FIELDS", "工序参数须完整匹配所选策略，不接受无效或隐式参数。")
    if not ref(raw["boundary_id"]) or not ref(raw["tool_id"]):
        fail("REFERENCE", "须指定外框及刀具版本。")
    for k in ("island_ids", "window_ids"):
        ids = raw[k]
        if type(ids) is not list or len(ids) > MAX_ISLANDS or not all(ref(x) for x in ids):
            fail("REFERENCE", "保留岛和回开区均须为显式、有限的 ID 列表。")
    ids = declared_ids(raw)
    if len(set(ids)) != len(ids):
        fail("REFERENCE", "外框、岛和回开区不能重复。")
    s = cam.parameters(dict(mode="on_line", **{k:raw[k] for k in BASIC}))
    s.pop("compensation")
    s.update(mode=MODE, strategy=strategy, tool_id=raw["tool_id"], boundary_id=raw["boundary_id"],
             island_ids=sorted(raw["island_ids"]), window_ids=sorted(raw["window_ids"]))
    diameter = s["tool_diameter_mm"]
    if strategy != "edge":
        pitch = number(raw["stepover_mm"])
        if not EPSILON < pitch <= diameter:
            fail("PITCH", "径向或扫描步距须为正且不超过刀径。")
        s["stepover_mm"] = pitch
    else:
        total, passes = number(raw["edge_allowance_mm"]), raw["edge_passes"]
        if (type(passes) is not int or not 1 <= passes <= 32 or not 0 <= total <= 1e6
                or (passes == 1 and total != 0) or (passes > 1 and total/(passes-1) <= EPSILON)):
            fail("EDGE", "单次清边填 0；多次清边须明确首末刀心径向间距和 2–32 次有效走刀。")
        s.update(edge_allowance_mm=total, edge_passes=passes)
    if strategy in ("rings", "spiral"):
        if raw["radial_order"] not in ("inward", "outward"):
            fail("ORDER", "须明确由外向内或由内向外。")
        s["radial_order"] = raw["radial_order"]
    if strategy == "spiral":
        tol = number(raw["chord_tolerance_mm"])
        if not EPSILON < tol < s["stepover_mm"]/4:
            fail("TOLERANCE", "请显式声明正的弦差限值，并小于步距的四分之一。")
        s["chord_tolerance_mm"] = tol
    return s


def _topology(entities, s, drawing):
    ids = declared_ids(s)
    by_id = {e.id:e for e in entities}
    if len(entities) != len(ids) or set(by_id) != set(ids):
        fail("SELECTION", "实际选区必须与外框、保留岛及回开区逐个吻合。")
    hidden = {layer.name.casefold() for layer in drawing.layers if not layer.visible}
    roles = dict(drawing.contour_roles)
    for e in entities:
        if e.layer.casefold() in hidden:
            fail("HIDDEN", f"源 {e.id} 所在图层不可见。")
        if (roles.get(e.id) in ("ignore","on_line") or
                roles.get(e.id) == "outline" and e.id != s["boundary_id"]):
            fail("ROLE", f"源 {e.id} 在工程中的角色与区域声明冲突。")
        if not isinstance(e.geometry, (Circle, Polyline)) or (isinstance(e.geometry, Polyline)
                and (not e.geometry.closed or len(e.geometry.vertices)>128)):
            fail("SHAPE", f"{e.id} 需要支持范围内的闭合设计曲线。")
    root = by_id[s["boundary_id"]]
    islands = [by_id[k] for k in s["island_ids"]]
    windows = [by_id[k] for k in s["window_ids"]]
    if any(not isinstance(e.geometry,Circle) for e in islands+windows):
        fail("SHAPE", "本入口的保留岛与回开区仅支持真圆。")
    # Explicit IDs are intent; establish the real geometric depth independently.
    rows = cam.inspect(entities, "closed_profile")["contours"]
    depths = {r["entity_id"]:r["nesting_depth"] for r in rows}
    if depths[root.id] or any(depths[e.id]!=1 for e in islands) or any(depths[e.id]!=2 for e in windows):
        fail("NESTING", "实际包含层次与外框／保留岛／回开区声明不符。")
    parents = {}
    for w in windows:
        wc = w.geometry
        def contains(i):
            c = i.geometry
            dx, dy = (F(a)-F(b) for a,b in zip(wc.center,c.center))
            delta = F(c.radius)-F(wc.radius)
            return delta>0 and dx*dx+dy*dy < delta*delta
        matches = [i.id for i in islands if contains(i)]
        if len(matches)!=1:
            fail("NESTING", f"回开区 {w.id} 必须在一个明确且严格包含它的保留岛内。")
        parents[w.id] = matches[0]
    return root,islands,windows,parents


def _raster(root, islands, s):
    """Reuse the S18 solvers; remove their single-layer motion before global sequencing."""
    shape = root.geometry
    if isinstance(shape,Circle):
        if not islands:
            mode = "round_pocket"
        elif len(islands)==1:
            mode = "annular_pocket" if islands[0].geometry.center==shape.center else "eccentric_pocket"
        else:
            fail("SHAPE", f"{root.id} 圆外框当前最多支持一个圆岛。")
    elif any(v.bulge for v in shape.vertices):
        fail("SHAPE", f"{root.id} 不支持曲边多边形外框。")
    elif len(shape.vertices)==4 and all(a.x==b.x or a.y==b.y for a,b in shape.segments()):
        mode = "pocket_raster"
    elif len(shape.vertices) in (6,8) and all(a.x==b.x or a.y==b.y for a,b in shape.segments()):
        mode = pocket_cutout_islands.MODE if islands else ("corner_pocket" if len(shape.vertices)==6 else "notched_pocket")
    elif not islands:
        mode = "convex_pocket"
    else:
        fail("SHAPE", f"{root.id} 有岛的该类外框尚无已实现的行切求解器。")
    args = {k:s[k] for k in BASIC}
    args.update(mode=mode, stepover_mm=s["stepover_mm"], max_stepdown_mm=s["depth_mm"])
    try:
        paths = cam.preview([root,*islands],args)["levels"][0]["paths"]
    except WorkbenchError as exc:
        raise WorkbenchError(exc.code, f"区域 {root.id}、保留岛 {[e.id for e in islands]}：{exc}") from exc
    for row in paths:
        wire = row["centerline"]
        yield geometry_from_dict(wire["type"],wire), f"scan_{row['scan_row']}"


def _spiral(center, low, high, protected, allowed, s):
    """Approximate a planar Archimedean spiral. Prove containment of each actual chord."""
    tol = s["chord_tolerance_mm"]
    # Leave room for chordal deviation at an island and roundoff at the outer edge.
    inner = low+tol if protected else 0.0
    outer = high - max(8*ulp(high), EPSILON)
    if outer-inner <= EPSILON:
        fail("UNREACHABLE", "在当前刀径与弦差下没有可验证的螺旋带。")
    turns = max(1, ceil((outer-inner)/s["stepover_mm"]))
    if turns > cam.MAX_SEGMENTS:
        fail("LIMIT", "螺旋圈数超出单工序预算。")
    angle = 2*pi*turns
    # ||p''|| <= r+2*|dr/dtheta|; linear interpolation error <= M*h^2/8.
    # Reserve half the tolerance for floating coordinate/phase representation.
    magnitude = max(abs(center[0]),abs(center[1]),outer,1.)
    if 32*(ulp(magnitude)+outer*ulp(angle)) >= tol/2:
        fail("PRECISION","当前坐标／转角精度不足以保持指定的弦差。")
    n = max(8*turns, ceil(angle*sqrt((outer + 2*(outer-inner)/angle)/(4*tol))))
    if n > cam.MAX_SEGMENTS:
        fail("LIMIT", "弦差和步距要求超过单条螺旋的几何段预算。")
    p = []
    for j in range(n+1):
        t = j/n
        r = inner+(outer-inner)*t
        a = angle*t
        x,y = (center[0]+r,center[1]) if j in (0,n) else (center[0]+r*cos(a),center[1]+r*sin(a))
        p.append(Vertex(x,y))
    for a,b in zip(p,p[1:]):
        ax,ay = F(a.x)-F(center[0]),F(a.y)-F(center[1])
        bx,by = F(b.x)-F(center[0]),F(b.y)-F(center[1])
        vx,vy = bx-ax,by-ay
        den = vx*vx+vy*vy
        if not den:
            fail("PRECISION","螺旋编码出现重合节点。")
        t = min(1,max(0,-(ax*vx+ay*vy)/den))
        if (max(ax*ax+ay*ay,bx*bx+by*by) > allowed**2 or
                (ax+t*vx)**2+(ay+t*vy)**2 < protected**2):
            fail("PRECISION","螺旋实际弦段不能保持已声明的圆域／保留岛余量。")
    if s["radial_order"]=="inward":
        p.reverse()
    return Polyline(tuple(p))


def _radial(root, islands, s):
    g = root.geometry
    if (not isinstance(g,Circle) or len(islands)>1 or
            any(i.geometry.center!=g.center for i in islands)):
        fail("SHAPE", f"区域 {root.id}：环切、螺旋及清边仅接受真圆或同心圆环，不替换成行切。")
    origin = s["work_origin_mm"]
    center = _in_work(tuple(map(F,g.center)),origin)
    if any(F(w)+F(o)!=F(v) or w+o!=v for w,o,v in zip(center,origin,g.center)):
        fail("PRECISION","此圆心不能在设计／工件系中精确往返。")
    tool = F(s["tool_diameter_mm"])/2
    protected = F(islands[0].geometry.radius)+tool if islands else F(0)
    allowed = F(g.radius)-tool
    if allowed-protected <= F(EPSILON):
        fail("UNREACHABLE", f"区域 {root.id} 与保留岛 {[i.id for i in islands]} 无正宽刀心带。")
    if s["strategy"]=="spiral":
        yield _spiral(center,float(protected),float(allowed),protected,allowed,s),"spiral"
        return
    if s["strategy"]=="edge":
        n = s["edge_passes"]
        a = F(s["edge_allowance_mm"])
        if a and (2*a >= allowed-protected if islands else a >= allowed):
            fail("UNREACHABLE",f"区域 {root.id} 的清边分次余量超过有效刀心带。")
        radii = []
        for k in range(n):
            delta = a*(n-1-k)/max(1,n-1)
            radii.append((allowed-delta,"edge_outer"))
            if islands:
                radii.append((protected+delta,"edge_island"))
    else:
        low = protected if islands else min(tool/2,allowed)
        n = ceil((allowed-low)/F(s["stepover_mm"]))
        if n+1 > cam.MAX_PATHS:
            fail("LIMIT","同心环圈数超出离线预算。")
        radii = [(low+(allowed-low)*i/max(1,n), "ring") for i in range(n+1)]
        if s["radial_order"]=="inward":
            radii.reverse()
    for value, role in radii:
        r = float(value)
        if r<=EPSILON or not protected <= F(r) <= allowed:
            fail("PRECISION","此圆半径不能在声明的刀心带内可靠编码。")
        # Native circles have an exact definition. Guard their actual represented
        # cardinal extrema as used by the preview and downstream analytic segments.
        if any(F(c+r)!=F(c)+F(r) or F(c-r)!=F(c)-F(r) for c in center):
            # Interiors may be non-dyadic; allow rounded extrema only with clearance.
            if any(max(abs(F(c+r)-F(c)),abs(F(c-r)-F(c)))>allowed or
                   min(abs(F(c+r)-F(c)),abs(F(c-r)-F(c)))<protected for c in center):
                fail("PRECISION","工件坐标精度不足以保存圆边界和刀具余量。")
        yield Circle(center,r), role


def solve(drawing, entities, s):
    f,origin,stock = frame(drawing)
    if s["work_origin_mm"]!=origin or s["stock_bounds_mm"]!=stock:
        fail("DATUM", "区域工序的工件原点、毛坯范围须与项目装夹一致。")
    if tool_diameter(drawing,s["tool_id"]) != s["tool_diameter_mm"]:
        fail("TOOL", "工序刀径与选定刀具版本不符。")
    if F(s["depth_mm"]) >= F(f["stock_bounds"][5])-F(f["stock_bounds"][2]):
        fail("DEPTH", "仅支持从料顶向下的盲区加工；不可将区域清料作为切穿工序。")
    root,islands,windows,parents = _topology(entities,s,drawing)
    coords, regions, unreachable = [], [], []
    box = None
    segment_count = 0
    for boundary,keep in [(root,islands), *((w,[]) for w in windows)]:
        shape = boundary.geometry
        if isinstance(shape,Polyline) and not any(v.bulge for v in shape.vertices):
            # At a strict outer convex corner the local interior cone is narrower
            # than a half-plane. No positive-radius inscribed disk can cover the
            # vertex. This proves a point only, not the shape/area of all residual.
            pts = [(F(v.x),F(v.y)) for v in shape.vertices]
            def cross(u,v): return u[0]*v[1]-u[1]*v[0]
            area2 = sum(cross(p,pts[(i+1)%len(pts)]) for i,p in enumerate(pts))
            for i,(x,y) in enumerate(pts):
                x0,y0=pts[i-1]; x2,y2=pts[(i+1)%len(pts)]
                if area2*cross((x-x0,y-y0),(x2-x,y2-y)) > 0:
                    unreachable.append(dict(entity_id=boundary.id, vertex_index=i,
                        point_work_mm=list(_in_work((x,y),origin)), reason="sharp_convex_vertex"))
        runs = (_raster if s["strategy"]=="raster" else _radial)(boundary,keep,s)
        count = 0
        for geom,role in runs:
            bb = bounds_of(geom)
            box = bb if box is None else box.union(bb)
            row = dict(entity_id=boundary.id,role=role,region_id=boundary.id,
                       parent_island_id=parents.get(boundary.id),island_entity_ids=[i.id for i in keep],
                       closed=isinstance(geom,Circle),nesting_depth=2 if boundary.id in parents else 0)
            coords.append((row,geom,"keep_island" if keep else "inside",bb))
            count += 1
            segment_count += cam._segment_count(geom)
            if len(coords)>cam.MAX_PATHS or segment_count>cam.MAX_OUTPUT_SEGMENTS:
                fail("LIMIT","所选区域合计超过工序预算。")
        if not count:
            fail("UNREACHABLE",f"区域 {boundary.id} 无有效路径；未跳过或忽略该区域。")
        regions.append(dict(boundary_id=boundary.id, parent_island_id=parents.get(boundary.id),
                            keep_island_ids=[i.id for i in keep],paths_per_level=count,
                            residual_review="boundary_only" if s["strategy"]=="edge" else "area_coverage_unverified"))
    # Union box includes the straight, raised inter-region transitions; no corner
    # or curved-path extrema are discarded by probing only a few vertices.
    _envelope_bounds(box,s,f)
    out = cam._finish_preview(coords,s,"declared_area_nominal_envelope")
    out["region_job_review"] = dict(strategy=s["strategy"], regions=regions, tool_id=s["tool_id"],
            material_ref=f["material_ref"],unreachable_witnesses=unreachable,levels_work_z_mm=[v["z_mm"] for v in out["levels"]],
            centerlines_work=[cam.serialized_shape(g) for _,g,_,_ in coords],
            coverage_verified=False, residual_material_possible=True, stock_removal_simulated=False,
            feed_mm_min=None,spindle_rpm=None,machining_approved=False,machine_output_allowed=False)
    return out
