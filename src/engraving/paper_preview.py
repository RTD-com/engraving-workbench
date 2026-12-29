"""Single-sheet screen proof of design art. No document edits, output files or printer API."""
from dataclasses import dataclass, field
from math import isfinite

from PySide6.QtCore import QPointF, QRectF, QSize, Qt
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QWidget

from .canvas import drawing_path, line_color
from .design_paint_display import project as project_paints
from .dimension_display import Overlay, guide_segments
from .dimension_records import project as dimension_reading
from .document import WorkbenchError
from .editable_text import EditableText
from .editable_text_display import _frame, render_text
from .geometry import (Arc, BezierPath, Bounds, Circle, CurveChain, DesignPoint, Ellipse, Line, Polyline,
                       bounds_of, translate)
from .geometry_review import BLOCKING, REASONS, check_similarity, review_geometry
from .path_text import PathText
from .path_text_workflow import baseline_state


# Limits of this in-memory proof, not physical limits or manufacturing tolerances.
MAX_SCAN = 100_000
MAX_OBJECTS = 2048
MAX_SOURCE_UNITS = 32_768
MAX_PATH_ELEMENTS = 160_000
MAX_FILL_GROUPS = 32
_SHAPES = (Arc, BezierPath, Circle, CurveChain, DesignPoint, Ellipse, Line, Polyline,
           EditableText, PathText)


def _fail(message, code="INVALID_PAPER_PREVIEW"):
    raise WorkbenchError(code, message)


def _number(v):
    if type(v) not in (float, int):
        _fail("纸张、边距和比例只接受有限数值。")
    try:
        n = float(v)
    except OverflowError:
        _fail("纸张、边距或比例超出可表示范围。")
    if not isfinite(n) or (type(v) is int and n != v):
        _fail("纸张、边距或比例无法精确表示为有限值。")
    return n


def _numbers(values, length):
    if type(values) not in (tuple, list) or len(values) != length:
        _fail("须明确纸张宽、高以及左、上、右、下四个边距（mm）。")
    return tuple(map(_number, values))


def _budget(s):
    if type(s) not in _SHAPES:
        _fail(f"尚不能在纸面显示 {type(s).__name__}；不会用包围框代替。", "UNSUPPORTED_GEOMETRY")
    if isinstance(s, Polyline):
        return len(s.vertices)
    if isinstance(s, BezierPath):
        return len(s.points)
    if isinstance(s, CurveChain):
        return 1 + 3 * len(s.steps)
    if isinstance(s, EditableText):
        return 1 + len(s.text)
    return 1


@dataclass
class _DisplayPart:
    """Small adapter for A213's even-odd face and stacking projection; no scene/picking."""
    curve: QPainterPath
    color: QColor
    kind: str = "stroke"
    style: object = None
    face: QPainterPath | None = None
    slot: int = 0

    def path(self):
        return self.curve

    def apply_design_paint(self, style, face, slot):
        self.style, self.face, self.slot = style, face, slot


@dataclass(frozen=True, slots=True)
class _Mark:
    path: QPainterPath
    kind: str
    color: QColor
    face: QPainterPath | None
    fill: QColor | None


@dataclass(frozen=True, slots=True)
class _Annotation:
    text: str
    paper_rect: tuple  # x, y, width, height; not entity geometry
    guides: tuple


def _dimensions(drawing, by_id, items):
    """Only inspect measurements when every reference belongs to this proof."""
    included = {e.id for e in items}
    out = []
    missing = outside = invalid = work = 0
    if len(drawing.dimensions) > 256:
        _fail("标注记录超过纸面预算。", "TOO_COMPLEX")
    for dim in drawing.dimensions:
        if any(k not in by_id for k in dim.ids):
            missing += 1
            continue
        if not included.issuperset(dim.ids):
            outside += 1  # no IDs, placements or readings for hidden/unselected refs
            continue
        work += sum(_budget(by_id[k].geometry) for k in dim.ids)
        if work > 2*MAX_SOURCE_UNITS:
            _fail("重复复核标注的几何量超出纸面预算。", "TOO_COMPLEX")
        reading = dimension_reading(dim,by_id)
        if reading["state"] != "current":
            invalid += 1
            continue
        row = Overlay(dim.id,dim.kind,"current",reading["text"],dim.placement_mm,
                      tuple(tuple(p) for p in reading["measurement"]["points_mm"]))
        guides = tuple(guide_segments(row))
        if not all(isfinite(v) for seg in guides for point in seg for v in point):
            invalid += 1
            continue
        # Fixed paper-size UI label, independent of layout renderer or printer.
        out.append((row.text,row.placement,max(4.,2.6*len(row.text)),3.2,guides))
    return out, (outside,missing,invalid)


