"""A409. Fixed-plane flat-end roughing and a conservative nominal remaining-stock map.

Only a saved design-grid recipe is input. No cached/reference paths or machine output.
"""
from fractions import Fraction as F

from . import cam, fixture_setup
from .declared_contour import frame, tool_diameter
from .declared_drill import _sweep_check
from .machining_setup import _checked
from .relief_finishing import _down, _up
from .document import KeepoutReliefOperation, ReliefOperation, WorkbenchError

MAX_STEPS = 24000
MAX_PAIRS = 250000


def refuse(reason):
    raise WorkbenchError("INVALID_ROUGH_STOCK", reason)


def axis(lo, hi, n):
    # Partition on the returned binary64 edges, not differently rounded hidden edges.
    edges = [float(lo+(hi-lo)*i/n) for i in range(n+1)]
    if F(edges[0]) != lo or F(edges[-1]) != hi or any(a >= b for a,b in zip(edges,edges[1:])):
        refuse("毛坯分格在当前毫米精度不可表示。")
    return edges


def gap(a, b, c, d):
    return max(0, c-b, a-d)


def sweep_distance2(left, right, y, rect):
    l,b,r,t = rect
    return gap(left,right,l,r)**2 + gap(y,y,b,t)**2


def map_cells(cuts, radius, xe, ye, protected):
    """cuts: (left, right, y) -> deepest reached work Z; segments must be horizontal.
    A capsule is convex. All four vertices inside ONE swept disk segment is sufficient
    for the full cell, while a nonempty intersection alone yields only a lower bound.
    """
    if len(cuts)*(len(xe)-1)*(len(ye)-1) > MAX_PAIRS:
        refuse("残料分格×唯一切段超过计算预算；请减少分格或缩小加工范围。")
    r2=radius*radius
    xs,ys=list(map(F,xe)),list(map(F,ye))
    cells=[]
    for iy,(bottom,top) in enumerate(zip(ys,ys[1:])):
        for ix,(left,right) in enumerate(zip(xs,xs[1:])):
            lo=hi=0.
            for (a,b,y),z in cuts.items():
                if sweep_distance2(a,b,y,(left,bottom,right,top)) > r2:
                    continue
                lo=min(lo,z)
                # Squared farthest distance to the finite horizontal segment.
                dx=max(gap(a,b,left,left),gap(a,b,right,right))
                dy=max(abs(y-bottom),abs(y-top))
                if dx*dx+dy*dy <= r2:
                    hi=min(hi,z)
            inside=(protected is not None and protected[0]<=left<=right<=protected[2]
                    and protected[1]<=bottom<=top<=protected[3])
            if inside and lo != 0:
                refuse("保护区内发现名义刀盘相交。")
            cells.append(dict(ix=ix,iy=iy,top_z_interval_mm=[lo,hi],status=(
                "protected" if inside else "untouched" if lo==0 else
                "bounded_full_sweep" if hi<0 else "partial_or_unproved")))
    return cells


