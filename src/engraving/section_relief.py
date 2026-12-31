"""Bounded, independent planar section fields. No tool, material or machine output."""
from dataclasses import dataclass, replace
from fractions import Fraction
from math import ceil, dist, fsum, isfinite, sqrt, ulp
from struct import pack, unpack_from
from time import monotonic
from uuid import uuid4

from . import region_topology, regions
from .document import WorkbenchError
from .geometry import Arc, Circle, Line, Polyline, number
from .geometry_review import BLOCKING, review_geometry
from .height_grid import DESIGN_Z, SOURCE_Z, MAX_HEIGHT_GRIDS, MAX_HEIGHT_SAMPLES, HeightGrid
from .section_relief_recipe import Recipe
from .segments import EPSILON, is_closed, segments_of
from .spatial_design import Origin

MAX_AXIS = 256
MAX_VISITS = 400_000


def shape(profile, t):
    t = max(0., min(1., t))
    if profile == "triangle":
        return t
    if profile == "ellipse":
        return sqrt(t * (2. - t))
    return t*t*(3.-2.*t)   # independent cubic with zero slopes at both ends


def _axis(lo, hi, wanted):
    steps = (hi-lo)/wanted
    if not isfinite(steps) or steps <= 0 or steps > MAX_AXIS-1:
        raise ValueError("包围盒退化或采样过密；请调整设计几何或网格间距。")
    n = max(1, ceil(steps))
    h = (hi-lo)/n
    if h < max(ulp(lo), ulp(hi)) or not lo+h > lo:
        raise ValueError("采样坐标精度不足。")
    return n+1, h


