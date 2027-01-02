"""A410. Independent ball finishing review from an original design grid, not rough motion."""
from fractions import Fraction as F

from . import cam, fixture_setup, process_catalog, relief_ball_finishing, relief_finishing, relief_keepout, relief_process
from .declared_contour import frame, tool_diameter
from .declared_drill import _sweep_check
from .document import KeepoutReliefOperation, ReliefOperation, WorkbenchError
from .relief_rough_stock import gap


def refuse(reason):
    raise WorkbenchError("INVALID_FINISH_ZONE", reason)


def ball_tool(drawing, reference):
    rows = [r for r in drawing.process_catalog if r.kind == "tool"]
    item = next((r for r in rows if r.identity == reference), None)
    if item is None or any(r.key == item.key and r.archived for r in rows):
        refuse("请选择未归档的工程球刀版本。")
    tool = process_catalog.snapshot(item)["setup_tool"]
    if not tool or tool["kind"] != "ball_end":
        refuse("须使用已声明直径的球头刀版本。")
    return tool


def checked_fixture(drawing, setup):
    fixture, origin, _display = frame(drawing)
    shape = list(map(F, fixture["stock_bounds"]))
    dx, dy, dz = map(F, fixture["stock_to_work"]["offset"])
    left, bottom, right, top = map(F, setup["bounds_work_mm"])
    if (origin != setup["frame"]["origin_drawing_xy_mm"]
            or F(setup["frame"]["design_height_at_stock_top_mm"]) != -F(fixture["model_to_work"]["offset"][2])
            or F(setup["stock_thickness_mm"]) != shape[5] - shape[2]
            or not (shape[0]+dx <= left < right <= shape[3]+dx and shape[1]+dy <= bottom < top <= shape[4]+dy)
            or shape[5]+dz != 0):
        refuse("加工域、料顶、料底或模型基准与当前装夹不一致。")
    return fixture


def zone_of(a, b, ratio):
    """Classify the cut line, NOT an estimated surface normal. Equality belongs to gentle."""
    run = abs(F(b[0]) - F(a[0]))
    if not run or a[1] != b[1]:
        refuse("仅支持 X 向平行截线，垂直进退刀不参与分区。")
    rise = abs(F(b[2])-F(a[2]))
    return ("gentle" if rise <= ratio*run else "steep"), rise/run


def sample_span(s, a, b, origin, budget):
    """Exact continuous centerline extrema. At fixed Y each native bilinear patch is linear."""
    ox, oy = map(F, origin)
    x0, x1, y = F(a[0])+ox, F(b[0])+ox, F(a[1])+oy
    left, right = sorted((x0,x1))
    if not (s.x <= left < right <= s.last_x and s.y <= y <= s.last_y):
        refuse("名义中心线超出原网格。")
    knots = s._interior_indices(left,right,s.x,s.dx)
    need = len(knots)+3
    if budget[0] < need:
        refuse("截面采样超限，请缩小选定区域。")
    budget[0] -= need
    z0, z1 = F(a[2]), F(b[2])
    def probe(x):
        target = s._height(x,y)
        tip = z0+(z1-z0)*(x-x0)/(x1-x0)
        return target, tip-target
    hmid, gmid = probe((x0+x1)/2)
    h0, g0 = probe(x0); h1, g1 = probe(x1)
    gaps = [g0,g1,gmid]
    gaps.extend(probe(s.x+i*s.dx)[1] for i in knots)
    if min(gaps) < 0:
        refuse("原生中心线与球尖包络矛盾。")
    return dict(centerline_samples_work_z_mm=[float(h0),float(hmid),float(h1)],
                sample_fractions=[0,.5,1],native_x_breaks=len(knots),
                centerline_tip_minus_design_z_interval_mm=[
                    relief_finishing._down(min(gaps)),relief_finishing._up(max(gaps))])


