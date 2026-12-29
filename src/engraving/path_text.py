"""A reversible layout of upright or tangent square cells on one directed line/arc chain.

Store design intent and a captured baseline, never fonts or tessellated glyphs.
Distances are millimetres in traversal order, independent of camera pixels.
"""
from __future__ import annotations

from bisect import bisect_left
from dataclasses import dataclass, field
from fractions import Fraction
from math import atan2, copysign, cos, degrees, dist, fsum, isfinite, radians, sin, ulp
import unicodedata

from .editable_text import EditableText, TEXT_FIELDS, _mm, make_editable_text
from .geometry import (Arc, Circle, CurveChain, Line, Polyline, arc_span, bulge_span,
                       geometry_dict, geometry_from_dict, geometry_type, make_curve_chain)
from .geometry_review import require_new_shape
from .segments import Segment, circular_segment, is_closed

LAYOUT_FIELDS = frozenset(("distance_mm", "offset_mm", "alignment", "reverse", "orientation"))
MAX_CELLS = 256
MAX_BASE_EDGES = 1024
_BASE_FIELDS = {
    "LINE": {"type", "start", "end"}, "CIRCLE": {"type", "center", "radius"},
    "ARC": {"type", "center", "radius", "start_angle", "end_angle"},
    "POLYLINE": {"type", "vertices", "closed"}, "CURVECHAIN": {"type", "start", "steps", "closed"},
}
_CARDINAL = {0: (1., 0.), 90: (0., 1.), 180: (-1., 0.), 270: (0., -1.)}


def _unit(angle):
    v = angle % 360.
    return _CARDINAL[v] if v in _CARDINAL else (cos(radians(v)), sin(radians(v)))


def _pt(p):
    if type(p) not in (tuple, list) or len(p) != 2:
        raise ValueError("基线点需要两个有限毫米数。")
    return tuple(map(_mm, p))


def _unpack(row):
    # Deliberately do not call a general geometry decoder on unknown/nested types.
    if type(row) is not dict or type(row.get("type")) is not str or row["type"] not in _BASE_FIELDS:
        raise ValueError("基线只接受直线、圆、圆弧和明确的有序线弧链。")
    kind = row["type"]
    if row.keys() != _BASE_FIELDS[kind]:
        raise ValueError("基线参数不完整或含未知字段。")
    if kind == "CURVECHAIN":
        steps = row["steps"]
        if type(steps) not in (list, tuple) or not 1 <= len(steps) <= 256:
            raise ValueError("曲线基线段数超限。")
        _pt(row["start"])
        for step in steps:
            if type(step) is not dict or step.get("kind") not in ("line", "arc"):
                raise ValueError("不把三次段或未知曲线近似为排字基线。")
            _pt(step.get("end"))
            if step["kind"] == "arc":
                _mm(step.get("bulge"))
        return make_curve_chain(row["start"], steps, row["closed"])
    if kind == "POLYLINE":
        vertices = row["vertices"]
        if type(vertices) not in (list, tuple) or not 2 <= len(vertices) <= MAX_BASE_EDGES:
            raise ValueError("多段线基线顶点数量超限。")
        for v in vertices:
            if type(v) not in (tuple, list) or len(v) != 3:
                raise ValueError("基线顶点须明确包含 X、Y 和有向凸度。")
            for k in v:
                _mm(k)
    else:
        for key in _BASE_FIELDS[kind] - {"type"}:
            (_pt if key in {"start", "end", "center"} else _mm)(row[key])
    return geometry_from_dict(kind, row)


def _snapshot(shape):
    if (type(shape) not in (Line, Circle, Arc, Polyline, CurveChain)
            or isinstance(shape, Polyline) and len(shape.vertices) > MAX_BASE_EDGES
            or isinstance(shape, CurveChain) and (len(shape.steps) > 256 or shape.joins or any(s.handles for s in shape.steps))):
        raise ValueError("基线不支持此类型或复杂度；不离散样条、不猜测切向。")
    # Rebuild into immutable points and tuples even when a direct caller provided lists.
    snap = _unpack({"type": geometry_type(shape), **geometry_dict(shape)})
    require_new_shape(snap)
    if isinstance(snap, Polyline) and not snap.closed and snap.vertices[-1].bulge:
        raise ValueError("开放基线末点有未生效的凸度，不能将其当作有效弧段。")
    return snap


def _edges(shape):
    if isinstance(shape, Line):
        yield Segment(shape.start, shape.end)
    elif isinstance(shape, (Circle, Arc)):
        from .geometry import ArcSpan
        span = arc_span(shape) if isinstance(shape, Arc) else ArcSpan(shape.center, shape.radius, 0., 360.)
        yield circular_segment(span)
    elif isinstance(shape, CurveChain):
        for piece in shape.pieces():
            yield from _edges(piece)
    else:
        for a, b in shape.segments():
            arc = bulge_span(a, b) if a.bulge else None
            if a.xy == b.xy or (a.bulge and arc is None):
                raise ValueError("基线中存在退化段或无法可靠表示的圆弧。")
            if arc is not None:
                # A shallow support circle far away can lose an endpoint.
                # Its own large ulp must not be used to excuse a disconnected path.
                tol = 16 * max(ulp(v) for v in (*a.xy, *b.xy, dist(a.xy, b.xy)))
                if not isfinite(tol) or not (dist(arc.at(arc.start), a.xy) <= tol and
                                              dist(arc.at(arc.start+arc.sweep), b.xy) <= tol):
                    raise ValueError("基线真弧不能在当前精度接回原始端点。")
            yield Segment(a.xy, b.xy, arc)


