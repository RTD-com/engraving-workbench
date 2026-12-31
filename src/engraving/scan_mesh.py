"""Bounded design-space triangle exchange and indexed topology. Pure functions; no CAD or machine I/O."""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from fractions import Fraction
from hashlib import sha256
from math import isfinite
import re

from .geometry import number
from .spatial_design import Origin, SpatialObject, _fields, _id

MAX_TEXT = 262144
MAX_VERTS, MAX_TRIS = 4096, 4096
UNITS = {"mm": 1, "cm": 10, "m": 1000, "in": Fraction(127, 5)}
MODES = ("import_obj", "weld_exact", "subdivide", "cap_triangle", "rect_grid")
LIMIT = 32   # report samples, never used to truncate geometry
TOKEN = re.compile(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?\Z")


def _bounded(obj):
    if (type(obj) is not SpatialObject or obj.kind != "triangle_mesh"
            or len(obj.vertices)>MAX_VERTS or len(obj.faces)>MAX_TRIS):
        raise ValueError("请选择有界的三角网格（最多各 4096 个顶点和三角面）。")
    return obj


def _coord(token, scale):
    if len(token)>64 or not TOKEN.fullmatch(token):
        raise ValueError("OBJ 坐标不是有限十进制数。")
    try:
        value=Decimal(token)
    except InvalidOperation as exc:
        raise ValueError("OBJ 坐标指数超出可表示范围。") from exc
    if value and not -330 <= value.adjusted() <= 308:
        raise ValueError("OBJ 坐标超出可表示范围。")
    if not value:
        return 0.
    q=Fraction(value)*scale
    v=float(q)
    if not isfinite(v) or (v==0 and q):
        raise ValueError("单位转换后坐标溢出或下溢。")
    return v


def read_obj(content, unit, object_id):
    if type(content) is not str or len(content)>MAX_TEXT or unit not in UNITS:
        raise ValueError("须明确 OBJ 源单位并提供受限文本。")
    raw=content.encode("utf-8")
    if len(raw)>MAX_TEXT: raise ValueError("OBJ 字节超限。")
    vs,fs=[],[]
    for n,line in enumerate(content.splitlines(),1):
        fields=line.partition("#")[0].split()
        if not fields: continue
        if fields[0]=="v" and len(fields)==4 and len(vs)<MAX_VERTS:
            vs.append(tuple(_coord(t,UNITS[unit]) for t in fields[1:]))
        elif fields[0]=="f" and len(fields)==4 and len(fs)<MAX_TRIS and all(
                re.fullmatch(r"[1-9][0-9]{0,4}",t) and int(t)<=len(vs) for t in fields[1:]):
            fs.append(tuple(int(t)-1 for t in fields[1:]))
        else:
            raise ValueError(f"OBJ 第 {n} 行不支持、索引无效或计数超限；仅接受 v 和正向编号三角 f。")
    digest=sha256(raw).hexdigest()
    return SpatialObject(object_id,"triangle_mesh",Origin("imported",import_id=digest),vs,fs)


def obj_text(obj):
    _bounded(obj)
    s="# Workbench design XYZ; unit mm; triangles only\n"
    s+="".join("v "+" ".join(repr(x) for x in p)+"\n" for p in obj.vertices)
    s+="".join("f "+" ".join(str(i+1) for i in f)+"\n" for f in obj.faces)
    if len(s.encode("ascii"))>MAX_TEXT: raise ValueError("交换文本超过本工作台可回读的上限。")
    return s


def topology(obj):
    """Indexed edges, oriented boundary loops and disconnected vertex links. No inference of missing material."""
    uses,links=defaultdict(list),defaultdict(list)
    for a,b,c in _bounded(obj).faces:
        for i,j,k in ((a,b,c),(b,c,a),(c,a,b)):
            uses[min(i,j),max(i,j)].append((i,j))
            links[i].append((j,k))
    nonman=sorted(e for e,u in uses.items() if len(u)>2)
    opposed=sorted(e for e,u in uses.items() if len(u)==2 and u[0]==u[1])
    boundaries=sorted(u[0] for u in uses.values() if len(u)==1)
    graph=defaultdict(set)
    directed=set(boundaries)
    for a,b in boundaries: graph[a].add(b);graph[b].add(a)
    unseen=set(graph);loops=[];ambiguous=0
    while unseen:
        start=next(iter(unseen));stack=[start];unseen.remove(start);component=[]
        while stack:
            v=stack.pop();component.append(v)
            for w in graph[v]:
                if w in unseen: unseen.remove(w);stack.append(w)
        if any(len(graph[v])!=2 or sum((v,w) in directed for w in graph[v])!=1 for v in component):
            ambiguous+=1;continue
        v=min(component);seq=[v]
        while True:
            v=next(w for w in graph[v] if (v,w) in directed)
            if v==seq[0]: break
            seq.append(v)
        loops.append(tuple(seq))
    pinches=[]
    for v,pairs in links.items():
        ring=defaultdict(set)
        for a,b in pairs: ring[a].add(b);ring[b].add(a)
        todo=set(ring);stack=[todo.pop()]
        while stack:
            for w in ring[stack.pop()]:
                if w in todo: todo.remove(w);stack.append(w)
        if todo: pinches.append(v)
    return uses,sorted(loops),ambiguous,nonman,opposed,sorted(pinches)


def _value(q):
    try:
        v=float(q)
    except OverflowError:
        return None
    return v if isfinite(v) and (v or not q) else None


def section(obj,z):
    # Skip ambiguous vertex/coplanar sections rather than silently dropping contacts.
    h=Fraction(number(z));parts=[];count=0
    for face in obj.faces:
        p=[obj.vertices[i] for i in face]
        if any(Fraction(v[2])==h for v in p):
            return {"status":"touches_vertex_or_coplanar","segments_mm":None}
        pts=[]
        for a,b in zip(p,p[1:]+p[:1]):
            if (a[2]<h)!=(b[2]<h):
                t=(h-Fraction(a[2]))/(Fraction(b[2])-Fraction(a[2]))
                pts.append(tuple(_value(Fraction(x)+t*(Fraction(y)-Fraction(x))) for x,y in zip(a,b)))
        if pts:
            if any(x is None for v in pts for x in v):
                return {"status":"unrepresentable","segments_mm":None}
            count+=1
            if len(parts)<LIMIT: parts.append(pts)
    return {"status":"triangle_intersections","segment_count":count,"segments_mm":parts,"truncated":count>LIMIT}


def inspect(obj,section_z_mm=None):
    uses,loops,ambiguous,nonman,opposed,pinches=topology(obj)
    volume=None
    if not any((loops,ambiguous,nonman,opposed,pinches)):
        # Signed tetrahedra relative to an existing vertex. May include self-intersection
        # and nested components; never label this physical/material volume.
        ref=obj.vertices[0];v=[tuple(Fraction(x)-Fraction(y) for x,y in zip(p,ref)) for p in obj.vertices]
        total=0
        for i,j,k in obj.faces:
            a,b,c=v[i],v[j],v[k]
            total+=sum(a[l]*(b[(l+1)%3]*c[(l+2)%3]-b[(l+2)%3]*c[(l+1)%3]) for l in range(3))
        volume=_value(total/6)
    return {"object_id":obj.id,"vertices":len(obj.vertices),"triangles":len(obj.faces),"unit":"mm",
            "bounds_mm":[[f(p[i] for p in obj.vertices) for i in range(3)] for f in (min,max)],
            "boundary_edge_count":sum(len(u)==1 for u in uses.values()),"boundary_loop_count":len(loops),
            "boundary_loop_samples":[{"size":len(l),"vertex_indices":l[:LIMIT]} for l in loops[:LIMIT]],
            "ambiguous_boundary_components":ambiguous,"nonmanifold_edge_count":len(nonman),
            "nonmanifold_edges_sample":nonman[:LIMIT],"same_direction_edge_count":len(opposed),
            "pinched_vertex_count":len(pinches),"algebraic_volume_mm3":volume,"physical_volume_verified":False,
            "z_section_mm":section_z_mm,"section":None if section_z_mm is None else section(obj,section_z_mm)}


def _rect_grid(obj,key,cells):
    """Re-sample only a proved rectangular, single-sheet XY triangle domain. Never span a hole."""
    if (not isinstance(cells,(list,tuple)) or len(cells)!=2 or
            any(type(n) is not int or not 1<=n<=64 for n in cells)):
        raise ValueError("矩形重构需要明确的 XY 格数（1–64）。")
    nx,ny=cells
    if ((nx+1)*(ny+1)>MAX_VERTS or 2*nx*ny>MAX_TRIS or
            (nx+1)*(ny+1)*len(obj.faces)>100000):
        raise ValueError("矩形重构的网格或查找预算超限。")
    _,loops,amb,non,flip,pinch=topology(obj)
    if len(loops)!=1 or amb or non or flip or pinch:
        raise ValueError("仅重构无孔、无分叉的一整张矩形 XY 表面。")
    vs=[tuple(map(Fraction,p)) for p in obj.vertices]
    if len({(x,y) for x,y,_ in vs})!=len(vs) or set(range(len(vs)))!={i for f in obj.faces for i in f}:
        raise ValueError("XY 叠层、重复投影或游离的采样点不能推断为单值表面。")
    x0,x1=min(p[0] for p in vs),max(p[0] for p in vs)
    y0,y1=min(p[1] for p in vs),max(p[1] for p in vs)
    loop=loops[0]
    for i,j in zip(loop,loop[1:]+loop[:1]):
        a,b=vs[i],vs[j]
        if not (a[0]==b[0] and a[0] in (x0,x1) or a[1]==b[1] and a[1] in (y0,y1)):
            raise ValueError("边界不是轴对齐的完整矩形；不补空白或擅自裁边。")
    def cross(a,b,p):
        return (b[0]-a[0])*(p[1]-a[1])-(b[1]-a[1])*(p[0]-a[0])
    triangles=[];total=0
    for face in obj.faces:
        a,b,c=(vs[i] for i in face);det=cross(a,b,c)
        if not det or triangles and (det>0)!=(triangles[0][3]>0):
            raise ValueError("投影退化或有折返。")
        total+=abs(det);triangles.append((a,b,c,det))
    if total!=2*(x1-x0)*(y1-y0):
        raise ValueError("三角投影没有恰好覆盖矩形。")
    points=[]
    for j in range(ny+1):
        for i in range(nx+1):
            p=x0+(x1-x0)*i/nx,y0+(y1-y0)*j/ny
            for a,b,c,det in triangles:
                u=cross(b,c,p)/det;v=cross(c,a,p)/det;w=1-u-v
                if min(u,v,w)>=0:
                    xyz=(*p,u*a[2]+v*b[2]+w*c[2])
                    result=tuple(_value(q) for q in xyz)
                    if None in result: raise ValueError("重构采样不能表示。")
                    points.append(result);break
            else: raise ValueError("网格中有未覆盖区域，拒绝外推。")
    faces=[]
    for j in range(ny):
        for i in range(nx):
            a=j*(nx+1)+i;b=a+1;d=a+nx+1;c=d+1
            faces.extend(((a,b,c),(a,c,d)))
    if triangles[0][3]<0:faces=[f[::-1] for f in faces]
    return SpatialObject(key,"triangle_mesh",Origin("authored"),points,faces)


def rebuild(obj,key,mode,indices=(),cells=()):
    _bounded(obj);vs=list(obj.vertices);fs=list(obj.faces)
    if mode!="cap_triangle" and indices: raise ValueError("仅定点补三角孔时接受顶点号。")
    if mode=="rect_grid": return _rect_grid(obj,key,cells)
    if cells: raise ValueError("非矩形重构不能指定格数。")
    if mode=="weld_exact":
        new=list(dict.fromkeys(vs));lookup={p:i for i,p in enumerate(new)}
        if len(new)==len(vs): raise ValueError("没有完全相同的顶点；不猜接缝容差。")
        fs=[tuple(lookup[vs[i]] for i in f) for f in fs];vs=new
    elif mode=="subdivide":
        if 4*len(fs)>MAX_TRIS: raise ValueError("加密后面数超限。")
        mids={};new=[]
        def mid(i,j):
            pair=min(i,j),max(i,j)
            if pair not in mids:
                p=tuple(float((Fraction(a)+Fraction(b))/2) for a,b in zip(vs[i],vs[j]))
                if p in (vs[i],vs[j]): raise ValueError("机器精度不足以区分边中点。")
                mids[pair]=len(vs);vs.append(p)
            return mids[pair]
        for a,b,c in fs:
            ab,bc,ca=mid(a,b),mid(b,c),mid(c,a)
            new.extend(((a,ab,ca),(ab,b,bc),(ca,bc,c),(ab,bc,ca)))
        fs=new
    elif mode=="cap_triangle":
        if (not isinstance(indices,(list,tuple)) or len(indices)!=3 or any(type(i) is not int for i in indices)
                or len(set(indices))!=3):
            raise ValueError("指定一整个三顶点边界环的零基顶点号。")
        _,loops,amb,non,flip,pinch=topology(obj)
        chosen=next((l for l in loops if len(l)==3 and set(l)==set(indices)),None)
        if not chosen or amb or non or flip or pinch:
            raise ValueError("边界环不明确、不连续或源网格有非流形/绕序缺陷。")
        fs.append(chosen[::-1])
    else: raise ValueError("不支持的网格操作。")
    if len(vs)>MAX_VERTS: raise ValueError("重构后顶点数超限。")
    result=SpatialObject(key,"triangle_mesh",Origin("authored"),vs,fs)
    if mode=="weld_exact" and any(topology(result)[2:]):
        raise ValueError("焊接将产生分叉边界、同向共边或非流形拓扑。")
    return result


@dataclass(frozen=True)
class ScanRecord:
    result_id: str
    mode: str
    obj_text: str | None = None
    unit: str | None = None
    source: SpatialObject | None = None
    indices: tuple[int,...] = ()
    cells: tuple[int,...] = ()
    geometry: SpatialObject = field(init=False, compare=False, repr=False)

    def __post_init__(self):
        _id(self.result_id)
        if not isinstance(self.indices,(list,tuple)) or len(self.indices)>3:
            raise ValueError("网格边界索引无效。")
        object.__setattr__(self,"indices",tuple(self.indices))
        if not isinstance(self.cells,(list,tuple)) or len(self.cells)>2: raise ValueError("XY 格数无效。")
        object.__setattr__(self,"cells",tuple(self.cells))
        if self.mode=="import_obj":
            if self.source is not None or self.indices or self.cells: raise ValueError("网格交换来源不可混用。")
            mesh=read_obj(self.obj_text,self.unit,self.result_id)
        else:
            if self.obj_text is not None or self.unit is not None or _bounded(self.source).id==self.result_id:
                raise ValueError("网格修复须独立保留原件。")
            mesh=rebuild(self.source,self.result_id,self.mode,self.indices,self.cells)
        object.__setattr__(self,"geometry",mesh)

    def wire(self):
        return {"result_id":self.result_id,"mode":self.mode,"obj_text":self.obj_text,"unit":self.unit,
                "source":self.source.wire() if self.source else None,"indices":self.indices,"cells":self.cells}

    @classmethod
    def read(cls,row):
        _fields(row,("result_id","mode","obj_text","unit","source","indices","cells"))
        return cls(row["result_id"],row["mode"],row["obj_text"],row["unit"],
                   SpatialObject.read(row["source"]) if row["source"] is not None else None,row["indices"],row["cells"])


def _budget(rows):
    if len(rows)>128: raise ValueError("网格历史条数超限。")
    byte_count=vertices=faces=0
    for text,vs,fs in rows:
        byte_count+=len(text.encode("utf-8")) if text is not None else 0
        vertices+=len(vs);faces+=len(fs)
    if byte_count>4*1024*1024 or vertices>32768 or faces>65536:
        raise ValueError("网格历史快照合计超限。")


def validate_history(drawing):
    rows=drawing.scan_history
    if type(rows) is not tuple or not all(type(r) is ScanRecord for r in rows):
        raise ValueError("无效的扫描网格来源。")
    _budget([(r.obj_text,r.source.vertices if r.source else (),r.source.faces if r.source else ()) for r in rows])
    by={o.id:o for o in drawing.spatial_objects}
    ids={r.result_id for r in rows}
    if (len(ids)!=len(rows) or any(by.get(r.result_id)!=r.geometry for r in rows)
            or ids.intersection(r.result_id for r in drawing.surface_recipes)):
        raise ValueError("扫描网格记录与工程中的结果不一致或重复声明。")


def read_history(rows):
    if type(rows) is not list or not 1<=len(rows)<=128: raise ValueError("v40 网格来源记录数无效。")
    counts=[]
    for row in rows:
        if type(row) is not dict: raise ValueError("网格来源记录需为对象。")
        raw=row.get("obj_text")
        if raw is not None and (type(raw) is not str or len(raw)>MAX_TEXT):
            raise ValueError("网格交换原文无效。")
        source=row.get("source")
        if source is not None:
            if type(source) is not dict: raise ValueError("网格快照无效。")
            vs,fs=source.get("xyz_mm"),source.get("faces")
            if type(vs) is not list or type(fs) is not list or len(vs)>MAX_VERTS or len(fs)>MAX_TRIS:
                raise ValueError("网格来源大小无效。")
        else: vs,fs=(),()
        counts.append((raw,vs,fs))
    _budget(counts)
    return tuple(ScanRecord.read(row) for row in rows)
