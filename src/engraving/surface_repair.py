"""Bounded design-surface edits. Inputs are historical, ordered quad snapshots.
Never heal, weld or overwrite a source. Metric lengths refer to design mm.
"""
from dataclasses import dataclass, field
from decimal import Context, Decimal as D, ROUND_HALF_EVEN, localcontext
from fractions import Fraction as F

from .basic_surface import boundary, dec, sincos
from .free_surface import add, bez, bilinear, mix, mul, xyz
from .geometry import number
from .spatial_curve import cross, dot, rational, sub
from .spatial_design import Origin, SpatialObject, _fields, _id, _xyz

REQUIRED = {"combine_faces": (), "extend_edge": ("edges", "distance_mm"),
            "fair_patch": ("distance_mm",), "clip_plane": ("origin_mm", "vector"),
            "round_corner": ("edges", "distance_mm", "segments"),
            "stitch_edges": ("edges", "segments")}
FIELDS = ("result_id", "mode", "source_ids", "source_xyz_mm",
          "edges", "distance_mm", "origin_mm", "vector", "segments")

def planar(p):
    a,b,c,d=p
    if dot(cross(sub(b,a),sub(d,a)),sub(c,a)):
        raise ValueError("需要共面四角片，不能把显示三角片当成原面。")

def rotate(p, i):
    return p[i:] + p[:i]

def rectangle(p):
    planar(p)
    a,b,c,d=p
    side,inside=sub(b,a),sub(d,a)
    if add(b,inside)!=c or dot(side,inside):
        raise ValueError("这里只支持边正交的矩形面片。")
    return inside

def metric(p, direction, distance):
    with localcontext(Context(prec=74,rounding=ROUND_HALF_EVEN)):
        length=dec(dot(direction,direction)).sqrt()
        return _xyz(tuple(float(dec(x)+dec(y)*dec(distance)/length) for x,y in zip(p,direction)))

def quad(key, vertices):
    return SpatialObject(key,"bilinear_patch",Origin("authored"),tuple(vertices))

def polygon(key, points):
    pts=[xyz(p) for p in points]
    # The keep-side decision is exact. Do not emit rounded intersections on
    # a different plane (or the wrong side of the clip).
    if any(rational(q)!=p for p,q in zip(points,pts)):
        raise ValueError("裁剪交点不能在当前工程精度下精确表示。")
    return boundary(key,list(zip(pts,pts[1:]+pts[:1])))

def unit_fraction(v):
    # Used only inside a private fixed decimal context.
    n=dec(dot(v,v)).sqrt()
    return tuple(dec(a)/n for a in v)

def strip_point(r,u,v):
    p,q=(rotate(tuple(map(rational,z)),e) for z,e in zip(r.source_xyz_mm,r.edges))
    a,b,c,d=p; t,s,h,k=q
    # Directed first rim a->b; second rim is t->s and is traversed s->t.
    span=sub(b,a)
    if sub(t,s)!=span:
        raise ValueError("两边必须等长、平行且按面绕序反向；请核对选边。")
    side1,side2=rectangle(p),sub(h,s)
    rectangle(q)
    base=mix(a,b,u)
    other=mix(s,t,u)
    gap=sub(s,a)
    if r.mode=="round_corner":
        radius=F(r.distance_mm)
        if any(gap) or dot(side1,side2) or any(radius**2>=dot(vv,vv) for vv in (side1,side2)):
            raise ValueError("圆角仅支持共边正交矩形，正半径必须小于两侧可用宽度。")
        with localcontext(Context(prec=74,rounding=ROUND_HALF_EVEN)):
            f,g=unit_fraction(side1),unit_fraction(side2)
            sn,cs=sincos(v*90)
            return _xyz(tuple(float(dec(x)+dec(radius)*((1-sn)*i+(1-cs)*j))
                              for x,i,j in zip(base,f,g)))
    # Cubic end tangents follow the extension of the first patch and the
    # interior of the second. Every cross-section is a translation of this
    # curve. Positive projections of all three control edges onto gap imply
    # strict monotonicity and rule out interior cusps and folds.
    leaving=mul(side1,-1)
    if not any(gap) or dot(gap,span) or min(dot(leaving,gap),dot(side2,gap))<=0:
        raise ValueError("接缝须分离且与边向垂直；两端切向必须朝向间隙。")
    first=mul(leaving,dot(leaving,gap)/(3*dot(leaving,leaving)))
    last=mul(side2,dot(side2,gap)/(3*dot(side2,side2)))
    return xyz(bez((base,add(base,first),sub(other,last),other),v))

