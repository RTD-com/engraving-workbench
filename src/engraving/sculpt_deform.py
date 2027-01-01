"""A314 bounded design operations. No changes to solid, source, XY or machine state."""
from dataclasses import replace
from fractions import Fraction
from math import cos, floor, fsum, hypot, radians, sin

from .geometry import Line, Polyline, CurveChain, number, point
from .height_grid import DESIGN_Z
from .sculpt_brush import MAX_XY_MM, MIN_RAD_MM, _bounds, _f32, stroke
from .sculpt_layers import F, _sum
from .spatial_design import _id, _xyz

FIELDS = {
    "guide_raise": {"source_id","radius_mm","height_mm"},
    "guide_lower": {"source_id","radius_mm","height_mm"},
    "extrude": {"source_id","vector_xyz_mm","merge"},
    "rotate_flow": {"center_xy_mm","radius_mm","angle_deg"},
    "pull_flow": {"center_xy_mm","target_xy_mm","radius_mm"},
}


def guide_path(d, key):
    _id(key)
    visible = {l.name.casefold() for l in d.layers if l.visible}
    item = next((e for e in d.entities if e.id==key and e.layer.casefold() in visible), None)
    if item is None:
        raise ValueError("导线不存在或不在可见设计层。")
    return straight_points(item.geometry)


def straight_points(geom):
    if isinstance(geom,Line):
        pts = (geom.start,geom.end)
    elif isinstance(geom,Polyline) and all(not v.bulge for v in geom.vertices):
        pts = tuple(v.xy for v in geom.vertices)
        if geom.closed: pts += pts[:1]
    elif isinstance(geom,CurveChain) and all(not s.handles and not s.bulge for s in geom.steps):
        pts = (geom.start, *(s.end for s in geom.steps))
    else:
        raise ValueError("导动只接受真实直线或零凸度直段链；不以弦代曲线。")
    if not 2<=len(pts)<=256 or any(a==b for a,b in zip(pts,pts[1:])):
        raise ValueError("导线须为 2–256 个无退化相邻点的有向点列。")
    return pts


def _point(p):
    p=point(p)
    if max(map(abs,p))>MAX_XY_MM: raise ValueError("设计 XY 超出受支持的数值范围。")
    return p


def _radius(v):
    r=number(v)
    if not MIN_RAD_MM<=r<=MAX_XY_MM: raise ValueError("设计半径超出支持范围。")
    return r


def _extrusion(d,g,key,vector,merge):
    _id(key)
    line=next((o for o in d.spatial_objects if o.id==key and o.kind=="line"),None)
    if line is None: raise ValueError("拉伸需要工程内已有的有向三维直母线。")
    if g.z_basis!=DESIGN_Z or g.z_datum_mm!=0:
        raise ValueError("与三维直母线拼合要求明示的同一设计零基准；不会猜测来源高度。")
    if merge not in ("replace","higher","lower"): raise ValueError("请明确指定替换、取高或取低。")
    v=_xyz(vector)
    a,b=line.vertices
    if max(abs(val) for pos in (a,b,v,tuple(i+j for i,j in zip(a,v)),tuple(i+j for i,j in zip(b,v))) for val in pos)>MAX_XY_MM:
        raise ValueError("拉伸面超出本工具支持的设计坐标范围。")
    # Exact affine XY containment for the finite face; no nearest-projection or
    # epsilon bridging across edges. Sample true height only within this patch.
    ax,ay,az=map(Fraction,a)
    bx,by,bz=map(Fraction,b)
    ux,uy,uz=bx-ax,by-ay,bz-az
    vx,vy,vz=map(Fraction,v)
    det=ux*vy-uy*vx
    if not det: raise ValueError("拉伸面在 XY 上退化或竖直；不是单值高度。")
    def height(x,y,old):
        x,y=Fraction(x)-ax,Fraction(y)-ay
        u,t=(x*vy-y*vx)/det,(ux*y-uy*x)/det
        if not (0<=u<=1 and 0<=t<=1):return None
        z=float(az+u*uz+t*vz)
        return max(z,old) if merge=="higher" else min(z,old) if merge=="lower" else z
    return height,{"source_id":key,"source_endpoints_xyz_mm":line.vertices,
                   "vector_xyz_mm":v,"merge":merge}


def _basis(g, x, y):
    # Interpolate on stored world coordinates, not an assumed exact quotient;
    # local axes have strictly increasing representable positions.
    from bisect import bisect_left
    def axis(points, value):
        k=bisect_left(points,value)
        if k<len(points) and points[k]==value: return ((k,1.),)
        if k==0 or k==len(points): return ()
        t=(value-points[k-1])/(points[k]-points[k-1])
        return ((k-1,1-t),(k,t))
    wx,wy=axis(g[0],x),axis(g[1],y)
    return tuple((j*len(g[0])+i, a*b) for i,a in wx for j,b in wy if a*b>0)


