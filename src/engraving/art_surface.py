"""Non-destructive, sampled design surfaces; no controller or machining coordinates."""
from bisect import bisect_right
from dataclasses import dataclass, replace
from math import isfinite
from operator import add
from struct import pack, unpack_from
from time import monotonic
from uuid import uuid4

from .art_surface_recipe import ArtRecipe
from .document import WorkbenchError
from .height_grid import DESIGN_Z, MAX_HEIGHT_GRIDS, MAX_HEIGHT_SAMPLES, HeightGrid
from .spatial_design import Origin

MAX_AXIS = 512


def sample(g, i, j):
    return unpack_from("<f", g.elevations, 4*(j*g.nx+i))[0]


def _dimensions(nx, ny):
    if not (2 <= nx <= MAX_AXIS and 2 <= ny <= MAX_AXIS):
        raise ValueError("本次结果须为 2–512 行、2–512 列的单值设计高度；未降采样。")


def _common_basis(grids):
    if any(g.z_basis != DESIGN_Z or g.z_datum_mm != grids[0].z_datum_mm for g in grids):
        raise ValueError("比较或放样需要各来源明确声明同一设计基准；不能假定未知 Z 为零。")


def _tick(value, origin, step):
    q = (value-origin)/step
    if not isfinite(q):
        raise ValueError("网格偏移不可表示。")
    k = round(q)
    if abs(k) > 2**52 or origin+k*step != value:
        raise ValueError("采样位置未精确落在共同格点；不自动吸附或修改工程。")
    return k


def _lerp(a,b,t):
    return a if t == 0 else b if t == 1 else (1-t)*a+t*b


def _loft(gs, r):
    _common_basis(gs)
    u = 0 if r.mode == "loft_x" else 1
    v = 1-u
    a = gs[0]
    n = (a.nx, a.ny)[u]
    sections = []
    for g,k,flip in zip(gs,r.indices,r.reverse,strict=True):
        size = (g.nx, g.ny)
        if (size[u] != n or g.origin_xy_mm[u] != a.origin_xy_mm[u] or
                g.pitch_xy_mm[u] != a.pitch_xy_mm[u] or k >= size[v]):
            raise ValueError("截面长度、横向格点或索引不匹配；不拉伸也不猜测对应。")
        sections.append((g.origin_xy_mm[v]+k*g.pitch_xy_mm[v],g,k,flip))
    if sections[0][0] > sections[-1][0]:
        sections.reverse()  # preserve every ID/flip pairing; storage is world-positive
    stations = [_tick(s,sections[0][0],r.station_pitch_mm) for s,*_ in sections]
    if any(a >= b for a,b in zip(stations,stations[1:])):
        raise ValueError("输入截面须沿同一方向严格有序，不能在接缝折返。")
    span = stations[-1]+1
    nx,ny = (n,span) if u == 0 else (span,n)
    _dimensions(nx,ny)
    def z(section,col):
        _,g,k,flip = section
        col = n-1-col if flip else col
        return sample(g,col,k) if u == 0 else sample(g,k,col)
    def at(i,j):
        col,station = (i,j) if u == 0 else (j,i)
        k = bisect_right(stations,station)-1
        if stations[k] == station:
            return z(sections[k],col)
        t = (station-stations[k])/(stations[k+1]-stations[k])
        return _lerp(z(sections[k],col),z(sections[k+1],col),t)
    origin = list(a.origin_xy_mm)
    pitch = list(a.pitch_xy_mm)
    origin[v],pitch[v] = sections[0][0],r.station_pitch_mm
    return nx,ny,origin,pitch,at


def _texture(a,b,r):
    _dimensions(a.nx,a.ny)
    if b.nx < 2 or b.ny < 2:
        raise ValueError("纹理至少需要两个方向各两个样点。")
    def axis(k,total,n,flip):
        if r.mode == "texture_tile":
            k = k % n
            return (n-1-k if flip else k,)*2+(0.,)
        left,rem = divmod(k*(n-1),total-1)
        right = min(left+1,n-1)
        return ((n-1-left,n-1-right) if flip else (left,right))+(rem/(total-1),)
    def at(i,j):
        x,x1,u=axis(i,a.nx,b.nx,r.reverse[0])
        y,y1,v=axis(j,a.ny,b.ny,r.reverse[1])
        h=_lerp(_lerp(sample(b,x,y),sample(b,x1,y),u),
                _lerp(sample(b,x,y1),sample(b,x1,y1),u),v)
        return sample(a,i,j)+(h-r.zero_mm)*r.gain
    return a.nx,a.ny,a.origin_xy_mm,a.pitch_xy_mm,at


