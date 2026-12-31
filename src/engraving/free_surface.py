"""Independent bounded A309 design-surface constructions, in project millimetres.

Persist original source snapshots (not the direction-corrected copies). All
parameters are explicit. Only the triangle mesh is sampled, not the evaluator.
"""
from dataclasses import dataclass, field
from decimal import Context, Decimal as D, ROUND_HALF_EVEN, localcontext
from fractions import Fraction as F
from .basic_surface import dec, sincos
from .geometry import number
from .spatial_curve import rational, sub, cross, dot
from .spatial_design import Origin, SpatialObject, _id, _xyz, _fields

REQUIRED={"skin":("vector","segments"),"network":(), "single_rail":(), "dual_rail":(),
          "pipe":("vector","distance_mm","segments"),"offset":("distance_mm",),
          "corner_offset":("offsets_mm",)}
FIELDS=("result_id","mode","source_ids","source_xyz_mm","reverse_ids",
        "vector","distance_mm","segments","offsets_mm")
COUNTS={"skin":range(3,17),"network":(4,),"single_rail":(2,),"dual_rail":(3,),
        "pipe":(1,),"offset":(1,),"corner_offset":(1,)}
OFFSET=("offset","corner_offset")

def add(a,b): return tuple(x+y for x,y in zip(a,b))
def mul(a,t): return tuple(x*t for x in a)
def mix(a,b,t): return add(a,mul(sub(b,a),t))
def xyz(a): return _xyz(tuple(map(float,a)))
def bilinear(points,u,v):
    a,b,c,d=map(rational,points)
    return xyz(mix(mix(a,b,u),mix(d,c,u),v))

def controls(rows):
    """Interpolatory cubic Hermite (uniform stations; one-sided end slopes)."""
    tangents=[sub(rows[1],rows[0])]
    tangents.extend(mul(sub(b,a),F(1,2)) for a,b in zip(rows,rows[2:]))
    tangents.append(sub(rows[-1],rows[-2]))
    return tuple((a,add(a,mul(s,F(1,3))),sub(b,mul(t,F(1,3))),b)
                 for a,b,s,t in zip(rows,rows[1:],tangents,tangents[1:]))

def bez(q,t):
    while len(q)>1: q=tuple(mix(a,b,t) for a,b in zip(q,q[1:]))
    return q[0]

def skin_controls(r):
    a,b=zip(*[(rational(a),rational(b)) for a,b in r.oriented])
    axis=rational(r.vector)
    side=sub(b[0],a[0])
    if dot(axis,side)!=0: raise ValueError("站向必须垂直截线；不猜测截面对应。")
    pitch=dot(axis,sub(a[1],a[0]))
    if pitch<=0 or any(dot(axis,sub(y,x))!=pitch for x,y in zip(a,a[1:])):
        raise ValueError("只支持按显式站向等距递增的截线。")
    if any(any(cross(sub(y,x),side)) or dot(sub(y,x),side)<=0 for x,y in zip(a,b)):
        raise ValueError("只支持已对齐的平行直截线；若端点相反请显式翻转该线。")
    # Each cross-section has a strictly positive width over the whole span,
    # not just the displayed stations: all four Bernstein controls are positive.
    pairs=tuple(zip(controls(a),controls(b)))
    if any(dot(sub(y,x),side)<=0 for left,right in pairs for x,y in zip(left,right)):
        raise ValueError("不能证明截面间保持正宽度，拒绝可能折返的蒙皮。")
    return pairs

def skin_point(pairs,u,v):
    x=v*len(pairs); i=min(int(x),len(pairs)-1)
    a,b=pairs[i]
    return xyz(mix(bez(a,x-i),bez(b,x-i),u))

def build_skin(r):
    pairs=skin_controls(r)
    n=len(pairs)*r.segments
    verts=[skin_point(pairs,u,F(j,n)) for j in range(n+1) for u in (0,1)]
    if len(set(verts))!=len(verts): raise ValueError("蒙皮采样在工程精度下合并。")
    side=sub(rational(verts[1]),rational(verts[0]))
    axis=rational(r.vector)
    normal=cross(side,axis)
    faces=[]
    for j in range(0,2*n,2):
        for tri in ((j,j+1,j+3),(j,j+3,j+2)):
            a,b,c=(rational(verts[i]) for i in tri)
            if dot(cross(sub(b,a),sub(c,a)),normal)<=0:
                raise ValueError("网格在工程精度下折返。")
            faces.append(tri)
    return SpatialObject(r.result_id,"triangle_mesh",Origin("authored"),verts,faces)

