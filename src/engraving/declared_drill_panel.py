"""A405 mouse form. The same process-tree ticket is used by internal AI and the desktop."""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QComboBox, QHBoxLayout, QLabel, QLineEdit, QPlainTextEdit,
                               QPushButton, QTableWidget, QTableWidgetItem)

from . import declared_drill as drill
from .geometry import Circle, DesignPoint, geometry_dict, geometry_type


def open_point_job(w):
    c = w.commands
    bundle = w._command_form("有序钻孔和点加工")
    if not bundle:
        return
    dlg, layout, form = bundle
    guard = c.guard()
    chosen = c._entities(c.document, c.document.selection)
    note = QLabel("仅使用本次所选设计点、圆心。表格首行为首孔；每层自上而下按表顺序。点的目标孔径必须手填。")
    note.setWordWrap(True)
    form.addRow(note)
    table = QTableWidget(len(chosen), 3)
    table.setObjectName("point_job_targets")
    table.setHorizontalHeaderLabels(["来源 ID","特征","目标孔径 (mm)"])
    read = Qt.ItemFlag.ItemIsSelectable | Qt.ItemFlag.ItemIsEnabled
    for i, ent in enumerate(chosen):
        g = ent.geometry
        feature = "circle_center" if isinstance(g,Circle) else "design_point" if isinstance(g,DesignPoint) else "unsupported"
        k = QTableWidgetItem(ent.id); k.setFlags(read); table.setItem(i,0,k)
        label = QTableWidgetItem({"circle_center":"圆心","design_point":"设计点","unsupported":"不支持"}[feature])
        label.setFlags(read); label.setData(Qt.ItemDataRole.UserRole,feature); table.setItem(i,1,label)
        table.setItem(i,2,QTableWidgetItem(str(2*g.radius) if isinstance(g,Circle) else ""))
    form.addRow(table)
    controls = QHBoxLayout()
    def move(delta):
        i=table.currentRow(); j=i+delta
        if i < 0 or not 0 <= j < table.rowCount():
            return
        for col in range(3):
            a,b = table.takeItem(i,col),table.takeItem(j,col)
            table.setItem(i,col,b);table.setItem(j,col,a)
        table.setCurrentCell(j,0)
        w._clear_form_preview(dlg)
    for label,delta in (("上移",-1),("下移",1)):
        b=QPushButton(label);b.setAutoDefault(False)
        b.clicked.connect(lambda _,d=delta:move(d)); controls.addWidget(b)
    form.addRow(controls)
    tool=QComboBox();tool.setObjectName("point_job_tool");tool.addItem("请选择刀具版本",None)
    records=c.document.drawing.process_catalog
    archived={r.key for r in records if r.kind=="tool" and r.archived}
    for r in records:
        if r.kind=="tool" and r.key not in archived and r.wire()["value"]["fields"]["shape"] == "drill":
            tool.addItem(r.identity,r.identity)
    form.addRow("刀具版本",tool)
    fields={}
    for key,label in (("depth_mm","目标深度"),("max_stepdown_mm","每层最大深度"),("safety_z_mm","名义抬刀高度")):
        field=QLineEdit();field.setObjectName("point_job_"+key);fields[key]=field;form.addRow(label+" (mm)",field)
    detail=QPlainTextEdit();detail.setReadOnly(True);detail.setProperty("refreshesPreview",True);form.addRow("复核",detail)
    ticket=None
    def clear():
        nonlocal ticket
        if ticket:
            c._drop_tree(ticket)
        ticket=None;detail.clear()
    def propose():
        nonlocal ticket
        _, origin, bounds=drill.fixture_fields(c.document.drawing)
        ref=tool.currentData()
        if not ref:
            raise ValueError("请先选刀具版本。")
        rows=[]
        for i in range(table.rowCount()):
            try:
                nominal=float(table.item(i,2).text())
            except ValueError:
                raise ValueError(f"第 {i+1} 个目标须填写孔径。") from None
            rows.append(dict(entity_id=table.item(i,0).text(), feature=table.item(i,1).data(Qt.ItemDataRole.UserRole),
                             diameter_mm=nominal))
        spec=dict(mode=drill.MODE,tool_id=ref,tool_diameter_mm=drill._tool(c.document.drawing,ref),
                  stock_bounds_mm=bounds,work_origin_mm=origin,targets=rows,
                  **{k:float(v.text()) for k,v in fields.items()})
        res=c.preview_process_tree(dict(action="create_planar",entity_ids=[e.id for e in chosen],
                                        parameters=spec),**guard)
        ticket=res["tree_preview_id"];review=res["point_job_review"]
        detail.setPlainText("每层工件 Z (mm)："+str(review["levels_work_z_mm"])+"\n"+
                "\n".join(f"{r['order']}. {r['entity_id']}：工件 XY {r['work_xy_mm']}，Ø {r['diameter_mm']} mm"
                          for r in review["targets"]))
        footprints=[Circle(tuple(r["model_xy_mm"]),spec["tool_diameter_mm"]/2) for r in review["targets"]]
        return {"preview":[{"type":geometry_type(g),**geometry_dict(g)} for g in footprints],
                "notice":"圆表示名义钻孔投影，不是扩孔轨迹或加工许可。"}
    def commit():
        c._commit_tree(ticket)
        return {"notice":"有序钻孔工序已加入工艺树。"}
    dlg._repair_reset=clear;dlg.finished.connect(lambda *_:clear())
    w._command_buttons(dlg,layout,commit,preview=propose,preview_required=True,guard=guard,preserve_detail=True)
    table.itemChanged.connect(lambda *_: w._clear_form_preview(dlg))
    dlg.open()
    return dlg
