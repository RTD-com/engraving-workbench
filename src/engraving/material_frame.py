"""A414. Read-only, prefix-based nominal stock and finite holder-envelope review.

Cells bound continuous material height, not centre samples. Uses exact rational
geometry on represented coordinates and rounds exported bounds outwards.
"""
from bisect import bisect_right
from fractions import Fraction as F
from functools import lru_cache
from itertools import product
from math import isfinite

from . import cam, process_sequence, relief_finish_zones
from .arc_point_sweep import ArcSweep
from .declared_drill import fixture_fields
from .document import WorkbenchError
from .relief_finishing import _Surface, _down, _up
from .relief_rough_stock import axis

MAX_ACTIONS = 4096
MAX_PAIRS = 140_000
MAX_CLAMP_PAIRS = 100_000


def refuse(reason):
    raise WorkbenchError("INVALID_MATERIAL_FRAME", reason)


def corners(rect):
    l, b, r, t = rect
    return tuple(product((l, r), (b, t)))


def clip1(v, w, lo, hi, ts):
    if v == w:
        return ts if lo <= v <= hi else None
    v0, v1 = sorted(((lo-v)/(w-v), (hi-v)/(w-v)))
    t0, t1 = max(ts[0], v0), min(ts[1], v1)
    return (t0, t1) if t0 <= t1 else None


def segment_dist2(a, b, p):
    dx, dy = b[0]-a[0], b[1]-a[1]
    length = dx*dx + dy*dy
    t = max(0, min(1, ((p[0]-a[0])*dx+(p[1]-a[1])*dy)/length)) if length else 0
    return (a[0]+t*dx-p[0])**2 + (a[1]+t*dy-p[1])**2


def point_box_dist2(p, rect):
    l, b, r, t = rect
    return max(l-p[0], 0, p[0]-r)**2 + max(b-p[1], 0, p[1]-t)**2


def segment_box(a, b, rect):
    """Exact min/max squared distance from any point in the cell to the finite segment."""
    ts = clip1(a[0], b[0], rect[0], rect[2], (F(0), F(1)))
    hit = ts is not None and clip1(a[1], b[1], rect[1], rect[3], ts) is not None
    d = tuple(segment_dist2(a, b, p) for p in corners(rect))
    near = 0 if hit else min(*d, point_box_dist2(a, rect), point_box_dist2(b, rect))
    # Distance to a convex segment is convex: its maximum over the cell is at a vertex.
    return near, max(d)


@lru_cache(maxsize=256)
def _arc(center, radius, start, sweep):
    return ArcSweep.make(center,radius,start,sweep)


def arc_relation(row, rect, radius):
    arc=_arc(tuple(map(F,row["center_mm"][:2])),F(row["radius_mm"]),
             F(row["start_angle_deg"]),F(row["sweep_deg"]))
    l,b,r,t=rect;x0,y0,x1,y1=arc.bounds
    if r<x0-radius or l>x1+radius or t<y0-radius or b>y1+radius:
        return "outside"
    near=point_box_dist2(arc.center,rect)
    far=max(sum((p[i]-arc.center[i])**2 for i in range(2)) for p in corners(rect))
    inner=max(F(0),arc.radius-radius)**2;outer=(arc.radius+radius)**2
    if near>outer or far<inner:
        return "outside"
    # Guarantee a disk containing the entire rectangle around one certified centre station.
    mid=((l+r)/2,(b+t)/2);spare=radius-((r-l)+(t-b))/2
    if (arc.span==360 and near>=inner and far<=outer
            or spare>=0 and arc.touches(*mid,spare,spare**2)):
        return "full"
    if arc.span==360 or any(arc.touches(*p,radius,radius**2) for p in (*corners(rect),mid)):
        return "contact"
    return "possible"


