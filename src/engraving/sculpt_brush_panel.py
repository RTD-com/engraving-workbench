"""Sculpt XY sampling pad. Coordinates and circular footprint are in design mm."""
from math import floor
from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QImage, QPainter, QPen, QPixmap
from PySide6.QtWidgets import QComboBox, QLabel, QLineEdit, QWidget
from .sculpt_brush import MAX_KNOTS, _bounds
from .sculpt_layer_panel import _combo, _review_text
from .sculpt_layers import F

W, H = 360, 212
NAMES = {"raise":"增高", "lower":"降低", "smooth":"平滑"}


def area(g):
    # Include half a pitch each side. Aspect is physical even for nx==1/ny==1.
    dx,dy=g.pitch_xy_mm
    factor=min((W-12)/(g.nx*dx),(H-12)/(g.ny*dy))
    w,h=g.nx*dx*factor,g.ny*dy*factor
    return QRectF((W-w)/2,(H-h)/2,w,h),factor


def screen(g,x,y):
    rect,scale=area(g)
    return QPointF(rect.left()+((x-g.origin_xy_mm[0])+g.pitch_xy_mm[0]/2)*scale,
                   rect.bottom()-((y-g.origin_xy_mm[1])+g.pitch_xy_mm[1]/2)*scale)


def trace(painter,g,path):
    if not path:return
    painter.setPen(QPen(QColor("#bd5c16"),2))
    pts=[screen(g,*p) for p in path]
    if len(pts)==1:painter.drawPoint(pts[0])
    for a,b in zip(pts,pts[1:]):painter.drawLine(a,b)


