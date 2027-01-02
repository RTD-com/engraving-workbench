"""A410. Native read-only finishing and cross-section review."""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QComboBox,QDialog,QDialogButtonBox,QFormLayout,QLabel,QLineEdit,
                               QPlainTextEdit,QPushButton,QVBoxLayout)

from .document import WorkbenchError
from .relief_finish_zones import ball_tool


def open_finish_zones(w):
    c=w.commands; guard=c.guard()
    dlg=QDialog(w);dlg.setWindowTitle("浮雕球刀精加工分区")
    dlg.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose);dlg.setModal(True)
    lay=QVBoxLayout(dlg)
    hint=QLabel("从已存粗加工配方取设计网格、加工边界和基准；不取上道路径计算精加工。"
                "选择球刀，分区依据实际名义线段的升高/水平距离，不是表面法向。")
    hint.setWordWrap(True);lay.addWidget(hint)
    form=QFormLayout();lay.addLayout(form)
    source=QComboBox();source.setObjectName("finish_source")
    for row in c.read_process_tree(**guard)["operations"]:
        stages=row["settings"].get("stages",[])
        if (row["kind"] in ("relief_process","relief_process_rectangular_keepout") and row["state"]=="current"
                and len(stages)==1 and stages[0]["kind"]=="rough" and stages[0]["enabled"]):
            source.addItem(f'{row["order"]} · {row["operation_id"]}',row["operation_id"])
    form.addRow("源工艺配方",source)
    tools=QComboBox();tools.setObjectName("finish_ball")
    for entry in c.document.drawing.process_catalog:
        if entry.kind!="tool":
            continue
        try:
            tool=ball_tool(c.document.drawing,entry.identity)
        except WorkbenchError:
            continue
        tools.addItem(f'{entry.identity} · Ø{tool["diameter_mm"]} mm',entry.identity)
    form.addRow("工程球刀",tools)
    inputs=[]
    for key,label in (("step","横向最大步距 (mm)"),("span","沿行最大段长 (mm)"),
                      ("safe","虚拟安全面工件 Z (mm)"),("ratio","陡缓分界（升高/水平，例如 1 表示 45°）")):
        field=QLineEdit();field.setObjectName("finish_"+key);form.addRow(label,field);inputs.append(field)
    zone=QComboBox();zone.setObjectName("finish_zone")
    for name,key in (("全部并标出陡缓","all"),("平缓（含等于阈值）","gentle"),("陡峭","steep")):
        zone.addItem(name,key)
    form.addRow("路径分区",zone)
    first=QPushButton("计算并核对截面");first.setObjectName("finish_read")
    more=QPushButton("下一页");more.setObjectName("finish_more")
    for b in (first,more):
        b.setAutoDefault(False);lay.addWidget(b)
    status=QLabel();status.setWordWrap(True);lay.addWidget(status)
    out=QPlainTextEdit();out.setReadOnly(True);out.setObjectName("finish_page");lay.addWidget(out)
    state={}
    def reset(*_):
        state.clear();status.clear();out.clear();more.setEnabled(False)
    def read(advance):
        try:
            step,span,safe,ratio=(float(x.text()) for x in inputs)
            page=c.read_relief_finish_zones(source.currentData(),tools.currentData(),step,span,safe,
                    zone.currentData(),ratio,**guard,offset=state["next"] if advance else 0,
                    model_hash=state["digest"] if advance else None)
        except (ValueError,OverflowError,WorkbenchError) as e:
            reset();status.setText(str(e));return
        state.update(next=page["next_offset"],digest=page["model_hash"]);more.setEnabled(state["next"] is not None)
        n=page["counts"]
        status.setText(f'选中 {n["selected"]} 段；因保护框排除 {n["protected_skipped"]} 段；'
                       f'因分区排除 {n["zone_skipped"]} 段。报告为名义球尖轨迹，不是成品表面。')
        lines=[]
        for row in page["items"]:
            base=f'{row["motion"]}: {row["start_mm"]} → {row["end_mm"]}'
            if row["motion"]=="cut":
                base+=(f' · {row["zone"]} · 原面 Z（始/中/末）{row["centerline_samples_work_z_mm"]}'
                       f' · 中心线全段球尖高差 {row["centerline_tip_minus_design_z_interval_mm"]} mm')
            lines.append(base)
        out.setPlainText("\n".join(lines) if lines else "当前分区没有满足条件的完整切段。")
    simulation=QPushButton("逐段材料与干涉…");simulation.setObjectName("finish_material_frame")
    simulation.setAutoDefault(False);lay.addWidget(simulation)
    def simulate():
        from .material_frame_panel import open_frame
        try:
            if c.guard()!=guard:raise ValueError("工程已改变，请重新选择来源。")
            step,span,safe,ratio=(float(x.text()) for x in inputs)
            key=tools.currentData()
            if not key or not source.currentData():raise ValueError("须选择球刀和当前设计配方。")
            src=dict(mode="ball_finish",operation_id=source.currentData(),ball_tool_ref=key,
                     stepover_mm=step,max_span_mm=span,safety_z_mm=safe,zone=zone.currentData(),grade_threshold=ratio)
            open_frame(w,dlg,src,[key])
        except (ValueError,OverflowError,WorkbenchError) as exc:
            reset();status.setText(str(exc))
    simulation.clicked.connect(simulate)
    for q in (source,tools,zone):
        q.currentIndexChanged.connect(reset)
    for field in inputs:
        field.textChanged.connect(reset)
    first.clicked.connect(lambda:read(False));more.clicked.connect(lambda:read(True))
    def changed():
        if c.guard()!=guard:
            reset();first.setEnabled(False);status.setText("工程已改变，请重新打开。")
    w._document_refreshed.connect(changed)
    dlg.finished.connect(lambda _: w._document_refreshed.disconnect(changed))
    close=QDialogButtonBox(QDialogButtonBox.StandardButton.Close);close.rejected.connect(dlg.reject);lay.addWidget(close)
    reset();first.setEnabled(bool(source.count() and tools.count()));dlg.resize(700,540);dlg.open()
    return dlg
