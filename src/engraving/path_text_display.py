"""Local vector display and explicitly requested, independent design-outline copies.

Glyphs occupy individual rigid cells. They use the same Qt face checks as native
editable lettering; no typeface is downloaded, embedded, licensed or exported.
Do not pass this module's display path (which may be a placeholder) to CAM.
"""
from dataclasses import dataclass
from fractions import Fraction
from hashlib import sha256
from math import cos, isfinite, radians, sin, ulp
from struct import pack
import unicodedata

from PySide6.QtCore import QThread, Qt
from PySide6.QtGui import QFontDatabase, QGuiApplication, QPainterPath, QTransform

from .curve_sampling import flatten_bezier
from .editable_text import EditableText
from .editable_text_display import Display, _Unavailable, _frame, _shape
from .geometry import MAX_EDIT_VERTICES, Polyline, Vertex, validate_extents


_MAX_ELEMENTS = 120_000
_MAX_VERTICES = 32_000
_MAX_RINGS = 1024
_MAX_PAIRS = 100_000
_MAX_CHORD_MM = .005


def _independent(c):
    # No presentation forms, bidi controls, variation selectors, joining marks,
    # Hangul Jamo or multi-scalar grapheme sequences. Preserve rather than split.
    return (c in (" ", "\N{IDEOGRAPHIC SPACE}") or (c.isascii() and c.isprintable())
            or unicodedata.name(c, "").startswith(("CJK UNIFIED IDEOGRAPH-", "CJK COMPATIBILITY IDEOGRAPH-"))
            or unicodedata.name(c, "").startswith("LATIN ") and unicodedata.category(c).startswith("L")
            or 0xff01 <= ord(c) <= 0xff5e)


def _bbox(vertices):
    xs, ys = zip(*vertices, strict=True)
    return min(xs), min(ys), max(xs), max(ys)


@dataclass
class _Ink:
    index: int
    path: QPainterPath
    corners: tuple
    axes: tuple
    bounds: tuple
    error: float


def _placed(master, family, budget):
    templates, inks, cost = {}, [], 0
    h = master.height_mm
    for i, (char, (cx, cy, angle)) in enumerate(zip(master.text, master.cell_poses(), strict=True)):
        if char.isspace():
            continue
        template = templates.get(char)
        if template is None:
            probe = EditableText((0, 0), char, family, None, "horizontal", h, 0, 0)
            try:
                template = _shape(probe, family, budget-cost)
            except _Unavailable as exc:
                if exc.status == "missing_glyph" and not exc.missing:
                    raise _Unavailable(exc.status, str(exc), (ord(char),)) from exc
                raise
            templates[char] = template
        cost += template.elementCount()
        if cost > budget:
            raise _Unavailable("display_limit", "沿线文字的显示元素超出预算。")
        # Qt scene Y points down; positive workpiece rotation is CCW.
        rad = radians(angle)
        u, v = cos(rad), sin(rad)
        xf = QTransform(u, -v, v, u, cx-(u+v)*(h/2), -cy-(u-v)*(h/2))
        path = xf.map(template)
        if path.elementCount() != template.elementCount():
            raise _Unavailable("display_limit", "位置变换后无法保留字形元素。")
        last = None
        for j in range(path.elementCount()):
            before, after = template.elementAt(j), path.elementAt(j)
            src, dst = (before.x,before.y), (after.x,after.y)
            if not all(map(isfinite,dst)) or (last and src != last[0] and dst == last[1]):
                raise _Unavailable("display_limit", "位置变换吞掉了字形控制点。")
            last = src,dst
        box = template.boundingRect()
        corners = tuple((p.x(), p.y()) for p in (
            xf.map(box.topLeft()), xf.map(box.topRight()), xf.map(box.bottomRight()), xf.map(box.bottomLeft())))
        bounds = _bbox(corners)
        rb = path.boundingRect()
        numbers = (*bounds, rb.x(), rb.y(), rb.width(), rb.height())
        if (not all(map(isfinite,numbers)) or rb.width() <= 0 or rb.height() <= 0 or
                max(ulp(n) for n in bounds)*16 >= min(rb.width(), rb.height())):
            raise _Unavailable("display_limit", "字形在当前坐标无法可靠放置。")
        inks.append(_Ink(i,path,corners,((u,-v),(v,u)),bounds,32*max(map(ulp,bounds))))
    if not inks:
        raise _Unavailable("missing_glyph","没有可显示的字形。")
    return inks


