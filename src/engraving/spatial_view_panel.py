"""Non-modal design-space inspection canvas; project edits stay in the main workspace."""
from PySide6.QtCore import Qt
from PySide6.QtGui import QImage, QPainter
from PySide6.QtWidgets import (QWidget, QDialog, QVBoxLayout, QHBoxLayout, QPushButton,
                               QComboBox, QCheckBox, QDoubleSpinBox, QLabel)
from . import spatial_view


class OrbitCanvas(QWidget):
    def __init__(self, panel):
        super().__init__(panel)
        self.panel = panel
        self.frame = None
        self.message = ""
        self.failed = False
        self._start = None
        self._cycle = None
        self.setAccessibleName("三维设计观察画布")
        self.setObjectName("a302Viewport")
        self.setMinimumSize(240,180)

    def invalidate(self):
        self.failed = False
        self.frame = None
        self.update()

    def resizeEvent(self,e):
        self.failed=False
        self.frame=None
        self._cycle=None
        if self.panel.bound and self.panel.current():
            self.panel.pick(None)
        super().resizeEvent(e)

    def raster(self):
        if self.frame is not None or self.failed:
            return self.frame
        p=self.panel
        ratio=min(1.,800/max(self.width(),1),600/max(self.height(),1))
        self.message=p.error or ("没有可叠加的空间设计对象。" if not p.pieces else "")
        if not self.message:
            try:
                self.frame=spatial_view.Frame(p.pieces,max(2,int(self.width()*ratio)),
                    max(2,int(self.height()*ratio)),p.center,p.radius/p.zoom,p.yaw,p.el,
                    p.mode.currentIndex()==1,p.limit.value() if p.section.isChecked() else None,p.selected)
            except (ValueError,ArithmeticError) as exc:
                self.message=str(exc)
        self.failed=self.frame is None
        return self.frame

    def paintEvent(self,event):
        painter=QPainter(self)
        try:
            f=self.raster()
            if not f:
                painter.fillRect(self.rect(),Qt.GlobalColor.darkGray)
                painter.setPen(Qt.GlobalColor.white)
                painter.drawText(self.rect(),Qt.AlignmentFlag.AlignCenter,self.message)
                return
            img=QImage(f.image.data,f.w,f.h,f.image.strides[0],QImage.Format.Format_RGB888)
            painter.drawImage(self.rect(),img)
        finally:
            painter.end()

    def pixel(self,pos,f):
        return (min(f.w-1,max(0,int(pos.x()*f.w/self.width()))),
                min(f.h-1,max(0,int(pos.y()*f.h/self.height()))))

    def mousePressEvent(self,e):
        if e.button()==Qt.MouseButton.LeftButton:
            self._start=(e.position(),self.panel.yaw,self.panel.el)
            self._drag=False
        e.accept()

    def mouseMoveEvent(self,e):
        if self._start and e.buttons() & Qt.MouseButton.LeftButton:
            pos,yaw,el=self._start
            dx=e.position().x()-pos.x()
            dy=e.position().y()-pos.y()
            if self._drag or abs(dx)+abs(dy)>4:
                self._drag=True
                self.panel.preset.setCurrentIndex(-1)
                self.panel.yaw=(yaw+dx*.6)%360
                self.panel.el=min(90.,max(-90.,el+dy*.6))
                self._cycle=None
                self.panel.pick(None)
        e.accept()

    def mouseReleaseEvent(self,e):
        dragged=self._start is not None and self._drag
        self._start=None
        if dragged or e.button() not in (Qt.MouseButton.LeftButton,Qt.MouseButton.RightButton):
            return
        f=self.raster()
        if not f or not self.panel.current():
            return
        x,y=self.pixel(e.position(),f)
        hits=f.hits(x,y)
        if not hits:
            self._cycle=None
            self.panel.pick(None)
            return
        ids=tuple(h[0] for h in hits)
        previous=self._cycle
        idx=(previous[3]+1)%len(ids) if (e.button()==Qt.MouseButton.RightButton and previous
                and previous[:3]==(x,y,ids)) else 0
        self._cycle=(x,y,ids,idx)
        key,kind,depth=hits[idx]
        if self.panel.set_pivot.isChecked():
            self.panel.center=f.pivot(x,y,depth)
            self.panel.set_pivot.setChecked(False)
            self._cycle=None
            self.panel.pick(None)
            self.panel.info.setText(f"旋转中心已定位到 {key} 的观察像素；不改模型坐标。")
            return
        self.panel.pick((key,kind,idx,len(ids)))

    def wheelEvent(self,e):
        if e.angleDelta().y():
            self.panel.zoom=min(64.,max(.05,self.panel.zoom*(1.25 if e.angleDelta().y()>0 else .8)))
            self._cycle=None
            self.panel.pick(None)
        e.accept()