def rough_path(plan, f, radius):
    setup=plan.source.parameters
    safe=setup["safety_z_mm"]
    stage,=plan.stages
    allowance=F(stage.stage.allowance_mm)
    keep=setup.get("keepout_work_mm")
    keep=None if keep is None else tuple(map(F,keep))
    radius2=radius**2
    moves, layers, cuts=[],[],{}
    min_margin=None
    previous_segments=None
    prior_floor=F(0)
    low_stock=F(f["stock_bounds"][2])+F(f["stock_to_work"]["offset"][2])
    def add(kind,a,b,layer):
        if len(moves)>=MAX_STEPS:
            refuse("分层与抬刀动作超限；请缩小选定区域。")
        if moves and moves[-1]["end_mm"]!=list(a):
            refuse("动作间存在未明确的跨段运动。")
        _sweep_check(f,tuple(map(F,a)),tuple(map(F,b)),radius,"浮雕名义动作")
        moves.append(dict(motion=kind,start_mm=list(a),end_mm=list(b),layer_index=layer))
    for layer in stage.layers:
        zi=layer.floor_z_mm
        z=F(zi)
        if not low_stock<=z<prior_floor or prior_floor-z>F(stage.stage.max_stepdown_mm):
            refuse("层深低于料底、顺序冲突或超过声明步深。")
        start=len(moves); run_end=None; indices=set(); skipped=0
        for step in plan.steps[layer.first_step_index:layer.first_step_index+layer.step_count]:
            line=step.line
            if line.motion!="cut":
                continue
            a,b=line.start_mm,line.end_mm
            if a[1]!=b[1] or a[0]==b[0] or not line.surface_z_bounds_mm:
                refuse("限于已复核的水平有效扫掠和完整曲面包络。")
            if a[2]!=zi or b[2]!=zi or F(line.surface_z_bounds_mm[1])+allowance>z:
                skipped+=1
                continue  # Do not follow a changing Z, clip a high island or connect through it.
            x1,x2=sorted((F(a[0]),F(b[0]))); y=F(a[1]); key=(x1,x2,y)
            if previous_segments is not None and key not in previous_segments:
                refuse("深层在前层无同足迹切段，不假定已开粗。")
            if keep is not None:
                clearance=sweep_distance2(x1,x2,y,keep)-radius2
                if clearance<=0:
                    refuse("完整平底刀盘可能接触闭合保护区。")
                min_margin=clearance if min_margin is None else min(min_margin,clearance)
            if a!=run_end:
                if run_end is not None:
                    add("retract",run_end,(*run_end[:2],safe),layer.layer_index)
                entry=(*a[:2],safe)
                if moves and moves[-1]["end_mm"]!=list(entry):
                    add("virtual_travel",tuple(moves[-1]["end_mm"]),entry,layer.layer_index)
                add("approach",entry,a,layer.layer_index)
            add("cut",a,b,layer.layer_index)
            indices.add(key); cuts[key]=zi; run_end=b
        if run_end is not None:
            add("retract",run_end,(*run_end[:2],safe),layer.layer_index)
        layers.append(dict(floor_z_mm=zi,cut_segments=len(indices),skipped_segments=skipped,
                           first_move=start,move_count=len(moves)-start))
        previous_segments=indices;prior_floor=z
    if not cuts:
        refuse("没有可证明在恒定层深保留表面余量的完整切段。")
    return moves,layers,cuts,keep,min_margin