def clears_keepout(a, b, keep, radius, origin):
    if keep is None:
        return True
    # Include the native/work display round-trip hull for the full projected ball disk.
    xs = [relief_finishing._project_axis(x,origin[0],label="精加工")[0] for x in (a[0],b[0])]
    ys = relief_finishing._project_axis(a[1],origin[1],label="精加工")[0]
    dx = gap(min(i[0] for i in xs),max(i[1] for i in xs),keep[0],keep[2])
    dy = gap(*ys,keep[1],keep[3])
    return dx*dx+dy*dy > radius*radius


def check_move(f, a, b, radius):
    p, q = tuple(map(F,a)),tuple(map(F,b))
    _sweep_check(f,p,q,radius,"名义球刀")
    # For declared clamps conservatively extend the tip footprint upward to infinity;
    # reject even a pass beneath a clamp. No holder/overhang/machine proof is implied.
    if f["clamps_stock"]:
        u, v = [fixture_setup._move(k,f["stock_to_work"],inverse=True) for k in (p,q)]
        for l,bot,_,r,t,top in f["clamps_stock"]:
            if min(u[2],v[2]) <= F(top) and fixture_setup._touches(
                    u,v,[F(l)-radius,F(bot)-radius,min(u[2],v[2]),
                         F(r)+radius,F(t)+radius, F(top)]):
                refuse("球刀名义投影在夹具顶以下与其可能相交。")


def filter_runs(preview, grid, setup, fixture, keepout, zone, grade):
    safe = setup["safety_z_mm"]
    radius = F(setup["tool"]["diameter_mm"])/2
    origin = setup["frame"]["origin_drawing_xy_mm"]
    surface = relief_finishing._Surface(grid,F(setup["frame"]["design_height_at_stock_top_mm"]))
    keep = None
    if keepout is not None:
        shift = tuple(map(F, (*origin,*origin)))
        domains = relief_keepout._domains(tuple(map(F,setup["bounds_work_mm"])),tuple(map(F,keepout)),shift)
        # Combine canonical, native/display and round-tripped obstacle bounds in work coordinates.
        boxes = [tuple(k-o for k,o in zip(box,shift,strict=True)) if i in (1,2) else box
                 for i,(_outer,box) in enumerate(domains)]
        keep = tuple(fn(b[i] for b in boxes) for i,fn in enumerate((min,min,max,max)))
    moves, counts = [], dict(gentle=0,steep=0,protected_skipped=0,zone_skipped=0,selected=0)
    budget=[80000]; spent=0; cursor=None; last_row=None
    def add(kind,a,b,detail=None):
        nonlocal spent
        spent += 1 + 2*len(fixture["clamps_stock"])
        if len(moves)>=24000 or spent>120000:
            refuse("动作或装夹核算量超限，请缩小加工区域。")
        if moves and list(a)!=moves[-1]["end_mm"]:
            refuse("动作缺少明确连接。")
        check_move(fixture,a,b,radius)
        moves.append(dict(motion=kind,start_mm=list(a),end_mm=list(b),**(detail or {})))
    def lift():
        nonlocal cursor
        if cursor is not None:
            add("retract",cursor,(*cursor[:2],safe));cursor=None
    for index, line in enumerate(preview.steps):
        if line.motion != "cut":
            continue
        a,b=line.start_mm,line.end_mm
        kind,slope=zone_of(a,b,grade)
        counts[kind]+=1
        if not clears_keepout(a,b,keep,radius,origin):
            counts["protected_skipped"]+=1;lift();continue
        if zone!="all" and kind!=zone:
            counts["zone_skipped"]+=1;lift();continue
        if a!=cursor or last_row!=line.row_index:
            lift()
            entry=(*a[:2],safe)
            if moves and moves[-1]["end_mm"] != list(entry):
                add("virtual_travel",tuple(moves[-1]["end_mm"]),entry)
            add("approach",entry,a)
        stats=sample_span(surface,a,b,origin,budget)
        detail=dict(source_row=line.row_index,source_span=line.span_index,zone=kind,
                    abs_path_rise_over_run=float(slope),ball_tip_floor_mm=preview.tip_floors[index],
                    footprint_surface_bounds_mm=list(line.surface_z_bounds_mm),
                    nominal_ball_gap_upper_mm=line.residual_upper_mm,**stats)
        add("cut",a,b,detail)
        cursor=b;last_row=line.row_index;counts["selected"]+=1
    lift()
    return moves,counts


