"""A411: nominal material witnesses, not machine-ready or connected tool motion."""
from bisect import bisect_left, bisect_right
from fractions import Fraction as F

from . import cam, relief_finish_zones, relief_rough_stock
from .declared_contour import frame, tool_diameter, _envelope_bounds
from .document import CamOperation, KeepoutReliefOperation, ReliefOperation, WorkbenchError
from .geometry import Bounds, Polyline


def refuse(message):
    raise WorkbenchError("INVALID_REST_REVIEW", message)


def common(op, doc):
    return dict(operation_id=op.id, document_id=doc.id, revision=doc.revision,
                coverage_verified=False, physical_removal_verified=False,
                machine_output_allowed=False, machining_approved=False,
                transfers_planned=False, stock_assumed_physically_removed=False)


def current(c, doc, drawing, revision):
    if c._write_guard(doc.id, revision) is not doc or doc.drawing is not drawing:
        refuse("工程已变化，请重新计算。")


def exact_number(value):
    x=float(value)
    if F(x)!=value:
        refuse("刀心/边界在当前工程坐标不能精确保存；未向保留材料方向取整。")
    return x


def corner_paths(points, R, r):
    """Each tool centre lies in the eroded rectangle. A strict witness is inside
    the smaller disk and outside EVERY old-radius disk contained in the rectangle."""
    if not 0<r<R:
        refuse("须指定严格更小的有效平底刀。")
    xs=sorted({x for x,_ in points}); ys=sorted({y for _,y in points})
    if (len(points)!=4 or len(xs)!=2 or len(ys)!=2 or len(set(points))!=4
            or any(x!=u and y!=v for (x,y),(u,v) in zip(points,points[1:]+points[:1]))):
        return []
    if xs[1]-xs[0]<2*R or ys[1]-ys[0]<2*R:
        return []
    delta=min(r/2,(R-r)**2/(4*R))
    result=[]
    for index,(x,y) in enumerate(points):
        sx=1 if x==xs[0] else -1
        sy=1 if y==ys[0] else -1
        # At (delta,r), distance² to every prior legal centre >= this bound.
        # Retain rational witness itself; translating a tiny interior margin
        # into display floats could otherwise round the witness onto the wall.
        old2=(R-delta)**2+(R-r)**2; new2=(r-delta)**2
        if not (old2>R**2 and new2<r**2):
            refuse("未能证明换刀的正增益位置。")
        def xy(u,v):
            return [exact_number(x+sx*u),exact_number(y+sy*v)]
        result.append(dict(vertex_index=index,vertex_work_xy_mm=xy(0,0),
                candidate_centers_work_xy_mm=[xy(r,R),xy(r,r),xy(R,r)],
                witness_work_xy_rational_mm=[str(x+sx*delta),str(y+sy*r)],
                previous_radius_squared_mm2=str(R**2),new_radius_squared_mm2=str(r**2),
                previous_center_distance_lower_squared_mm2=str(old2),new_center_distance_squared_mm2=str(new2),
                vertex_still_unreachable=True,overlap_with_previous_work_possible=True))
    return result