@dataclass(frozen=True, slots=True)
class PaperPreview:
    """A detached snapshot. Bounds are mathematical geometry / text layout, not physical ink."""
    scope: str
    entity_ids: tuple
    page_size_mm: tuple
    margins_mm: tuple
    scale_denominator: float
    fit: bool
    model_bounds_mm: tuple  # left, bottom, right, top in project XY (+Y up)
    paper_bounds_mm: tuple  # left, top, right, bottom measured from top-left of paper (+Y down)
    content_bounds_mm: tuple  # including active dimension guides and paper-size label boxes
    clipped: bool
    skipped_dimensions: tuple  # outside scope, missing refs, invalid measurements
    point_count: int
    notices: tuple
    _marks: tuple = field(repr=False, compare=False)
    _annotations: tuple = field(repr=False, compare=False)

    @property
    def dimension_count(self):
        return len(self._annotations)

    def project_mm(self, x, y):
        """Paper position (mm), from paper's top-left. Subtract model anchor before scale."""
        l, _, _, t = self.model_bounds_mm
        a, b, _, _ = self.paper_bounds_mm
        return a + (x-l)/self.scale_denominator, b + (t-y)/self.scale_denominator

    def as_dict(self):
        """A bounded machine-readable review, never Qt paths, text content or a print ticket."""
        return {
            "scope":self.scope, "entity_count":len(self.entity_ids), "entity_ids":list(self.entity_ids[:64]),
            "entity_ids_truncated":len(self.entity_ids)>64, "page_size_mm":list(self.page_size_mm),
            "margins_ltrb_mm":list(self.margins_mm), "model_bounds_xyxy_mm":list(self.model_bounds_mm),
            "paper_bounds_ltrb_mm":list(self.paper_bounds_mm), "paper_origin":"top_left_y_down",
            "placement":"center_in_margin_box", "scale_denominator":self.scale_denominator,
            "scale_convention":"model_mm_per_paper_mm", "fit":self.fit, "clipped":self.clipped,
            "content_bounds_ltrb_mm":list(self.content_bounds_mm),
            "dimensions_included":self.dimension_count, "dimensions_excluded":sum(self.skipped_dimensions),
            "dimensions_out_of_scope":self.skipped_dimensions[0], "dimensions_missing":self.skipped_dimensions[1],
            "dimensions_invalid":self.skipped_dimensions[2], "point_markers":self.point_count,
            "excluded_types":["cam_operation","toolpath","relief","reference_raster","canvas_overlay"],
            "notice_count":len(self.notices), "notices":list(self.notices[:16]),
            "notices_truncated":len(self.notices)>16, "preview_only":True,
            "device_access":False, "physical_scale_verified":False,
        }

    def summary(self):
        def f(n):
            return str(int(n)) if abs(n) < 10**15 and n == int(n) else repr(n)
        def box(row):
            return ", ".join(map(f, row))
        w, h = self.page_size_mm
        l, t, r, b = self.margins_mm
        x, y, _, _ = self.paper_bounds_mm
        ml, _, _, mt = self.model_bounds_mm
        lines = [
            ("全部可见设计" if self.scope == "visible" else "仅当前选区") + f"：{len(self.entity_ids)} 个对象。",
            f"纸张 {f(w)} × {f(h)} mm；边距左/上/右/下 {box((l,t,r,b))} mm。",
            ("显式适配" if self.fit else "固定比例") + f" 1:{f(self.scale_denominator)}（纸上 1 mm 对应模型 {f(self.scale_denominator)} mm）；图形在页边距内居中。",
            f"模型范围（左/下/右/上）{box(self.model_bounds_mm)} mm；模型左上 ({f(ml)}, {f(mt)}) → 纸上 ({f(x)}, {f(y)}) mm。",
            f"纸上范围（左/上/右/下）{box(self.paper_bounds_mm)} mm；原点为纸张左上，向右、向下为正。",
            f"含标注的纸上范围（左/上/右/下）{box(self.content_bounds_mm)} mm。",
            ("超出页边距，超出部分已裁切，未另行缩放。" if self.clipped else "内容范围在页边距内。"),
            f"二维设计及当前关联标注 {self.dimension_count} 项。未绘标注：跨范围或不可见 {self.skipped_dimensions[0]}、引用缺失 {self.skipped_dimensions[1]}、测量无效 {self.skipped_dimensions[2]}。",
            "标注用引线及 3.2 mm 高标签框表示，界面字体仅供预览；不属于切削几何。未包含刀路、浮雕、底图或画布辅助项。",
            "包围范围按几何及文字排版框计算，不含屏幕线宽；实纸比例须本地打印后量测。",
        ]
        for annotation in self._annotations[:8]:
            lines.append("关联标注：" + annotation.text)
        if self.dimension_count > 8:
            lines.append(f"另有 {self.dimension_count-8} 项标注已绘于纸面。")
        if self.point_count:
            lines.append(f"{self.point_count} 个设计点用位置标记表示；标记不是实体直径。")
        lines.extend(self.notices[:16])
        if len(self.notices) > 16:
            lines.append(f"另有 {len(self.notices)-16} 项显示提示未列出；请缩小选区逐项复核。")
        return "\n".join(lines)

    def _draw_sheet(self, p):
        """Paint into an already-open widget painter whose local units are paper mm."""
        w, h = self.page_size_mm
        l, t, r, b = self.margins_mm
        p.fillRect(QRectF(0, 0, w, h), Qt.GlobalColor.white)
        area = QRectF(l, t, w-l-r, h-t-b)
        p.save()
        try:
            p.setClipRect(area, Qt.ClipOperation.IntersectClip)
            p.setRenderHint(QPainter.RenderHint.Antialiasing)
            for m in self._marks:
                if m.face is not None:
                    p.fillPath(m.face, m.fill)
                if not m.color.alpha():
                    continue
                if m.kind == "glyph":
                    p.fillPath(m.path, m.color)
                else:
                    pen = QPen(m.color, 1.0)
                    pen.setCosmetic(True)
                    if m.kind == "point":
                        # Print-proof symbol, not a new model circle.
                        p.setPen(pen)
                        q = m.path.currentPosition()
                        p.drawLine(q-QPointF(.6,0), q+QPointF(.6,0))
                        p.drawLine(q-QPointF(0,.6), q+QPointF(0,.6))
                    else:
                        p.strokePath(m.path, pen)
            if self._annotations:
                guide_pen = QPen(QColor("#316a72"), 1)
                guide_pen.setCosmetic(True)
                p.setPen(guide_pen)
                font = QFont(p.font())
                font.setPixelSize(64)
                for row in self._annotations:
                    for a,b in row.guides:
                        p.drawLine(QPointF(*a),QPointF(*b))
                    tx,ty,tw,th = row.paper_rect
                    path = QPainterPath()
                    path.addText(QPointF(0.0,0.0),font,row.text)
                    rect = path.boundingRect()
                    if rect.width() <= 0 or rect.height() <= 0:
                        continue
                    p.save()
                    try:
                        p.setClipRect(QRectF(tx,ty,tw,th),Qt.ClipOperation.IntersectClip)
                        ink_scale = min((tw-.4)/rect.width(),(th-.4)/rect.height())
                        p.translate(tx+.2,ty+.2)
                        p.scale(ink_scale,ink_scale)
                        p.translate(-rect.left(),-rect.top())
                        p.fillPath(path,guide_pen.color())
                    finally:
                        p.restore()
        finally:
            p.restore()
        edge = QPen(QColor("#93a1ac"), 1, Qt.PenStyle.DashLine)
        edge.setCosmetic(True)
        p.setPen(edge)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRect(area)