def envelope_hit(row, a, b, radius, seat, length, box):
    """Declared upward, finite vertical cylinder vs stock-frame clamp in work coordinates."""
    # At centre height z, the finite cylinder intersects the box vertically iff
    # box.bottom-seat-length <= z <= box.top-seat. Clip time before XY test.
    ts = clip1(a[2], b[2], box[2]-seat-length, box[5]-seat, (F(0), F(1)))
    if ts is None:
        return None
    rect = (box[0], box[1], box[3], box[4])
    if row.get("type") == "arc":
        relation=arc_relation(row,rect,radius)
        return (None if relation=="outside" else "possible_arc_envelope" if relation=="possible"
                else "declared_envelope_contact")
    ends = [tuple(a[i]+t*(b[i]-a[i]) for i in range(2)) for t in ts]
    return "declared_envelope_contact" if segment_box(*ends, rect)[0] <= radius**2 else None


def mill_interval(row, a, b, rect, radius, shape):
    """Bounds the minimum top induced across the cell; None means separated or skipped."""
    if row.get("motion") not in ("cut", "drill", "approach") or min(a[2], b[2]) >= 0:
        return None
    if row.get("type") == "arc":
        relation=arc_relation(row,rect,radius)
        return None if relation=="outside" else (a[2],a[2] if relation=="full" and shape=="flat_end" else F(0))
    near, far = segment_box(a, b, rect)
    if near > radius**2:
        return None
    # Ball, drill and partial hits may not reach the tool-tip Z across this cell.
    low, high = min(a[2], b[2]), F(0)
    if shape != "drill" and far <= radius**2:
        ceiling = low if a[:2] == b[:2] else max(a[2], b[2])
        # For a sphere: sag(d) = d²/(r+sqrt(r²-d²)) <= d²/r.
        # Bound uses the farthest nearest station (no centre-point coverage assumption).
        if shape == "ball_end":
            ceiling += far/radius
        high = min(0, ceiling)
    return low, high


def _source(commands, src, doc_id, rev):
    rows = []
    if type(src) is not dict:
        refuse("须选择实际工序来源。")
    if src.keys() == {"mode", "operation_ids", "links"} and src["mode"] == "sequence":
        p = process_sequence.review(commands,src["operation_ids"],src["links"],doc_id,rev,0,1,None,
                                    _rows_sink=rows)
        tools = {s["tool_id"]:(F(s["diameter_mm"])/2,
                 "drill" if s["mode"]=="declared_drill" else "flat_end") for s in p["operations"]}
        return rows,tools,p["sequence_hash"],None
    fields = {"mode","operation_id","ball_tool_ref","stepover_mm","max_span_mm","safety_z_mm","zone","grade_threshold"}
    if src.keys() == fields and src["mode"] == "ball_finish":
        kw = {k:v for k,v in src.items() if k!="mode"}
        p=relief_finish_zones.review(commands,**kw,document_id=doc_id,expected_revision=rev,
                                     offset=0,limit=1,model_hash=None,_rows_sink=rows)
        key=p["tool"]["tool_id"]
        rows=[dict(r,type="line",operation_id=p["operation_id"],tool_id=key) for r in rows]
        grid=next(g for g in commands.document.drawing.height_grids if g.id==p["source_grid_id"])
        surface=_Surface(grid,F(p["frame"]["design_height_at_stock_top_mm"]))
        target=(surface,tuple(map(F,p["frame"]["origin_drawing_xy_mm"])),
                tuple(map(F,p["bounds_work_mm"])),p["keepout_work_mm"])
        return rows,{key:(F(p["tool"]["diameter_mm"])/2,"ball_end")},p["model_hash"],target
    refuse("仅支持当前树中连续的已声明二维工序，或当前设计网格的 A410 独立精加工；不接收外部坐标。")


def _number(v):
    return type(v) in (int,float) and -1e9 <= v <= 1e9 and isfinite(v)


def _holders(raw, tools):
    if type(raw) is not dict or not raw.keys() <= tools.keys():
        refuse("夹头可留未知；填写时须关联本次工序的准确刀具版本。")
    result={}
    for key, spec in raw.items():
        if type(spec) is not dict or spec.keys()!={"bottom_above_tip_mm","height_mm","diameter_mm"}:
            refuse("夹头须声明底部距刀尖、柱体高度与直径。")
        v=[spec[k] for k in ("bottom_above_tip_mm","height_mm","diameter_mm")]
        if not all(_number(n) for n in v) or min(v)<=0:
            refuse("夹头三个尺寸必须为明确正毫米数。")
        result[key]=(F(v[2])/2,F(v[0]),F(v[1]))
    return result