def _heading(edge, t):
    if edge.arc is not None:
        a = edge.arc
        return (a.start + t*a.sweep + copysign(90., a.sweep)) % 360.
    return degrees(atan2(edge.end[1]-edge.start[1], edge.end[0]-edge.start[0])) % 360.


def _layout_values(layout):
    if (type(layout) is not dict or layout.keys() != LAYOUT_FIELDS
            or type(layout["reverse"]) is not bool or layout["alignment"] not in ("start", "center", "end")
            or layout["orientation"] not in ("tangent", "upright")):
        raise ValueError("请明确弧长、左法向偏移、对齐、方向和字姿，且不添加未知参数。")
    return {**layout, "distance_mm": _mm(layout["distance_mm"]), "offset_mm": _mm(layout["offset_mm"])}


def _materialize(obj):
    edges = tuple(_edges(obj.baseline_geometry))
    if obj.reverse:
        # Do not use Segment.reversed for a shallow/cancelled endpoint reconstruction.
        edges = tuple(Segment(e.end, e.start, e.arc and type(e.arc)(
            e.arc.center, e.arc.radius, (e.arc.start+e.arc.sweep) % 360., -e.arc.sweep))
                      for e in reversed(edges))
    # A reversing cusp has no coherent side, even if a cell centre misses
    # the vertex. Do not quietly lay text across an out-and-back path.
    adjacent = list(zip(edges, edges[1:]))
    if edges and is_closed(obj.baseline_geometry):
        adjacent.append((edges[-1], edges[0]))
    for a, b in adjacent:
        bend = (_heading(a, 1.)-_heading(b, 0.)) % 360.
        if abs(bend-180.) <= 4*ulp(180.):
            raise ValueError("基线含折返尖点，不能确定连续的排字侧。")
    lengths = [e.length for e in edges]
    if not lengths or any(not isfinite(v) or v <= 0 for v in lengths):
        raise ValueError("基线须具有有限非零弧长。")
    # Exact sums of *represented* segment lengths (not a physical-precision claim).
    # Never clamp an almost-outside open-path endpoint or discard a short segment.
    ends, s = [], Fraction()
    for length in lengths:
        last = s
        s += Fraction(length)
        if not isfinite(float(s)) or float(s) <= float(last):
            raise ValueError("短段在基线总弧长中无法区分。")
        ends.append(s)
    h = Fraction(obj.height_mm)
    spacing = Fraction(obj.letter_spacing_mm)
    advance = h + spacing
    width = len(obj.text)*h + (len(obj.text)-1)*spacing
    aligned = Fraction(obj.distance_mm)
    # The displayed total length is rounded to a double. Do not manufacture an
    # outside station where the operator selected the actual displayed endpoint.
    if aligned == Fraction(float(s)):
        aligned = s
    left = aligned - {"start": 0, "center": width/2, "end": width}[obj.alignment]
    closed = is_closed(obj.baseline_geometry)
    if not 0 <= aligned <= s or width > s or not closed and (left < 0 or left+width > s):
        raise ValueError("文字超出基线长度；未截断、压缩或沿开线回绕。")
    positions, boxes = [], []
    for i in range(len(obj.text)):
        station = left+i*advance+h/2
        if closed:
            station %= s
        j = bisect_left(ends, station)
        if station == ends[j] and j+1 < len(edges) and _heading(edges[j], 1.) != _heading(edges[j+1], 0.):
            raise ValueError("字格中心在转角处，切向不唯一；请调整排字距离。")
        if not station and closed and _heading(edges[-1], 1.) != _heading(edges[0], 0.):
            raise ValueError("字格中心在非光滑闭合接缝，请调整距离。")
        start = ends[j-1] if j else Fraction()
        t = float((station-start) / Fraction(lengths[j]))
        if not 0 <= t <= 1 or (0 < station-start < Fraction(lengths[j]) and t in (0., 1.)):
            raise ValueError("字格站点无法与基线端点区分。")
        edge = edges[j]
        heading = _heading(edge, t)
        tx, ty = _unit(heading)
        x, y = edge.at(t)
        # Signed offset moves the foot to the left of traversal; cell centre
        # then lies half a cell above that foot in the chosen lettering frame.
        angle = heading if obj.orientation == "tangent" else 0.
        ux, uy = _unit(angle)
        if edge.arc is not None:
            inward = copysign(1., edge.arc.sweep)*obj.offset_mm
            centre_inward = inward + (copysign(obj.height_mm * .5, edge.arc.sweep)
                                      if obj.orientation == "tangent" else 0.)
            if max(inward, centre_inward) >= edge.arc.radius:
                raise ValueError("偏置越过圆弧曲率中心，排字方向不再可靠。")
        foot = (fsum((x, -ty*obj.offset_mm)), fsum((y, tx*obj.offset_mm)))
        if obj.offset_mm and foot == (x,y):
            raise ValueError("非零排字偏移在当前位置消失。")
        half = obj.height_mm/2
        cx, cy = fsum((foot[0], -uy*half)), fsum((foot[1], ux*half))
        reach = half*(abs(ux)+abs(uy))
        box = (cx-reach, cy-reach, cx+reach, cy+reach)
        if (not all(map(isfinite, (*box,cx,cy))) or not (box[0]<cx<box[2] and box[1]<cy<box[3])
                or (len(obj.text) > 1 and obj.letter_spacing_mm and
                    obj.letter_spacing_mm < 2*max(ulp(z) for z in box))):
            raise ValueError("当前位置不能可靠表示字格或非零字距。")
        positions.append((cx, cy, angle))
        boxes.append(box)
    if len({p[:2] for p in positions}) != len(positions):
        raise ValueError("不同字符的基线站点中心重合，请调整排版。")
    bounds = (min(b[0] for b in boxes), min(b[1] for b in boxes),
              max(b[2] for b in boxes), max(b[3] for b in boxes))
    if not isfinite(bounds[2]-bounds[0]) or not isfinite(bounds[3]-bounds[1]):
        raise ValueError("整体字格边界超出可表示范围。")
    # Conservative axis-aligned boxes are only a warning, NOT an ink collision
    # proof. Never suppress a potential overlap using an arbitrary mm epsilon.
    pairs, count = [], 0
    for i,b in enumerate(boxes):
        for j in range(i):
            a = boxes[j]
            if b[0] < a[2] and a[0] < b[2] and b[1] < a[3] and a[1] < b[3]:
                count += 1
                if len(pairs) < 16:
                    pairs.append((j, i))
    return tuple(positions), bounds, count, tuple(pairs), float(s)