def strip(r):
    n=r.segments
    vs=tuple(strip_point(r,u,F(j,n)) for j in range(n+1) for u in (0,1))
    if len(set(vs))!=len(vs): raise ValueError("接缝采样点在工程精度下合并。")
    span=sub(rational(vs[1]),rational(vs[0]))
    chord=sub(rational(vs[-2]),rational(vs[0]))
    ref=cross(chord,span)
    # Both turning angles are inside one quadrant or a strictly progressing
    # Hermite cross-section; rounded display triangles may not flip or flatten.
    progress=cross(span,ref)
    if any(dot(sub(rational(vs[j+2]),rational(vs[j])),progress)<=0 for j in range(2*n)):
        raise ValueError("舍入后的显示截面发生折返或停滞。")
    if r.mode=="round_corner":
        p=rotate(r.source_xyz_mm[0],r.edges[0])
        q=rotate(r.source_xyz_mm[1],r.edges[1])
        if vs[0] in (p[0],p[3]) or vs[1] in (p[1],p[2]) or vs[-2] in (q[1],q[2]) or vs[-1] in (q[0],q[3]):
            raise ValueError("圆角相切线在工程精度下与原边合并。")
    faces=tuple(tri for j in range(0,2*n,2) for tri in ((j,j+2,j+3),(j,j+3,j+1)))
    return SpatialObject(r.result_id,"triangle_mesh",Origin("authored"),vs,faces)

def build(r):
    rows=[tuple(map(rational,row)) for row in r.source_xyz_mm]
    p=rows[0];key=r.result_id
    if r.mode=="combine_faces":
        for row in rows: planar(row)
        vs=[v for row in r.source_xyz_mm for v in row]
        # Keep component order and independent vertices (even at contact).
        fs=[tri for i in range(0,len(vs),4) for tri in ((i,i+1,i+2),(i,i+2,i+3))]
        return SpatialObject(key,"triangle_mesh",Origin("authored"),vs,fs)
    if r.mode=="extend_edge":
        i=r.edges[0]; a,b,c,d=rotate(p,i)
        inward=rectangle((a,b,c,d))
        new_a,new_b=(metric(v,inward,-F(r.distance_mm)) for v in (a,b))
        if rational(new_a)==a or rational(new_b)==b: raise ValueError("延伸量在工程精度下消失。")
        vs=list(r.source_xyz_mm[0])
        vs[i],vs[(i+1)%4]=new_a,new_b
        return quad(key,vs)
    if r.mode=="fair_patch":
        a,b,c,d=p
        if not dot(cross(sub(b,a),sub(d,a)),sub(c,a)):
            raise ValueError("原片已共面；不对平面做外形修饰。")
        twist=mul(add(sub(a,b),sub(c,d)),F(1,4))
        limit=F(r.distance_mm)**2
        factor=F(1)
        while factor**2*dot(twist,twist)>limit: factor/=2
        new=[xyz(add(v,mul(twist,factor*sign))) for v,sign in zip(p,(-1,1,-1,1))]
        move=[sub(rational(q),v) for q,v in zip(new,p)]
        if any(not any(delta) or dot(delta,delta)>limit for delta in move):
            raise ValueError("工程精度下无法实现严格的最大偏差。")
        out=quad(key,new)
        anew,bnew,cnew,dnew=map(rational,out.vertices)
        reduced=mul(add(sub(anew,bnew),sub(cnew,dnew)),F(1,4))
        if dot(reduced,reduced)>=dot(twist,twist): raise ValueError("未能减小四角片扭曲项。")
        return out
    if r.mode=="clip_plane":
        planar(p)
        n,origin=rational(r.vector),rational(r.origin_mm)
        ds=[dot(n,sub(v,origin)) for v in p]
        if min(ds)>=0 or max(ds)<=0:
            raise ValueError("裁剪平面未切穿面片内部；不生成空面、原面副本或孤边。")
        kept=[]
        for i,a in enumerate(p):
            b=p[(i+1)%4]; ta,tb=ds[i],ds[(i+1)%4]
            if ta>=0: kept.append(a)
            if ta*tb<0: kept.append(mix(a,b,ta/(ta-tb)))
        return polygon(key,kept)
    return strip(r)

