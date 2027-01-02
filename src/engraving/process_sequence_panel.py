"""Mouse review of the A408 timeline. No ticket, document change or send button."""
import json

from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFormLayout,
                               QHBoxLayout, QLabel, QLineEdit, QPlainTextEdit, QPushButton,
                               QTableWidget, QTableWidgetItem, QVBoxLayout)
from PySide6.QtCore import Qt

from .document import WorkbenchError


def open_process_sequence(w):
    c = w.commands
    guard = c.guard()
    rows = c.read_process_tree(**guard)["operations"]
    dlg = QDialog(w)
    dlg.setWindowTitle("进退刀与工序衔接复核")
    dlg.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
    dlg.setModal(True)
    caps = dlg.screen().availableGeometry()
    dlg.resize(min(850,caps.width()), min(650,caps.height()))
    layout = QVBoxLayout(dlg)
    hint = QLabel("按工艺树顺序选一段连续工序。逐行填写工件坐标过渡高度，刀具版本改变须勾选换刀。"
                  "只核对名义刀径；首刀就位、换刀站、刀长及真实避碰都未验证。")
    hint.setWordWrap(True)
    layout.addWidget(hint)
    form = QFormLayout(); layout.addLayout(form)
    first, last = QComboBox(), QComboBox()
    for box,name in ((first,"sequence_first"),(last,"sequence_last")):
        box.setObjectName(name)
        for r in rows:
            box.addItem(f'{r["order"]}. {r["settings"].get("mode",r["kind"])} · {r["operation_id"]}',r["operation_id"])
    form.addRow("起始工序",first); form.addRow("末道工序",last)
    table = QTableWidget(0,4)
    table.setHorizontalHeaderLabels(["工序","原刀 → 下道刀","声明换刀","过渡 Z (mm)"])
    table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
    layout.addWidget(table)
    actions=QHBoxLayout(); layout.addLayout(actions)
    read, more = QPushButton("从头复核"), QPushButton("下一页")
    read.setObjectName("sequence_read"); more.setObjectName("sequence_next")
    for button in (read,more):
        button.setAutoDefault(False);actions.addWidget(button)
    note = QLabel(); layout.addWidget(note)
    detail=QPlainTextEdit();detail.setReadOnly(True);detail.setObjectName("sequence_page");layout.addWidget(detail)
    boxes = []
    state = {}
    def reset(*_):
        state.clear(); note.clear(); detail.clear(); more.setEnabled(False)
    def selected():
        return rows[first.currentIndex():last.currentIndex()+1] if rows else []
    def rebuild(*_):
        reset()
        boxes.clear()
        rs = selected()
        table.setRowCount(max(0,len(rs)-1));read.setEnabled(bool(rs))
        for i,(a,b) in enumerate(zip(rs,rs[1:])):
            ta,tb = a["settings"].get("tool_id"),b["settings"].get("tool_id")
            table.setItem(i,0,QTableWidgetItem(f'{a["order"]} → {b["order"]}'))
            table.setItem(i,1,QTableWidgetItem(f'{ta or "未声明"} → {tb or "未声明"}'))
            yes=QCheckBox();yes.setObjectName(f"sequence_change_{i}")
            z=QLineEdit();z.setObjectName(f"sequence_z_{i}")
            table.setCellWidget(i,2,yes);table.setCellWidget(i,3,z)
            boxes.append((a["operation_id"],b["operation_id"],ta,tb,yes,z))
            yes.toggled.connect(reset); z.textChanged.connect(reset)
        table.resizeColumnsToContents()
    def declarations():
        return [dict(from_id=a,to_id=b,from_tool=ta,to_tool=tb,change_tool=box.isChecked(),
                          clearance_z_mm=float(z.text())) for a,b,ta,tb,box,z in boxes]
    def show_page(next_page):
        try:
            links=declarations()
            page=c.read_process_sequence([r["operation_id"] for r in selected()],links,**guard,
                      offset=state["next"] if next_page else 0,limit=40,
                      sequence_hash=state["hash"] if next_page else None)
        except (ValueError,WorkbenchError,KeyError) as e:
            reset()
            note.setText("无法复核："+str(e));return
        state.update(next=page["next_offset"],hash=page["sequence_hash"])
        note.setText(f'已显示 {page["offset"]+1}–{page["offset"]+len(page["steps"])} / {page["step_count"]} 个离线动作。')
        detail.setPlainText("\n".join(json.dumps(s,ensure_ascii=False) for s in page["steps"]))
        more.setEnabled(state["next"] is not None)
    simulation=QPushButton("逐段材料与干涉…");simulation.setObjectName("sequence_material_frame")
    simulation.setAutoDefault(False);actions.addWidget(simulation)
    def simulate():
        from .material_frame_panel import open_frame
        try:
            if c.guard()!=guard:raise ValueError("工程已改变，请重新选择来源。")
            chosen=selected()
            if not chosen:raise ValueError("请选择起始及末道工序。")
            keys=[r["settings"].get("tool_id") for r in chosen]
            if not all(keys):raise ValueError("该入口只接已声明的二维工序。")
            source=dict(mode="sequence",operation_ids=[r["operation_id"] for r in chosen],links=declarations())
            open_frame(w,dlg,source,list(dict.fromkeys(keys)))
        except (WorkbenchError,ValueError) as exc:
            reset();note.setText(str(exc))
    simulation.clicked.connect(simulate)
    first.currentIndexChanged.connect(rebuild);last.currentIndexChanged.connect(rebuild)
    read.clicked.connect(lambda:show_page(False));more.clicked.connect(lambda:show_page(True))
    close=QDialogButtonBox(QDialogButtonBox.StandardButton.Close);close.rejected.connect(dlg.reject)
    layout.addWidget(close);rebuild();dlg.open()
    return dlg