def _selection(drawing, selected_ids):
    if len(drawing.entities) > MAX_SCAN or len(drawing.layers) > MAX_SCAN:
        _fail("图纸超过本次读取预算，请先在独立工程中缩小范围。", "TOO_COMPLEX")
    layers = {l.name.casefold(): l for l in drawing.layers}
    by_id = {e.id: e for e in drawing.entities}
    if len(by_id) != len(drawing.entities) or len(layers) != len(drawing.layers):
        _fail("对象或图层标识不唯一，不能确认纸面范围。")
    if selected_ids is not None:
        if type(selected_ids) not in (tuple,list) or not 1 <= len(selected_ids) <= MAX_OBJECTS:
            _fail("选区必须明确、非空且在预览数量上限内；不会改为预览全图。")
        if any(type(k) is not str or k not in by_id for k in selected_ids) or len(set(selected_ids)) != len(selected_ids):
            _fail("选区含失效或重复的对象；请重新选择。", "STALE_SELECTION")
        ids = tuple(selected_ids)
        targets = set(ids)
    else:
        targets = None
    items = []
    # Artwork overlaps follow project order, not the order in which the user clicked.
    for e in drawing.entities:
        if targets is not None and e.id not in targets:
            continue
        layer = layers.get(e.layer.casefold())
        if layer is None:
            _fail("缺少对象所属图层，不能确定可见性。")
        if not layer.visible:
            if targets is not None:
                _fail(f"所选对象 {e.id} 不可见；不会替换或跳过。", "STALE_SELECTION")
            continue
        if len(items) >= MAX_OBJECTS:
            _fail("可见对象超过纸面预算，请改选较少的对象。", "TOO_COMPLEX")
        if not isinstance(e.id,str) or not 1 <= len(e.id) <= 128 or not e.id.isprintable():
            _fail("对象标识无效，不能生成有界纸面报告。")
        items.append(e)
    if not items:
        _fail("没有可预览的可见二维设计对象。", "EMPTY_SELECTION")
    return layers, by_id, items, (tuple(e.id for e in items) if targets is None else ids)


