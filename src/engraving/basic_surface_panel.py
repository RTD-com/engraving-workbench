"""Mouse-pick ordered sources and inspect the exact shared A308 candidate."""
from PySide6.QtCore import QObject,Qt,Slot
from PySide6.QtGui import QImage,QPixmap
from PySide6.QtWidgets import (QComboBox,QDialog,QDialogButtonBox,QLabel,QLineEdit,
                               QListWidget,QPushButton,QVBoxLayout)
from .basic_surface import REQUIRED,MAX_EDGES
from .document import Drawing
from . import spatial_view

LABEL={"boundary":"有界平面","extrude":"定长拉伸","extrude_to_plane":"拉伸到指定平面",
       "ruled":"直纹面","revolve":"旋转面"}
FIELDS={"vector":"方向 XYZ","distance_mm":"有符号距离 mm","origin_mm":"轴 / 终止平面原点 mm",
        "start_deg":"起始角 °","end_deg":"终止角 °","segments":"显示角分段数"}
HINT={"boundary":"依次加入一圈首尾相接的有向边，不接受孔。",
      "extrude":"加入一条直母线，输入方向和有符号距离。",
      "extrude_to_plane":"先加直母线，再加表示终止平面法向的直线；填写平面原点和独立拉伸方向。",
      "ruled":"依次加入两条有向截线；起点对应起点，不自动翻转。",
      "revolve":"加入一条直母线；明确轴和角域。轴向右手为正；显示三角片不是精确圆。"}

def describe(r):
    q=r["recipe"]
    args="；".join(f"{FIELDS[k]}：{q[k]}" for k in REQUIRED[q["mode"]])
    return (f"{LABEL[q['mode']]}；来源顺序：{' → '.join(q['source_ids'])}\n{args}\n"
            f"包围盒 {r['bounds_mm']} mm；{r['vertex_count']} 个顶点。"
            +(" 旋转面显示为指定角分段的近似网格。" if q["mode"]=="revolve" else ""))

def preview_image(obj):
    pieces,_=spatial_view.scene(Drawing(spatial_objects=(obj,)))
    center,radius=spatial_view.fit(pieces)
    f=spatial_view.Frame(pieces,280,155,center,radius,-30,35,True)
    return QPixmap.fromImage(QImage(f.image.data,f.w,f.h,f.image.strides[0],QImage.Format.Format_RGB888).copy())

def open_surface(w,*,review=False):
    c=w.commands
    guard=c.guard()
    form=w._command_form("复核基础曲面候选" if review else "构造基础曲面")
    if not form: return
    dialog,layout,rows=form
    info,img=QLabel(),QLabel()
    info.setWordWrap(True)
    info.setTextFormat(Qt.TextFormat.PlainText)
    key=None
    def clear(*_):
        nonlocal key
        if key is not None: c._drop_surface(key)
        key=None
        ok=getattr(dialog,"_preview_confirm",None)
        if ok is not None: ok.setEnabled(False)
        info.clear()
        img.clear()
    if not review:
        method,source=QComboBox(),QComboBox()
        ordered=QListWidget()
        ordered.setMaximumHeight(92)
        hint=QLabel()
        hint.setWordWrap(True)
        for m,label in LABEL.items(): method.addItem(label,m)
        for o in c.document.drawing.spatial_objects:
            if o.kind=="line": source.addItem(o.id,o.id)
        rows.addRow("构造",method);rows.addRow(hint);rows.addRow("有向空间线",source)
        add,remove=QPushButton("加入末尾"),QPushButton("移除选中行")
        rows.addRow(add,remove);rows.addRow("已选顺序",ordered)
        edits={}
        for name,label in FIELDS.items():
            ed=QLineEdit()
            ed.setObjectName("a308_"+name)
            ed.textChanged.connect(clear)
            rows.addRow(label,ed)
            edits[name]=ed
        def append():
            k=source.currentData()
            if k is not None and ordered.count()<MAX_EDGES and not ordered.findItems(k,Qt.MatchFlag.MatchExactly):
                clear();ordered.addItem(k)
        def drop():
            if ordered.currentRow()>=0: clear();ordered.takeItem(ordered.currentRow())
        def change(*_):
            clear()
            m=method.currentData()
            hint.setText(HINT[m])
            for k,ed in edits.items(): ed.setEnabled(k in REQUIRED[m])
        method.currentIndexChanged.connect(change)
        add.clicked.connect(append)
        remove.clicked.connect(drop)
        change()
    rows.addRow(info);rows.addRow(img)
    def prepare():
        nonlocal key
        if review: report=c._review_surface()
        else:
            kw={}
            for k,ed in edits.items():
                if not ed.isEnabled(): continue
                t=ed.text()
                kw[k]=([float(x) for x in t.replace("，",",").split(",")] if k in ("vector","origin_mm")
                       else int(t) if k=="segments" else float(t))
            ids=[ordered.item(i).text() for i in range(ordered.count())]
            report=c.preview_basic_surface(method.currentData(),ids,**kw,**guard)
        key=report["surface_preview_id"]
        info.setText(describe(report))
        try:
            img.setPixmap(preview_image(c._surface_ticket.link.geometry))
        except (ArithmeticError,ValueError) as exc:
            img.setText(f"此范围无法显示示意图：{exc}")
        return {"preview":[],"preview_status":"仅构造设计面；尚未写入。"}
    def confirm():
        c._commit_surface(key)
        return {"notice":"已保留来源并追加设计面，可一步撤销。"}
    w._command_buttons(dialog,layout,confirm,preview=prepare,preview_required=True,guard=guard)
    dialog.finished.connect(clear)
    dialog.open()
    return dialog

class SurfaceHistory(QDialog):
    def __init__(self,w):
        super().__init__(w)
        self.c=w.commands
        self.doc=self.c.document
        self.rev=self.doc.revision
        self.setWindowTitle("基础曲面来源")
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        box=QVBoxLayout(self)
        self.pick=QComboBox(self)
        self.pick.addItems([r.result_id for r in self.doc.drawing.surface_recipes])
        self.info=QLabel(self)
        self.info.setWordWrap(True)
        self.info.setTextFormat(Qt.TextFormat.PlainText)
        box.addWidget(self.pick);box.addWidget(self.info)
        self.pick.currentIndexChanged.connect(self.refresh)
        self.conn=w._document_refreshed.connect(self.refresh)
        self.finished.connect(self.detach)
        close=QDialogButtonBox(QDialogButtonBox.StandardButton.Close,self)
        close.rejected.connect(self.reject)
        box.addWidget(close)
        self.refresh()

    @Slot()
    def refresh(self):
        if self.c.document is not self.doc or self.doc.revision!=self.rev:
            self.info.setText("工程已变化，请重开来源面板。")
        elif not self.pick.count(): self.info.setText("尚无已确认的基础曲面。")
        else:
            r=self.c.inspect_basic_surface(self.pick.currentText(),self.doc.id)
            self.info.setText(describe(r)+"\n"+"；".join(f"{k}：{v}" for k,v in r["direct_dependencies"].items()))

    @Slot(int)
    def detach(self,_):
        conn,self.conn=self.conn,None
        if conn is not None: QObject.disconnect(conn)

def open_surface_history(w):
    d=SurfaceHistory(w)
    d.open()
    return d
