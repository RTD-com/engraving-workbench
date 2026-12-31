"""Mouse tools for sculpt colour/finish. Section and property queries are never edits."""
from math import floor
from PySide6.QtCore import QObject, QPointF, Qt, Slot
from PySide6.QtGui import QColor, QImage, QPainter, QPen, QPixmap
from PySide6.QtWidgets import (QComboBox,QDialog,QDialogButtonBox,QFormLayout,QLabel,
                               QLineEdit,QPushButton,QSpinBox,QVBoxLayout)
from .document import WorkbenchError
from .geometry import Line
from .sculpt_brush import _bounds
from .sculpt_brush_panel import StrokePad, area, brush_pixmap,screen
from .sculpt_layer_panel import LAYER_NAMES,_combo,_numbers,_review_text

NAMES={"seed_color":"相邻同色填色","level_color":"按基点等高填色","polish":"整体磨光一遍"}


def difference_image(g,before,after,channel):
    """Overlay every actually changed sample; cyan never claims a raw triplet is RGB."""
    pix=brush_pixmap(g,after)
    a,b=(before.labels,after.labels) if channel=="raw_swatch" else (before.flow,after.flow)
    painter=QPainter(pix)
    try:
        painter.setPen(QPen(QColor("#00d6b6"),2))
        cells=set()
        for i in range(g.count):
            if a[i*4:i*4+4]==b[i*4:i*4+4]:continue
            row,col=divmod(i,g.nx)
            pos=screen(g,g.origin_xy_mm[0]+col*g.pitch_xy_mm[0],g.origin_xy_mm[1]+row*g.pitch_xy_mm[1])
            cells.add((floor(pos.x()),floor(pos.y())))
        for x,y in cells:painter.drawPoint(x,y)
    finally:painter.end()
    return pix


def swatch_view(g,r):
    """Optional *explicit* screen mapping; not a claim about source colour encoding."""
    pix=brush_pixmap(g,r);rect,_=area(g)
    width=max(1,min(g.nx,round(rect.width())));height=max(1,min(g.ny,round(rect.height())))
    im=QImage(width,height,QImage.Format.Format_RGB32)
    for y in range(height):
        row=g.ny-1-min(g.ny-1,floor((y+.5)*g.ny/height))
        for x in range(width):
            col=min(g.nx-1,floor((x+.5)*g.nx/width));j=4*(row*g.nx+col)
            # Unknown samples are patterned grey, not an implicit (0,0,0).
            v=65 if (x+y)%2 else 105
            color=QColor(*r.labels[j+1:j+4]) if r.labels[j] else QColor(v,v,v)
            im.setPixelColor(x,y,color)
    painter=QPainter(pix)
    try:painter.drawImage(rect,im)
    finally:painter.end()
    return pix


def _grids(d):
    box=QComboBox()
    models={r.grid_id for r in d.sculpt_layers}
    for g in d.height_grids:
        if g.id in models:box.addItem(g.name+" · "+g.id,g.id)
    return box


