"""Desktop review is the sole mutation/OBJ export boundary for the scan workflow."""
from pathlib import Path
from PySide6.QtCore import QObject, Qt, Slot
from PySide6.QtWidgets import (QComboBox,QDialog,QDialogButtonBox,QFileDialog,QInputDialog,QLabel,
                               QLineEdit,QMessageBox,QPushButton,QVBoxLayout)
from .basic_surface_panel import preview_image
from .document import WorkbenchError
from .scan_mesh import MAX_TEXT

LABEL={"import_obj":"导入三角 OBJ","weld_exact":"重建索引：焊接完全重合顶点",
       "subdivide":"共边中点细分（不磨光）","cap_triangle":"补指定的三顶点边界环","rect_grid":"矩形 XY 重构（单值、无孔）"}
UNITS=("mm","cm","m","in")


def _brief(r):
    a=r["after"];b=r.get("before")
    def side(q):
        v=q["algebraic_volume_mm3"]
        sec=q["section"]
        return (f"{q['vertices']} 顶点 / {q['triangles']} 面；XYZ 范围 {q['bounds_mm']} mm；"
                f"边界 {q['boundary_edge_count']} 边 / {q['boundary_loop_count']} 环；"
                f"非流形边 {q['nonmanifold_edge_count']}，夹点 {q['pinched_vertex_count']}，"
                f"同向共边 {q['same_direction_edge_count']}；有向代数体积 {v if v is not None else '未知'} mm³。"
                +(f" Z={q['z_section_mm']} mm 截面："+(f"{sec['segment_count']} 条三角交段"
                     if sec['status']=='triangle_intersections' else "接触顶点/共面或超出精度，未判读。") if sec else ""))
    return (("原件："+side(b)+"\n") if b else "")+"结果："+side(a)


def open_scan(w,*,review=False):
    c=w.commands;guard=c.guard()
    form=w._command_form("复核网格候选" if review else "扫描网格交换与修复")
    if not form:return
    dlg,layout,rows=form
    detail=QLabel();detail.setWordWrap(True);detail.setTextFormat(Qt.TextFormat.PlainText)
    picture=QLabel();key=None;content=None
    def clear(*_):
        nonlocal key
        if key is not None:c._drop_scan(key)
        key=None
        ok=getattr(dlg,"_preview_confirm",None)
        if ok is not None:ok.setEnabled(False)
        picture.clear();detail.clear()
    if not review:
        method=QComboBox();obj=QComboBox();unit=QComboBox();unit.addItem("请选择源单位",None)
        for k in UNITS:unit.addItem(k,k)
        for k,v in LABEL.items():method.addItem(v,k)
        obj.addItems([o.id for o in c.document.drawing.spatial_objects if o.kind=="triangle_mesh"])
        load=QPushButton("选择 OBJ 文件…");name=QLabel()
        name.setTextFormat(Qt.TextFormat.PlainText)
        ids=QLineEdit();ids.setPlaceholderText("零基顶点号，例如 0,3,1")
        cells=QLineEdit();cells.setPlaceholderText("X格数,Y格数；原顶点范围不变")
        z=QLineEdit();z.setPlaceholderText("可选；设计 Z，单位 mm")
        for k,v in (("操作",method),("原始网格",obj),("交换文件",load),("",name),("文件单位",unit),
                    ("补面环",ids),("重构格数",cells),("对照截面",z)):rows.addRow(k,v)
        def choose():
            nonlocal content
            clear();content=None;name.clear()
            path,_=QFileDialog.getOpenFileName(dlg,"选择有界三角 OBJ","","OBJ (*.obj)")
            if not path:return
            try:
                with Path(path).open("rb") as f:raw=f.read(MAX_TEXT+1)
                if len(raw)>MAX_TEXT:raise ValueError("OBJ 太大。")
                content=raw.decode("utf-8")
                name.setText(Path(path).name)
            except (OSError,UnicodeError,ValueError) as e:detail.setText(str(e))
        load.clicked.connect(choose)
        def change(*_):
            clear();m=method.currentData()
            obj.setEnabled(m!="import_obj");ids.setEnabled(m=="cap_triangle");cells.setEnabled(m=="rect_grid")
            unit.setEnabled(m=="import_obj");load.setEnabled(m=="import_obj")
        for cb in (unit,obj):cb.currentIndexChanged.connect(clear)
        z.textChanged.connect(clear);ids.textChanged.connect(clear);cells.textChanged.connect(clear)
        method.currentIndexChanged.connect(change);change()
    rows.addRow(detail);rows.addRow(picture)
    def prepare():
        nonlocal key
        if review:r=c._review_scan()
        else:
            m=method.currentData()
            args={"obj_text":content,"unit":unit.currentData()} if m=="import_obj" else {"source_id":obj.currentText()}
            if m=="rect_grid":args["cells"]=[int(t.strip()) for t in cells.text().replace("，",",").split(",")]
            if m=="cap_triangle":args["indices"]=[int(t.strip()) for t in ids.text().replace("，",",").split(",")]
            r=c.preview_scan_mesh(m,section_z_mm=float(z.text()) if z.text().strip() else None,**args,**guard)
        key=r["scan_preview_id"];detail.setText(_brief(r))
        try: picture.setPixmap(preview_image(c._scan_ticket.record.geometry))
        except (ArithmeticError,ValueError) as exc:picture.setText(f"此范围无法显示：{exc}")
        return {"preview":[],"preview_status":"仅为设计候选；不自动填充未知扫描区域。"}
    def confirm():
        c._commit_scan(key)
        return {"notice":"已追加独立网格；原件保留，可一步撤销。"}
    w._command_buttons(dlg,layout,confirm,preview=prepare,preview_required=True,guard=guard)
    dlg.finished.connect(clear);dlg.open()
    return dlg