@dataclass(frozen=True,slots=True)
class SurfaceRepair:
    result_id:str
    mode:str
    source_ids:tuple
    source_xyz_mm:tuple
    edges:tuple|None=None
    distance_mm:float|None=None
    origin_mm:tuple|None=None
    vector:tuple|None=None
    segments:int|None=None
    geometry:SpatialObject=field(init=False,repr=False,compare=False)

    def __post_init__(self):
        def put(k,v): object.__setattr__(self,k,v)
        _id(self.result_id)
        if type(self.mode) is not str or self.mode not in REQUIRED: raise ValueError("未知的面修补方式。")
        if {k for k in FIELDS[4:] if getattr(self,k) is not None}!=set(REQUIRED[self.mode]):
            raise ValueError("面修补参数缺失或不适用。")
        count=(range(2,17) if self.mode=="combine_faces" else
               (2,) if self.mode in ("round_corner","stitch_edges") else (1,))
        if not isinstance(self.source_ids,(list,tuple)) or len(self.source_ids) not in count:
            raise ValueError("面修补来源数不符。")
        ids=tuple(map(_id,self.source_ids))
        if self.result_id in ids or len(set(ids))!=len(ids): raise ValueError("面片来源重复或自指。")
        if not isinstance(self.source_xyz_mm,(list,tuple)) or len(self.source_xyz_mm)!=len(ids):
            raise ValueError("面片来源快照不完整。")
        vs=tuple(SpatialObject(i,"bilinear_patch",Origin("authored"),row).vertices
                 for i,row in zip(ids,self.source_xyz_mm))
        put("source_ids",ids); put("source_xyz_mm",vs)
        if self.edges is not None:
            if not isinstance(self.edges,(tuple,list)) or len(self.edges)!=len(ids) or any(
                    type(i) is not int or not 0<=i<4 for i in self.edges):
                raise ValueError("为每张来源面指定一个 0–3 的有向边号。")
            put("edges",tuple(self.edges))
        for k in ("vector","origin_mm"):
            if getattr(self,k) is not None: put(k,_xyz(getattr(self,k)))
        if self.vector is not None and not any(self.vector): raise ValueError("保留侧法向不能为零。")
        if self.distance_mm is not None:
            put("distance_mm",number(self.distance_mm))
            if self.distance_mm<=0: raise ValueError("长度、半径或偏差上限必须为正。")
        if self.segments is not None and (type(self.segments) is not int or not 2<=self.segments<=64):
            raise ValueError("接缝显示段数须为 2–64。")
        put("geometry",build(self))

    def wire(self): return {k:getattr(self,k) for k in FIELDS}
    @classmethod
    def read(cls,row):
        _fields(row,FIELDS)
        return cls(**row)
    def dependencies(self,objects):
        by={o.id:o for o in objects}
        return {k:"missing" if k not in by else "unchanged" if
                (by[k].kind,by[k].vertices)==("bilinear_patch",v) else "changed"
                for k,v in zip(self.source_ids,self.source_xyz_mm)}
    def point(self,u,v):
        if self.mode in ("round_corner","stitch_edges"): return strip_point(self,u,v)
        if self.geometry.kind=="bilinear_patch": return bilinear(self.geometry.vertices,u,v)
        raise ValueError("组合与裁剪的有限区域没有单一矩形 UV 域。")