def corner_review(c, operation_id, finish_tool_ref, document_id, expected_revision):
    doc=c._write_guard(document_id,expected_revision); drawing=doc.drawing
    op=next((o for o in drawing.cam_operations if o.id==operation_id),None)
    if type(op) is not CamOperation:
        refuse("请选择一项当前有效的 A407 区域配方。")
    info,entities=c._cam_entry(doc,op)
    s=info["parameters"]
    if not op.enabled or info["stale"] or info["dependency_status"]!="current" or s.get("mode")!="declared_region":
        refuse("前序区域未启用、依赖不明或已过期。")
    fixture,origin,_=frame(drawing)
    old=F(tool_diameter(drawing,s["tool_id"])); new=F(tool_diameter(drawing,finish_tool_ref))
    if new>=old or old!=F(s["tool_diameter_mm"]):
        refuse("新刀径必须小于前序声明版本的刀径。")
    preview=cam.preview(entities,s,drawing=drawing)["region_job_review"]
    boundary=next(e for e in entities if e.id==s["boundary_id"]).geometry
    rows=[]; unresolved=[]
    if (not isinstance(boundary,Polyline) or any(v.bulge for v in boundary.vertices)
            or s["island_ids"] or s["window_ids"] or s["strategy"]!="raster"):
        unresolved.append("仅为无岛、无回开窗口的轴向矩形行切推导补角；没有把未知区域计为已清除。")
    else:
        points=[(F(v.x)-F(origin[0]),F(v.y)-F(origin[1])) for v in boundary.vertices]
        rows=corner_paths(points,old/2,new/2)
        witnesses={(w["vertex_index"],tuple(w["point_work_mm"])) for w in preview["unreachable_witnesses"]}
        if not rows:
            unresolved.append("源外框不在能证明的矩形清角范围内。")
        if rows:
            xs,ys=zip(*points);R=old/2
            for line in preview["centerlines_work"]:
                # Prove the actual prior centre segments, not just the intended
                # diameter. Convexity of the inset rectangle covers every point.
                if line.get("type")!="LINE" or any(not (min(xs)+R<=F(x)<=max(xs)-R and
                        min(ys)+R<=F(y)<=max(ys)-R) for x,y in (line["start"],line["end"])):
                    refuse("前序刀心段未严格处于可证大刀域，不能使用角部余料证明。")
        for row in rows:
            if (row["vertex_index"],tuple(row["vertex_work_xy_mm"])) not in witnesses:
                refuse("当前角点与原区域不可达见证不一致。")
            xs,ys=zip(*row["candidate_centers_work_xy_mm"])
            _envelope_bounds(Bounds(min(xs),min(ys),max(xs),max(ys)),dict(s,tool_diameter_mm=float(new)),fixture)
        if rows:
            unresolved.append("精确顶点仍不可达，角部以外和较小刀具剩余圆角未证明全覆盖。")
    digest=cam.canonical_digest(dict(algorithm="a411-corner-v1",guard=[doc.id,doc.revision],source=op.source_hash,
                  dependency=op.dependency_hash,fixture=fixture,tool=[finish_tool_ref,float(new)],spec=s))
    current(c,doc,drawing,expected_revision)
    return dict(**common(op,doc),scope="a411_rectangle_corner",source_geometry_hash=op.source_hash,
           predecessor_hash=op.dependency_hash,model_hash=digest,prior_tool_ref=s["tool_id"],finish_tool_ref=finish_tool_ref,
           prior_diameter_mm=float(old),finish_diameter_mm=float(new),levels_work_z_mm=preview["levels_work_z_mm"],
           items=rows,unresolved=unresolved,source_unreachable_points=preview["unreachable_witnesses"])


def classify_span(a,b,radius,xe,ye,cells,budget):
    """A positive centre-line witness suffices for SOME nominal stock. Rejecting a
    whole segment as redundant is stronger: ALL cells of the bounding footprint
    must already have upper stock height <= the lowest point of the swept tool."""
    a,b=tuple(map(F,a)),tuple(map(F,b))
    l,h=sorted((a[0],b[0])); y=a[1]
    if a[1]!=b[1] or l==h or radius<=0:
        refuse("仅接受已独立计算的非零水平投影球刀段。")
    if l-radius<xe[0] or h+radius>xe[-1] or y-radius<ye[0] or y+radius>ye[-1]:
        return dict(status="unresolved",reason="footprint_outside_predecessor_stock")
    # The closed intervals below include both neighbours on an exact grid edge.
    def indexes(edges,low,high):
        return range(max(0,bisect_left(edges,low)-1),min(len(edges)-1,bisect_right(edges,high)))
    xids=indexes(xe,l-radius,h+radius); yids=indexes(ye,y-radius,y+radius)
    budget[0]-=len(xids)*len(yids)
    if budget[0]<0:
        refuse("余料网格与切段乘积超限，请减少分格或缩小工序。")
    bounds=[cells[(i,j)] for i in xids for j in yids]
    midx=(a[0]+b[0])/2; midz=(a[2]+b[2])/2
    ij=(min(len(xe)-2,bisect_right(xe,midx)-1),min(len(ye)-2,bisect_right(ye,y)-1))
    lo,hi=cells[ij]["top_z_interval_mm"]
    if F(lo)>midz and cells[ij]["status"]!="protected":
        return dict(status="nominal_rest_candidate",cell=list(ij),witness_work_xyz_rational_mm=[
                 str(midx),str(y),str(midz)],stock_interval_mm=[lo,hi],minimum_midpoint_gain_mm=str(F(lo)-midz))
    if all(F(v["top_z_interval_mm"][1])<=min(a[2],b[2]) for v in bounds):
        return dict(status="nominal_no_gain",tested_footprint_cells=len(bounds))
    return dict(status="unresolved",reason="predecessor_interval_or_midpoint_witness_insufficient",cell=list(ij),
                stock_interval_mm=[lo,hi])