def _compose(a,b,r):
    _common_basis((a,b))
    _dimensions(a.nx,a.ny)
    if a.pitch_xy_mm != b.pitch_xy_mm:
        raise ValueError("合成需要相同 XY 间距；不同分辨率请显式做纹理映射。")
    x,y=(_tick(v,o,p) for v,o,p in zip(b.origin_xy_mm,a.origin_xy_mm,a.pitch_xy_mm,strict=True))
    lo_x,hi_x=max(0,x),min(a.nx,x+b.nx)
    lo_y,hi_y=max(0,y),min(a.ny,y+b.ny)
    if lo_x>=hi_x or lo_y>=hi_y:
        raise ValueError("两个网格没有共同样点。")
    for d,start,stop,delta in ((0,lo_x,hi_x,x),(1,lo_y,hi_y,y)):
        if any(a.origin_xy_mm[d]+k*a.pitch_xy_mm[d] != b.origin_xy_mm[d]+(k-delta)*b.pitch_xy_mm[d]
               for k in range(start,stop)):
            raise ValueError("重叠区的浮点世界坐标不一致。")
    combine = {"sum":add, "overlay_minus_base":lambda base,overlay:overlay-base,
               "higher":max, "lower":min, "replace":lambda base,overlay:overlay}[r.mode]
    def at(i,j):
        h = sample(a,i,j)
        return combine(h,sample(b,i-x,j-y)) if lo_x<=i<hi_x and lo_y<=j<hi_y else h
    return a.nx,a.ny,a.origin_xy_mm,a.pitch_xy_mm,at


def build(drawing,recipe,name):
    by_id={g.id:g for g in drawing.height_grids}
    if not all(k in by_id for k in recipe.grid_ids):
        raise ValueError("指定的来源网格已不存在。")
    gs=tuple(by_id[k] for k in recipe.grid_ids)
    if recipe.mode.startswith("loft_"):
        nx,ny,origin,pitch,at=_loft(gs,recipe)
    elif recipe.mode.startswith("texture_"):
        nx,ny,origin,pitch,at=_texture(*gs,recipe)
    else:
        nx,ny,origin,pitch,at=_compose(*gs,recipe)
    if len(by_id)>=MAX_HEIGHT_GRIDS or sum(g.count for g in by_id.values())+nx*ny > MAX_HEIGHT_SAMPLES:
        raise ValueError("工程没有足够的新设计网格容量。")
    values=bytearray()
    for j in range(ny):
        for i in range(nx):
            h=at(i,j)
            if not isfinite(h) or abs(h)>3.4028234663852886e38:
                raise ValueError("结果超出有限 float32 设计采样范围，未生成网格。")
            values.extend(pack("<f",h))
    return HeightGrid(uuid4().hex,name,nx,ny,origin,pitch,bytes(values),
                      z_basis=gs[0].z_basis,z_datum_mm=gs[0].z_datum_mm,
                      design_origin=Origin("authored"),art_recipe=recipe)


@dataclass(frozen=True)
class ArtTicket:
    key: str
    doc: object
    drawing: object
    revision: int
    epoch: int
    deadline: float
    grid: HeightGrid

    def current(self,doc):
        return (doc is self.doc and doc.drawing is self.drawing and doc.revision == self.revision
                and doc.selection_epoch == self.epoch and monotonic()<self.deadline)

    def report(self):
        g=self.grid
        points=[(0,0),(g.nx-1,0),(g.nx//2,g.ny//2),(0,g.ny-1),(g.nx-1,g.ny-1)]
        return {"art_surface_preview_id":self.key, "document_id":self.doc.id,"revision":self.revision,
                "height_grid":g.summary(),"samples":[dict(column=i,row=j,z_mm=sample(g,i,j)) for i,j in points],
                "design_only":True,"desktop_confirmation_required":True}


class ArtSurfaceCommands:
    def _drop_art_surface(self,key=None):
        t=self._art_surface_ticket
        if key is None or t is not None and t.key==key:
            self._art_surface_ticket=None

    def preview_art_surface(self,mode,grid_ids,*,name,document_id,expected_revision,
                            indices=(),reverse=(),station_pitch_mm=None,zero_mm=None,gain=None):
        doc=self._write_guard(document_id,expected_revision)
        self._drop_art_surface()
        drawing,epoch=doc.drawing,doc.selection_epoch
        recipe=self._calculate(lambda:ArtRecipe(mode,grid_ids,indices,reverse,station_pitch_mm,zero_mm,gain))
        grid=self._calculate(lambda:build(drawing,recipe,name))
        t=ArtTicket(uuid4().hex,doc,drawing,expected_revision,epoch,monotonic()+300,grid)
        if not t.current(self.document):
            raise WorkbenchError("STALE_PREVIEW","预览期间工程发生变化。")
        self._art_surface_ticket=t
        return t.report()

    def _review_art_surface(self,key=None):
        t=self._art_surface_ticket
        if not t or not t.current(self.document) or (key is not None and t.key!=key):
            raise WorkbenchError("STALE_PREVIEW","请重新预览当前来源网格。")
        return t.report()

    def _commit_art_surface(self,key):
        if type(key) is not str or not key:
            raise WorkbenchError("STALE_PREVIEW","请先明确复核本项候选。")
        self._review_art_surface(key)
        t=self._art_surface_ticket
        self.document.edit(replace(t.drawing,height_grids=(*t.drawing.height_grids,t.grid)))
        self._drop_art_surface(key)
        self._changed()
        return {"height_grid":t.grid.summary()}