def pipe_basis(r):
    a,b=map(rational,r.oriented[0])
    axis=sub(b,a); e=rational(r.vector)
    if dot(e,axis)!=0: raise ValueError("接缝方向必须垂直中心线。")
    return a,b,e,cross(axis,e)

def pipe_point(r,basis,u,v):
    a,b,e,f=basis
    with localcontext(Context(prec=74,rounding=ROUND_HALF_EVEN)):
        le,lf=dec(dot(e,e)).sqrt(),dec(dot(f,f)).sqrt()
        sn,cs=sincos(F(u)*360)
        radius=D.from_float(r.distance_mm)
        center=mix(a,b,v)
        return _xyz(tuple(float(dec(z)+radius*(dec(x)*cs/le+dec(y)*sn/lf))
                          for z,x,y in zip(center,e,f)))

def build_pipe(r):
    if r.distance_mm<=0: raise ValueError("半径必须为正毫米数。")
    basis=pipe_basis(r); n=r.segments
    verts=[pipe_point(r,basis,F(i,n),v) for v in (0,1) for i in range(n)]
    if len(set(verts))!=2*n: raise ValueError("管面顶点在工程精度下合并。")
    faces=[]
    for i in range(n):
        j=(i+1)%n
        faces.extend(((i,j,j+n),(i,j+n,i+n)))
    return SpatialObject(r.result_id,"triangle_mesh",Origin("authored"),verts,faces)

def offset(r):
    pts=tuple(map(rational,r.oriented[0]))
    # Validate the input patch independently, not only its offset result.
    SpatialObject("base","bilinear_patch",Origin("authored"),r.oriented[0])
    a,b,c,d=pts
    normal=cross(sub(b,a),sub(d,a))
    if not any(normal) or dot(sub(c,a),normal):
        raise ValueError("只支持有向共面四角面片的法向等距；不猜测一般曲面法向。")
    ds=(r.distance_mm,)*4 if r.mode=="offset" else r.offsets_mm
    if not any(ds): raise ValueError("至少一个偏移量须非零。")
    with localcontext(Context(prec=74,rounding=ROUND_HALF_EVEN)):
        norm=dec(dot(normal,normal)).sqrt()
        out=[_xyz(tuple(float(dec(k)+D.from_float(h)*dec(n)/norm) for k,n in zip(p,normal)))
             for p,h in zip(pts,ds)]
    if any(h and q==xyz(p) for p,q,h in zip(pts,out,ds)):
        raise ValueError("非零偏移在工程精度下消失。")
    return out

def patch(r):
    src=r.oriented
    if r.mode in OFFSET: verts=offset(r)
    elif r.mode=="single_rail":
        (a,b),(p,q)=src
        if a!=p: raise ValueError("单轨起点必须精确搭在截线起点；不自动移动。")
        c=xyz(add(rational(b),sub(rational(q),rational(p))))
        verts=(a,b,c,q)
    elif r.mode=="dual_rail":
        (a,b),(p,d),(q,c)=src
        if (a,b)!=(p,q): raise ValueError("双轨起点必须依次与有向截线两端吻合。")
        verts=(a,b,c,d)
    else:
        (a,b),(d,c),(p,s),(q,t)=src
        if (a,b,c,d)!=(p,q,t,s):
            raise ValueError("仅支持 2×2 直线边界网；须按 U0、U1、V0、V1 对齐交点。")
        verts=(a,b,c,d)
    if r.mode in ("network","dual_rail"):
        a,b,c,d=map(rational,verts)
        if dot(sub(b,a),sub(c,d))<=0 or dot(sub(d,a),sub(c,b))<=0:
            raise ValueError("相对边方向发生直角或更大扭转；拒绝猜测截面对应。")
    return SpatialObject(r.result_id,"bilinear_patch",Origin("authored"),verts)

