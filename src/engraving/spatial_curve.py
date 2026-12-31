"""Directed projections and plane sections of a single finite convex planar face.
All topology predicates use the exact stored binary XYZ. Convert to floats only at output.
The frozen recipe is design evidence, independent of whether its parents still exist.
"""
from dataclasses import dataclass, field
from fractions import Fraction
from .spatial_design import Origin, SpatialObject, MAX_OBJECTS, _fields, _id, _xyz


def sub(a, b):
    return tuple(x-y for x, y in zip(a, b))


def dot(a, b):
    return sum(x*y for x, y in zip(a, b))


def cross(a, b):
    x,y,z=a
    u,v,w=b
    return (y*w-z*v, z*u-x*w, x*v-y*u)


def along(a, direction, t):
    return tuple(x+t*y for x,y in zip(a,direction))


def rational(xyz):
    return tuple(map(Fraction, xyz))


def corners(obj, face_index):
    if obj.kind == "bilinear_patch" and face_index is None:
        return obj.vertices
    if (obj.kind == "triangle_mesh" and type(face_index) is int
            and 0 <= face_index < len(obj.faces)):
        return tuple(obj.vertices[i] for i in obj.faces[face_index])
    raise ValueError("请选择一个面片，或显式指定网格三角面的有效序号（从零计）。")


def _bounded_pair(v, count):
    if type(v) not in (list,tuple) or len(v) != count:
        raise ValueError("空间曲线来源快照的点数不正确。")
    return tuple(_xyz(x) for x in v)


def _face(points):
    p=tuple(map(rational,points))
    n=cross(sub(p[1],p[0]),sub(p[2],p[0]))
    if (not any(n) or any(dot(n,sub(v,p[0])) for v in p)
            or any(dot(cross(sub(p[(i+1)%len(p)],v),sub(p[i-1],v)),n)<=0 for i,v in enumerate(p))):
        raise ValueError("只处理按边界有序、共面且严格凸的有限母面；不会把弯曲四角片三角化代替。")
    return p,n


def _project(poly, normal, endpoints, direction):
    denom=dot(normal,direction)
    if not denom:
        raise ValueError("指定投影方向与母面平行，没有唯一射线交点。")
    a,b=map(rational,endpoints)
    t0,t1=(dot(normal,sub(poly[0],p))/denom for p in (a,b))
    q=along(a,direction,t0)
    v=sub(along(b,direction,t1),q)
    interval=[Fraction(0),Fraction(1)]
    # Each half-space is a + k*s >= 0. First clip by the forward-only ray.
    def clip(a,k):
        if not k:
            if a < 0:
                raise ValueError("指定方向与有限母面没有有效线段交集。")
        elif k > 0:
            interval[0]=max(interval[0], -a/k)
        else:
            interval[1]=min(interval[1], -a/k)
    clip(t0,t1-t0)
    for i,c in enumerate(poly):
        inward=cross(normal,sub(poly[(i+1)%len(poly)],c))
        clip(dot(inward,sub(q,c)),dot(inward,v))
    if interval[0] >= interval[1] or not any(v):
        raise ValueError("无交、仅接触一点或投影退化；不生成假线。")
    return tuple(along(q,v,s) for s in interval)


def _section(poly,normal,origin,cut_normal):
    axis=cross(normal,cut_normal)
    if not any(axis):
        raise ValueError("两平面平行或重合，没有唯一截面线。")
    dist=[dot(cut_normal,sub(p,origin)) for p in poly]
    points=set()
    for i,a in enumerate(poly):
        j=(i+1)%len(poly)
        if not dist[i]:
            points.add(a)
        if dist[i]*dist[j]<0:
            points.add(along(a,sub(poly[j],a),dist[i]/(dist[i]-dist[j])))
    if len(points)!=2:
        raise ValueError("截平面无交或仅接触一个顶点。")
    return tuple(sorted(points,key=lambda p:dot(p,axis)))


@dataclass(frozen=True, slots=True)
class CurveLink:
    result_id: str
    mode: str
    surface_id: str
    face_index: int | None
    face_xyz_mm: tuple
    vector: tuple
    line_id: str | None = None
    line_xyz_mm: tuple | None = None
    section_origin_mm: tuple | None = None
    vertices: tuple = field(init=False, repr=False)

    def __post_init__(self):
        _id(self.result_id)
        _id(self.surface_id)
        if self.result_id == self.surface_id:
            raise ValueError("不能让结果成为自己的母面。")
        if self.face_index is not None and (type(self.face_index) is not int or not 0<=self.face_index<65536):
            raise ValueError("三角面序号无效。")
        points=_bounded_pair(self.face_xyz_mm,4 if self.face_index is None else 3)
        object.__setattr__(self,"face_xyz_mm",points)
        poly,normal=_face(points)
        object.__setattr__(self,"vector",_xyz(self.vector))
        vector=rational(self.vector)
        if not any(vector):
            raise ValueError("必须指定非零有向向量。")
        if self.mode=="project_ray":
            _id(self.line_id)
            if self.line_id in (self.surface_id,self.result_id) or self.section_origin_mm is not None:
                raise ValueError("投影需要独立的有向直线，不接收截平面原点。")
            ends=_bounded_pair(self.line_xyz_mm,2)
            object.__setattr__(self,"line_xyz_mm",ends)
            pair=_project(poly,normal,ends,vector)
        elif self.mode=="plane_section":
            if self.line_id is not None or self.line_xyz_mm is not None:
                raise ValueError("截面不接收投影源线。")
            origin=_xyz(self.section_origin_mm)
            object.__setattr__(self,"section_origin_mm",origin)
            pair=_section(poly,normal,rational(origin),vector)
        else:
            raise ValueError("未知的空间曲线方法。")
        rounded=tuple(_xyz(tuple(float(x) for x in p)) for p in pair)
        if rounded[0]==rounded[1]:
            raise ValueError("两个不同的交点在工程精度下重合，不生成结果。")
        object.__setattr__(self,"vertices",rounded)

    def wire(self):
        return {k:getattr(self,k) for k in FIELDS}

    @classmethod
    def read(cls,row):
        _fields(row,FIELDS)
        return cls(**row)

    def result(self):
        return SpatialObject(self.result_id,"line",Origin("authored"),self.vertices)

    def dependencies(self, objects):
        by={o.id:o for o in objects}
        surf=by.get(self.surface_id)
        a="missing"
        if surf is not None:
            try:
                a="unchanged" if corners(surf,self.face_index)==self.face_xyz_mm else "changed"
            except ValueError:
                a="changed"
        out={self.surface_id:a}
        if self.line_id is not None:
            line=by.get(self.line_id)
            out[self.line_id]=("missing" if line is None else
                               "unchanged" if line.kind=="line" and line.vertices==self.line_xyz_mm else "changed")
        return out


FIELDS=("result_id","mode","surface_id","face_index","face_xyz_mm","vector","line_id","line_xyz_mm","section_origin_mm")


def validate_links(drawing):
    links=drawing.spatial_curve_links
    if type(links) is not tuple or len(links)>MAX_OBJECTS:
        raise ValueError("空间曲线记录超限。")
    by={o.id:o for o in drawing.spatial_objects}
    seen=set()
    for link in links:
        if (type(link) is not CurveLink or link.result_id in seen or
                by.get(link.result_id)!=link.result()):
            raise ValueError("空间曲线结果缺失、重复或与来源快照不一致。")
        seen.add(link.result_id)