class Inspection(QDialog):
    def __init__(self,w):
        super().__init__(w)
        self.c=w.commands;self.doc=self.c.document;self.rev=self.doc.revision
        self.setWindowTitle("检查三角网格");self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        box=QVBoxLayout(self);self.pick=QComboBox(self);self.z=QLineEdit(self)
        self.pick.addItems([o.id for o in self.doc.drawing.spatial_objects if o.kind=="triangle_mesh"])
        self.z.setPlaceholderText("可选：输入设计 Z (mm)，按回车更新")
        self.info=QLabel(self);self.info.setWordWrap(True);self.info.setTextFormat(Qt.TextFormat.PlainText)
        self.info.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        for item in (self.pick,self.z,self.info):box.addWidget(item)
        self.pick.currentIndexChanged.connect(self.refresh);self.z.returnPressed.connect(self.refresh)
        self.conn=w._document_refreshed.connect(self.refresh);self.finished.connect(self.detach)
        close=QDialogButtonBox(QDialogButtonBox.StandardButton.Close,self)
        close.rejected.connect(self.reject);box.addWidget(close);self.refresh()

    @Slot(int)
    def detach(self,_):
        conn,self.conn=self.conn,None
        if conn is not None: QObject.disconnect(conn)

    @Slot()
    def refresh(self):
        if self.c.document is not self.doc or self.doc.revision!=self.rev:
            self.info.setText("工程已变化，请重开网格诊断。");return
        if not self.pick.count():self.info.setText("当前无三角网格。");return
        try:
            r=self.c.inspect_scan_mesh(self.pick.currentText(),self.doc.id,
                    section_z_mm=float(self.z.text()) if self.z.text().strip() else None)
            a=r["after"];self.info.setText(_brief(r)+f"\n边界环（样例）：{a['boundary_loop_samples']}"
                    +f"\n非流形边（样例）：{a['nonmanifold_edges_sample']}；来源：{r['source_state'] or '非修复副本'}")
        except (ValueError,WorkbenchError) as exc:self.info.setText(str(exc))


def open_inspection(w):
    dlg=Inspection(w);dlg.open();return dlg


def export_scan(w):
    c=w.commands;guard=c.guard()
    ids=[o.id for o in c.document.drawing.spatial_objects if o.kind=="triangle_mesh"]
    if not ids:QMessageBox.information(w,"导出设计 OBJ","当前工程没有三角网格。");return
    key,ok=QInputDialog.getItem(w,"导出设计 OBJ","选择一件网格；写出 XYZ 毫米，不含工程历史。",ids,0,False)
    if not ok:return
    name,_=QFileDialog.getSaveFileName(w,"导出到新文件","","OBJ (*.obj)")
    if not name:return
    try:c._export_scan_obj(key,name,**guard)
    except (OSError,ValueError,WorkbenchError) as exc:QMessageBox.warning(w,"未导出",str(exc))