def _paper_path(path, origin, denom):
    """Mapping via represented control points; no implicit polygonization or curve fitting."""
    out = QPainterPath(path)
    x0, y0 = origin
    previous = None
    for i in range(path.elementCount()):
        el = path.elementAt(i)
        new = (x0 + el.x/denom, y0 + el.y/denom)
        old = (el.x, el.y)
        if not all(map(isfinite, new)) or (previous and old != previous[0] and new == previous[1]):
            _fail("置于纸面后控制点溢出或合并；请调整页距或比例。", "PAPER_PRECISION")
        out.setElementPositionAt(i, *new)
        previous = (old, new)
    return out


def _build(drawing, selected_ids, page_size_mm, margins_mm, scale_denominator, fit):
    w, h = _numbers(page_size_mm, 2)
    l, t, r, b = _numbers(margins_mm, 4)
    den = _number(scale_denominator)
    if type(fit) is not bool or min(l,t,r,b) < 0 or not (0 < w <= 10000 and 0 < h <= 10000 and den > 0):
        _fail("纸张宽、高须在 (0, 10000] mm；比例分母须为正数，边距不得为负。")
    aw, ah = w-l-r, h-t-b
    if aw <= 0 or ah <= 0 or l+aw == l or t+ah == t:
        _fail("纸张扣除四个边距后必须留有可表示的正面积。")
    layers, by_id, items, ids = _selection(drawing, selected_ids)
    units = sum(_budget(e.geometry) for e in items)
    if units > MAX_SOURCE_UNITS:
        _fail("对象复杂度超过纸面预算，请缩小选区。", "TOO_COMPLEX")
    bounds = None
    for e in items:
        s = e.geometry
        if not isinstance(s, EditableText):
            for issue in review_geometry(s, bounded=False)["issues"]:
                if issue["code"] in BLOCKING:
                    _fail(f"{e.id}：{REASONS[issue['code']]}不绘制替代轮廓。", "PAPER_PRECISION")
        one = bounds_of(s)
        bounds = one if bounds is None else bounds.union(one)
    mw, mh = bounds.width, bounds.height
    if not all(map(isfinite,(mw,mh))) or min(mw,mh) < 0:
        _fail("模型毫米范围不可表示。", "PAPER_PRECISION")
    dimension_rows, skipped = _dimensions(drawing,by_id,items)
    envelope = bounds
    for _, at, _, _, guides in dimension_rows:
        for px,py in (at, *(p for seg in guides for p in seg)):
            envelope = envelope.union(Bounds(px,py,px,py))
    if fit:
        # Reserve room for the largest fixed label. Uniform, conservative fit;
        # never shrink labels or change model proportions to gain space.
        avail_x = aw-max((row[2] for row in dimension_rows),default=0.)
        avail_y = ah-max((row[3] for row in dimension_rows),default=0.)
        if min(avail_x,avail_y) <= 0:
            _fail("标签自身的纸面尺寸已达到或超过页边距可用区域。请改变纸张或边距。")
        if not (envelope.width or envelope.height):
            _fail("单个位置没有可适配的宽高；请选择固定比例。")
        den = max(envelope.width/avail_x,envelope.height/avail_y)
    if not isfinite(den) or den <= 0:
        _fail("比例超出可表示范围。", "PAPER_PRECISION")
    ml, mt = bounds.min_x, bounds.max_y
    def offset(px,py):
        return (px-ml)/den,(mt-py)/den
    pw, ph = mw/den, mh/den
    left,top = offset(envelope.min_x,envelope.max_y)
    right,bottom = offset(envelope.max_x,envelope.min_y)
    for _, at, width, height, _ in dimension_rows:
        dx,dy = offset(*at)
        right,top = max(right,dx+width),min(top,dy-height)
    cw,ch = right-left,bottom-top
    x, y = l + (aw-cw)/2-left, t + (ah-ch)/2-top
    if (not all(map(isfinite,(x,y,x+pw,y+ph,x+left,y+top,x+right,y+bottom))) or
            (mw and not x+pw > x) or (mh and not y+ph > y)):
        _fail("纸上宽高不可区分或溢出，请调整比例。", "PAPER_PRECISION")

    parts, notices, points, cost = {}, [], 0, 0
    for e in items:
        s = e.geometry
        aci = e.color if 1 <= e.color <= 255 else layers[e.layer.casefold()].color
        kind = "stroke"
        if isinstance(s, EditableText):
            if isinstance(s, PathText) and baseline_state(s,by_id) != "current":
                path, kind = _frame(s), "placeholder"
                notices.append(f"{e.id}：沿线文字基线失效；交叉框是排版占位，不是字形。")
            else:
                display = render_text(s, available_elements=MAX_PATH_ELEMENTS-cost)
                path, info = display.path, display.report
                kind = "glyph" if info["used_family"] is not None else "placeholder"
                if info["status"] != "primary" or info.get("collision_status") not in (None, "separated_ink_boxes"):
                    notices.append(f"{e.id}（{s.font_family}）：{info['message']}" +
                                   (" 交叉框不是字形。" if kind == "placeholder" else ""))
            # A211/212 provide paths in current world coordinates (scene Y down).
            path = path.translated(-ml, mt)
        else:
            relative = translate(s,(-ml,-mt))
            check_similarity(s,relative)
            path = drawing_path(relative)
            if isinstance(s,DesignPoint):
                kind, points = "point", points+1
            elif path.isEmpty():
                _fail(f"{e.id}：当前几何没有可辨识的纸面路径，不以包围框代替。", "PAPER_PRECISION")
        cost += path.elementCount()
        if cost > MAX_PATH_ELEMENTS:
            _fail("预览显示路径超过预算，请缩小选区。", "TOO_COMPLEX")
        parts[e.id] = _DisplayPart(path,line_color(aci),kind)

    # Never invent a solid face for a partially selected filled contour set.
    if len(drawing.design_paints) > 256:
        _fail("外观记录超过纸面预算。", "TOO_COMPLEX")
    paints = [p for p in drawing.design_paints if any(k in parts for k in p.ids)]
    active_keys = set(parts)
    if sum(p.fill_rgb is not None for p in paints) > MAX_FILL_GROUPS:
        _fail("填充组超过纸面预算，请缩小选区。", "TOO_COMPLEX")
    for p in paints:
        if not active_keys.issuperset(p.ids):
            _fail("请选齐外观组所有可见成员（包括孔）。预览不会补入或忽略组员。", "INCOMPLETE_PAINT_SELECTION")
    project_paints(paints,by_id,parts,{})
    for p in paints:
        if not all(parts[k].style is p for k in p.ids):
            _fail("当前外观绑定或填充边界无法复核；请重绑或取消外观后再预览。", "STALE_DESIGN_PAINT")

    marks = []
    for part in sorted(parts.values(),key=lambda v:v.slot):
        style = part.style
        color = QColor(style.stroke_rgb) if style and style.stroke_rgb is not None else QColor(part.color)
        alpha = style.opacity/100 if style else 1.
        color.setAlphaF(alpha if not style or style.stroke_visible else 0.)
        if part.kind == "placeholder":
            color = QColor("#945900")  # explicit diagnostic, not printed glyph ink
        face, fill = None, None
        if part.face is not None and alpha:
            face = _paper_path(part.face,(x,y),den)
            fill = QColor(style.fill_rgb)
            fill.setAlphaF(alpha)
        marks.append(_Mark(_paper_path(part.curve,(x,y),den), part.kind, color, face, fill))
    def paper(point):
        dx,dy = offset(*point)
        return x+dx,y+dy
    annotations = []
    for text, at, width, height, guides in dimension_rows:
        u,v = paper(at)
        if not (u+width > u and v-height < v):
            _fail("当前纸面坐标无法表示标注框，请调整比例。", "PAPER_PRECISION")
        annotations.append(_Annotation(text,(u,v-height,width,height),
                                       tuple((paper(a),paper(b)) for a,b in guides)))
    return PaperPreview("visible" if selected_ids is None else "selection", ids, (w,h), (l,t,r,b), den, fit,
                        (ml,bounds.min_y,bounds.max_x,mt), (x,y,x+pw,y+ph),
                        (x+left,y+top,x+right,y+bottom), not fit and (cw>aw or ch>ah),
                        skipped, points, tuple(notices), tuple(marks), tuple(annotations))


