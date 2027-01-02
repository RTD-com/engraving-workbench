"""Read-only local assistant/CAM view. Only explicit button presses inspect a project."""
import json

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFormLayout, QLabel,
                               QLineEdit, QPlainTextEdit, QPushButton, QTabWidget, QVBoxLayout)

from .document import WorkbenchError


LABELS = {"depth_mm":"总刻深 mm","max_stepdown_mm":"最大层深 mm","safety_z_mm":"安全面 mm",
          "stepover_mm":"侧向步距 mm","max_span_mm":"最大段长 mm","grade_threshold":"坡度阈值",
          "zone":"分区","ball_tool_ref":"球刀版本"}


def describe(r):
    p=r["parameter_basis"]
    lines=[f'工序 {r["operation_id"]}：{r["state"]}；来源：'+", ".join(r["source_ids"]),
           "保存参数来自当前工程；对照值只用于本次试算，不改工程。"]
    for k,v in p["fields"].items():
        if k in LABELS:
            lines.append(f'  {LABELS[k]} = {v}')
    for f in r["hypothetical_changes"]:
        lines.append(f'  备选 {LABELS.get(f["field"],f["field"])}：{f["before"]} → {f["after"]}')
    for title,key in (("基线","baseline"),("备选","candidate")):
        item=r[key]
        if item is not None:
            lines.append(title+"："+(json.dumps(item["metrics"],ensure_ascii=False)
                         if item["status"]=="computed" else item.get("reason",item["status"])))
    if r["metric_delta"] is not None:
        lines.append("备选减基线："+json.dumps(r["metric_delta"],ensure_ascii=False))
    lines.append("待补或未评估："+", ".join(x["field"]+" ("+x["status"]+")" for x in r["missing"]))
    lines.append("若所列设计改变，直接关联工序："+", ".join(x["operation_id"] for x in r["impact"]["direct_source_dependents"]))
    lines.append("需复核的相邻工序："+", ".join(r["impact"]["adjacent_operations_to_recheck"]))
    lines.append("人工编辑记录："+str(len(p["path_edit_intents"]))+"；不把手编路径或旧材料证明套给备选。")
    lines.append("基线材料帧："+r["baseline_material_frame"]["status"]+"；备选材料、独立仿真与实物未验。")
    return "\n".join(lines)


def open_review(w):
    c=w.commands
    guard=c.guard()
    d=QDialog(w); d.setWindowTitle("AI 工艺复核（只读）")
    d.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose); d.setModal(True)
    layout=QVBoxLayout(d); form=QFormLayout(); layout.addLayout(form)
    target=QComboBox(objectName="processReviewOperation"); form.addRow("工艺树工序",target)
    target.addItem("请选择工序", None)
    for r in c.read_process_tree(**guard)["operations"]:
        target.addItem(f'{r["order"]}. {r["operation_id"]} · {r["state"]}',r)
    parameter=QComboBox(objectName="processReviewField"); form.addRow("比较一个参数",parameter)
    value=QLineEdit(objectName="processReviewValue"); form.addRow("备选值（不保存）",value)
    impact=QCheckBox("假设本工序的设计来源改变，列出直接关联的工序"); form.addRow(impact)
    extra=QLineEdit(objectName="processReviewExtra"); extra.setMaxLength(8192)
    extra.setPlaceholderText('可选 JSON：ball_finish、material_frame、changed_source_ids 或多项 overrides')
    form.addRow("高级声明（留空不推断）",extra)
    calc=QPushButton("读取来源、比较方案和影响",objectName="processReviewRead"); layout.addWidget(calc)
    tabs=QTabWidget(); layout.addWidget(tabs)
    brief=QPlainTextEdit(objectName="processReviewSummary"); detail=QPlainTextEdit(objectName="processReviewEvidence")
    for field,title in ((brief,"工艺复核"),(detail,"完整依据")):
        field.setReadOnly(True);tabs.addTab(field,title)
    message=QLabel("只读；没有刀具实测、现场验收或任何设备权限。"); layout.addWidget(message)
    handoff=QPushButton("将备选作为新增二维工序交桌面复核…",objectName="processReviewHandoff")
    handoff.setEnabled(False);layout.addWidget(handoff)
    proposal_cache={}
    def clear(*_):
        proposal_cache.clear(); handoff.setEnabled(False)
        brief.clear();detail.clear()
    def choose(*_):
        clear();parameter.clear();parameter.addItem("只查漏，不改参数",None)
        row=target.currentData()
        if row:
            for k,label in LABELS.items():
                if k in row["settings"]:
                    parameter.addItem(label,k)
        value.clear()
    def read():
        clear()
        try:
            row=target.currentData()
            if not row:
                raise ValueError("请选择一条真实工序。")
            options=json.loads(extra.text()) if extra.text().strip() else {}
            if type(options) is not dict:
                raise ValueError("高级声明须为 JSON 对象。")
            key=parameter.currentData()
            if key is not None:
                if "overrides" in options:
                    raise ValueError("表单与高级声明不能重复指定备选参数。")
                options["overrides"]={key:value.text() if key in ("zone","ball_tool_ref") else float(value.text())}
            elif value.text().strip():
                raise ValueError("填写了备选值，请先选要比较的参数。")
            if impact.isChecked():
                if "changed_source_ids" in options:
                    raise ValueError("请只选择一种设计影响范围。")
                options["changed_source_ids"]=list(row["source_ids"])
            result=c.read_process_review(row["operation_id"],options,**guard)
            if result["optional_desktop_handoff"]:
                proposal_cache.update(result["optional_desktop_handoff"]);handoff.setEnabled(True)
            brief.setPlainText(describe(result))
            detail.setPlainText(json.dumps(result,ensure_ascii=False,indent=2,allow_nan=False))
            message.setText("复核仅限本工程修订，不是开机许可。")
        except (ValueError,WorkbenchError,OverflowError) as e:
            message.setText(str(e))
    def stage():
        from .process_tree_panel import open_process_tree
        if not proposal_cache or c.guard()!=guard:
            clear();message.setText("请先重新比较当前修订。");return
        if c._tree_ticket is not None:
            try:
                c._review_tree(c._tree_ticket[3])
            except WorkbenchError:
                pass  # An expired ticket has no live proposal to replace.
            else:
                message.setText("工艺树另有候选，请先复核或取消；本次未覆盖。");return
        try:
            t=c.preview_process_tree(proposal_cache["specification"],**guard)
        except WorkbenchError as e:
            clear();message.setText(str(e));return
        key=t["tree_preview_id"]
        d.accept()
        try:
            opened=open_process_tree(w,review=True)
        except Exception:
            c._drop_tree(key)
            raise
        if not opened:
            c._drop_tree(key)
    handoff.clicked.connect(stage)
    def changed():
        if guard!=c.guard():
            clear();calc.setEnabled(False);message.setText("工程版本已改变；请关闭窗口重新选取工序。")
    calc.clicked.connect(read);target.currentIndexChanged.connect(choose)
    parameter.currentIndexChanged.connect(clear);value.textChanged.connect(clear)
    extra.textChanged.connect(clear);impact.toggled.connect(clear)
    w._document_refreshed.connect(changed)
    d.finished.connect(lambda _:w._document_refreshed.disconnect(changed))
    close=QDialogButtonBox(QDialogButtonBox.StandardButton.Close); close.rejected.connect(d.reject);layout.addWidget(close)
    choose();d.resize(730,540);d.open();return d