class SpatialDialog(QDialog):
    def __init__(self,window):
        super().__init__(window)
        self.setWindowTitle("三维设计观察")
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.w=window
        self.bound=None
        self.selected=None
        v=QVBoxLayout(self)
        head=QHBoxLayout()
        self.mode=QComboBox()
        self.mode.addItems(["线框","着色"])
        self.mode.setCurrentIndex(1)
        self.preset=QComboBox()
        self.preset.addItems(["轴测","顶视","前视","右视"])
        self.set_pivot=QPushButton("拾取旋转中心")
        self.set_pivot.setCheckable(True)
        reset=QPushButton("适合窗口")
        for control in (self.mode,self.preset,self.set_pivot,reset):
            head.addWidget(control)
        v.addLayout(head)
        row=QHBoxLayout()
        self.section=QCheckBox("仅看 Z ≤")
        self.limit=QDoubleSpinBox()
        self.limit.setDecimals(6)
        self.limit.setRange(-1e12,1e12)
        self.limit.setSuffix(" mm")
        row.addWidget(self.section)
        row.addWidget(self.limit)
        row.addStretch()
        v.addLayout(row)
        self.canvas=OrbitCanvas(self)
        v.addWidget(self.canvas,1)
        self.info=QLabel()
        self.info.setWordWrap(True)
        v.addWidget(self.info)
        self.setAccessibleName("三维设计观察")
        self.resize(640,480)
        reset.clicked.connect(self.reset_view)
        self.preset.activated.connect(self.change_preset)
        self.mode.currentIndexChanged.connect(self.changed)
        self.section.toggled.connect(self.changed)
        self.limit.valueChanged.connect(self.changed)
        self.w._document_refreshed.connect(self.sync)
        self.finished.connect(self.closed)
        self.sync()

    def current(self):
        d=self.w.commands.document
        return self.bound==(d.id,d.revision)

    def sync(self):
        if self.current():
            return
        d=self.w.commands.document
        self.bound=d.id,d.revision
        self.set_pivot.setChecked(False)
        self.error=""
        try:
            self.pieces,self.omitted=spatial_view.scene(d.drawing)
        except (ValueError,ArithmeticError) as exc:
            self.pieces,self.omitted=[],[]
            self.error=str(exc)
        self.reset_view()

    def reset_view(self):
        self.center,self.radius=spatial_view.fit(self.pieces)
        self.zoom=1.
        self.preset.setCurrentIndex(0)
        self.change_preset(0)

    def change_preset(self,i):
        self.yaw,self.el=((-30.,35.),(0.,90.),(0.,0.),(90.,0.))[i]
        self.changed()

    def changed(self,*unused):
        self.canvas._cycle=None
        self.pick(None)

    def pick(self,hit):
        if not self.current():
            return
        self.selected=hit[0] if hit else None
        c=self.w.commands
        if hit:
            key,kind,index,total=hit
            c._spatial_view_pick=(*self.bound,key,kind,index+1,total)
            msg=f"选中 {key} · {kind} · 此像素从前到后第 {index+1}/{total} 项。"
        else:
            c._spatial_view_pick=None
            msg="左键选中或拖动旋转，滚轮缩放，右键在同一点轮选重叠对象。"
        if self.omitted:
            msg+=f" {len(self.omitted)} 个高度场无设计 Z 基准，未叠加。"
        self.info.setText(msg)
        self.canvas.invalidate()

    def closed(self,*unused):
        if getattr(self.w,"_spatial_view_dialog",None) is self:
            self.w.commands._spatial_view_pick=None
            self.w._spatial_view_dialog=None
        self.w._document_refreshed.disconnect(self.sync)


def open_spatial_view(w):
    active=getattr(w,"_spatial_view_dialog",None)
    if active is None:
        active=SpatialDialog(w)
        w._spatial_view_dialog=active
    active.show()
    active.raise_()
    active.activateWindow()
