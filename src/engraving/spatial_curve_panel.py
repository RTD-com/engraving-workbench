"""Actual manual entry, external-candidate review and read-only provenance inspector."""
from PySide6.QtCore import QObject,Qt,Slot
from PySide6.QtGui import QImage,QPixmap
from PySide6.QtWidgets import QComboBox,QDialog,QDialogButtonBox,QLabel,QLineEdit,QVBoxLayout
from . import spatial_view


def describe(report):
    r=report["recipe"]
    method="正向射线投影" if r["mode"]=="project_ray" else "平面截线"
    face="" if r["face_index"] is None else f" 的第 {r['face_index']} 面（从 0 计）"
    return (f"{method}｜结果 {r['result_id']}\n母面 {r['surface_id']}{face}\n"
            + (f"有向源线 {r['line_id']}，投影方向 {r['vector']}" if r["line_id"] is not None else
               f"截面原点 {r['section_origin_mm']} mm，截面法向 {r['vector']}")
            +f"\n起点 {report['start_mm']} → 终点 {report['end_mm']} mm")


def _plot(report):
    r=report["recipe"]
    face=r["face_xyz_mm"]
    pieces=[spatial_view.Piece("face","line",(p,face[(i+1)%len(face)])) for i,p in enumerate(face)]
    if r["line_xyz_mm"] is not None:
        pieces.append(spatial_view.Piece("source","line",r["line_xyz_mm"]))
    pieces.append(spatial_view.Piece("0-result","line",(report["start_mm"],report["end_mm"])))
    center,radius=spatial_view.fit(pieces)
    f=spatial_view.Frame(pieces,280,155,center,radius,-30,35,False,selected="0-result")
    return QPixmap.fromImage(QImage(f.image.data,f.w,f.h,f.image.strides[0],QImage.Format.Format_RGB888).copy())


def open_curve(w,*,review=False):
    c=w.commands
    guard=c.guard()
    form=w._command_form("复核空间曲线候选" if review else "空间投影与截面线")
    if not form:
        return
    dialog,layout,rows=form
    detail,image=QLabel(),QLabel()
    detail.setTextFormat(Qt.TextFormat.PlainText)
    detail.setWordWrap(True)
    shown=None

    def clear(*_):
        nonlocal shown
        if shown is not None:
            c._drop_spatial_curve(shown)
        shown=None
        confirm=getattr(dialog,"_preview_confirm",None)
        if confirm is not None:
            confirm.setEnabled(False)
        detail.clear()
        image.clear()

    if not review:
        method,surface,line=QComboBox(),QComboBox(),QComboBox()
        method.addItem("正向射线投影","project_ray")
        method.addItem("平面截线","plane_section")
        surface.addItem("选择有限母面…",None)
        line.addItem("选择有向源线…",None)
        by={o.id:o for o in c.document.drawing.spatial_objects}
        for o in by.values():
            if o.kind in ("bilinear_patch","triangle_mesh"):
                surface.addItem(f"{o.id} ({'四角片' if o.kind=='bilinear_patch' else '三角网格'})",o.id)
            elif o.kind=="line":
                line.addItem(o.id,o.id)
        face,vector,origin=QLineEdit(),QLineEdit(),QLineEdit()
        face.setPlaceholderText("从 0 计，须指定一个三角面")
        vector.setPlaceholderText("X,Y,Z，不得为零向量")
        origin.setPlaceholderText("X,Y,Z，工程毫米")
        for label,widget in (("方式",method),("母面",surface),("网格面序号",face),("投影源线",line),
                             ("投影方向 / 截面法向",vector),("截面原点 mm",origin)):
            rows.addRow(label,widget)
        def changed(*_):
            clear()
            project=method.currentData()=="project_ray"
            line.setEnabled(project)
            origin.setEnabled(not project)
            o=by.get(surface.currentData())
            face.setEnabled(o is not None and o.kind=="triangle_mesh")
        for widget in (method,surface,line):
            widget.currentIndexChanged.connect(changed)
        for widget in (face,vector,origin):
            widget.textChanged.connect(clear)
        changed()
    rows.addRow(detail)
    rows.addRow(image)

    def prepare():
        nonlocal shown
        if review:
            report=c._review_spatial_curve()
        else:
            def xyz(field):
                return [float(x.strip()) for x in field.text().replace("，",",").split(",")]
            report=c.preview_spatial_curve(method.currentData(),surface.currentData(),xyz(vector),
                    line_id=line.currentData() if line.isEnabled() else None,
                    section_origin_mm=xyz(origin) if origin.isEnabled() else None,
                    face_index=int(face.text()) if face.isEnabled() else None,**guard)
        shown=report["spatial_curve_preview_id"]
        detail.setText(describe(report))
        try:
            if any(abs(x)>1e12 for p in (*report["recipe"]["face_xyz_mm"], *(report["recipe"]["line_xyz_mm"] or ()),
                    report["start_mm"], report["end_mm"]) for x in p):
                raise ValueError("超出示意图显示范围。")
            image.setPixmap(_plot(report))
        except (ValueError,ArithmeticError) as exc:
            image.setText(f"不能显示轴测示意图：{exc} 请核对上方坐标。")
        return {"preview":[],"preview_status":"有向空间曲线；原始来源未更改。"}

    def commit():
        c._commit_spatial_curve(shown)
        return {"notice":"空间设计线已添加，来源保留，可以一步撤销。"}
    w._command_buttons(dialog,layout,commit,preview=prepare,preview_required=True,guard=guard)
    dialog.finished.connect(clear)
    dialog.open()