def _clearance(inks):
    """Check **ink bounding rectangles**, not outlines. Touch is unresolved.

    A sweep avoids quadratic work for separated cells. Every tested box includes
    the full unflattened glyph. The witness is conservative, not a proven clash.
    """
    boxes = sorted(inks, key=lambda a: a.bounds[0]-a.error)
    live = []
    checks = 0
    for a in boxes:
        live = [b for b in live if b.bounds[2]+b.error >= a.bounds[0]-a.error]
        for b in live:
            checks += 1
            if checks > _MAX_PAIRS:
                return "budget_exceeded", []
            margin = a.error + b.error
            if b.bounds[3]+margin < a.bounds[1] or a.bounds[3]+margin < b.bounds[1]:
                continue
            x0, y0 = a.corners[0]
            def project(corners, dx, dy):
                z = [(x-x0)*dx+(y-y0)*dy for x,y in corners]
                return min(z), max(z)
            for dx,dy in a.axes+b.axes:
                lo,hi = project(a.corners,dx,dy)
                low,high = project(b.corners,dx,dy)
                if high+margin < lo or hi+margin < low:
                    break
            else:
                return "ink_boxes_may_touch", sorted((a.index, b.index))
        live.append(a)
    return "separated_ink_boxes", []


def _fingerprint(inks):
    # Lengths, cell index, verbs, control points and coordinates all participate.
    d = sha256(b"a212/local-placed-display/v1")
    for a in inks:
        path = a.path
        d.update(pack(">II",a.index,path.elementCount()))
        for j in range(path.elementCount()):
            e = path.elementAt(j)
            d.update(pack(">Bdd",e.type.value,e.x,e.y))
    return d.hexdigest()


def _display(master, available_elements):
    report = dict(requested_family=master.font_family,fallback_family=master.fallback_family,
                  used_family=None,missing_codepoints=[],attempts=[],license_status="not_checked",
                  machining_geometry=False,layout="independent_path_cells",collision_status="not_checked",
                  collision_indices=[],ink_sha256=None)
    def unknown(status, message):
        return Display(_frame(master), {**report, "status":status, "message":message}), ()
    if type(available_elements) is not int or available_elements <= 0:
        return unknown("display_limit","沿线文字显示预算不足；仅显示字框。")
    if master.direction != "horizontal" or not all(_independent(c) for c in master.text):
        return unknown("unsupported_layout","逐字排版仅接受单行独立字符；不拆分连写、组合字或变体。")
    app = QGuiApplication.instance()
    if not isinstance(app,QGuiApplication) or QThread.currentThread() != app.thread():
        return unknown("unavailable","没有本机图形字体环境；沿线文字保留为母版。")
    installed = {f.casefold(): f for f in QFontDatabase.families()}
    for status, name in (("primary", master.font_family),("substituted",master.fallback_family)):
        if name is None:
            continue
        family = installed.get(name.casefold())
        try:
            if family is None:
                raise _Unavailable("missing_font","未安装指定字体。")
            inks = _placed(master,family,min(available_elements,_MAX_ELEMENTS))
        except _Unavailable as e:
            codes = [f"U+{n:04X}" for n in e.missing[:32]]
            report["attempts"].append(dict(family=name,status=e.status,missing_codepoints=codes))
            if e.status not in ("missing_font","missing_glyph"):
                return unknown(e.status,str(e))
            continue
        except (ValueError, OverflowError) as e:
            return unknown("display_limit",str(e))
        collision, indices = _clearance(inks)
        path = QPainterPath()
        path.setFillRule(Qt.FillRule.WindingFill)
        for ink in inks:
            path.addPath(ink.path)
        message = ("沿线字形采用指定字体：" if status=="primary" else "整段沿线字形采用明确替代字体：")+family+"。"
        if collision != "separated_ink_boxes":
            message += ("字形包围框可能接触，不能确认字间分离；暂不生成副本。" if indices
                        else "字间分离核对预算不足；暂不生成副本。")
        return Display(path,{**report,"status":status,"used_family":family,"message":message,
                             "ink_sha256":_fingerprint(inks),"collision_status":collision,
                             "collision_indices":indices}), tuple(inks)
    failure = next((d for d in report["attempts"] if d["status"]=="missing_glyph"),report["attempts"][0])
    report["missing_codepoints"] = failure["missing_codepoints"]
    return unknown(failure["status"],"无法用指定或明确替代的同一字体显示全部字符；交叉框不是字形。")


