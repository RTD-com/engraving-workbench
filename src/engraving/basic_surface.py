"""A308 design surfaces. Ordered line snapshots, exact topology predicates and
analytic revolution parameters. A revolution mesh is for display, not a B-rep.
"""
from dataclasses import dataclass, field
from decimal import Context, Decimal as D, ROUND_HALF_EVEN, localcontext
from fractions import Fraction
from .geometry import number
from .spatial_curve import rational, sub, cross, dot
from .spatial_design import Origin, SpatialObject, MAX_OBJECTS, MAX_VERTICES, MAX_FACES, _fields, _id, _xyz

MAX_EDGES=32
MAX_STEPS=256
FIELDS=("result_id","mode","source_ids","source_xyz_mm","vector","distance_mm","origin_mm",
        "start_deg","end_deg","segments")
PARAMS=FIELDS[4:]
REQUIRED={"boundary":(), "extrude":("vector","distance_mm"),
          "extrude_to_plane":("vector","origin_mm"), "ruled":(),
          "revolve":("vector","origin_mm","start_deg","end_deg","segments")}
# extrude_to_plane uses a selected second spatial line as the plane normal
# anchored at explicit origin_mm; vector is the separate extrusion direction.
PI=D("3.141592653589793238462643383279502884197169399375105820974944592307816406286")

def dec(f):
    return D(f.numerator)/D(f.denominator)