def generate(items, recipe, name, datum=None):
    if tuple(e.id for e in items) != recipe.entity_ids:
        raise ValueError("选区与浮雕来源不一致。")
    if any(not isinstance(e.geometry,(Line, Arc, Circle, Polyline)) for e in items):
        raise ValueError("仅接受二维直线、真圆弧、圆或带圆弧的多段线；不会离散其他曲线。")
    mode, profile = recipe.mode, recipe.profile
    region_topology._budget(items)
    rings = ()
    depths = ()
    if mode == "region":
        report = region_topology.inspect(items)
        if not report["valid"]:
            raise ValueError("区域需要闭合且无自交、无接触的轮廓；请先查看区域诊断。")
        depths = tuple(r["depth"] for r in report["rings"])
        rings = tuple(regions._ring(e.geometry) for e in items)
    for item in items:
        issues = review_geometry(item.geometry)["issues"]
        if any(r["code"] in BLOCKING or r["code"] == "repeated_vertex" for r in issues):
            raise ValueError("特征线含退化或不可表示的边。")
    edges = tuple(edge for e in items for edge in segments_of(e.geometry))
    if not edges or any(not isfinite(e.length) or e.length <= EPSILON for e in edges):
        raise ValueError("有效特征边不足或精度不足。")
    directed = mode == "directed_ridge"
    if directed and (is_closed(items[0].geometry) or edges[0].start == edges[-1].end
                     or not regions._simple(edges, closed=False)):
        raise ValueError("有向渐变需要无自交的开口路径；交叉线群请用特征线模式。")
    bounds = tuple(regions._bounds(e) for e in edges)
    left, bottom, right, top = (f(b[k] for b in bounds) for k,f in enumerate((min,min,max,max)))
    if directed:
        left -= recipe.width_mm
        right += recipe.width_mm
        bottom -= recipe.width_mm
        top += recipe.width_mm
    nx, dx = _axis(left,right,recipe.max_pitch_xy_mm[0])
    ny, dy = _axis(bottom,top,recipe.max_pitch_xy_mm[1])
    if nx*ny*len(edges) > MAX_VISITS:
        raise ValueError("采样点和边的组合超过本次预算，请放大网格间距或减少选区。")
    length = fsum(e.length for e in edges)
    if not isfinite(length):
        raise ValueError("路径长度超限。")
    rows = bytearray()
    active = 0
    nonbase = False
    resolved = set()
    wanted_lift = any((recipe.start_lift_mm, recipe.end_lift_mm))
    datum = None if datum is None else number(datum)
    for j in range(ny):
        y = bottom+j*dy
        for i in range(nx):
            x = left+i*dx
            best, along, offset = float("inf"), 0., 0.
            tied = False
            for edge in edges:
                u = edge.closest_parameter((x,y))
                d = dist((x,y), edge.at(u))
                if edge.arc is None and 0. < d <= 1e-12 * max(1., abs(x), abs(y), edge.length):
                    fx, fy = Fraction(x), Fraction(y)
                    ax, ay = Fraction(edge.start[0]), Fraction(edge.start[1])
                    bx, by = Fraction(edge.end[0]), Fraction(edge.end[1])
                    if ((fx - ax) * (by - ay) == (fy - ay) * (bx - ax)
                            and min(ax, bx) <= fx <= max(ax, bx)
                            and min(ay, by) <= fy <= max(ay, by)):
                        edx, edy = bx - ax, by - ay
                        u = float(((fx - ax) * edx + (fy - ay) * edy) / (edx * edx + edy * edy))
                        d = 0.
                a = offset+edge.length*u
                if d < best:
                    best, along, tied = d, a, False
                elif d == best and abs(a-along) > EPSILON:
                    tied = True
                offset += edge.length
            if mode == "region":
                # Exact edge samples belong to the selected boundary, including a hole edge.
                within = [k for k,r in enumerate(rings) if r.contains((x,y))]
                inside = best == 0. or len(within) % 2 == 1
                if within and best > EPSILON:
                    resolved.add(max(within, key=depths.__getitem__))
                use = inside
                t = 0. if profile == "flat" else best/recipe.width_mm
            elif directed:
                use = best <= recipe.width_mm
                t = 1.-best/recipe.width_mm
                if t > 0 and tied and recipe.start_lift_mm != recipe.end_lift_mm:
                    raise ValueError("同一采样点有两个等距但不同弧长的位置，不能猜测有向升量。")
            else:
                use = True
                # Feature lines are valley lines, not the crest of a swept brush.
                if mode == "feature_box":
                    best = min(best, x-left, right-x, y-bottom, top-y)
                t = best/recipe.width_mm
            if use:
                s = min(1.,max(0.,along/length)) if directed else 0.
                if recipe.direction == "reverse":
                    s = 1.-s
                lift = (1.-s)*recipe.start_lift_mm + s*recipe.end_lift_mm
                z = recipe.base_mm + (0. if profile == "flat" else lift*shape(profile,t))
                active += int(not (mode == "region" and best <= EPSILON))
            else:
                z = 0.    # rectangular design-grid exterior, no fictitious stock
            b = pack("<f",z)
            if use and b != pack("<f",recipe.base_mm):
                nonbase = True
            rows.extend(b)
    if len(resolved) != len(rings):
        raise ValueError("当前间距未分辨每个外区、孔或岛的内部；请减小间距。")
    if not active or (wanted_lift and not nonbase):
        raise ValueError("当前间距/浮点精度未分辨出截面内部或升量，请调整后重试。")
    return HeightGrid(uuid4().hex, name, nx, ny, (left,bottom), (dx,dy), bytes(rows),
                      z_basis=SOURCE_Z if datum is None else DESIGN_Z, z_datum_mm=datum,
                      design_origin=Origin("authored"), section_recipe=recipe)