def relief_review(c, operation_id, ball_tool_ref, nx, ny, stepover_mm, max_span_mm, safety_z_mm,
                  document_id, expected_revision, offset, limit, model_hash):
    if type(offset) is not int or offset<0 or type(limit) is not int or not 1<=limit<=100 or offset and not model_hash:
        refuse("续页须提供上一页摘要和有效范围。")
    doc=c._write_guard(document_id,expected_revision);drawing=doc.drawing
    op=next((o for o in drawing.cam_operations if o.id==operation_id),None)
    if type(op) not in (ReliefOperation,KeepoutReliefOperation) or not op.enabled:
        refuse("请选择当前启用的独立设计网格开粗工序。")
    grid_cells=[]; finish_rows=[]
    prev=relief_rough_stock.review(c,operation_id,nx,ny,"cells",document_id,expected_revision,0,1,None,
                                    _rows_sink=grid_cells)
    ball=relief_finish_zones.ball_tool(drawing,ball_tool_ref)
    radius=F(ball["diameter_mm"])/2
    if 2*radius>=F(prev["tool"]["diameter_mm"]):
        refuse("须指定严格小于粗加工刀径的球刀版本。")
    fin=relief_finish_zones.review(c,operation_id,ball_tool_ref,stepover_mm,max_span_mm,safety_z_mm,
                "all",0,document_id,expected_revision,0,1,None,_rows_sink=finish_rows)
    if prev["source_grid_id"]!=fin["source_grid_id"]:
        refuse("粗加工与精加工来源不一致。")
    digest=cam.canonical_digest(dict(algorithm="a411-grid-rest-v1",guard=[doc.id,doc.revision],
               predecessor=prev["model_hash"],candidate=fin["model_hash"]))
    if model_hash is not None and model_hash!=digest:
        refuse("前序、精加工参数或工程快照已改变，请重新开始。")
    xe=list(map(F,prev["work_x_edges_mm"]));ye=list(map(F,prev["work_y_edges_mm"]))
    cells={(v["ix"],v["iy"]):v for v in grid_cells}
    budget=[250000];summary={"nominal_rest_candidate":0,"nominal_no_gain":0,"unresolved":0}; rows=[]
    for step in finish_rows:
        if step["motion"]!="cut":
            continue
        a,b=step["start_mm"],step["end_mm"]
        item=classify_span(a,b,radius,xe,ye,cells,budget)
        summary[item["status"]]+=1
        if offset<=sum(summary.values())-1<offset+limit:
            rows.append(dict(source_row=step["source_row"],source_span=step["source_span"],
                             reviewed_segment_work_mm=[a,b],**item))
    total=sum(summary.values())
    if offset>total:
        refuse("分页超出实际切段范围。")
    current(c,doc,drawing,expected_revision)
    return dict(**common(op,doc),scope="a411_relief_rest",model_hash=digest,predecessor_stock_hash=prev["model_hash"],
                finish_design_hash=fin["model_hash"],source_grid_id=prev["source_grid_id"],prior_tool=prev["tool"],
                finish_tool=ball,grid_dimensions=[nx,ny],counts=summary,protected_skipped=fin["counts"]["protected_skipped"],
                reviewed_count=total,offset=offset,next_offset=offset+limit if offset+limit<total else None,
                items=rows,unreviewed_surface="out_of_scope",overlap_between_candidates_possible=True)