def brush_pixmap(g,model,old=None,path=()):
    canvas=QPixmap(W,H);canvas.fill(QColor("#25282b"))
    rect,scale=area(g)
    # Always represent each changed cell in the overlay, including isolated
    # changes too small to survive downsampling of a wide raster.
    w=max(1,min(g.nx,round(rect.width())))
    h=max(1,min(g.ny,round(rect.height())))
    im=QImage(w,h,QImage.Format.Format_RGB32)
    vals=[v for (v,) in F.iter_unpack(g.elevations)]
    low,high=min(vals),max(vals)
    for py in range(h):
        row=g.ny-1-min(g.ny-1,floor((py+.5)*g.ny/h))
        for px in range(w):
            col=min(g.nx-1,floor((px+.5)*g.nx/w));i=row*g.nx+col
            gray=128 if high==low else round(32+190*(vals[i]-low)/(high-low))
            color=QColor(gray,gray,gray) if model.policy.allows(g,model.labels,i) else QColor(gray//2,gray//2,gray)
            im.setPixelColor(px,py,color)
    p=QPainter(canvas)
    try:
        p.drawImage(rect,im)
        trace(p,g,path)
        if old is not None:
            changed=set()
            for i in range(g.count):
                j=i*4
                if g.elevations[j:j+4]!=old.elevations[j:j+4]:
                    row,col=divmod(i,g.nx)
                    changed.add((floor(rect.left()+(col+.5)*g.pitch_xy_mm[0]*scale),
                                 floor(rect.bottom()-(row+.5)*g.pitch_xy_mm[1]*scale)))
            p.setPen(QPen(QColor("#00d6b6"),2))
            for x,y in changed:p.drawPoint(x,y)
    finally:
        p.end()
    return canvas


class StrokePad(QWidget):
    strokeChanged=Signal()
    strokeFinished=Signal()
    def __init__(self):
        super().__init__();self.setFixedSize(W,H);self.setObjectName("sculptStrokePad")
        self.g=self.bg=None;self.path=[];self.dragging=False;self.error=""
        self.setAccessibleName("雕塑笔迹绘图区，水平向右为正X，竖直向上为正Y")

    def bind(self,g=None,model=None):
        self.g=g;self.bg=brush_pixmap(g,model) if g is not None else None
        self.path=[];self.dragging=False;self.error="";self.update()

    def paintEvent(self,e):
        p=QPainter(self)
        try:
            p.fillRect(self.rect(),QColor("#25282b"))
            if self.bg is not None:
                p.drawPixmap(0,0,self.bg);trace(p,self.g,self.path)
            if self.error:
                p.setPen(QColor("#ffe08a"));p.drawText(self.rect(),Qt.AlignmentFlag.AlignCenter,self.error)
        finally:p.end()

    def append_point(self,pos):
        rect,scale=area(self.g)
        if not rect.contains(pos):
            self.error="笔迹越出模型显示框；请重新按下绘制。"
        else:
            ox,oy=self.g.origin_xy_mm;dx,dy=self.g.pitch_xy_mm
            pt=(ox+(pos.x()-rect.left())/scale-dx/2,oy+(rect.bottom()-pos.y())/scale-dy/2)
            if self.path and self.path[-1]==pt:return
            if len(self.path)<MAX_KNOTS:self.path.append(pt)
            else:self.error="单笔超过 256 点，请分笔绘制。"
        if self.error:self.path=[];self.dragging=False
        self.update()

    def mousePressEvent(self,e):
        if self.g is not None and e.button()==Qt.MouseButton.LeftButton:
            self.strokeChanged.emit();self.path=[];self.error="";self.dragging=True
            self.append_point(e.position());e.accept()

    def mouseMoveEvent(self,e):
        if self.dragging:self.append_point(e.position());e.accept()

    def mouseReleaseEvent(self,e):
        if self.dragging and e.button()==Qt.MouseButton.LeftButton:
            self.append_point(e.position());self.dragging=False;e.accept()
            if self.path and not self.error:self.strokeFinished.emit()


def open_brush(w):
    c=w.commands;guard=c.guard();d=c.document.drawing
    form=w._command_form("雕塑笔刷")
    if not form:return
    dlg,layout,rows=form
    grid=QComboBox();grid.setObjectName("brushModel")
    ids={r.grid_id for r in d.sculpt_layers}
    for g in d.height_grids:
        if g.id in ids:grid.addItem(g.name+" · "+g.id,g.id)
    mode=_combo(NAMES);rad=QLineEdit("1");strength=QLineEdit("1");height=QLineEdit("1")
    pad=StrokePad();picture=QLabel();detail=QLabel();detail.setWordWrap(True)
    detail.setTextFormat(Qt.TextFormat.PlainText)
    for label,v in (("雕塑副本",grid),("笔刷",mode),("半径 mm",rad),("强度 (0,1]",strength),
                    ("中心高度 mm",height),("按下拖动再松开",pad),("预览",picture),("",detail)):
        rows.addRow(label,v)
    key=None
    def clear(*_):
        nonlocal key
        if key is not None:c._drop_sculpt(key)
        key=None;picture.clear();detail.clear()
        if getattr(dlg,"_preview_confirm",None) is not None:dlg._preview_confirm.setEnabled(False)
    def rebind(*_):
        clear();k=grid.currentData()
        if k is None:
            pad.bind();detail.setText("请先从源网格创建雕塑分层副本。");return
        g=next(x for x in d.height_grids if x.id==k)
        r=next(x for x in d.sculpt_layers if x.grid_id==k)
        try:_bounds(g)
        except ValueError as error:
            pad.bind();detail.setText(str(error));return
        pad.bind(g,r)
    def options(*_):
        clear();height.setEnabled(mode.currentData()!="smooth")
    for line in (rad,strength,height):line.textChanged.connect(clear)
    pad.strokeChanged.connect(clear);grid.currentIndexChanged.connect(rebind)
    mode.currentIndexChanged.connect(options);rebind()
    def prepare():
        nonlocal key
        if not pad.path or pad.dragging:raise ValueError("请在模型上画完一笔。")
        o=c.preview_sculpt_brush(mode.currentData(),grid.currentData(),pad.path,float(rad.text()),
                                 float(strength.text()),height_mm=float(height.text()) if height.isEnabled() else None,**guard)
        key=o["sculpt_preview_id"];candidate=c._sculpt_ticket.candidate
        g=next(x for x in candidate.height_grids if x.id==o["result_id"])
        r=next(x for x in candidate.sculpt_layers if x.grid_id==g.id)
        picture.setPixmap(brush_pixmap(g,r,pad.g,o["path_xy_mm"]));detail.setText(_review_text(o))
        return {"preview":[],"preview_status":"候选笔画尚未写入；青色标出有变化的采样。"}
    def apply():
        c._commit_sculpt(key);return {"notice":"已应用一笔雕塑修改；撤销将还原整笔。"}
    w._command_buttons(dlg,layout,apply,preview=prepare,preview_required=True,guard=guard)
    dlg.finished.connect(clear);dlg.open();return dlg