def render_path_text(master, *, available_elements=_MAX_ELEMENTS):
    return _display(master,available_elements)[0]


def _subpaths(path, tolerance, remaining):
    """Flatten *each* closed glyph subpath, keeping order, winding and counters.

    Never use Qt's fill-polygon conversion: it can add bridging edges between a
    counter and its shell. Endpoints must already close; no automatic repair.
    """
    verbs = QPainterPath.ElementType
    pts = []
    def p(i):
        e = path.elementAt(i)
        if not isfinite(e.x) or not isfinite(e.y):
            raise ValueError("字形轮廓含非有限数。")
        return (e.x, -e.y)
    def append(q):
        nonlocal remaining
        if pts and q == pts[-1]:
            return
        remaining -= 1
        if remaining < 0 or len(pts) > MAX_EDIT_VERTICES:
            raise ValueError("字形副本顶点数超出可编辑范围。")
        pts.append(q)
    def finish():
        if len(pts)<4 or pts[0]!=pts[-1]:
            raise ValueError("字形子轮廓未明确闭合，或已退化；不能自动补线。")
        coords=pts[:-1]
        if len(coords)>MAX_EDIT_VERTICES or len(set(coords))!=len(coords):
            raise ValueError("字形子轮廓存在重复点或超出可编辑范围。")
        # Use translated coordinates and exact signs; reject zero signed area,
        # including rings that collapse through the conversion precision.
        ox,oy = map(Fraction,coords[0])
        rel=[(Fraction(x)-ox,Fraction(y)-oy) for x,y in coords]
        if not sum(a*d-b*c for (a,b),(c,d) in zip(rel,rel[1:]+rel[:1],strict=True)):
            raise ValueError("字形子轮廓没有可辨别的面积。")
        poly=Polyline(tuple(Vertex(*q) for q in coords),closed=True)
        validate_extents(poly)
        return poly
    i=0
    while i<path.elementCount():
        e=path.elementAt(i)
        if e.type==verbs.MoveToElement:
            if len(pts)>1:
                yield finish()
            pts=[]
            append(p(i))
        elif e.type==verbs.LineToElement and pts:
            append(p(i))
        elif (e.type==verbs.CurveToElement and pts and i+2<path.elementCount()
              and all(path.elementAt(j).type==verbs.CurveToDataElement for j in (i+1,i+2))):
            for q in flatten_bezier((pts[-1],p(i),p(i+1),p(i+2)),tolerance):
                append(q)
            i+=2
        else:
            raise ValueError("无法保留此字形子轮廓的路径段。")
        i+=1
    if len(pts)>1:
        yield finish()


def outline_copies(master):
    """Produce design polylines only. The caller owns explicit confirmation and licensing."""
    display, inks = _display(master,_MAX_ELEMENTS)
    if not inks or display.report["collision_status"]!="separated_ink_boxes":
        raise ValueError(display.report["message"])
    tolerance=min(_MAX_CHORD_MM,master.height_mm/2048)
    rings=[]
    remaining=_MAX_VERTICES
    digest=sha256(b"a212/design-outline-copy/v1")
    for ink in inks:
        # Do not assert a mm chord bound at a location whose floating precision
        # is too coarse to represent even that error. Do not lose tiny counters.
        if tolerance<=0 or ink.error>=tolerance/4:
            raise ValueError("当前位置不能可靠表达字形副本的弦差。")
        n=len(rings)
        for ring in _subpaths(ink.path,tolerance,remaining):
            remaining-=len(ring.vertices)
            if remaining<0 or len(rings)>=_MAX_RINGS:
                raise ValueError("整段文字轮廓副本过于复杂。")
            digest.update(pack(">II",ink.index,len(ring.vertices)))
            for v in ring.vertices:
                digest.update(pack(">dd",v.x,v.y))
            rings.append(ring)
        if len(rings)==n:
            raise ValueError("可见字形没有独立闭合的轮廓副本。")
    return tuple(rings), {**display.report,"copy_sha256":digest.hexdigest(),"chord_error_mm":tolerance,
                          "copy_ring_count":len(rings),"copy_vertex_count":_MAX_VERTICES-remaining,
                          "copy_kind":"independent_closed_design_polylines","topology_verified":False}