@dataclass(frozen=True, slots=True)
class PathText(EditableText):
    baseline_id: str
    baseline_geometry: object
    distance_mm: float
    offset_mm: float
    alignment: str
    reverse: bool
    orientation: str
    _calculated: tuple = field(init=False, repr=False, compare=False, hash=False)

    def __post_init__(self):
        if (type(self.baseline_id) is not str or not 1 <= len(self.baseline_id) <= 128
                or self.baseline_id.strip() != self.baseline_id or not self.baseline_id.strip()
                or any(unicodedata.category(c).startswith("C") for c in self.baseline_id)):
            raise ValueError("基线需要有效的稳定标识。")
        master = EditableText(**{key: getattr(self,key) for key in TEXT_FIELDS})
        if master.direction != "horizontal" or "\n" in master.text or len(master.text) > MAX_CELLS:
            raise ValueError("沿线文字只支持不超过 256 个码点的单行横排。")
        for key in TEXT_FIELDS:
            object.__setattr__(self, key, getattr(master,key))
        for key, v in _layout_values(self.layout_spec()).items():
            object.__setattr__(self, key, v)
        object.__setattr__(self, "baseline_geometry", _snapshot(self.baseline_geometry))
        try:
            object.__setattr__(self, "_calculated", _materialize(self))
        except OverflowError as exc:
            raise ValueError("沿线文字数值超出范围。") from exc

    def layout_box_mm(self):
        return self._calculated[1]

    def cell_poses(self):
        """Ordered logical-cell centres in mm, counterclockwise degrees from +X."""
        return self._calculated[0]

    def layout_diagnostics(self):
        return {"baseline_length_mm": self._calculated[4],
                "possible_box_overlap_count": self._calculated[2],
                "possible_box_overlap_pairs": [list(p) for p in self._calculated[3]],
                "ink_collision_checked": False}

    def layout_spec(self):
        return {key: getattr(self, key) for key in sorted(LAYOUT_FIELDS)}

    def as_fields(self):
        geom = self.baseline_geometry
        return {**EditableText.as_fields(self), "baseline_id": self.baseline_id,
                "baseline": {"type": geometry_type(geom), **geometry_dict(geom)}, "layout": self.layout_spec()}


def bind_text(master, baseline_id, baseline_geometry, layout):
    if not isinstance(master, EditableText):
        raise ValueError("需要可编辑文字母版。")
    return PathText(**EditableText.as_fields(master), baseline_id=baseline_id, baseline_geometry=baseline_geometry,
                    **_layout_values(layout))


def make_path_text(fields):
    if type(fields) is not dict or fields.keys() != TEXT_FIELDS | {"baseline_id", "baseline", "layout"}:
        raise ValueError("沿线文字字段必须完整且不含未知参数。")
    master = make_editable_text({k: fields[k] for k in TEXT_FIELDS})
    return bind_text(master, fields["baseline_id"], _unpack(fields["baseline"]), fields["layout"])