class CurveHistoryDialog(QDialog):
    """QObject-bound slots auto-disconnect on destruction, even if the parent
    is destroyed or deleteLater() bypasses finished(). Disconnect proactively
    on finish as well: a WA_DeleteOnClose dialog may outlive its visible form.
    """

    def __init__(self,w):
        super().__init__(w)
        self.c=w.commands
        self.doc=self.c.document
        self.rev=self.doc.revision
        self.setWindowTitle("空间曲线来源")
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        layout=QVBoxLayout(self)
        self.box=QComboBox(self)
        for link in self.doc.drawing.spatial_curve_links:
            self.box.addItem(link.result_id)
        self.detail=QLabel(self)
        self.detail.setTextFormat(Qt.TextFormat.PlainText)
        self.detail.setWordWrap(True)
        layout.addWidget(self.box)
        layout.addWidget(self.detail)
        self.box.currentIndexChanged.connect(self.refresh)
        self._refresh_connection=w._document_refreshed.connect(self.refresh)
        self.finished.connect(self.detach)
        self.refresh()
        close=QDialogButtonBox(QDialogButtonBox.StandardButton.Close,self)
        close.rejected.connect(self.reject)
        layout.addWidget(close)

    @Slot()
    def refresh(self):
        if self.c.document is not self.doc or self.doc.revision!=self.rev:
            self.detail.setText("工程已变化，请重新打开来源面板。")
        elif self.box.count():
            r=self.c.inspect_spatial_curve(self.box.currentText(),self.doc.id)
            states={"missing":"缺失","changed":"已变化","unchanged":"几何未变"}
            self.detail.setText(describe(r)+"\n"+"；".join(f"{k}：{states[v]}" for k,v in r["direct_dependencies"].items()))
        else:
            self.detail.setText("本工程没有已确认的投影或截面线。")

    @Slot(int)
    def detach(self, _result):
        # Disconnect exactly this dialog's connection, not other observers.
        conn=self._refresh_connection
        self._refresh_connection=None
        if conn is not None:
            QObject.disconnect(conn)


def open_curve_history(w):
    dialog=CurveHistoryDialog(w)
    dialog.open()
    return dialog
