"""Offline assistant: bind the same model/layer/scope used by the external assistant."""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QComboBox, QLabel, QLineEdit, QPushButton, QSpinBox

from .document import WorkbenchError
from .sculpt_layer_panel import LAYER_NAMES, _numbers


def summary(report):
    s=report["scope"];a=report["section_report"]
    action=(f"样点 {report['cell_rc']} / XY {report['cell_xy_mm']} mm："
            f"{report['old_height_mm']:g} → {report['target_height_mm']:g} mm。" if report["operation"]=="set_sample" else
            f"局部磨光：强度 {report['strength']:g}，实际改变 {report['changed_points']} 点，"
            f"最大高度变化 {report['max_height_change_mm']:g} mm。")
    return (f"模型 {s['grid_id']} · {LAYER_NAMES[s['layer']]} · 范围 {s['box_xy_mm']} mm。\n"
            f"{action}\n"
            f"截面 {s['start_xy_mm']} → {s['end_xy_mm']}，{len(a)} 个双线性样点，"
            f"最大绝对差 {report['sampled_delta_max_mm']:g} mm；只代表这条线的采样。")


def detail(report):
    rows=report["section_report"]
    return summary(report)+"\n距离 / 原高度 / 候选高度 / 差值 (mm)\n"+"\n".join(
        f"{r['distance_mm']:g} / {r['before_mm']:g} / {r['after_mm']:g} / {r['delta_mm']:g}" for r in rows)