def review(c, operation_id, ball_tool_ref, stepover_mm, max_span_mm, safety_z_mm,
           zone, grade_threshold, document_id, expected_revision, offset, limit, model_hash, *, _rows_sink=None):
    if (type(grade_threshold) not in (int,float) or not 0<=grade_threshold<=1_000_000
            or zone not in ("all","gentle","steep")
            or any(type(v) not in (int,float) or not 0<v<=1_000_000 for v in (stepover_mm,max_span_mm,safety_z_mm))
            or type(offset) is not int or offset<0 or type(limit) is not int or not 1<=limit<=100
            or (offset and not model_hash)):
        refuse("请明确正毫米步距、段长、安全面，陡缓阈值是 0–1000000 的非负升高/水平距离比；续页须带摘要。")
    doc=c._write_guard(document_id,expected_revision); drawing=doc.drawing
    op=next((o for o in drawing.cam_operations if o.id==operation_id),None)
    if type(op) not in (ReliefOperation,KeepoutReliefOperation):
        refuse("请选择独立粗加工配方的当前设计网格和明确矩形域。")
    _,op,grid,info=c._saved_relief_operation(operation_id,document_id,expected_revision,expected_type=type(op))
    setup,stages=relief_process.parameters(info["parameters"])
    if info["stale"] or len(stages)!=1 or stages[0].kind!="rough" or not stages[0].enabled:
        refuse("须选择未过期的单独粗加工配方；不使用参考刀路或假定粗加工完成。")
    if tool_diameter(drawing,setup["tool"]["tool_id"])!=setup["tool"]["diameter_mm"]:
        refuse("历史粗加工刀具版本与配方不一致。")
    fixture=checked_fixture(drawing,setup)
    setup=dict(setup,tool=ball_tool(drawing,ball_tool_ref),stepover_mm=stepover_mm,
               max_span_mm=max_span_mm,safety_z_mm=safety_z_mm)
    preview=relief_ball_finishing.build_standalone(grid,setup,document_id,expected_revision)
    keep=info.get("keepout_work_mm")
    rows,counts=filter_runs(preview,grid,setup,fixture,keep,zone,F(grade_threshold))
    digest=cam.canonical_digest(dict(algorithm="a410-zoned-ball-v1",ball_preview=preview.plan_hash,
             operation=op.id,rough_recipe=op.dependency_hash,fixture=fixture,keepout=keep,
             zone=zone,grade_threshold=grade_threshold))
    if model_hash is not None and model_hash!=digest or offset>len(rows):
        refuse("分页超界或源配方/装夹/过滤条件变化；请从首屏重读。")
    if c._write_guard(document_id,expected_revision) is not doc or doc.drawing is not drawing:
        refuse("试算期间工程变化，弃用结果。")
    if _rows_sink is not None:
        _rows_sink.extend(rows)  # Internal A411 consumer only; public pages remain bounded.
    return dict(scope="a410_parallel_ball_offline",operation_id=op.id,source_grid_id=grid.id,
                model_hash=digest,document_id=document_id,revision=expected_revision,tool=setup["tool"],
                frame=setup["frame"],bounds_work_mm=setup["bounds_work_mm"],keepout_work_mm=keep,
                stepover_limit_mm=stepover_mm,max_span_mm=max_span_mm,safety_z_mm=safety_z_mm,
                grade_threshold=grade_threshold,zone=zone,counts=counts,move_count=len(rows),
                offset=offset,next_offset=offset+limit if offset+limit<len(rows) else None,
                items=rows[offset:offset+limit],rough_stock_assumed_removed=False,
                coverage_verified=False,physical_removal_verified=False,machine_output_allowed=False)
