"""Orthographic inspection only: project native design XYZ, never edit the Drawing."""
from __future__ import annotations

from dataclasses import dataclass
from math import ceil, cos, floor, hypot, radians, sin
from struct import unpack_from

import numpy as np

from .height_grid import DESIGN_Z


# Bounded CPU raster. Never silently keep the first objects when limits are hit.
MAX_PRIMITIVES = 12000
MAX_BOX_PIXELS = 12000000
GRID_SIDE = 20


@dataclass(frozen=True)
class Piece:
    key: str
    kind: str
    vertices: tuple


def _indices(n):
    k = min(n, GRID_SIDE)
    return [i * (n-1) // (k-1) for i in range(k)] if k > 1 else [0]


def scene(drawing):
    pieces, omitted = [], []

    def add(key, kind, vertices):
        if len(pieces) >= MAX_PRIMITIVES:
            raise ValueError("超出观察面片预算，未显示不完整场景。")
        if any(abs(x) > 1e12 for v in vertices for x in v):
            raise ValueError("超出当前显示坐标范围；原工程未改动。")
        pieces.append(Piece(key, kind, tuple(vertices)))

    def lattice(key, kind, rows):
        if len(rows) == 1 or len(rows[0]) == 1:
            line = rows[0] if len(rows) == 1 else [r[0] for r in rows]
            if len(line) == 1:
                add(key, kind, line)
            for a,b in zip(line,line[1:]):
                add(key, kind, (a,b))
            return
        for lo, hi in zip(rows, rows[1:]):
            for i in range(len(lo)-1):
                add(key, kind, (lo[i], lo[i+1], hi[i+1]))
                add(key, kind, (lo[i], hi[i+1], hi[i]))

    for o in drawing.spatial_objects:
        vs = o.vertices
        if o.kind in ("point", "line"):
            add(o.id, o.kind, vs)
        elif o.kind == "triangle_mesh":
            for face in o.faces:
                add(o.id, o.kind, [vs[i] for i in face])
        elif o.kind == "bilinear_patch":
            a,b,c,d = vs
            def ev(u,v):
                return tuple((1-v)*((1-u)*x+u*y) + v*((1-u)*w+u*z)
                             for x,y,z,w in zip(a,b,c,d))
            lattice(o.id, o.kind, [[ev(i/6,j/6) for i in range(7)] for j in range(7)])
    for g in drawing.height_grids:
        if g.z_basis != DESIGN_Z:
            omitted.append(g.id)
            continue
        # Datum is a declaration, not an offset to be added to stored samples.
        ox,oy = g.origin_xy_mm
        dx,dy = g.pitch_xy_mm
        lattice(g.id, "height_field", [[(ox+i*dx, oy+j*dy,
                    unpack_from("<f", g.elevations, 4*(j*g.nx+i))[0])
                for i in _indices(g.nx)] for j in _indices(g.ny)])
    return pieces, omitted


def fit(pieces):
    if not pieces:
        return (0.,0.,0.), 1.
    pts = np.asarray([v for p in pieces for v in p.vertices])
    low, high = pts.min(axis=0), pts.max(axis=0)
    return tuple((low+high)*.5), max(hypot(*(high-low))*.59, 1e-6)


def clip(vertices, z):
    """Clip in design space before projection; triangulate the clipped polygon."""
    if z is None or all(p[2] <= z for p in vertices):
        return [vertices]
    if all(p[2] > z for p in vertices):
        return []
    def cross(a,b):
        t = (z-a[2])/(b[2]-a[2])
        return (a[0]+t*(b[0]-a[0]), a[1]+t*(b[1]-a[1]), z)
    if len(vertices) == 2:
        a,b = vertices
        c = cross(a,b)
        return [(a,c) if a[2] <= z else (c,b)]
    poly = []
    for a,b in zip(vertices[-1:]+vertices[:-1],vertices):
        if (a[2] <= z) != (b[2] <= z):
            poly.append(cross(a,b))
        if b[2] <= z:
            poly.append(b)
    return [(poly[0],poly[i],poly[i+1]) for i in range(1,len(poly)-1)]


class Frame:
    """Pick using the same per-pixel coverage and depth as painting, not centroid order."""
    def __init__(self, pieces, width, height, center, radius, yaw, elevation, shaded, cut=None, selected=None):
        if not (2 <= width <= 800 and 2 <= height <= 600 and radius > 0):
            raise ValueError("观察尺寸超限。")
        self.w,self.h,self.center = width,height,np.asarray(center)
        self.scale = .5*min(width,height)/radius
        ya,el = radians(yaw),radians(elevation)
        self.axes = np.array(((cos(ya),sin(ya),0.),
                         (-sin(ya)*sin(el),cos(ya)*sin(el),cos(el)),
                         (sin(ya)*cos(el),-cos(ya)*cos(el),sin(el))))
        self.image = np.full((height,width,3), (22,30,39), dtype=np.uint8)
        depth = np.full((height,width), -np.inf)
        self.shapes = []
        cost = 0
        # Stable object-id tie breaking for truly coincident depth.
        for p in sorted(pieces,key=lambda a:a.key):
            for face in clip(p.vertices,cut):
                projected = (np.asarray(face)-self.center) @ self.axes.T
                projected[:,0] = width*.5 + projected[:,0]*self.scale
                projected[:,1] = height*.5 - projected[:,1]*self.scale
                for prim in ([projected] if shaded or len(face)!=3 else
                             [projected[[0,1]],projected[[1,2]],projected[[2,0]]]):
                    # Expand point/line footprint in native raster pixels.
                    x0=max(0,floor(prim[:,0].min()-3)); x1=min(width,ceil(prim[:,0].max()+3)+1)
                    y0=max(0,floor(prim[:,1].min()-3)); y1=min(height,ceil(prim[:,1].max()+3)+1)
                    if x0>=x1 or y0>=y1:
                        continue
                    cost += (x1-x0)*(y1-y0)
                    if cost>MAX_BOX_PIXELS or len(self.shapes)>=3*MAX_PRIMITIVES:
                        raise ValueError("超出当前像素绘制预算；缩小观察窗口或减少对象。")
                    self.shapes.append((p.key,p.kind,(x0,x1,y0,y1),prim))
                    yy,xx = np.ogrid[y0:y1,x0:x1]
                    mask,z = self._coverage(prim,xx,yy)
                    segment = depth[y0:y1,x0:x1]
                    mask = mask & (z>segment)
                    np.copyto(segment,z,where=mask)
                    color = np.array((244,175,69) if p.key==selected else (122,190,213),dtype=float)
                    if len(prim)==3:
                        a,b,c=prim
                        n=np.cross((b-a)/[self.scale,-self.scale,1.], (c-a)/[self.scale,-self.scale,1.])
                        strength=abs(n[2])/hypot(*n) if hypot(*n) else 0.
                        color *= .42+.58*strength
                    self.image[y0:y1,x0:x1][mask]=color.astype(np.uint8)

    @staticmethod
    def _coverage(v,x,y):
        ax,ay,az=v[0]
        if len(v)==1:
            return (x-ax)**2+(y-ay)**2<=9., az
        bx,by,bz=v[1]
        dx,dy=bx-ax,by-ay
        if len(v)==2:
            d=dx*dx+dy*dy
            t=np.clip(((x-ax)*dx+(y-ay)*dy)/d,0.,1.) if d else float(bz>az)
            return (x-(ax+t*dx))**2+(y-(ay+t*dy))**2<=2.25, az+t*(bz-az)
        cx,cy,cz=v[2]
        ex,ey=cx-ax,cy-ay
        det=dx*ey-dy*ex
        if abs(det)<1e-12:
            return np.zeros(np.broadcast(x,y).shape,dtype=bool), -np.inf
        u=((x-ax)*ey-(y-ay)*ex)/det
        w=(dx*(y-ay)-dy*(x-ax))/det
        return (u>=-1e-10)&(w>=-1e-10)&(u+w<=1.+1e-10), az+u*(bz-az)+w*(cz-az)

    def hits(self,x,y):
        x,y=int(x),int(y)
        found={}
        for key,kind,(x0,x1,y0,y1),v in self.shapes:
            if not (x0<=x<x1 and y0<=y<y1):
                continue
            mask,z=self._coverage(v,x,y)
            if bool(mask) and (key not in found or float(z)>found[key][0]):
                found[key]=(float(z),kind)
        return [(key,kind,z) for key,(z,kind) in sorted(found.items(),key=lambda e:(-e[1][0],e[0]))]

    def pivot(self,x,y,depth):
        return tuple(self.center + np.array(((x-self.w*.5)/self.scale,
                                             (self.h*.5-y)/self.scale,depth)) @ self.axes)