def open_handoff(w):
    c=w.commands;d=c.document;guard=c.guard()
    form=w._command_form("三维助手：共享模型、层与工作框")
    if not form:return
    dlg,layout,rows=form
    model=QComboBox();model.setObjectName("handoffModel");model.addItem("请选择雕塑副本",None)
    layer=QComboBox();layer.setObjectName("handoffLayer");layer.addItem("请选择读取 / 写入层",None)
    for k,v in LAYER_NAMES.items():layer.addItem(v,k)
    box=QLineEdit(objectName="handoffBox");start=QLineEdit(objectName="handoffStart");end=QLineEdit(objectName="handoffEnd")
    cell=QLineEdit(objectName="handoffCell");z=QLineEdit(objectName="handoffHeight")
    operation=QComboBox(objectName="handoffOperation");operation.addItem("指定单点高度","set_sample");operation.addItem("工作框内磨光一遍","polish")
    strength=QLineEdit(objectName="handoffStrength");strength.setPlaceholderText("明确输入 (0,1]")
    count=QSpinBox(objectName="handoffSamples");count.setRange(2,64);count.setValue(9)
    reload=QPushButton("读取当前共享选择");publish=QPushButton("采用以上范围（不改图）");pick=QPushButton("清除共享选择")
    info=QLabel();report=QLabel();info.setWordWrap(True);report.setWordWrap(True)
    for lab in (info,report):lab.setTextFormat(Qt.TextFormat.PlainText)
    # Scroll rows instead of stretching the whole dialog for a 64-point report.
    from PySide6.QtWidgets import QPlainTextEdit
    table=QPlainTextEdit();table.setReadOnly(True);table.setMaximumHeight(130);table.setProperty("refreshesPreview",True)
    for label,v in (("模型",model),("目标层",layer),("工作框 xmin,ymin,xmax,ymax (mm)",box),
                    ("截面起点 XY (mm)",start),("截面终点 XY (mm)",end),("截面采样数",count),
                    ("",reload),("",publish),("",pick),("",info),("操作",operation),("目标行,列（零基）",cell),
                    ("指定层的目标高度 (mm)",z),("局部磨光强度",strength),("",report),("候选截面差异",table)):rows.addRow(label,v)
    busy=False;key=None;scope=None;generation=None;epoch=d.selection_epoch
    def clear_proposal(*_):
        nonlocal key
        if key:c._drop_sculpt(key)
        key=None;report.clear();table.clear()
        if getattr(dlg,"_preview_confirm",None) is not None:dlg._preview_confirm.setEnabled(False)
    def invalidate_scope(*_):
        nonlocal scope,generation
        if busy:return
        clear_proposal()
        if scope and c._sculpt_scope and c._sculpt_scope.key==scope:
            c._clear_sculpt_scope(scope);generation=c._sculpt_generation
        scope=None
        info.setText("所选内容未生效，请先采用范围；若另一端已改选，请重新读取。")
    def current():
        if c.document is not d or c.guard()!=guard or d.selection_epoch!=epoch:
            raise WorkbenchError("STALE_SELECTION","工程或选区已变化，请关闭并重开。")
    def read():
        nonlocal busy,scope,generation
        clear_proposal();busy=True
        try:
            current()
            p=c.inspect_sculpt_handoff(d.id);s=p["scope"]
            generation=p["scope_generation"];scope=s["scope_id"] if s else None
            model.clear();model.addItem("请选择雕塑副本",None)
            for r in p["models"]:model.addItem(r["name"]+" · "+r["grid_id"],r["grid_id"])
            model.setCurrentIndex(model.findData(s["grid_id"]) if s else 0)
            layer.setCurrentIndex(layer.findData(s["layer"]) if s else 0)
            for widget,k in ((box,"box_xy_mm"),(start,"start_xy_mm"),(end,"end_xy_mm")):
                widget.setText(",".join(map(str,s[k])) if s else "")
            if s:count.setValue(s["samples"])
            info.setText("共享目标已读取。仅流动、复合层可赋高。" if s else "无共享目标。请选择模型、层、工作框及截面。")
        except WorkbenchError as e:info.setText(str(e))
        finally:busy=False
    def bind():
        nonlocal scope,generation
        clear_proposal()
        try:
            current()
            p=c.select_sculpt_handoff(**guard,selection_epoch=epoch,scope_generation=generation,
                     grid_id=model.currentData(),layer=layer.currentData(),box_xy_mm=_numbers(box,float),
                     start_xy_mm=_numbers(start,float),end_xy_mm=_numbers(end,float),samples=count.value())
            scope=p["opened_sculpt_scope_id"];generation=p["scope_generation"]
            info.setText("当前范围已共享。不会修改原件、色样或二维填充。")
        except (ValueError,WorkbenchError) as e:info.setText(str(e))
    def prepare():
        nonlocal key
        current()
        op=operation.currentData()
        params=dict(cell=_numbers(cell,int),target_height_mm=float(z.text())) if op=="set_sample" else dict(strength=float(strength.text()))
        p=c.preview_sculpt_handoff(**guard,scope_id=scope,operation=op,**params)
        key=p["sculpt_preview_id"];report.setText(summary(p));table.setPlainText(detail(p))
        return {"preview":[],"preview_status":"已计算目标层前后差异，原工程未改。"}
    def confirm():
        c._commit_sculpt(key)
        return {"notice":"已应用复核的局部修改，可一步撤销。"}
    def remove():
        invalidate_scope();read()
    for wgt in (model,layer):wgt.currentIndexChanged.connect(invalidate_scope)
    for wgt in (box,start,end):wgt.textChanged.connect(invalidate_scope)
    count.valueChanged.connect(invalidate_scope)
    def change_op(*_):
        clear_proposal()
        point=operation.currentData()=="set_sample"
        cell.setEnabled(point);z.setEnabled(point);strength.setEnabled(not point)
    operation.currentIndexChanged.connect(change_op);change_op()
    for wgt in (cell,z,strength):wgt.textChanged.connect(clear_proposal)
    reload.clicked.connect(read);publish.clicked.connect(bind);pick.clicked.connect(remove)
    w._command_buttons(dlg,layout,confirm,preview=prepare,preview_required=True,guard=guard)
    dlg.finished.connect(clear_proposal);read();dlg.open();return dlg