@dataclass(frozen=True,slots=True)
class FreeSurface:
    result_id:str
    mode:str
    source_ids:tuple
    source_xyz_mm:tuple
    reverse_ids:tuple=()
    vector:tuple|None=None
    distance_mm:float|None=None
    segments:int|None=None
    offsets_mm:tuple|None=None
    geometry:SpatialObject=field(init=False,repr=False,compare=False)

    def __post_init__(self):
        _id(self.result_id)
        if type(self.mode) is not str or self.mode not in REQUIRED: raise ValueError("未知自由曲面。")
        if {k for k in FIELDS[5:] if getattr(self,k) is not None}!=set(REQUIRED[self.mode]):
            raise ValueError("参数缺失或与构造方式不符。")
        if not isinstance(self.source_ids,(list,tuple)) or len(self.source_ids) not in COUNTS[self.mode]:
            raise ValueError("有序输入数量不符。")
        ids=tuple(map(_id,self.source_ids))
        if self.result_id in ids or len(set(ids))!=len(ids): raise ValueError("来源重复或自指。")
        if not isinstance(self.reverse_ids,(list,tuple)) or len(self.reverse_ids)>len(ids):
            raise ValueError("翻转表无效。")
        rev=tuple(map(_id,self.reverse_ids))
        if len(set(rev))!=len(rev) or set(rev)-set(ids) or self.mode in OFFSET and rev:
            raise ValueError("只可翻转已选直线一次；面片须使用有符号偏移。")
        def put(k,v): object.__setattr__(self,k,v)
        put("source_ids",ids); put("reverse_ids",rev)
        if not isinstance(self.source_xyz_mm,(list,tuple)) or len(self.source_xyz_mm)!=len(ids):
            raise ValueError("几何快照数与来源不符。")
        rows=[]
        for row in self.source_xyz_mm:
            if not isinstance(row,(tuple,list)) or len(row)!=(4 if self.mode in OFFSET else 2):
                raise ValueError("来源类型不符。")
            pts=tuple(map(_xyz,row))
            if len(set(pts))!=len(pts): raise ValueError("来源已退化。")
            rows.append(pts)
        put("source_xyz_mm",tuple(rows))
        if self.vector is not None:
            put("vector",_xyz(self.vector))
            if not any(self.vector): raise ValueError("需指定非零方向。")
        if self.distance_mm is not None: put("distance_mm",number(self.distance_mm))
        if self.offsets_mm is not None:
            if not isinstance(self.offsets_mm,(tuple,list)) or len(self.offsets_mm)!=4:
                raise ValueError("按 p00,p10,p11,p01 给出四个有符号距离。")
            put("offsets_mm",tuple(number(x) for x in self.offsets_mm))
        if self.segments is not None and (type(self.segments) is not int or not
                (3 if self.mode=="pipe" else 2)<=self.segments<=64):
            raise ValueError("截线每跨 2–64 段；管周 3–64 段。")
        obj=(build_skin(self) if self.mode=="skin" else build_pipe(self) if self.mode=="pipe" else patch(self))
        put("geometry",obj)

    @property
    def oriented(self):
        return tuple(row[::-1] if k in self.reverse_ids else row for k,row in zip(self.source_ids,self.source_xyz_mm))

    def wire(self): return {k:getattr(self,k) for k in FIELDS}

    @classmethod
    def read(cls,row):
        _fields(row,FIELDS)
        return cls(**row)

    def dependencies(self,objects):
        kind="bilinear_patch" if self.mode in OFFSET else "line"
        by={o.id:o for o in objects}
        return {k:"missing" if k not in by else "unchanged" if
                (by[k].kind,by[k].vertices)==(kind,vs) else "changed"
                for k,vs in zip(self.source_ids,self.source_xyz_mm)}

    def point(self,u,v):
        if self.mode=="skin": return skin_point(skin_controls(self),u,v)
        if self.mode=="pipe": return pipe_point(self,pipe_basis(self),u,v)
        return bilinear(self.geometry.vertices,u,v)