def open_effect(w):
    c=w.commands;d=c.document.drawing;guard=c.guard()
    form=w._command_form("雕塑着色与磨光")
    if not form:return
    dlg,layout,rows=form
    grid=_grids(d);mode=_combo(NAMES);cell=QLineEdit();pad=StrokePad()
    cell.setObjectName("effectSeed");mode.setObjectName("effectMode")
    cell.setPlaceholderText("行,列（零基）；也可点下图")
    swatch=QLineEdit();swatch.setPlaceholderText("三个原始字节，例如 12,34,56")
    side=_combo({"at_least":"不低于基点","at_most":"不高于基点"})
    strength=QLineEdit("0.5");pic=QLabel();detail=QLabel()
    detail.setWordWrap(True);detail.setTextFormat(Qt.TextFormat.PlainText)
    for label,x in (("雕塑副本",grid),("操作",mode),("点取基点",pad),("基点行列",cell),("新色样",swatch),
                    ("等高范围",side),("磨光强度 (0,1]",strength),("青色：实际改变的位置",pic),("",detail)):
        rows.addRow(label,x)
    key=None
    def clear(*_):
        nonlocal key
        if key:c._drop_sculpt(key)
        key=None;pic.clear();detail.clear()
        if getattr(dlg,"_preview_confirm",None) is not None:dlg._preview_confirm.setEnabled(False)
    def bind(*_):
        clear();cell.clear()
        g=next((x for x in d.height_grids if x.id==grid.currentData()),None)
        if g is None:pad.bind();return
        try:_bounds(g)
        except ValueError as e:pad.bind();detail.setText(str(e));return
        pad.bind(g,next(r for r in d.sculpt_layers if r.grid_id==g.id))
    def picked():
        if not pad.path or pad.dragging:return
        g=pad.g
        # Mouse picks nearest sample; exact midpoint goes to the larger index.
        col,row=(floor((v-o)/p+.5) for v,o,p in zip(pad.path[-1],g.origin_xy_mm,g.pitch_xy_mm))
        if 0<=row<g.ny and 0<=col<g.nx:cell.setText(f"{row},{col}")
        else:cell.clear();detail.setText("拾取点不在模型采样域。")
    def options(*_):
        clear();m=mode.currentData()
        for v in (pad,swatch,cell):v.setEnabled(m!="polish")
        side.setEnabled(m=="level_color");strength.setEnabled(m=="polish")
    for box in (cell,swatch,strength):box.textChanged.connect(clear)
    def clear_pick():
        clear();cell.clear()
    pad.strokeChanged.connect(clear_pick);pad.strokeFinished.connect(picked)
    side.currentIndexChanged.connect(clear);mode.currentIndexChanged.connect(options)
    grid.currentIndexChanged.connect(bind);bind();options()
    def prepare():
        nonlocal key
        if pad.dragging:raise ValueError("鼠标拾取尚未结束。")
        m=mode.currentData()
        args={"strength":float(strength.text())} if m=="polish" else {"cell":_numbers(cell,int),"swatch":_numbers(swatch,int)}
        if m=="level_color":args["side"]=side.currentData()
        result=c.preview_sculpt_effect(m,grid.currentData(),**args,**guard)
        key=result["sculpt_preview_id"];candidate=c._sculpt_ticket.candidate
        k=grid.currentData()
        g=next(x for x in candidate.height_grids if x.id==k)
        old=next(x for x in d.sculpt_layers if x.grid_id==k);new=next(x for x in candidate.sculpt_layers if x.grid_id==k)
        pic.setPixmap(difference_image(g,old,new,result["changed_channel"]))
        detail.setText(_review_text(result))
        return {"preview":[],"preview_status":"仅候选；青色标出更改。"}
    def confirm():
        c._commit_sculpt(key);return {"notice":"已修改雕塑模型，可一次撤销。"}
    w._command_buttons(dlg,layout,confirm,preview=prepare,preview_required=True,guard=guard)
    dlg.finished.connect(clear);dlg.open();return dlg


def _chart(samples):
    pix=QPixmap(350,112);pix.fill(QColor("#25282b"))
    vals=[v["height_mm"] for v in samples];low,high=min(vals),max(vals)
    pts=[QPointF(5+i*340/(len(vals)-1),56 if low==high else 106-100*(z-low)/(high-low)) for i,z in enumerate(vals)]
    painter=QPainter(pix)
    try:
        painter.setPen(QPen(QColor("#78e7cc"),2))
        for a,b in zip(pts,pts[1:]):painter.drawLine(a,b)
    finally:painter.end()
    return pix