def sincos(degrees):
    # Fixed decimal precision and exact quarter turns keep save/open independent
    # of OS libm. Caller supplies rational angles and a local Decimal context.
    angle=degrees%360
    if angle%90==0:
        return ((D(0),D(1)),(D(1),D(0)),(D(0),D(-1)),(D(-1),D(0)))[int(angle//90)]
    quadrant=int(angle//90)
    x=dec(angle-quadrant*90)*PI/180
    s=ss=x
    c=cc=D(1)
    for k in range(1,52):
        ss *= -x*x/((2*k)*(2*k+1))
        cc *= -x*x/((2*k-1)*(2*k))
        s+=ss
        c+=cc
    return ((s,c),(c,-s),(-s,-c),(-c,s))[quadrant]

def orient(a,b,c):
    return (b[0]-a[0])*(c[1]-a[1])-(b[1]-a[1])*(c[0]-a[0])

def on(a,b,p):
    return orient(a,b,p)==0 and all(min(x,y)<=z<=max(x,y) for x,y,z in zip(a,b,p))

def touches(a,b,c,d):
    return (orient(a,b,c)*orient(a,b,d)<0 and orient(c,d,a)*orient(c,d,b)<0
            or on(a,b,c) or on(a,b,d) or on(c,d,a) or on(c,d,b))

def boundary(key,lines):
    if any(pair[1]!=lines[(i+1)%len(lines)][0] for i,pair in enumerate(lines)):
        raise ValueError("边界未按顺序、同方向精确闭合。")
    vs=tuple(a for a,_ in lines)
    if len(set(vs))!=len(vs):
        raise ValueError("边界重复顶点或包含多环。")
    p=tuple(map(rational,vs))
    n=cross(sub(p[1],p[0]),sub(p[2],p[0]))
    if not any(n) or any(dot(n,sub(v,p[0])) for v in p):
        raise ValueError("边界非共面或前两边共线。")
    axis=max(range(3),key=lambda i:abs(n[i]))
    uv=[(v[(axis+1)%3],v[(axis+2)%3]) for v in p]
    count=len(uv)
    for i,a in enumerate(uv):
        b=uv[(i+1)%count]
        if not orient(uv[i-1],a,b):
            raise ValueError("不隐式删改共线的边界节点。")
        for j in range(i+1,count):
            if j==i+1 or i==0 and j==count-1:
                continue
            if touches(a,b,uv[j],uv[(j+1)%count]):
                raise ValueError("边界自交或重叠。")
    twice=sum(a[0]*b[1]-a[1]*b[0] for a,b in zip(uv,uv[1:]+uv[:1]))
    sign=1 if twice>0 else -1
    left=list(range(count))
    faces=[]
    while len(left)>3:
        for k,i in enumerate(left):
            j,h=left[k-1],left[(k+1)%len(left)]
            a,b,c=uv[j],uv[i],uv[h]
            if sign*orient(a,b,c)<=0: continue
            if any(all(sign*orient(x,y,uv[o])>=0 for x,y in ((a,b),(b,c),(c,a)))
                   for o in left if o not in (j,i,h)): continue
            faces.append((j,i,h))
            left.pop(k)
            break
        else:
            raise ValueError("无法在保留边界方向的条件下构面。")
    faces.append(tuple(left))
    return SpatialObject(key,"triangle_mesh",Origin("authored"),vs,tuple(faces))

def _revolution(link):
    origin=rational(link.origin_mm)
    axis=rational(link.vector)
    aa=dot(axis,axis)
    ends=tuple(map(rational,link.source_xyz_mm[0]))
    height=[dot(sub(p,origin),axis)/aa for p in ends]
    feet=[tuple(o+h*a for o,a in zip(origin,axis)) for h in height]
    rad=[sub(p,f) for p,f in zip(ends,feet)]
    if (not any(rad[0]) and not any(rad[1]) or any(cross(*rad)) or dot(*rad)<0):
        raise ValueError("只接受与轴共面的直母线；不能贯穿轴或完全位于轴上。")
    a,b=Fraction(link.start_deg),Fraction(link.end_deg)
    arc=b-a
    count=link.segments
    if not (-360<=a<b<=360 and arc<=360 and arc/count<180):
        raise ValueError("角度应在 ±360° 内且递增、不超过一周，每一显示分段小于180°。")
    full=arc==360
    verts=[]; faces=[]; rings=[]; poles={}
    # Preserve small radius and large translation: compute using exact rational
    # geometry plus deterministic decimal trig, convert to project floats once.
    with localcontext(Context(prec=74,rounding=ROUND_HALF_EVEN)):
        length=dec(aa).sqrt()
        for j in range(count+(0 if full else 1)):
            theta=a+arc*j/count
            sn,cs=sincos(theta)
            pair=[]
            for i in range(2):
                pole=not any(rad[i])
                if pole and i in poles:
                    pair.append(poles[i]); continue
                tang=cross(axis,rad[i])
                if theta%360==0 or pole:
                    v=link.source_xyz_mm[0][i]
                else:
                    v=_xyz(tuple(float(dec(f)+dec(r)*cs+dec(t)*sn/length)
                                 for f,r,t in zip(feet[i],rad[i],tang)))
                if pole: poles[i]=len(verts)
                pair.append(len(verts))
                verts.append(v)
            rings.append(pair)
    if len(set(verts))!=len(verts):
        raise ValueError("旋转采样在工程精度下发生了意外的顶点重合。")
    for j in range(count):
        a0,b0=rings[j]
        a1,b1=rings[(j+1)%len(rings)]
        # Positive angular tangent crossed with positive profile direction:
        # ascending Z about +Z produces outward normals.
        if a0!=a1: faces.append((a0,a1,b0))
        if b0!=b1: faces.append((a1,b1,b0))
    return SpatialObject(link.result_id,"triangle_mesh",Origin("authored"),tuple(verts),tuple(faces))

@dataclass(frozen=True,slots=True)
class SurfaceRecipe:
    result_id: str
    mode: str
    source_ids: tuple
    source_xyz_mm: tuple
    vector: tuple|None=None
    distance_mm: float|None=None
    origin_mm: tuple|None=None
    start_deg: float|None=None
    end_deg: float|None=None
    segments: int|None=None
    geometry: SpatialObject=field(init=False,repr=False,compare=False)

    def __post_init__(self):
        _id(self.result_id)
        if type(self.mode) is not str or self.mode not in REQUIRED:
            raise ValueError("未知的基础曲面方式。")
        if {k for k in PARAMS if getattr(self,k) is not None}!=set(REQUIRED[self.mode]):
            raise ValueError("当前构面方式的参数缺失或包含不适用参数。")
        valid_count=range(3,MAX_EDGES+1) if self.mode=="boundary" else (
            (2,) if self.mode in ("ruled","extrude_to_plane") else (1,))
        if not isinstance(self.source_ids,(tuple,list)) or len(self.source_ids) not in valid_count:
            raise ValueError("构面来源数不符。")
        ids=tuple(_id(i) for i in self.source_ids)
        if self.result_id in ids or len(set(ids))!=len(ids):
            raise ValueError("构面来源标识重复或自指。")
        if not isinstance(self.source_xyz_mm,(tuple,list)) or len(self.source_xyz_mm)!=len(ids):
            raise ValueError("构面来源快照数不符。")
        lines=[]
        for pair in self.source_xyz_mm:
            if not isinstance(pair,(tuple,list)) or len(pair)!=2:
                raise ValueError("各来源必须是有向直线。")
            a,b=map(_xyz,pair)
            if a==b: raise ValueError("来源直线退化。")
            lines.append((a,b))
        object.__setattr__(self,"source_ids",ids)
        object.__setattr__(self,"source_xyz_mm",tuple(lines))
        for name in REQUIRED[self.mode]:
            value=getattr(self,name)
            if name in ("origin_mm","vector"): value=_xyz(value)
            elif name=="segments":
                if type(value) is not int or not 1<=value<=MAX_STEPS:
                    raise ValueError("须显式指定1到256个角分段。")
            else: value=number(value)
            object.__setattr__(self,name,value)
        if self.vector is not None and not any(self.vector): raise ValueError("方向不能为零。")
        a,b=lines[0]
        if self.mode=="boundary": obj=boundary(self.result_id,lines)
        elif self.mode=="revolve": obj=_revolution(self)
        else:
            if self.mode=="ruled":
                d,c=lines[1]
            elif self.mode=="extrude":
                if self.distance_mm==0: raise ValueError("拉伸距离不能为零。")
                with localcontext(Context(prec=74,rounding=ROUND_HALF_EVEN)):
                    v=rational(self.vector)
                    length=dec(dot(v,v)).sqrt()
                    off=tuple(dec(t)*D.from_float(self.distance_mm)/length for t in v)
                    d,c=(tuple(float(D.from_float(t)+delta) for t,delta in zip(p,off)) for p in (a,b))
            else:
                # One explicit forward ray per endpoint toward one unbounded
                # design plane. Never substitute a curved surface or finite face.
                n0,n1=map(rational,lines[1])
                normal=sub(n1,n0)
                delta=rational(self.vector); origin=rational(self.origin_mm)
                denom=dot(normal,delta)
                if denom==0: raise ValueError("射线与终止平面平行。")
                out=[]
                for p in map(rational,(a,b)):
                    t=dot(normal,sub(origin,p))/denom
                    if t<=0: raise ValueError("端点接触或越过终止平面，不能生成完整非退化面。")
                    out.append(tuple(float(x+t*y) for x,y in zip(p,delta)))
                d,c=out
            obj=SpatialObject(self.result_id,"bilinear_patch",Origin("authored"),(a,b,c,d))
        object.__setattr__(self,"geometry",obj)

    def wire(self):
        return {k:getattr(self,k) for k in FIELDS}

    @classmethod
    def read(cls,row):
        _fields(row,FIELDS)
        return cls(**row)

    def dependencies(self,objects):
        by={o.id:o for o in objects}
        return {i:"missing" if i not in by else
                "unchanged" if by[i].kind=="line" and by[i].vertices==v else "changed"
                for i,v in zip(self.source_ids,self.source_xyz_mm)}

def validate_surfaces(drawing):
    from .free_surface import FreeSurface
    from .surface_repair import SurfaceRepair
    links=drawing.surface_recipes
    if type(links) is not tuple or len(links)>MAX_OBJECTS: raise ValueError("基础曲面记录超限。")
    by={o.id:o for o in drawing.spatial_objects}
    seen=set()
    for r in links:
        if type(r) not in (SurfaceRecipe,FreeSurface,SurfaceRepair) or r.result_id in seen or by.get(r.result_id)!=r.geometry:
            raise ValueError("基础曲面来源快照与保存结果不符、缺失或重复。")
        seen.add(r.result_id)


def evaluate(r,u,v):
    """u along the directed source; v across the patch or along the angular interval."""
    u,v=map(lambda x:Fraction(number(x)),(u,v))
    if not (0<=u<=1 and 0<=v<=1): raise ValueError("u、v 均须在 0 到 1 之间。")
    from .free_surface import FreeSurface
    from .surface_repair import SurfaceRepair
    if type(r) in (FreeSurface,SurfaceRepair): return r.point(u,v)
    if r.mode=="boundary": raise ValueError("任意单环平面没有本命令定义的矩形 UV 域。")
    if r.mode!="revolve":
        a,b,c,d=map(rational,r.geometry.vertices)
        return _xyz(tuple(float((1-v)*((1-u)*w+u*x)+v*((1-u)*z+u*y))
                          for w,x,y,z in zip(a,b,c,d)))
    a,b=map(rational,r.source_xyz_mm[0])
    point=tuple(x+(y-x)*u for x,y in zip(a,b))
    org,axis=map(rational,(r.origin_mm,r.vector))
    aa=dot(axis,axis)
    h=dot(sub(point,org),axis)/aa
    foot=tuple(o+h*t for o,t in zip(org,axis))
    rad=sub(point,foot)
    angle=Fraction(r.start_deg)+v*(Fraction(r.end_deg)-Fraction(r.start_deg))
    if angle%360==0 or not any(rad): return _xyz(tuple(map(float,point)))
    with localcontext(Context(prec=74,rounding=ROUND_HALF_EVEN)):
        sn,cs=sincos(angle)
        length=dec(aa).sqrt()
        return _xyz(tuple(float(dec(f)+dec(k)*cs+dec(t)*sn/length)
                          for f,k,t in zip(foot,rad,cross(axis,rad))))

def read_surfaces(rows,*,advanced=False,repairs=False):
    from .surface_repair import REQUIRED as REPAIR, SurfaceRepair
    from .free_surface import FreeSurface, REQUIRED as FREE
    if type(rows) is not list or not 1<=len(rows)<=MAX_OBJECTS: raise ValueError("基础曲面记录数无效。")
    # Never materialize thousands of high-resolution recipes before rejecting
    # their aggregate size. For a pole, n+1 vertices and n faces are the
    # minimum; validate the actual cumulative totals incrementally too.
    out=[]; nv=nf=0
    for row in rows:
        if type(row) is not dict or type(row.get("mode")) is not str:
            raise ValueError("曲面记录类型无效。")
        free=row["mode"] in FREE
        if free and not advanced: raise ValueError("自由曲面只接受 v38 原生工程。")
        repair=row['mode'] in REPAIR
        if repair and not repairs: raise ValueError('曲面修补需要 v39 原生工程。')
        if not (free or repair): _fields(row,FIELDS)
        if free and row["mode"] in ("skin","pipe"):
            n=row.get("segments"); ids=row.get("source_ids")
            if type(n) is not int or not 2<=n<=64 or type(ids) is not list or not 1<=len(ids)<=16:
                raise ValueError("自由曲面分段或来源数无效。")
            spans=n*(len(ids)-1) if row["mode"]=="skin" else n
            if nv+2*(spans+(row["mode"]=="skin"))>MAX_VERTICES or nf+2*spans>MAX_FACES:
                raise ValueError("自由曲面累计采样数超限。")
        if row["mode"]=="revolve":
            n=row["segments"]
            if type(n) is not int or not 1<=n<=MAX_STEPS or nv+n+1>MAX_VERTICES or nf+n>MAX_FACES:
                raise ValueError("旋转曲面采样数超限。")
        if repair and row['mode'] in ('round_corner','stitch_edges'):
            n=row.get('segments')
            if type(n) is not int or not 2<=n<=64 or nv+2*(n+1)>MAX_VERTICES or nf+2*n>MAX_FACES:
                raise ValueError('修补面累计显示量超限。')
        r=SurfaceRepair.read(row) if repair else FreeSurface.read(row) if free else SurfaceRecipe.read(row)
        nv+=len(r.geometry.vertices);nf+=len(r.geometry.faces)
        if nv>MAX_VERTICES or nf>MAX_FACES: raise ValueError("基础曲面累计几何量超限。")
        out.append(r)
    return tuple(out)
