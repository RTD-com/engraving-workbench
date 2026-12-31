"""A314 design-grid form. All mouse/numeric edits are previews until confirmed."""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QComboBox,QLabel,QLineEdit,QPushButton
from .sculpt_brush import _bounds
from .sculpt_brush_panel import StrokePad,brush_pixmap
from .sculpt_layer_panel import _combo,_numbers,_review_text
from .sculpt_deform import straight_points

NAMES={"guide_raise":"沿导线堆料","guide_lower":"沿导线去料","extrude":"直母线拉伸拼合",
       "rotate_flow":"圆区内旋转流动层","pull_flow":"局部推拉流动层"}


def open_deform(w):
    c=w.commands;guard=c.guard();d=c.document.drawing
    form=w._command_form("几何雕塑与变形")
    if not form:return
    dlg,layout,rows=form
    grid=QComboBox();ids={r.grid_id for r in d.sculpt_layers}
    for g in d.height_grids:
        if g.id in ids:grid.addItem(g.name+" · "+g.id,g.id)
    mode=_combo(NAMES);source=QComboBox();pick=QPushButton("在画布拾取二维导线…")
    mode.setObjectName("deformMode");source.setObjectName("deformSource")
    radius=QLineEdit("2");height=QLineEdit("1");angle=QLineEdit("90");vector=QLineEdit()
    center=QLineEdit();target=QLineEdit()
    vector.setPlaceholderText("dx,dy,dz (mm)");center.setPlaceholderText("x,y 或在下图点选")
    target.setPlaceholderText("x,y 或在下图拖动")
    merge=_combo({"replace":"替换","higher":"只取较高","lower":"只取较低"})
    pad=StrokePad();view=QLabel();desc=QLabel();desc.setWordWrap(True);desc.setTextFormat(Qt.TextFormat.PlainText)
    for label,v in (("雕塑副本",grid),("操作",mode),("来源对象",source),("",pick),("半径 mm",radius),
                    ("中心高度 mm",height),("挤出向量 mm",vector),("拼合",merge),("中心/起点 XY",center),
                    ("目标 XY",target),("逆时针为正 (°)",angle),("点中心或从起点拖至目标",pad),
                    ("变化采样",view),("",desc)):rows.addRow(label,v)
    key=None
    def clear(*_):
        nonlocal key
        if key:c._drop_sculpt(key)
        key=None;view.clear();desc.clear()
        if getattr(dlg,"_preview_confirm",None) is not None:dlg._preview_confirm.setEnabled(False)
    eligible=set()
    visible={l.name.casefold() for l in d.layers if l.visible}
    for e in d.entities:
        if e.layer.casefold() not in visible:continue
        try:straight_points(e.geometry)
        except ValueError:continue
        eligible.add(e.id)
    def reset_pad(*_):
        clear();center.clear();target.clear();k=grid.currentData()
        g=next((x for x in d.height_grids if x.id==k),None)
        if g is not None:
            try:_bounds(g)
            except ValueError as exc:
                pad.bind();desc.setText(str(exc));return
            pad.bind(g,next(r for r in d.sculpt_layers if r.grid_id==k))
        else:pad.bind();desc.setText("请先创建雕塑副本。")
    def options(*_):
        clear();m=mode.currentData()
        guide=m.startswith("guide_");extr=m=="extrude";loc=not guide and not extr
        source.clear()
        for i in ([o.id for o in d.spatial_objects if o.kind=="line"] if extr else sorted(eligible) if guide else []):
            source.addItem(i,i)
        for wid,on in ((source,not loc),(pick,guide and bool(eligible)),(height,guide),(vector,extr),(merge,extr),
                       (radius,not extr),(angle,m=="rotate_flow"),(center,loc),(target,m=="pull_flow"),(pad,loc)):
            wid.setEnabled(on)
        reset_pad()
    def choose():
        clear()
        w._start_form_pick(dlg,guard,"选择可见的有向直线或直段链",lambda k:source.setCurrentIndex(source.findData(k)),
                           reference_ids=eligible,mouse_cancel=True)
    pick.clicked.connect(choose)
    def use_pad():
        if not pad.path or pad.dragging:return
        fmt=lambda p:", ".join(repr(v) for v in p)
        center.setText(fmt(pad.path[0]))
        if mode.currentData()=="pull_flow":target.setText(fmt(pad.path[-1]))
    def start_pick():
        clear();center.clear();target.clear()
    pad.strokeChanged.connect(start_pick)
    # Commit the picked coordinates to visible numeric fields on mouse release.
    pad.strokeFinished.connect(use_pad)
    for line in (radius,height,angle,vector,center,target):line.textChanged.connect(clear)
    for cb in (source,merge):cb.currentIndexChanged.connect(clear)
    grid.currentIndexChanged.connect(reset_pad);mode.currentIndexChanged.connect(options);options()
    def prepare():
        nonlocal key
        m=mode.currentData()
        if m.startswith("guide_"):
            args=dict(source_id=source.currentData(),radius_mm=float(radius.text()),height_mm=float(height.text()))
        elif m=="extrude":
            args=dict(source_id=source.currentData(),vector_xyz_mm=_numbers(vector,float),merge=merge.currentData())
        else:
            if pad.dragging:raise ValueError("请先完成鼠标拾取。")
            args=dict(center_xy_mm=_numbers(center,float),radius_mm=float(radius.text()))
            if m=="rotate_flow":args["angle_deg"]=float(angle.text())
            else:args["target_xy_mm"]=_numbers(target,float)
        result=c.preview_sculpt_deform(m,grid.currentData(),**args,**guard)
        key=result["sculpt_preview_id"];cand=c._sculpt_ticket.candidate
        g=next(x for x in cand.height_grids if x.id==grid.currentData())
        r=next(x for x in cand.sculpt_layers if x.grid_id==g.id)
        view.setPixmap(brush_pixmap(g,r,pad.g,result.get("path_xy_mm",())))
        desc.setText(_review_text(result))
        return {"preview":[],"preview_status":"青色为实际变化；仍未写入。"}
    def apply():
        c._commit_sculpt(key);return {"notice":"已确认几何雕塑；可整项撤销。"}
    w._command_buttons(dlg,layout,apply,preview=prepare,preview_required=True,guard=guard)
    dlg.finished.connect(clear);dlg.open();return dlg