class SectionDialog(QDialog):
    def __init__(self,w):
        super().__init__(w)
        self.c=w.commands;self.doc=self.c.document;self.rev=self.doc.revision
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose);self.setWindowTitle("雕塑截面与属性（只读）")
        d=self.doc.drawing
        self.grid=_grids(d);self.layer=_combo(LAYER_NAMES);self.layer.setCurrentIndex(2)
        self.start=QLineEdit();self.end=QLineEdit();self.pad=StrokePad()
        self.display=_combo({"height":"高度灰度","swatch":"将三字节依次映射至屏幕 R/G/B（灰纹：未知）"})
        self.count=QSpinBox();self.count.setRange(2,256);self.count.setValue(33)
        self.line=QComboBox();self.line.addItem("鼠标拖出有向截线，或输入两端 XY",None)
        visible={l.name.casefold() for l in d.layers if l.visible}
        for e in d.entities:
            if e.layer.casefold() in visible and isinstance(e.geometry,Line):
                self.line.addItem(e.id,(e.geometry.start,e.geometry.end))
        self.prop=QLabel();self.result=QLabel();self.pic=QLabel()
        for label in (self.prop,self.result):label.setWordWrap(True);label.setTextFormat(Qt.TextFormat.PlainText)
        box=QVBoxLayout(self);form=QFormLayout();box.addLayout(form)
        for label,v in (("模型",self.grid),("属性",self.prop),("层",self.layer),("仅显示，不改工程",self.display),("使用已有直线",self.line),
                        ("拖动起点 → 终点",self.pad),("起点 XY mm",self.start),("终点 XY mm",self.end),
                        ("有向等距采样数",self.count),("截面形状（自适应纵向比例）",self.pic),("",self.result)):
            form.addRow(label,v)
        run=QPushButton("提取只读截面");box.addWidget(run);run.clicked.connect(self.read_section)
        close=QDialogButtonBox(QDialogButtonBox.StandardButton.Close,self);box.addWidget(close)
        close.rejected.connect(self.reject)
        self.conn=w._document_refreshed.connect(self.refresh);self.finished.connect(self.detach)
        self.pad.strokeChanged.connect(self.start_pick);self.pad.strokeFinished.connect(self.from_pad)
        self.display.currentIndexChanged.connect(self.paint_mode)
        self.line.currentIndexChanged.connect(self.from_line);self.grid.currentIndexChanged.connect(self.bind)
        self.layer.currentIndexChanged.connect(self.invalidate);self.count.valueChanged.connect(self.invalidate)
        for edit in (self.start,self.end):edit.textChanged.connect(self.invalidate)
        self.bind()

    @Slot(int)
    def detach(self,_):
        conn,self.conn=self.conn,None
        if conn is not None:QObject.disconnect(conn)

    def current(self):
        return self.c.document is self.doc and self.rev==self.doc.revision

    @Slot()
    def invalidate(self):
        self.pic.clear();self.result.clear()

    @Slot()
    def refresh(self):
        if not self.current():
            self.invalidate();self.pad.bind();self.prop.setText("工程已变化，请重开检查。")

    @Slot()
    def bind(self):
        self.invalidate();self.start.clear();self.end.clear();self.line.setCurrentIndex(0);self.pad.bind()
        if not self.current():self.refresh();return
        k=self.grid.currentData()
        if k is None:self.prop.setText("请先创建雕塑副本。");return
        try:
            v=self.c.inspect_sculpt_properties(self.doc.id,k)
            d=self.doc.drawing;g=next(x for x in d.height_grids if x.id==k)
            self.pad.bind(g,next(x for x in d.sculpt_layers if x.grid_id==k));self.paint_mode()
            self.prop.setText(f"{v['vertices']} 点，行列 {v['shape_yx']}，XY 跨度 {v['span_xy_mm']} mm；"
                              f"步距 {v['pitch_xy_mm']} mm，高度 {v['composite_range_mm']} mm；"
                              f"基准 {v['z_basis']} / {v['z_datum_mm']}，未知色样 {v['unknown_swatch_count']}。")
        except (ValueError,WorkbenchError) as e:self.prop.setText(str(e))

    @Slot()
    def paint_mode(self):
        if not self.current():self.refresh();return
        g=self.pad.g
        if g is not None:
            r=next(x for x in self.doc.drawing.sculpt_layers if x.grid_id==g.id)
            self.pad.bg=swatch_view(g,r) if self.display.currentData()=="swatch" else brush_pixmap(g,r)
            self.pad.update()

    @Slot()
    def start_pick(self):
        self.invalidate();self.line.setCurrentIndex(0);self.start.clear();self.end.clear()

    def set_points(self,a,b):
        for edit,p in ((self.start,a),(self.end,b)):edit.setText(",".join(repr(float(v)) for v in p))

    @Slot()
    def from_pad(self):
        if self.pad.path and not self.pad.dragging:
            self.line.setCurrentIndex(0);self.set_points(self.pad.path[0],self.pad.path[-1])

    @Slot()
    def from_line(self):
        self.invalidate()
        ends=self.line.currentData()
        if ends is not None:self.set_points(*ends)
        else:self.start.clear();self.end.clear()

    @Slot()
    def read_section(self):
        self.invalidate()
        if not self.current():self.refresh();return
        try:
            if self.pad.dragging:raise ValueError("请先释放鼠标。")
            v=self.c.inspect_sculpt_section(self.doc.id,self.grid.currentData(),_numbers(self.start,float),
                                           _numbers(self.end,float),self.layer.currentData(),self.count.value())
            rows=v["samples"];self.pic.setPixmap(_chart(rows));first,last=rows[0],rows[-1]
            self.result.setText(f"{len(rows)} 点，域内长度 {last['distance_from_clipped_start_mm']:g} mm，"
                                f"首末高度 {first['height_mm']:g} → {last['height_mm']:g} mm；"
                                f"{'已裁到模型域内' if v['clipped'] else '整段在域内'}。仅设计采样截面。")
        except (ValueError,WorkbenchError) as e:self.result.setText(str(e))


def open_section(w):
    dlg=SectionDialog(w);dlg.open();return dlg