def deform(d,g,r,mode,**opts):
    supplied={k for k,v in opts.items() if v is not None}
    if mode not in FIELDS or supplied!=FIELDS[mode]:
        raise ValueError("此几何雕塑操作缺少必要参数，或包含无关参数。")
    _bounds(g)
    if mode.startswith("guide_"):
        if g.pitch_xy_mm[0]!=g.pitch_xy_mm[1]:
            raise ValueError("导动需要等距 XY 网格，不自动修正步距。")
        pts=guide_path(d,opts["source_id"])
        rec,out,stats=stroke(g,r,mode.split("_")[1],pts,opts["radius_mm"],1.,opts["height_mm"])
        return rec,out,dict(stats,source_id=opts["source_id"],parameters={
            "radius_mm":stats["radius_mm"],"height_mm":stats["height_mm"],"source_id":opts["source_id"]})
    ox,oy=g.origin_xy_mm; dx,dy=g.pitch_xy_mm
    axes=(tuple(ox+i*dx for i in range(g.nx)),tuple(oy+i*dy for i in range(g.ny)))
    if mode=="extrude":
        surface,params=_extrusion(d,g,opts["source_id"],opts["vector_xyz_mm"],opts["merge"])
    else:
        cx,cy=_point(opts["center_xy_mm"]); rad=_radius(opts["radius_mm"])
        params={"center_xy_mm":(cx,cy),"radius_mm":rad}
        if mode=="rotate_flow":
            angle=number(opts["angle_deg"])
            if not -360<angle<360 or angle==0:raise ValueError("局部旋转角度须为非零且小于一周。")
            # Inverse rotate lattice queries: positive requested angle is CCW.
            c,s={90:(0.,-1.),-90:(0.,1.),180:(-1.,0.),-180:(-1.,0.)}.get(
                angle,(cos(radians(-angle)),sin(radians(-angle))))
            params["angle_deg"]=angle
        else:
            tx,ty=_point(opts["target_xy_mm"]); mx,my=tx-cx,ty-cy
            if not 0<hypot(mx,my)<rad/2:
                raise ValueError("本版局部推拉要求位移非零且小于半径之半，以免逆映射折返。")
            params["target_xy_mm"]=(tx,ty)
    data=bytearray(r.flow); changed=[]; max_delta=0.; covered=0; unreadable=0
    for row,y in enumerate(axes[1]):
        for col,x in enumerate(axes[0]):
            i=row*g.nx+col; j=i*4
            if not r.policy.allows(g,r.labels,i):continue
            old=F.unpack_from(g.elevations,j)[0];solid=F.unpack_from(r.solid,j)[0]
            if mode=="extrude":
                raw=surface(x,y,old)
                if raw is None:continue
                covered+=1; dest=_f32(raw)
                if dest==old:continue
                new_flow=_f32(dest-solid)
                if _sum(solid,new_flow)!=dest:raise ValueError("拉伸高度不能表示为基准层与流动层之和。")
            else:
                # Only read initialized, unprotected samples from the immutable
                # old flow field. Never smear protected values across an edge.
                if mode=="rotate_flow":
                    px,py=x-cx,y-cy
                    if hypot(px,py)>=rad:continue
                    u,v=cx+c*px-s*py,cy+s*px+c*py
                else:
                    q=hypot(x-tx,y-ty)/rad
                    if q>=1:continue
                    w=(1-q)**2;u,v=x-mx*w,y-my*w
                covered+=1; stencil=_basis(axes,u,v)
                if not stencil or not all(r.policy.allows(g,r.labels,k) for k,_ in stencil):
                    unreadable+=1;continue
                # Centered interpolation preserves a constant field exactly.
                k0=stencil[0][0];p0=F.unpack_from(r.flow,k0*4)[0]
                new_flow=_f32(p0+fsum((F.unpack_from(r.flow,k*4)[0]-p0)*w for k,w in stencil))
                if new_flow==F.unpack_from(r.flow,j)[0]:continue
                dest=_sum(solid,new_flow)
                if _f32(dest)!=dest: raise ValueError("变形结果无法无损和已有固化层相加。")
            if dest==old or r.policy.height_mode=="raise" and dest<old or r.policy.height_mode=="lower" and dest>old:continue
            F.pack_into(data,j,new_flow);changed.append((col,row));max_delta=max(max_delta,abs(dest-old))
    if not changed:raise ValueError("没有可变采样：请检查网格、流动层、范围、方向和保护。")
    rec=replace(r,flow=bytes(data));out=replace(g,elevations=rec.composite());xx,yy=zip(*changed)
    return rec,out,dict(parameters=params,covered_points=covered,changed_points=len(changed),
                        skipped_source_stencils=unreadable,max_change_mm=max_delta,
                        changed_cells_xy=(min(xx),min(yy),max(xx),max(yy)))