def build_paper_preview(drawing, *, selected_ids=None, page_size_mm=(210.,297.),
                        margins_mm=(10.,10.,10.,10.), scale_denominator=1., fit=False):
    """selected_ids=None means all visible; empty/partly hidden/unknown selection is an error."""
    try:
        return _build(drawing, selected_ids, page_size_mm, margins_mm, scale_denominator, fit)
    except (ValueError, ArithmeticError, IndexError) as err:
        raise WorkbenchError("INVALID_PAPER_PREVIEW", f"纸面预览中止：{err}") from err


class PaperPreviewWidget(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self._preview = None
        self.setMinimumSize(140,140)
        self.setAccessibleName("二维设计纸面预览")

    def sizeHint(self):
        return QSize(360,300)

    def set_preview(self, preview):
        if preview is not None and not isinstance(preview, PaperPreview):
            raise TypeError("需要纸面预览快照。")
        self._preview = preview
        self.update()

    def paintEvent(self, event):
        p = QPainter(self)
        try:
            p.fillRect(self.rect(),QColor("#dde3e8"))
            plan = self._preview
            if plan is None:
                p.setPen(QColor("#44515b"))
                p.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, "未生成纸面预览")
                return
            w, h = plan.page_size_mm
            scale = min((self.width()-16)/w, (self.height()-16)/h)
            if not isfinite(scale) or scale <= 0:
                return
            p.translate((self.width()-w*scale)/2, (self.height()-h*scale)/2)
            p.scale(scale,scale)
            plan._draw_sheet(p)
        finally:
            p.end()