def review(c, operation_id, nx, ny, view, document_id, expected_revision, offset, limit, model_hash, *, _rows_sink=None):
    if (type(nx) is not int or type(ny) is not int or not 1<=nx<=64 or not 1<=ny<=64 or nx*ny>1024
        or view not in ("moves","cells") or type(offset) is not int or offset<0
        or type(limit) is not int or not 1<=limit<=100 or (offset and not model_hash)):
        refuse("明确选择动作或残料分格；每轴 1–64、总格数不超过 1024，续页须携带同一摘要。")
    doc=c._write_guard(document_id,expected_revision); drawing=doc.drawing
    op=next((o for o in drawing.cam_operations if o.id==operation_id),None)
    if type(op) not in (ReliefOperation,KeepoutReliefOperation):
        refuse("从工艺树选择矩形或显式内保护框的已保存纯粗加工配方。")
    saved=c._read_saved_relief_snapshot(operation_id,document_id,expected_revision,expected_type=type(op))
    plan=saved.preview
    if len(plan.stages)!=1 or not plan.stages[0].stage.enabled or plan.stages[0].stage.kind!="rough":
        refuse("必须是单独启用的粗加工配方；不代替精加工或假定已有去料。")
    setup=plan.source.parameters
    f, origin, box=frame(drawing)
    stock=list(map(F,f["stock_bounds"]))
    delta=list(map(F,f["stock_to_work"]["offset"]))
    exact_box=(stock[0]+delta[0],stock[1]+delta[1],stock[3]+delta[0],stock[4]+delta[1])
    if tuple(map(F,box))!=exact_box:
        refuse("工件毛坯边界在当前坐标精度下不能精确表示。")
    area=list(map(F,setup["bounds_work_mm"]))
    if (origin!=setup["frame"]["origin_drawing_xy_mm"]
        or F(setup["frame"]["design_height_at_stock_top_mm"])!=-F(f["model_to_work"]["offset"][2])
        or stock[5]-stock[2]!=F(setup["stock_thickness_mm"])
        or area[0]<exact_box[0] or area[1]<exact_box[1] or area[2]>exact_box[2] or area[3]>exact_box[3]):
        refuse("配方的加工范围、模型基准、料顶或毛坯厚度与当前装夹不一致。")
    tool=setup["tool"]
    diameter=tool_diameter(drawing,tool["tool_id"])
    if tool["kind"]!="flat_end" or tool["diameter_mm"]!=diameter:
        refuse("配方须明确引用同一直径的版本平底刀。")
    if len(plan.steps)*(1+len(f["clamps_stock"]))>120000:
        refuse("夹具与路径组合超出离线复核预算。")
    moves,layers,cuts,keep,margin=rough_path(plan,f,F(diameter)/2)
    try:
        first=next(row["start_mm"] for row in moves if row["motion"]=="cut")
        p=[F(v)-F(d) for v,d in zip(first,f["model_to_work"]["offset"],strict=True)]
        fixture_setup.require_fixture_probe(drawing,[[_checked(float(v),v) for v in p]])
    except (ValueError, TypeError, OverflowError) as exc:
        raise WorkbenchError("INVALID_ROUGH_STOCK","装夹点未通过独立复核："+str(exc)) from exc
    xe=axis(exact_box[0],exact_box[2],nx);ye=axis(exact_box[1],exact_box[3],ny)
    cells=map_cells(cuts,F(diameter)/2,xe,ye,keep)
    bottom=stock[2]+delta[2]
    volumes=[F(0),F(0)]
    for cell in cells:
        i,j=cell["ix"],cell["iy"]
        area=(F(xe[i+1])-F(xe[i]))*(F(ye[j+1])-F(ye[j]))
        for side,top in enumerate(cell["top_z_interval_mm"]):
            if not bottom<=F(top)<=0:
                refuse("残料界越过声明的料底或料顶。")
            volumes[side]+=area*(F(top)-bottom)
    digest=cam.canonical_digest(dict(algorithm="a409-flat-stock-v1",operation=saved.plan_hash,fixture=f,
                              tool=tool,nx=nx,ny=ny))
    rows=moves if view=="moves" else cells
    if offset>len(rows) or model_hash is not None and model_hash!=digest:
        refuse("分页超界或快照变化，请从头复核。")
    if c._write_guard(document_id,expected_revision) is not doc or doc.drawing is not drawing:
        refuse("计算期间工程已改变。")
    if _rows_sink is not None:
        _rows_sink.extend(rows)  # Internal A411 consumer only; public pages remain bounded.
    return dict(scope="a409_offline_fixed_plane_rough_stock",operation_id=operation_id,source_grid_id=op.grid_id,
        document_id=document_id,revision=expected_revision,model_hash=digest,source_plan_hash=saved.plan_hash,
        material_ref=f["material_ref"],tool=tool,stock_work_xy_mm=box,stock_bottom_z_mm=float(stock[2]+delta[2]),
        vertical_allowance_mm=plan.stages[0].stage.allowance_mm,layers=layers,
        nominal_stock_volume_interval_mm3=[_down(volumes[0]),_up(volumes[1])],work_x_edges_mm=xe,work_y_edges_mm=ye,
        keepout_work_mm=list(map(float,keep)) if keep else None,protected_cut_disk_separation_verified=keep is not None,
        min_distance_squared_minus_radius_squared_mm2=(str(margin) if margin is not None else None),
        protection_scope="part material, not a tall clamp",move_count=len(moves),cell_count=len(cells),
        view=view,offset=offset,next_offset=offset+limit if offset+limit<len(rows) else None,items=rows[offset:offset+limit],
        coverage_verified=False,physical_removal_verified=False,machine_output_allowed=False)