def prepare(commands, source, nx, ny, reference_z_mm, holders, document_id, expected_revision,
            model_hash=None):
    if (type(nx) is not int or type(ny) is not int or not 1<=nx<=48 or not 1<=ny<=48 or nx*ny>256
        or not _number(reference_z_mm)):
        refuse("指定 1–48 的纵横分格（合计最多 256 格）、非负完成动作数及有限的目标平面工件 Z。")
    doc=commands._write_guard(document_id,expected_revision); drawing=doc.drawing
    f,_,_=fixture_fields(drawing)
    shift=list(map(F,f["stock_to_work"]["offset"]))
    stock=[F(v)+shift[i%3] for i,v in enumerate(f["stock_bounds"])]
    floor=stock[2]; target=F(reference_z_mm)
    if not floor<=target<=0:
        refuse("比较平面须位于明确的料底与料顶之间。")
    rows,tools,source_hash,design=_source(commands,source,document_id,expected_revision)
    if (len(rows)>MAX_ACTIONS or nx*ny*len(rows)>MAX_PAIRS
        or len(rows)*2*len(f["clamps_stock"])>MAX_CLAMP_PAIRS):
        refuse("动作序号超界或整次工作量超限；请缩小工序或分格。")
    profiles=_holders(holders,tools)
    digest=cam.canonical_digest(dict(kind="a414-prefix-v1",doc=document_id,rev=expected_revision,
                               source=source_hash,fixture=f,holders=holders,nx=nx,ny=ny,target=reference_z_mm))
    if model_hash is not None and model_hash!=digest:
        refuse("工序、装夹、比较面、夹头或分格变化；请从头复核。")
    xs=axis(stock[0],stock[3],nx);ys=axis(stock[1],stock[4],ny)
    xf,yf=list(map(F,xs)),list(map(F,ys))
    rects=[(xf[i],yf[j],xf[i+1],yf[j+1]) for j in range(ny) for i in range(nx)]
    design_bounds=[]
    for l,b,r,t in rects:
        bounds=None
        if design is not None:
            surface,(ox,oy),box,keep=design
            if (box[0]<=l<r<=box[2] and box[1]<=b<t<=box[3]
                    and surface.x<=l+ox<r+ox<=surface.last_x and surface.y<=b+oy<t+oy<=surface.last_y
                    and (keep is None or r<keep[0] or l>keep[2] or t<keep[1] or b>keep[3])):
                # Extremes at all clipped bilinear patches' corners, never a centre sample.
                bounds=surface.envelope(l+ox,b+oy,r+ox,t+oy)
        design_bounds.append(bounds)
    history=[[(-1,F(0),F(0))] for _ in rects]
    boxes=[[F(v)+shift[i%3] for i,v in enumerate(box)] for box in f["clamps_stock"]]
    hits={}; total=0; stock_hits={}; stock_hit_cells=0
    for idx,row in enumerate(rows):
        a=tuple(map(F,row.get("start_mm",row.get("at_mm"))))
        b=tuple(map(F,row.get("end_mm",row.get("at_mm"))))
        key=row["tool_id"];radius,shape=tools[key]
        # Classify contacts in the entire declared trajectory even at frame zero.
        # Show all individual hits for selected action only (the list of action indices is bounded).
        found=[]
        active=[t for t in dict.fromkeys((key,row.get("previous_tool_id"))) if t in profiles]
        for tool in active:
            for bi,box in enumerate(boxes):
                result=envelope_hit(row,a,b,*profiles[tool],box)
                if result:
                    found.append(dict(action_index=idx,tool_id=tool,clamp_index=bi,status=result))
        if found:
            hits[idx]=found;total+=len(found)
        by_tool={}
        cutting=row.get("motion") in ("cut","approach","drill")
        for j,rect in enumerate(rects):
            _,lo,hi=history[j][-1]
            interval=mill_interval(row,a,b,rect,radius,shape) if cutting else None
            for tool in active:
                # Test against the *previous* stock bounds. For a cutting move material in
                # this cell may disappear before the holder arrives, so do not claim contact
                # unless the moving cutter is proved disjoint from the cell.
                column=(rect[0],rect[1],floor,rect[2],rect[3])
                if hi<=floor or not envelope_hit(row,a,b,*profiles[tool],(*column,hi)):
                    continue
                proved=(interval is None and lo>floor and
                        envelope_hit(row,a,b,*profiles[tool],(*column,lo))=="declared_envelope_contact")
                label="nominal_material_contact" if proved else "possible_before_step_material"
                record=by_tool.setdefault((tool,label),dict(action_index=idx,tool_id=tool,status=label,
                                            first_ix=j%nx,first_iy=j//nx,cells=0))
                record["cells"]+=1;stock_hit_cells+=1
            if interval is not None:
                low,high=[max(floor,x) for x in interval]
                if low<lo or high<hi:
                    history[j].append((idx,min(lo,low),min(hi,high)))
        if by_tool:
            stock_hits[idx]=list(by_tool.values())
    if commands._write_guard(document_id,expected_revision) is not doc or doc.drawing is not drawing:
        refuse("计算中工程发生变化；弃用结果。")

    def render(cursor):
        if type(cursor) is not int or not 0<=cursor<=len(rows):
            refuse("帧号须为本次轨迹内已完成的动作数。")
        volumes=[F(0),F(0)];cells=[]
        for j,(rect,changes) in enumerate(zip(rects,history)):
            n=bisect_right(changes,cursor-1,key=lambda v:v[0])-1
            _,lo,hi=changes[n]
            first,last=(changes[1][0],changes[n][0]) if n else (None,None)
            area=(rect[2]-rect[0])*(rect[3]-rect[1])
            volumes[0]+=area*(lo-floor);volumes[1]+=area*(hi-floor)
            status=("above_plane" if lo>target else "below_plane" if hi<target else
                    "on_plane" if lo==hi==target else "straddles_or_touches")
            native=design_bounds[j]
            difference=None if native is None else [_down(lo-native[1]),_up(hi-native[0])]
            cells.append(dict(design_excess_z_mm=difference,
                              design_relation=("not_evaluated" if native is None else
                                "whole_cell_above" if lo>native[1] else "whole_cell_below" if hi<native[0]
                                else "within_or_overlaps_bounds"),ix=j%nx,iy=j//nx,top_z_mm=[_down(lo),_up(hi)],
                              excess_z_mm=[_down(lo-target),_up(hi-target)],comparison=status,
                              first_bounds_change_action=first,last_bounds_change_action=last))
        original=(stock[3]-stock[0])*(stock[4]-stock[1])*(-floor)
        if commands._write_guard(document_id,expected_revision) is not doc or doc.drawing is not drawing:
            refuse("计算中工程发生变化；弃用结果。")
        return dict(scope="a414_offline_material_interval",document_id=document_id,revision=expected_revision,
                    units="work_mm",source_hash=source_hash,model_hash=digest,actions=len(rows),cursor=cursor,
                    current_action=(dict(rows[cursor-1],index=cursor-1) if cursor else None),
                    x_edges_mm=xs,y_edges_mm=ys,stock_bottom_z_mm=_down(floor),reference_z_mm=reference_z_mm,
                    cells=cells,remaining_volume_mm3=[_down(volumes[0]),_up(volumes[1])],
                    removed_volume_mm3=[_down(original-volumes[1]),_up(original-volumes[0])],
                    flagged_action_indices=sorted(hits.keys() | stock_hits.keys()),holder_clamp_hit_count=total,
                    holder_stock_cell_incidents=stock_hit_cells,current_holder_hits=hits.get(cursor-1,[]),
                    current_stock_hits=stock_hits.get(cursor-1,[]),
                    holder_unknown_tools=sorted(tools.keys()-profiles.keys()),unmodelled=["undeclared_holder_geometry",
                    "shank_flute","spindle","kinematics","physical_stock","unprovided_setup"],
                    coverage_verified=False,physical_removal_verified=False,machine_output_allowed=False)

    return render


def review(commands, source, nx, ny, cursor, reference_z_mm, holders, document_id, expected_revision,
           model_hash=None):
    return prepare(commands,source,nx,ny,reference_z_mm,holders,document_id,expected_revision,model_hash)(cursor)