@dataclass(frozen=True)
class Ticket:
    key: str
    doc: object
    drawing: object
    revision: int
    selection: tuple
    epoch: int
    expires: float
    grid: HeightGrid

    def current(self, doc):
        return (doc is self.doc and doc.drawing is self.drawing and doc.revision == self.revision
                and doc.selection_epoch == self.epoch and doc.selection == self.selection and monotonic() < self.expires)

    def report(self):
        g = self.grid
        picks = [(0,0),(0,g.nx-1),(g.ny//2,g.nx//2),(g.ny-1,0),(g.ny-1,g.nx-1)]
        def strip(n, row):
            # At most 33 ordered measured samples per axis; never imply interpolation.
            idx = sorted({round(k*(n-1)/min(32,n-1)) for k in range(min(32,n-1)+1)})
            return [{"index":k, "z_mm":unpack_from("<f",g.elevations,4*(g.nx*(g.ny//2)+k if row
                       else g.nx*k+g.nx//2))[0]} for k in idx]
        return {"section_relief_preview_id":self.key, "document_id":self.doc.id, "revision":self.revision,
                "height_grid":g.summary(), "section_recipe":g.section_recipe.wire(),
                "samples":[{"row":j,"column":i,"xy_mm":[g.origin_xy_mm[0]+i*g.pitch_xy_mm[0],
                                                        g.origin_xy_mm[1]+j*g.pitch_xy_mm[1]],
                            "z_mm":unpack_from("<f",g.elevations,4*(j*g.nx+i))[0]} for j,i in picks],
                "sampled_center_row":{"row":g.ny//2,"columns":strip(g.nx,True)},
                "sampled_center_column":{"column":g.nx//2,"rows":strip(g.ny,False)},
                "design_only":True, "desktop_confirmation_required":True}


class SectionReliefCommands:
    def _drop_section_relief(self, key=None):
        t = self._section_relief_ticket
        if key is None or t is not None and t.key == key:
            self._section_relief_ticket = None

    def preview_section_relief(self, entity_ids, mode, profile, direction, max_pitch_xy_mm,
                               base_mm, width_mm, start_lift_mm, end_lift_mm, *, name,
                               document_id, expected_revision, z_datum_mm=None):
        doc = self._write_guard(document_id, expected_revision)
        self._drop_section_relief()
        before = doc.drawing
        selection, epoch = doc.selection, doc.selection_epoch
        recipe = self._calculate(lambda: Recipe(mode,profile,direction,entity_ids,max_pitch_xy_mm,
                                                base_mm,width_mm,start_lift_mm,end_lift_mm))
        if selection != recipe.entity_ids:
            raise WorkbenchError("SELECTION_MISMATCH","请先选定相同顺序的源轮廓，再复核。")
        items = self._entities(doc, selection)
        self._require_edit_source_selection(before,selection)
        if len(before.height_grids) >= MAX_HEIGHT_GRIDS:
            raise WorkbenchError("HEIGHT_GRID_LIMIT","工程网格已满。")
        grid = self._calculate(lambda: generate(items,recipe,name,z_datum_mm))
        if grid.count + sum(g.count for g in before.height_grids) > MAX_HEIGHT_SAMPLES:
            raise WorkbenchError("HEIGHT_GRID_LIMIT","工程采样数量超限。")
        t = Ticket(uuid4().hex, doc, before, expected_revision, selection, epoch, monotonic()+300, grid)
        if not t.current(self.document):
            raise WorkbenchError("STALE_PREVIEW","原图或选区已改变。")
        self._section_relief_ticket = t
        return t.report()

    def _review_section_relief(self, key=None):
        t = self._section_relief_ticket
        if not t or not t.current(self.document) or (key is not None and t.key != key):
            raise WorkbenchError("STALE_PREVIEW","请重新预览当前选区的浮雕。")
        return t.report()

    def _commit_section_relief(self, key):
        if type(key) is not str or not key:
            raise WorkbenchError("STALE_PREVIEW","须先明确复核该候选。")
        self._review_section_relief(key)
        t = self._section_relief_ticket
        self.document.edit(replace(t.drawing, height_grids=(*t.drawing.height_grids,t.grid)))
        self._drop_section_relief(key)
        self._changed()
        return {"height_grid":t.grid.summary()}
